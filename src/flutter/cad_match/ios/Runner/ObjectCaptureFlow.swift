import Flutter
import RealityKit
import SceneKit
import SwiftUI
import UIKit

/// Guided photo capture, turned into a 3D model on the phone itself.
///
/// Slower than the LiDAR scan but far more precise: LiDAR points are off by
/// millimetres, photogrammetry by tenths. The result is in metres, because the
/// phone knows how far it moved between pictures.
enum ObjectCapturePlugin {
    static func register(messenger: FlutterBinaryMessenger) {
        let channel = FlutterMethodChannel(name: "devnut.capture", binaryMessenger: messenger)
        channel.setMethodCallHandler { call, result in
            switch call.method {
            case "isSupported":
                if #available(iOS 17.0, *) {
                    Task { @MainActor in result(ObjectCaptureSession.isSupported) }
                } else {
                    result(false)
                }
            case "capture":
                guard #available(iOS 17.0, *) else {
                    result(FlutterError(code: "UNSUPPORTED", message: nil, details: nil))
                    return
                }
                Task { @MainActor in
                    guard let host = frontScreen() else {
                        result(FlutterError(code: "NO_SCREEN", message: nil, details: nil))
                        return
                    }
                    present(on: host, result)
                }
            default:
                result(FlutterMethodNotImplemented)
            }
        }
    }

    @MainActor
    private static func frontScreen() -> UIViewController? {
        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        return scenes.first { $0.activationState == .foregroundActive }?.keyWindow?
            .rootViewController
    }

    @available(iOS 17.0, *)
    @MainActor
    private static func present(on host: UIViewController, _ result: @escaping FlutterResult) {
        let model = CaptureModel { [weak host] outcome in
            host?.dismiss(animated: true)
            switch outcome {
            case .success(let url):
                result(url.path)
            case .failure(is CancellationError):
                result(nil)
            case .failure(let error):
                result(
                    FlutterError(
                        code: "CAPTURE_FAILED", message: error.localizedDescription, details: nil))
            }
        }
        let screen = UIHostingController(rootView: CaptureScreen(model: model))
        screen.modalPresentationStyle = .fullScreen
        host.present(screen, animated: true) { model.start() }
    }
}

@available(iOS 17.0, *)
@MainActor
final class CaptureModel: ObservableObject {
    enum Phase: Equatable {
        case capturing
        case reconstructing(Double)
    }

    @Published private(set) var phase = Phase.capturing
    /// Released before the reconstruction, which needs all the memory it can get.
    @Published private(set) var session: ObjectCaptureSession?

    private let folder: URL
    private var finish: ((Result<URL, Error>) -> Void)?
    private var work: Task<Void, Never>?

    init(finish: @escaping (Result<URL, Error>) -> Void) {
        self.finish = finish
        folder = FileManager.default.temporaryDirectory
            .appendingPathComponent("capture-\(UUID().uuidString)", isDirectory: true)
    }

    private var images: URL { folder.appendingPathComponent("images", isDirectory: true) }
    private var checkpoints: URL { folder.appendingPathComponent("checkpoints", isDirectory: true) }

    func start() {
        do {
            for url in [images, checkpoints] {
                try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
            }
        } catch {
            return end(.failure(error))
        }
        let session = ObjectCaptureSession()
        var configuration = ObjectCaptureSession.Configuration()
        configuration.checkpointDirectory = checkpoints
        // Extra pictures cost nothing to the backend and help on plain surfaces.
        configuration.isOverCaptureEnabled = true
        session.start(imagesDirectory: images, configuration: configuration)
        self.session = session
        work = Task { [weak self] in
            for await state in session.stateUpdates {
                switch state {
                case .completed:
                    await self?.reconstruct()
                    return
                case .failed(let error):
                    self?.end(.failure(error))
                    return
                default:
                    continue
                }
            }
        }
    }

    func cancel() {
        session?.cancel()
        work?.cancel()
        end(.failure(CancellationError()))
    }

    private func reconstruct() async {
        session = nil
        phase = .reconstructing(0)
        do {
            var configuration = PhotogrammetrySession.Configuration()
            configuration.checkpointDirectory = checkpoints
            configuration.featureSensitivity = .high
            let model = folder.appendingPathComponent("model.usdz")
            let photogrammetry = try PhotogrammetrySession(
                input: images, configuration: configuration)
            try photogrammetry.process(requests: [.modelFile(url: model)])
            for try await output in photogrammetry.outputs {
                try Task.checkCancellation()
                switch output {
                case .requestProgress(_, let fraction):
                    phase = .reconstructing(fraction)
                case .requestError(_, let error):
                    throw error
                case .processingCancelled:
                    throw CancellationError()
                case .processingComplete:
                    end(.success(try await Self.convert(model)))
                    return
                default:
                    continue
                }
            }
        } catch {
            end(.failure(error))
        }
    }

    /// USDZ -> PLY, the format that the backend reads.
    private nonisolated static func convert(_ model: URL) async throws -> URL {
        let scene = try SCNScene(url: model)
        var vertices: [SIMD3<Float>] = []
        var triangles: [SIMD3<Int32>] = []
        scene.rootNode.enumerateHierarchy { node, _ in
            guard let geometry = node.geometry,
                let source = geometry.sources(for: .vertex).first
            else { return }
            let first = Int32(vertices.count)
            vertices += source.positions.map { point in
                let world = node.simdWorldTransform * SIMD4(point, 1)
                return SIMD3(world.x, world.y, world.z)
            }
            for element in geometry.elements where element.primitiveType == .triangles {
                triangles += element.triangleIndices.map { $0 &+ SIMD3(repeating: first) }
            }
        }
        guard !triangles.isEmpty else { throw PLYError.unsupported("the capture has no surface") }
        let url = FileManager.default.temporaryDirectory
            .appendingPathComponent("\(UUID().uuidString.lowercased()).ply")
        try PLY.write(vertices: vertices, triangles: triangles, to: url)
        return url
    }

    private func end(_ outcome: Result<URL, Error>) {
        // Several events can end a capture; the app expects one answer.
        guard let finish else { return }
        self.finish = nil
        session = nil
        try? FileManager.default.removeItem(at: folder)
        finish(outcome)
    }
}

extension SCNGeometrySource {
    fileprivate var positions: [SIMD3<Float>] {
        guard usesFloatComponents, bytesPerComponent == 4, componentsPerVector >= 3 else { return [] }
        return data.withUnsafeBytes { bytes in
            (0..<vectorCount).map { index in
                let base = dataOffset + index * dataStride
                func value(_ axis: Int) -> Float {
                    bytes.loadUnaligned(fromByteOffset: base + axis * 4, as: Float.self)
                }
                return SIMD3(value(0), value(1), value(2))
            }
        }
    }
}

extension SCNGeometryElement {
    fileprivate var triangleIndices: [SIMD3<Int32>] {
        let size = bytesPerIndex
        return data.withUnsafeBytes { bytes in
            func index(_ position: Int) -> Int32 {
                let offset = position * size
                switch size {
                case 1: return Int32(bytes[offset])
                case 2: return Int32(bytes.loadUnaligned(fromByteOffset: offset, as: UInt16.self))
                default: return bytes.loadUnaligned(fromByteOffset: offset, as: Int32.self)
                }
            }
            return (0..<primitiveCount).map {
                SIMD3(index(3 * $0), index(3 * $0 + 1), index(3 * $0 + 2))
            }
        }
    }
}

// MARK: - Screen

@available(iOS 17.0, *)
private struct CaptureScreen: View {
    @ObservedObject var model: CaptureModel

    var body: some View {
        ZStack {
            Color.black.ignoresSafeArea()
            switch model.phase {
            case .capturing:
                if let session = model.session {
                    ObjectCaptureView(session: session).ignoresSafeArea()
                    CaptureControls(session: session, cancel: model.cancel)
                } else {
                    ProgressView().tint(.white)
                }
            case .reconstructing(let fraction):
                VStack(spacing: 20) {
                    Text("Building the 3D model").font(.title2.bold())
                    ProgressView(value: fraction).tint(.white)
                    Text("Keep the app open. This takes a few minutes.")
                    Button("Cancel", role: .cancel, action: model.cancel).padding(.top)
                }
                .foregroundStyle(.white)
                .padding(40)
            }
        }
    }
}

@available(iOS 17.0, *)
private struct CaptureControls: View {
    var session: ObjectCaptureSession
    let cancel: () -> Void

    var body: some View {
        VStack {
            HStack {
                Button("Cancel", action: cancel).padding(12)
                Spacer()
                if session.state == .capturing {
                    Text("\(session.numberOfShotsTaken) pictures").monospacedDigit().padding(12)
                }
            }
            Spacer()
            if let hint {
                Text(hint)
                    .multilineTextAlignment(.center)
                    .padding(.horizontal, 16).padding(.vertical, 10)
                    .background(.black.opacity(0.6), in: RoundedRectangle(cornerRadius: 10))
            }
            buttons.padding(.vertical, 20)
        }
        .foregroundStyle(.white)
        .padding(.horizontal, 16)
    }

    @ViewBuilder private var buttons: some View {
        switch session.state {
        case .ready:
            // Detection can fail when the part is not in view; the hint then explains why.
            action("Find the part") { _ = session.startDetecting() }
        case .detecting:
            action("Start") { session.startCapturing() }
        case .capturing where session.userCompletedScanPass:
            VStack(spacing: 12) {
                action("Finish") { session.finish() }
                Button("Another turn, from a different height") { session.beginNewScanPass() }
                Button("Turn the part over and scan below") { session.beginNewScanPassAfterFlip() }
            }
        case .capturing:
            if session.numberOfShotsTaken >= 20 { Button("Finish early") { session.finish() } }
        case .finishing:
            ProgressView().tint(.white)
        default:
            EmptyView()
        }
    }

    private func action(_ title: String, perform: @escaping () -> Void) -> some View {
        Button(action: perform) {
            Text(title).bold().frame(maxWidth: .infinity).padding(.vertical, 15)
        }
        .background(Color(red: 0.19, green: 0.42, blue: 0.67), in: Capsule())
    }

    private var hint: String? {
        let feedback = session.feedback
        if feedback.contains(.environmentTooDark) { return "It is too dark. Add some light." }
        if feedback.contains(.environmentLowLight) { return "More light gives a better model." }
        if feedback.contains(.movingTooFast) { return "Move more slowly." }
        if feedback.contains(.objectTooClose) { return "Move a little further away." }
        if feedback.contains(.objectTooFar) { return "Move closer." }
        if feedback.contains(.outOfFieldOfView) { return "Keep the part in the middle." }
        if #available(iOS 17.4, *), feedback.contains(.objectNotDetected) {
            return "Point at the part, on a clear table."
        }
        switch session.state {
        case .ready: return "Put the part on a matt, textured surface and point at it."
        case .detecting: return "Adjust the box so that it contains the part."
        case .capturing where session.userCompletedScanPass:
            return "Turn completed. Three turns at different heights give the best result."
        case .capturing: return "Walk slowly around the part until the ring is full."
        default: return nil
        }
    }
}

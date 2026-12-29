import ARKit
import Flutter
import SceneKit
import UIKit

/// Camera view that builds a point cloud of the part from the LiDAR depth maps.
///
/// Points stay on this side: the app only receives progress, and the path of the
/// finished PLY file.
final class LidarPlatformView: NSObject, FlutterPlatformView {
    private let sceneView: ARSCNView
    private let methodChannel: FlutterMethodChannel
    private let eventChannel: FlutterEventChannel
    private var eventSink: FlutterEventSink?
    private let previewNode = SCNNode()

    /// Everything below is only touched on this queue, which ARKit also uses.
    private let queue = DispatchQueue(label: "cadmatch.lidar.fusion", qos: .userInitiated)
    private let fusion = PointFusion()
    private var isRecording = false
    private var lastFrame: (time: TimeInterval, camera: simd_float4x4)?
    private var lastReport: TimeInterval = 0
    private var hint = Hint.ready

    private enum Hint: String {
        case ready, scanning, tracking, tooFast, nothingInRange, unsupported
    }

    /// Ten depth maps per second: more would only repeat the same view.
    private let frameInterval: TimeInterval = 0.1
    // Faster than this, the depth map and the camera position do not match any more.
    private let maximumSpeed: Float = 0.45  // metres per second
    private let maximumTurn: Float = 0.9  // radians per second

    init(frame: CGRect, viewId: Int64, messenger: FlutterBinaryMessenger) {
        sceneView = ARSCNView(frame: frame)
        methodChannel = FlutterMethodChannel(
            name: "devnut.lidar/methods_\(viewId)", binaryMessenger: messenger)
        eventChannel = FlutterEventChannel(
            name: "devnut.lidar/events_\(viewId)", binaryMessenger: messenger)
        super.init()
        eventChannel.setStreamHandler(self)
        methodChannel.setMethodCallHandler { [weak self] call, result in
            self?.handle(call, result)
        }
        sceneView.scene.rootNode.addChildNode(previewNode)
        sceneView.session.delegateQueue = queue
        sceneView.session.delegate = self
        startSession(options: [])
    }

    deinit {
        sceneView.session.pause()
        DispatchQueue.main.async { UIApplication.shared.isIdleTimerDisabled = false }
    }

    func view() -> UIView { sceneView }

    // MARK: - Commands from the app

    private func handle(_ call: FlutterMethodCall, _ result: @escaping FlutterResult) {
        switch call.method {
        case "start":
            setRecording(true)
            result(nil)
        case "stop":
            setRecording(false)
            result(nil)
        case "reset":
            setRecording(false)
            queue.async { [self] in
                fusion.reset()
                hint = .ready
                report()
            }
            previewNode.geometry = nil
            startSession(options: [.resetTracking, .removeExistingAnchors])
            result(nil)
        case "export":
            export(result)
        default:
            result(FlutterMethodNotImplemented)
        }
    }

    private func setRecording(_ recording: Bool) {
        // The screen must not lock in the middle of a scan.
        UIApplication.shared.isIdleTimerDisabled = recording
        queue.async { [self] in
            isRecording = recording
            lastFrame = nil
            hint = recording ? .scanning : .ready
            report()
        }
    }

    private func export(_ result: @escaping FlutterResult) {
        queue.async { [self] in
            let url = FileManager.default.temporaryDirectory
                .appendingPathComponent("\(UUID().uuidString.lowercased()).ply")
            do {
                try PLY.write(fusion.points(), to: url)
                DispatchQueue.main.async { result(url.path) }
            } catch {
                DispatchQueue.main.async {
                    result(
                        FlutterError(
                            code: "EXPORT_FAILED", message: error.localizedDescription, details: nil))
                }
            }
        }
    }

    // MARK: - Session

    private func startSession(options: ARSession.RunOptions) {
        guard ARWorldTrackingConfiguration.supportsFrameSemantics(.sceneDepth) else {
            // No camera picture will come: keep the white text above it readable.
            sceneView.scene.background.contents = UIColor.black
            queue.async { [self] in
                hint = .unsupported
                report()
            }
            return
        }
        let configuration = ARWorldTrackingConfiguration()
        // Not smoothedSceneDepth: it blends past frames, which lag behind a moving camera.
        configuration.frameSemantics = .sceneDepth
        sceneView.session.run(configuration, options: options)
    }

    /// Runs on `queue`.
    private func report() {
        let status: [String: Any] = [
            "points": fusion.reliableCount,
            "sides": fusion.seenSides,
            "totalSides": PointFusion.sideCount,
            "hint": hint.rawValue,
        ]
        DispatchQueue.main.async { [weak self] in self?.eventSink?(status) }
    }

    /// Show what has been captured so far, so that gaps are easy to spot.
    private func updatePreview() {
        let points = fusion.points()
        guard !points.isEmpty else { return }
        let step = max(1, points.count / 60_000)
        let sampled = stride(from: 0, to: points.count, by: step).map { points[$0].position }
        let source = SCNGeometrySource(
            data: sampled.withUnsafeBufferPointer { Data(buffer: $0) },
            semantic: .vertex, vectorCount: sampled.count, usesFloatComponents: true,
            componentsPerVector: 3, bytesPerComponent: MemoryLayout<Float>.size,
            dataOffset: 0, dataStride: MemoryLayout<SIMD3<Float>>.stride)
        let element = SCNGeometryElement(
            data: nil, primitiveType: .point, primitiveCount: sampled.count, bytesPerIndex: 0)
        element.pointSize = 0.0015
        element.minimumPointScreenSpaceRadius = 1.5
        element.maximumPointScreenSpaceRadius = 4
        let geometry = SCNGeometry(sources: [source], elements: [element])
        geometry.firstMaterial?.lightingModel = .constant
        geometry.firstMaterial?.diffuse.contents = UIColor(red: 0.18, green: 0.72, blue: 0.95, alpha: 1)
        DispatchQueue.main.async { [previewNode] in previewNode.geometry = geometry }
    }
}

// MARK: - ARKit frames

extension LidarPlatformView: ARSessionDelegate {
    func session(_ session: ARSession, didUpdate frame: ARFrame) {
        guard isRecording else { return }
        let elapsed = frame.timestamp - (lastFrame?.time ?? 0)
        guard elapsed >= frameInterval else { return }
        let steady = isSteady(frame, since: lastFrame, elapsed: Float(elapsed))
        lastFrame = (frame.timestamp, frame.camera.transform)

        if case .normal = frame.camera.trackingState {
            if steady {
                integrate(frame)
                hint = fusion.center == nil ? .nothingInRange : .scanning
            } else {
                hint = .tooFast
            }
        } else {
            hint = .tracking
        }
        if frame.timestamp - lastReport > 0.5 {
            lastReport = frame.timestamp
            report()
            updatePreview()
        }
    }

    /// After a phone call the phone may be somewhere else. Wait until ARKit recognises
    /// the place, or new points would land beside the old ones. Until then the
    /// tracking state is not normal, and nothing is added.
    func sessionShouldAttemptRelocalization(_ session: ARSession) -> Bool { true }

    func sessionWasInterrupted(_ session: ARSession) {
        lastFrame = nil
        hint = .tracking
        report()
    }

    private func isSteady(
        _ frame: ARFrame, since last: (time: TimeInterval, camera: simd_float4x4)?, elapsed: Float
    ) -> Bool {
        guard let last else { return true }
        let now = frame.camera.transform
        let speed = simd_distance(now.columns.3, last.camera.columns.3) / elapsed
        let turn = simd_quatf(now) * simd_quatf(last.camera).inverse
        // The same rotation can be written with an angle above pi.
        let angle = min(turn.angle, 2 * .pi - turn.angle)
        return speed < maximumSpeed && angle / elapsed < maximumTurn
    }

    private func integrate(_ frame: ARFrame) {
        guard let scene = frame.sceneDepth else { return }
        let depth = scene.depthMap
        let picture = frame.capturedImage
        let buffers = [depth, picture] + (scene.confidenceMap.map { [$0] } ?? [])
        buffers.forEach { CVPixelBufferLockBaseAddress($0, .readOnly) }
        defer { buffers.forEach { CVPixelBufferUnlockBaseAddress($0, .readOnly) } }
        guard let depthBase = CVPixelBufferGetBaseAddress(depth) else { return }

        let confidence = scene.confidenceMap.flatMap { CVPixelBufferGetBaseAddress($0) }
        let image = DepthImage(
            width: CVPixelBufferGetWidth(depth),
            height: CVPixelBufferGetHeight(depth),
            depth: UnsafePointer(depthBase.assumingMemoryBound(to: Float32.self)),
            depthStride: CVPixelBufferGetBytesPerRow(depth) / MemoryLayout<Float32>.size,
            confidence: confidence.map { UnsafePointer($0.assumingMemoryBound(to: UInt8.self)) },
            confidenceStride: scene.confidenceMap.map { CVPixelBufferGetBytesPerRow($0) } ?? 0,
            intrinsics: frame.camera.intrinsics,
            imageWidth: Int(frame.camera.imageResolution.width),
            imageHeight: Int(frame.camera.imageResolution.height),
            cameraToWorld: frame.camera.transform)
        let sampler = ColorSampler(picture)
        fusion.add(image) { sampler?.color(at: $0) ?? SIMD3(repeating: 0.6) }
    }
}

/// Reads RGB colours from the YCbCr camera image. The buffer must stay locked.
private struct ColorSampler {
    private let luma: UnsafePointer<UInt8>
    private let chroma: UnsafePointer<UInt8>
    private let width: Int
    private let height: Int
    private let lumaStride: Int
    private let chromaStride: Int

    init?(_ image: CVPixelBuffer) {
        guard CVPixelBufferGetPlaneCount(image) == 2,
            let luma = CVPixelBufferGetBaseAddressOfPlane(image, 0),
            let chroma = CVPixelBufferGetBaseAddressOfPlane(image, 1)
        else { return nil }
        self.luma = UnsafePointer(luma.assumingMemoryBound(to: UInt8.self))
        self.chroma = UnsafePointer(chroma.assumingMemoryBound(to: UInt8.self))
        width = CVPixelBufferGetWidth(image)
        height = CVPixelBufferGetHeight(image)
        lumaStride = CVPixelBufferGetBytesPerRowOfPlane(image, 0)
        chromaStride = CVPixelBufferGetBytesPerRowOfPlane(image, 1)
    }

    /// The depth map and the picture cover the same view, so 0...1 fits both.
    func color(at position: SIMD2<Float>) -> SIMD3<Float> {
        let x = min(max(Int(position.x * Float(width)), 0), width - 1)
        let y = min(max(Int(position.y * Float(height)), 0), height - 1)
        let light = Float(luma[y * lumaStride + x])
        let pair = (y / 2) * chromaStride + (x / 2) * 2
        let blue = Float(chroma[pair]) - 128
        let red = Float(chroma[pair + 1]) - 128
        let rgb = SIMD3(
            light + 1.402 * red, light - 0.344 * blue - 0.714 * red, light + 1.772 * blue)
        return simd_clamp(rgb / 255, SIMD3(repeating: 0), SIMD3(repeating: 1))
    }
}

// MARK: - Progress stream

extension LidarPlatformView: FlutterStreamHandler {
    func onListen(withArguments arguments: Any?, eventSink events: @escaping FlutterEventSink)
        -> FlutterError?
    {
        eventSink = events
        queue.async { [weak self] in self?.report() }
        return nil
    }

    func onCancel(withArguments arguments: Any?) -> FlutterError? {
        eventSink = nil
        return nil
    }
}

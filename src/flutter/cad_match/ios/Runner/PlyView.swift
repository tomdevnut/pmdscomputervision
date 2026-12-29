import Flutter
import SceneKit
import UIKit

final class PlyViewFactory: NSObject, FlutterPlatformViewFactory {
    private let messenger: FlutterBinaryMessenger

    init(messenger: FlutterBinaryMessenger) {
        self.messenger = messenger
        super.init()
    }

    func create(withFrame frame: CGRect, viewIdentifier viewId: Int64, arguments args: Any?)
        -> FlutterPlatformView
    {
        PlyView(frame: frame, viewId: viewId, messenger: messenger)
    }

    func createArgsCodec() -> FlutterMessageCodec & NSObjectProtocol {
        FlutterStandardMessageCodec.sharedInstance()
    }
}

/// Shows a heatmap written by the backend: a coloured surface or a point cloud.
final class PlyView: NSObject, FlutterPlatformView {
    private let sceneView: SCNView
    private let methodChannel: FlutterMethodChannel

    init(frame: CGRect, viewId: Int64, messenger: FlutterBinaryMessenger) {
        sceneView = SCNView(frame: frame)
        methodChannel = FlutterMethodChannel(
            name: "ply_viewer_\(viewId)", binaryMessenger: messenger)
        super.init()
        sceneView.scene = SCNScene()
        sceneView.allowsCameraControl = true
        sceneView.autoenablesDefaultLighting = true
        sceneView.antialiasingMode = .multisampling4X
        sceneView.backgroundColor = UIColor(red: 0.96, green: 0.96, blue: 0.96, alpha: 1)
        methodChannel.setMethodCallHandler { [weak self] call, result in
            guard call.method == "loadModel" else { return result(FlutterMethodNotImplemented) }
            guard let arguments = call.arguments as? [String: Any],
                let link = arguments["url"] as? String, let url = URL(string: link)
            else {
                return result(
                    FlutterError(code: "INVALID_ARGS", message: "The URL is not valid", details: nil))
            }
            Task { @MainActor in
                do {
                    try await self?.load(url)
                    result(nil)
                } catch {
                    result(
                        FlutterError(
                            code: "LOAD_FAILED", message: error.localizedDescription, details: nil))
                }
            }
        }
    }

    func view() -> UIView { sceneView }

    @MainActor private func load(_ url: URL) async throws {
        // URLSession keeps its own cache and checks that the file has not changed.
        let (data, response) = try await URLSession.shared.data(from: url)
        guard let status = (response as? HTTPURLResponse)?.statusCode, status == 200 else {
            throw URLError(.badServerResponse)
        }
        let node = try await Task.detached(priority: .userInitiated) {
            SCNNode(geometry: Self.geometry(for: try PLY.read(data)))
        }.value
        guard let root = sceneView.scene?.rootNode else { return }
        root.childNodes.forEach { $0.removeFromParentNode() }
        root.addChildNode(node)
        frameCamera(on: node, in: root)
    }

    @MainActor private func frameCamera(on node: SCNNode, in root: SCNNode) {
        let (center, radius) = node.boundingSphere
        let camera = SCNCamera()
        camera.fieldOfView = 35
        // The angle applies to the shorter side, so the part fits on an upright phone too.
        let upright = sceneView.bounds.width < sceneView.bounds.height
        camera.projectionDirection = upright ? .horizontal : .vertical
        // Models are in millimetres: the default far plane of 100 would cut them.
        camera.automaticallyAdjustsZRange = true
        let cameraNode = SCNNode()
        cameraNode.camera = camera
        // CAD models have z pointing up.
        let direction = simd_normalize(SIMD3<Float>(0.75, -1.15, 0.85))
        let target = SIMD3(center.x, center.y, center.z)
        cameraNode.simdPosition = target + direction * radius * 3.4
        cameraNode.simdLook(at: target, up: SIMD3(0, 0, 1), localFront: SCNNode.simdLocalFront)
        root.addChildNode(cameraNode)
        sceneView.pointOfView = cameraNode
        sceneView.defaultCameraController.target = center
        sceneView.defaultCameraController.worldUp = SCNVector3(0, 0, 1)
        sceneView.defaultCameraController.interactionMode = .orbitTurntable
    }

    private static func geometry(for model: PLY.Model) -> SCNGeometry {
        func source(_ values: [SIMD3<Float>], _ semantic: SCNGeometrySource.Semantic)
            -> SCNGeometrySource
        {
            SCNGeometrySource(
                data: values.withUnsafeBufferPointer { Data(buffer: $0) }, semantic: semantic,
                vectorCount: values.count, usesFloatComponents: true, componentsPerVector: 3,
                bytesPerComponent: MemoryLayout<Float>.size, dataOffset: 0,
                dataStride: MemoryLayout<SIMD3<Float>>.stride)
        }
        var sources = [source(model.positions, .vertex)]
        if model.colors.count == model.positions.count {
            sources.append(source(model.colors.map(linear), .color))
        }
        let isMesh = !model.triangles.isEmpty
        let element: SCNGeometryElement
        if isMesh {
            sources.append(source(normals(of: model), .normal))
            element = SCNGeometryElement(indices: model.triangles, primitiveType: .triangles)
        } else {
            element = SCNGeometryElement(
                data: nil, primitiveType: .point, primitiveCount: model.positions.count,
                bytesPerIndex: 0)
            element.pointSize = 1
            element.minimumPointScreenSpaceRadius = 1.5
            element.maximumPointScreenSpaceRadius = 6
        }
        let geometry = SCNGeometry(sources: sources, elements: [element])
        let material = SCNMaterial()
        material.lightingModel = isMesh ? .lambert : .constant
        material.isDoubleSided = true
        geometry.materials = [material]
        return geometry
    }

    /// SceneKit reads vertex colours as linear light, while the file stores sRGB.
    private static func linear(_ color: SIMD3<Float>) -> SIMD3<Float> {
        func convert(_ value: Float) -> Float {
            value <= 0.04045 ? value / 12.92 : pow((value + 0.055) / 1.055, 2.4)
        }
        return SIMD3(convert(color.x), convert(color.y), convert(color.z))
    }

    private static func normals(of model: PLY.Model) -> [SIMD3<Float>] {
        var normals = [SIMD3<Float>](repeating: .zero, count: model.positions.count)
        for start in stride(from: 0, to: model.triangles.count, by: 3) {
            let corners = (0..<3).map { Int(model.triangles[start + $0]) }
            let (a, b, c) = (
                model.positions[corners[0]], model.positions[corners[1]], model.positions[corners[2]]
            )
            // Not normalised, so larger triangles weigh more.
            let normal = simd_cross(b - a, c - a)
            corners.forEach { normals[$0] += normal }
        }
        return normals.map { simd_length($0) > 0 ? simd_normalize($0) : SIMD3(0, 0, 1) }
    }
}

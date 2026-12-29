// Geometry of the scan, free of ARKit and UIKit so that it can be compiled and
// tested on a Mac (see src/server/tests/test_ios_capture.py).

import Foundation
import simd

/// One depth image with everything needed to place it in the world. Metres.
struct DepthImage {
    let width: Int
    let height: Int
    let depth: UnsafePointer<Float32>
    let depthStride: Int  // values per row, padding included
    /// 0 low, 1 medium, 2 high; nil when the sensor does not say.
    let confidence: UnsafePointer<UInt8>?
    let confidenceStride: Int
    /// Intrinsics of the colour image, which has more pixels than the depth map.
    let intrinsics: simd_float3x3
    let imageWidth: Int
    let imageHeight: Int
    /// ARKit convention: x right, y up, the camera looks along -z.
    let cameraToWorld: simd_float4x4
}

struct SurfacePoint: Equatable {
    var position: SIMD3<Float>
    /// Unit vector that points towards the camera that saw the surface.
    var normal: SIMD3<Float>
    /// 0...1
    var color: SIMD3<Float>
}

/// Averages many noisy depth images in small cells around the part.
final class PointFusion {
    struct Settings {
        var cellSize: Float = 0.0015
        /// Radius of the sphere around the part that is worth keeping.
        var regionRadius: Float = 0.4
        var maximumDepth: Float = 1.2
        var minimumConfidence: UInt8 = 2
        /// A cell seen fewer times than this is more likely noise than surface.
        var minimumObservations: UInt32 = 3
        /// A larger step between neighbours is the outline of an object, where
        /// the sensor mixes foreground and background.
        var maximumDepthStep: Float = 0.02
        /// Below this cosine the surface is almost parallel to the ray.
        var minimumFacing: Float = 0.25
        var maximumCells = 3_000_000
    }

    private struct Cell {
        var position: SIMD3<Float>
        var normal: SIMD3<Float>
        var color: SIMD3<Float>
        var count: UInt32
    }

    let settings: Settings
    private(set) var center: SIMD3<Float>?
    private var cells: [SIMD3<Int32>: Cell] = [:]
    private var sides: Set<Int> = []
    /// Cells with enough observations, kept up to date to avoid counting them.
    private(set) var reliableCount = 0

    /// The circle around the part is divided in this many sides.
    static let sideCount = 12

    init(settings: Settings = Settings()) {
        self.settings = settings
    }

    /// Sides of the part the camera has looked from so far.
    var seenSides: Int { sides.count }

    func reset() {
        cells.removeAll(keepingCapacity: true)
        sides.removeAll()
        center = nil
        reliableCount = 0
    }

    /// Add one image. `color` returns the colour at a normalised image position (0...1).
    func add(_ image: DepthImage, color: (SIMD2<Float>) -> SIMD3<Float>) {
        guard image.width > 2, image.height > 2 else { return }
        // The part is what the user is pointing at when the scan starts.
        if center == nil { center = middlePoint(of: image) }
        guard let center else { return }

        let camera = image.cameraToWorld
        let eye = SIMD3(camera.columns.3.x, camera.columns.3.y, camera.columns.3.z)
        let before = reliableCount
        for y in 1..<(image.height - 1) {
            for x in 1..<(image.width - 1) {
                guard cells.count < settings.maximumCells,
                    let point = surfacePoint(in: image, x: x, y: y, eye: eye),
                    simd_distance(point.position, center) < settings.regionRadius
                else { continue }
                let where01 = SIMD2(
                    (Float(x) + 0.5) / Float(image.width), (Float(y) + 0.5) / Float(image.height))
                insert(
                    SurfacePoint(
                        position: point.position, normal: point.normal, color: color(where01)))
            }
        }
        // A view counts only if it really added something to the model.
        if reliableCount > before {
            let direction = eye - center
            let turn = atan2(direction.z, direction.x) / (2 * .pi) + 0.5
            sides.insert(min(Int(turn * Float(Self.sideCount)), Self.sideCount - 1))
        }
    }

    /// The fused surface, one averaged point per cell.
    func points() -> [SurfacePoint] {
        cells.values.compactMap { cell in
            guard cell.count >= settings.minimumObservations else { return nil }
            let length = simd_length(cell.normal)
            // Views from opposite sides cancel out: there is no meaningful normal.
            guard length > 1e-3 else { return nil }
            let share = 1 / Float(cell.count)
            return SurfacePoint(
                position: cell.position * share, normal: cell.normal / length,
                color: cell.color * share)
        }
    }

    // MARK: - Private

    private func insert(_ point: SurfacePoint) {
        let scaled = (point.position / settings.cellSize).rounded(.down)
        let key = SIMD3<Int32>(Int32(scaled.x), Int32(scaled.y), Int32(scaled.z))
        if var cell = cells[key] {
            cell.position += point.position
            cell.normal += point.normal
            cell.color += point.color
            cell.count += 1
            cells[key] = cell
            if cell.count == settings.minimumObservations { reliableCount += 1 }
        } else {
            cells[key] = Cell(
                position: point.position, normal: point.normal, color: point.color, count: 1)
            if settings.minimumObservations <= 1 { reliableCount += 1 }
        }
    }

    private func depth(_ image: DepthImage, _ x: Int, _ y: Int) -> Float? {
        let value = image.depth[y * image.depthStride + x]
        guard value.isFinite, value > 0.05, value < settings.maximumDepth else { return nil }
        return value
    }

    /// Camera-space position of a depth pixel.
    private func unproject(_ image: DepthImage, _ x: Int, _ y: Int, _ depth: Float) -> SIMD3<Float> {
        // The intrinsics describe the colour image: scale them to the depth map.
        let sx = Float(image.width) / Float(image.imageWidth)
        let sy = Float(image.height) / Float(image.imageHeight)
        let fx = image.intrinsics.columns.0.x * sx
        let fy = image.intrinsics.columns.1.y * sy
        let cx = image.intrinsics.columns.2.x * sx
        let cy = image.intrinsics.columns.2.y * sy
        // Image rows grow downwards, the y axis of the camera points up.
        return SIMD3(
            (Float(x) + 0.5 - cx) * depth / fx, -(Float(y) + 0.5 - cy) * depth / fy, -depth)
    }

    private func toWorld(_ point: SIMD3<Float>, _ camera: simd_float4x4) -> SIMD3<Float> {
        let world = camera * SIMD4(point, 1)
        return SIMD3(world.x, world.y, world.z)
    }

    private func middlePoint(of image: DepthImage) -> SIMD3<Float>? {
        var found: [(depth: Float, x: Int, y: Int)] = []
        for y in (image.height * 2 / 5)..<(image.height * 3 / 5) {
            for x in (image.width * 2 / 5)..<(image.width * 3 / 5) {
                if let value = depth(image, x, y) { found.append((value, x, y)) }
            }
        }
        guard found.count > 20 else { return nil }
        found.sort { $0.depth < $1.depth }
        let median = found[found.count / 2]
        return toWorld(unproject(image, median.x, median.y, median.depth), image.cameraToWorld)
    }

    private func surfacePoint(
        in image: DepthImage, x: Int, y: Int, eye: SIMD3<Float>
    ) -> (position: SIMD3<Float>, normal: SIMD3<Float>)? {
        if let confidence = image.confidence,
            confidence[y * image.confidenceStride + x] < settings.minimumConfidence
        {
            return nil
        }
        guard let middle = depth(image, x, y),
            let left = depth(image, x - 1, y), let right = depth(image, x + 1, y),
            let above = depth(image, x, y - 1), let below = depth(image, x, y + 1),
            abs(left - right) < settings.maximumDepthStep,
            abs(above - below) < settings.maximumDepthStep
        else { return nil }

        let position = toWorld(unproject(image, x, y, middle), image.cameraToWorld)
        let across =
            toWorld(unproject(image, x + 1, y, right), image.cameraToWorld)
            - toWorld(unproject(image, x - 1, y, left), image.cameraToWorld)
        let down =
            toWorld(unproject(image, x, y + 1, below), image.cameraToWorld)
            - toWorld(unproject(image, x, y - 1, above), image.cameraToWorld)
        let cross = simd_cross(down, across)
        let length = simd_length(cross)
        guard length > 0 else { return nil }
        let towardsEye = simd_normalize(eye - position)
        let facing = simd_dot(cross / length, towardsEye)
        guard abs(facing) > settings.minimumFacing else { return nil }
        return (position, facing > 0 ? cross / length : -cross / length)
    }
}

// MARK: - PLY files

enum PLYError: LocalizedError {
    case unsupported(String)

    var errorDescription: String? {
        switch self {
        case .unsupported(let reason): return "This 3D model cannot be opened: \(reason)."
        }
    }
}

enum PLY {
    /// Binary point cloud in metres. The header tells the backend the unit.
    static func write(_ points: [SurfacePoint], to url: URL) throws {
        var header = "ply\nformat binary_little_endian 1.0\ncomment units m\n"
        header += "element vertex \(points.count)\n"
        for name in ["x", "y", "z", "nx", "ny", "nz"] { header += "property float \(name)\n" }
        for name in ["red", "green", "blue"] { header += "property uchar \(name)\n" }
        header += "end_header\n"
        var data = Data(header.utf8)
        data.reserveCapacity(data.count + points.count * 27)
        for point in points {
            append(&data, point.position)
            append(&data, point.normal)
            let color = simd_clamp(point.color, SIMD3(repeating: 0), SIMD3(repeating: 1)) * 255
            data.append(contentsOf: [
                UInt8(color.x.rounded()), UInt8(color.y.rounded()), UInt8(color.z.rounded()),
            ])
        }
        try data.write(to: url, options: .atomic)
    }

    /// Binary triangle mesh in metres.
    static func write(vertices: [SIMD3<Float>], triangles: [SIMD3<Int32>], to url: URL) throws {
        var header = "ply\nformat binary_little_endian 1.0\ncomment units m\n"
        header += "element vertex \(vertices.count)\n"
        for name in ["x", "y", "z"] { header += "property float \(name)\n" }
        header += "element face \(triangles.count)\n"
        header += "property list uchar int vertex_indices\nend_header\n"
        var data = Data(header.utf8)
        data.reserveCapacity(data.count + vertices.count * 12 + triangles.count * 13)
        for vertex in vertices { append(&data, vertex) }
        for triangle in triangles {
            data.append(3)
            for index in [triangle.x, triangle.y, triangle.z] {
                withUnsafeBytes(of: index.littleEndian) { data.append(contentsOf: $0) }
            }
        }
        try data.write(to: url, options: .atomic)
    }

    private static func append(_ data: inout Data, _ vector: SIMD3<Float>) {
        for value in [vector.x, vector.y, vector.z] {
            withUnsafeBytes(of: value.bitPattern.littleEndian) { data.append(contentsOf: $0) }
        }
    }

    /// A heatmap written by the backend: positions, colours and, for a mesh, triangles.
    struct Model {
        var positions: [SIMD3<Float>] = []
        var colors: [SIMD3<Float>] = []
        var triangles: [UInt32] = []
    }

    static func read(_ data: Data) throws -> Model {
        guard let end = data.range(of: Data("end_header\n".utf8)),
            let header = String(data: data[data.startIndex..<end.lowerBound], encoding: .ascii),
            header.hasPrefix("ply")
        else { throw PLYError.unsupported("it is not a PLY file") }
        guard header.contains("format binary_little_endian 1.0") else {
            throw PLYError.unsupported("only binary files are supported")
        }

        var vertexCount = 0
        var faceCount = 0
        var stride = 0
        var offsets: [String: (offset: Int, type: String)] = [:]
        var element = ""
        for line in header.split(separator: "\n") {
            let words = line.split(separator: " ").map(String.init)
            if words.first == "element", words.count == 3 {
                element = words[1]
                if element == "vertex" { vertexCount = Int(words[2]) ?? 0 }
                if element == "face" { faceCount = Int(words[2]) ?? 0 }
            } else if words.first == "property", element == "vertex", words.count == 3 {
                guard let size = ["float": 4, "uchar": 1, "int": 4, "double": 8][words[1]] else {
                    throw PLYError.unsupported("unknown property type \(words[1])")
                }
                offsets[words[2]] = (stride, words[1])
                stride += size
            } else if words.first == "property", element == "face" {
                guard words.dropFirst() == ["list", "uchar", "int", "vertex_indices"] else {
                    throw PLYError.unsupported("unknown face layout")
                }
            }
        }
        guard let x = offsets["x"], let y = offsets["y"], let z = offsets["z"],
            [x, y, z].allSatisfy({ $0.type == "float" })
        else { throw PLYError.unsupported("it has no positions") }
        let channels = ["red", "green", "blue"].compactMap { offsets[$0] }
        let faceStart = end.upperBound - data.startIndex + vertexCount * stride
        guard data.count >= faceStart + faceCount * 13 else {
            throw PLYError.unsupported("the file is incomplete")
        }

        var model = Model()
        model.positions.reserveCapacity(vertexCount)
        model.triangles.reserveCapacity(faceCount * 3)
        data.withUnsafeBytes { bytes in
            let start = end.upperBound - data.startIndex
            func float(_ offset: Int) -> Float {
                Float(bitPattern: UInt32(littleEndian: bytes.loadUnaligned(fromByteOffset: offset, as: UInt32.self)))
            }
            for index in 0..<vertexCount {
                let base = start + index * stride
                model.positions.append(
                    SIMD3(float(base + x.offset), float(base + y.offset), float(base + z.offset)))
                if channels.count == 3 {
                    let rgb = channels.map { Float(bytes[base + $0.offset]) / 255 }
                    model.colors.append(SIMD3(rgb[0], rgb[1], rgb[2]))
                }
            }
            for face in 0..<faceCount {
                for corner in 0..<3 {
                    let offset = faceStart + face * 13 + 1 + corner * 4
                    model.triangles.append(
                        UInt32(littleEndian: bytes.loadUnaligned(fromByteOffset: offset, as: UInt32.self)))
                }
            }
        }
        guard model.triangles.allSatisfy({ $0 < UInt32(vertexCount) }) else {
            throw PLYError.unsupported("a triangle points outside the model")
        }
        return model
    }
}

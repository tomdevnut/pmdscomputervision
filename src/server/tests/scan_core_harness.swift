// Feeds simulated depth frames to the code of the iOS app. Built by test_ios_capture.py.
//
//   harness fuse <frames.bin> <output.ply>
//   harness read <model.ply>
//
// frames.bin: int32 width, height, image width, image height, frame count; then per
// frame 9 float intrinsics and 16 float pose (column major), then the depth map.

import Foundation
import simd

let arguments = CommandLine.arguments
if arguments[1] == "read" {
    let model = try PLY.read(Data(contentsOf: URL(fileURLWithPath: arguments[2])))
    let low = model.positions.reduce(SIMD3(repeating: Float.infinity), simd_min)
    let high = model.positions.reduce(SIMD3(repeating: -Float.infinity), simd_max)
    let size = high - low
    print(model.positions.count, model.colors.count, model.triangles.count / 3, size.x, size.y, size.z)
    exit(0)
}

let data = try Data(contentsOf: URL(fileURLWithPath: arguments[2]))
let fusion = PointFusion()
data.withUnsafeBytes { bytes in
    let header = (0..<5).map { Int(bytes.loadUnaligned(fromByteOffset: $0 * 4, as: Int32.self)) }
    let (width, height) = (header[0], header[1])
    var offset = 20
    func floats(_ count: Int) -> [Float] {
        defer { offset += count * 4 }
        return (0..<count).map { bytes.loadUnaligned(fromByteOffset: offset + $0 * 4, as: Float.self) }
    }
    for _ in 0..<header[4] {
        let k = floats(9)
        let p = floats(16)
        let depth = floats(width * height)
        depth.withUnsafeBufferPointer { buffer in
            fusion.add(
                DepthImage(
                    width: width, height: height, depth: buffer.baseAddress!, depthStride: width,
                    confidence: nil, confidenceStride: 0,
                    intrinsics: simd_float3x3(
                        SIMD3(k[0], k[1], k[2]), SIMD3(k[3], k[4], k[5]), SIMD3(k[6], k[7], k[8])),
                    imageWidth: header[2], imageHeight: header[3],
                    cameraToWorld: simd_float4x4(
                        SIMD4(p[0], p[1], p[2], p[3]), SIMD4(p[4], p[5], p[6], p[7]),
                        SIMD4(p[8], p[9], p[10], p[11]), SIMD4(p[12], p[13], p[14], p[15])))
            ) { position in SIMD3(position.x, position.y, 0.5) }
        }
    }
}
try PLY.write(fusion.points(), to: URL(fileURLWithPath: arguments[3]))
print(fusion.points().count, fusion.reliableCount, fusion.seenSides)

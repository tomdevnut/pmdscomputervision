// Photos and videos -> 3D model, with the photogrammetry engine built into macOS.
//
//   photoscan prepare     <output folder> <photo or video>...
//   photoscan reconstruct <folder of photos> <output folder> <detail> [sequential]
//
// Prints one JSON object per line. Compiled on first use by reconstruct.py.

import AVFoundation
import CoreImage
import Foundation
import ImageIO
import RealityKit
import UniformTypeIdentifiers

let videoExtensions: Set<String> = ["mov", "mp4", "m4v"]
let maximumVideoFrames = 140
// Several candidates per kept frame: the sharpest one wins.
let candidatesPerFrame = 4

struct Failure: Error, CustomStringConvertible {
    let description: String
}

func emit(_ values: [String: Any]) {
    guard let data = try? JSONSerialization.data(withJSONObject: values) else { return }
    FileHandle.standardOutput.write(data + Data("\n".utf8))
}

// MARK: - prepare

func writeJPEG(_ image: CGImage, properties: [CFString: Any], to url: URL) throws {
    guard
        let destination = CGImageDestinationCreateWithURL(
            url as CFURL, UTType.jpeg.identifier as CFString, 1, nil)
    else { throw Failure(description: "cannot write \(url.path)") }
    var options = properties
    options[kCGImageDestinationLossyCompressionQuality] = 0.94
    CGImageDestinationAddImage(destination, image, options as CFDictionary)
    guard CGImageDestinationFinalize(destination) else {
        throw Failure(description: "cannot write \(url.path)")
    }
}

func convertPhoto(_ source: URL, to destination: URL) throws {
    guard let file = CGImageSourceCreateWithURL(source as CFURL, nil),
        let image = CGImageSourceCreateImageAtIndex(file, 0, nil)
    else { throw Failure(description: "\(source.lastPathComponent) is not a readable picture") }
    // The focal length in the metadata helps the reconstruction: keep it all.
    let properties =
        CGImageSourceCopyPropertiesAtIndex(file, 0, nil) as? [CFString: Any] ?? [:]
    try writeJPEG(image, properties: properties, to: destination)
}

/// Variance of the Laplacian on a small grey copy: blur lowers it.
func sharpness(of image: CGImage) -> Double {
    let width = 480
    let height = max(3, image.height * width / image.width)
    var grey = [UInt8](repeating: 0, count: width * height)
    let drawn = grey.withUnsafeMutableBytes { buffer -> Bool in
        guard
            let context = CGContext(
                data: buffer.baseAddress, width: width, height: height, bitsPerComponent: 8,
                bytesPerRow: width, space: CGColorSpaceCreateDeviceGray(),
                bitmapInfo: CGImageAlphaInfo.none.rawValue)
        else { return false }
        context.draw(image, in: CGRect(x: 0, y: 0, width: width, height: height))
        return true
    }
    guard drawn else { return 0 }
    var sum = 0.0
    var squares = 0.0
    var count = 0.0
    for y in 1..<(height - 1) {
        for x in 1..<(width - 1) {
            let i = y * width + x
            let value =
                4 * Double(grey[i]) - Double(grey[i - 1]) - Double(grey[i + 1])
                - Double(grey[i - width]) - Double(grey[i + width])
            sum += value
            squares += value * value
            count += 1
        }
    }
    let mean = sum / count
    return squares / count - mean * mean
}

func extractFrames(from video: URL, into folder: URL, prefix: String) async throws -> Int {
    let asset = AVURLAsset(url: video)
    let duration = try await asset.load(.duration).seconds
    guard duration > 0 else {
        throw Failure(description: "\(video.lastPathComponent) is not a readable video")
    }
    // About three pictures per second is plenty for a slow walk around a part.
    let kept = min(maximumVideoFrames, max(20, Int(duration * 3)))
    let generator = AVAssetImageGenerator(asset: asset)
    generator.appliesPreferredTrackTransform = true
    let tolerance = CMTime(seconds: duration / Double(kept * candidatesPerFrame) / 2, preferredTimescale: 600)
    generator.requestedTimeToleranceBefore = tolerance
    generator.requestedTimeToleranceAfter = tolerance

    var written = 0
    for index in 0..<kept {
        var best: (image: CGImage, score: Double)?
        for candidate in 0..<candidatesPerFrame {
            let position =
                (Double(index) + (Double(candidate) + 0.5) / Double(candidatesPerFrame))
                / Double(kept)
            let time = CMTime(seconds: position * duration, preferredTimescale: 600)
            guard let image = try? await generator.image(at: time).image else { continue }
            let score = sharpness(of: image)
            if score > (best?.score ?? -1) { best = (image, score) }
        }
        if let best {
            let name = String(format: "%@_%04d.jpg", prefix, index)
            try writeJPEG(best.image, properties: [:], to: folder.appendingPathComponent(name))
            written += 1
        }
        emit(["event": "progress", "fraction": Double(index + 1) / Double(kept)])
    }
    return written
}

func prepare(output: URL, inputs: [URL]) async throws {
    try FileManager.default.createDirectory(at: output, withIntermediateDirectories: true)
    var count = 0
    for (index, input) in inputs.enumerated() {
        let prefix = String(format: "%04d", index)
        if videoExtensions.contains(input.pathExtension.lowercased()) {
            count += try await extractFrames(from: input, into: output, prefix: prefix)
        } else {
            try convertPhoto(input, to: output.appendingPathComponent("\(prefix).jpg"))
            count += 1
            emit(["event": "progress", "fraction": Double(index + 1) / Double(inputs.count)])
        }
    }
    emit(["event": "done", "photos": count])
}

// MARK: - reconstruct

func detailLevel(_ name: String) throws -> PhotogrammetrySession.Request.Detail {
    switch name {
    case "preview": return .preview
    case "reduced": return .reduced
    case "medium": return .medium
    case "full": return .full
    case "raw": return .raw
    default: throw Failure(description: "unknown detail level \(name)")
    }
}

func save(_ poses: PhotogrammetrySession.Poses, to url: URL) throws {
    var cameras: [[String: Any]] = []
    for (sample, pose) in poses.posesBySample {
        guard let photo = poses.urlsBySample[sample] else { continue }
        let t = pose.translation
        let q = pose.rotation.vector
        cameras.append([
            "photo": photo.lastPathComponent,
            "translation": [t.x, t.y, t.z].map(Double.init),
            "rotation_xyzw": [q.x, q.y, q.z, q.w].map(Double.init),
        ])
    }
    try JSONSerialization.data(withJSONObject: cameras).write(to: url)
}

func save(_ cloud: PhotogrammetrySession.PointCloud, to url: URL) throws {
    var text = "ply\nformat ascii 1.0\nelement vertex \(cloud.points.count)\n"
    text += "property float x\nproperty float y\nproperty float z\n"
    text += "property uchar red\nproperty uchar green\nproperty uchar blue\nend_header\n"
    for point in cloud.points {
        let (p, c) = (point.position, point.color)
        text += "\(p.x) \(p.y) \(p.z) \(c.x) \(c.y) \(c.z)\n"
    }
    try Data(text.utf8).write(to: url)
}

func reconstruct(photos: URL, output: URL, detail: String, sequential: Bool) async throws {
    guard PhotogrammetrySession.isSupported else {
        throw Failure(description: "this Mac cannot run photogrammetry")
    }
    let model = output.appendingPathComponent("model", isDirectory: true)
    try FileManager.default.createDirectory(at: model, withIntermediateDirectories: true)
    var configuration = PhotogrammetrySession.Configuration()
    configuration.sampleOrdering = sequential ? .sequential : .unordered
    // Machined parts are smooth and plain, with few features to follow.
    configuration.featureSensitivity = .high
    // The table stays: the engine uses it as support plane and removes it itself.
    configuration.isObjectMaskingEnabled = false
    let session = try PhotogrammetrySession(input: photos, configuration: configuration)
    try session.process(requests: [
        .poses, .pointCloud, .modelFile(url: model, detail: detailLevel(detail)),
    ])
    for try await event in session.outputs {
        switch event {
        case .requestProgress(.modelFile, let fraction):
            emit(["event": "progress", "fraction": fraction])
        case .requestComplete(_, .poses(let poses)):
            try save(poses, to: output.appendingPathComponent("cameras.json"))
        case .requestComplete(_, .pointCloud(let cloud)):
            try save(cloud, to: output.appendingPathComponent("sparse.ply"))
        case .requestError(let request, let error):
            throw Failure(description: "\(request): \(error.localizedDescription)")
        case .processingCancelled:
            throw Failure(description: "reconstruction was cancelled")
        case .processingComplete:
            emit(["event": "done"])
            return
        default:
            continue
        }
    }
}

// MARK: - main

let arguments = CommandLine.arguments
do {
    if arguments.count >= 4, arguments[1] == "prepare" {
        try await prepare(
            output: URL(fileURLWithPath: arguments[2]),
            inputs: arguments[3...].map { URL(fileURLWithPath: $0) })
    } else if arguments.count >= 5, arguments[1] == "reconstruct" {
        try await reconstruct(
            photos: URL(fileURLWithPath: arguments[2]),
            output: URL(fileURLWithPath: arguments[3]),
            detail: arguments[4], sequential: arguments.last == "sequential")
    } else {
        throw Failure(description: "usage: photoscan prepare|reconstruct ...")
    }
} catch {
    emit(["event": "error", "message": "\(error)"])
    exit(1)
}

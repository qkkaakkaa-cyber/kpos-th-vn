import AVFoundation
import CoreTransferable
import Photos
import PhotosUI
import SwiftUI
import UIKit
import UniformTypeIdentifiers

/// A picked photo or video, copied into the app's temporary folder.
struct LocalMaterial: Identifiable, Equatable {
    enum Kind { case image, video }

    let id = UUID()
    let kind: Kind
    let fileURL: URL
    let thumbnail: UIImage?
    let duration: Double
    var pixelSize: CGSize = .zero
    var originalFilename: String? = nil

    var fileSize: Int64 {
        ((try? FileManager.default.attributesOfItem(atPath: fileURL.path)[.size]) as? NSNumber)?.int64Value ?? 0
    }

    static func == (lhs: LocalMaterial, rhs: LocalMaterial) -> Bool { lhs.id == rhs.id }
}

/// Lets PhotosPicker hand over a movie as a file instead of loading it into memory.
struct PickedMovie: Transferable {
    let url: URL
    let originalFilename: String

    static var transferRepresentation: some TransferRepresentation {
        FileRepresentation(contentType: .movie) { movie in
            SentTransferredFile(movie.url)
        } importing: { received in
            let ext = received.file.pathExtension.isEmpty ? "mov" : received.file.pathExtension.lowercased()
            let copy = MediaPrep.workFolder.appendingPathComponent("\(UUID().uuidString).\(ext)")
            try FileManager.default.copyItem(at: received.file, to: copy)
            return PickedMovie(url: copy, originalFilename: received.file.lastPathComponent)
        }
    }
}

enum MediaError: LocalizedError {
    case unreadable
    case tooLarge(String)
    case photosDenied
    case photosTimeout

    var errorDescription: String? {
        switch self {
        case .unreadable: return "这个文件无法读取，请换一个照片或视频。"
        case .tooLarge(let message): return message
        case .photosDenied: return "没有相册权限。请到 设置 > 泰国中文社 > 照片 里允许“添加照片”。"
        case .photosTimeout: return "相册处理超时。请先打开相册确认是否已保存，也可以用“分享”保存到文件。"
        }
    }
}

enum MediaPrep {
    /// Cloudflare refuses request bodies above 100 MB; stay well below it.
    static let uploadLimitBytes: Int64 = 95 * 1024 * 1024
    static let finishedWorkLimitMB = 200
    static let finishedWorkLimitBytes = Int64(finishedWorkLimitMB) * 1024 * 1024

    static var workFolder: URL {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent("materials", isDirectory: true)
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        return folder
    }

    static func load(_ item: PhotosPickerItem) async throws -> LocalMaterial {
        let isMovie = item.supportedContentTypes.contains { $0.conforms(to: .movie) || $0.conforms(to: .video) }
        if isMovie {
            guard let movie = try await item.loadTransferable(type: PickedMovie.self) else {
                throw MediaError.unreadable
            }
            return await videoMaterial(movie.url, originalFilename: movie.originalFilename)
        }
        guard let data = try await item.loadTransferable(type: Data.self),
              let image = UIImage(data: data) else {
            throw MediaError.unreadable
        }
        return try imageMaterial(image)
    }

    static func downloadedMaterial(_ file: URL, image: Bool) async throws -> LocalMaterial {
        if image {
            guard let picture = UIImage(contentsOfFile: file.path) else { throw MediaError.unreadable }
            return try imageMaterial(picture)
        }
        let material = await videoMaterial(file, originalFilename: file.lastPathComponent)
        guard material.duration > 0, material.pixelSize.width > 0 else { throw MediaError.unreadable }
        return material
    }

    private static func imageMaterial(_ image: UIImage) throws -> LocalMaterial {
        // HEIC and huge photos become a JPEG the server accepts (max 15 MB).
        let resized = image.scaledToFit(maxSide: 3000)
        guard let jpeg = resized.jpegData(compressionQuality: 0.88) else { throw MediaError.unreadable }
        let url = workFolder.appendingPathComponent("\(UUID().uuidString).jpg")
        try jpeg.write(to: url)
        return LocalMaterial(kind: .image, fileURL: url, thumbnail: resized.scaledToFit(maxSide: 300), duration: 0, pixelSize: resized.size)
    }

    static func copyVideoMaterial(_ source: URL) async throws -> LocalMaterial {
        let copy = workFolder.appendingPathComponent(UUID().uuidString).appendingPathExtension(source.pathExtension)
        try FileManager.default.copyItem(at: source, to: copy)
        let material = await videoMaterial(copy, originalFilename: source.lastPathComponent)
        guard material.duration > 0, material.pixelSize.width > 0 else {
            LocalStorage.delete([copy])
            throw MediaError.unreadable
        }
        return material
    }

    private static func videoMaterial(_ url: URL, originalFilename: String) async -> LocalMaterial {
        let asset = AVURLAsset(url: url)
        let seconds = (try? await asset.load(.duration).seconds) ?? 0
        var pixelSize = CGSize.zero
        if let track = try? await asset.loadTracks(withMediaType: .video).first,
           let size = try? await track.load(.naturalSize),
           let transform = try? await track.load(.preferredTransform) {
            let bounds = CGRect(origin: .zero, size: size).applying(transform)
            pixelSize = CGSize(width: abs(bounds.width), height: abs(bounds.height))
        }
        return LocalMaterial(kind: .video, fileURL: url,
                             thumbnail: await thumbnail(for: asset), duration: seconds.isFinite ? seconds : 0,
                             pixelSize: pixelSize, originalFilename: originalFilename)
    }

    static func thumbnail(for asset: AVAsset) async -> UIImage? {
        let generator = AVAssetImageGenerator(asset: asset)
        generator.appliesPreferredTrackTransform = true
        generator.maximumSize = CGSize(width: 300, height: 300)
        guard let image = try? await generator.image(at: CMTime(seconds: 0.5, preferredTimescale: 600)).image else {
            return nil
        }
        return UIImage(cgImage: image)
    }

    /// The file to upload: videos too big for the connection are re-encoded smaller.
    static func uploadFile(for material: LocalMaterial) async throws -> URL {
        guard material.kind == .video, material.fileSize > uploadLimitBytes else { return material.fileURL }
        for preset in [AVAssetExportPreset1920x1080, AVAssetExportPreset1280x720, AVAssetExportPreset960x540] {
            let output = workFolder.appendingPathComponent("\(UUID().uuidString).mp4")
            guard let session = AVAssetExportSession(asset: AVURLAsset(url: material.fileURL), presetName: preset) else {
                continue
            }
            session.outputURL = output
            session.outputFileType = .mp4
            session.shouldOptimizeForNetworkUse = true
            await session.export()
            guard session.status == .completed else {
                try? FileManager.default.removeItem(at: output)
                continue
            }
            let size = ((try? FileManager.default.attributesOfItem(atPath: output.path)[.size]) as? NSNumber)?.int64Value ?? 0
            if size <= uploadLimitBytes { return output }
            try? FileManager.default.removeItem(at: output)
        }
        throw MediaError.tooLarge("视频太大，压缩后仍超过 95MB。请先剪短一些再上传。")
    }

    static func mimeType(for url: URL) -> String {
        UTType(filenameExtension: url.pathExtension)?.preferredMIMEType ?? "application/octet-stream"
    }
}

enum PhotoSaver {
    @discardableResult
    static func saveVideo(_ url: URL) async throws -> String {
        let identifier = try await save {
            let asset = PHAssetCreationRequest.forAsset()
            asset.addResource(with: .video, fileURL: url, options: nil)
            return asset.placeholderForCreatedAsset?.localIdentifier ?? ""
        }
        guard !identifier.isEmpty else { throw MediaError.unreadable }
        return identifier
    }

    static func saveImage(_ url: URL) async throws {
        try await save { PHAssetCreationRequest.forAsset().addResource(with: .photo, fileURL: url, options: nil) }
    }

    /// One Photos transaction avoids partially saved multi-image selections.
    static func saveImages(_ urls: [URL]) async throws {
        guard !urls.isEmpty else { return }
        try await save {
            let date = Date()
            for (index, url) in urls.enumerated() {
                let asset = PHAssetCreationRequest.forAsset()
                asset.creationDate = date.addingTimeInterval(Double(index) * 0.01)
                asset.addResource(with: .photo, fileURL: url, options: nil)
            }
        }
    }

    static func saveShareAssets(_ urls: [URL], as type: PHAssetResourceType) async throws -> [String] {
        let identifiers = try await save {
            let date = Date()
            let media = urls.enumerated().compactMap { index, url in
                let asset = PHAssetCreationRequest.forAsset()
                asset.creationDate = date.addingTimeInterval(Double(index) * 0.01)
                asset.addResource(with: type, fileURL: url, options: nil)
                return asset.placeholderForCreatedAsset?.localIdentifier
            }
            // Make the image available in Photos without including it in the video-only SDK request.
            return media
        }
        guard identifiers.count == urls.count, !identifiers.isEmpty else { throw MediaError.unreadable }
        return identifiers
    }

    private static func save<Value>(_ changes: @escaping @Sendable () -> Value) async throws -> Value {
        try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Value, Error>) in
            let completion = PhotoSaveCompletion(continuation)
            let timeout = DispatchWorkItem { completion.finish(.failure(MediaError.photosTimeout), beforeWriteOnly: true) }
            completion.timeout = timeout
            DispatchQueue.main.asyncAfter(deadline: .now() + 90, execute: timeout)
            let authorized: @Sendable (PHAuthorizationStatus) -> Void = { status in
                guard status == .authorized || status == .limited else {
                    completion.finish(.failure(MediaError.photosDenied))
                    return
                }
                guard completion.beginWrite() else { return }
                PHPhotoLibrary.shared().performChanges {
                    completion.record(changes())
                } completionHandler: { success, error in
                    if success, let value = completion.savedValue { completion.finish(.success(value)) }
                    else { completion.finish(.failure(error ?? MediaError.unreadable)) }
                }
            }
            let status = PHPhotoLibrary.authorizationStatus(for: .addOnly)
            if status == .notDetermined { PHPhotoLibrary.requestAuthorization(for: .addOnly, handler: authorized) }
            else { authorized(status) }
        }
    }
}

/// Once Photos accepts the write, wait for its result before allowing a retry.
private final class PhotoSaveCompletion<Value>: @unchecked Sendable {
    private let lock = NSLock()
    private var continuation: CheckedContinuation<Value, Error>?
    private var value: Value?
    private var writing = false
    var timeout: DispatchWorkItem?
    init(_ continuation: CheckedContinuation<Value, Error>) { self.continuation = continuation }
    func beginWrite() -> Bool {
        lock.lock()
        defer { lock.unlock() }
        guard continuation != nil, !writing else { return false }
        writing = true
        timeout?.cancel()
        return true
    }
    var savedValue: Value? {
        lock.lock(); defer { lock.unlock() }
        return value
    }
    func record(_ value: Value) {
        lock.lock(); defer { lock.unlock() }
        if continuation != nil { self.value = value }
    }
    func finish(_ result: Result<Value, Error>, beforeWriteOnly: Bool = false) {
        lock.lock()
        if beforeWriteOnly && writing {
            lock.unlock()
            return
        }
        let pending = continuation
        continuation = nil
        let timer = timeout
        timeout = nil
        lock.unlock()
        timer?.cancel()
        pending?.resume(with: result)
    }
}

extension UIImage {
    func scaledToFit(maxSide: CGFloat) -> UIImage {
        let longest = max(size.width, size.height)
        guard longest > maxSide else { return self }
        let scale = maxSide / longest
        let target = CGSize(width: (size.width * scale).rounded(), height: (size.height * scale).rounded())
        let format = UIGraphicsImageRendererFormat.default()
        format.scale = 1
        return UIGraphicsImageRenderer(size: target, format: format).image { _ in
            draw(in: CGRect(origin: .zero, size: target))
        }
    }
}

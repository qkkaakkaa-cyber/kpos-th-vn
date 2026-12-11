import Foundation
import CryptoKit
import ImageIO
import UIKit
import UniformTypeIdentifiers

/// Files stay local to this editor and are reused across Save/Share taps.
@MainActor
final class ArticleExport: ObservableObject {
    @Published private(set) var progress = ""
    private var files: [String: URL] = [:]
    private var saved = Set<String>()
    private var saveUncertain = false
    private let folder = FileManager.default.temporaryDirectory.appendingPathComponent("article-" + UUID().uuidString, isDirectory: true)

    func prepare(_ paths: [String], api: API) async throws -> [URL] {
        let paths = ArticleShareDraft.unique(paths)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        // The user can clear temporary storage from My while this editor stays
        // alive in another tab. A cached URL alone is not proof the file exists.
        let missing = paths.filter { path in
            guard let file = files[path] else { return true }
            return !FileManager.default.fileExists(atPath: file.path)
        }
        progress = "正在准备图片 0/\(missing.count)"
        defer { progress = "" }
        var iterator = missing.makeIterator()
        let destination = folder
        try await withThrowingTaskGroup(of: (String, URL).self) { group in
            func enqueue(_ path: String) throws {
                guard path.range(of: #"^/(article/images|tuwen/files)/[0-9a-f]{24}$"#,
                                 options: .regularExpression) != nil else {
                    throw APIError.server("图片地址无效，请重新打开文章。")
                }
                let request = try api.request("GET", path, timeout: 40)
                group.addTask {
                    let (temporary, response) = try await URLSession.shared.download(for: request)
                    defer { try? FileManager.default.removeItem(at: temporary) }
                    guard let http = response as? HTTPURLResponse, http.statusCode == 200 else {
                        if (response as? HTTPURLResponse)?.statusCode == 401 { throw APIError.unauthorized("登录已过期，请重新登录。") }
                        throw APIError.server("图片下载失败或已过期，请返回并重新打开文章。")
                    }
                    let size = (try? temporary.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0
                    guard size > 0, size <= 15_000_000,
                          let source = CGImageSourceCreateWithURL(temporary as CFURL, nil),
                          let identifier = CGImageSourceGetType(source),
                          let ext = UTType(identifier as String)?.preferredFilenameExtension,
                          UIImage(contentsOfFile: temporary.path) != nil else { throw MediaError.unreadable }
                    try Task.checkCancellation()
                    let output = destination.appendingPathComponent(UUID().uuidString).appendingPathExtension(ext)
                    try FileManager.default.copyItem(at: temporary, to: output)
                    return (path, output)
                }
            }
            for _ in 0..<3 { if let next = iterator.next() { try enqueue(next) } }
            var done = 0
            while let (path, file) = try await group.next() {
                files[path] = file; done += 1
                progress = "正在准备图片 \(done)/\(missing.count)"
                if let next = iterator.next() { try enqueue(next) }
            }
        }
        return try paths.map { path in
            guard let file = files[path] else { throw MediaError.unreadable }
            return file
        }
    }

    func prepareShare(_ paths: [String], caption: String, api: API, requiresPhotos: Bool = false) async throws -> PreparedShare {
        if requiresPhotos, paths.isEmpty {
            throw APIError.server("分享到小红书前，请至少选择一张配图。")
        }
        let urls = try await prepare(paths, api: api)
        let photos = try await Task.detached(priority: .userInitiated) {
            var hashes = Set<SHA256.Digest>()
            var fingerprints: [ArticleSharePhotoFingerprint] = []
            return try urls.compactMap { url -> UIImage? in
                let bytes = try Data(contentsOf: url, options: .mappedIfSafe)
                guard hashes.insert(SHA256.hash(data: bytes)).inserted else { return nil }
                // Bound decoded memory and apply the source orientation for the share extension.
                let options = [
                    kCGImageSourceCreateThumbnailFromImageAlways: true,
                    kCGImageSourceCreateThumbnailWithTransform: true,
                    kCGImageSourceThumbnailMaxPixelSize: 2048
                ] as CFDictionary
                guard let source = CGImageSourceCreateWithData(bytes as CFData, nil),
                      let image = CGImageSourceCreateThumbnailAtIndex(source, 0, options) else {
                    throw MediaError.unreadable
                }
                if let fingerprint = ArticleSharePhotoFingerprint(image) {
                    guard !fingerprints.contains(where: { $0.matches(fingerprint) }) else { return nil }
                    fingerprints.append(fingerprint)
                }
                return UIImage(cgImage: image)
            }
        }.value
        try Task.checkCancellation()
        return PreparedShare(photos: photos, caption: caption)
    }

    func share(to app: ShareDestination, paths: [String], title: String, caption: String, api: API,
               openDouyinManually: Bool = false, validate: () throws -> Void, onResult: @escaping (String) -> Void) async throws -> String? {
        if app == .douyin, DouyinShare.isConfigured, !openDouyinManually {
            guard !paths.isEmpty else { throw APIError.server("抖音图文至少需要一张配图。") }
            let urls = try await prepare(paths, api: api)
            try await DouyinShare.shared.open(urls, isVideo: false, title: title, caption: caption,
                                              validate: validate, onResult: onResult)
            return nil
        }
        try await save(paths, api: api, validate: validate)
        try Task.checkCancellation()
        try validate()
        if !caption.isEmpty { UIPasteboard.general.string = caption }
        let opened = await app.open()
        let prepared = [paths.isEmpty ? "" : "配图已存相册", caption.isEmpty ? "" : "文案已复制"]
            .filter { !$0.isEmpty }.joined(separator: "，")
        return opened ? "\(prepared)。请在\(app.rawValue)完成发布。" : "\(prepared)。未能打开\(app.rawValue)，可手动打开。"
    }

    func save(_ paths: [String], api: API, validate: () throws -> Void) async throws {
        if saveUncertain { throw APIError.server("上次相册保存超时，请先到照片中核对，避免重复保存；仍可使用系统分享。") }
        let pending = paths.filter { !saved.contains($0) }
        let urls = try await prepare(pending, api: api)
        try validate()
        progress = "正在保存到相册…"
        defer { progress = "" }
        do {
            try await PhotoSaver.saveImages(urls)
            saved.formUnion(pending)
        } catch {
            if case MediaError.photosTimeout = error { saveUncertain = true }
            throw error
        }
    }
}

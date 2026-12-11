import Foundation
import CryptoKit
import Combine

/// Serializes user-requested saves to Photos.
/// Photos confirmation is persisted only after the photo library reports success.
@MainActor
final class AlbumDelivery: ObservableObject {
    struct SavedVideo {
        let identifier: String?
        let alreadySaved: Bool
        let isSourceCopy: Bool
    }

    @Published private(set) var statuses: [String: String] = [:]
    private let defaults: UserDefaults
    private var scope = ""
    private var active = false
    private var flights: [String: (UUID, Task<Void, Error>)] = [:]
    private var tail: Task<Void, Never>?
    private var videoSaves: [String: Task<SavedVideo, Error>] = [:]

    init(defaults: UserDefaults = .standard) { self.defaults = defaults }

    static func scopeKey(_ scope: String) -> String {
        SHA256.hash(data: Data(scope.utf8)).map { String(format: "%02x", $0) }.joined()
    }
    private func copyKey(_ scope: String, _ jobID: String) -> String {
        "album.copy." + Self.scopeKey(scope) + "." + jobID
    }
    func isSaved(_ jobID: String, scope: String) -> Bool { receipt(jobID, scope: scope) != nil }
    private func receipt(_ jobID: String, scope: String) -> PhotosReceipt? {
        defaults.data(forKey: copyKey(scope, jobID)).flatMap { try? JSONDecoder().decode(PhotosReceipt.self, from: $0) }
    }
    private func store(_ value: PhotosReceipt, jobID: String, scope: String) {
        if let data = try? JSONEncoder().encode(value) { defaults.set(data, forKey: copyKey(scope, jobID)) }
    }

    func saveWorkVideo(_ url: URL, workID: String, scope: String, version: String,
                       requiresIdentifier: Bool = false) async throws -> SavedVideo {
        guard self.scope == scope else { throw CancellationError() }
        let sourceVersion = version.components(separatedBy: ".")[0]
        // A selected cover is part of the asset identity. Never return an older
        // raw video or a different cover merely because the source is the same.
        let key = workVideoKey(workID, scope: scope, version: version)
        if let pending = videoSaves[key] {
            let saved = try await pending.value
            return SavedVideo(identifier: saved.identifier, alreadySaved: true, isSourceCopy: saved.isSourceCopy)
        }
        if let identifier = defaults.string(forKey: key) {
            return SavedVideo(identifier: identifier, alreadySaved: true, isSourceCopy: version == sourceVersion)
        }
        if !requiresIdentifier, version == sourceVersion, let previous = receipt(workID, scope: scope),
           previous.sha256 == sourceVersion, previous.sourceCopy != false {
            return SavedVideo(identifier: nil, alreadySaved: true, isSourceCopy: true)
        }
        try Task.checkCancellation()
        let isSourceCopy = sourceVersion == version
        let storageKey = key
        let saving = Task {
            let identifier = try await PhotoSaver.saveVideo(url)
            defaults.set(identifier, forKey: storageKey)
            return SavedVideo(identifier: identifier, alreadySaved: false, isSourceCopy: isSourceCopy)
        }
        videoSaves[key] = saving
        defer { videoSaves[key] = nil }
        return try await saving.value
    }

    func forgetWorkVideo(_ identifier: String, workID: String, scope: String, version: String) {
        let key = workVideoKey(workID, scope: scope, version: version)
        guard self.scope == scope, defaults.string(forKey: key) == identifier else { return }
        defaults.removeObject(forKey: key)
    }

    private func workVideoKey(_ workID: String, scope: String, version: String) -> String {
        "album.workVideo." + Self.scopeKey(scope) + "." + workID + "." + version
    }

    func setContext(scope: String, active: Bool) {
        if self.scope != scope || !active {
            for (_, flight) in flights.values { flight.cancel() }
            if self.scope != scope { statuses = [:] }
        }
        self.scope = scope; self.active = active
    }
    func save(_ job: Job, api: API, scope: String) async throws {
        guard active, self.scope == scope else { throw CancellationError() }
        try await enqueue(job, api: api, scope: scope).value
    }
    private func enqueue(_ job: Job, api: API, scope: String) -> Task<Void, Error> {
        let key = copyKey(scope, job.id)
        if let (_, flight) = flights[key] { return flight }
        let previous = tail, id = UUID()
        statuses[job.id] = "等待保存到相册"
        let flight = Task { @MainActor in
            await previous?.value
            defer { if self.flights[key]?.0 == id { self.flights[key] = nil } }
            do {
                try self.checkContext(scope)
                try await self.deliver(job, api: api, scope: scope)
            } catch {
                if self.scope == scope && !Task.isCancelled {
                    let saved = self.isSaved(job.id, scope: scope)
                    self.statuses[job.id] = saved ? "已保存相册" : ((error as? LocalizedError)?.errorDescription ?? "相册保存失败，请重试")
                }
                throw error
            }
        }
        flights[key] = (id, flight)
        tail = Task { _ = try? await flight.value }
        return flight
    }
    private func checkContext(_ scope: String) throws {
        try Task.checkCancellation()
        guard active, self.scope == scope else { throw CancellationError() }
    }
    private func deliver(_ job: Job, api: API, scope: String) async throws {
        var copy = receipt(job.id, scope: scope)
        if copy == nil || (job.hasVideo && job.videoBytes > 0 && copy?.videoBytes != job.videoBytes) || (job.hasVideo && job.hasCover) {
            let target = LocalStorage.videoURL(for: job.id)
            let size = (try? target.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0
            if size == 0 || (job.videoBytes > 0 && size != job.videoBytes) {
                guard job.hasVideo else { throw APIError.server("服务器副本已到期清理，请查看手机相册。") }
                statuses[job.id] = "正在下载到手机"
                let request = try api.request("GET", "/jobs/\(job.id)/video", timeout: 600)
                try await Transfer.download(request, to: target, expectedBytes: job.videoBytes, inBackground: true) { fraction in
                    Task { @MainActor in
                        if self.scope == scope { self.statuses[job.id] = "下载到手机 \(Int(fraction * 100))%" }
                    }
                }
            }
            try checkContext(scope)
            var confirmation = try await Task.detached(priority: .utility) { try PhotosReceipt.forFile(target) }.value
            try checkContext(scope)
            var exported = target
            var version = confirmation.sha256
            if job.hasCover && job.videoCoverEmbedded != true {
                statuses[job.id] = "正在把所选封面加到视频…"
                let request = try api.request("GET", "/jobs/\(job.id)/cover?v=\(job.coverRevision ?? "")", timeout: 20)
                let configuration = URLSessionConfiguration.ephemeral
                let client = URLSession(configuration: configuration)
                defer { client.invalidateAndCancel() }
                let (cover, response) = try await client.data(for: request)
                try checkContext(scope)
                guard (response as? HTTPURLResponse)?.statusCode == 200, !cover.isEmpty else {
                    throw APIError.network("封面没有加载成功，请重试。")
                }
                let overlay = job.coverOverlaySeconds ?? (job.subtitleOnly == true ? 0 : 0.12)
                exported = try await VideoCoverExport.file(for: cover, source: target, overlaySeconds: overlay,
                                                           sourceVersion: confirmation.sha256)
                version += ".cover-v3-\(overlay)." + SHA256.hash(data: cover).map { String(format: "%02x", $0) }.joined()
            }
            try checkContext(scope)
            statuses[job.id] = "正在保存到相册"
            if job.hasCover || copy != nil || !defaults.bool(forKey: "savedToPhotos.\(job.id)") {
                let saved = try await saveWorkVideo(exported, workID: job.id, scope: scope, version: version)
                if !saved.isSourceCopy { confirmation.sourceCopy = false }
            }
            copy = confirmation
            store(confirmation, jobID: job.id, scope: scope)
            LocalStorage.touch(target)
        }
        try checkContext(scope)
        statuses[job.id] = "已保存到手机相册 · 服务器保留7天"
        if var confirmation = copy, confirmation.sourceCopy != false, !confirmation.acknowledged, job.hasVideo {
            let _: OKResponse = try await api.post("/jobs/\(job.id)/saved-to-photos", confirmation)
            confirmation.acknowledged = true
            store(confirmation, jobID: job.id, scope: scope)
        }
    }
}

struct PhotosReceipt: Codable {
    let savedTo: String
    let videoBytes: Int
    let sha256: String
    var acknowledged = false
    var sourceCopy: Bool?

    static func forFile(_ url: URL) throws -> PhotosReceipt {
        let file = try FileHandle(forReadingFrom: url)
        defer { try? file.close() }
        var digest = SHA256(), count = 0
        while let chunk = try file.read(upToCount: 1024 * 1024), !chunk.isEmpty {
            digest.update(data: chunk); count += chunk.count
        }
        guard count > 0 else { throw APIError.network("视频下载不完整，请重新加载。") }
        return PhotosReceipt(savedTo: "photos", videoBytes: count,
                             sha256: digest.finalize().map { String(format: "%02x", $0) }.joined())
    }
}

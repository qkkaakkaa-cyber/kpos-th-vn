import Combine
import CryptoKit
import Foundation

struct DownloadJob: Codable {
    struct Result: Codable {
        let platform: String
        let title: String
        let description: String
        let author: String
        let sourceUrl: String
        let published: String
        let duration: Double?
        let photoCount: Int?
        let fileType: String
        let bytes: Int
        let uploadId: String?
    }

    let jobId: String
    let state: String
    let result: Result?
    let error: String?

    var pending: Bool { state == "queued" || state == "running" }
    var complete: Bool { state == "done" }
}

extension API {
    func downloadArticleVideo(_ source: URL) async throws -> DownloadJob.Result {
        struct Input: Encodable {
            let text: String
            let attachVideo = true
        }
        var job: DownloadJob = try await post("/tools/download", Input(text: source.absoluteString))
        let jobID = job.jobId
        let deadline = ContinuousClock.now + .seconds(180)
        while job.pending && ContinuousClock.now < deadline {
            try await Task.sleep(for: .seconds(2))
            job = try await get("/tools/download/\(jobID)", timeout: 12, retryOnConnectionFailure: true)
        }
        if job.pending { throw APIError.server("下载等待过久，请重试。") }
        guard job.complete, let result = job.result else {
            throw APIError.server(job.error ?? "未能下载视频，请重试。")
        }
        return result
    }
}

struct DownloadRecord: Codable, Identifiable {
    var id: String { job.jobId }
    let createdAt: Date
    let source: String?
    /// 当时贴的链接，失败后可以拿它重新下载。旧记录没有。
    var link: String? = nil
    var job: DownloadJob

    var title: String {
        if let title = job.result?.title, !title.isEmpty { return title }
        return source ?? "下载素材"
    }

    var status: String {
        switch job.state {
        case "queued": "排队中"
        case "running": "正在准备文件"
        case "done": "文件已就绪"
        default: "下载失败"
        }
    }
}

@MainActor
final class DownloadRecords: ObservableObject {
    @Published private(set) var records: [DownloadRecord] = []

    private struct Input: Encodable { let text: String }
    private var scope = ""
    private var api: API?
    private var active = false
    private var poller: Task<Void, Never>?
    private var generation = UUID()

    func configure(scope: String, api: API?, active: Bool) {
        let changedScope = scope != self.scope
        if changedScope || self.api?.token != api?.token || (self.active && !active) {
            generation = UUID()
            poller?.cancel()
            poller = nil
        }
        self.scope = scope
        self.api = api
        self.active = active
        if changedScope {
            records = file.flatMap { try? Data(contentsOf: $0) }
                .flatMap { try? JSONDecoder().decode([DownloadRecord].self, from: $0) } ?? []
        }
        startPolling()
    }

    func record(_ id: String) -> DownloadRecord? { records.first { $0.id == id } }

    func submit(_ text: String, accountScope: String) async throws -> String {
        guard scope == accountScope, let api else {
            throw APIError.unauthorized("登录已过期，请重新登录。")
        }
        let owner = scope
        let job: DownloadJob = try await api.post("/tools/download", Input(text: text))
        guard scope == owner, self.api?.token == api.token else { throw CancellationError() }
        let detector = try? NSDataDetector(types: NSTextCheckingResult.CheckingType.link.rawValue)
        let range = NSRange(text.startIndex..<text.endIndex, in: text)
        let found = detector?.firstMatch(in: text, range: range)?.url
        records.insert(DownloadRecord(createdAt: .now, source: found?.host, link: found?.absoluteString, job: job), at: 0)
        records = Array(records.prefix(100))
        persist()
        startPolling()
        return job.jobId
    }

    func destination(for job: DownloadJob) -> URL? {
        guard !scope.isEmpty,
              job.jobId.range(of: "^[0-9a-f]{32}$", options: .regularExpression) != nil,
              let result = job.result,
              ["mp4", "mov", "webm", "mkv", "zip"].contains(result.fileType)
        else { return nil }
        return LocalStorage.videoFolder.appendingPathComponent("素材-\(scopeDigest.prefix(16))-\(job.jobId).\(result.fileType)")
    }

    private var scopeDigest: String {
        SHA256.hash(data: Data(scope.utf8)).map { String(format: "%02x", $0) }.joined()
    }

    private var file: URL? {
        guard !scope.isEmpty,
              let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
        else { return nil }
        let folder = base.appendingPathComponent("DownloadRecords", isDirectory: true)
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        return folder.appendingPathComponent(scopeDigest + ".json")
    }

    private func persist() {
        guard let file, let data = try? JSONEncoder().encode(records) else { return }
        try? data.write(to: file, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }

    private func startPolling() {
        guard poller == nil, active, let api, records.contains(where: { $0.job.pending }) else { return }
        let stamp = generation
        poller = Task { [weak self] in
            await self?.poll(api, generation: stamp)
        }
    }

    private func poll(_ api: API, generation stamp: UUID) async {
        defer { if generation == stamp { poller = nil } }
        while !Task.isCancelled, generation == stamp {
            let pending = records.filter { $0.job.pending }
            if pending.isEmpty { return }
            for record in pending {
                guard !Task.isCancelled, generation == stamp else { return }
                do {
                    let job: DownloadJob = try await api.get("/tools/download/\(record.id)")
                    guard !Task.isCancelled, generation == stamp else { return }
                    apply(job)
                } catch APIError.server(let message) where message.contains("任务未找到或已过期") {
                    guard !Task.isCancelled, generation == stamp else { return }
                    apply(DownloadJob(jobId: record.id, state: "failed", result: nil, error: "下载任务已过期，请从工具重新下载。"))
                } catch {
                    // Keep a pending record during a temporary connection failure.
                }
            }
            do { try await Task.sleep(for: .seconds(3)) }
            catch { return }
        }
    }

    private func apply(_ job: DownloadJob) {
        guard let index = records.firstIndex(where: { $0.id == job.jobId }),
              records[index].job.state != job.state else { return }
        records[index].job = job
        persist()
    }
}

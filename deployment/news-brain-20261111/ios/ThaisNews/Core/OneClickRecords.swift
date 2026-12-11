import Combine
import CryptoKit
import Foundation

struct OneClickRecordRoute: Hashable { let id: String }

struct OneClickJob: Codable {
    let jobId: String
    let state: String
    let stage: String?
    let result: OneClickResult?
    let error: String?

    var pending: Bool { state == "queued" || state == "running" }
    var failed: Bool { state == "failed" }

    var progress: Double {
        if state == "done" { return 1 }
        switch stage {
        case "download": return 0.15
        case "recognise": return 0.4
        case "script": return 0.65
        case "save": return 0.9
        default: return 0
        }
    }

    var status: String {
        if failed { return "识别失败" }
        if state == "done" { return "待编辑口播" }
        switch stage {
        case "download": return "正在下载视频"
        case "recognise": return "正在识别原声"
        case "script": return "正在写口播"
        case "save": return "正在保存素材"
        default: return state == "queued" ? "排队中" : "正在识别"
        }
    }
}

struct OneClickRecord: Codable, Identifiable {
    var id: String { job.jobId }
    let createdAt: Date
    let text: String
    let style: String
    var job: OneClickJob
    var renderJobID: String?

    var title: String { job.result?.title ?? text }
}

@MainActor
final class OneClickRecords: ObservableObject {
    @Published private(set) var records: [OneClickRecord] = []

    private struct Input: Encodable { let text: String; let style: String }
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
                .flatMap { try? JSONDecoder().decode([OneClickRecord].self, from: $0) } ?? []
        }
        startPolling()
    }

    func record(_ id: String) -> OneClickRecord? { records.first { $0.id == id } }

    func submit(_ text: String, style: String, accountScope: String) async throws -> String {
        guard scope == accountScope, let api else {
            throw APIError.unauthorized("登录已过期，请重新登录。")
        }
        let owner = scope
        let job: OneClickJob = try await api.post("/tools/oneclick", Input(text: text, style: style))
        guard scope == owner, self.api?.token == api.token else { throw CancellationError() }
        records.insert(OneClickRecord(createdAt: .now, text: text, style: style, job: job), at: 0)
        if records.count > 100, let oldest = records.lastIndex(where: { !$0.job.pending }) {
            records.remove(at: oldest)
        }
        persist()
        startPolling()
        return job.jobId
    }

    func markSubmitted(_ id: String, jobID: String) {
        guard let index = records.firstIndex(where: { $0.id == id }) else { return }
        records[index].renderJobID = jobID
        persist()
    }

    private var scopeDigest: String {
        SHA256.hash(data: Data(scope.utf8)).map { String(format: "%02x", $0) }.joined()
    }

    private var file: URL? {
        guard !scope.isEmpty,
              let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
        else { return nil }
        let folder = base.appendingPathComponent("OneClickRecords", isDirectory: true)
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
                    let job: OneClickJob = try await api.get("/tools/oneclick/\(record.id)")
                    guard !Task.isCancelled, generation == stamp else { return }
                    apply(job)
                } catch APIError.server(let message) where message.contains("任务未找到或已过期") {
                    guard !Task.isCancelled, generation == stamp else { return }
                    apply(OneClickJob(jobId: record.id, state: "failed", stage: nil, result: nil, error: "识别任务已过期，请重新识别。"))
                } catch {
                    // Keep a pending record during a temporary connection failure.
                }
            }
            do { try await Task.sleep(for: .seconds(3)) }
            catch { return }
        }
    }

    private func apply(_ job: OneClickJob) {
        guard let index = records.firstIndex(where: { $0.id == job.jobId }),
              records[index].job.state != job.state || records[index].job.stage != job.stage else { return }
        records[index].job = job
        persist()
    }
}

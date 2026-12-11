import CryptoKit
import Foundation
import UIKit

struct TuwenRecord: Codable, Identifiable {
    enum State: String, Codable { case queued, running, done, failed }
    struct Draft: Codable {
        var title: String
        var body: String
    }

    let id: UUID
    var requestID: UUID
    let tool: TuwenTool
    let url: String
    let title: String
    let format: String
    let createdAt: Date
    var pictures: [String]
    var selected: Set<String>?
    var draft: Draft?
    var state = State.queued
    var step = ""
    var elapsed = 0
    var error = ""
    var images: FoundImages?
    var story: StoryTimeline?
    var copy: ShareCopy?
    var facebookURL: String?
    var accepted = false

    var pending: Bool { state == .queued || state == .running }
    var label: String {
        switch state {
        case .queued: step.isEmpty ? "待提交" : step
        case .running: "处理中"
        case .done: "已完成"
        case .failed: "失败"
        }
    }
    var name: String {
        guard tool == .share else { return tool.title }
        return "生成图文 · " + (format == "full" ? "完整版" : "平台版")
    }
}

@MainActor
final class TuwenRecords: ObservableObject {
    private struct ShareHistory: Decodable {
        struct Entry: Decodable {
            let id: UUID
            let url: String
            let format: String
            let createdAt: TimeInterval
            let copy: ShareCopy
        }
        let records: [Entry]
    }

    @Published private(set) var records: [TuwenRecord] = []
    private var scope = ""
    private var api: API?
    private var active = false
    private var workers: [UUID: Task<Void, Never>] = [:]
    private var generation = UUID()
    private var hasConsent = false
    var onUnauthorized: (() -> Void)?

    func configure(scope: String, api: API?, active: Bool, hasConsent: Bool) {
        if scope != self.scope || api?.token != self.api?.token {
            generation = UUID()
            for task in workers.values { task.cancel() }
            workers.removeAll()
            self.scope = scope
            records = file.flatMap { try? Data(contentsOf: $0) }
                .flatMap { try? JSONDecoder().decode([TuwenRecord].self, from: $0) } ?? []
        }
        self.api = api
        self.active = active
        self.hasConsent = hasConsent
        if !active {
            // The server keeps working. Stop foreground polling when iOS suspends us.
            // A submission holding a short iOS background assertion may finish its request.
            return
        }
        startWorkers()
    }

    private var file: URL? {
        guard !scope.isEmpty,
              let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
        else { return nil }
        let digest = SHA256.hash(data: Data(scope.utf8)).map { String(format: "%02x", $0) }.joined()
        let folder = base.appendingPathComponent("TuwenRecords", isDirectory: true)
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        return folder.appendingPathComponent(digest + ".json")
    }

    private func persist() {
        guard let file, let data = try? JSONEncoder().encode(records) else { return }
        try? data.write(to: file, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }

    func record(_ id: UUID) -> TuwenRecord? { records.first { $0.id == id } }

    private func sourceKey(_ url: String) -> String {
        var components = URLComponents(string: url)
        components?.fragment = nil
        return components?.string ?? url
    }

    func shareRecord(url: String, format: String) -> TuwenRecord? {
        let key = sourceKey(url)
        return records.first { $0.tool == .share && $0.url == key && $0.format == format }
    }

    func downloadShareHistory(api: API) async throws -> Int {
        let stamp = generation
        let response: ShareHistory = try await api.get("/tuwen/records")
        try Task.checkCancellation()
        guard stamp == generation, !scope.isEmpty else { throw CancellationError() }
        var imported = 0
        for item in response.records where item.format == "full" || item.format == "platform" {
            let url = sourceKey(item.url)
            if records.contains(where: {
                $0.id == item.id || ($0.tool == .share && $0.url == url && $0.format == item.format)
            }) { continue }
            var record = TuwenRecord(id: item.id, requestID: item.id, tool: .share, url: url,
                                     title: item.copy.title, format: item.format,
                                     createdAt: Date(timeIntervalSince1970: item.createdAt), pictures: [])
            record.accepted = true
            record.state = .done
            record.copy = item.copy
            records.append(record)
            imported += 1
        }
        if imported > 0 {
            records.sort { $0.createdAt > $1.createdAt }
            persist()
        }
        return imported
    }

    func fillPictures(_ pictures: [String], for id: UUID) {
        guard !pictures.isEmpty, record(id)?.pictures.isEmpty == true else { return }
        update(id) { $0.pictures = ArticleShareDraft.unique(pictures) }
    }

    func setSharePictures(_ pictures: [String], selected: Set<String>?, for id: UUID) {
        update(id) {
            $0.pictures = ArticleShareDraft.unique(pictures)
            $0.selected = selected
        }
    }

    @discardableResult
    func add(_ tool: TuwenTool, url: String, title: String, format: String = "platform",
             pictures: [String] = [], facebookURL: String? = nil) -> UUID {
        let key = sourceKey(url)
        if let existing = records.first(where: {
            $0.tool == tool && $0.url == key && $0.format == format && $0.facebookURL == facebookURL
        }) {
            fillPictures(pictures, for: existing.id)
            return existing.id
        }
        let id = UUID()
        records.insert(TuwenRecord(id: id, requestID: id, tool: tool, url: key, title: title,
                                   format: format, createdAt: Date(),
                                   pictures: ArticleShareDraft.unique(pictures), facebookURL: facebookURL), at: 0)
        if records.count > 150, let stale = records.lastIndex(where: { !$0.pending }) { records.remove(at: stale) }
        persist()
        startWorkers()
        return id
    }

    func retry(_ id: UUID) {
        guard let item = record(id),
              item.state == .failed || (item.tool == .images && item.state == .done) else { return }
        update(id) {
            $0.requestID = UUID()
            $0.accepted = false
            $0.state = .queued
            $0.step = ""
            $0.elapsed = 0
            $0.error = ""
            if $0.tool == .images {
                $0.images = nil
                $0.selected = nil
            }
        }
        startWorkers()
    }

    func select(_ selected: Set<String>, for id: UUID) { update(id) { $0.selected = selected } }
    func appendPictures(_ paths: [String], to id: UUID) {
        update(id) { record in
            let existing = Set(record.pictures)
            let added = ArticleShareDraft.unique(paths).filter { !existing.contains($0) }
            guard !added.isEmpty else { return }
            let selected = record.selected ?? Set(record.pictures.prefix(9))
            record.selected = selected.union(added)
            record.pictures.append(contentsOf: added)
        }
    }
    func edit(_ draft: TuwenRecord.Draft, for id: UUID) { update(id) { $0.draft = draft } }

    private func update(_ id: UUID, _ change: (inout TuwenRecord) -> Void) {
        guard let index = records.firstIndex(where: { $0.id == id }) else { return }
        change(&records[index])
        persist()
    }

    func setConsent(_ allowed: Bool) {
        hasConsent = allowed
        startWorkers()
    }

    private func startWorkers() {
        guard active, let api, !scope.isEmpty else { return }
        let stamp = generation
        for record in records.reversed() where record.pending && (record.accepted || hasConsent) && workers[record.id] == nil {
            guard workers.count < 3 else { break }
            let id = record.id
            workers[id] = Task { [weak self] in
                guard let self else { return }
                await self.follow(id, api: api, stamp: stamp)
                guard self.generation == stamp else { return }
                self.workers[id] = nil
                self.startWorkers()
            }
        }
    }

    private func follow(_ id: UUID, api: API, stamp: UUID) async {
        var delay: UInt64 = 3
        while active, !Task.isCancelled, generation == stamp, let item = record(id), item.pending, item.accepted || hasConsent {
            // Once the first response is received, background polling is unnecessary.
            let assertion = item.accepted ? nil : TuwenSubmissionWindow()
            defer { assertion?.end() }
            do {
                let result = try await Tuwen.poll(api, item)
                assertion?.end()
                guard !Task.isCancelled, generation == stamp, record(id)?.requestID == item.requestID else { return }
                update(id) {
                    $0.accepted = true
                    $0.elapsed = result.elapsed
                    $0.step = result.step
                    $0.error = result.error
                    switch result.state {
                    case "done":
                        $0.images = result.images
                        $0.story = result.story
                        $0.copy = result.copy
                        $0.state = result.hasContent ? .done : .failed
                        if !result.hasContent { $0.error = "服务器没有返回结果，请重试。" }
                    case "error":
                        $0.state = .failed
                        if $0.error.isEmpty { $0.error = "处理失败，请重试。" }
                    default: $0.state = .running
                    }
                }
                delay = 3
            } catch {
                assertion?.end()
                guard !Task.isCancelled, generation == stamp, record(id)?.requestID == item.requestID else { return }
                if let apiError = error as? APIError, apiError.isUnauthorized {
                    active = false
                    onUnauthorized?()
                    return
                }
                switch error {
                case Tuwen.PollError.busy:
                    update(id) { $0.step = "等待服务器空位" }
                    delay = min(20, delay * 2)
                case Tuwen.PollError.unavailable, APIError.network:
                    update(id) { $0.step = item.accepted ? "等待联网同步进度" : "待联网提交" }
                    delay = min(20, delay * 2)
                default:
                    update(id) { $0.state = .failed; $0.error = error.localizedDescription }
                }
            }
            if !active || record(id)?.pending != true { return }
            do { try await Task.sleep(for: .seconds(delay)) }
            catch { return }
        }
    }
}


// Give the first request a chance to reach KPOS if the editor immediately locks the phone.
@MainActor
private final class TuwenSubmissionWindow {
    private var id: UIBackgroundTaskIdentifier = .invalid
    init() {
        id = UIApplication.shared.beginBackgroundTask(withName: "提交图文任务") { [weak self] in
            Task { @MainActor in self?.end() }
        }
    }
    func end() {
        guard id != .invalid else { return }
        UIApplication.shared.endBackgroundTask(id)
        id = .invalid
    }
}

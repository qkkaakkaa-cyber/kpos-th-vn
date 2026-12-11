import Foundation
import CryptoKit
import Network

struct WorkSimilarityMatch: Decodable, Identifiable {
    let id: String
    let title: String
    let uploader: String
    let uploadedAt: String
    let similarityPercent: Double
    let incomingKind: String?
    let reason: String?
    var percentage: String { String(format: "%.1f%%", similarityPercent) }
    var coverPath: String? { UUID(uuidString: id) == nil ? nil : "/works/\(id)/cover" }
}

struct WorkSimilarityCheck: Decodable {
    let threshold: Int
    let matches: [WorkSimilarityMatch]
    let confirmationToken: String?
    var valid: Bool {
        threshold == 80 && !matches.isEmpty && confirmationToken?.count == 64
        && matches.allSatisfy { $0.similarityPercent.isFinite && $0.similarityPercent > 80 && $0.similarityPercent <= 100 }
    }
    var message: String {
        matches.prefix(3).map { "《\($0.title)》约\($0.percentage)" }.joined(separator: "；")
    }
}

struct WorkSimilarityPrompt: Identifiable {
    let id = UUID()
    let title: String
    let check: WorkSimilarityCheck
}
import SwiftUI

// 「作品」：大家把剪好的成片交到 App，列表里看是谁、多久前传的，有权限的人直接分享。

struct WorkCheck: Codable, Hashable, Identifiable {
    let key: String
    let label: String
    let state: String          // pass / look / block / checking
    let note: String
    var criterion: String? = nil
    var id: String { key }
}

struct WorkReview: Codable, Hashable {
    let state: String
    let items: [WorkCheck]
    let note: String

    var title: String {
        switch state {
        case "pass": return "通过"
        case "look": return "需人工确认"
        case "block": return "不建议发"
        default: return "检查中"
        }
    }
}

struct WorkGrade: Codable, Hashable {
    let level: String          // 优 / 中 / 一般，没评出来是空
    let reason: String
    let edited: Bool
    var score: Int? = nil              // 系统打的百分制总分；旧作品没有
    var parts: [WorkScorePart]? = nil  // 四项明细：现场画面、时长、画质、逻辑清晰
    var rules: [WorkScoreRule]? = nil  // 打分规则，详情页点「?」看
    var rulesNote: String? = nil

    var scoreText: String? { score.map { "\($0) 分" } }
}

struct WorkScoreRule: Codable, Hashable, Identifiable {
    let key: String
    let label: String
    let max: Int
    let rule: String
    var id: String { key }
}

struct WorkScorePart: Codable, Hashable, Identifiable {
    let key: String
    let label: String
    let points: Int
    let max: Int
    var id: String { key }
}

struct WorkShare: Codable, Hashable, Sendable {
    let by: String
    let platform: String?
    let at: String?
    var mine: Bool? = nil
    var method: String? = nil
}

struct WorkShareHandoffs: Codable {
    static let storageKey = "works.shareHandoffs.v1"
    static let systemPendingPlatform = "系统分享"

    enum Status: String, Codable {
        case pending, shared
    }

    private struct Entry: Codable {
        let status: Status
        let at: Date
    }

    struct DouyinResult: Codable {
        let message: String
        let at: Date
    }

    private var works: [String: [String: Entry]] = [:]
    private var douyinResults: [String: DouyinResult]?

    init(data: Data) {
        if let saved = try? JSONDecoder().decode(Self.self, from: data) { self = saved }
    }

    func statuses(for key: String) -> [String: Status] {
        (works[key] ?? [:]).mapValues(\.status)
    }

    func sharedDates(for key: String) -> [String: Date] {
        (works[key] ?? [:]).filter { $0.value.status == .shared }.mapValues(\.at)
    }

    func pendingDates(for key: String) -> [String: Date] {
        (works[key] ?? [:]).filter { $0.value.status == .pending }.mapValues(\.at)
    }

    func douyinResult(for key: String, now: Date = Date()) -> DouyinResult? {
        guard let result = douyinResults?[key], result.at >= now.addingTimeInterval(-7 * 86_400) else { return nil }
        return result
    }

    mutating func setDouyinResult(_ message: String, key: String, now: Date = Date()) {
        let cutoff = now.addingTimeInterval(-7 * 86_400)
        var recent = (douyinResults ?? [:]).filter { $0.value.at >= cutoff }
        recent[key] = DouyinResult(message: message, at: now)
        douyinResults = recent
    }

    mutating func set(_ status: Status?, for platform: String, key: String, now: Date = Date()) {
        let cutoff = now.addingTimeInterval(-7 * 86_400)
        works = works.compactMapValues { entries in
            let active = entries.filter { $0.value.at >= cutoff }
            return active.isEmpty ? nil : active
        }
        var entries = works[key] ?? [:]
        entries[platform] = status.map { Entry(status: $0, at: now) }
        works[key] = entries.isEmpty ? nil : entries
    }

    func encoded() -> Data {
        (try? JSONEncoder().encode(self)) ?? Data()
    }
}

enum WorkAdoptionReason: String, CaseIterable, Identifiable {
    case poorQuality = "poor_quality"
    case duplicateContent = "duplicate_content"
    case oldNews = "old_news"
    case other

    var id: String { rawValue }

    var title: String {
        switch self {
        case .poorQuality: "画质不佳"
        case .duplicateContent: "内容重复"
        case .oldNews: "旧闻"
        case .other: "其他"
        }
    }
}

struct Work: Codable, Identifiable, Hashable {
    let id: String
    let title: String
    let uploader: String       // 打码工号，如 MK-66***33
    let mine: Bool
    let uploadedAt: String
    let minutesAgo: Int
    let daysLeft: Int
    let seconds: Int
    let landscape: Bool
    let tag: String
    let review: WorkReview
    let grade: WorkGrade
    var shares: [WorkShare]
    let videoBytes: Int
    var shareHandoffs: [WorkShare]? = nil
    var publicationRegistered: Bool? = nil
    var day: String? = nil
    var canShare: Bool? = nil
    var canCorrectPublication: Bool? = nil
    var points: WorkPoints? = nil
    var canEdit: Bool? = nil
    var canOpenManualEdit: Bool? = nil
    var pushed: Bool? = nil
    var made: String? = nil    // 平台剪辑 / 手工剪辑
    var notAdopted: Bool? = nil
    var notAdoptedReason: String? = nil
    var countedUpload: Bool? = nil
    var coverRevision: String? = nil
    var coverOverlaySeconds: Double? = nil
    var videoCoverEmbedded: Bool? = nil
    var canWithdraw: Bool? = nil
    var withdrawalBlockedReason: String? = nil
    var withdrawalMessage: String? {
        if !shares.isEmpty { return "该作品已发布，无法撤回。" }
        return withdrawalBlockedReason
    }

    var isNotAdopted: Bool { notAdopted == true }
    var countsInProfile: Bool { countedUpload ?? !isNotAdopted }
    var adoptionReason: WorkAdoptionReason? { notAdoptedReason.flatMap(WorkAdoptionReason.init(rawValue:)) }

    var ago: String {
        if minutesAgo < 1 { return "刚刚" }
        if minutesAgo < 60 { return "\(minutesAgo) 分钟前" }
        if minutesAgo < 1440 { return "\(minutesAgo / 60) 小时前" }
        return "\(minutesAgo / 1440) 天前"
    }

    var length: String { String(format: "%d:%02d", seconds / 60, seconds % 60) }
    /// 封面在检查完后会从原始画面换成带标题的系统封面，地址带上状态，图片缓存才会跟着换。
    var coverPath: String { "/works/\(id)/cover?v=\(review.state)-\(title.hashValue)-\(tag.hashValue)-\(coverRevision ?? "")" }
    var published: String? {
        guard let last = shares.last else { return nil }
        return "\(last.by) 发布到\(last.platform ?? "其他")"
    }
}

struct WorksPage: Codable {
    struct Mine: Codable {
        let today: Int
        let todayPublished: Int
        let todayFlagged: Int
        let week: Int
    }

    var works: [Work]
    let canShare: Bool
    let isAdmin: Bool
    let keepDays: Int
    let mine: Mine
    var automationDrafts: [Job]? = nil
}

enum WorksPageCache {
    static func key(account: String, newsroom: String, days: String, filter: String) -> String {
        "works-page|\(account)|\(newsroom)|\(days)|\(filter)"
    }

    static func removeWithdrawn(_ id: String, account: String, newsroom: String) {
        for days in ["1", "3", "7"] {
            for filter in ["all", "mine", "unpublished", "published", "not_adopted", "automatic"] {
                let scope = key(account: account, newsroom: newsroom, days: days, filter: filter)
                guard var page = WorkspaceOptionsCache.load(WorksPage.self, scope: scope, decoder: API.decoder),
                      page.works.contains(where: { $0.id == id }) else { continue }
                page.works.removeAll { $0.id == id }
                if let data = try? JSONEncoder().encode(page) {
                    WorkspaceOptionsCache.save(data, scope: scope)
                }
            }
        }
    }
}

/// 上传队列：选完就走。一次传一条；没网时等着，有网自动接着传；App 被关掉后再打开，没传完的还在。
@MainActor
final class WorksQueue: ObservableObject {
    static let shared = WorksQueue()

    enum Step: String, Codable { case waiting, uploading, done, failed }

    struct Item: Identifiable, Codable, Equatable {
        var id = UUID()
        let file: String            // 队列文件夹里的文件名
        let name: String?
        let seconds: Double
        let bytes: Int64
        let scope: String           // 哪个账号选的；换了账号不替别人传
        var step: Step = .waiting
        var note = ""
        var title: String? = nil
        var sourceDraftID: String? = nil
        var retryAfterInterruption: Bool? = nil

        var canResumeOnReconnect: Bool {
            guard step == .failed else { return false }
            if let retryAfterInterruption { return retryAfterInterruption }
            return [
                "网络未连接，请检查网络后重试。",
                "连接中断，请重试。",
                "连接服务器超时，请稍后重试。",
                "无法连接服务器，请检查网络或服务器地址。",
            ].contains(note)
                || note.hasPrefix("系统中断了这次上传（")
                || note.hasPrefix("素材已发出，但 ")
                || note.hasPrefix("服务器暂时不可用（")
        }
    }

    @Published private(set) var items: [Item] = []
    @Published private(set) var online = true
    /// 每传完一条加一，列表据此刷新。
    @Published private(set) var finished = 0

    private let monitor = NWPathMonitor()
    private var pumping = false
    private weak var activeSession: AppSession?
    private var connectionChanges = 0
    private var interfaces = Set<NWInterface.InterfaceType>()
    private static let key = "works.queue.v1"

    private static var folder: URL {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        let folder = base.appendingPathComponent("works-queue", isDirectory: true)
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        return folder
    }

    private init() {
        if let data = UserDefaults.standard.data(forKey: Self.key),
           let saved = try? JSONDecoder().decode([Item].self, from: data) {
            items = saved.filter { $0.step != .done && FileManager.default.fileExists(atPath: Self.folder.appendingPathComponent($0.file).path) }
                .map { item in
                    var item = item
                    if item.step == .uploading { item.step = .waiting }
                    return item
                }
        }
        monitor.pathUpdateHandler = { [weak self] path in
            let connected = path.status == .satisfied
            let available = Set([.wifi, .cellular, .wiredEthernet, .loopback, .other].filter(path.usesInterfaceType))
            Task { @MainActor in
                guard let self else { return }
                let reconnected = connected && (!self.online || self.interfaces != available)
                self.online = connected
                self.interfaces = available
                if reconnected, let session = self.activeSession {
                    self.resumeAfterInterruption(session: session)
                }
            }
        }
        monitor.start(queue: DispatchQueue(label: "works.queue.network"))
    }

    var active: Bool { items.contains { $0.step == .waiting || $0.step == .uploading } }

    func visible(for scope: String) -> [Item] { items.filter { $0.scope == scope } }

    /// 把选好的片子挪进队列自己的文件夹（临时目录会被系统清掉），然后开始传。
    func add(_ materials: [LocalMaterial], session: AppSession, title: String? = nil, sourceDraftID: String? = nil) -> Int {
        if let sourceDraftID, items.contains(where: { $0.sourceDraftID == sourceDraftID && $0.scope == session.accountScope && $0.step != .done }) {
            LocalStorage.delete(materials.map(\.fileURL))
            return 0
        }
        var failed = 0
        for material in materials {
            let name = UUID().uuidString + "." + (material.fileURL.pathExtension.isEmpty ? "mp4" : material.fileURL.pathExtension)
            let target = Self.folder.appendingPathComponent(name)
            do {
                try FileManager.default.moveItem(at: material.fileURL, to: target)
            } catch {
                guard (try? FileManager.default.copyItem(at: material.fileURL, to: target)) != nil else {
                    LocalStorage.delete([material.fileURL, target])
                    failed += 1
                    continue
                }
                LocalStorage.delete([material.fileURL])
            }
            var item = Item(file: name, name: material.originalFilename, seconds: material.duration,
                              bytes: material.fileSize == 0 ? Self.size(target) : material.fileSize,
                              scope: session.accountScope)
            item.title = title
            item.sourceDraftID = sourceDraftID
            items.append(item)
        }
        save()
        resume(session: session)
        return failed
    }

    func retry(_ id: UUID, session: AppSession) {
        guard let index = items.firstIndex(where: { $0.id == id }), items[index].step == .failed else { return }
        items[index].step = .waiting
        items[index].note = ""
        items[index].retryAfterInterruption = nil
        save()
        resume(session: session)
    }

    /// 只能拿掉还没开始传或者已经停下的；正在传的那条等它传完。
    func remove(_ id: UUID) {
        guard let index = items.firstIndex(where: { $0.id == id }), items[index].step != .uploading else { return }
        LocalStorage.delete([Self.folder.appendingPathComponent(items[index].file)])
        items.remove(at: index)
        save()
    }

    func clearDone() {
        items.removeAll { $0.step == .done }
        save()
    }

    func resume(session: AppSession) {
        activeSession = session
        guard !pumping else { return }
        pumping = true
        Task { @MainActor in
            defer { pumping = false }
            await pump(session: session)
        }
    }

    func resumeAfterInterruption(session: AppSession) {
        guard session.isLoggedIn else { return }
        if online {
            connectionChanges += 1
            let scope = session.accountScope
            let indices = items.indices.filter { items[$0].scope == scope && items[$0].canResumeOnReconnect }
            for index in indices {
                items[index].step = .waiting
                items[index].note = "正在接续上次上传…"
                items[index].retryAfterInterruption = nil
            }
            if !indices.isEmpty { save() }
        }
        resume(session: session)
    }

    private func pump(session: AppSession) async {
        while session.isLoggedIn,
              let index = items.firstIndex(where: { $0.step == .waiting && $0.scope == session.accountScope }) {
            let id = items[index].id
            let file = Self.folder.appendingPathComponent(items[index].file)
            guard FileManager.default.fileExists(atPath: file.path) else {
                set(id) { $0.step = .failed; $0.note = "手机上找不到这个视频了，请重新选。" }
                continue
            }
            if !online {
                set(id) { $0.note = "没有网络，有网后自动接着传" }
                try? await Task.sleep(nanoseconds: 2_000_000_000)
                continue
            }
            if session.uploadProgress != nil {
                // 别的上传（手工模式等）还在，或者停在那里等人处理：不抢，也不替人收掉。
                set(id) { $0.note = "等另一个上传结束" }
                try? await Task.sleep(nanoseconds: 2_000_000_000)
                continue
            }
            set(id) { $0.step = .uploading; $0.note = ""; $0.retryAfterInterruption = nil }
            let material = LocalMaterial(kind: .video, fileURL: file, thumbnail: nil, duration: items[index].seconds,
                                         originalFilename: items[index].name)
            let scope = items[index].scope
            let batch = id.uuidString
            let attemptConnection = connectionChanges
            session.importFinishedWork(material, title: items[index].title ?? "", queueID: id)
            var failure: String?
            var interrupted = false
            while session.accountScope == scope, let progress = session.uploadProgress, progress.submissionID == batch {
                if progress.cancelled { failure = "已取消"; break }
                if let reason = progress.failure {
                    failure = reason
                    interrupted = progress.interrupted
                    break
                }
                try? await Task.sleep(nanoseconds: 500_000_000)
            }
            if let failure {
                session.clearStoppedUpload()
                if interrupted && !online {
                    set(id) { $0.step = .waiting; $0.note = "没有网络，有网后自动接着传" }
                } else if interrupted && connectionChanges != attemptConnection {
                    set(id) { $0.step = .waiting; $0.note = "正在接续上次上传…" }
                } else {
                    set(id) { $0.step = .failed; $0.note = failure; $0.retryAfterInterruption = interrupted }
                }
            } else if session.completedWorkUpload == batch {
                if let draftID = items.first(where: { $0.id == id })?.sourceDraftID {
                    WorkLocalDrafts.shared.remove(draftID, scope: scope)
                }
                set(id) { $0.step = .done; $0.note = "已传完，系统正在起标题、做封面" }
                LocalStorage.delete([file])
                finished += 1
            } else {
                set(id) { $0.step = .waiting; $0.note = "" }
            }
        }
    }

    private func set(_ id: UUID, _ change: (inout Item) -> Void) {
        guard let index = items.firstIndex(where: { $0.id == id }) else { return }
        var item = items[index]
        change(&item)
        if item != items[index] {
            items[index] = item
            save()
        }
    }

    private func save() {
        if let data = try? JSONEncoder().encode(items) { UserDefaults.standard.set(data, forKey: Self.key) }
    }

    private static func size(_ url: URL) -> Int64 {
        ((try? FileManager.default.attributesOfItem(atPath: url.path)[.size]) as? NSNumber)?.int64Value ?? 0
    }
}

/// Deliberate local drafts live outside the 72-hour work video cache.
@MainActor final class WorkLocalDrafts: ObservableObject {
    static let shared = WorkLocalDrafts()
    struct Entry: Codable, Identifiable {
        let id: String
        let scope: String
        var work: Work
        var title: String
        let savedAt: Date
        var withdrawn = false
        var seconds: Double
        var bytes: Int64
        var file = "video.mp4"
    }
    @Published private(set) var entries: [Entry] = []
    private var root: URL {
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("WorkDrafts", isDirectory: true)
    }
    private func account(_ scope: String) -> URL {
        let key = SHA256.hash(data: Data(scope.utf8)).map { String(format: "%02x", $0) }.joined()
        return root.appendingPathComponent(key, isDirectory: true)
    }
    private func folder(_ entry: Entry) -> URL { account(entry.scope).appendingPathComponent(entry.id, isDirectory: true) }
    func video(_ entry: Entry) -> URL { folder(entry).appendingPathComponent(entry.file) }
    func visible(_ scope: String) -> [Entry] { entries.filter { $0.scope == scope }.sorted { $0.savedAt > $1.savedAt } }
    func reload(_ scope: String) {
        let directories = (try? FileManager.default.contentsOfDirectory(at: account(scope), includingPropertiesForKeys: nil)) ?? []
        let found = directories.compactMap { directory -> Entry? in
            guard let data = try? Data(contentsOf: directory.appendingPathComponent("draft.json")),
                  let entry = try? JSONDecoder().decode(Entry.self, from: data), entry.scope == scope,
                  entry.id == directory.lastPathComponent else { return nil }
            return entry
        }
        entries.removeAll { $0.scope == scope }
        entries += found
    }
    private func write(_ entry: Entry) throws {
        var directory = folder(entry)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        var values = URLResourceValues(); values.isExcludedFromBackup = true
        try directory.setResourceValues(values)
        try JSONEncoder().encode(entry).write(to: directory.appendingPathComponent("draft.json"),
            options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
        entries.removeAll { $0.id == entry.id && $0.scope == entry.scope }
        entries.append(entry)
    }
    func save(work: Work, scope: String, video source: URL, seconds: Double) throws -> Entry {
        if let previous = visible(scope).first(where: { $0.id == work.id }) { return previous }
        let entry = Entry(id: work.id, scope: scope, work: work, title: work.title, savedAt: .now,
                          seconds: seconds, bytes: Int64(work.videoBytes))
        try FileManager.default.createDirectory(at: folder(entry), withIntermediateDirectories: true)
        let target = video(entry)
        if FileManager.default.fileExists(atPath: target.path) { try FileManager.default.removeItem(at: target) }
        do {
            try FileManager.default.copyItem(at: source, to: target)
            guard ((try target.resourceValues(forKeys: [.fileSizeKey])).fileSize ?? 0) == work.videoBytes else {
                throw APIError.network("草稿视频没有保存完整，原作品未撤回。")
            }
            try write(entry)
        } catch {
            try? FileManager.default.removeItem(at: folder(entry))
            throw error
        }
        return entry
    }
    func update(_ entry: Entry) throws { try write(entry) }
    func remove(_ id: String, scope: String) {
        guard let entry = entries.first(where: { $0.id == id && $0.scope == scope }) else { return }
        do {
            try FileManager.default.removeItem(at: folder(entry))
            entries.removeAll { $0.id == id && $0.scope == scope }
        } catch { return }
    }
    func replace(_ entry: Entry, material: LocalMaterial) throws {
        var changed = entry
        let name = UUID().uuidString + "." + (material.fileURL.pathExtension.isEmpty ? "mp4" : material.fileURL.pathExtension)
        let target = folder(entry).appendingPathComponent(name)
        try FileManager.default.copyItem(at: material.fileURL, to: target)
        changed.file = name; changed.seconds = material.duration; changed.bytes = material.fileSize
        do { try write(changed) } catch { try? FileManager.default.removeItem(at: target); throw error }
        try? FileManager.default.removeItem(at: video(entry))
    }
}

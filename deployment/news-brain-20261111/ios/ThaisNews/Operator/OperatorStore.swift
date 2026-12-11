//
//  OperatorStore.swift
//  KPOS · 审核账户（操作员）
//
//  页面状态和操作。所有规则以服务端为准，这里只负责调用接口和刷新。
//

import Foundation
import SwiftUI

@MainActor
final class OperatorStore: ObservableObject {
    @Published private(set) var works: [OperatorWork] = []
    @Published private(set) var profile = OperatorProfile(name: "", language: nil)
    @Published private(set) var platforms: [PublishPlatform] = []
    @Published private(set) var isLoading = false
    @Published var errorText: String?
    @Published var toast: String?

    let api: OperatorAPI
    let l10n: OperatorL10n

    init(api: OperatorAPI, l10n: OperatorL10n) {
        self.api = api
        self.l10n = l10n
    }

    func work(_ id: String) -> OperatorWork? { works.first { $0.id == id } }
    func count(_ status: WorkStatus) -> Int { works.filter { $0.status == status }.count }

    /// 启动：先取用户资料里的语言，再取作品
    func start() async {
        if let me = try? await api.me() {
            profile = me
            if let language = me.language { l10n.use(language) }
        }
        await reload()
    }

    func reload() async {
        isLoading = works.isEmpty
        defer { isLoading = false }
        do {
            works = try await api.works()
            platforms = try await api.platforms()
        } catch { errorText = l10n.message(for: error) }
    }

    /// 执行一个操作，成功后刷新列表。返回是否成功。
    @discardableResult
    private func run(toastKey: String? = nil, _ action: () async throws -> Void) async -> Bool {
        do {
            try await action()
            errorText = nil
            await reload()
            if let toastKey { show(l10n.t(toastKey)) }
            return true
        } catch {
            errorText = l10n.message(for: error)
            return false
        }
    }

    func show(_ text: String) {
        toast = text
        Task {
            try? await Task.sleep(nanoseconds: 2_000_000_000)
            if toast == text { toast = nil }
        }
    }

    func setLanguage(_ language: AppLanguage) async {
        await run { try await api.setLanguage(language) ; l10n.use(language) }
        show(l10n.t("toast.langSaved"))
    }

    func approve(_ id: String, checks: [Bool]) async -> Bool {
        await run { try await api.approve(workID: id, checks: checks) }
    }

    func reject(_ id: String, reasons: [Int], note: String) async -> Bool {
        await run(toastKey: "toast.rejected") { try await api.reject(workID: id, reasons: reasons, note: note) }
    }

    func publish(_ id: String, platforms: [String], caption: String, scheduleAt: Date?) async -> Bool {
        await run(toastKey: "toast.submitted") {
            try await api.publish(workID: id, platforms: platforms, caption: caption, scheduleAt: scheduleAt)
        }
    }

    func cancel(_ id: String, _ publishID: String) async {
        await run(toastKey: "toast.canceled") { try await api.cancelPublish(workID: id, publishID: publishID) }
    }

    func retry(_ id: String, _ publishID: String) async {
        await run { try await api.retryPublish(workID: id, publishID: publishID) }
    }

    func markDone(_ id: String, _ publishID: String, link: String) async {
        let trimmed = link.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { show(l10n.t("toast.needLink")); return }
        await run(toastKey: "toast.logged") {
            try await api.markManualDone(workID: id, publishID: publishID, link: trimmed)
        }
    }
}

// MARK: - 预览和联调用的假接口

#if DEBUG
/// 只用于 Xcode 预览和没有后端时的联调，不要打进正式包。
actor MockOperatorAPI: OperatorAPI {
    func platforms() async throws -> [PublishPlatform] { PublishPlatform.all }
    private var profile = OperatorProfile(name: "操作员 A", language: nil)
    private var seq = 0
    private var store: [OperatorWork] = {
        func w(_ id: String, _ title: String, _ type: WorkType, _ labeled: Bool, _ who: String, _ sec: Int, _ status: WorkStatus) -> OperatorWork {
            OperatorWork(id: id, title: title, type: type, labeled: labeled, uploader: who,
                         uploadedAt: Date().addingTimeInterval(-3600), seconds: sec, status: status,
                         caption: "", rejectReasons: [], rejectNote: "", publishes: [])
        }
        return [
            w("w1", "[示例] 快讯作品标题", .flash, true, "编辑 A", 48, .pending),
            w("w2", "[示例] 一分钟看懂作品标题", .explain, true, "编辑 B", 58, .pending),
            w("w3", "[示例] 深度解析作品标题", .deep, true, "编辑 A", 156, .pending),
            w("w4", "[示例] 非新闻类快讯（不加标签）", .flash, false, "编辑 C", 41, .approved),
        ]
    }()

    private func index(_ id: String) throws -> Int {
        guard let i = store.firstIndex(where: { $0.id == id }) else { throw OperatorError.generic }
        return i
    }

    func me() async throws -> OperatorProfile { profile }
    func setLanguage(_ language: AppLanguage) async throws { profile.language = language }
    func works() async throws -> [OperatorWork] { store }

    func approve(workID: String, checks: [Bool]) async throws {
        let i = try index(workID)
        guard store[i].status == .pending else { throw OperatorError(code: "onlyPendingApprove") }
        guard !checks.isEmpty, checks.allSatisfy({ $0 }) else { throw OperatorError(code: "checksIncomplete") }
        store[i].status = .approved
    }

    func reject(workID: String, reasons: [Int], note: String) async throws {
        let i = try index(workID)
        guard store[i].status == .pending else { throw OperatorError(code: "onlyPendingReject") }
        guard !reasons.isEmpty || !note.trimmingCharacters(in: .whitespaces).isEmpty else { throw OperatorError(code: "needReason") }
        store[i].status = .rejected
        store[i].rejectReasons = reasons
        store[i].rejectNote = note
    }

    func publish(workID: String, platforms: [String], caption: String, scheduleAt: Date?) async throws {
        let i = try index(workID)
        guard store[i].status == .approved || store[i].status == .published else { throw OperatorError(code: "notApproved") }
        guard !platforms.isEmpty else { throw OperatorError(code: "needPlatform") }
        for id in platforms {
            guard let p = PublishPlatform.all.first(where: { $0.id == id }) else { throw OperatorError.generic }
            if let max = p.maxSeconds, store[i].seconds > max {
                throw OperatorError(code: "platTooLong", params: ["p": id, "n": String(max)])
            }
        }
        store[i].caption = caption
        for id in platforms {
            let p = PublishPlatform.all.first { $0.id == id }!
            seq += 1
            let state: PublishState = p.mode == .manual ? .manual : (scheduleAt == nil ? .done : .scheduled)
            let record = PublishRecord(id: "p\(seq)", platform: id, state: state, at: scheduleAt ?? (p.mode == .auto ? Date() : nil), link: "")
            store[i].publishes.removeAll { $0.platform == id }
            store[i].publishes.append(record)
        }
        store[i].status = .published
    }

    func cancelPublish(workID: String, publishID: String) async throws {
        let i = try index(workID)
        store[i].publishes.removeAll { $0.id == publishID }
        if store[i].publishes.isEmpty { store[i].status = .approved }
    }

    func retryPublish(workID: String, publishID: String) async throws {
        let i = try index(workID)
        guard let j = store[i].publishes.firstIndex(where: { $0.id == publishID }) else { return }
        store[i].publishes[j].state = .done
        store[i].publishes[j].at = Date()
    }

    func markManualDone(workID: String, publishID: String, link: String) async throws {
        let i = try index(workID)
        guard link.lowercased().hasPrefix("http") else { throw OperatorError(code: "badLink") }
        guard let j = store[i].publishes.firstIndex(where: { $0.id == publishID }) else { return }
        store[i].publishes[j].state = .done
        store[i].publishes[j].at = Date()
        store[i].publishes[j].link = link
    }

    func videoURL(workID: String) async throws -> URL? { nil }
}
#endif

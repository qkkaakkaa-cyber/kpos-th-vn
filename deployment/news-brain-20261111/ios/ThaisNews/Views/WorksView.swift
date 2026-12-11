import AVKit
import CryptoKit
import OSLog
import PhotosUI
import SwiftUI

struct WorkSimilaritySheet: View {
    let prompt: WorkSimilarityPrompt
    let continueUpload: () -> Void
    let cancelUpload: () -> Void

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Text("发现相似作品").font(NewsFonts.headline)
                Spacer()
                Button("取消", action: cancelUpload).font(NewsFonts.subheadline)
            }
            .padding(20)
            Divider()
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    Text(prompt.title).font(NewsFonts.subheadline.weight(.semibold))
                    Text("这条作品与以下作品的画面相似度超过80%，是否仍然上传？")
                        .font(NewsFonts.body)
                    ForEach(prompt.check.matches) { match in
                        HStack(alignment: .top, spacing: 12) {
                            if let path = match.coverPath {
                                AuthImage(path: path, maxSide: 300)
                                    .frame(width: 74, height: 100).clipped().clipShape(RoundedRectangle(cornerRadius: 8))
                            }
                            VStack(alignment: .leading, spacing: 6) {
                                Text(match.title).font(NewsFonts.subheadline.weight(.semibold))
                                Text("\(match.uploader) · \(Format.relative(match.uploadedAt))")
                                    .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                                Text("画面相似度约 \(match.percentage)")
                                    .font(NewsFonts.subheadline.weight(.bold)).foregroundStyle(Theme.cautionInk)
                                if let reason = match.reason {
                                    Text(reason).font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                                }
                            }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    Text("图片类重复超过80%，或已有现场视频后再传相似图片类，会提醒确认。已有图片类后再传现场视频可正常上传。通用台标、底板和片尾不参与图片比对。确认后才正式提交。")
                        .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                }
                .padding(20)
            }
            Divider()
            HStack(spacing: 12) {
                Button("取消上传", action: cancelUpload).buttonStyle(OutlineButtonStyle(height: 48))
                Button("仍然上传", action: continueUpload).buttonStyle(PrimaryButtonStyle())
            }
            .padding(20)
        }
        .presentationDetents([.medium, .large])
    }
}

/// 作品：大家上传的成片。员工只做一件事——选片；标题、封面、检查、评分都由系统做。
struct WorksView: View {
    @EnvironmentObject private var session: AppSession
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.horizontalSizeClass) private var sizeClass
    @ObservedObject private var queue = WorksQueue.shared
    @ObservedObject private var drafts = WorkLocalDrafts.shared
    @State private var page: WorksPage?
    @State private var pageCacheScope = ""
    @State private var days = "7"
    @State private var show = "all"
    @AppStorage(WorksLayout.storageKey) private var layout: WorksLayout = WorksLayout.fallback
    @State private var loading = false
    @State private var loadID = UUID()
    @State private var pointsRefreshID = UUID()
    @State private var boardVisible = false
    @State private var error: String?
    @State private var uploading = false
    @State private var managingSharers = false
    @State private var showingDrafts = false
    @State private var automationBadge: (scope: String, count: Int)?

    private let ranges = [ChipBar.Item(id: "1", name: "今天"), ChipBar.Item(id: "3", name: "3 天内"),
                          ChipBar.Item(id: "7", name: "7 天内")]
    private let filters = [ChipBar.Item(id: "all", name: "全部"), ChipBar.Item(id: "mine", name: "我的"),
                           ChipBar.Item(id: "unpublished", name: "未发布"), ChipBar.Item(id: "published", name: "已发布"),
                           ChipBar.Item(id: "not_adopted", name: "未采纳")]

    private var usesGroupedLayout: Bool { session.newsroom == .thailand || session.newsroom == .vietnam }
    private var visibleFilters: [ChipBar.Item] {
        session.newsroom == .vietnam ? filters.filter { $0.id != "not_adopted" } : filters
    }

    var body: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 14) {
                if sizeClass != .regular, session.militaryUpdatesEnabled {
                    NavigationLink {
                        MilitaryUpdatesView()
                    } label: {
                        Label("军事更新记录", systemImage: "shield.lefthalf.filled")
                    }
                    .buttonStyle(SoftButtonStyle())
                }
                if session.newsroom == .thailand {
                    WorksUploader(direct: true)
                } else {
                    Button { uploading = true } label: {
                        Label("上传作品", systemImage: "arrow.up.circle.fill")
                    }
                    .buttonStyle(PrimaryButtonStyle())
                }

                if session.newsroom == .thailand, session.user?.employeeId == "MK-6661986" {
                    NavigationLink {
                        GouziAssistantHistoryView()
                    } label: {
                        Label("狗子助手记录", systemImage: "list.bullet.rectangle")
                    }
                    .buttonStyle(SoftButtonStyle())
                }
                let localCount = drafts.visible(session.accountScope).count
                if session.newsroom == .thailand {
                    HStack(spacing: 8) {
                        localDraftsButton(count: localCount)
                        NavigationLink {
                            AutomationWorksInbox()
                        } label: {
                            VStack(spacing: 3) {
                                Label("自动推送", systemImage: "tray.full")
                                Text(pendingAutomationLabel).font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                            }
                            .padding(.vertical, 4)
                        }
                        .buttonStyle(SoftButtonStyle())
                        .accessibilityIdentifier("automation-inbox")
                    }
                } else if localCount > 0 {
                    localDraftsButton(count: localCount)
                }
                let mine = queue.visible(for: session.accountScope)
                if !mine.isEmpty { WorksQueueCard(items: mine) }

                if session.newsroom == .thailand {
                    WorkPointsSummaryCard(refreshID: pointsRefreshID)
                }
                if session.newsroom != .thailand, let counts = page?.mine {
                    // 点这张卡进「我的主页」。
                    NavigationLink(value: WorkProfileRoute(workID: nil)) {
                    HStack {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("我今天计入").font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                            Text("\(counts.today) 个作品").font(NewsFonts.system(size: 22, weight: .heavy))
                        }
                        Spacer()
                        VStack(alignment: .trailing, spacing: 2) {
                            Text("已发布 \(counts.todayPublished) · 检查没过 \(counts.todayFlagged)")
                            Text("近 7 天共 \(counts.week) 个")
                            Text("我的主页 ›").fontWeight(.semibold).foregroundStyle(Theme.brand)
                        }
                        .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                    }
                    .padding(14)
                    .background(Theme.card, in: RoundedRectangle(cornerRadius: 12))
                    .overlay(RoundedRectangle(cornerRadius: 12).stroke(Theme.cardLine))
                    .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityHint("打开我的主页")
                }

                ChipBar(items: ranges, selection: $days)
                if usesGroupedLayout {
                    HStack(alignment: .center, spacing: 8) {
                        ChipBar(items: visibleFilters, selection: $show)
                        WorksLayoutToggle(layout: $layout)
                    }
                } else {
                    ChipBar(items: visibleFilters, selection: $show)
                }

                if let error {
                    HStack(alignment: .center, spacing: 12) {
                        Text(error)
                            .font(NewsFonts.subheadline)
                            .foregroundStyle(Theme.cautionInk)
                            .frame(maxWidth: .infinity, alignment: .leading)
                        Button(loading ? "刷新中…" : "重试") {
                            Task { await load() }
                        }
                        .buttonStyle(SoftButtonStyle())
                        .disabled(loading)
                    }
                }
                if let page {
                    let visibleWorks = page.works.filter {
                        show != "unpublished" || ($0.shares.isEmpty && (session.newsroom != .thailand || !$0.isNotAdopted))
                    }
                    if visibleWorks.isEmpty {
                        Text(show == "all" ? "这段时间还没有人上传作品。" : "没有符合条件的作品。")
                            .font(NewsFonts.subheadline).foregroundStyle(Theme.inkMuted)
                            .frame(maxWidth: .infinity).padding(.vertical, 40)
                    }
                    ForEach(groups(visibleWorks)) { group in
                        Text(show == "not_adopted" ? "\(group.day) · \(group.works.count) 个未采纳"
                             : "\(group.day) · \(group.works.filter { !$0.isNotAdopted }.count) 个计入总数")
                            .font(NewsFonts.caption.weight(.bold)).foregroundStyle(Theme.inkMuted)
                        if usesGroupedLayout {
                            WorksGroupView(works: group.works, layout: layout,
                                           linksUploader: session.newsroom == .vietnam)
                        } else {
                            ForEach(group.works) { work in
                                WorkRow(work: work, linksUploader: true)
                                Divider()
                            }
                        }
                    }
                } else if loading {
                    ProgressView().frame(maxWidth: .infinity).padding(.vertical, 40)
                }
            }
            .padding(16)
        }
        .navigationTitle("作品")
        .toolbar {
            if page?.isAdmin == true {
                ToolbarItem(placement: .topBarTrailing) {
                    Button("分享权限") { managingSharers = true }
                }
                if session.newsroom == .thailand {
                    ToolbarItem(placement: .topBarTrailing) {
                        NavigationLink("积分审核") { WorkPointsView(admin: true) }
                    }
                }
            }
        }
        .navigationDestination(for: Work.self) { work in
            WorkDetailView(work: work) { await load() }
        }
        .navigationDestination(for: WorkProfileRoute.self) { route in
            WorkProfileView(route: route)
        }
        .refreshable {
            async let works: Void = load()
            async let badge: Void = refreshAutomationBadge()
            _ = await (works, badge)
        }
        .onAppear { boardVisible = true }
        .onDisappear { boardVisible = false }
        .onReceive(session.withdrawnWorks) { id in
            page?.works.removeAll { $0.id == id }
        }
        .task(id: "\(session.accountScope)|\(session.selectedTab)|\(days)|\(show)|\(queue.finished)|\(session.worksRevision)|\(scenePhase)|\(boardVisible)") {
            guard session.selectedTab == "works", scenePhase == .active, boardVisible else { return }
            await load()
        }
        .task(id: "\(session.accountScope)|\(session.selectedTab)|\(scenePhase)|\(boardVisible)") {
            guard session.selectedTab == "works", scenePhase == .active, boardVisible else { return }
            drafts.reload(session.accountScope)
            queue.resume(session: session)
            await refreshAutomationBadge()
            var ticks = 0
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 15_000_000_000)
                guard !Task.isCancelled else { break }
                ticks += 1
                if ticks.isMultiple(of: 4) { await refreshAutomationBadge() }
                guard !loading else { continue }
                if queue.active || page?.works.contains(where: {
                    $0.review.state == "checking" || (page?.canShare == false && $0.mine && $0.published == nil)
                }) == true {
                    await load()
                } else if session.newsroom == .thailand, queue.online, ticks.isMultiple(of: 2) {
                    await load(quiet: true)
                }
            }
        }
        .sheet(isPresented: $uploading) { WorksUploader() }
        .sheet(isPresented: $managingSharers, onDismiss: { Task { await load() } }) {
            WorkSharersView()
        }
        .sheet(isPresented: $showingDrafts, onDismiss: { Task { await load() } }) {
            WorkLocalDraftsView()
        }
        .onChange(of: session.accountScope) { _, scope in
            if session.newsroom == .vietnam, show == "not_adopted" { show = "all" }
            drafts.reload(scope)
        }
    }

    private func localDraftsButton(count: Int) -> some View {
        Button { showingDrafts = true } label: {
            Label(count == 0 ? "本地草稿" : "本地草稿（\(count)）", systemImage: "doc.text")
        }
        .buttonStyle(SoftButtonStyle())
    }

    private var pendingAutomationLabel: String {
        guard let badge = automationBadge, badge.scope == session.accountScope else { return "待审核" }
        return "\(badge.count) 条待审核"
    }

    @MainActor private func refreshAutomationBadge() async {
        guard session.newsroom == .thailand else { return }
        let scope = session.accountScope
        guard let response = try? await automationWorks(session, days: "1"),
              scope == session.accountScope, !Task.isCancelled else { return }
        automationBadge = (scope, response.automationDrafts?.filter(\.awaitsAutomationReview).count ?? 0)
    }

    private struct DayGroup: Identifiable {
        let day: String
        let works: [Work]
        var id: String { day }
    }

    private func groups(_ works: [Work]) -> [DayGroup] {
        var order: [String] = []
        var byDay: [String: [Work]] = [:]
        for work in works {
            let day = work.day ?? String(work.uploadedAt.prefix(10))
            if byDay[day] == nil { order.append(day) }
            byDay[day, default: []].append(work)
        }
        let today = Format.reportDay(Date())
        return order.map { DayGroup(day: $0 == today ? "今天 · \($0)" : $0, works: byDay[$0] ?? []) }
    }

    @MainActor private func load(quiet: Bool = false) async {
        let id = UUID()
        loadID = id
        if !quiet { pointsRefreshID = id }
        let revision = session.worksRevision
        let scope = session.accountScope
        let selectedDays = days
        let selectedFilter = show
        let cacheScope = WorksPageCache.key(account: scope, newsroom: session.newsroom.rawValue,
                                           days: selectedDays, filter: selectedFilter)
        if pageCacheScope != cacheScope {
            page = WorkspaceOptionsCache.load(WorksPage.self, scope: cacheScope, decoder: API.decoder)
            pageCacheScope = cacheScope
        }
        loading = true
        defer { if loadID == id { loading = false } }
        func isCurrent() -> Bool {
            !Task.isCancelled && loadID == id && scope == session.accountScope &&
                days == selectedDays && show == selectedFilter && revision == session.worksRevision
        }
        do {
            let fresh: WorksPage = try await session.api.get("/works", query: [
                URLQueryItem(name: "days", value: selectedDays),
                URLQueryItem(name: "show", value: selectedFilter)],
                timeout: 15, retryOnConnectionFailure: true)
            guard isCurrent() else { return }
            if quiet, page?.works.map(\.id) != fresh.works.map(\.id) {
                pointsRefreshID = id
            }
            page = fresh
            if let data = try? JSONEncoder().encode(fresh) { WorkspaceOptionsCache.save(data, scope: cacheScope) }
            error = nil
        } catch APIError.cancelled {
            return
        } catch is CancellationError {
            return
        } catch {
            guard isCurrent(), !quiet else { return }
            self.error = "作品列表刷新失败。\(session.message(for: error))"
        }
    }
}

@MainActor private func automationWorks(_ session: AppSession, days: String) async throws -> WorksPage {
    try await session.api.get("/works", query: [
        URLQueryItem(name: "days", value: days), URLQueryItem(name: "show", value: "automatic")
    ], timeout: 15, retryOnConnectionFailure: true)
}

private extension Job {
    var awaitsAutomationReview: Bool { state == "review" && needsAutomationTakeover }
}

private struct AutomationWorksInbox: View {
    @EnvironmentObject private var session: AppSession
    @State private var page: WorksPage?
    @State private var error: String?
    @State private var visible = false

    var body: some View {
        List {
            if let error {
                Button(error + " 点此重试。") { Task { await load() } }
            } else if let page {
                let drafts = (page.automationDrafts ?? []).filter { $0.authorAbandoned != true }
                Section("待审核") {
                    let pending = drafts.filter(\.awaitsAutomationReview)
                    if pending.isEmpty { Text("暂无待审核稿件。").foregroundStyle(Theme.inkMuted) }
                    draftRows(pending)
                }
                let other = drafts.filter { !$0.awaitsAutomationReview }
                if !other.isEmpty {
                    Section("其他自动稿件") { draftRows(other) }
                }
                if !page.works.isEmpty {
                    Section("已推送成片") {
                        ForEach(page.works) { work in
                            NavigationLink {
                                WorkDetailView(work: work) { await load() }
                            } label: {
                                Text(work.title).font(NewsFonts.body.weight(.semibold))
                            }
                        }
                    }
                }
            } else {
                ProgressView().frame(maxWidth: .infinity)
            }
        }
        .navigationTitle("自动推送")
        .navigationBarTitleDisplayMode(.inline)
        .onAppear { visible = true }
        .onDisappear { visible = false }
        .task(id: "\(visible)|\(session.accountScope)|\(session.worksRevision)") {
            if visible { await load() }
        }
        .refreshable { await load() }
    }

    private func draftRows(_ drafts: [Job]) -> some View {
        ForEach(drafts) { draft in
            NavigationLink {
                JobDetailView(jobID: draft.id, initial: draft)
            } label: {
                JobRow(job: draft)
            }
        }
    }

    @MainActor private func load() async {
        let scope = session.accountScope
        do {
            let fresh = try await automationWorks(session, days: "7")
            guard scope == session.accountScope, !Task.isCancelled else { return }
            page = fresh
            error = nil
        } catch where scope == session.accountScope && !Task.isCancelled {
            self.error = session.message(for: error)
        } catch { }
    }
}

struct MilitaryUpdatesView: View {
    @EnvironmentObject private var session: AppSession
    @State private var works: [Work]?
    @State private var error: String?

    var body: some View {
        ScrollView {
            Group {
                if let error {
                    VStack(spacing: 12) {
                        Text(error).foregroundStyle(Theme.inkMuted)
                        Button("重试") { Task { await load() } }.buttonStyle(SoftButtonStyle())
                    }
                } else if let works {
                    if works.isEmpty {
                        Text("最近 7 天没有已发布的军事作品。").foregroundStyle(Theme.inkMuted)
                    } else {
                        WorksGroupView(works: works, layout: .list)
                    }
                } else {
                    ProgressView()
                }
            }
            .frame(maxWidth: .infinity)
            .padding(16)
        }
        .navigationTitle("军事更新记录")
        .navigationDestination(for: Work.self) { work in
            WorkDetailView(work: work) { await load() }
        }
        .task(id: session.accountScope) { await load() }
        .refreshable { await load() }
    }

    @MainActor private func load() async {
        let scope = session.accountScope
        guard session.militaryUpdatesEnabled else { return }
        do {
            let page: WorksPage = try await session.api.get("/works", query: [
                URLQueryItem(name: "days", value: "7"),
                URLQueryItem(name: "show", value: "military_published")
            ])
            guard !Task.isCancelled, scope == session.accountScope else { return }
            works = page.works
            error = nil
        } catch {
            guard !Task.isCancelled, scope == session.accountScope else { return }
            works = nil
            self.error = session.message(for: error)
        }
    }
}

private struct WorkSharersView: View {
    private struct Staff: Codable { let employees: [String] }
    @EnvironmentObject private var session: AppSession
    @Environment(\.dismiss) private var dismiss
    @State private var codes = ""
    @State private var loaded = false
    @State private var saving = false
    @State private var error: String?

    var body: some View {
        NavigationStack {
            Form {
                Section("可分享作品的员工工号") {
                    TextEditor(text: $codes)
                        .textInputAutocapitalization(.characters)
                        .autocorrectionDisabled()
                        .frame(minHeight: 120)
                        .disabled(!loaded || saving)
                        .accessibilityLabel("员工工号")
                }
                Text("每行一个工号。删除工号并保存即可取消权限。")
                    .font(NewsFonts.caption)
                if let error { Text(error).foregroundStyle(Theme.cautionInk) }
            }
            .navigationTitle("分享权限")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("关闭") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("保存") { Task { await save() } }.disabled(!loaded || saving)
                }
            }
        }
        .task {
            do {
                let data: Staff = try await session.api.get("/works/sharers")
                codes = data.employees.joined(separator: "\n")
                loaded = true
            } catch { self.error = session.message(for: error) }
        }
    }

    @MainActor private func save() async {
        saving = true
        defer { saving = false }
        do {
            let employees = codes.split(whereSeparator: { $0.isWhitespace || $0 == "," || $0 == "，" })
                .map { code -> String in
                    let text = String(code)
                    return code.count == 7 && code.allSatisfy { $0.isASCII && $0.isNumber } ? "MK-" + text : text
                }
            let _: Staff = try await session.api.put("/works/sharers", Staff(employees: employees))
            dismiss()
        } catch { self.error = session.message(for: error) }
    }
}

private struct WorkPill: View {
    let text: String
    let ink: Color
    let fill: Color

    var body: some View {
        Text(text).font(NewsFonts.caption2.weight(.bold))
            .padding(.horizontal, 8).padding(.vertical, 2)
            .foregroundStyle(ink).background(fill, in: Capsule())
    }
}

private extension WorkReview {
    var pill: WorkPill { WorkPill(text: title, ink: ink, fill: fill) }
    var ink: Color { WorkColors.ink(state) }
    var fill: Color { WorkColors.fill(state) }
}

private enum WorkColors {
    static func ink(_ state: String) -> Color {
        switch state {
        case "pass": return Theme.accentInk
        case "look": return Theme.cautionInk
        case "block": return Theme.rise
        default: return Theme.inkMuted
        }
    }

    static func fill(_ state: String) -> Color {
        switch state {
        case "pass": return Theme.accentSoft
        case "look": return Theme.cautionSoft
        case "block": return Theme.rise.opacity(0.12)
        default: return Theme.line.opacity(0.6)
        }
    }

    /// 百分制分数，颜色跟等级走：「86 分」。
    static func score(_ text: String, level: String) -> WorkPill {
        let base = grade(level)
        return WorkPill(text: text, ink: base.ink, fill: base.fill)
    }

    static func grade(_ level: String) -> WorkPill {
        switch level {
        case "优": return WorkPill(text: "优", ink: Theme.accentInk, fill: Theme.accentSoft)
        case "中": return WorkPill(text: "中", ink: Theme.brandDeep, fill: Theme.brandSoft)
        default: return WorkPill(text: level, ink: Theme.inkMuted, fill: Theme.line.opacity(0.6))
        }
    }
}

/// 个人主页（WorkProfileView.swift）也用这一行，所以不是 private。
struct WorkRow: View {
    let work: Work
    var linksUploader = false

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            NavigationLink(value: work) {
                AuthImage(path: work.coverPath, maxSide: 300)
                .frame(width: work.landscape ? 110 : 66, height: work.landscape ? 62 : 100)
                .clipShape(RoundedRectangle(cornerRadius: 8))
                .saturation(work.isNotAdopted ? 0 : 1)
                .opacity(work.isNotAdopted ? 0.65 : 1)
                .overlay(alignment: .bottomTrailing) {
                    if work.seconds > 0 {
                        Text(work.length).font(NewsFonts.caption2.weight(.bold)).foregroundStyle(.white)
                            .padding(.horizontal, 5).padding(.vertical, 1)
                            .background(.black.opacity(0.6), in: RoundedRectangle(cornerRadius: 4)).padding(4)
                    }
                }
            }
            .buttonStyle(.plain)
            .accessibilityLabel("查看作品：\(work.title)")
            VStack(alignment: .leading, spacing: 6) {
                NavigationLink(value: work) {
                    Text(work.title).font(NewsFonts.body.weight(.bold))
                        .foregroundStyle(work.isNotAdopted ? Theme.inkMuted : Theme.ink)
                        .strikethrough(work.isNotAdopted)
                        .lineLimit(2).multilineTextAlignment(.leading)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                HStack(spacing: 4) {
                    if linksUploader {
                        NavigationLink(value: WorkProfileRoute(workID: work.id)) {
                            Text(work.uploader).font(NewsFonts.caption.weight(.heavy))
                                .foregroundStyle(Theme.brand)
                                .frame(minHeight: 32)
                                .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                        .accessibilityHint("打开个人主页")
                    } else {
                        Text(work.uploader).font(NewsFonts.caption.weight(.heavy)).foregroundStyle(Theme.brand)
                    }
                    Text("· \(work.ago)\(work.pushed == true ? "推送" : "上传")").font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                }
                HStack(spacing: 6) {
                    if work.pushed == true {
                        WorkPill(text: "内部推送", ink: Theme.accentInk, fill: Theme.accentSoft)
                    }
                    if let score = work.grade.scoreText {
                        WorkColors.score(score, level: work.grade.level)
                    } else if !work.grade.level.isEmpty { WorkColors.grade(work.grade.level) }
                    work.review.pill
                    if work.isNotAdopted {
                        WorkPill(text: "未采纳", ink: Theme.inkMuted, fill: Theme.line.opacity(0.6))
                    }
                    if work.countedUpload == false {
                        WorkPill(text: "退回 · 不计入", ink: Theme.cautionInk, fill: Theme.cautionSoft)
                    }
                    if work.published != nil {
                        WorkPill(text: "已发布", ink: Theme.brandDeep, fill: Theme.brandSoft)
                    } else {
                        WorkPill(text: "未发布", ink: Theme.inkMuted, fill: Theme.line.opacity(0.6))
                    }
                }
                if work.isNotAdopted, let reason = work.adoptionReason {
                    Text(reason.title).font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                }
                Text([work.published, "还剩 \(work.daysLeft) 天"].compactMap { $0 }.joined(separator: " · "))
                    .font(NewsFonts.caption2).foregroundStyle(Theme.inkMuted)
            }
            Spacer(minLength: 0)
        }
        .padding(.vertical, 4)
        .contentShape(Rectangle())
    }
}

private struct WorksQueueCard: View {
    let items: [WorksQueue.Item]
    @EnvironmentObject private var session: AppSession
    @ObservedObject private var queue = WorksQueue.shared

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text("上传队列").font(NewsFonts.subheadline.weight(.bold))
                Spacer()
                if items.contains(where: { $0.step == .done }) {
                    Button("清掉已传完的") { queue.clearDone() }.font(NewsFonts.caption.weight(.semibold))
                }
            }
            ForEach(items) { item in
                HStack(spacing: 10) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(title(item)).font(NewsFonts.subheadline.weight(.bold)).foregroundStyle(ink(item))
                        Text(detail(item)).font(NewsFonts.caption2).foregroundStyle(Theme.inkMuted).lineLimit(2)
                    }
                    Spacer(minLength: 0)
                    if item.step == .failed {
                        Button("重试") { queue.retry(item.id, session: session) }.buttonStyle(SoftButtonStyle(height: 32))
                    }
                    if item.step == .waiting || item.step == .failed {
                        Button { queue.remove(item.id) } label: { Image(systemName: "xmark") }
                            .foregroundStyle(Theme.inkMuted).accessibilityLabel("从队列里拿掉")
                    }
                }
                if item.step == .uploading, let progress = session.uploadProgress {
                    ProgressView(value: Double(progress.overallPercent), total: 100).tint(Theme.brand)
                }
            }
        }
        .padding(14)
        .background(Theme.card, in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(Theme.cardLine))
    }

    private func title(_ item: WorksQueue.Item) -> String {
        switch item.step {
        case .waiting: return queue.online ? "排队中" : "等网络"
        case .uploading: return "上传中 \(session.uploadProgress?.overallPercent ?? 0)%"
        case .done: return "已传完"
        case .failed: return "没传上去"
        }
    }

    private func ink(_ item: WorksQueue.Item) -> Color {
        switch item.step {
        case .done: return Theme.accentInk
        case .failed: return Theme.cautionInk
        case .waiting: return queue.online ? Theme.inkMuted : Theme.cautionInk
        case .uploading: return Theme.ink
        }
    }

    private func detail(_ item: WorksQueue.Item) -> String {
        let message = item.step == .uploading ? session.uploadProgress?.message ?? item.note : item.note
        return [Format.megabytes(item.bytes), message].filter { !$0.isEmpty }.joined(separator: " · ")
    }
}

/// 泰国作品页直接选片；其余工作区保留原有上传页。
private struct WorksUploader: View {
    var direct = false
    @EnvironmentObject private var session: AppSession
    @Environment(\.dismiss) private var dismiss
    @State private var picks: [PhotosPickerItem] = []
    @State private var reading = false
    @State private var problems: [String] = []
    @State private var notice: ProcessingNotice?
    @State private var held: [LocalMaterial] = []
    @State private var visible = false

    var body: some View {
        Group {
            if direct {
                VStack(alignment: .leading, spacing: 8) {
                    picker
                    uploadStatus
                }
            } else {
                NavigationStack {
                    VStack(alignment: .leading, spacing: 14) {
                        WorkUploadPoints()
                        picker
                        Text("可以一次选多个。上传完成就可以离开，在「作品」里查看审核和发布状态。")
                            .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                        Text(session.options?.uploadLimits.unrestrictedVideoSize == true
                             ? "没网、切到后台都不丢，有网自动接着传。大视频分段上传，服务器保留 3 天。"
                             : "没网、切到后台都不丢，有网自动接着传。单个视频最多 \(MediaPrep.finishedWorkLimitMB) MB，服务器保留 3 天。")
                            .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                        uploadStatus
                        Spacer()
                    }
                    .padding(16)
                    .navigationTitle("上传作品")
                    .navigationBarTitleDisplayMode(.inline)
                    .toolbar { ToolbarItem(placement: .cancellationAction) { Button("关闭") { dismiss() } } }
                }
            }
        }
        // 不用 task(id:)：读完要清空选择，那样会把正在读的这一轮自己取消掉。
        .onChange(of: picks) { _, chosen in
            guard !chosen.isEmpty else { return }
            picks = []
            Task { await read(chosen) }
        }
        .sheet(item: $notice) { notice in
            ProcessingConsentView(notice: notice) { handOver() }
        }
        .onDisappear {
            visible = false
            // 没同意上传说明就关掉了：选的片子不留在手机临时目录里。
            if !held.isEmpty { LocalStorage.delete(held.map(\.fileURL)); held = [] }
        }
        .onAppear { visible = true }
    }

    private var picker: some View {
        PhotosPicker(selection: $picks, maxSelectionCount: 10, matching: .videos,
                     preferredItemEncoding: .current) {
            Label(direct ? "上传作品" : "从相册选视频",
                  systemImage: direct ? "arrow.up.circle.fill" : "photo.on.rectangle")
        }
        .buttonStyle(PrimaryButtonStyle())
        .disabled(reading)
    }

    @ViewBuilder private var uploadStatus: some View {
        if reading { ProgressView("正在读取视频…") }
        ForEach(problems, id: \.self) { Text($0).font(NewsFonts.subheadline).foregroundStyle(Theme.cautionInk) }
    }

    @MainActor private func read(_ picks: [PhotosPickerItem]) async {
        reading = true
        problems = []
        let scope = session.accountScope
        var ready: [LocalMaterial] = []
        for (index, pick) in picks.enumerated() {
            do {
                let material = try await MediaPrep.load(pick)
                guard material.kind == .video, material.duration > 0 else {
                    LocalStorage.delete([material.fileURL])
                    problems.append("第 \(index + 1) 个读不出来，请换一个能正常播放的视频。")
                    continue
                }
                guard session.options?.uploadLimits.unrestrictedVideoSize == true ||
                        material.fileSize <= MediaPrep.finishedWorkLimitBytes else {
                    LocalStorage.delete([material.fileURL])
                    problems.append("第 \(index + 1) 个超过 \(MediaPrep.finishedWorkLimitMB) MB，请导出小一点的再传。")
                    continue
                }
                ready.append(material)
            } catch {
                problems.append("第 \(index + 1) 个：\(session.message(for: error))")
            }
        }
        reading = false
        guard visible, scope == session.accountScope, !ready.isEmpty else {
            LocalStorage.delete(ready.map(\.fileURL))
            return
        }
        held += ready
        guard let processing = session.options?.processing else {
            problems.append("无法读取上传说明，请关闭后重新打开。")
            return
        }
        if session.hasProcessingConsent(processing) { handOver() } else { notice = processing }
    }

    @MainActor private func handOver() {
        guard !held.isEmpty else { return }
        let failed = WorksQueue.shared.add(held, session: session)
        held = []
        if failed > 0 { problems.append("有 \(failed) 个视频无法加入队列，请检查手机剩余空间后重选。") }
        if !direct, problems.isEmpty { dismiss() }
    }
}

private struct WeixiangEvent: Decodable, Sendable {
    let stage: String
    let note: String
    let at: TimeInterval

    var title: String {
        switch stage {
        case "handoff_waiting": "等待狗子助手领取"
        case "handoff_receiving": "狗子助手已领取"
        case "handoff_received": "狗子助手已收到"
        case "handoff_failed": "交接失败"
        case "upload_queued": "等待上传视频号"
        case "upload_uploading": "正在上传视频号"
        case "upload_saved": "已保存到视频号草稿箱"
        case "upload_scheduled": "已设置视频号定时发表"
        case "upload_paused": "视频号上传已暂停"
        case "upload_review": "待核对视频号草稿"
        case "upload_failed": "视频号上传失败"
        case "published_recorded": "KPOS 已登记视频号发布"
        case "xiaohongshu_published": "小红书已发布"
        default: "交接状态更新"
        }
    }
}

private struct WeixiangReceipt: Decodable, Identifiable, Sendable {
    let id: String
    let title: String?
    let state: String
    let note: String?
    let uploadState: String?
    let uploadNote: String?
    let createdAt: TimeInterval?
    let uploadUpdatedAt: TimeInterval?
    let lastActivity: TimeInterval?
    let publicationRecordedAt: TimeInterval?
    let events: [WeixiangEvent]?

    var summary: String {
        if publicationRecordedAt != nil { return "KPOS 已登记视频号发布" }
        switch uploadState {
        case "queued": return "已接收，等待上传视频号"
        case "uploading": return "正在上传视频号"
        case "saved": return "已保存到视频号草稿箱"
        case "scheduled": return "已设置视频号定时发表"
        case "paused": return "视频号上传已暂停"
        case "review": return "请到视频号草稿箱核对"
        case "failed": return "视频号上传失败"
        default:
            switch state {
            case "receiving": return "狗子助手正在接收"
            case "received": return "狗子助手已接收，等待上传回执"
            case "failed": return "交接失败"
            default: return "已排队，等待狗子助手领取"
            }
        }
    }

    var detail: String? {
        if let uploadNote, !uploadNote.isEmpty { return uploadNote }
        if let note, !note.isEmpty { return note }
        return nil
    }
}

private struct WeixiangHistory: Decodable, Sendable {
    let jobs: [WeixiangReceipt]
    let nextOffset: Int?
    let publications: [WorkShare]?
}

private struct GouziAssistantHistoryView: View {
    @EnvironmentObject private var session: AppSession
    @State private var jobs: [WeixiangReceipt] = []
    @State private var nextOffset: Int?
    @State private var error: String?
    @State private var loading = false

    private static let clock: DateFormatter = {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "zh_CN")
        formatter.timeZone = Format.bangkok.timeZone
        formatter.dateFormat = "yyyy-MM-dd HH:mm"
        return formatter
    }()

    var body: some View {
        List {
            if let error {
                Button(error + " 点此重试。") { Task { await load() } }
            } else if jobs.isEmpty && !loading {
                Text("暂无交接记录。").foregroundStyle(Theme.inkMuted)
            }
            ForEach(jobs) { job in
                DisclosureGroup {
                    ForEach(Array((job.events ?? []).enumerated()), id: \.offset) { _, event in
                        VStack(alignment: .leading, spacing: 4) {
                            Text(event.title).font(NewsFonts.subheadline.weight(.semibold))
                            Text(timestamp(event.at)).font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                            if !event.note.isEmpty {
                                Text(event.note).font(NewsFonts.footnote).textSelection(.enabled)
                            }
                        }
                        .padding(.vertical, 4)
                    }
                } label: {
                    VStack(alignment: .leading, spacing: 5) {
                        Text(job.title ?? "未命名作品").font(NewsFonts.body.weight(.semibold))
                        Text(job.summary).font(NewsFonts.subheadline).foregroundStyle(Theme.brand)
                        if let time = job.lastActivity {
                            Text(timestamp(time)).font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                        }
                    }
                    .padding(.vertical, 4)
                }
            }
            if loading {
                ProgressView().frame(maxWidth: .infinity)
            } else if let nextOffset {
                Button("查看更多") { Task { await load(offset: nextOffset) } }
            }
        }
        .navigationTitle("狗子助手记录")
        .navigationBarTitleDisplayMode(.inline)
        .refreshable { await load() }
        .task(id: session.accountScope) { await load() }
    }

    private func timestamp(_ value: TimeInterval) -> String {
        Self.clock.string(from: Date(timeIntervalSince1970: value))
    }

    @MainActor private func load(offset: Int = 0) async {
        guard !loading, session.user?.employeeId == "MK-6661986" else { return }
        let scope = session.accountScope
        loading = true
        defer { loading = false }
        do {
            let response: WeixiangHistory = try await session.api.get(
                "/weixiang/history", query: [URLQueryItem(name: "offset", value: String(offset))])
            guard scope == session.accountScope, !Task.isCancelled else { return }
            if offset == 0 { jobs = response.jobs }
            else {
                let known = Set(jobs.map(\.id))
                jobs.append(contentsOf: response.jobs.filter { !known.contains($0.id) })
            }
            nextOffset = response.nextOffset
            error = nil
        } catch where !Task.isCancelled && scope == session.accountScope {
            self.error = session.message(for: error)
        } catch { }
    }
}

/// 作品详情：看片、看检查和评分；有分享权限的人直接点平台发布。
struct WorkDetailView: View {
    private static let shareLog = Logger(subsystem: "com.thaichinese.newsvideo", category: "system-sharing")

    private struct SystemShareProblem {
        let message: String
        let canUseOriginal: Bool
        let usingOriginal: Bool
    }

    private struct ReviewSnapshot: Equatable {
        let account: String
        let workID: String
        let uploadedAt: String
        let videoBytes: Int
        let coverRevision: String?
        let selectedCover: Data?
        let title: String
        let review: WorkReview

        var notice: String {
            review.items.filter { $0.state == "look" }.map { item in
                item.note.isEmpty ? item.label : "\(item.label)：\(item.note)"
            }.joined(separator: "\n")
        }
    }

    @EnvironmentObject private var session: AppSession
    @Environment(\.dismiss) private var dismiss
    @State var work: Work
    let changed: () async -> Void
    @StateObject private var playback = WorkPlayback()
    @State private var working: String?
    @State private var preparationTask: Task<Void, Never>?
    @State private var preparationID: UUID?
    @State private var progress: Double?
    @State private var toast: String?
    @State private var shareRequest: PreparedShare?
    @State private var systemShareProblem: SystemShareProblem?
    @State private var showingSystemShareProblem = false
    @State private var showDouyinConsent = false
    @State private var showDouyinReview = false
    @State private var douyinReviewCandidate: ReviewSnapshot?
    @State private var douyinReviewApproval: ReviewSnapshot?
    @AppStorage(WorkShareHandoffs.storageKey) private var handoffData = Data()
    @State private var publicationToConfirm: String?
    @State private var showingPublicationConfirmation = false
    @State private var publicationToRemove: String?
    @State private var showingPublicationCorrection = false
    @State private var recordingPublication = false
    @State private var selectingCover = false
    @State private var coverUpdating = false
    @State private var choosingWorkCover = false
    @State private var tikTokPostizRequest: UUID?
    @State private var showingScoreRules = false
    @State private var reviewToConfirm: ReviewSnapshot?
    @State private var confirmedReview: ReviewSnapshot?
    @State private var showingManualReviewConfirmation = false
    @State private var shareCovers: [Data] = []
    @State private var shareCoversError: String?
    @State private var shareCoversAttempt = 0
    @State private var selectedCoverFingerprint: Data?
    @State private var loadedCoverKey: String?
    @State private var inlineCover: (key: String, selection: ThreeCoverChoices.SelectedCover)?
    @State private var editingTitle = false
    @State private var draftTitle = ""
    @State private var manualEdit: WorkManualEdit?
    @State private var openingManualEdit = false
    @State private var confirmingWithdrawal = false
    @State private var withdrawalCommitting = false
    @State private var weixiangReceipt: WeixiangReceipt?

    private var local: URL {
        let account = SHA256.hash(data: Data(session.accountScope.utf8)).prefix(12)
            .map { String(format: "%02x", Int($0)) }.joined()
        return LocalStorage.workVideoFolder.appendingPathComponent("work-\(work.id)-\(account)-\(work.coverRevision ?? "original").mp4")
    }
    private var sharePreloadKey: String? {
        guard session.newsroom == .vietnam, session.isLoggedIn, work.canShare == true,
              !work.isNotAdopted, work.review.state != "checking", work.videoBytes > 0 else { return nil }
        return "\(local.path)/\(work.videoBytes)"
    }
    private var publishedDestinations: Set<ShareDestination> {
        Set(work.shares.filter { $0.method == "postiz" || $0.method == "weixiang" }.compactMap { share in
            share.platform.flatMap { ShareDestination(rawValue: $0) }
        })
    }
    private var registeredDestinations: Set<ShareDestination> {
        Set(work.shares.filter { $0.method != "postiz" && $0.method != "weixiang" }.compactMap { share in
            share.platform.flatMap { ShareDestination(rawValue: $0) }
        })
    }
    private var publishedPlatforms: Set<String> {
        Set(work.shares.map { $0.platform ?? "其他" })
    }
    private var availablePublicationPlatforms: [String] {
        (ShareDestination.sharingDestinations.map(\.rawValue) + ["其他"]).filter { !publishedPlatforms.contains($0) }
    }
    private var canRegisterAllPublications: Bool {
        !availablePublicationPlatforms.isEmpty || work.publicationRegistered == false
    }
    private var canChangeAdoption: Bool {
        work.canShare == true && (work.isNotAdopted || (work.publicationRegistered.map { !$0 } ?? work.shares.isEmpty))
    }
    private var handoffKey: String { "\(AlbumDelivery.scopeKey(session.accountScope))/\(work.id)" }
    private var coverSelectionKey: String { "works.cover.selection." + handoffKey }
    private var handoffs: [String: WorkShareHandoffs.Status] {
        WorkShareHandoffs(data: handoffData).statuses(for: handoffKey)
    }
    private var awaitingPublication: Set<ShareDestination> {
        Set(ShareDestination.allCases.filter { handoffs[$0.rawValue] == .pending })
    }
    private var sharedDestinations: Set<ShareDestination> {
        Set(shareHistory.compactMap { $0.platform.flatMap(ShareDestination.init(rawValue:)) })
    }
    private var pendingSystemShareDate: Date? {
        let dates = WorkShareHandoffs(data: handoffData).pendingDates(for: handoffKey)
        return dates[WorkShareHandoffs.systemPendingPlatform] ?? dates["其他"]
    }
    private var pendingNamedShares: [(ShareDestination, Date)] {
        let dates = WorkShareHandoffs(data: handoffData).pendingDates(for: handoffKey)
        return ShareDestination.sharingDestinations.compactMap { app in dates[app.rawValue].map { (app, $0) } }
    }

    private func clearPendingSystemShare() {
        setHandoff(nil, for: WorkShareHandoffs.systemPendingPlatform)
        if handoffs["其他"] == .pending { setHandoff(nil, for: "其他") }
    }

    private var shareHistory: [WorkShare] {
        var history = work.shareHandoffs ?? []
        let local = WorkShareHandoffs(data: handoffData).sharedDates(for: handoffKey)
        let formatter = ISO8601DateFormatter()
        for (platform, date) in local {
            guard !history.contains(where: { $0.mine == true && $0.platform == platform }) else { continue }
            let name = session.user?.name ?? ""
            history.append(WorkShare(by: name.isEmpty ? "我" : name, platform: platform,
                                     at: formatter.string(from: date), mine: true))
        }
        return history
    }

    private func setHandoff(_ status: WorkShareHandoffs.Status?, for platform: String) {
        var saved = WorkShareHandoffs(data: UserDefaults.standard.data(forKey: WorkShareHandoffs.storageKey) ?? Data())
        saved.set(status, for: platform, key: handoffKey)
        handoffData = saved.encoded()
    }

    private var douyinResult: WorkShareHandoffs.DouyinResult? {
        WorkShareHandoffs(data: handoffData).douyinResult(for: handoffKey)
    }

    private func setDouyinResult(_ message: String) {
        var saved = WorkShareHandoffs(data: UserDefaults.standard.data(forKey: WorkShareHandoffs.storageKey) ?? Data())
        saved.setDouyinResult(message, key: handoffKey)
        handoffData = saved.encoded()
    }
    private var coverRequestKey: String {
        "\(session.accountScope)/\(work.coverPath)/\(work.canShare == true)/\(shareCoversAttempt)"
    }
    private var inlineCoverKey: String { "\(handoffKey)/\(work.videoBytes)/\(work.coverPath)" }
    private var currentInlineCover: ThreeCoverChoices.SelectedCover? {
        guard let inlineCover, inlineCover.key == inlineCoverKey else { return nil }
        return inlineCover.selection
    }
    private var coverIsLoading: Bool { loadedCoverKey != coverRequestKey }
    private var currentShareCovers: [Data] {
        work.canShare == true && work.pushed != true && !coverIsLoading ? shareCovers : []
    }
    private var selectedShareCoverIndex: Int? {
        guard let selectedCoverFingerprint else { return nil }
        return currentShareCovers.firstIndex { Data(SHA256.hash(data: $0)) == selectedCoverFingerprint }
    }
    private var shareCoverNumber: Int { (selectedShareCoverIndex ?? 0) + 1 }
    private var selectedShareCover: Data? {
        guard let index = selectedShareCoverIndex else { return nil }
        return currentShareCovers[index]
    }
    private var currentCoverIsEmbedded: Bool {
        if let embedded = work.videoCoverEmbedded { return embedded }
        return session.newsroom == .vietnam && selectedCoverFingerprint == nil && currentInlineCover?.embedded == true
    }

    private var manualReviewSnapshot: ReviewSnapshot? {
        guard session.newsroom == .vietnam, work.canShare == true, work.review.state == "look" else {
            return nil
        }
        return currentReviewSnapshot
    }

    private var currentReviewSnapshot: ReviewSnapshot {
        ReviewSnapshot(account: session.accountScope, workID: work.id, uploadedAt: work.uploadedAt,
                       videoBytes: work.videoBytes, coverRevision: work.coverRevision,
                       selectedCover: selectedCoverFingerprint, title: work.title, review: work.review)
    }

    private var needsDouyinReview: Bool {
        guard session.newsroom == .thailand || session.newsroom == .vietnam else { return false }
        return work.review.state == "look" || work.review.items.contains { $0.state == "look" || $0.state == "block" }
            || DouyinShare.sensitiveText(work.title)
    }

    private var hasConfirmedManualReview: Bool {
        guard let snapshot = manualReviewSnapshot else { return false }
        return confirmedReview == snapshot
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                workPreview
                if session.newsroom == .thailand {
                    if work.canEdit == true || work.canShare == true {
                        Button {
                            choosingWorkCover.toggle()
                        } label: {
                            Label(choosingWorkCover ? "收起封面选项" : "生成新封面", systemImage: "photo")
                        }
                        .buttonStyle(OutlineButtonStyle(height: 44))
                        .disabled(coverUpdating || preparationTask != nil || working != nil || work.review.state == "checking")
                        .accessibilityIdentifier("work-generate-cover")
                        if choosingWorkCover { coverChoices }
                    }
                } else {
                    coverChoices
                }

                HStack(alignment: .top, spacing: 12) {
                    Text(work.title).font(NewsFonts.system(size: 19, weight: .heavy))
                        .foregroundStyle(work.isNotAdopted ? Theme.inkMuted : Theme.ink)
                        .strikethrough(work.isNotAdopted)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    if !work.title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                        Button {
                            UIPasteboard.general.string = work.title
                            toast = "标题已复制"
                        } label: {
                            Label("复制", systemImage: "doc.on.doc")
                                .font(NewsFonts.caption.weight(.semibold))
                                .foregroundStyle(Theme.brand)
                                .padding(.horizontal, 8)
                                .frame(minHeight: 44)
                                .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                        .fixedSize(horizontal: true, vertical: false)
                        .accessibilityLabel("复制标题")
                    }
                }
                if work.isNotAdopted {
                    HStack(spacing: 8) {
                        WorkPill(text: "未采纳", ink: Theme.inkMuted, fill: Theme.line.opacity(0.6))
                        if let reason = work.adoptionReason {
                            Text(reason.title).font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                        }
                    }
                }
                if work.publicationRegistered ?? (work.published != nil) {
                    Text("已发布").font(NewsFonts.caption.weight(.semibold)).foregroundStyle(Theme.accentInk)
                } else {
                    Text("未发布").font(NewsFonts.caption.weight(.semibold)).foregroundStyle(Theme.inkMuted)
                }
                HStack(spacing: 4) {
                    // 点名字进这个人的主页。
                    NavigationLink(value: WorkProfileRoute(workID: work.id)) {
                        Text(work.uploader + " ›").font(NewsFonts.caption.weight(.heavy)).foregroundStyle(Theme.brand)
                            .frame(minHeight: 32).contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityHint("打开个人主页")
                    Text("· \(work.ago)上传 · 还剩 \(work.daysLeft) 天").font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                    Spacer()
                }
                if work.canEdit == true || (work.canOpenManualEdit == true && session.supports(.upload)) {
                    HStack {
                        if work.canEdit == true {
                            Button { draftTitle = work.title; editingTitle = true } label: {
                                Label("修改标题", systemImage: "pencil")
                            }
                            .buttonStyle(SoftButtonStyle())
                            .disabled(openingManualEdit)
                        }
                        if work.canOpenManualEdit == true && session.supports(.upload) {
                            Button { Task { await openManualEdit() } } label: {
                                Label(openingManualEdit ? "正在读取原素材…" : "我要修改", systemImage: "scissors")
                            }
                            .buttonStyle(SoftButtonStyle())
                            .disabled(openingManualEdit)
                        }
                    }
                }
                if work.mine {
                    Button { confirmingWithdrawal = true } label: {
                        Label("撤回到本地草稿", systemImage: "arrow.uturn.backward")
                    }
                    .buttonStyle(SoftButtonStyle())
                    .disabled(working != nil || work.canWithdraw != true || work.withdrawalMessage != nil)
                    if let reason = work.withdrawalMessage {
                        Text(reason).font(NewsFonts.footnote).foregroundStyle(Theme.cautionInk)
                    }
                }

                card {
                    HStack {
                        Text("平台规则检查").font(NewsFonts.subheadline.weight(.bold))
                        Spacer()
                        work.review.pill
                    }
                    ForEach(work.review.items) { item in
                        let flagged = item.state == "look" || item.state == "block"
                        HStack(alignment: .top) {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(item.label).font(NewsFonts.subheadline.weight(.semibold))
                                    .foregroundStyle(flagged ? WorkColors.ink(item.state) : Theme.ink)
                                if !item.note.isEmpty {
                                    Text(item.note).font(NewsFonts.caption)
                                        .foregroundStyle(flagged ? WorkColors.ink(item.state) : Theme.inkMuted)
                                }
                            }
                            Spacer()
                            WorkPill(text: stateName(item.state), ink: WorkColors.ink(item.state), fill: WorkColors.fill(item.state))
                        }
                    }
                    if !work.review.note.isEmpty {
                        Text(work.review.note).font(NewsFonts.caption).foregroundStyle(Theme.cautionInk)
                    }
                    if let snapshot = manualReviewSnapshot {
                        if hasConfirmedManualReview {
                            Label("本次已人工核对", systemImage: "checkmark.circle.fill")
                                .font(NewsFonts.caption.weight(.semibold))
                                .foregroundStyle(Theme.brand)
                        } else {
                            Button {
                                reviewToConfirm = snapshot
                                showingManualReviewConfirmation = true
                            } label: {
                                Label("人工核对", systemImage: "checkmark.shield")
                            }
                            .buttonStyle(OutlineButtonStyle(height: 44))
                            .disabled(working != nil || coverUpdating || recordingPublication)
                        }
                    }
                    if work.review.items.contains(where: { $0.criterion != nil }) {
                        DisclosureGroup("查看审核标准") {
                            VStack(alignment: .leading, spacing: 10) {
                                ForEach(work.review.items) { item in
                                    if let criterion = item.criterion {
                                        VStack(alignment: .leading, spacing: 3) {
                                            Text(item.label).font(NewsFonts.caption.weight(.semibold))
                                            Text(criterion).font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                                        }
                                    }
                                }
                            }
                            .padding(.top, 6)
                            .frame(maxWidth: .infinity, alignment: .leading)
                        }
                        .font(NewsFonts.subheadline.weight(.semibold))
                    }
                    Text("系统按我们定的规则抽帧看的，只作参考；平台最终以它自己的审核为准。")
                        .font(NewsFonts.caption2).foregroundStyle(Theme.inkMuted)
                }

                if !work.grade.level.isEmpty || work.grade.rules?.isEmpty == false {
                    card {
                        HStack {
                            Text("作品评分").font(NewsFonts.subheadline.weight(.bold))
                            if let made = work.made {
                                Text(made).font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                            }
                            if work.grade.rules?.isEmpty == false {
                                // 点问号看打分规则。
                                Button { showingScoreRules = true } label: {
                                    Image(systemName: "questionmark.circle")
                                        .font(NewsFonts.subheadline.weight(.semibold))
                                        .foregroundStyle(Theme.brand)
                                        .frame(minWidth: 44, minHeight: 32)
                                        .contentShape(Rectangle())
                                }
                                .buttonStyle(.plain)
                                .accessibilityLabel("查看打分规则")
                            }
                            Spacer()
                            if let score = work.grade.scoreText {
                                Text(score).font(NewsFonts.system(size: 20, weight: .heavy).monospacedDigit())
                                    .foregroundStyle(Theme.ink)
                                    .accessibilityLabel("系统评分 \(score)，满分 100")
                            }
                            if !work.grade.level.isEmpty {
                                WorkColors.grade(work.grade.level)
                            }
                        }
                        // 四项各 25 分：现场画面、时长、画质、逻辑清晰。
                        ForEach(work.grade.parts ?? []) { part in
                            HStack(spacing: 8) {
                                Text(part.label).font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                                    .frame(width: 64, alignment: .leading)
                                ProgressView(value: Double(part.points), total: Double(Swift.max(part.max, 1)))
                                    .tint(Theme.brand)
                                Text("\(part.points)/\(part.max)")
                                    .font(NewsFonts.caption.weight(.semibold).monospacedDigit())
                                    .foregroundStyle(Theme.ink)
                                    .frame(width: 44, alignment: .trailing)
                            }
                            .accessibilityElement(children: .ignore)
                            .accessibilityLabel("\(part.label) \(part.points) 分，满分 \(part.max)")
                        }
                        if !work.grade.reason.isEmpty {
                            Text(work.grade.reason).font(NewsFonts.subheadline)
                        }
                    }
                }

                if canChangeAdoption {
                    if work.isNotAdopted {
                        Button("恢复采纳") {
                            Task { await changeAdoption(notAdopted: false) }
                        }
                        .buttonStyle(OutlineButtonStyle(height: 44))
                        .disabled(working != nil || recordingPublication || coverUpdating)
                    } else {
                        card {
                            Text("标记未采纳").font(NewsFonts.subheadline.weight(.bold))
                            LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], spacing: 8) {
                                ForEach(WorkAdoptionReason.allCases) { reason in
                                    Button(reason.title) {
                                        Task { await changeAdoption(notAdopted: true, reason: reason) }
                                    }
                                    .buttonStyle(OutlineButtonStyle(height: 36))
                                    .accessibilityHint("标记作品未采纳")
                                }
                            }
                            .disabled(working != nil || recordingPublication || coverUpdating)
                        }
                    }
                }

                if let points = work.points {
                    card {
                        Text("作品积分").font(NewsFonts.subheadline.weight(.bold))
                        WorkPointsStatus(points: points)
                    }
                }

                if work.canShare == true, !work.isNotAdopted {
                    HStack {
                        Text("分享发布").font(NewsFonts.caption.weight(.bold)).foregroundStyle(Theme.inkMuted)
                        Spacer()
                        if session.newsroom != .thailand && work.pushed != true && work.canEdit != true {
                            Button {
                                selectingCover = true
                            } label: {
                                Label(selectedShareCover == nil ? "选择封面" : "封面 \(shareCoverNumber)", systemImage: "photo")
                                    .font(NewsFonts.subheadline.weight(.semibold))
                            }
                            .disabled(working != nil || work.review.state == "checking")
                        }
                    }
                    if work.review.state == "block" || (work.review.state == "look" && !hasConfirmedManualReview) {
                        Text(work.review.state == "look" ? "需人工确认，请查看上方检查结果。" : "不建议发布，请查看上方检查结果。")
                            .font(NewsFonts.caption.weight(.semibold)).foregroundStyle(work.review.ink)
                    }
                    PostizPublishButton(title: work.title, message: titleForSharing(work.title, newsroom: session.newsroom),
                                        taskId: work.id, sourceUrl: nil, pictures: nil,
                                        reviewState: work.review.state,
                                        reviewNotice: work.review.items.filter { $0.state == "look" || $0.state == "block" }
                                            .map { $0.label + ($0.note.isEmpty ? "" : "：" + $0.note) }.joined(separator: "\n"),
                                        onSubmitted: {
                                            await reload()
                                            await refreshWeixiang(scope: session.accountScope)
                                        },
                                        tikTokRequest: tikTokPostizRequest)
                        .disabled(working != nil || recordingPublication || coverUpdating)
                    if session.newsroom == .thailand {
                        DouyinDirectWorkRow(workID: work.id)
                            .id(work.id)
                            .disabled(working != nil || recordingPublication || coverUpdating)
                    }
                    ShareDestinationRow(video: true, openDouyinManually: {
                        start(.douyin, openDouyinManually: true)
                    }, hidesDouyin: session.newsroom == .thailand, postizTikTok: session.newsroom == .thailand,
                       published: publishedDestinations, registered: registeredDestinations, shared: sharedDestinations,
                       awaitingConfirmation: awaitingPublication,
                       confirmPublication: { app in
                           publicationToConfirm = app.rawValue
                           showingPublicationConfirmation = true
                       }) { app in start(app) }
                        .disabled(working != nil || recordingPublication || work.review.state == "checking")
                    HStack(spacing: 8) {
                        Button { startSystemShare() } label: { Label("系统分享", systemImage: "square.and.arrow.up") }
                            .buttonStyle(OutlineButtonStyle(height: 44))
                            .disabled(work.review.state == "checking")
                            .accessibilityHint("打开系统分享面板")
                        Button { beginPreparation { await save() } } label: { Label("保存视频和封面", systemImage: "arrow.down.to.line") }
                            .buttonStyle(OutlineButtonStyle(height: 44))
                            .disabled(work.review.state == "checking")
                    }
                    .disabled(working != nil)
                    Text("同一版视频首次分享时保存到相册，标题会自动复制。")
                        .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                    if work.review.state == "checking" {
                        Text("系统还在检查，检查完才能分享。").font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                    }
                    Button {
                        Task { await record("全部", scope: session.accountScope) }
                    } label: {
                        Label(canRegisterAllPublications ? "全部已发布" : "已登记全部发布",
                              systemImage: canRegisterAllPublications ? "checkmark.circle" : "checkmark.circle.fill")
                    }
                    .buttonStyle(OutlineButtonStyle(height: 44))
                    .disabled(working != nil || recordingPublication || work.review.state == "checking" || !canRegisterAllPublications)
                    Text("请在各平台实际发布完成后点击，统一记录发布情况。")
                        .font(NewsFonts.caption2).foregroundStyle(Theme.inkMuted)
                }

                if !shareHistory.isEmpty || !work.shares.isEmpty || pendingSystemShareDate != nil || !pendingNamedShares.isEmpty || douyinResult != nil {
                    card {
                        Text("分享与发布记录").font(NewsFonts.subheadline.weight(.bold))
                        if let douyinResult {
                            VStack(alignment: .leading, spacing: 4) {
                                Text("抖音投稿 · \(douyinResult.at.formatted(date: .abbreviated, time: .shortened))")
                                    .font(NewsFonts.caption.weight(.semibold))
                                Text(douyinResult.message)
                                    .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                            }
                        }
                        ForEach(Array(pendingNamedShares.enumerated()), id: \.offset) { _, entry in
                            Text("\(entry.0.rawValue) · 待确认 · \(entry.1.formatted(date: .omitted, time: .shortened))")
                                .font(NewsFonts.caption).foregroundStyle(Theme.cautionInk)
                        }
                        if let date = pendingSystemShareDate {
                            VStack(alignment: .leading, spacing: 6) {
                                Text("系统分享 · 待确认 · \(date.formatted(date: .omitted, time: .shortened))")
                                    .font(NewsFonts.caption.weight(.semibold)).foregroundStyle(Theme.cautionInk)
                                Text("系统未返回完整的接收结果。若已分享到 TikTok 等平台，可补记分享去向；这不会登记为已发布。")
                                    .font(NewsFonts.caption2).foregroundStyle(Theme.inkMuted)
                                Menu("补记分享去向") {
                                    ForEach(ShareDestination.sharingDestinations) { app in
                                        Button("已分享到\(app.rawValue)") {
                                            let scope = session.accountScope
                                            clearPendingSystemShare()
                                            setHandoff(.shared, for: app.rawValue)
                                            Task { await syncShareHandoff(app.rawValue, scope: scope) }
                                        }
                                    }
                                    Button("取消这条待确认记录", role: .cancel) { clearPendingSystemShare() }
                                }
                                .font(NewsFonts.caption.weight(.semibold))
                            }
                            .padding(.vertical, 6)
                        }
                        ForEach(Array(shareHistory.enumerated()), id: \.offset) { _, share in
                            shareHistoryRow(share, action: "分享到")
                        }
                        ForEach(Array(work.shares.enumerated()), id: \.offset) { _, share in
                            shareHistoryRow(share, action: share.method == "postiz" ? "发布到" : "登记发布到")
                        }
                        Text("分享记录表示素材已交给平台。手动登记由发布人确认，接口发布以平台回执为准。")
                            .font(NewsFonts.caption2).foregroundStyle(Theme.inkMuted)
                        if work.canCorrectPublication == true, !publishedPlatforms.isEmpty {
                            Menu("更正发布登记") {
                                ForEach(publishedPlatforms.sorted(), id: \.self) { platform in
                                    Button(platform) {
                                        publicationToRemove = platform
                                        showingPublicationCorrection = true
                                    }
                                }
                            }
                            .disabled(working != nil || recordingPublication || coverUpdating)
                        }
                    }
                }
            }
            .padding(16)
        }
        .navigationTitle("作品")
        .navigationBarTitleDisplayMode(.inline)
        .safeAreaInset(edge: .bottom, spacing: 0) {
            sharePreparationProgress
        }
        .toast($toast)
        .refreshable {
            await reload()
            await refreshWeixiang(scope: session.accountScope)
        }
        .task(id: "\(session.accountScope)|\(work.id)|\(work.canShare == true)|\(weixiangReceipt?.id ?? "")") {
            let scope = session.accountScope
            guard session.newsroom == .thailand, work.canShare == true else { return }
            await refreshWeixiang(scope: scope)
            while !Task.isCancelled, (weixiangReceipt != nil || work.review.state == "pass") {
                let channelsReady = weixiangReceipt?.uploadState == "saved" || weixiangReceipt?.uploadState == "scheduled"
                if channelsReady && publishedDestinations.contains(.xiaohongshu) { break }
                do { try await Task.sleep(for: .seconds(channelsReady ? 15 : 8)) } catch { return }
                await refreshWeixiang(scope: scope)
            }
        }
        .task(id: session.accountScope) {
            selectedCoverFingerprint = session.newsroom == .thailand
                ? nil : UserDefaults.standard.data(forKey: coverSelectionKey)
            await reload()
            if selectedCoverFingerprint != nil && coverIsLoading { await loadShareCovers() }
            while !Task.isCancelled {
                let checking = work.review.state == "checking"
                guard checking || (work.canShare != true && work.published == nil) else { break }
                try? await Task.sleep(for: .seconds(checking ? 10 : 20))
                guard !Task.isCancelled else { break }
                await reload()
            }
        }
        .task(id: sharePreloadKey, priority: .utility) { await preloadShareVideo() }
        .onDisappear {
            cancelPreparation()
            playback.stop()
        }
        .onChange(of: session.accountScope) { _, _ in
            playback.stop()
            choosingWorkCover = false
            tikTokPostizRequest = nil
            systemShareProblem = nil
            showingSystemShareProblem = false
            weixiangReceipt = nil
        }
        .sheet(item: $shareRequest) { request in
            let scope = session.accountScope
            NativeContentShare(request: request) { outcome in
                guard scope == session.accountScope, session.isLoggedIn else { return }
                if case .handedOver(let appName) = outcome {
                    if ShareDestination(rawValue: appName) != nil {
                        clearPendingSystemShare()
                        setHandoff(.shared, for: appName)
                        Task { await syncShareHandoff(appName, scope: scope) }
                    } else if appName == "所选 App" {
                        setHandoff(.pending, for: WorkShareHandoffs.systemPendingPlatform)
                    } else {
                        setHandoff(nil, for: WorkShareHandoffs.systemPendingPlatform)
                    }
                } else if case .unconfirmed(let appName) = outcome {
                    clearPendingSystemShare()
                    setHandoff(.pending, for: appName)
                } else {
                    setHandoff(nil, for: WorkShareHandoffs.systemPendingPlatform)
                }
                toast = work.title.isEmpty ? outcome.message : outcome.message + " 标题已复制。"
            }
        }
        .alert("未能打开系统分享", isPresented: $showingSystemShareProblem, presenting: systemShareProblem) { problem in
            if problem.canUseOriginal {
                Button("分享原视频") { startSystemShare(usingOriginal: true) }
            }
            Button("重试") { startSystemShare(usingOriginal: problem.usingOriginal) }
            Button("取消", role: .cancel) {}
        } message: { problem in
            Text(problem.message)
        }
        .confirmationDialog("登记发布", isPresented: $showingPublicationConfirmation,
                            titleVisibility: .visible, presenting: publicationToConfirm) { platform in
            Button(platform == "抖音" ? "仅登记抖音已发布" : "确认已发布到\(platform)") {
                Task { await record(platform, scope: session.accountScope) }
            }
            Button("取消", role: .cancel) {}
        } message: { platform in
            Text(platform == "抖音" ? "请先在抖音核实视频已发布。要发送成片，请选择「抖音投稿」。"
                                   : "请在\(platform)确认作品已发出后，再登记发布。")
        }
        .alert("人工核对", isPresented: $showingManualReviewConfirmation, presenting: reviewToConfirm) { snapshot in
            Button("确认已核对") {
                guard snapshot == manualReviewSnapshot else {
                    toast = "作品检查结果已更新，请重新核对。"
                    return
                }
                confirmedReview = snapshot
            }
            Button("取消", role: .cancel) {}
        } message: { snapshot in
            Text([snapshot.notice, "请看完视频并逐项核对。仍需打码或修改的画面，请先处理。"].filter { !$0.isEmpty }.joined(separator: "\n\n"))
        }
        .alert("更正发布登记", isPresented: $showingPublicationCorrection, presenting: publicationToRemove) { platform in
            Button("撤销登记", role: .destructive) {
                Task { await removePublication(platform) }
            }
            Button("取消", role: .cancel) {}
        } message: { platform in
            Text("\(platform) · 只更正作品里的登记，平台上的帖子需在原平台处理。")
        }
        .sheet(isPresented: $showDouyinConsent) {
            DouyinShareConsent { start(.douyin) }
        }
        .alert("抖音投稿人工审核", isPresented: $showDouyinReview, presenting: douyinReviewCandidate) { snapshot in
            Button("审核通过") {
                guard session.user?.role == "admin", snapshot == currentReviewSnapshot else {
                    toast = "作品或审核结果已更新，请重新核对。"
                    return
                }
                douyinReviewApproval = snapshot
                toast = "本次审核已通过，可以继续抖音投稿。"
            }
            Button("取消", role: .cancel) {}
        } message: { snapshot in
            Text([snapshot.notice, "请先看完成片，核对本次投稿涉及的画面和文字。"].filter { !$0.isEmpty }.joined(separator: "\n\n"))
        }
        .sheet(isPresented: $showingScoreRules) {
            WorkScoreRulesSheet(rules: work.grade.rules ?? [], note: work.grade.rulesNote ?? "")
        }
        .sheet(isPresented: $selectingCover) {
            WorkShareCoverPicker(landscape: work.landscape, selected: shareCoverNumber,
                                     choices: currentShareCovers, problem: coverIsLoading ? nil : shareCoversError,
                                     retry: { shareCoversAttempt += 1 }, onSelect: { number in
                    playback.stop()
                    guard currentShareCovers.indices.contains(number - 1) else { return }
                    let fingerprint = Data(SHA256.hash(data: currentShareCovers[number - 1]))
                    selectedCoverFingerprint = fingerprint
                    UserDefaults.standard.set(fingerprint, forKey: coverSelectionKey)
                }, saveCover: {
                    Task { await saveCoverImage() }
                })
                .task(id: coverRequestKey) {
                    if coverIsLoading { await loadShareCovers() }
                }
        }
        .sheet(item: $manualEdit) { draft in
            NavigationStack {
                UploadView(newsroom: session.newsroom, draftTitle: draft.title, narration: draft.script,
                           workMaterials: draft.materials, workLayout: draft.layout,
                           workFrameFit: draft.frameFit, workScriptStyle: draft.scriptStyle,
                           originalAudio: draft.originalAudio, originalSubtitles: draft.sourceSubtitles,
                           openProgressAfterSubmit: true, onBack: { manualEdit = nil })
            }
        }
        .onChange(of: session.lastSubmittedJob?.id) { _, id in
            if id != nil { manualEdit = nil }
        }
        .alert("修改标题", isPresented: $editingTitle) {
            TextField("标题", text: $draftTitle)
            Button("保存") { Task { await rename() } }
            Button("取消", role: .cancel) {}
        } message: {
            Text(work.pushed == true
                 ? "保存后更新作品和分享标题。要修改成片里的标题，请点「我要修改」。"
                 : "改完后封面上的字会跟着变。")
        }
        .alert("撤回到本地草稿", isPresented: $confirmingWithdrawal) {
            Button("保存草稿并撤回", role: .destructive) { withdrawToDraft() }
            Button("取消", role: .cancel) {}
        } message: {
            Text("仅适用于尚未发布的作品。先保存完整视频，再从作品列表撤回，并退回这条作品已记的积分。草稿可改标题、换视频后重新上传。")
        }
    }

    /// 分享准备固定在底部，点平台或系统分享后不必回到封面下方找进度。
    @ViewBuilder private var sharePreparationProgress: some View {
        if let working {
            VStack(alignment: .leading, spacing: 8) {
                HStack(spacing: 10) {
                    if progress == nil { ProgressView() }
                    Text(working)
                        .font(NewsFonts.footnote.weight(.medium))
                        .foregroundStyle(Theme.ink)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    if let progress {
                        Text(progress, format: .percent.precision(.fractionLength(0)))
                            .font(NewsFonts.footnote.monospacedDigit())
                            .foregroundStyle(Theme.inkMuted)
                    }
                    if preparationTask != nil && !withdrawalCommitting {
                        Button("取消") {
                            if working == "正在下载视频…" {
                                Task {
                                    await Transfer.cancelDownload(to: local)
                                    cancelPreparation()
                                }
                            } else {
                                cancelPreparation()
                            }
                        }
                            .font(NewsFonts.footnote.weight(.semibold))
                            .frame(minWidth: 44, minHeight: 44)
                    }
                }
                if let progress {
                    ProgressView(value: progress).tint(Theme.brand)
                        .accessibilityLabel("分享准备进度")
                }
            }
            .readableWidth(600)
            .padding(.horizontal, 16)
            .padding(.vertical, 10)
            .frame(maxWidth: .infinity)
            .background(Theme.surface.overlay(alignment: .top) {
                Rectangle().fill(Theme.line).frame(height: 1)
            })
        }
    }

    private var coverChoices: some View {
        let key = inlineCoverKey
        return ThreeCoverChoices(prefix: "/works/\(work.id)", landscape: work.landscape, refreshKey: key,
                                 onBusy: { coverUpdating = $0 }, onSelectedCover: { selected in
            guard key == inlineCoverKey else { return }
            inlineCover = (key, selected)
        }) {
            if session.newsroom == .thailand { choosingWorkCover = false }
            selectedCoverFingerprint = nil
            UserDefaults.standard.removeObject(forKey: coverSelectionKey)
            shareCoversAttempt += 1
            await reload()
            playback.stop()
            await changed()
        }
    }

    private var workPreview: some View {
        GeometryReader { geometry in
            ZStack {
                if let player = playback.player {
                    VideoPlayer(player: player)
                }
                if playback.player == nil || !playback.hasStarted {
                    if let selectedShareCover, let image = UIImage(data: selectedShareCover) {
                        Image(uiImage: image).resizable().scaledToFill()
                    } else {
                        AuthImage(path: work.coverPath, maxSide: 1080)
                    }
                }
                if let message = playback.loadingMessage {
                    VStack(spacing: 10) {
                        if let fraction = playback.fraction {
                            ProgressView(value: fraction).tint(.white).frame(width: 160)
                            Text("\(Int(fraction * 100))%")
                        } else { ProgressView().tint(.white) }
                        Text(message).multilineTextAlignment(.center)
                        Button("取消加载") { playback.stop() }.underline()
                    }
                    .font(NewsFonts.caption).foregroundStyle(.white)
                    .padding(16).background(.black.opacity(0.72), in: RoundedRectangle(cornerRadius: 12))
                } else if let failure = playback.failure {
                    VStack(spacing: 10) {
                        Text(failure).multilineTextAlignment(.center)
                        Button("重新加载") { play(skipCache: true) }.fontWeight(.semibold)
                    }
                    .font(NewsFonts.caption).foregroundStyle(.white)
                    .padding(16).background(.black.opacity(0.72), in: RoundedRectangle(cornerRadius: 12))
                } else if playback.player == nil {
                    Button { play() } label: {
                        Image(systemName: "play.fill").font(.system(size: 26)).foregroundStyle(.white)
                        .frame(width: 60, height: 60)
                        .background(.black.opacity(0.45), in: Circle())
                    }
                    .accessibilityLabel("播放作品")
                }
            }
            .frame(width: geometry.size.width, height: geometry.size.height)
            .clipShape(RoundedRectangle(cornerRadius: 14))
        }
        .aspectRatio(work.landscape ? 16.0 / 9.0 : 9.0 / 16.0, contentMode: .fit)
        .frame(maxWidth: work.landscape ? .infinity : 440)
        .frame(maxWidth: .infinity)
    }

    private func card<Content: View>(@ViewBuilder _ content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 10, content: content)
            .padding(14)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Theme.card, in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).stroke(Theme.cardLine))
    }

    private func stateName(_ state: String) -> String {
        switch state {
        case "pass": return "通过"
        case "look": return "需人工确认"
        case "block": return "不建议发"
        default: return "检查中"
        }
    }

    @MainActor private func reload() async {
        let scope = session.accountScope
        if let fresh: Work = try? await session.api.get("/works/\(work.id)"),
           !Task.isCancelled, scope == session.accountScope {
            work = fresh
        }
    }

    @MainActor private func loadShareCovers() async {
        guard work.pushed != true, work.canShare == true, work.review.state != "checking" else { return }
        let key = coverRequestKey
        shareCovers = []
        shareCoversError = nil
        struct Response: Decodable { let covers: [Data] }
        do {
            let response: Response = try await session.api.get("/works/\(work.id)/share-covers", timeout: 15)
            try Task.checkCancellation()
            guard key == coverRequestKey else { return }
            shareCovers = Array(response.covers.prefix(3))
            if shareCovers.isEmpty { shareCoversError = "暂时没有可选封面。" }
        } catch {
            guard !Task.isCancelled, key == coverRequestKey else { return }
            shareCoversError = session.message(for: error)
        }
        loadedCoverKey = key
    }

    private func cachedVideo(at url: URL, expectedBytes: Int) async -> Bool {
        guard LocalStorage.freshWorkVideo(url) else { return false }
        return await ShareCheck.verify(url, expectedBytes: expectedBytes) == nil
    }

    @MainActor private func preloadShareVideo() async {
        guard sharePreloadKey != nil, preparationTask == nil else { return }
        let target = local
        let bytes = work.videoBytes
        LocalStorage.restoreWorkVideo(target)
        guard !FileManager.default.fileExists(atPath: target.path) else { return }
        do {
            try LocalStorage.prepareWorkVideoFolder()
            let request = try session.api.request("GET", "/works/\(work.id)/video", timeout: 600)
            try await Transfer.download(request, to: target, expectedBytes: bytes,
                                        inParts: true, reuseComplete: true) { _ in }
        } catch {
            // Sharing can retry the transfer and surface the error if it persists.
        }
    }

    /// 同一设备三天内复用完整的原片。
    @MainActor private func fetch(asDraft: Bool = false) async throws -> URL {
        let local = local
        let workID = work.id
        let bytes = work.videoBytes
        let scope = session.accountScope
        let client = session.api
        let requestID = preparationID
        let reusePreload = session.newsroom == .vietnam && !asDraft
        working = "正在检查本机视频…"
        LocalStorage.restoreWorkVideo(local)
        let hadLocalVideo = FileManager.default.fileExists(atPath: local.path)
        let cached = await cachedVideo(at: local, expectedBytes: bytes)
        try Task.checkCancellation()
        guard scope == session.accountScope, client.token == session.token else { throw CancellationError() }
        if cached { return local }
        if hadLocalVideo { LocalStorage.delete([local]) }
        working = "正在下载视频…"
        progress = 0
        defer { if preparationID == requestID { progress = nil } }
        let request = try client.request("GET", "/works/\(workID)/\(asDraft ? "draft-video" : "video")", timeout: 600)
        try await Transfer.download(request, to: local, expectedBytes: bytes,
                                    inParts: true, reuseComplete: reusePreload) { fraction in
            Task { @MainActor in
                guard preparationID == requestID, working == "正在下载视频…", let previous = progress else { return }
                progress = min(0.99, max(previous, fraction))
            }
        }
        let complete = await ShareCheck.verify(local, expectedBytes: bytes) == nil
        guard scope == session.accountScope, client.token == session.token else { throw CancellationError() }
        guard complete else {
            LocalStorage.delete([local])
            throw APIError.network("视频没有下载完整，请再试一次。")
        }
        return local
    }

    @MainActor private func coverForExport(imageRequired: Bool = false) async throws -> Data? {
        working = "正在读取封面…"
        let pushed = work.pushed == true
        if session.newsroom != .thailand {
            if selectedCoverFingerprint != nil && !pushed && coverIsLoading { await loadShareCovers() }
            if let selectedShareCover { return selectedShareCover }
        }
        if let image = currentInlineCover?.image { return image }
        if work.videoCoverEmbedded == nil, currentInlineCover == nil, session.newsroom != .thailand {
            let key = inlineCoverKey
            let selected = try? await ThreeCoverChoices.selectedCover(for: "/works/\(work.id)", using: session.api)
            try Task.checkCancellation()
            guard key == inlineCoverKey, session.isLoggedIn else { throw CancellationError() }
            if let selected {
                inlineCover = (key, selected)
                if let image = selected.image { return image }
            }
        }
        let request = try session.api.request("GET", work.coverPath, timeout: 15)
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 15
        configuration.timeoutIntervalForResource = 30
        let client = URLSession(configuration: configuration)
        defer { client.invalidateAndCancel() }
        do {
            let (data, response) = try await client.data(for: request)
            try Task.checkCancellation()
            if !imageRequired, pushed, (response as? HTTPURLResponse)?.statusCode == 404 { return nil }
            guard (response as? HTTPURLResponse)?.statusCode == 200, UIImage(data: data) != nil else {
                throw APIError.network("封面没有加载成功，请重新加载封面后再试。")
            }
            return data
        } catch {
            try Task.checkCancellation()
            if !imageRequired, session.newsroom == .thailand { return nil }
            throw error
        }
    }

    private func temporaryCoverFile(_ data: Data) throws -> URL {
        guard let image = UIImage(data: data) else {
            throw APIError.network("封面图片无法读取，请重新加载封面。")
        }
        let jpeg = data.starts(with: [0xff, 0xd8, 0xff]) ? data : image.jpegData(compressionQuality: 1)
        guard let jpeg else { throw APIError.network("无法保存这张封面。") }
        let url = LocalStorage.tempFolder.appendingPathComponent("work-cover-\(UUID().uuidString).jpg")
        try jpeg.write(to: url, options: .atomic)
        return url
    }

    @MainActor private func preparedVideo(cover: Data?, downloadedVideo: URL? = nil) async throws -> (url: URL, version: String) {
        let scope = session.accountScope
        let request = preparationID
        let source: URL
        if let downloadedVideo { source = downloadedVideo }
        else { source = try await fetch() }
        try Task.checkCancellation()
        working = "正在校验视频文件…"
        let original = try await Task.detached(priority: .utility) { try PhotosReceipt.forFile(source).sha256 }.value
        try Task.checkCancellation()
        guard scope == session.accountScope, session.isLoggedIn else { throw CancellationError() }
        guard work.videoCoverEmbedded != true, let cover else { return (source, original) }
        let coverDigest = SHA256.hash(data: cover).map { String(format: "%02x", $0) }.joined()
        if work.videoCoverEmbedded == nil, let currentInlineCover, currentInlineCover.embedded,
           currentInlineCover.image == cover || currentInlineCover.id == coverDigest { return (source, original) }
        defer { if preparationID == request { progress = nil } }
        let url = try await VideoCoverExport.file(for: cover, source: source, overlaySeconds: work.coverOverlaySeconds ?? 0, sourceVersion: original) { fraction in
            guard preparationID == request else { return }
            progress = fraction
            if fraction < 0.99 { working = "正在把封面加到片头…" }
            else if fraction < 1 { working = "正在完成并检查视频…" }
        }
        return (url, original + ".cover-v3-\(work.coverOverlaySeconds ?? 0)." + coverDigest)
    }

    @MainActor private func play(skipCache: Bool = false) {
        let scope = session.accountScope
        let client = session.api
        let target = local
        let expectedBytes = work.videoBytes
        let workID = work.id
        let mayUseCache = working == nil
        let current = { scope == session.accountScope && client.token == session.token && session.isLoggedIn }
        let previewURL: () async throws -> URL = {
            struct PreviewTicket: Decodable { let ticket: String }
            let path = "/works/\(workID)/preview"
            let response: PreviewTicket = try await client.post(path, EmptyBody(), timeout: 15)
            try Task.checkCancellation()
            guard current() else { throw CancellationError() }
            return try client.url(path, query: [URLQueryItem(name: "ticket", value: response.ticket)])
        }
        do {
            let audioSession = AVAudioSession.sharedInstance()
            try audioSession.setCategory(.playback, mode: .moviePlayback)
            try audioSession.setActive(true)
            playback.start(.init(isCurrent: current, cached: {
                LocalStorage.restoreWorkVideo(target)
                guard mayUseCache, await cachedVideo(at: target, expectedBytes: expectedBytes), current() else { return nil }
                return target
            }, stream: previewURL, download: { onProgress in
                // A fresh, viewing-only ticket also works for staff without export permission.
                try LocalStorage.prepareWorkVideoFolder()
                let url = try await previewURL()
                var request = URLRequest(url: url)
                request.timeoutInterval = 45
                try await Transfer.download(request, to: target, expectedBytes: expectedBytes,
                                            inParts: true, progress: onProgress)
                try Task.checkCancellation()
                guard current() else { throw CancellationError() }
                guard await ShareCheck.verify(target, expectedBytes: expectedBytes) == nil else {
                    LocalStorage.delete([target])
                    throw APIError.network("视频没有下载完整，请重新加载。")
                }
                try Task.checkCancellation()
                guard current() else { throw CancellationError() }
                return target
            }, failureMessage: { session.message(for: $0) }), skipCache: skipCache)
        } catch { toast = session.message(for: error) }
    }

    private func copyTitle() {
        let title = titleForSharing(work.title, newsroom: session.newsroom)
        if !title.isEmpty { UIPasteboard.general.string = title }
    }

    @MainActor private func withdrawToDraft() {
        beginPreparation {
            let scope = session.accountScope
            let newsroom = session.newsroom
            let api = session.api
            do {
                let video = try await fetch(asDraft: true)
                let asset = AVURLAsset(url: video)
                let seconds = try await MediaAssetInspection.load(asset) { try await asset.load(.duration).seconds }
                try Task.checkCancellation()
                guard scope == session.accountScope else { throw CancellationError() }
                working = "正在保存本地草稿…"
                var draft = try WorkLocalDrafts.shared.save(work: work, scope: scope, video: video, seconds: seconds)
                guard await ShareCheck.verify(WorkLocalDrafts.shared.video(draft), expectedBytes: Int(draft.bytes)) == nil else {
                    throw APIError.network("本地草稿没有保存完整，原作品未撤回。")
                }
                try Task.checkCancellation()
                guard scope == session.accountScope, api.token == session.token else { throw CancellationError() }
                working = "正在撤回作品…"
                withdrawalCommitting = true
                defer { withdrawalCommitting = false }
                let reply: WorkWithdrawal = try await api.post("/works/\(work.id)/withdraw",
                    WorkWithdrawalRequest(videoBytes: draft.work.videoBytes))
                guard reply.withdrawn, reply.workId == work.id else { throw APIError.network("撤回结果未确认，请在本地草稿中继续确认。") }
                session.workWithdrawn(reply.workId, scope: scope, newsroom: newsroom)
                if scope == session.accountScope { playback.stop() }
                draft.withdrawn = true
                do { try WorkLocalDrafts.shared.update(draft) }
                catch {
                    toast = "作品已撤回，本地草稿状态保存失败。可从本地草稿重新确认。"
                    return
                }
                guard scope == session.accountScope else { return }
                dismiss()
            } catch {
                toast = session.message(for: error) + (WorkLocalDrafts.shared.visible(scope).contains { $0.id == work.id }
                    ? " 草稿已保留，可在作品页继续确认撤回。" : " 原作品未撤回。")
                await reload()
                await changed()
            }
        }
    }

    @MainActor private func beginPreparation(_ operation: @escaping @MainActor () async -> Void) {
        guard !coverUpdating else { toast = "封面和视频正在合成，请完成后再操作。"; return }
        guard preparationTask == nil, working == nil else { return }
        let request = UUID()
        preparationID = request
        preparationTask = Task { @MainActor in
            defer {
                if preparationID == request {
                    preparationID = nil
                    preparationTask = nil
                    working = nil
                    progress = nil
                }
            }
            await operation()
        }
    }

    @MainActor private func cancelPreparation() {
        preparationID = nil
        preparationTask?.cancel()
        preparationTask = nil
        working = nil
        progress = nil
    }

    @MainActor private func refreshWeixiang(scope: String) async {
        guard session.newsroom == .thailand, work.canShare == true,
              scope == session.accountScope else { return }
        let requestedWork = work.id
        do {
            let response: WeixiangHistory = try await session.api.get(
                "/weixiang/jobs", query: [URLQueryItem(name: "work_id", value: requestedWork)], timeout: 10)
            guard scope == session.accountScope, requestedWork == work.id,
                  !Task.isCancelled else { return }
            if let latest = response.jobs.first { weixiangReceipt = latest }
            if let publications = response.publications {
                let confirmed = Set(publications.compactMap(\.platform))
                work.shares.removeAll { $0.method == "weixiang" || ($0.platform.map(confirmed.contains) ?? false) }
                work.shares.append(contentsOf: publications)
            }
        } catch {
            return
        }
    }

    private func startSystemShare(usingOriginal: Bool = false) {
        guard work.canShare == true else { return }
        beginPreparation {
            let scope = session.accountScope
            let workID = work.id
            var stage = "核对作品"
            var canUseOriginal = false
            systemShareProblem = nil
            toast = nil
            do {
                let cachedSource = try await systemShareCacheAfterRefresh(scope: scope)
                stage = "下载或读取原视频"
                let source: URL
                if let cachedSource { source = cachedSource }
                else { source = try await fetch() }
                try Task.checkCancellation()
                canUseOriginal = !usingOriginal && !currentCoverIsEmbedded
                let url: URL
                if canUseOriginal {
                    stage = "读取封面"
                    let cover: Data?
                    if cachedSource != nil {
                        guard let localCover = selectedShareCover ?? currentInlineCover?.image else {
                            throw APIError.network("暂时无法核对封面，可以分享本机已下载的原视频。")
                        }
                        cover = localCover
                    } else {
                        cover = try await coverForExport(imageRequired: session.newsroom == .thailand)
                    }
                    canUseOriginal = cover != nil
                    stage = "合成封面和视频"
                    if cover != nil && !currentCoverIsEmbedded { url = try await preparedVideo(cover: cover, downloadedVideo: source).url }
                    else { url = source }
                } else {
                    url = source
                }
                stage = "检查分享视频"
                if url != source, let problem = await ShareCheck.verify(url, expectedBytes: 0) {
                    throw problem
                }
                let asset = AVURLAsset(url: url)
                let duration = try await MediaAssetInspection.load(asset) { try await asset.load(.duration).seconds }
                guard duration.isFinite, duration >= 1 else {
                    throw APIError.server("这条作品的实际时长不到 1 秒，请确认原视频。")
                }
                try Task.checkCancellation()
                guard scope == session.accountScope, workID == work.id, session.isLoggedIn else { return }
                openSystemShare(video: url, caption: titleForSharing(work.title, newsroom: session.newsroom))
            } catch {
                guard !Task.isCancelled, !(error is CancellationError), scope == session.accountScope,
                      workID == work.id else { return }
                let failure = error as NSError
                Self.shareLog.error("System share preparation failed during \(stage, privacy: .public): \(failure.domain, privacy: .public) \(failure.code, privacy: .public)")
                let detail = (error as? APIError)?.errorDescription
                    ?? (canUseOriginal ? "可以重试合成，或直接分享已经下载的原视频。" : "可以重试。若仍失败，请检查手机剩余空间。")
                systemShareProblem = SystemShareProblem(message: "\(stage)时失败。\(detail)",
                                                        canUseOriginal: canUseOriginal, usingOriginal: usingOriginal)
                showingSystemShareProblem = true
            }
        }
    }

    @MainActor private func openSystemShare(video: URL, caption: String) {
        if !caption.isEmpty { UIPasteboard.general.string = caption }
        setHandoff(.pending, for: WorkShareHandoffs.systemPendingPlatform)
        shareRequest = PreparedShare(video: video, title: caption, allowsPhotoSave: false)
    }

    private func start(_ app: ShareDestination, openDouyinManually: Bool = false) {
        guard work.canShare == true else { return }
        let useDouyin = app == .douyin && DouyinShare.isConfigured && !openDouyinManually
        if app == .tiktok, session.newsroom == .thailand {
            guard working == nil, !coverUpdating else { return }
            tikTokPostizRequest = UUID()
            return
        }
        beginPreparation {
            guard working == nil else { return }
            let scope = session.accountScope
            working = "正在核对作品状态…"
            do {
                try await refreshForExport(scope: scope)
                if app == .douyin {
                    guard canContinueDouyin() else { return }
                    if useDouyin && !DouyinShare.hasConsent {
                        showDouyinConsent = true
                        return
                    }
                }
                await share(app, useDouyin: useDouyin, scope: scope)
            } catch {
                guard !Task.isCancelled, !(error is CancellationError), scope == session.accountScope else { return }
                let message = session.message(for: error)
                if useDouyin { setDouyinResult(message) }
                toast = message
            }
        }
    }

    private func canContinueDouyin() -> Bool {
        guard session.newsroom == .thailand || session.newsroom == .vietnam else { return true }
        guard work.review.state != "block" else {
            toast = "作品检查不建议发布，请处理后重新审核。"
            return false
        }
        guard needsDouyinReview, douyinReviewApproval != currentReviewSnapshot else { return true }
        guard session.user?.role == "admin" else {
            toast = "这条作品需要管理员人工审核后才能投稿到抖音。"
            return false
        }
        douyinReviewCandidate = currentReviewSnapshot
        showDouyinReview = true
        return false
    }

    @MainActor private func share(_ app: ShareDestination, useDouyin: Bool, scope: String) async {
        do {
            let needsCover = app == .douyin || session.newsroom == .thailand
            let cover = needsCover && currentCoverIsEmbedded
                ? nil : try await coverForExport(imageRequired: needsCover)
            guard scope == session.accountScope, session.isLoggedIn else { return }
            let prepared = try await preparedVideo(cover: cover)
            try Task.checkCancellation()
            let url = prepared.url
            guard scope == session.accountScope, session.isLoggedIn else { return }
            working = "正在读取视频时长…"
            let asset = AVURLAsset(url: url)
            let duration = try await MediaAssetInspection.load(asset) { try await asset.load(.duration).seconds }
            try Task.checkCancellation()
            guard duration.isFinite, duration >= 1 else {
                let message = "这条作品的实际时长不到 1 秒，请确认原视频。"
                if useDouyin { setDouyinResult(message) }
                toast = message
                return
            }
            if app == .douyin, !canContinueDouyin() { return }
            let caption = titleForSharing(work.title, newsroom: session.newsroom)
            if app == .facebook {
                openSystemShare(video: url, caption: caption)
                return
            }
            if !caption.isEmpty { UIPasteboard.general.string = caption }
            if useDouyin && duration <= 3 {
                let message = "抖音投稿需要超过 3 秒的视频。"
                setDouyinResult(message)
                toast = message
                return
            }
            working = "正在准备分享…"
            let useKuaishou = app == .kuaishou && session.newsroom == .thailand && KuaishouShare.canOpenVideo
            let saved = try await session.albums.saveWorkVideo(
                url, workID: work.id, scope: scope, version: prepared.version,
                requiresIdentifier: useDouyin || useKuaishou
            )
            guard scope == session.accountScope, session.isLoggedIn else { return }
            if useDouyin {
                guard let identifier = saved.identifier else {
                    throw APIError.server("抖音无法读取相册中的本次成片，请重新准备视频。")
                }
                working = "正在准备抖音投稿…"
                let platform = ShareDestination.douyin.rawValue
                let previouslyAwaiting = handoffs[platform] == .pending
                try await DouyinShare.shared.open(
                    [url], isVideo: true, title: caption, caption: caption, savedVideoIdentifier: identifier,
                    onPublicationResult: { published in
                        guard scope == session.accountScope, session.isLoggedIn else { return }
                        if published {
                            Task { await record(platform, scope: scope, verified: true) }
                        } else if !previouslyAwaiting {
                            setHandoff(nil, for: platform)
                        }
                    },
                    onStarted: {
                        setHandoff(.pending, for: platform)
                        setDouyinResult("等待抖音回执。发布后请在抖音选择返回本 App。")
                    },
                    validate: {
                        guard scope == session.accountScope, session.isLoggedIn else { throw CancellationError() }
                        guard canContinueDouyin() else { throw CancellationError() }
                    },
                    onResult: { message in
                        guard scope == session.accountScope, session.isLoggedIn else { return }
                        setDouyinResult(message)
                        toast = message
                    })
                return
            }
            if useKuaishou, let identifier = saved.identifier {
                working = "正在打开快手发布入口…"
                let handedOff = await KuaishouShare.openVideo(assetID: identifier)
                try Task.checkCancellation()
                guard scope == session.accountScope, session.isLoggedIn else { return }
                if handedOff {
                    if handoffs[app.rawValue] != .shared { setHandoff(.pending, for: app.rawValue) }
                    toast = "视频已交给快手，标题已复制。"
                    return
                }
            }
            if app == .douyin, !canContinueDouyin() { return }
            let opened = await app.open()
            guard scope == session.accountScope, session.isLoggedIn else { return }
            if opened && handoffs[app.rawValue] != .shared { setHandoff(.pending, for: app.rawValue) }
            let status = saved.alreadySaved ? "请在相册选择已保存的视频" : "视频已存到相册"
            toast = opened ? status + "，标题已复制。"
                : status + "，请手动打开\(app.rawValue)。"
        } catch {
            guard !Task.isCancelled, !(error is CancellationError), scope == session.accountScope else { return }
            let message = session.message(for: error)
            if useDouyin { setDouyinResult(message) }
            toast = message
        }
    }

    @MainActor private func save() async {
        guard working == nil, work.canShare == true else { return }
        let scope = session.accountScope
        working = "正在准备视频和封面…"
        defer { if !Task.isCancelled { working = nil } }
        do {
            try await refreshForExport(scope: scope)
            let cover = try await coverForExport(imageRequired: session.newsroom == .thailand)
            guard scope == session.accountScope, session.isLoggedIn else { return }
            let prepared = try await preparedVideo(cover: cover)
            try Task.checkCancellation()
            guard scope == session.accountScope, session.isLoggedIn else { return }
            working = cover == nil ? "正在保存视频…" : "正在保存视频和封面…"
            let image = try cover.map(temporaryCoverFile)
            defer { if let image { LocalStorage.delete([image]) } }
            let video = try await session.albums.saveWorkVideo(prepared.url, workID: work.id, scope: scope,
                                                               version: prepared.version)
            guard scope == session.accountScope, session.isLoggedIn else { return }
            if let image { try await PhotoSaver.saveImage(image) }
            guard scope == session.accountScope, session.isLoggedIn else { return }
            copyTitle()
            let saved = video.alreadySaved
                ? (image == nil ? "视频已在相册" : "已保存封面，视频已在相册")
                : (image == nil ? "视频已保存到相册" : "视频和封面已分别保存到相册")
            toast = work.title.isEmpty ? saved : saved + "，标题已复制"
        } catch {
            if !Task.isCancelled { toast = session.message(for: error) }
        }
    }

    @MainActor private func saveCoverImage() async {
        guard working == nil, work.canShare == true else { return }
        let scope = session.accountScope
        working = "正在保存封面…"
        defer { working = nil }
        do {
            try await refreshForExport(scope: scope)
            guard let cover = try await coverForExport(imageRequired: true) else { return }
            guard scope == session.accountScope, session.isLoggedIn else { return }
            let image = try temporaryCoverFile(cover)
            defer { LocalStorage.delete([image]) }
            try await PhotoSaver.saveImage(image)
            toast = "封面已保存到相册。"
        } catch {
            toast = session.message(for: error)
        }
    }

    @MainActor private func systemShareCacheAfterRefresh(scope: String) async throws -> URL? {
        guard session.newsroom == .vietnam else {
            try await refreshForExport(scope: scope)
            return nil
        }
        let token = session.token
        let key = sharePreloadKey
        do {
            try await refreshForExport(scope: scope, timeout: 5)
            return nil
        } catch let error as APIError {
            try Task.checkCancellation()
            guard scope == session.accountScope, token == session.token, session.isLoggedIn else {
                throw CancellationError()
            }
            // A current server refusal still takes precedence over the local copy.
            guard case .network = error, let key, key == sharePreloadKey, work.daysLeft > 0 else { throw error }
            let target = local
            let bytes = work.videoBytes
            LocalStorage.restoreWorkVideo(target)
            guard await cachedVideo(at: target, expectedBytes: bytes) else { throw error }
            try Task.checkCancellation()
            guard scope == session.accountScope, token == session.token, key == sharePreloadKey else {
                throw CancellationError()
            }
            return target
        }
    }

    @MainActor private func refreshForExport(scope: String, timeout: TimeInterval = 20) async throws {
        working = "正在核对作品状态…"
        let latest: Work = try await session.api.get("/works/\(work.id)", timeout: timeout)
        try Task.checkCancellation()
        guard scope == session.accountScope, session.isLoggedIn else { throw CancellationError() }
        work = latest
        guard latest.canShare == true else { throw APIError.server("没有作品分享权限。") }
        guard !latest.isNotAdopted else { throw APIError.server("请先恢复计入，再分享。") }
        guard latest.review.state != "checking" else { throw APIError.server("作品还在检查，请稍后再分享。") }
    }

    private struct ShareBody: Encodable {
        let platform: String
        let confirmed: Bool
        var activePlatformsOnly = true
    }

    private struct ShareHandoffBody: Encodable {
        let platform: String
    }

    private func shareHistoryRow(_ share: WorkShare, action: String) -> some View {
        HStack(spacing: 4) {
            Text(share.by).font(NewsFonts.caption.weight(.heavy)).foregroundStyle(Theme.brand)
            Text("\(action)\(share.platform ?? "其他") · \(Format.relative(share.at ?? ""))")
                .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
        }
    }

    @MainActor private func syncShareHandoff(_ platform: String, scope: String) async {
        guard scope == session.accountScope, session.isLoggedIn else { return }
        do {
            let latest: Work = try await session.api.post("/works/\(work.id)/share-handoffs",
                                                         ShareHandoffBody(platform: platform))
            guard scope == session.accountScope, session.isLoggedIn else { return }
            work.shareHandoffs = latest.shareHandoffs
        } catch {
            guard scope == session.accountScope, session.isLoggedIn else { return }
            toast = "已分享到\(platform)，记录已保存在本机，暂未同步。"
        }
    }

    private struct TitleBody: Encodable { let title: String }

    private struct AdoptionBody: Encodable {
        let notAdopted: Bool
        let reason: String?
    }

    @MainActor private func changeAdoption(notAdopted: Bool, reason: WorkAdoptionReason? = nil) async {
        guard canChangeAdoption, working == nil, !recordingPublication else { return }
        let scope = session.accountScope
        working = notAdopted ? "正在标记未采纳…" : "正在恢复采纳…"
        defer { working = nil }
        do {
            let latest: Work = try await session.api.put("/works/\(work.id)/adoption",
                AdoptionBody(notAdopted: notAdopted, reason: reason?.rawValue))
            guard scope == session.accountScope, session.isLoggedIn else { return }
            work = latest
            toast = notAdopted ? "已标记未采纳。" : "已恢复采纳。"
            await changed()
        } catch {
            if scope == session.accountScope { toast = session.message(for: error) }
        }
    }

    @MainActor private func record(_ platform: String, scope: String, verified: Bool = false) async {
        guard !recordingPublication, scope == session.accountScope, session.isLoggedIn else { return }
        if platform == "全部", !canRegisterAllPublications { return }
        if publishedPlatforms.contains(platform) {
            if handoffs[platform] != .shared { setHandoff(nil, for: platform) }
            return
        }
        recordingPublication = true
        defer { recordingPublication = false }
        do {
            let latest: Work = try await session.api.post("/works/\(work.id)/shares",
                ShareBody(platform: platform, confirmed: true))
            guard scope == session.accountScope, session.isLoggedIn else { return }
            work = latest
            if platform == "全部" {
                clearPendingSystemShare()
                for app in ShareDestination.allCases where handoffs[app.rawValue] != .shared {
                    setHandoff(nil, for: app.rawValue)
                }
                toast = "已一次登记全部平台，无需重复操作。"
            } else if handoffs[platform] != .shared { setHandoff(nil, for: platform) }
            await changed()
        } catch {
            guard scope == session.accountScope else { return }
            let reason = session.message(for: error)
            if verified {
                let message = "抖音已确认本次投稿（20000），作品登记失败。\(reason)"
                setDouyinResult(message)
                toast = message
            } else {
                toast = reason
            }
        }
    }

    @MainActor private func removePublication(_ platform: String) async {
        guard !recordingPublication, session.isLoggedIn else { return }
        let scope = session.accountScope
        recordingPublication = true
        defer { recordingPublication = false }
        do {
            let request = try session.api.request("DELETE", "/works/\(work.id)/shares/\(platform)")
            let latest: Work = try await session.api.send(request)
            guard scope == session.accountScope, session.isLoggedIn else { return }
            work = latest
            toast = "已撤销\(platform)的发布登记。"
            await changed()
        } catch {
            if scope == session.accountScope { toast = session.message(for: error) }
        }
    }

    @MainActor private func rename() async {
        let title = draftTitle.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !title.isEmpty, title.count <= 100 else {
            toast = "标题需要 1 到 100 字。"
            return
        }
        do {
            work = try await session.api.put("/works/\(work.id)", TitleBody(title: title))
            await changed()
        } catch {
            toast = session.message(for: error)
        }
    }

    @MainActor private func openManualEdit() async {
        guard !openingManualEdit, session.subtitleReview == nil, session.uploadProgress?.active != true else {
            toast = "请先完成正在编辑的手工剪辑。"
            return
        }
        let scope = session.accountScope
        let api = session.api
        let path = "/works/\(work.id)/manual-edit"
        var localFiles: [URL] = []
        var ready = false
        openingManualEdit = true
        defer {
            openingManualEdit = false
            if !ready { LocalStorage.delete(localFiles) }
        }
        do {
            let source: WorkManualEditSource = try await api.get(path)
            var materials: [LocalMaterial] = []
            for item in source.materials {
                guard item.fileExtension.range(of: "^[a-z0-9]{1,5}$", options: .regularExpression) != nil,
                      scope == session.accountScope, session.isLoggedIn else { return }
                let file = MediaPrep.workFolder.appendingPathComponent(UUID().uuidString)
                    .appendingPathExtension(item.fileExtension)
                let request = try api.request("GET", "\(path)/\(item.index)")
                localFiles.append(file)
                try await Transfer.download(request, to: file, expectedBytes: item.bytes) { _ in }
                let material = try await MediaPrep.downloadedMaterial(file, image: item.image)
                if material.fileURL != file {
                    LocalStorage.delete([file])
                    localFiles.append(material.fileURL)
                }
                materials.append(material)
            }
            guard scope == session.accountScope, session.isLoggedIn, !materials.isEmpty else { return }
            manualEdit = WorkManualEdit(title: source.title, script: source.script, layout: source.layout,
                                        frameFit: source.frameFit, scriptStyle: source.scriptStyle,
                                        originalAudio: source.originalAudio, sourceSubtitles: source.sourceSubtitles,
                                        materials: materials)
            ready = true
        } catch {
            if scope == session.accountScope { toast = session.message(for: error) }
        }
    }
}

private struct WorkManualEditSource: Decodable {
    struct Material: Decodable {
        let index: Int
        let fileExtension: String
        let bytes: Int
        let image: Bool

        enum CodingKeys: String, CodingKey {
            case index, bytes, image
            case fileExtension = "extension"
        }
    }

    let title: String
    let script: String
    let layout: String?
    let frameFit: String?
    let scriptStyle: String?
    let originalAudio: Bool
    let sourceSubtitles: Bool
    let materials: [Material]
}

private struct WorkManualEdit: Identifiable {
    let id = UUID()
    let title: String
    let script: String
    let layout: String?
    let frameFit: String?
    let scriptStyle: String?
    let originalAudio: Bool
    let sourceSubtitles: Bool
    let materials: [LocalMaterial]
}

/// 打分规则：作品评分卡上的「?」点开。内容由服务器给，和实际打分用的是同一套。
private struct WorkWithdrawalRequest: Encodable {
    let videoBytes: Int
    var localSaved = true
}

private struct WorkWithdrawal: Decodable {
    let workId: String
    let withdrawn: Bool
    let previouslyPublished: Bool
}

private struct WorkLocalDraftsView: View {
    @EnvironmentObject private var session: AppSession
    @Environment(\.dismiss) private var dismiss
    @ObservedObject private var store = WorkLocalDrafts.shared
    @State private var selected: WorkLocalDrafts.Entry?
    var body: some View {
        NavigationStack {
            List {
                Section {
                    ForEach(store.visible(session.accountScope)) { entry in
                        Button { selected = entry } label: {
                            VStack(alignment: .leading, spacing: 5) {
                                Text(entry.title).foregroundStyle(Theme.ink)
                                Text(entry.withdrawn ? "已撤回 · 仅保存在本机" : "已保存视频 · 待确认撤回")
                                    .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                            }.padding(.vertical, 4)
                        }
                    }
                } footer: { Text("草稿保存在这台设备，退出账号后仍保留，仅原账号可见。卸载 App 会删除本地草稿。") }
            }
            .navigationTitle("本地草稿")
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("关闭") { dismiss() } } }
            .sheet(item: $selected) { WorkLocalDraftDetail(initial: $0) }
        }
        .task { store.reload(session.accountScope) }
        .onChange(of: session.accountScope) { _, _ in dismiss() }
    }
}

private struct WorkLocalDraftDetail: View {
    let initial: WorkLocalDrafts.Entry
    @EnvironmentObject private var session: AppSession
    @Environment(\.dismiss) private var dismiss
    @ObservedObject private var store = WorkLocalDrafts.shared
    @ObservedObject private var queue = WorksQueue.shared
    @State private var title = ""
    @State private var picker: PhotosPickerItem?
    @State private var busy = false
    @State private var error: String?
    @State private var deleteConfirmation = false
    @State private var notice: ProcessingNotice?
    @State private var editingOriginal = false
    private var entry: WorkLocalDrafts.Entry { store.visible(initial.scope).first { $0.id == initial.id } ?? initial }
    private var queued: Bool { queue.visible(for: initial.scope).contains { $0.sourceDraftID == initial.id && $0.step != .done } }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    VideoPlayer(player: AVPlayer(url: store.video(entry))).frame(height: 240)
                    TextField("作品标题", text: $title, axis: .vertical).textFieldStyle(.roundedBorder)
                        .disabled(busy || queued || !entry.withdrawn)
                    Text(entry.withdrawn ? "仅保存在本机，修改后可重新上传。" : "视频已保存在本机，尚未确认作品已撤回。")
                        .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                    if entry.withdrawn {
                        if entry.file == "video.mp4" {
                            Button("返回原成片修改封面／再次推送") { editingOriginal = true }
                                .buttonStyle(PrimaryButtonStyle()).disabled(busy || queued)
                        }
                        Button("保存标题") { saveTitle() }.buttonStyle(SoftButtonStyle()).disabled(busy || queued)
                        PhotosPicker(selection: $picker, matching: .videos, preferredItemEncoding: .current) {
                            Label("换视频", systemImage: "photo.on.rectangle")
                        }.buttonStyle(SoftButtonStyle()).disabled(busy || queued)
                        Button(queued ? "已加入上传队列" : "重新上传作品") { submit() }
                            .buttonStyle(PrimaryButtonStyle()).disabled(busy || queued || title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || title.count > 100)
                    } else {
                        Button("继续确认撤回") { Task { await confirmWithdrawal() } }
                            .buttonStyle(PrimaryButtonStyle()).disabled(busy)
                    }
                    if busy { ProgressView("正在处理…") }
                    if let error { Text(error).foregroundStyle(Theme.cautionInk) }
                    Button("删除本地草稿", role: .destructive) { deleteConfirmation = true }.disabled(busy || queued)
                }.padding(16)
            }
            .navigationTitle("作品草稿").navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("关闭") { dismiss() } } }
        }
        .onAppear { title = entry.title }
        .onChange(of: picker) { _, pick in
            guard let pick else { return }
            picker = nil
            Task { await replaceVideo(pick) }
        }
        .onChange(of: session.accountScope) { _, _ in dismiss() }
        .alert("删除本地草稿", isPresented: $deleteConfirmation) {
            Button("删除", role: .destructive) { store.remove(entry.id, scope: initial.scope); dismiss() }
            Button("取消", role: .cancel) {}
        } message: { Text("会删除这台设备保存的草稿视频。") }
        .sheet(item: $notice) { notice in ProcessingConsentView(notice: notice) { submit() } }
        .sheet(isPresented: $editingOriginal) {
            NavigationStack {
                JobDetailView(jobID: entry.id, initial: nil)
                    .toolbar { ToolbarItem(placement: .cancellationAction) { Button("关闭") { editingOriginal = false } } }
            }
        }
        .onChange(of: store.visible(initial.scope).contains { $0.id == initial.id }) { _, exists in
            if !exists { dismiss() }
        }
    }

    private func saveTitle() {
        do {
            let text = title.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !text.isEmpty, text.count <= 100 else { throw APIError.network("标题须为1至100字。") }
            var draft = entry; draft.title = text; try store.update(draft)
            error = nil
        } catch { self.error = session.message(for: error) }
    }
    @MainActor private func confirmWithdrawal() async {
        guard !busy, initial.scope == session.accountScope else { return }
        busy = true; error = nil; defer { busy = false }
        let api = session.api
        let newsroom = session.newsroom
        do {
            guard await ShareCheck.verify(store.video(entry), expectedBytes: Int(entry.bytes)) == nil else {
                throw APIError.network("本地视频不完整，原作品不能撤回，请回作品页重新保存。")
            }
            guard initial.scope == session.accountScope, api.token == session.token else { throw CancellationError() }
            let result: WorkWithdrawal = try await api.post("/works/\(entry.id)/withdraw", WorkWithdrawalRequest(videoBytes: entry.work.videoBytes))
            guard result.withdrawn, result.workId == entry.id else { throw APIError.network("尚未确认撤回，请稍后重试。") }
            session.workWithdrawn(result.workId, scope: initial.scope, newsroom: newsroom)
            var updated = entry
            updated.withdrawn = true
            do { try store.update(updated) }
            catch { self.error = "作品已撤回，本地草稿状态保存失败。可重新确认。" }
        } catch { self.error = session.message(for: error) }
    }
    @MainActor private func replaceVideo(_ pick: PhotosPickerItem) async {
        guard !busy, entry.withdrawn, !queued else { return }
        busy = true; error = nil; defer { busy = false }
        do {
            let material = try await MediaPrep.load(pick)
            defer { LocalStorage.delete([material.fileURL]) }
            guard initial.scope == session.accountScope else { return }
            guard material.duration > 0, material.fileSize <= MediaPrep.finishedWorkLimitBytes else {
                throw APIError.network("请选择可正常播放且不超过\(MediaPrep.finishedWorkLimitMB) MB的视频。")
            }
            try store.replace(entry, material: material)
        } catch { self.error = session.message(for: error) }
    }
    @MainActor private func submit() {
        guard !busy, !queued, entry.withdrawn, initial.scope == session.accountScope else { return }
        if let processing = session.options?.processing, !session.hasProcessingConsent(processing) { notice = processing; return }
        busy = true
        Task { @MainActor in
            error = nil; defer { busy = false }
            do {
                saveTitle()
                guard error == nil else { return }
                let draft = entry
                guard await ShareCheck.verify(store.video(draft), expectedBytes: Int(draft.bytes)) == nil else {
                    throw APIError.network("草稿视频无法读取，请换视频后再上传。")
                }
                guard initial.scope == session.accountScope else { return }
                let temporary = LocalStorage.tempFolder.appendingPathComponent(UUID().uuidString).appendingPathExtension(store.video(draft).pathExtension)
                try FileManager.default.copyItem(at: store.video(draft), to: temporary)
                let material = LocalMaterial(kind: .video, fileURL: temporary, thumbnail: nil, duration: draft.seconds, originalFilename: "草稿视频." + temporary.pathExtension)
                guard queue.add([material], session: session, title: draft.title, sourceDraftID: draft.id) == 0 else {
                    throw APIError.network("没有加入上传队列，草稿仍保留，请重试。")
                }
                dismiss()
            } catch { self.error = session.message(for: error) }
        }
    }
}

private struct WorkScoreRulesSheet: View {
    let rules: [WorkScoreRule]
    let note: String
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    if !note.isEmpty {
                        Text(note).font(NewsFonts.subheadline).foregroundStyle(Theme.ink)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    ForEach(rules) { rule in
                        VStack(alignment: .leading, spacing: 4) {
                            HStack {
                                Text(rule.label).font(NewsFonts.body.weight(.bold)).foregroundStyle(Theme.ink)
                                Spacer()
                                Text("满分 \(rule.max)")
                                    .font(NewsFonts.caption.weight(.semibold).monospacedDigit())
                                    .foregroundStyle(Theme.brand)
                            }
                            Text(rule.rule).font(NewsFonts.subheadline).foregroundStyle(Theme.inkMuted)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        .padding(12)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(Theme.sunken, in: RoundedRectangle(cornerRadius: 12))
                    }
                    Text("平台规则检查（暴力血腥、露脸、违规字词）是另外一项，不算在分数里。")
                        .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .padding(16)
            }
            .navigationTitle("打分规则")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) { Button("完成") { dismiss() } }
            }
        }
        .presentationDetents([.medium, .large])
    }
}

private struct WorkShareCoverPicker: View {
    let landscape: Bool
    let selected: Int
    let choices: [Data]
    let problem: String?
    let retry: () -> Void
    let onSelect: (Int) -> Void
    let saveCover: () -> Void
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            ScrollView {
                Group {
                    if let message = problem {
                        VStack(spacing: 12) {
                            Text(message)
                            Button("重新加载", action: retry)
                        }
                    } else if choices.isEmpty {
                        ProgressView("正在加载封面…")
                    } else {
                        VStack(alignment: .leading, spacing: 14) {
                            HStack(alignment: .top, spacing: 10) {
                                ForEach(choices.indices, id: \.self) { index in
                                    coverButton(index)
                                }
                            }
                            Text("所选封面用于播放前的预览，也会放在导出视频开头 1 秒。")
                            Button {
                                dismiss()
                                saveCover()
                            } label: {
                                Label("保存选中封面到相册", systemImage: "arrow.down.to.line")
                            }
                            .buttonStyle(OutlineButtonStyle(height: 44))
                        }
                    }
                }
                .font(NewsFonts.subheadline)
                .frame(maxWidth: .infinity)
                .padding(18)
            }
            .navigationTitle("更换封面")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("完成") { dismiss() }
                }
            }
        }
    }

    private func coverButton(_ index: Int) -> some View {
        let number = index + 1
        let title = index == 0 ? "原封面" : "封面 \(number)"
        return Button {
            onSelect(number)
        } label: {
            VStack(spacing: 8) {
                if let image = UIImage(data: choices[index]) {
                    Image(uiImage: image).resizable().scaledToFit()
                        .frame(maxWidth: .infinity)
                        .aspectRatio(landscape ? 16.0 / 9 : 9.0 / 16, contentMode: .fit)
                        .clipShape(RoundedRectangle(cornerRadius: 8))
                        .overlay {
                            RoundedRectangle(cornerRadius: 8)
                                .strokeBorder(selected == number ? Theme.brand : Theme.cardLine, lineWidth: selected == number ? 3 : 1)
                        }
                }
                Text(title).foregroundStyle(selected == number ? Theme.brand : Theme.ink)
            }
            .frame(maxWidth: .infinity)
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(selected == number ? .isSelected : [])
    }

}

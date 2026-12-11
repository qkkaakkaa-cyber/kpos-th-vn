import SwiftUI

struct WorkPoints: Codable, Hashable {
    let amount: Int
    let base: Int
    let bonus: Int
    let tier: String
    let tierLabel: String
    let freshLabel: String
}

struct WorkPointsStatus: View {
    let points: WorkPoints

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            switch points.tier {
            case "review":
                Text("待人工审核").foregroundStyle(Theme.cautionInk)
                Text("待核对新闻日期 · 基础 \(points.base) 积分").font(NewsFonts.caption)
            case "old":
                Text("人工确认旧闻 · 0 积分")
            case "not_adopted":
                Text("未采纳 · 0 积分")
            default:
                Text(points.bonus > 0 ? "\(points.base) + \(points.bonus) 积分" : "\(points.amount) 积分")
                    .foregroundStyle(Theme.brandDeep)
                Text(points.bonus > 0 ? "\(points.tierLabel) · \(points.freshLabel)" : points.tierLabel)
                    .font(NewsFonts.caption)
            }
        }
        .font(NewsFonts.subheadline.weight(.semibold))
        .foregroundStyle(Theme.inkMuted)
        .accessibilityElement(children: .combine)
    }
}

private struct PointsRules: Decodable {
    struct Group: Decodable {
        let title: String
        let items: [String]
    }
    let notes: [String]
    let sections: [Group]?
}

private struct PointsSummary: Codable {
    struct GenerationEvent: Codable, Identifiable {
        let id, taskId, title, kind, reason: String
        let delta: Int
        let at: Double
    }
    struct Stats: Codable {
        let submitted, published, scoreTotal, scored, rejected, pending, blocked: Int
        let scoreAvg, rejectionRate: Double?
    }
    struct Day: Codable {
        let count: Int
        let amount: Int
        let left: Int
    }
    struct Month: Codable {
        struct Tier: Codable, Identifiable {
            let tier: String
            let label: String
            let count: Int
            let amount: Int
            var id: String { tier }
        }
        let key: String
        let count: Int
        let amount: Int
        let bonus: Int
        let tiers: [Tier]
    }
    struct Activity: Codable, Identifiable {
        struct Event: Codable {
            let at: Double
            let delta, amount, base, bonus: Int
            let reason: String
        }
        let id: String
        let title: String
        let day: String
        let score: Int?
        let newsAt: String?
        let outlet: String
        let points: WorkPoints
        let bookedAt, updatedAt: Double?
        let events: [Event]

        private enum CodingKeys: CodingKey { case id, title, day, score, newsAt, outlet, bookedAt, updatedAt, events }

        init(from decoder: Decoder) throws {
            let values = try decoder.container(keyedBy: CodingKeys.self)
            id = try values.decode(String.self, forKey: .id)
            title = try values.decode(String.self, forKey: .title)
            day = try values.decode(String.self, forKey: .day)
            score = try values.decodeIfPresent(Int.self, forKey: .score)
            newsAt = try values.decodeIfPresent(String.self, forKey: .newsAt)
            outlet = try values.decode(String.self, forKey: .outlet)
            bookedAt = try values.decodeIfPresent(Double.self, forKey: .bookedAt)
            updatedAt = try values.decodeIfPresent(Double.self, forKey: .updatedAt)
            events = try values.decodeIfPresent([Event].self, forKey: .events) ?? []
            points = try WorkPoints(from: decoder)
        }

        func encode(to encoder: Encoder) throws {
            var values = encoder.container(keyedBy: CodingKeys.self)
            try values.encode(id, forKey: .id)
            try values.encode(title, forKey: .title)
            try values.encode(day, forKey: .day)
            try values.encodeIfPresent(score, forKey: .score)
            try values.encodeIfPresent(newsAt, forKey: .newsAt)
            try values.encode(outlet, forKey: .outlet)
            try values.encodeIfPresent(bookedAt, forKey: .bookedAt)
            try values.encodeIfPresent(updatedAt, forKey: .updatedAt)
            try values.encode(events, forKey: .events)
            try points.encode(to: encoder)
        }
    }
    let earnedTotal: Int
    let balance, spentTotal: Int?
    let generationEvents: [GenerationEvent]?
    let generationEventsTotal, nextGenerationOffset: Int?
    var currentPoints: Int { balance ?? earnedTotal }
    let today: Day
    let periodStart: String?
    let stats: Stats?
    let worksTotal, nextOffset: Int?
    let month: Month
    let works: [Activity]
    let review: [Activity]
}

/// Keep a points request alive across feed refreshes and share it between cards.
@MainActor
private enum PointsSummaryLoader {
    private struct Request {
        let id: UUID
        let task: Task<PointsSummary, Error>
    }
    private static var requests: [String: Request] = [:]
    private static var snapshots: [String: PointsSummary] = [:]

    static func cached(scope: String) -> PointsSummary? {
        if let value = snapshots[scope] { return value }
        let value = WorkspaceOptionsCache.load(PointsSummary.self, scope: "points-summary|" + scope, decoder: API.decoder)
        snapshots[scope] = value
        return value
    }

    static func load(scope: String, api: API) async throws -> PointsSummary {
        if let request = requests[scope] { return try await request.task.value }
        let id = UUID()
        let task = Task { () throws -> PointsSummary in
            try await api.get("/works/pay", timeout: 15)
        }
        requests[scope] = Request(id: id, task: task)
        defer { if requests[scope]?.id == id { requests[scope] = nil } }
        let value = try await task.value
        snapshots[scope] = value
        if let data = try? API.encoder.encode(value) {
            WorkspaceOptionsCache.save(data, scope: "points-summary|" + scope)
        }
        return value
    }
}

/// Personal trial-period summary, independent of the feed's date and publication filters.
struct WorkPointsSummaryCard: View {
    let refreshID: UUID
    @EnvironmentObject private var session: AppSession
    @State private var summary: PointsSummary?
    @State private var issue = false
    @State private var loadedScope = ""
    @State private var statisticsExpanded = false
    @State private var refreshing = false
    @State private var requestID = UUID()

    /// 普通版（creator 账号）不显示员工专用的内容。
    var body: some View {
        if !session.isCreator { staffBody }
    }

    @ViewBuilder private var staffBody: some View {
        VStack(alignment: .leading, spacing: 12) {
            NavigationLink { WorkPointsView() } label: {
                HStack {
                    VStack(alignment: .leading, spacing: 4) {
                        Text("当前积分").font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                        Text(summary.map { "\($0.currentPoints) 积分" } ?? "—")
                            .font(NewsFonts.system(size: 28, weight: .heavy)).foregroundStyle(Theme.brandDeep)
                    }
                    Spacer()
                    Label("积分流水", systemImage: "chevron.right").font(NewsFonts.subheadline)
                }
            }.buttonStyle(.plain)
            DisclosureGroup(isExpanded: $statisticsExpanded) {
                VStack(alignment: .leading, spacing: 12) {
                    if let summary, let stats = summary.stats {
                        LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible()), GridItem(.flexible())], alignment: .leading, spacing: 12) {
                            metric("总评分", "\(stats.scoreTotal) 分")
                            metric("平均评分", stats.scoreAvg.map { String(format: "%.1f / 100", $0) } ?? "—")
                            metric("退稿率", stats.rejectionRate.map { String(format: "%.1f%%", $0) } ?? "—")
                            metric("提交作品", "\(stats.submitted) 个")
                            metric("已发布", "\(stats.published) 个")
                            metric("未采纳", "\(stats.rejected) 个")
                        }
                        Text("待检查 \(stats.pending) · 检查未通过 \(stats.blocked) · 今日 \(summary.today.amount) 积分")
                            .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                        if let start = summary.periodStart {
                            Text("自 \(start.prefix(10)) 00:00 起（泰国时间）")
                                .font(NewsFonts.caption2).foregroundStyle(Theme.inkMuted)
                        }
                        Text("退稿率 = 人工未采纳 ÷ 提交作品；总评分为各作品评分之和。")
                            .font(NewsFonts.caption2).foregroundStyle(Theme.inkMuted)
                    }
                    NavigationLink(value: WorkProfileRoute(workID: nil)) { Text("我的主页 ›") }
                        .font(NewsFonts.subheadline)
                    NavigationLink { WorkPointsRulesView() } label: {
                        Label("积分规则", systemImage: "info.circle")
                    }
                    .font(NewsFonts.subheadline)
                    Text("可以一次选多个视频，选好后加入上传队列，在「作品」里查看审核和发布状态。")
                        .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                    Text("没网、切到后台都不丢，有网自动接着传。单个视频最多 \(MediaPrep.finishedWorkLimitMB) MB，服务器保留 3 天。")
                        .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                }
                .padding(.top, 8)
            } label: {
                Text(statisticsExpanded ? "收起统计与说明" : "展开统计与说明")
                    .font(NewsFonts.caption)
            }
            .tint(Theme.brand)
            if issue {
                if summary != nil { Text("暂未更新，显示上次积分").font(NewsFonts.caption).foregroundStyle(Theme.inkMuted) }
                Button("重新加载积分") { Task { await load() } }
            } else if summary == nil { ProgressView("正在加载积分…") }
            else if refreshing { Text("正在更新积分…").font(NewsFonts.caption).foregroundStyle(Theme.inkMuted) }
        }
        .padding(14).background(Theme.card, in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(Theme.cardLine))
        .task(id: session.accountScope) { await load() }
        .onChange(of: refreshID) { Task { await load() } }
        .onChange(of: session.jobsRevision) { Task { await load() } }
    }

    private func metric(_ name: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(name).font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
            Text(value).font(NewsFonts.subheadline.weight(.bold))
        }
    }

    @MainActor private func load() async {
        let scope = session.accountScope
        if loadedScope != scope {
            summary = PointsSummaryLoader.cached(scope: scope)
            statisticsExpanded = false
            loadedScope = scope
        }
        let id = UUID()
        requestID = id
        refreshing = true
        defer { if requestID == id { refreshing = false } }
        issue = false
        do {
            let result = try await PointsSummaryLoader.load(scope: scope, api: session.api)
            guard requestID == id, scope == session.accountScope, !Task.isCancelled else { return }
            summary = result
        } catch { if requestID == id, scope == session.accountScope, !Task.isCancelled { issue = true } }
    }
}

private struct PointsOverview: Decodable {
    struct Pending: Decodable, Identifiable {
        let id: String
        let name: String
        let title: String
        let day: String
        let base: Int
        let newsAt: String?
        let outlet: String
        let event: String
    }
    struct Staff: Decodable {
        let name: String
        let earnedTotal: Int
        let balance: Int?
    }
    let staff: [Staff]
    let review: [Pending]
}

struct WorkUploadPoints: View {
    @EnvironmentObject private var session: AppSession
    @State private var summary: PointsSummary?
    @State private var unavailable = false

    /// 普通版（creator 账号）不显示员工专用的内容。
    var body: some View {
        if !session.isCreator { staffBody }
    }

    @ViewBuilder private var staffBody: some View {
        if session.newsroom == .thailand {
            VStack(alignment: .leading, spacing: 8) {
                NavigationLink {
                    WorkPointsView()
                } label: {
                    Label("我的积分", systemImage: "list.bullet.clipboard")
                }
                if let summary {
                    Text("当前 \(summary.currentPoints) 积分")
                        .font(NewsFonts.subheadline.weight(.bold))
                    Text("今日 \(summary.today.amount) 积分 · 还可提交 \(summary.today.left) 条")
                        .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                    if let start = summary.periodStart {
                        Text("自 \(start.prefix(10)) 00:00 起 · 泰国时间")
                            .font(NewsFonts.caption2).foregroundStyle(Theme.inkMuted)
                    }
                } else if unavailable {
                    Button("重新加载积分") { Task { await load() } }
                        .font(NewsFonts.caption)
                } else {
                    ProgressView("正在加载积分…").font(NewsFonts.caption)
                }
                NavigationLink {
                    WorkPointsRulesView()
                } label: {
                    Label("积分规则", systemImage: "info.circle")
                }
                .font(NewsFonts.subheadline)
            }
            .buttonStyle(.borderless)
            .task(id: session.accountScope) {
                summary = PointsSummaryLoader.cached(scope: session.accountScope)
                await load()
            }
        }
    }

    @MainActor private func load() async {
        let scope = session.accountScope
        unavailable = false
        do {
            let result = try await PointsSummaryLoader.load(scope: scope, api: session.api)
            guard scope == session.accountScope, !Task.isCancelled else { return }
            summary = result
        } catch {
            guard scope == session.accountScope, !Task.isCancelled else { return }
            unavailable = true
        }
    }
}

private struct WorkPointsRulesView: View {
    @EnvironmentObject private var session: AppSession
    @State private var rules: PointsRules?
    @State private var issue: String?

    var body: some View {
        List {
            if let rules {
                if let sections = rules.sections {
                    ForEach(sections, id: \.title) { group in
                        Section(group.title) { lines(group.items) }
                    }
                } else {
                    lines(rules.notes)
                }
            } else if let issue {
                Text(issue).foregroundStyle(Theme.cautionInk)
                Button("重新加载") { Task { await load() } }
            } else {
                ProgressView()
            }
        }
        .listStyle(.insetGrouped)
        .navigationTitle("积分规则")
        .task(id: session.accountScope) {
            rules = nil
            await load()
        }
    }

    private func lines(_ items: [String]) -> some View {
        ForEach(items, id: \.self) { Text($0).font(NewsFonts.body) }
    }

    @MainActor private func load() async {
        let scope = session.accountScope
        issue = nil
        do {
            let result: PointsRules = try await session.api.get("/works/pay/rules")
            guard scope == session.accountScope, !Task.isCancelled else { return }
            rules = result
        } catch {
            guard scope == session.accountScope, !Task.isCancelled else { return }
            issue = session.message(for: error)
        }
    }
}

struct WorkPointsView: View {
    var admin = false

    @EnvironmentObject private var session: AppSession
    @State private var summary: PointsSummary?
    @State private var overview: PointsOverview?
    @State private var issue: String?
    @State private var reviewing: String?
    @State private var confirmOld = false
    @State private var oldCandidate: PointsOverview.Pending?
    @State private var ledger: [PointsSummary.Activity] = []
    @State private var nextOffset: Int?
    @State private var loadingMore = false
    @State private var generationLedger: [PointsSummary.GenerationEvent] = []
    @State private var nextGenerationOffset: Int?
    @State private var loadingGenerations = false

    var body: some View {
        List {
            if !admin {
                NavigationLink("积分规则") { WorkPointsRulesView() }
            }
            if let issue {
                Section {
                    Text(issue).foregroundStyle(Theme.cautionInk)
                    Button("重新加载") { Task { await load() } }
                }
            }
            if let overview, admin {
                adminSections(overview)
            } else if let summary, !admin {
                personalSections(summary)
            } else if issue == nil {
                ProgressView().frame(maxWidth: .infinity)
            }
        }
        .navigationTitle(admin ? "积分审核" : "我的积分")
        .listStyle(.insetGrouped)
        .task(id: session.accountScope) {
            summary = nil
            overview = nil
            await load()
        }
        .refreshable { await load() }
        .alert("确认旧闻", isPresented: $confirmOld, presenting: oldCandidate) { row in
            Button("确认旧闻", role: .destructive) { Task { await decide(row, kind: "old") } }
            Button("取消", role: .cancel) {}
        } message: { row in
            Text("确认「\(row.title)」为旧闻后，这条作品记 0 积分。")
        }
    }

    @ViewBuilder private func personalSections(_ summary: PointsSummary) -> some View {
        Section {
            VStack(alignment: .leading, spacing: 4) {
                Text("当前积分").font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                Text("\(summary.currentPoints) 积分")
                    .font(NewsFonts.system(size: 32, weight: .heavy).monospacedDigit())
                    .foregroundStyle(Theme.brandDeep)
            }
            .accessibilityElement(children: .combine)
            LabeledContent("今天提交", value: "\(summary.today.count) 条")
            LabeledContent("作品累计所得", value: "\(summary.earnedTotal) 积分")
            LabeledContent("剪辑净消耗", value: "\(summary.spentTotal ?? 0) 积分")
            if let start = summary.periodStart {
                Text("统计自 \(start.prefix(10)) 00:00 起（泰国时间）")
                    .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
            }
            LabeledContent("今天积分", value: "\(summary.today.amount) 积分")
            LabeledContent("今天还可提交", value: "\(summary.today.left) 条")
        }
        Section("本月 · \(summary.month.key)") {
            LabeledContent("\(summary.month.count) 条", value: "\(summary.month.amount) 积分")
            LabeledContent("时效加分", value: "\(summary.month.bonus) 积分")
            ForEach(summary.month.tiers.filter { $0.count > 0 }) { tier in
                LabeledContent(tier.label, value: "\(tier.count) 条 · \(tier.amount) 积分")
            }
        }
        if !summary.review.isEmpty {
            Section("待人工审核") {
                ForEach(summary.review) { activityRow($0) }
            }
        }
        Section("积分流水 · 共 \(summary.worksTotal ?? summary.works.count) 篇稿件") {
            let booked = ledger.filter { $0.points.tier != "review" }
            if booked.isEmpty { Text("暂无积分明细").foregroundStyle(Theme.inkMuted) }
            ForEach(booked) { activityRow($0) }
            if nextOffset != nil {
                Button(loadingMore ? "正在加载…" : "查看更多积分流水") { Task { await loadMore() } }
                    .disabled(loadingMore)
            }
        }
        Section("剪辑扣分与退回") {
            if generationLedger.isEmpty { Text("暂无剪辑扣分").foregroundStyle(Theme.inkMuted) }
            ForEach(generationLedger) { event in
                VStack(alignment: .leading, spacing: 4) {
                    Text(event.title).font(NewsFonts.subheadline.weight(.bold))
                    Text("\(event.reason) · \(event.delta > 0 ? "+" : "")\(event.delta) 积分")
                        .font(NewsFonts.subheadline).foregroundStyle(Theme.brandDeep)
                    Text(ledgerTime(event.at)).font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                }
            }
            if nextGenerationOffset != nil {
                Button(loadingGenerations ? "正在加载…" : "查看更多扣分与退回") {
                    Task { await loadMoreGenerations() }
                }.disabled(loadingGenerations)
            }
        }
    }

    private func activityRow(_ row: PointsSummary.Activity) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            Text(row.title).font(NewsFonts.subheadline.weight(.bold))
            Text(row.day).font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
            if let score = row.score {
                Text("评分 \(score) / 100").font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
            }
            WorkPointsStatus(points: row.points)
            if !["review", "old", "not_adopted"].contains(row.points.tier) {
                Text("基础 \(row.points.base) + 时效 \(row.points.bonus) = 合计 \(row.points.amount) 积分")
                    .font(NewsFonts.caption).foregroundStyle(Theme.brandDeep)
            }
            if let at = row.bookedAt {
                Text("首次登记 \(ledgerTime(at))").font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
            }
            if let at = row.updatedAt, at != row.bookedAt {
                Text("最近核对 \(ledgerTime(at))").font(NewsFonts.caption2).foregroundStyle(Theme.inkMuted)
            }
            if !row.events.isEmpty {
                DisclosureGroup("积分变动记录") {
                    ForEach(Array(row.events.enumerated()), id: \.offset) { _, event in
                        VStack(alignment: .leading, spacing: 3) {
                            Text("\(event.delta >= 0 ? "+" : "")\(event.delta) 积分 · 变动后 \(event.amount) 积分")
                            Text(event.reason)
                            Text(ledgerTime(event.at))
                        }.font(NewsFonts.caption).padding(.vertical, 3)
                    }
                }.font(NewsFonts.caption)
            }
            reportInfo(outlet: row.outlet, at: row.newsAt)
        }
        .padding(.vertical, 4)
    }

    private func ledgerTime(_ timestamp: Double) -> String {
        let formatter = DateFormatter()
        formatter.timeZone = TimeZone(identifier: "Asia/Bangkok")
        formatter.dateFormat = "yyyy-MM-dd HH:mm:ss"
        return formatter.string(from: Date(timeIntervalSince1970: timestamp)) + "（泰国时间）"
    }

    @MainActor private func loadMoreGenerations() async {
        guard let offset = nextGenerationOffset, !loadingGenerations else { return }
        let scope = session.accountScope
        loadingGenerations = true
        defer { loadingGenerations = false }
        do {
            let result: PointsSummary = try await session.api.get("/works/pay", query: [URLQueryItem(name: "generation_offset", value: "\(offset)")])
            guard scope == session.accountScope, !Task.isCancelled else { return }
            let known = Set(generationLedger.map(\.id))
            generationLedger += (result.generationEvents ?? []).filter { !known.contains($0.id) }
            nextGenerationOffset = result.nextGenerationOffset
        } catch { if scope == session.accountScope { issue = session.message(for: error) } }
    }

    @MainActor private func loadMore() async {
        guard let offset = nextOffset, !loadingMore else { return }
        let scope = session.accountScope
        loadingMore = true
        defer { loadingMore = false }
        do {
            let result: PointsSummary = try await session.api.get("/works/pay", query: [URLQueryItem(name: "offset", value: String(offset))])
            guard scope == session.accountScope, !Task.isCancelled else { return }
            let known = Set(ledger.map(\.id))
            ledger += result.works.filter { !known.contains($0.id) }
            nextOffset = result.nextOffset
        } catch { if scope == session.accountScope { issue = session.message(for: error) } }
    }

    @ViewBuilder private func reportInfo(outlet: String, at: String?) -> some View {
        let parts = [outlet.isEmpty ? nil : outlet, at?.replacingOccurrences(of: "T", with: " ")]
            .compactMap { $0 }
        if !parts.isEmpty {
            Text(parts.joined(separator: " · ")).font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
        }
    }

    @ViewBuilder private func adminSections(_ overview: PointsOverview) -> some View {
        Section("待人工审核 · \(overview.review.count) 条") {
            if overview.review.isEmpty { Text("暂无待审核作品").foregroundStyle(Theme.inkMuted) }
            ForEach(overview.review) { row in
                VStack(alignment: .leading, spacing: 7) {
                    Text(row.title).font(NewsFonts.subheadline.weight(.bold))
                    Text("\(row.name) · \(row.day) · 基础 \(row.base) 积分")
                        .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                    if !row.event.isEmpty {
                        Text(row.event).font(NewsFonts.subheadline)
                            .accessibilityLabel("新闻大脑匹配 \(row.event)")
                    }
                    reportInfo(outlet: row.outlet, at: row.newsAt)
                    HStack {
                        Menu("成立") {
                            Button("按基础积分") { Task { await decide(row, kind: "normal") } }
                            Button("早上做当天新闻 +2") { Task { await decide(row, kind: "morning") } }
                        }
                        Spacer()
                        Button("确认旧闻", role: .destructive) {
                            oldCandidate = row
                            confirmOld = true
                        }
                        .buttonStyle(.borderless)
                        if reviewing == row.id { ProgressView() }
                    }
                    .disabled(reviewing != nil)
                }
                .padding(.vertical, 4)
            }
        }
        Section("员工当前积分") {
            if overview.staff.isEmpty { Text("暂无积分").foregroundStyle(Theme.inkMuted) }
            ForEach(Array(overview.staff.enumerated()), id: \.offset) { _, staff in
                LabeledContent(staff.name, value: "\(staff.balance ?? staff.earnedTotal) 积分")
            }
        }
    }

    @MainActor private func load() async {
        let scope = session.accountScope
        issue = nil
        do {
            if admin {
                let result: PointsOverview = try await session.api.get("/works/pay/admin")
                guard scope == session.accountScope, session.isLoggedIn, !Task.isCancelled else { return }
                overview = result
            } else {
                let result: PointsSummary = try await session.api.get("/works/pay")
                guard scope == session.accountScope, session.isLoggedIn, !Task.isCancelled else { return }
                summary = result
                ledger = result.works
                nextOffset = result.nextOffset
                generationLedger = result.generationEvents ?? []
                nextGenerationOffset = result.nextGenerationOffset
            }
        } catch {
            if scope == session.accountScope, !Task.isCancelled { issue = session.message(for: error) }
        }
    }

    @MainActor private func decide(_ row: PointsOverview.Pending, kind: String) async {
        struct Decision: Encodable { let kind: String }
        guard reviewing == nil, session.isLoggedIn else { return }
        let scope = session.accountScope
        reviewing = row.id
        defer { reviewing = nil }
        issue = nil
        do {
            let _: WorkPoints = try await session.api.put("/works/pay/works/\(row.id)/fresh", Decision(kind: kind))
            guard scope == session.accountScope, session.isLoggedIn else { return }
            await load()
        } catch {
            if scope == session.accountScope { issue = session.message(for: error) }
        }
    }
}

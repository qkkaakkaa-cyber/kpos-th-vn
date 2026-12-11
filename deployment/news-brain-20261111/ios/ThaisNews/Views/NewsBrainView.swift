import SwiftUI

private struct BrainItem: Codable, Identifiable {
    let id: Int
    let title: String
    /// 服务端给的短名，热词页用；没有时用标题。
    let label: String?
    /// 话题名：从泰文报道里选出的泰语话题词译成的中文短语。还没定名时，词云使用现有标题。
    let topic: String?
    let topicNative: String?
    /// 「3 小时」窗口：new = 这段时间新出现，rising = 比之前的节奏明显加快。
    let trend: String?
    let summary: String
    let lastSeen: String?
    let mergedInto: Int?
    let isPublished: Bool
    let editedByTails: [String]?
    let editingByTails: [String]?
    let editedBy: [BrainEditor]?
    let sourceCount: Int
    let heat: Int?
    let outputs: [BrainOutput]?
    let factsEnabled: Bool?

    var cloudTitle: String {
        if let topic = topic?.trimmingCharacters(in: .whitespacesAndNewlines), !topic.isEmpty { return topic }
        if let label = label?.trimmingCharacters(in: .whitespacesAndNewlines),
           !label.isEmpty, label != "话题待补" { return label }
        return title
    }
}

private struct BrainEditor: Codable, Hashable {
    let who: String
    let state: String
    let kind: String
    let at: String
    let seconds: Int?
}

private struct BrainOutput: Codable, Identifiable {
    let id: Int
    let title: String
    let url: String
}

private struct BrainSource: Codable, Identifiable {
    let id: Int
    let title: String
    let titleZh: String
    let outlet: String
    let publishedAt: String?
    let url: String
    /// 来自本社监控的 Facebook 主页（找素材时排在前面）。旧服务器没有这个字段。
    let facebook: Bool?

    var headline: String { titleZh.isEmpty ? title : titleZh }
}

/// 事件库是定时生成的快照；编辑要知道数据截到几点，搜不到新事时才知道原因。
private struct BrainSnapshot: Decodable {
    let builtAt: String?
    let windowStart: String?
    let windowEnd: String?
    let plannedWindowEnd: String?
    let ageMinutes: Int?
    let rangeDays: Int?
    /// 服务端按「近 N 小时」统计时返回 3、24 或 72。
    let windowHours: Int?
    /// 「3 小时」里上榜事件很少时为 true。
    let windowQuiet: Bool?
    /// 服务器支持的固定关注主题；旧服务器没有这个字段，App 就不显示主题切换。
    let watchTopics: [BrainWatchTopic]?
    let categoryFilters: [BrainCategory]?
    /// 服务端对所选日期范围的提示：快照没更新到、或没覆盖完整范围时才有。
    let rangeNotice: String?
    let rangeAsOf: String?
    /// 服务器上次成功检查有没有新数据的时间；没有新报道时快照不变，但这个时间会往前走。旧服务器没有。
    let checkedAt: String?

    var windowDate: Date? { BrainTime.parse(windowEnd) }
    var cumulativeCountLabel: String {
        guard let start = BrainTime.parse(windowStart),
              let end = BrainTime.parse(plannedWindowEnd) ?? windowDate, end > start else {
            return "累计来源"
        }
        let calendar = BrainTime.calendar
        let firstDay = calendar.startOfDay(for: start)
        let lastDay = calendar.startOfDay(for: end.addingTimeInterval(-1))
        let days = (calendar.dateComponents([.day], from: firstDay, to: lastDay).day ?? 0) + 1
        return "近 \(days) 天累计"
    }
    var isStale: Bool {
        // 服务器报了检查时间就以它为准：超过 10 分钟没有成功检查才算可能停更；检查成功但没有新报道不算。
        if let checked = BrainTime.parse(checkedAt) { return Date.now.timeIntervalSince(checked) > 600 }
        let builtAge = BrainTime.parse(builtAt).map { Date.now.timeIntervalSince($0) / 60 }
        let age = ageMinutes.map(Double.init) ?? builtAge ?? 0
        let dataAge = windowDate.map { Date.now.timeIntervalSince($0) / 60 } ?? 0
        return max(age, dataAge) > 120
    }
}

private struct BrainCategory: Decodable, Identifiable {
    let key: String
    let title: String
    var id: String { key }
}

/// 热词页或搜索结果点开的事件。
/// 词云里点一个词弹出的底部卡片：先看清是什么事、发没发、谁在剪，再决定进不进详情。
private struct BrainPeekSheet: View {
    let item: BrainItem
    let openDetail: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(spacing: 6) {
                if let trend = item.trend {
                    Text(trend == "new" ? "新出现" : "在升温")
                        .padding(.horizontal, 8).padding(.vertical, 3)
                        .foregroundStyle(.white)
                        .background(Color(light: 0xD23B3B, dark: 0xC9383E), in: Capsule())
                }
                Text(item.isPublished ? "站内已发" : "还没发")
                    .padding(.horizontal, 8).padding(.vertical, 3)
                    .foregroundStyle(item.isPublished ? Theme.accentInk : Theme.brandDeep)
                    .background(item.isPublished ? Theme.accentSoft : Theme.brandSoft, in: Capsule())
                Text("\(item.sourceCount) 条来源")
                    .padding(.horizontal, 8).padding(.vertical, 3)
                    .foregroundStyle(Theme.inkMuted)
                    .background(Theme.sunken, in: Capsule())
            }
            .font(NewsFonts.caption.weight(.semibold))
            Text(item.title)
                .font(NewsFonts.system(size: 20, weight: .bold))
                .foregroundStyle(Theme.ink)
                .fixedSize(horizontal: false, vertical: true)
            if !item.summary.isEmpty {
                Text(item.summary)
                    .font(NewsFonts.subheadline)
                    .foregroundStyle(Theme.inkMuted)
                    .lineLimit(3)
            }
            EditedByBadge(tails: item.editedByTails, editing: item.editingByTails)
            Spacer(minLength: 0)
            Button(action: openDetail) {
                Text(item.isPublished ? "看报道" : "看报道 · 做视频")
            }
            .buttonStyle(PrimaryButtonStyle())
        }
        .padding(.horizontal, 20)
        .padding(.top, 28)
        .padding(.bottom, 16)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .background(Theme.surface)
    }
}

private struct BrainOpen: Hashable, Identifiable {
    let id: Int
    let title: String
}

/// Keep the left edge aligned while words wrap at their natural widths.
struct WrappingPills: Layout {
    private static let spacing: CGFloat = 8
    /// 行距要大于上下两行浮动幅度之和（最大 7 + 7），相邻两行反向浮动时也不会碰到。
    private let lineSpacing: CGFloat = 16

    private func rows(_ subviews: Subviews, width: CGFloat) -> [[(index: Int, size: CGSize)]] {
        var result: [[(index: Int, size: CGSize)]] = [[]]
        var used: CGFloat = 0
        for (index, view) in subviews.enumerated() {
            let maxWidth = view[CompactBrainPill.self] ? max(0, (width - Self.spacing) / 2) : width
            let size = view.sizeThatFits(ProposedViewSize(width: maxWidth, height: nil))
            if used > 0, used + Self.spacing + size.width > width {
                result.append([])
                used = 0
            }
            result[result.count - 1].append((index, size))
            used += size.width + (used == 0 ? 0 : Self.spacing)
        }
        return result
    }

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let width = proposal.width ?? 320
        let lines = rows(subviews, width: width)
        let height = lines.reduce(CGFloat(0)) { $0 + ($1.map(\.size.height).max() ?? 0) }
            + lineSpacing * CGFloat(max(0, lines.count - 1))
        return CGSize(width: width, height: height)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        var y = bounds.minY
        for line in rows(subviews, width: bounds.width) {
            let height = line.map(\.size.height).max() ?? 0
            var x = bounds.minX
            for entry in line {
                subviews[entry.index].place(
                    at: CGPoint(x: x, y: y + (height - entry.size.height) / 2),
                    anchor: .topLeading,
                    proposal: ProposedViewSize(entry.size))
                x += entry.size.width + Self.spacing
            }
            y += height + lineSpacing
        }
    }
}

private struct CompactBrainPill: LayoutValueKey {
    static let defaultValue = false
}

private struct BrainCloud: View {
    @EnvironmentObject private var session: AppSession
    let items: [BrainItem]
    let open: (BrainItem) -> Void
    let usesRangeCounts: Bool
    var isVisible = true
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.scenePhase) private var scenePhase
    @State private var appearedAt = Date.now

    private var shouldAnimate: Bool {
        isVisible && scenePhase == .active && !reduceMotion && !dynamicTypeSize.isAccessibilitySize
    }

    private var words: [(item: BrainItem, tier: Int)] {
        let counts = items.map(\.sourceCount).filter { $0 > 0 }.sorted(by: >)
        let leader = counts.first ?? 0
        let runnerUp = counts.dropFirst().first ?? leader
        // Match news_brain.heat_levels when the API has not supplied a level.
        let reference = Double(leader) > 3 * Double(runnerUp) ? runnerUp : leader
        let scale = log2(1 + Double(max(16, reference)))
        let words = items.map { item in
            let tier: Int
            if usesRangeCounts, let heat = item.heat {
                tier = min(5, max(1, heat))
            } else {
                let ratio = min(1, log2(1 + Double(max(0, item.sourceCount))) / scale)
                switch ratio {
                case 0.85...: tier = item.sourceCount == leader && leader >= 8 ? 5 : 4
                case 0.60...: tier = 3
                case 0.40...: tier = 2
                default: tier = 1
                }
            }
            return (item: item, tier: tier)
        }
        let featured = words.filter { $0.tier >= 4 }
        let smaller = words.filter { $0.tier < 4 }
        return (0..<max(featured.count, smaller.count)).flatMap { index in
            Array(featured.dropFirst(index).prefix(1)) + Array(smaller.dropFirst(index).prefix(1))
        }
    }

    var body: some View {
        let animate = shouldAnimate
        let ordered = words
        TimelineView(.animation(minimumInterval: 1.0 / 30, paused: !animate)) { context in
            let elapsed = context.date.timeIntervalSince(appearedAt)
            WrappingPills {
                ForEach(Array(ordered.enumerated()), id: \.element.item.id) { index, word in
                    // 入场：从下方弹上来，略微冲过头再回到位；越大的词浮动越明显，大词还带一点呼吸。
                    let delay = Double(index % 30) * 0.07
                    let progress = animate ? min(1, max(0, (elapsed - delay) / 0.55)) : 1
                    let back = 1 + 2.70158 * pow(progress - 1, 3) + 1.70158 * pow(progress - 1, 2)
                    let cycle = 4.2 + Double(index % 6) * 0.5
                    let phase = elapsed * 2 * Double.pi / cycle + Double(index) * 1.75
                    let drift: CGFloat = [4, 5, 6, 7, 7][word.tier - 1]
                    let breathe = word.tier >= 4 ? 0.03 * sin(phase * 0.8) * progress : 0
                    let title = word.item.cloudTitle
                    let longTopic = title.count > 8
                    chip(word.item, title: title, tier: word.tier, longTopic: longTopic)
                        .layoutValue(key: CompactBrainPill.self,
                                     value: word.tier <= 3 && !longTopic && !dynamicTypeSize.isAccessibilitySize)
                        .opacity(min(1, progress * 1.6))
                        .scaleEffect(animate ? 0.7 + 0.3 * back + breathe : 1)
                        .offset(y: animate ? sin(phase) * drift * progress + 22 * (1 - back) : 0)
                        .allowsHitTesting(progress > 0.7)
                }
            }
        }
        .onAppear { appearedAt = .now }
    }

    private func chip(_ item: BrainItem, title: String, tier: Int, longTopic: Bool) -> some View {
        let size: CGFloat = [14, 16, 18, 23, 30][tier - 1]
        let weight: Font.Weight = [.medium, .semibold, .bold, .bold, .heavy][tier - 1]
        let verticalInset: CGFloat = [5, 6, 7, 8, 10][tier - 1]
        let horizontalInset: CGFloat = [10, 11, 12, 14, 16][tier - 1]
        let countSize = max(12, size / 2)
        // 颜色只表达「发没发」：紫色 = 还没发，可以做；白底灰字 = 站内已发。热度只靠字号。
        let published = item.isPublished
        let fill: Color = published ? Theme.surface
            : [Color(light: 0xF4F2FA, dark: 0x241E37), Theme.brandSoft, Color(light: 0xE4DDF8, dark: 0x352C57),
               Theme.brand, Theme.brandDeep][tier - 1]
        let ink: Color = published ? Theme.inkMuted : tier >= 4 ? Theme.onBrand : Theme.brandDeep
        return Button { open(item) } label: {
            HStack(spacing: tier >= 4 ? 7 : 6) {
                Text(title)
                    .font(NewsFonts.system(size: size, weight: weight))
                    .lineLimit(dynamicTypeSize.isAccessibilitySize ? nil : (longTopic ? 2 : 1))
                    .truncationMode(.tail)
                HStack(spacing: 3) {
                    if published {
                        Image(systemName: "checkmark").font(.system(size: countSize, weight: .bold))
                            .foregroundStyle(Theme.accentInk)
                    }
                    Text("\(item.sourceCount)").font(NewsFonts.system(size: countSize, weight: .semibold))
                }
                .fixedSize()
                .opacity(0.70)
                if !session.isCreator { chipEditStatus(item, countSize: countSize) }
            }
            .foregroundStyle(ink)
            .padding(.horizontal, horizontalInset)
            .padding(.vertical, verticalInset)
            .frame(minHeight: dynamicTypeSize.isAccessibilitySize ? 44 : nil)
            .background(fill, in: Capsule())
            .overlay {
                if published { Capsule().strokeBorder(Theme.lineStrong.opacity(0.45)) }
            }
            .overlay(alignment: .topTrailing) {
                // 新出现 / 在升温：红色角标，和未读提醒一个习惯。
                if let trend = item.trend, trend == "new" || trend == "rising" {
                    Text(trend == "new" ? "新" : "↑")
                        .font(NewsFonts.system(size: 10, weight: .heavy))
                        .foregroundStyle(.white)
                        .padding(.horizontal, 5)
                        .frame(minHeight: 16)
                        .background(Color(light: 0xD23B3B, dark: 0xC9383E), in: Capsule())
                        .offset(x: 4, y: -6)
                        .accessibilityHidden(true)
                }
            }
            .contentShape(Capsule())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(chipDescription(item, title: title))
    }

    private func chipDescription(_ item: BrainItem, title: String) -> String {
        let trend = item.trend == "new" ? "新出现" : item.trend == "rising" ? "在升温" : nil
        let count = "\(usesRangeCounts ? "" : "累计 ")\(item.sourceCount) 条来源"
        return [title, count, trend, item.isPublished ? "站内已发" : nil,
                EditedByBadge.title(item.editedByTails), EditedByBadge.editingTitle(item.editingByTails)]
            .compactMap { $0 }.joined(separator: "，")
    }

    @ViewBuilder
    private func chipEditStatus(_ item: BrainItem, countSize: CGFloat) -> some View {
        if let tails = item.editedByTails, !tails.isEmpty {
            Text("✓ " + tails.joined(separator: "、"))
                .font(NewsFonts.system(size: max(10, countSize - 1), weight: .heavy))
                .padding(.horizontal, 6).padding(.vertical, 2)
                .foregroundStyle(.white)
                .background(Color(light: 0x177E59, dark: 0x166746), in: Capsule())
                .fixedSize()
        }
    }
}

private enum BrainTime {
    static var calendar: Calendar {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "Asia/Bangkok") ?? .current
        return calendar
    }

    static func parse(_ value: String?) -> Date? {
        guard let value else { return nil }
        let plain = value.replacingOccurrences(of: #"\.\d+"#, with: "", options: .regularExpression)
        return ISO8601DateFormatter().date(from: plain)
    }
    static func text(_ value: String?) -> String? {
        parse(value).map { text($0) }
    }
    static func text(_ date: Date) -> String {
        let style = Date.FormatStyle(locale: Locale(identifier: "zh_CN"), timeZone: calendar.timeZone)
        if calendar.isDateInToday(date) { return "今天 " + date.formatted(style.hour().minute()) }
        return date.formatted(style.month().day().hour().minute())
    }
}

private struct BrainPage<Row: Decodable>: Decodable {
    let items: [Row]
    let nextOffset: Int?
    let snapshot: BrainSnapshot?
}

private struct BrainSearch: Decodable {
    let events: [BrainItem]
    let unassignedSources: [BrainSource]
    let snapshot: BrainSnapshot?
    /// 固定关注才有：这次实际搜了哪些已收录的内容。
    let coverageNote: String?
}

struct BrainWatchTopic: Decodable, Hashable {
    let key: String
    let title: String
}

private struct Discovery: Codable {
    let events: [BrainItem]
    let reports: [BrainSource]
    let terms: [String]
    let expanded: Bool
    struct Query: Encodable { let text: String; let expand: Bool }
}

struct MixedMaterial: Decodable, Identifiable {
    let id: String
    let kind: String
    let title: String
    let url: URL
    let source: String
    let thumbnail: URL?
}

struct MixedMaterials: Decodable {
    let configured: Bool
    let items: [MixedMaterial]
    let unavailable: [String]?
    let dailyLimit: Int?
    let remainingToday: Int?
    let queries: [String]?
}

extension API {
    func searchMaterials(_ query: String, articleURL: String? = nil,
                         articleKeywords: Bool? = nil) async throws -> MixedMaterials {
        struct Query: Encodable {
            let text: String
            let articleUrl: String?
            let articleKeywords: Bool?
        }
        return try await post("/brain/materials", Query(text: query, articleUrl: articleURL,
                                                       articleKeywords: articleKeywords))
    }

    func saveMaterialPicture(id: String) async throws -> String {
        struct Selection: Encodable { let id: String }
        struct Picture: Decodable { let path: String }
        let picture: Picture = try await post("/brain/materials/picture", Selection(id: id))
        return picture.path
    }
}

struct BrainDiscoverView: View {
    @EnvironmentObject private var session: AppSession
    var backTitle = "返回"
    private let fromEvent: Bool
    @State private var plan: String
    @State private var expand = true
    @State private var busy = false
    @State private var result: Discovery?
    @State private var error: String?
    @State private var notice: ProcessingNotice?
    @State private var mixed: MixedMaterials?
    @State private var mixedQuery = ""
    @State private var mixing = false
    @State private var savingPicture: String?
    @State private var mixedMessage: String?
    @StateObject private var materialExport = ArticleExport()
    /// 勾选的来源，用来核对链条并写稿。
    @State private var picked: Set<Int> = []

    init(backTitle: String = "返回", initialPlan: String = "", savedSearch: MaterialSearchRecord? = nil, savedError: String? = nil) {
        self.backTitle = backTitle
        fromEvent = false
        _plan = State(initialValue: savedSearch?.query ?? initialPlan)
        _expand = State(initialValue: savedSearch?.expand ?? true)
        if let data = savedSearch?.response {
            do {
                let found = try JSONDecoder().decode(Discovery.self, from: data)
                _result = State(initialValue: found)
                let prioritized = found.reports.filter { $0.facebook == true } + found.reports.filter { $0.facebook != true }
                _picked = State(initialValue: Set(prioritized.prefix(5).map(\.id)))
                _error = State(initialValue: savedError)
            } catch {
                _error = State(initialValue: "这条搜索记录无法恢复，请重新搜索。")
            }
        } else {
            _error = State(initialValue: savedError)
        }
    }

    fileprivate init(eventTitle: String, sources: [BrainSource]) {
        backTitle = "事件详情"
        fromEvent = true
        _plan = State(initialValue: eventTitle)
        _result = State(initialValue: Discovery(events: [], reports: sources, terms: [], expanded: false))
        let prioritized = sources.filter { $0.facebook == true } + sources.filter { $0.facebook != true }
        _picked = State(initialValue: Set(prioritized.prefix(5).map(\.id)))
    }

    private func pickRow(_ source: BrainSource) -> some View {
        HStack(spacing: 10) {
            Button {
                if picked.contains(source.id) { picked.remove(source.id) } else { picked.insert(source.id) }
            } label: {
                Image(systemName: picked.contains(source.id) ? "checkmark.square.fill" : "square")
                    .font(.title3).foregroundStyle(picked.contains(source.id) ? Theme.brand : Theme.inkMuted)
            }
            .buttonStyle(.borderless)
            .accessibilityLabel(picked.contains(source.id) ? "已勾选" : "勾选这条来源")
            BrainSourceRow(source: source, toolReturn: true)
        }
    }

    var body: some View {
        EditorToolScreen(title: fromEvent ? "选择报道" : "找素材",
                         subtitle: fromEvent ? plan : "",
                         backTitle: backTitle) {
            SourceFlowSteps(active: 1)
            if !fromEvent {
                EditorToolField(title: "新闻线索", placeholder: "粘贴关键词、整段线索、泰文搜索词或 Facebook、媒体报道链接",
                                text: $plan, height: 200)
                if session.options?.editorToolsAdvanced == true {
                    NavigationLink("联网查证并写新闻稿") {
                        SourceDraftView(topic: plan.trimmingCharacters(in: .whitespacesAndNewlines),
                                        sourceIDs: [], automatic: true)
                    }
                    .buttonStyle(PrimaryButtonStyle())
                    .disabled(busy || !(2...8000).contains(plan.trimmingCharacters(in: .whitespacesAndNewlines).count))
                }
                Toggle("同时用泰语关键词找", isOn: $expand).padding(12).editorToolBorder()
                Button {
                    Task { await search() }
                } label: {
                    Label(busy ? "正在找…" : "只找已收录报道", systemImage: "magnifyingglass")
                }
                .buttonStyle(SoftButtonStyle())
                .disabled(busy || !(4...4000).contains(plan.trimmingCharacters(in: .whitespacesAndNewlines).count))
                if session.newsroom == .thailand {
                    Button {
                        Task { await searchMixed() }
                    } label: {
                        Label(mixing ? "正在找图片和视频…" : "图片＋视频混合搜索", systemImage: "photo.on.rectangle")
                    }
                    .buttonStyle(SoftButtonStyle())
                    .disabled(mixing || !(2...600).contains(plan.trimmingCharacters(in: .whitespacesAndNewlines).count))
                }
            }
            if let error { Text(error).foregroundStyle(Theme.cautionInk) }
            if let mixedMessage { Text(mixedMessage).font(NewsFonts.caption) }
            if let mixed, mixedQuery == plan.trimmingCharacters(in: .whitespacesAndNewlines) {
                mixedResults(mixed)
            }
            if let result {
                if !fromEvent && expand && !result.expanded { Text("这次按原文关键词查找。").font(NewsFonts.caption) }
                if result.events.isEmpty && result.reports.isEmpty {
                    Section { Text("采集库里暂没找到相关报道。可以补充时间、地点或机构名再找。") }
                }
                if !result.events.isEmpty {
                    VStack(alignment: .leading, spacing: 0) {
                        Text("候选事件").font(NewsFonts.headline).padding(.bottom, 6)
                        ForEach(result.events) { item in
                            NavigationLink {
                                BrainDetailView(eventID: item.id, title: item.title)
                                    .modifier(EditorToolReturn(label: "找素材"))
                            } label: {
                                HStack(spacing: 10) {
                                    VStack(alignment: .leading, spacing: 4) {
                                        Text(item.title).font(NewsFonts.body.weight(.semibold))
                                        Text("\(item.sourceCount) 条来源")
                                            .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                                    }
                                    Spacer()
                                    Image(systemName: "chevron.right").foregroundStyle(Theme.inkMuted)
                                }.padding(.vertical, 12).contentShape(Rectangle())
                            }.buttonStyle(.plain)
                            Divider()
                        }
                    }
                }
                let facebookPosts = result.reports.filter { $0.facebook == true }
                let mediaReports = result.reports.filter { $0.facebook != true }
                if !facebookPosts.isEmpty {
                    sourceList("① Facebook 监控主页 · \(facebookPosts.count) 条", sources: facebookPosts)
                }
                if !mediaReports.isEmpty {
                    sourceList("② 新闻大脑 · \(mediaReports.count) 条报道", sources: mediaReports)
                }
                if !result.reports.isEmpty && session.options?.editorToolsAdvanced == true {
                    Section {
                        NavigationLink("用勾选的 \(picked.count) 条核对链条") {
                            SourceDraftView(topic: plan.trimmingCharacters(in: .whitespacesAndNewlines),
                                            sourceIDs: result.reports.map(\.id).filter { picked.contains($0) })
                        }
                        .buttonStyle(PrimaryButtonStyle())
                        .disabled(picked.isEmpty || picked.count > 12)
                        Text("勾选 1 到 12 条。会先读这些报道的正文，核对前因、经过和最新进展。")
                            .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                    }
                }
                if let keyword = result.terms.first(where: { term in
                    session.newsroom != .thailand || (
                        term.range(of: "[\\u0E01-\\u0E3A\\u0E40-\\u0E4E]", options: .regularExpression) != nil &&
                        term.range(of: "[\\p{Han}]", options: .regularExpression) == nil)
                }) {
                    VStack(alignment: .leading, spacing: 10) {
                        Text("也可到 Facebook 找现场素材").font(NewsFonts.headline)
                        if let url = facebook(keyword) {
                            Link(destination: url) {
                                Label("打开 Facebook 搜索「\(keyword)」", systemImage: "magnifyingglass")
                                    .frame(maxWidth: .infinity, alignment: .leading)
                            }.buttonStyle(SoftButtonStyle())
                        }
                    }
                }
            }
        }
        .sheet(item: $notice) { item in
            ProcessingConsentView(notice: item) { Task { await search() } }
        }
    }

    @ViewBuilder private func mixedResults(_ result: MixedMaterials) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("候选图片和视频").font(NewsFonts.headline)
            if !result.configured {
                Text("请在总后台启用 Brave 图片搜索。").font(NewsFonts.caption)
            } else {
                if !(result.unavailable ?? []).isEmpty {
                    Text("部分搜索暂时不可用，可稍后重试。").font(NewsFonts.caption)
                }
                if result.items.isEmpty {
                    Text("暂未找到素材，可以补充人物、地点或日期再搜。").font(NewsFonts.caption)
                }
                ForEach(result.items) { item in
                    HStack(alignment: .top, spacing: 10) {
                        if let thumbnail = item.thumbnail {
                            AsyncImage(url: thumbnail) { image in
                                image.resizable().scaledToFit()
                            } placeholder: { Color.clear }
                            .frame(width: 78, height: 56)
                        }
                        VStack(alignment: .leading, spacing: 6) {
                            Text(item.title).font(NewsFonts.body)
                            Text("\(item.kind == "video" ? "视频" : "图片") · \(item.source)")
                                .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                            Link("查看来源", destination: item.url)
                            if item.kind == "video", session.options?.downloadTools == true {
                                NavigationLink("下载视频") {
                                    DownloadToolView(backTitle: "找素材", initialLink: item.url.absoluteString)
                                }
                            } else if item.kind == "image" {
                                Button(savingPicture == item.id ? "下载中…" : "保存原图") {
                                    Task { await savePicture(item) }
                                }
                                .disabled(savingPicture != nil)
                            }
                        }
                    }
                    Divider()
                }
            }
        }
        .padding(12).editorToolBorder()
    }

    @MainActor private func searchMixed() async {
        let query = plan.trimmingCharacters(in: .whitespacesAndNewlines)
        let scope = session.accountScope
        mixing = true; mixed = nil; mixedMessage = nil
        defer { mixing = false }
        do {
            let result = try await session.api.searchMaterials(query)
            guard scope == session.accountScope else { return }
            mixedQuery = query
            mixed = result
        } catch {
            guard scope == session.accountScope else { return }
            mixedMessage = session.message(for: error)
        }
    }

    @MainActor private func savePicture(_ item: MixedMaterial) async {
        let scope = session.accountScope
        savingPicture = item.id; mixedMessage = nil
        defer { savingPicture = nil }
        do {
            let path = try await session.api.saveMaterialPicture(id: item.id)
            guard scope == session.accountScope else { return }
            try await materialExport.save([path], api: session.api) {
                guard scope == session.accountScope, session.isLoggedIn else { throw CancellationError() }
            }
            mixedMessage = "原图已存入相册。"
        } catch {
            guard scope == session.accountScope else { return }
            mixedMessage = session.message(for: error)
        }
    }

    private func sourceList(_ title: String, sources: [BrainSource]) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(title).font(NewsFonts.headline).padding(.bottom, 6)
            ForEach(sources) { source in
                pickRow(source).padding(.vertical, 6)
                // Facebook 帖子常带现场视频：一步带去下载，下载完直接做片。
                if source.facebook == true, session.options?.downloadTools == true {
                    NavigationLink {
                        DownloadToolView(backTitle: "找素材", initialLink: source.url)
                    } label: {
                        Label("下载这条帖子的视频来做片", systemImage: "arrow.down.circle")
                            .font(NewsFonts.footnote.weight(.semibold))
                    }
                    .buttonStyle(SoftButtonStyle())
                    .padding(.leading, 34).padding(.bottom, 6)
                }
                Divider()
            }
        }
    }

    private func facebook(_ term: String) -> URL? {
        var url = URLComponents(string: "https://www.facebook.com/search/posts/")!
        url.queryItems = [URLQueryItem(name: "q", value: term)]
        return url.url
    }

    @MainActor private func search() async {
        guard !busy else { return }
        if expand, let consent = session.options?.processing, !session.hasProcessingConsent(consent) {
            notice = consent
            return
        }
        let useAI = expand && session.options?.processing != nil
        let query = plan.trimmingCharacters(in: .whitespacesAndNewlines)
        let requestedExpand = expand
        let scope = session.accountScope
        let started = Date.now
        let recordID = UUID().uuidString
        busy = true; error = nil; result = nil
        defer { busy = false }
        do {
            let found: Discovery = try await session.api.post("/brain/discover", Discovery.Query(text: query, expand: useAI))
            guard session.accountScope == scope else { return }
            let saved = MaterialSearchRecord(query: query, expand: requestedExpand, response: try JSONEncoder().encode(found),
                                             reportCount: found.reports.count, eventCount: found.events.count)
            session.saveEditorRecord(EditorRecord(id: recordID, tool: .discover, createdAt: started, fallback: query,
                                                  materialSearch: saved))
            // 默认勾上排在前面的几条，编辑再增减。
            let prioritized = found.reports.filter { $0.facebook == true } + found.reports.filter { $0.facebook != true }
            picked = Set(prioritized.prefix(5).map(\.id))
            result = found
        } catch {
            guard session.accountScope == scope else { return }
            let message = session.message(for: error)
            self.error = message
            let saved = MaterialSearchRecord(query: query, expand: requestedExpand, response: nil, reportCount: 0, eventCount: 0)
            session.saveEditorRecord(EditorRecord(id: recordID, tool: .discover, createdAt: started, fallback: query,
                                                  error: message, materialSearch: saved))
        }
    }
}

private struct BrainSourceRow: View {
    let source: BrainSource
    var toolReturn = false

    var body: some View {
        NavigationLink {
            let article = ArticlePreviewView(url: source.url, fallbackTitle: source.headline)
            if toolReturn { article.modifier(EditorToolReturn(label: "找素材")) }
            else { article }
        } label: {
            VStack(alignment: .leading, spacing: 5) {
                Text(source.headline).font(NewsFonts.body)
                if !source.outlet.isEmpty {
                    Text(source.outlet).font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                }
                if let published = source.publishedAt,
                   let date = ISO8601DateFormatter().date(from: published) {
                    Text(date.formatted(date: .abbreviated, time: .shortened))
                        .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                }
            }.padding(.vertical, 4)
        }
    }
}

struct NewsBrainView: View {
    @EnvironmentObject private var session: AppSession
    @Environment(\.dismiss) private var dismiss
    @State private var refreshID = UUID()
    @State private var query = ""
    @State private var submitted = ""
    @State private var items: [BrainItem] = []
    @State private var unmatched: [BrainSource] = []
    @State private var offset: Int?
    @State private var loading = true
    @State private var requestID = UUID()
    @State private var error: String?
    /// 热词列表的快照；日期入口是否可用只看它。搜索结果的快照另存，免得搜索后把日期入口误判成不支持。
    @State private var snapshot: BrainSnapshot?
    @State private var searchSnapshot: BrainSnapshot?
    /// 固定关注的主题（涉华案件、涉华热点）；选中时结果列表来自 /brain/watch，不是关键词搜索。
    @State private var watch: String?
    @State private var category: String?
    @State private var watchTopics: [BrainWatchTopic] = []
    @State private var watchSnapshot: BrainSnapshot?
    @State private var watchNote: String?
    @State private var opened: BrainOpen?
    /// 点词先出底部卡片，不离开词云；确定要看再进详情。
    @State private var peek: BrainItem?
    @State private var pendingOpen: BrainOpen?
    @State private var editorTool: EditorTool?

    @FocusState private var searchFocused: Bool
    @State private var period = EventPeriod.day
    @State private var unpublishedOnly = false
    @Environment(\.scenePhase) private var scenePhase
    @State private var nextRefreshAt: Date?
    /// 已经翻过页时不自动刷新，免得把正在看的列表换掉。
    @State private var paged = false
    private static let autoRefreshSeconds: TimeInterval = 300

    private enum EventPeriod: Int, CaseIterable {
        case threeHours = 3
        case day = 24
        case threeDays = 72
        case sevenDays = 168

        var label: String {
            switch self {
            case .threeDays: "3 天"
            case .sevenDays: "7 天"
            default: "\(rawValue) 小时"
            }
        }

        var query: URLQueryItem {
            self == .sevenDays ? URLQueryItem(name: "days", value: "7")
                : URLQueryItem(name: "hours", value: String(rawValue))
        }

        func matches(_ snapshot: BrainSnapshot?) -> Bool {
            self == .sevenDays ? snapshot?.rangeDays == 7 : snapshot?.windowHours == rawValue
        }
    }

    private var usesRangeCounts: Bool { period.matches(snapshot) }
    private var cumulativeCountLabel: String { snapshot?.cumulativeCountLabel ?? "累计来源" }
    private var shownSnapshot: BrainSnapshot? {
        !submitted.isEmpty ? searchSnapshot : watch != nil ? watchSnapshot : snapshot
    }

    private var visibleItems: [BrainItem] {
        unpublishedOnly ? items.filter { !$0.isPublished } : items
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                pageHeader
                searchBar
                // 普通搜索优先；没在搜索时，选了固定关注就显示它的结果页，否则是热词。
                if !submitted.isEmpty { searchResults } else if watch != nil { watchPage } else { cloudHome }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, 20)
            .padding(.top, 3)
            .padding(.bottom, 28)
            .readableWidth(720)
        }
        .background(Theme.surface)
        .scrollDismissesKeyboard(.interactively)
        .toolbar(.hidden, for: .navigationBar)
        .refreshable { await refreshCurrentResults() }
        .navigationDestination(item: $opened) {
            BrainDetailView(eventID: $0.id, title: $0.title)
                .toolbar(.visible, for: .navigationBar)
        }
        .navigationDestination(item: $editorTool) { EditorToolPage(tool: $0) }
        .sheet(item: $peek, onDismiss: {
            // 等卡片收起再跳转，避免跳转被收起动画吞掉。
            if let next = pendingOpen {
                pendingOpen = nil
                opened = next
            }
        }) { item in
            BrainPeekSheet(item: item) {
                pendingOpen = BrainOpen(id: item.id, title: item.title)
                peek = nil
            }
            .presentationDetents([.height(340), .medium])
            .presentationDragIndicator(.visible)
        }
        .onChange(of: period) {
            changeResults()
        }
        .task(id: requestID) { await load() }
        // 页面在前台时每 5 分钟静默取一次；切到后台或进入详情页时停，回来后按上次成功时间补一次。
        .task(id: scenePhase) {
            guard scenePhase == .active else { return }
            while !Task.isCancelled {
                if canAutoRefresh, let nextRefreshAt, nextRefreshAt <= .now {
                    await load(silent: true)
                } else {
                    let wait = canAutoRefresh ? max(1, nextRefreshAt?.timeIntervalSinceNow ?? 20) : 20
                    try? await Task.sleep(for: .seconds(wait))
                }
            }
        }
    }

    /// 搜索、输入、翻页、正在加载或打开了别的页面时不自动刷新。
    private var canAutoRefresh: Bool {
        submitted.isEmpty && !searchFocused && !loading && !paged
            && opened == nil && editorTool == nil
            && nextRefreshAt != nil
    }

    private var pageHeader: some View {
        HStack(spacing: 8) {
            Button { dismiss() } label: {
                Image(systemName: "chevron.left")
                    .font(.system(size: 16, weight: .semibold))
                    .foregroundStyle(Theme.ink)
                    .frame(width: 32, height: 44)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("返回新闻首页")

            Text("新闻大脑")
                .font(NewsFonts.system(size: 25, weight: .heavy))
                .foregroundStyle(Theme.ink)
                .accessibilityAddTraits(.isHeader)
            Spacer(minLength: 0)

            if session.toolsAvailable {
                Menu {
                    if session.options?.downloadTools == true {
                        Button("下载素材", systemImage: "arrow.down.to.line") { editorTool = .download }
                    }
                    if session.eventDiscoveryEnabled {
                        Button("按方案找素材", systemImage: "magnifyingglass") { editorTool = .discover }
                    }
                    if session.options?.editorTools == true {
                        Button("提取口播", systemImage: "waveform") { editorTool = .script }
                        Button("改写风格", systemImage: "pencil") { editorTool = .restyle }
                    }
                } label: {
                    Label("工具", systemImage: "wrench")
                        .font(NewsFonts.system(size: 14, weight: .bold))
                        .foregroundStyle(Theme.brandDeep)
                        .padding(.horizontal, 13)
                        .frame(minHeight: 36)
                        .background(Theme.brandSoft, in: RoundedRectangle(cornerRadius: 11))
                        .frame(minHeight: 44)
                        .contentShape(Rectangle())
                }
                .accessibilityLabel("工具")
            }
        }
    }

    private var searchBar: some View {
        HStack(spacing: 8) {
            Image(systemName: "magnifyingglass")
                .foregroundStyle(searchFocused ? Theme.inkMuted : Theme.lineStrong)
                .accessibilityHidden(true)
            TextField("搜事件、人名、地名或贴链接", text: $query,
                      prompt: Text("搜事件、人名、地名或贴链接").foregroundStyle(Theme.lineStrong))
                .focused($searchFocused)
                .font(NewsFonts.callout)
                .foregroundStyle(Theme.ink)
                .submitLabel(.search)
                .onSubmit(submitSearch)
                .onChange(of: query) {
                    if query.isEmpty && !submitted.isEmpty { submitSearch() }
                }
            if !query.isEmpty {
                Button {
                    query = ""
                } label: {
                    Image(systemName: "xmark.circle.fill")
                        .foregroundStyle(Theme.inkMuted)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("清除搜索")
                Button("搜索", action: submitSearch)
                    .font(NewsFonts.footnote.weight(.semibold))
                    .foregroundStyle(Theme.brandDeep)
            }
        }
        .padding(.horizontal, 12)
        .frame(minHeight: 40)
        .background(Color(light: 0xF1F2F4, dark: 0x23262C), in: RoundedRectangle(cornerRadius: 10))
        .overlay {
            if searchFocused {
                RoundedRectangle(cornerRadius: 10).strokeBorder(Theme.brand, lineWidth: 2)
                    .allowsHitTesting(false)
            }
        }
    }

    private func submitSearch() {
        let text = query.trimmingCharacters(in: .whitespacesAndNewlines)
        searchFocused = false
        if submitted != text {
            submitted = text
            changeResults()
        } else {
            Task { await refreshCurrentResults() }
        }
    }

    private var cloudHome: some View {
        VStack(alignment: .leading, spacing: 16) {
            FacebookCollectionNotice()
            if visibleItems.isEmpty {
                freshness
            } else {
                ViewThatFits(in: .horizontal) {
                    HStack(alignment: .firstTextBaseline) {
                        freshness
                        Spacer(minLength: 6)
                        cloudCount.fixedSize(horizontal: true, vertical: false)
                    }
                    VStack(alignment: .leading, spacing: 4) {
                        cloudCount
                        freshness
                    }
                }
            }
            rangeControls(snapshot)
            if snapshot != nil && snapshot?.windowHours == nil {
                Text("\(cumulativeCountLabel) · 暂无按时段统计")
                    .font(NewsFonts.footnote)
                    .foregroundStyle(Theme.inkMuted)
            }
            if let notice = snapshot?.rangeNotice, snapshot?.isStale != true {
                Label(notice, systemImage: "exclamationmark.triangle")
                    .font(NewsFonts.footnote).foregroundStyle(Theme.cautionInk)
            }
            if let error { refreshError(error) }
            if !visibleItems.isEmpty {
                eventCloud(visibleItems, rangeCounts: usesRangeCounts)
                if usesRangeCounts && snapshot?.windowQuiet == true {
                    Text("近 3 小时报道较少。")
                        .font(NewsFonts.footnote).foregroundStyle(Theme.inkMuted)
                }
                VStack(alignment: .leading, spacing: 6) {
                    ViewThatFits(in: .horizontal) {
                        HStack(spacing: 14) { cloudLegend.fixedSize() }
                        VStack(alignment: .leading, spacing: 6) { cloudLegend }
                    }
                    let sources = session.newsroom == .vietnam ? "来源" : "泰文来源"
                    Text(usesRangeCounts ? "数字 = 这段时间新收录的\(sources)" : "数字 = 累计来源条数")
                }
                .font(NewsFonts.caption)
                .foregroundStyle(Theme.inkMuted)
            } else if error == nil {
                if loading {
                    ProgressView("正在读取事件…")
                } else {
                    Text(offset == nil ? "暂无符合条件的事件。" : "这批没有符合筛选条件的事件。")
                        .foregroundStyle(Theme.inkMuted)
                }
            }
            if let offset {
                Button("再看一批") { Task { await load(offset: offset) } }
                    .disabled(loading)
                    .frame(maxWidth: .infinity)
            }
        }
    }

    private var cloudCount: some View {
        Text("\(visibleItems.count) 件事 · \(visibleItems.filter { !$0.isPublished }.count) 件还没发")
            .font(NewsFonts.footnote.weight(.semibold))
            .foregroundStyle(Theme.ink)
    }

    @ViewBuilder private var cloudLegend: some View {
        if visibleItems.contains(where: { $0.trend == "new" || $0.trend == "rising" }) {
            Label("新出现或在升温", systemImage: "arrow.up.circle.fill")
                .labelStyle(.titleAndIcon)
        }
        Label("站内已发", systemImage: "checkmark")
        Label("还没发", systemImage: "circle.fill")
            .foregroundStyle(Theme.brandDeep)
    }

    /// 时间窗口、只看没发的、主题切换。热词页和固定关注页共用，所以在哪一页都能切换和返回。
    private func rangeControls(_ current: BrainSnapshot?) -> some View {
        let available = current?.windowHours != nil || current?.rangeDays != nil
        let periods = EventPeriod.allCases.filter { $0 != .sevenDays || session.newsroom == .vietnam }
        return VStack(alignment: .leading, spacing: 10) {
            ScrollView(.horizontal) {
                HStack(spacing: 7) {
                    ForEach(periods, id: \.self) { option in
                        filterButton(option.label, active: available && period == option) {
                            searchFocused = false
                            period = option
                        }
                        .disabled(!available)
                        .opacity(available ? 1 : 0.55)
                    }
                    filterButton("只看没发的", active: unpublishedOnly) { unpublishedOnly.toggle() }
                }
            }
            .scrollIndicators(.hidden)
            if !watchTopics.isEmpty {
                ScrollView(.horizontal) {
                    HStack(spacing: 7) {
                        filterButton("热词", active: watch == nil) { showTopic(nil) }
                        ForEach(watchTopics, id: \.key) { topic in
                            filterButton(topic.title, active: watch == topic.key) { showTopic(topic.key) }
                        }
                    }
                }
                .scrollIndicators(.hidden)
            }
            if watch == nil, let categories = snapshot?.categoryFilters, !categories.isEmpty {
                ScrollView(.horizontal) {
                    HStack(spacing: 7) {
                        filterButton("全部分类", active: category == nil) { showCategory(nil) }
                        ForEach(categories) { option in
                            filterButton(option.title, active: category == option.key) { showCategory(option.key) }
                        }
                    }
                }
                .scrollIndicators(.hidden)
            }
        }
    }

    private func showTopic(_ key: String?) {
        guard watch != key else { return }
        searchFocused = false
        watch = key
        changeResults()
    }

    private func showCategory(_ key: String?) {
        guard category != key else { return }
        searchFocused = false
        category = key
        changeResults()
    }

    private func eventCloud(_ events: [BrainItem], rangeCounts: Bool = false) -> some View {
        BrainCloud(items: events, open: { peek = $0 },
                   usesRangeCounts: rangeCounts,
                   isVisible: session.selectedTab == "news" && opened == nil && editorTool == nil)
    }

    /// 固定关注沿用热词的词云；没有归属事件的原报道另开一页。
    private var watchPage: some View {
        VStack(alignment: .leading, spacing: 14) {
            FacebookCollectionNotice()
            freshness
            rangeControls(watchSnapshot)
            if let notice = watchSnapshot?.rangeNotice, watchSnapshot?.isStale != true {
                Label(notice, systemImage: "exclamationmark.triangle")
                    .font(NewsFonts.footnote).foregroundStyle(Theme.cautionInk)
            }
            if let error { refreshError(error) }
            if loading && items.isEmpty && unmatched.isEmpty {
                ProgressView("正在查找…")
            } else if error == nil && visibleItems.isEmpty && unmatched.isEmpty {
                Text("这段时间收录的内容里没有找到。").foregroundStyle(Theme.inkMuted)
            }
            if !visibleItems.isEmpty {
                eventCloud(visibleItems)
            }
            if !unmatched.isEmpty {
                unassignedReportsLink
            }
            if let watchNote {
                Text(watchNote + "按词匹配，结果需要人工核对。")
                    .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
            }
        }
    }

    private func filterButton(_ title: String, active: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title)
                .font(NewsFonts.footnote.weight(.semibold))
                .foregroundStyle(active ? Theme.surface : Theme.inkMuted)
                .padding(.horizontal, 12)
                .frame(minHeight: 30)
                .background(active ? Theme.ink : Theme.surface, in: Capsule())
                .overlay { if !active { Capsule().strokeBorder(Theme.line) } }
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(active ? .isSelected : [])
    }

    @ViewBuilder private var freshness: some View {
        if let cutoff = shownSnapshot?.windowDate {
            if shownSnapshot?.isStale == true {
                Label(shownSnapshot?.rangeNotice ?? "事件库可能未及时更新。当前检索范围截至 \(BrainTime.text(cutoff))。",
                      systemImage: "exclamationmark.triangle")
                    .font(NewsFonts.footnote).foregroundStyle(Theme.cautionInk)
            } else {
                HStack(spacing: 5) {
                    Circle().fill(Color(light: 0x2F9E7A, dark: 0x6CC2AC)).frame(width: 8, height: 8)
                        .accessibilityHidden(true)
                    Text(freshnessText(cutoff))
                        .font(NewsFonts.caption)
                        .foregroundStyle(Theme.inkMuted)
                }
            }
        }
    }

    /// 「数据截至」是快照里最新报道的时间；「上次检查」是服务器上次确认有没有新数据的时间，两者分开写。
    private func freshnessText(_ cutoff: Date) -> String {
        let data = "数据截至 \(BrainTime.text(cutoff))"
        guard let checked = BrainTime.parse(shownSnapshot?.checkedAt) else { return data }
        return "上次检查 \(BrainTime.text(checked)) · \(data)"
    }

    private var unassignedReportsLink: some View {
        NavigationLink {
            List(unmatched) { source in BrainSourceRow(source: source) }
                .navigationTitle("待核对报道")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar(.visible, for: .navigationBar)
        } label: {
            Label("查看待核对报道（\(unmatched.count)）", systemImage: "doc.text.magnifyingglass")
                .font(NewsFonts.footnote.weight(.semibold))
                .foregroundStyle(Theme.brandDeep)
                .frame(minHeight: 44)
        }
    }

    private var searchResults: some View {
        VStack(alignment: .leading, spacing: 10) {
            if let error { refreshError(error) }
            freshness
            if loading && items.isEmpty {
                ProgressView("正在读取事件…")
            } else if error == nil && !submitted.isEmpty && items.isEmpty && unmatched.isEmpty {
                Text("没有找到相关事件。").foregroundStyle(Theme.inkMuted)
            }
            if !items.isEmpty {
                eventCloud(items)
            }
            if !unmatched.isEmpty {
                unassignedReportsLink
            }
        }
    }

    private func refreshError(_ message: String) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(message).foregroundStyle(Theme.cautionInk)
            Button("重试") { Task { await refreshCurrentResults() } }
                .disabled(loading)
        }
        .font(NewsFonts.footnote)
    }

    private func changeResults() {
        items = []
        unmatched = []
        offset = nil
        error = nil
        paged = false
        loading = true
        requestID = UUID()
    }

    @MainActor private func refreshCurrentResults() async {
        refreshID = UUID()
        await load(refreshing: true)
    }

    /// 自动和手动刷新都保留当前结果，成功后再替换。
    @MainActor private func load(offset pageOffset: Int = 0, silent: Bool = false, refreshing: Bool = false) async {
        if pageOffset > 0 && loading { return }
        let ticket = [requestID, refreshID]
        let text = submitted
        let shownWatch = watch
        let shownPeriod = period
        let shownCategory = category
        if !silent {
            loading = true
            error = nil
        }
        defer { if !silent && [requestID, refreshID] == ticket { loading = false } }
        // 静默刷新返回时，编辑可能已经换了范围、开始搜索或翻页；这时丢弃结果。
        func stillCurrent() -> Bool {
            guard [requestID, refreshID] == ticket && !Task.isCancelled else { return false }
            guard silent else { return true }
            return submitted == text && watch == shownWatch && period == shownPeriod
                && category == shownCategory && canAutoRefresh
        }
        do {
            if text.isEmpty, let topic = watch {
                let data: BrainSearch = try await session.api.get("/brain/watch", query: [
                    URLQueryItem(name: "topic", value: topic),
                    URLQueryItem(name: "hours", value: String(shownPeriod.rawValue))
                ], timeout: 15)
                guard stillCurrent() else { return }
                items = data.events
                unmatched = data.unassignedSources
                watchSnapshot = data.snapshot
                watchNote = data.coverageNote
                if let topics = data.snapshot?.watchTopics { watchTopics = topics }
            } else if text.isEmpty {
                // 翻页沿用第一页的时间基准，跨零点时范围不变。
                let asOf = pageOffset > 0 && shownPeriod.matches(snapshot) ? snapshot?.rangeAsOf : nil
                var query = [
                    URLQueryItem(name: "offset", value: String(pageOffset)),
                    shownPeriod.query
                ]
                if let asOf { query.append(URLQueryItem(name: "as_of", value: asOf)) }
                if let shownCategory { query.append(URLQueryItem(name: "category", value: shownCategory)) }
                let data: BrainPage<BrainItem> = try await session.api.get("/brain/events", query: query, timeout: 15)
                guard stillCurrent() else { return }
                if pageOffset == 0 { items = data.items } else { items += data.items }
                offset = data.nextOffset
                snapshot = data.snapshot
                watchTopics = data.snapshot?.watchTopics ?? []
            } else {
                let isLink = text.lowercased().hasPrefix("https://") || text.lowercased().hasPrefix("http://")
                let data: BrainSearch = try await session.api.get("/brain/search", query: [
                    URLQueryItem(name: isLink ? "url" : "q", value: text)
                ], timeout: 15)
                guard [requestID, refreshID] == ticket && !Task.isCancelled else { return }
                items = data.events
                unmatched = data.unassignedSources
                searchSnapshot = data.snapshot
            }
            if pageOffset > 0 { paged = true }
            if refreshing { paged = false }
            nextRefreshAt = Date.now.addingTimeInterval(Self.autoRefreshSeconds)
            if silent { error = nil }
        } catch {
            if !silent && stillCurrent() {
                if refreshing {
                    self.error = items.isEmpty && unmatched.isEmpty ? "刷新失败，请重试。" : "刷新失败，已保留上次结果。"
                } else {
                    self.error = session.message(for: error)
                }
            }
            // 静默刷新失败不打扰编辑；推后一分钟再试，原有内容和“数据截至”保持不变。
            if silent && stillCurrent() { nextRefreshAt = Date.now.addingTimeInterval(60) }
        }
    }
}

private struct BrainDetailView: View {
    let eventID: Int
    let title: String
    @EnvironmentObject private var session: AppSession
    @State private var detail: BrainItem?
    @State private var sources: [BrainSource] = []
    @State private var nextOffset: Int?
    @State private var busy = false
    @State private var error: String?
    @State private var route: Route?

    private enum Route: Hashable {
        case tuwen(String, TuwenTool)
        case video(String)
        case make(String)
        case compose
    }

    /// 工具作用在哪篇稿上：优先我们已发的稿，其次最新一条媒体报道。
    private func primaryURL(_ detail: BrainItem) -> String? {
        detail.outputs?.first?.url ?? sources.first?.url
    }

    private func toolButton(_ title: String, _ detail: String, _ icon: String, primary: Bool = false,
                            action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 10) {
                Image(systemName: icon).font(NewsFonts.system(size: 18, weight: .semibold))
                VStack(alignment: .leading, spacing: 1) {
                    Text(title).font(NewsFonts.subheadline.weight(.bold))
                    Text(detail).font(NewsFonts.caption2).opacity(0.8).lineLimit(1).minimumScaleFactor(0.8)
                }
                Spacer(minLength: 0)
            }
            .foregroundStyle(primary ? Theme.onBrand : Theme.brandDeep)
            .padding(12)
            .frame(maxWidth: .infinity, minHeight: 56, alignment: .leading)
            .background(primary ? Theme.brand : Theme.brandSoft, in: RoundedRectangle(cornerRadius: 8))
        }
        .buttonStyle(.borderless)
    }

    var body: some View {
        List {
            if let detail {
                Section {
                    Text(detail.title).font(NewsFonts.title2.weight(.bold))
                    EditedByBadge(tails: detail.editedByTails, editing: detail.editingByTails)
                    if let people = detail.editedBy, !people.isEmpty {
                        BrainEditorsCard(people: people)
                    }
                    if !detail.summary.isEmpty { Text(detail.summary).font(NewsFonts.body) }
                }
                if let link = primaryURL(detail) {
                    Section {
                        LazyVGrid(columns: [GridItem(.flexible(), spacing: 8), GridItem(.flexible(), spacing: 8)], spacing: 8) {
                            if session.supports(.tuwen) {
                                if session.options?.editorToolsAdvanced == true && !sources.isEmpty {
                                    toolButton("一键写新闻稿", "选本事件报道，核对后成稿", "square.and.pencil", primary: true) {
                                        route = .compose
                                    }
                                } else {
                                    toolButton("生成图文", "用当前报道写稿", "square.and.pencil", primary: true) {
                                        route = .tuwen(link, .share)
                                    }
                                }
                                toolButton("一键找图", "多来源找图，可删可下载", "photo.on.rectangle.angled") { route = .tuwen(link, .images) }
                            }
                            toolButton("做成视频", "补齐画面、文案、声音", "film.stack") { route = .make(link) }
                            if session.supports(.deep) {
                                toolButton("两分钟深度", "再联网查背景", "text.magnifyingglass") { route = .video(link) }
                            }
                        }
                        .listRowBackground(Color.clear)
                        .listRowInsets(EdgeInsets(top: 4, leading: 0, bottom: 4, trailing: 0))
                    } footer: {
                        Text("按单篇打开的工具优先使用" + (detail.outputs?.isEmpty == false ? "我们已发的稿件" : "最新一条报道")
                             + "；想换一条，在下面「媒体报道」里点开那条再操作。")
                    }
                }
                if detail.factsEnabled == true {
                    Section {
                        NavigationLink("事实卡与成稿") { BrainFactsView(eventID: detail.id) }
                    }
                }
                Section("媒体报道") {
                    if sources.isEmpty && !busy { Text("暂无可查看的来源。") }
                    ForEach(sources) { BrainSourceRow(source: $0) }
                    if let nextOffset {
                        Button("加载更多来源") { Task { await loadSources(detail.id, offset: nextOffset) } }
                            .disabled(busy)
                    }
                }
                if let outputs = detail.outputs, !outputs.isEmpty {
                    Section("我们已发") {
                        ForEach(outputs) { output in
                            NavigationLink {
                                ArticlePreviewView(url: output.url, fallbackTitle: output.title)
                            } label: { Text(output.title) }
                        }
                    }
                }
            }
            if busy { Section { ProgressView("正在读取…") } }
            if let error { Section { Text(error).foregroundStyle(Theme.cautionInk) } }
        }
        .navigationTitle(title)
        .navigationBarTitleDisplayMode(.inline)
        .navigationDestination(item: $route) { route in
            switch route {
            case .tuwen(let link, let tool):
                TuwenArticleView(url: link, fallbackTitle: title, start: tool, returnsToCaller: tool == .story)
            case .video(let link): ArticlePreviewView(url: link, fallbackTitle: title)
            case .make(let link):
                MakeVideoView(seed: MakeVideoSeed(backTitle: "事件", articleURL: link,
                                                  eventTopic: detail?.title ?? title, eventSourceIDs: sources.map(\.id)))
                    .toolbar(.hidden, for: .navigationBar)
            case .compose:
                BrainDiscoverView(eventTitle: detail?.title ?? title, sources: sources)
            }
        }
        .task {
            busy = true
            do {
                let current: BrainItem = try await session.api.get("/brain/events/\(eventID)")
                if let canonical = current.mergedInto {
                    detail = try await session.api.get("/brain/events/\(canonical)")
                } else {
                    detail = current
                }
                if let detail { await loadSources(detail.id, offset: 0) }
            } catch {
                if !Task.isCancelled { self.error = error.localizedDescription }
            }
            busy = false
        }
    }

    @MainActor private func loadSources(_ id: Int, offset: Int) async {
        busy = true
        error = nil
        defer { busy = false }
        do {
            let page: BrainPage<BrainSource> = try await session.api.get("/brain/events/\(id)/sources", query: [
                URLQueryItem(name: "offset", value: String(offset))
            ])
            guard !Task.isCancelled else { return }
            if offset == 0 { sources = page.items } else { sources += page.items }
            nextOffset = page.nextOffset
        } catch {
            if !Task.isCancelled { self.error = error.localizedDescription }
        }
    }
}

private struct BrainEditorsCard: View {
    @EnvironmentObject private var session: AppSession
    let people: [BrainEditor]

    /// 普通版（creator 账号）不显示员工专用的内容。
    var body: some View {
        if !session.isCreator { staffBody }
    }

    @ViewBuilder private var staffBody: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("谁剪过这条").font(NewsFonts.subheadline.weight(.bold))
            ForEach(people, id: \.self) { person in
                row(person)
            }
        }
        .padding(12)
        .background(Theme.card, in: RoundedRectangle(cornerRadius: 12))
        .overlay { RoundedRectangle(cornerRadius: 12).strokeBorder(Theme.cardLine) }
    }

    private func row(_ person: BrainEditor) -> some View {
        let done = person.state == "done"
        let length = person.seconds.map { String(format: "%d:%02d", $0 / 60, $0 % 60) }
        let label = person.kind == "手工模式" ? HomeTool.manual.title : person.kind
        let kind = [label, length].compactMap { $0 }.joined(separator: " ")
        return HStack(spacing: 6) {
            Text(person.who).fontWeight(.heavy).foregroundStyle(Theme.brand)
            Text("\(Format.relative(person.at)) · \(kind)").foregroundStyle(Theme.inkMuted)
            Spacer(minLength: 0)
            Text(done ? "已剪辑" : "正在剪").fontWeight(.semibold)
                .padding(.horizontal, 6).padding(.vertical, 2)
                .foregroundStyle(done ? Theme.accentInk : Theme.cautionInk)
                .background(done ? Theme.accentSoft : Theme.cautionSoft, in: Capsule())
        }
        .font(NewsFonts.caption)
    }
}

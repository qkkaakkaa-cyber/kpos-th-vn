import SwiftUI

struct BrainItem: Decodable, Identifiable {
    let id: Int
    let title: String
    let label: String?
    /// 话题名：从泰文报道里选出的泰语话题词译成的中文短语。还没定名时为空，热词里不显示这个事件。
    let topic: String?
    let topicNative: String?
    let summary: String
    let lastSeen: String?
    let mergedInto: Int?
    let isPublished: Bool
    /// 带时间窗口请求时是窗口内的去重来源数；否则是快照窗口内的总数。
    let sourceCount: Int
    /// 固定关注中，所选时段内实际匹配的来源数。
    let watchMatches: Int?
    let watchWords: [String]?
    let totalCount: Int?
    /// 服务端算好的 1–5 档。旧服务器没有，这时用同一算法在本机算。
    let heat: Int?
    /// 「3 小时」窗口：new = 新出现，rising = 明显加快。
    let trend: String?
    let outputs: [BrainOutput]?
}

struct BrainOutput: Decodable, Identifiable {
    let id: Int
    let title: String
    let url: String
}

struct BrainSource: Decodable, Identifiable {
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

struct BrainWatchTopic: Decodable, Hashable {
    let key: String
    let title: String
}

struct BrainSnapshot: Decodable {
    let builtAt: String?
    let windowEnd: String?
    let ageMinutes: Int?
    /// 服务器按「近 N 小时」统计时返回 3、24 或 72；没有就是旧服务器，数字是累计。
    let windowHours: Int?
    /// 快照带话题名时有值。
    let topics: String?
    let windowQuiet: Bool?
    /// 时间窗口没覆盖完整或快照过期时，服务端给的一句提示。
    let rangeNotice: String?
    /// 服务器支持的固定关注主题；旧服务器没有，就不显示主题切换。
    let watchTopics: [BrainWatchTopic]?
    /// 服务器上次成功检查有没有新数据的时间；旧服务器没有。
    let checkedAt: String?
}

struct BrainPage<Row: Decodable>: Decodable {
    let items: [Row]
    let nextOffset: Int?
    let snapshot: BrainSnapshot?
}

struct BrainSearch: Decodable {
    let events: [BrainItem]
    let unassignedSources: [BrainSource]
    let snapshot: BrainSnapshot?
    /// 固定关注才有：这次实际搜了哪些已收录的内容。
    let coverageNote: String?
}

/// 热词分档，和服务端同一算法：
/// 对数刻度；第一名超过第二名 3 倍时以第二名为基准；基准最低 16；第 5 档只给第一名（至少 8 条）。
enum BrainHeat {
    static func levels(_ counts: [Int]) -> [Int: Int] {
        let ordered = counts.filter { $0 > 0 }.sorted(by: >)
        guard let lead = ordered.first else { return [:] }
        let reference = ordered.count > 1 && lead > 3 * ordered[1] ? ordered[1] : lead
        let scale = log2(1 + Double(max(16, reference)))
        var result: [Int: Int] = [:]
        for count in Set(ordered) {
            let share = min(1, log2(1 + Double(count)) / scale)
            if count == lead && count >= 8 && share >= 0.85 {
                result[count] = 5
            } else {
                result[count] = share >= 0.85 ? 4 : share >= 0.6 ? 3 : share >= 0.4 ? 2 : 1
            }
        }
        return result
    }
}

/// 新闻大脑：热词（来源越多字越大）、固定关注、搜索。和 iPhone 版用同一套接口和口径。
struct BrainView: View {
    @EnvironmentObject private var session: MacSession
    @State private var hours = 24
    @State private var items: [BrainItem] = []
    @State private var snapshot: BrainSnapshot?
    @State private var loading = false
    @State private var error: String?
    @State private var query = ""
    @State private var results: BrainSearch?
    @State private var searching = false
    @State private var unpublishedOnly = false
    @Environment(\.scenePhase) private var scenePhase
    @State private var nextRefreshAt: Date?
    @FocusState private var searchFocused: Bool
    /// 固定关注的主题；nil 是热词。
    @State private var watch: String?
    @State private var watchResults: (topic: String, hours: Int, result: BrainSearch)?
    @State private var watchTopics: [BrainWatchTopic] = []

    private var canAutoRefresh: Bool {
        nextRefreshAt != nil && !loading && !searching && !searchFocused && results == nil
    }

    private var shown: [BrainItem] { unpublishedOnly ? items.filter { !$0.isPublished } : items }
    private var windowed: Bool { snapshot?.windowHours == hours }
    private var topicsOnly: Bool { snapshot?.topics != nil }
    private var cloudItems: [BrainItem] { topicsOnly ? shown.filter { !($0.topic ?? "").isEmpty } : shown }
    private var unnamedItems: [BrainItem] { topicsOnly ? shown.filter { ($0.topic ?? "").isEmpty } : [] }
    private var windowName: String { hours == 3 ? "近 3 小时" : "近 \(hours / 24) 天" }

    private var countCaption: String {
        windowed ? "数字是\(windowName)新收录的泰文来源数（按链接去重）。来源越多，字越大。"
                 : "服务器还没有按时段统计，数字是事件库近几天的累计来源数。"
    }

    var body: some View {
        VStack(spacing: 0) {
            controls
            if let error { NoteBox(text: error, caution: true).padding(.horizontal, Brand.gutter).padding(.bottom, 10) }
            if let results {
                resultList(results, empty: "没有找到相关事件或报道。", busy: searching)
            } else if let watch {
                watchCloud(watchResults.flatMap { $0.topic == watch && $0.hours == hours ? $0.result : nil })
            } else {
                cloud
            }
        }
        .brandPage("新闻大脑", subtitle: freshnessText, back: false) {
            Button { Task { await load() } } label: { Label("刷新", systemImage: "arrow.clockwise") }.disabled(loading)
        }
        .task(id: [String(hours), watch ?? ""]) { await load() }
        // 窗口在前台时每 5 分钟静默取一次；正在搜索或加载时跳过。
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

    /// 「上次检查」和「数据截至」分开写：检查成功但没有新报道时，后者不变。
    private var freshnessText: String {
        let shownSnapshot = results?.snapshot ?? (watch == nil ? snapshot : watchResults?.result.snapshot)
        let data = TimeText.short(shownSnapshot?.windowEnd).map { "数据截至 " + $0 }
        let checked = TimeText.short(shownSnapshot?.checkedAt).map { "上次检查 " + $0 }
        return [checked, data].compactMap { $0 }.joined(separator: " · ")
    }

    /// 搜索框让出空间，保证右侧筛选完整显示。
    private var controls: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 12) {
                HStack(spacing: 8) {
                    Image(systemName: "magnifyingglass").foregroundStyle(Brand.inkMuted)
                    TextField("搜索事件，或粘贴一条报道链接", text: $query)
                        .focused($searchFocused)
                        .textFieldStyle(.plain)
                        .font(.system(size: 16))
                        .onSubmit { Task { await search() } }
                }
                .padding(.horizontal, 14)
                .frame(height: 48)
                .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(Brand.hairline))
                .frame(maxWidth: 380)
                if results != nil {
                    Button("返回") { results = nil; query = "" }.buttonStyle(.brandQuiet)
                } else {
                    BrandSegments(selection: $hours, options: [(3, "3 小时"), (24, "1 天"), (72, "3 天")])
                        .fixedSize(horizontal: true, vertical: false)
                        .disabled(snapshot != nil && snapshot?.windowHours == nil && watch == nil)
                    Button {
                        unpublishedOnly.toggle()
                    } label: {
                        Text("只看未发").fixedSize(horizontal: true, vertical: false)
                    }
                    .buttonStyle(BrandButtonStyle(kind: unpublishedOnly ? .primary : .secondary, large: true))
                    .accessibilityAddTraits(unpublishedOnly ? .isSelected : [])
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            if results == nil && !watchTopics.isEmpty {
                BrandSegments(selection: $watch,
                              options: [(String?.none, "热词")] + watchTopics.map { (Optional($0.key), $0.title) })
            }
        }
        .padding(.horizontal, Brand.gutter)
        .padding(.top, 20)
        .padding(.bottom, 12)
    }

    private var cloud: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                FacebookCollectionNotice()
                if let notice = snapshot?.rangeNotice {
                    NoteBox(text: notice, caution: true)
                } else if let age = snapshot?.ageMinutes, age > 120 {
                    NoteBox(text: "事件库已经 \(age / 60) 小时没有更新，最新的事可能还没收进来。", caution: true)
                }
                if shown.isEmpty {
                    if loading {
                        ProgressView().frame(maxWidth: .infinity).padding(.top, 80)
                    } else {
                        BrandEmpty(title: "\(windowName)没有收录到事件", icon: "circle.hexagongrid")
                    }
                } else {
                    if !cloudItems.isEmpty {
                        BrainCloud(words: cloudItems.map { BrainWord(item: $0, windowed: windowed) })
                    }
                    if !unnamedItems.isEmpty {
                        // 没有泰文依据或译名未通过核对的事件：不编话题名，用完整标题列出来。
                        Text("话题名待补 · \(unnamedItems.count)").font(BrandType.section).foregroundStyle(Brand.deep)
                        ForEach(unnamedItems) { item in
                            BrandRow(value: BrainOpen(id: item.id, title: item.title)) {
                                HStack(alignment: .firstTextBaseline) {
                                    Text(item.title).font(BrandType.body).foregroundStyle(Brand.ink)
                                    Spacer(minLength: 12)
                                    Text("\(item.sourceCount)").font(BrandType.note.weight(.semibold)).foregroundStyle(Brand.inkMuted)
                                }
                            }
                        }
                    }
                    if windowed && snapshot?.windowQuiet == true {
                        Text("近 3 小时报道较少。").font(BrandType.note).foregroundStyle(Brand.inkMuted)
                    }
                    HStack(spacing: 16) {
                        if shown.contains(where: { $0.trend != nil }) {
                            HStack(spacing: 5) {
                                Circle().fill(Color(hex: 0xE08A2E)).frame(width: 8, height: 8)
                                Text("新出现或在升温")
                            }
                        }
                        Label("站内已发", systemImage: "checkmark")
                        Text(countCaption)
                    }
                    .font(BrandType.caption)
                    .foregroundStyle(Brand.inkMuted)
                }
            }
            .padding(.horizontal, Brand.gutter)
            .padding(.bottom, 28)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    private func watchCloud(_ result: BrainSearch?) -> some View {
        let matching = (result?.events ?? []).filter { !unpublishedOnly || !$0.isPublished }
        let words = BrainWord.watch(matching, crime: watch == "china_crime")
        let unassigned = result?.unassignedSources.count ?? 0
        return ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                FacebookCollectionNotice()
                if let notice = result?.snapshot?.rangeNotice {
                    NoteBox(text: notice, caution: true)
                }
                if result == nil && error == nil {
                    ProgressView().frame(maxWidth: .infinity).padding(.top, 80)
                } else if result != nil {
                    if words.isEmpty {
                        BrandEmpty(title: "这个时段暂无已命名的话题", icon: "circle.hexagongrid")
                    } else {
                        BrainCloud(words: words)
                        Label("站内已发 · 数字是\(windowName)匹配的来源数", systemImage: "checkmark")
                            .font(BrandType.caption).foregroundStyle(Brand.inkMuted)
                    }
                    if unassigned > 0 {
                        Text("当前结果中还有 \(unassigned) 条报道待归入事件。")
                            .font(BrandType.caption).foregroundStyle(Brand.inkMuted)
                    }
                    if let note = result?.coverageNote {
                        Text(note).font(BrandType.caption).foregroundStyle(Brand.inkMuted)
                    }
                }
            }
            .padding(.horizontal, Brand.gutter)
            .padding(.bottom, 28)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    private func resultList(_ results: BrainSearch?, empty: String, busy: Bool) -> some View {
        let events = (results?.events ?? []).filter { !unpublishedOnly || !$0.isPublished }
        let loose = results?.unassignedSources ?? []
        return ScrollView {
            LazyVStack(alignment: .leading, spacing: 8) {
                if let notice = results?.snapshot?.rangeNotice { NoteBox(text: notice, caution: true) }
                if busy { ProgressView() }
                if events.isEmpty && loose.isEmpty && !busy {
                    Text(empty).font(BrandType.body).foregroundStyle(Brand.inkMuted)
                }
                if !events.isEmpty {
                    Text("事件 · \(events.count)").font(BrandType.section).foregroundStyle(Brand.deep)
                }
                ForEach(events) { item in
                    BrandRow(value: BrainOpen(id: item.id, title: item.title)) {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(item.title).font(BrandType.rowTitle).foregroundStyle(Brand.ink)
                            Text([item.isPublished ? "站内已发" : nil, "事件库内 \(item.sourceCount) 条来源",
                                  TimeText.short(item.lastSeen).map { "最近收录 " + $0 }]
                                .compactMap { $0 }.joined(separator: " · "))
                                .font(BrandType.caption).foregroundStyle(Brand.inkMuted)
                            if !item.summary.isEmpty {
                                Text(item.summary).font(BrandType.note).foregroundStyle(Brand.inkMuted).lineLimit(2)
                            }
                        }
                    }
                }
                if !loose.isEmpty {
                    Text("还没归入事件的报道 · \(loose.count)").font(BrandType.section).foregroundStyle(Brand.deep).padding(.top, 10)
                    ForEach(loose) { SourceRow(source: $0) }
                }
                if let note = results?.coverageNote {
                    Text(note + "按词匹配，结果需要人工核对。")
                        .font(BrandType.caption).foregroundStyle(Brand.inkMuted).padding(.top, 8)
                }
            }
            .padding(.horizontal, Brand.gutter)
            .padding(.vertical, 14)
        }
    }

    /// silent：自动刷新。不显示加载中、不清空结果；失败时保留原有内容，一分钟后再试。
    private func load(silent: Bool = false) async {
        if !silent { loading = true }
        defer { if !silent { loading = false } }
        let requestedHours = hours
        let requestedWatch = watch
        func stillCurrent() -> Bool {
            !Task.isCancelled && watch == requestedWatch && hours == requestedHours
                && (!silent || canAutoRefresh)
        }
        do {
            if let topic = requestedWatch {
                if !silent { watchResults = nil }
                let found: BrainSearch = try await session.api.get("/brain/watch", query: [
                    URLQueryItem(name: "topic", value: topic), URLQueryItem(name: "hours", value: String(requestedHours))])
                guard stillCurrent() else { return }
                watchResults = (topic, requestedHours, found)
                if let topics = found.snapshot?.watchTopics { watchTopics = topics }
            } else {
                let page: BrainPage<BrainItem> = try await session.api.get("/brain/events", query: [
                    URLQueryItem(name: "hours", value: String(requestedHours)), URLQueryItem(name: "limit", value: "50")])
                guard stillCurrent() else { return }
                items = page.items
                snapshot = page.snapshot
                watchTopics = page.snapshot?.watchTopics ?? []
            }
            error = nil
            nextRefreshAt = Date.now.addingTimeInterval(300)
        } catch {
            guard stillCurrent() else { return }
            if silent { nextRefreshAt = Date.now.addingTimeInterval(60) }
            else { self.error = session.message(for: error) }
        }
    }

    private func search() async {
        let text = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { results = nil; return }
        searching = true
        defer { searching = false }
        let isLink = text.lowercased().hasPrefix("http")
        do {
            results = try await session.api.get("/brain/search", query: [URLQueryItem(name: isLink ? "url" : "q", value: text)])
            error = nil
        } catch {
            self.error = session.message(for: error)
        }
    }
}

struct WatchKeywordRoute: Hashable {
    let keyword: String
    let events: [BrainOpen]
}

private struct BrainWord: Identifiable {
    let text: String
    let count: Int?
    let heat: Int?
    let published: Bool
    let trend: String?
    let events: [BrainOpen]
    var id: BrainOpen { events[0] }

    init(item: BrainItem, windowed: Bool) {
        text = [item.topic, item.label, item.title].compactMap { $0 }.first { !$0.isEmpty } ?? ""
        count = item.sourceCount
        heat = windowed ? item.heat : nil
        published = item.isPublished
        trend = item.trend
        events = [BrainOpen(id: item.id, title: item.title)]
    }

    private init(keyword: String, items: [BrainItem]) {
        text = keyword
        let counts = items.compactMap(\.watchMatches)
        count = counts.count == items.count ? counts.reduce(0, +) : nil
        heat = nil
        published = items.allSatisfy(\.isPublished)
        trend = items.count == 1 ? items.first?.trend : nil
        events = items.map { BrainOpen(id: $0.id, title: $0.title) }
    }

    static func watch(_ items: [BrainItem], crime: Bool) -> [Self] {
        let groups = Dictionary(grouping: items) { item in
            if let topic = item.topic, !topic.isEmpty { return topic }
            return WatchKeywords.label(for: item.watchWords ?? [], crime: crime)
        }
        return groups.map { Self(keyword: $0.key, items: $0.value) }.sorted {
            if $0.count != $1.count { return ($0.count ?? 0) > ($1.count ?? 0) }
            return $0.text < $1.text
        }
    }
}

/// Only use words the watch query matched. An unknown translation keeps the section's own label.
private enum WatchKeywords {
    private static let crimeTerms: [(String, [String])] = [
        ("电信诈骗", ["คอลเซ็นเตอร์", "电诈"]),
        ("人头账户", ["บัญชีม้า"]),
        ("语音网关设备", ["ซิมบ็อกซ์"]),
        ("网络赌博", ["พนันออนไลน์", "gambling", "网赌", "赌博"]),
        ("诈骗", ["ฉ้อโกง", "หลอกลวง", "scam", "scams", "scammer", "scammers", "fraud", "诈骗"]),
        ("绑架", ["ลักพาตัว", "kidnap", "kidnapped", "kidnapping", "绑架"]),
        ("勒索", ["เรียกค่าไถ่", "อุ้มเรียกค่าไถ่", "ransom", "勒索"]),
        ("洗钱", ["ฟอกเงิน", "laundering", "洗钱"]),
        ("毒品案件", ["ยาเสพติด", "drug", "drugs", "narcotics", "毒品", "贩毒"]),
        ("入境与居留", ["ลักลอบเข้าเมือง", "อยู่เกินกำหนด", "overstay", "overstayed", "非法滞留", "非法入境", "非法务工"]),
        ("通缉", ["หมายจับ", "通缉"]),
        ("警方抓捕", ["จับกุม", "arrest", "arrested", "arrests", "逮捕", "抓获", "落网", "被捕", "拘留"])
    ]
    private static let relatedTerms: [(String, [String])] = [
        ("中泰高铁", ["รถไฟความเร็วสูงไทย-จีน", "中泰高铁"]),
        ("中泰铁路", ["รถไฟไทย-จีน", "中泰铁路"]),
        ("中国游客", ["นักท่องเที่ยวจีน", "chinese tourist", "chinese tourists", "中国游客"]),
        ("中国签证", ["ฟรีวีซ่าจีน", "วีซ่าจีน"]),
        ("中国驻泰使馆", ["สถานทูตจีน", "中国大使馆", "中国驻泰"]),
        ("中资与中国市场", ["ทุนจีน", "ตลาดจีน", "สินค้าจีน", "中资"]),
        ("中泰关系", ["ไทย-จีน", "ไทยจีน", "ความสัมพันธ์ไทย-จีน", "sino-thai", "thai-chinese", "china-thailand", "thailand-china", "中泰", "泰中"]),
        ("人民币", ["yuan", "人民币"])
    ]

    static func label(for words: [String], crime: Bool) -> String {
        let matched = Set(words)
        let translations = crime ? crimeTerms : relatedTerms
        if let term = translations.first(where: { !matched.isDisjoint(with: $0.1) }) {
            return crime ? "涉华" + term.0 : term.0
        }
        return crime ? "涉华案件" : "中国相关"
    }
}

/// 热词：五档大小，入场弹出、缓慢浮动，大词带一点呼吸。系统开了「减弱动态效果」或窗口不在前台时静止。
private struct BrainCloud: View {
    let words: [BrainWord]
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.controlActiveState) private var windowState
    @State private var appearedAt = Date.now

    var body: some View {
        let animate = !reduceMotion && scenePhase == .active && windowState != .inactive
        let fallback = BrainHeat.levels(words.compactMap(\.count))
        TimelineView(.animation(minimumInterval: 1.0 / 30, paused: !animate)) { context in
            let elapsed = context.date.timeIntervalSince(appearedAt)
            FlowLayout(spacing: 12, lineSpacing: 14) {
                ForEach(Array(words.enumerated()), id: \.element.id) { index, word in
                    let level = min(5, max(1, word.heat ?? word.count.flatMap { fallback[$0] } ?? 1))
                    let delay = Double(index % 40) * 0.05
                    let progress = animate ? min(1, max(0, (elapsed - delay) / 0.55)) : 1
                    let back = 1 + 2.70158 * pow(progress - 1, 3) + 1.70158 * pow(progress - 1, 2)
                    let cycle = 4.2 + Double(index % 6) * 0.5
                    let phase = elapsed * 2 * Double.pi / cycle + Double(index) * 1.75
                    let drift: Double = [2, 3, 4, 4, 4][level - 1]
                    let breathe = level >= 4 ? 0.012 * sin(phase * 0.8) * progress : 0
                    chip(word, level: level)
                        .opacity(min(1, progress * 1.6))
                        .scaleEffect(animate ? min(1, 0.7 + 0.3 * back) + breathe : 1)
                        .offset(y: animate ? sin(phase) * drift * progress + 5 * (1 - progress) : 0)
                }
            }
        }
        .onAppear { appearedAt = .now }
    }

    private func chip(_ word: BrainWord, level: Int) -> some View {
        let size: CGFloat = [17, 21, 26, 34, 48][level - 1]
        let height: CGFloat = [40, 48, 58, 72, 96][level - 1]
        let fill: Color = [Brand.surface, Brand.soft, Brand.mid, Brand.purple, Brand.deep][level - 1]
        let ink: Color = level >= 4 ? .white : level == 1 ? Brand.inkMuted : Brand.deep
        let number = word.count
        let numberInk = [Brand.purple, Color(hex: 0x267160), Color(hex: 0x803C17),
                         Color(hex: 0xFFF1C2), Color(hex: 0xE0CFFF)][level - 1]
        let label = HStack(spacing: 8) {
                Text(word.text)
                    .font(.system(size: size, weight: level == 1 ? .semibold : .heavy))
                    .lineLimit(1)
                if word.trend != nil {
                    Circle().fill(Color(hex: 0xE08A2E)).frame(width: max(7, size * 0.26), height: max(7, size * 0.26))
                }
                if word.published { Image(systemName: "checkmark").font(.system(size: size * 0.5, weight: .bold)).opacity(0.75) }
                if let number {
                    Text("\(number)")
                        .font(.system(size: max(11, size * 0.5), weight: .bold))
                        .monospacedDigit()
                        .foregroundStyle(numberInk)
                        .fixedSize(horizontal: true, vertical: false)
                }
        }
            .foregroundStyle(ink)
            .padding(.horizontal, [16, 20, 23, 26, 29][level - 1])
            .frame(height: height)
            .background(fill, in: Capsule())
            .overlay { if level == 1 { Capsule().strokeBorder(Brand.hairline) } }
            .contentShape(Capsule())
        return Group {
            if word.events.count == 1 {
                NavigationLink(value: word.id) { label }
            } else {
                NavigationLink(value: WatchKeywordRoute(keyword: word.text, events: word.events)) { label }
            }
        }
        .buttonStyle(.plain)
        .help(word.events.count == 1 ? word.id.title : "\(word.events.count) 个相关事件")
        .accessibilityLabel(word.text + (number.map { "，\($0) 条来源" } ?? "")
                            + (word.trend == "new" ? "，新出现" : word.trend == "rising" ? "，在升温" : "")
                            + (word.published ? "，站内已发" : ""))
    }
}

struct SourceRow: View {
    let source: BrainSource

    var body: some View {
        BrandRow(value: ArticleRoute(url: source.url, title: source.headline)) {
            VStack(alignment: .leading, spacing: 3) {
                Text(source.headline).font(BrandType.rowTitle).foregroundStyle(Brand.ink).lineLimit(2)
                Text([source.outlet, TimeText.short(source.publishedAt)].compactMap { $0 }.filter { !$0.isEmpty }
                    .joined(separator: " · ")).font(BrandType.body).foregroundStyle(Brand.inkMuted)
            }
        }
    }
}

/// 事件详情：摘要、站内已发稿件、来源报道。点一条来源进全文页，在那里做事件全文、找图和生成。
struct BrainDetailView: View {
    let eventID: Int
    let title: String
    @EnvironmentObject private var session: MacSession
    @State private var detail: BrainItem?
    @State private var sources: [BrainSource] = []
    @State private var nextOffset: Int?
    @State private var error: String?

    var body: some View {
        HStack(spacing: 0) {
            BrandColumn(width: 460) {
                if let detail {
                    StepTitle(title: "这件事")
                    if !detail.summary.isEmpty {
                        Text(detail.summary).font(BrandType.reading).lineSpacing(7).textSelection(.enabled)
                    }
                    if let first = sources.first {
                        StepTitle(title: "用这件事做")
                        HStack(spacing: 8) {
                            NavigationLink(value: ArticleRoute(url: first.url, title: first.title)) { Text("打开全文").wide() }
                                .buttonStyle(.brandPrimaryLarge)
                            NavigationLink(value: ImagesRoute(url: first.url, title: detail.title)) { Text("一键找图").wide() }
                                .buttonStyle(BrandButtonStyle(kind: .secondary, large: true))
                            NavigationLink(value: CopyRoute(url: first.url, title: detail.title)) { Text("图文稿").wide() }
                                .buttonStyle(BrandButtonStyle(kind: .secondary, large: true))
                        }
                        Text("工具以最新一条来源报道为起点，也可以打开右边任一条报道再使用。")
                            .font(BrandType.body).foregroundStyle(Brand.inkMuted)
                    }
                    StepTitle(title: "站内已发")
                    if let outputs = detail.outputs, !outputs.isEmpty {
                        ForEach(outputs) { output in
                            BrandRow(value: ArticleRoute(url: output.url, title: output.title)) {
                                Text(output.title).font(BrandType.rowTitle).foregroundStyle(Brand.ink)
                            }
                        }
                    } else {
                        Text("这件事还没有发过稿。").font(BrandType.body).foregroundStyle(Brand.inkMuted)
                    }
                } else if error == nil {
                    ProgressView().frame(maxWidth: .infinity).padding(.top, 60)
                }
                if let error { NoteBox(text: error, caution: true) }
            }
            BrandColumn(tinted: true) {
                StepTitle(title: "来源报道", detail: "\(sources.count) 条")
                ForEach(sources) { SourceRow(source: $0) }
                if let nextOffset {
                    Button("加载更多") { Task { await loadSources(offset: nextOffset) } }
                }
                if sources.isEmpty && detail != nil && error == nil {
                    Text("事件库里暂时没有可读的来源报道。").foregroundStyle(Brand.inkMuted)
                }
            }
        }
        .brandPage(detail?.title ?? title,
                   subtitle: detail.map { [$0.isPublished ? "站内已发" : "站内未发", "事件库内 \($0.sourceCount) 条来源",
                                           TimeText.short($0.lastSeen).map { "最近收录 " + $0 }].compactMap { $0 }.joined(separator: " · ") } ?? "")
        .task { if detail == nil { await load() } }
    }

    private func load() async {
        do {
            var current: BrainItem = try await session.api.get("/brain/events/\(eventID)")
            if let canonical = current.mergedInto {
                current = try await session.api.get("/brain/events/\(canonical)")
            }
            detail = current
            await loadSources(offset: 0)
        } catch {
            self.error = session.message(for: error)
        }
    }

    private func loadSources(offset: Int) async {
        guard let id = detail?.id else { return }
        do {
            let page: BrainPage<BrainSource> = try await session.api.get("/brain/events/\(id)/sources", query: [
                URLQueryItem(name: "offset", value: String(offset))])
            sources = offset == 0 ? page.items : sources + page.items
            nextOffset = page.nextOffset
        } catch {
            self.error = session.message(for: error)
        }
    }
}

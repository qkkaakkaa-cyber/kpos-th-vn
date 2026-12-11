import SwiftUI

struct TuwenView: View {
    @EnvironmentObject private var session: AppSession
    @EnvironmentObject private var records: TuwenRecords
    @Environment(\.horizontalSizeClass) private var sizeClass
    @State private var feeds: FeedsResponse?
    @State private var sectionID = "huaren"
    @State private var hours = 24
    @State private var error: String?
    @State private var opened: TuwenTarget?
    @State private var wideSelection: WideSelection?
    @State private var resume: TuwenRecordRoute?
    @State private var importingRecords = false
    @State private var recordMessage: String?

    private struct WideSelection {
        let target: TuwenTarget
        let id = UUID()
    }

    private var categories: [FeedSection] {
        feeds?.sections.filter { !$0.id.hasPrefix("hot_") } ?? []
    }

    private var currentSection: FeedSection? {
        categories.first { $0.id == sectionID } ?? categories.first
    }

    private var unfinished: TuwenRecord? {
        records.records.first { $0.tool == .share && $0.facebookURL == nil && ($0.pending || $0.draft != nil) }
    }

    var body: some View {
        GeometryReader { geometry in
            let wide = sizeClass == .regular && geometry.size.width >= 620
            let items = rankedItems()
            let selectedURL = wide ? (wideSelection?.target.url ?? items.first?.url) : nil
            if wide {
                HStack(spacing: 0) {
                    listing(items, wide: true, selectedURL: selectedURL)
                        .frame(width: min(370, geometry.size.width * 0.45))
                    Divider()
                    wideDetail(items.first)
                }
            } else {
                listing(items, wide: false, selectedURL: nil)
            }
        }
        .background(Theme.surface)
        .toolbar(.hidden, for: .navigationBar)
        .task { if feeds == nil { await load(refresh: false) } }
        .navigationDestination(item: $opened) { target in
            TuwenArticleView(url: target.url, fallbackTitle: target.title, start: target.tool)
                .toolbar(.visible, for: .navigationBar)
        }
        .navigationDestination(item: $resume) { page in
            TuwenRecordDetail(id: page.id)
        }
    }

    private func listing(_ items: [FeedItem], wide: Bool, selectedURL: String?) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                Text("图文").font(NewsFonts.largeTitle.weight(.bold)).foregroundStyle(Theme.ink)
                if !categories.isEmpty { categoryBar }
                if let unfinished { continueDraft(unfinished) }
                if session.options?.tuwenRecords == true {
                    Button {
                        Task { await restoreRecords() }
                    } label: {
                        Label(importingRecords ? "正在恢复图文记录…" : "恢复图文记录", systemImage: "arrow.down.circle")
                            .font(NewsFonts.subheadline.weight(.medium))
                            .frame(minHeight: 44)
                    }
                    .disabled(importingRecords)
                }
                if let error {
                    Label(error, systemImage: "exclamationmark.triangle")
                        .font(NewsFonts.subheadline).foregroundStyle(Theme.cautionInk)
                }
                if feeds == nil, error == nil {
                    ProgressView("正在加载新闻…").frame(maxWidth: .infinity).padding(.vertical, 22)
                } else if let section = currentSection {
                    rankingHeader
                    if items.isEmpty {
                        Text(section.error.isEmpty ? "近 \(hours) 小时暂无热门新闻" : section.error)
                            .font(NewsFonts.subheadline).foregroundStyle(Theme.inkMuted)
                            .padding(.vertical, 16)
                    }
                    if let first = items.first {
                        featured(first, wide: wide, selected: first.url == selectedURL)
                    }
                    LazyVStack(spacing: 0) {
                        ForEach(Array(items.dropFirst().enumerated()), id: \.element.id) { offset, item in
                            Divider()
                            row(item, rank: offset + 2, wide: wide, selected: item.url == selectedURL)
                        }
                    }
                }
            }
            .padding(.horizontal, 20)
            .padding(.top, 12)
            .padding(.bottom, 28)
            .readableWidth()
        }
        .refreshable { await load(refresh: true) }
        .toast($recordMessage)
    }

    private var categoryBar: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 16) {
                ForEach(categories) { section in
                    let selected = currentSection?.id == section.id
                    Button {
                        sectionID = section.id
                        wideSelection = nil
                    } label: {
                        Text(section.name)
                            .font(NewsFonts.subheadline.weight(selected ? .bold : .medium))
                            .foregroundStyle(selected ? Theme.brand : Theme.inkMuted)
                            .fixedSize(horizontal: true, vertical: false)
                            .frame(minWidth: 34, minHeight: 44)
                            .overlay(alignment: .bottom) {
                                if selected { Rectangle().fill(Theme.brand).frame(height: 2) }
                            }
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("tuwen.category.\(section.id)")
                    .accessibilityAddTraits(selected ? .isSelected : [])
                }
            }
        }
        .overlay(alignment: .bottom) { Divider().allowsHitTesting(false) }
    }

    private var rankingHeader: some View {
        HStack {
            Text("热门排行").font(NewsFonts.headline)
            Spacer(minLength: 8)
            Text("时间").font(NewsFonts.caption.weight(.medium)).foregroundStyle(Theme.inkMuted)
                .accessibilityHidden(true)
            Picker("热门时间", selection: $hours) {
                Text("3 小时").tag(3)
                Text("24 小时").tag(24)
            }
            .pickerStyle(.segmented)
            .frame(maxWidth: 155)
            .accessibilityIdentifier("tuwen.ranking.hours")
            .onChange(of: hours) { wideSelection = nil }
        }
    }

    private func continueDraft(_ record: TuwenRecord) -> some View {
        HStack(spacing: 10) {
            VStack(alignment: .leading, spacing: 3) {
                Text("继续上次").font(NewsFonts.caption.weight(.bold)).foregroundStyle(Theme.brand)
                Text(record.draft?.title ?? record.title)
                    .font(NewsFonts.subheadline.weight(.semibold)).foregroundStyle(Theme.ink)
                    .lineLimit(1)
                let status = draftStatus(record)
                if !status.isEmpty {
                    Text(status).font(NewsFonts.caption.weight(.medium)).foregroundStyle(Theme.inkMuted)
                        .lineLimit(1)
                }
            }
            Spacer(minLength: 0)
            Button("继续") { resume = TuwenRecordRoute(id: record.id) }
                .buttonStyle(SoftButtonStyle(height: 40))
        }
        .padding(12)
        .background(Theme.brandSoft, in: RoundedRectangle(cornerRadius: 12))
    }

    /// 只写记录里真实有的状态：处理进度或文案是否已写好、选了几张图。
    private func draftStatus(_ record: TuwenRecord) -> String {
        var parts: [String] = []
        if record.pending {
            parts.append(record.label)
        } else if record.draft != nil || record.copy != nil {
            parts.append("文案已写好")
        }
        let count = record.selected?.count ?? min(record.pictures.count, 9)
        if count > 0 { parts.append("选了 \(count) 张图") }
        return parts.joined(separator: " · ")
    }

    private func rankedItems(now: Date = .now) -> [FeedItem] {
        guard let section = currentSection else { return [] }
        let dayRanking = feeds?.sections.first { $0.id == "hot_day" }?.items ?? []
        var ranks: [String: Int] = [:]
        for (index, item) in dayRanking.enumerated() where ranks[item.id] == nil {
            ranks[item.id] = index
        }
        let cutoff = now.addingTimeInterval(-Double(hours) * 3600)
        var seen = Set<String>()
        let dated = section.items.compactMap { item -> (item: FeedItem, date: Date)? in
            guard let date = Format.parse(item.date), date >= cutoff, date <= now,
                  seen.insert(item.id).inserted else { return nil }
            return (item, date)
        }
        return dated.sorted { lhs, rhs in
            let left = ranks[lhs.item.id] ?? Int.max
            let right = ranks[rhs.item.id] ?? Int.max
            if left != right { return left < right }
            let leftCount = lhs.item.mediaCount ?? 0
            let rightCount = rhs.item.mediaCount ?? 0
            if leftCount != rightCount { return leftCount > rightCount }
            if lhs.date != rhs.date { return lhs.date > rhs.date }
            return lhs.item.id < rhs.item.id
        }.map(\.item)
    }

    private func featured(_ item: FeedItem, wide: Bool, selected: Bool) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Button { open(item, wide: wide) } label: {
                ZStack(alignment: .topLeading) {
                    if let path = item.image, !path.isEmpty {
                        AuthImage(path: path, maxSide: 1000)
                    } else {
                        Theme.brandSoft
                    }
                    if !wide {
                        // 手机上标题压在图上，和常见新闻 App 的头条一样。
                        LinearGradient(colors: [.clear, .black.opacity(0.72)], startPoint: .center, endPoint: .bottom)
                        VStack(alignment: .leading, spacing: 0) {
                            Spacer(minLength: 0)
                            Text(item.title)
                                .font(NewsFonts.headline.weight(.bold))
                                .foregroundStyle(.white)
                                .lineLimit(3)
                                .multilineTextAlignment(.leading)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .padding(12)
                        }
                    }
                    Text("头条")
                        .font(NewsFonts.caption.weight(.bold))
                        .foregroundStyle(Theme.onBrand)
                        .padding(.horizontal, 8).padding(.vertical, 4)
                        .background(Theme.brand, in: RoundedRectangle(cornerRadius: 6))
                        .padding(10)
                }
                .frame(height: wide ? 150 : 196)
                .frame(maxWidth: .infinity)
                .clipShape(RoundedRectangle(cornerRadius: 12))
                .contentShape(Rectangle())
                .accessibilityLabel(item.title)
            }
            .buttonStyle(.plain)
            if wide {
                Text(item.title).font(NewsFonts.headline).foregroundStyle(Theme.ink)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if wide {
                // 宽屏：文章就在右边，头条卡只留一个「做图文」。
                HStack(alignment: .center, spacing: 8) {
                    metadata(item)
                    Spacer(minLength: 0)
                    Button("做图文") { open(item, tool: .share, wide: wide) }
                        .font(NewsFonts.caption.weight(.bold))
                        .foregroundStyle(Theme.onBrand)
                        .padding(.horizontal, 12)
                        .frame(minHeight: 44)
                        .background(Theme.brand, in: RoundedRectangle(cornerRadius: 8))
                        .fixedSize(horizontal: true, vertical: false)
                        .buttonStyle(.plain)
                        .accessibilityLabel("做图文：\(item.title)")
                }
            } else {
                metadata(item)
                HStack(spacing: 8) {
                    Button("做图文") { open(item, tool: .share, wide: wide) }
                        .buttonStyle(PrimaryButtonStyle(height: 44))
                    Button("先看全文") { open(item, wide: wide) }
                        .buttonStyle(OutlineButtonStyle(height: 44))
                        .frame(maxWidth: 120)
                }
            }
        }
        .padding(wide ? 10 : 0)
        .background(selected ? Theme.brandSoft : Color.clear, in: RoundedRectangle(cornerRadius: 14))
    }

    private func row(_ item: FeedItem, rank: Int, wide: Bool, selected: Bool) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack(alignment: .top, spacing: 10) {
                Text("\(rank)")
                    .font(NewsFonts.subheadline.weight(.bold).monospacedDigit())
                    .foregroundStyle(rank <= 3 ? Theme.brand : Theme.inkMuted)
                    .frame(width: 22, alignment: .leading)
                    .padding(.top, 2)
                    .accessibilityHidden(true)
                Button { open(item, wide: wide) } label: {
                    Text(item.title)
                        .font(NewsFonts.subheadline.weight(.semibold))
                        .foregroundStyle(Theme.ink)
                        .fixedSize(horizontal: false, vertical: true)
                        .multilineTextAlignment(.leading)
                        .frame(maxWidth: .infinity, alignment: .topLeading)
                        .frame(minHeight: 44, alignment: .topLeading)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                Button("做图文") { open(item, tool: .share, wide: wide) }
                    .font(NewsFonts.caption.weight(.bold))
                    .foregroundStyle(Theme.brand)
                    .padding(.horizontal, 9)
                    .frame(minHeight: 44)
                    .background(Theme.brandSoft, in: RoundedRectangle(cornerRadius: 8))
                    .fixedSize(horizontal: true, vertical: false)
                    .buttonStyle(.plain)
                    .accessibilityLabel("做图文：\(item.title)")
            }
            rankedMetadata(item)
                .padding(.leading, 32)
        }
        .padding(.vertical, 10)
        .padding(.horizontal, wide ? 8 : 0)
        .background(selected ? Theme.brandSoft : Color.clear, in: RoundedRectangle(cornerRadius: 10))
    }

    @ViewBuilder
    private func rankedMetadata(_ item: FeedItem) -> some View {
        if item.editedByTails?.isEmpty == false || item.editingByTails?.isEmpty == false {
            let editors = EditedByBadge(tails: item.editedByTails, editing: item.editingByTails)
                .multilineTextAlignment(.trailing)
            ViewThatFits(in: .horizontal) {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    sourceAndTime(item).fixedSize(horizontal: true, vertical: false)
                    Spacer(minLength: 0)
                    editors.fixedSize(horizontal: true, vertical: false)
                }
                VStack(alignment: .trailing, spacing: 4) {
                    sourceAndTime(item).frame(maxWidth: .infinity, alignment: .leading)
                    editors.fixedSize(horizontal: false, vertical: true)
                }
            }
        } else {
            sourceAndTime(item)
        }
    }

    private func metadata(_ item: FeedItem) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            EditedByBadge(tails: item.editedByTails, editing: item.editingByTails)
            sourceAndTime(item)
        }
    }

    private func sourceAndTime(_ item: FeedItem) -> some View {
        HStack(spacing: 6) {
            if item.chinese == true, currentSection?.id != "huaren" { Tag(text: "华人") }
            Text([item.displayMedia, Format.relative(item.date)].filter { !$0.isEmpty }.joined(separator: " · "))
                .font(NewsFonts.caption.weight(.medium))
                .foregroundStyle(Theme.inkMuted)
                .lineLimit(2)
        }
    }

    private func open(_ item: FeedItem, tool: TuwenTool? = nil, wide: Bool) {
        let target = TuwenTarget(url: item.url, title: item.title, tool: tool)
        if wide { wideSelection = WideSelection(target: target) }
        else { opened = target }
    }

    @ViewBuilder
    private func wideDetail(_ first: FeedItem?) -> some View {
        if let target = wideSelection?.target ?? first.map({ TuwenTarget(url: $0.url, title: $0.title, tool: nil) }) {
            NavigationStack {
                TuwenArticleView(url: target.url, fallbackTitle: target.title, start: target.tool)
            }
            .id(wideSelection?.id.uuidString ?? target.url)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        } else {
            ContentUnavailableView("选择一条新闻", systemImage: "newspaper")
        }
    }

    private func restoreRecords() async {
        let scope = session.accountScope
        importingRecords = true
        defer { importingRecords = false }
        do {
            let count = try await records.downloadShareHistory(api: session.api)
            guard scope == session.accountScope else { return }
            recordMessage = count == 0 ? "没有需要恢复的图文记录" : "已恢复 \(count) 条图文记录"
        } catch is CancellationError {
        } catch {
            guard scope == session.accountScope else { return }
            recordMessage = session.message(for: error)
        }
    }

    private func load(refresh: Bool) async {
        let scope = session.accountScope
        do {
            let query = refresh ? [URLQueryItem(name: "refresh", value: "1")] : []
            let loaded: FeedsResponse = try await session.api.get("/tuwen/feed", query: query)
            guard !Task.isCancelled, scope == session.accountScope else { return }
            feeds = loaded
            error = nil
            if let currentSection { sectionID = currentSection.id }
        } catch is CancellationError {
        } catch {
            guard !Task.isCancelled, scope == session.accountScope else { return }
            self.error = session.message(for: error)
        }
    }
}

struct TuwenTarget: Hashable {
    let url: String
    let title: String
    let tool: TuwenTool?
}

enum TuwenTool: String, Codable {
    case share, images, story

    var title: String {
        switch self {
        case .share: "生成图文"
        case .images: "一键找图"
        case .story: "来龙去脉"
        }
    }

    var icon: String {
        switch self {
        case .share: "square.and.pencil"
        case .images: "photo.on.rectangle.angled"
        case .story: "clock.arrow.circlepath"
        }
    }
}


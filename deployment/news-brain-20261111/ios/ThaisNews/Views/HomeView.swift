import SwiftUI
import PhotosUI
import UIKit

struct HomeView: View {
    @EnvironmentObject private var session: AppSession
    @Environment(\.openURL) private var openURL
    @State private var link = ""
    @State private var sectionID = "recommended"
    @State private var period: HomeNewsPeriod = .day
    @State private var draft: GenerationDraft?
    /// 米卡快剪普通版今天的次数（次数条加载，首页用来判断「视频用完」）。
    @State private var creatorQuota: CreatorQuota?
    @State private var createdJob: Job?
    @State private var previewItem: FeedItem?
    @State private var editorTool: EditorTool?
    @State private var pastedLink: PastedLink?
    @State private var showAllTools = false
    @State private var pendingTool: HomeTool?
    @Binding var showBrain: Bool
    @Environment(\.horizontalSizeClass) private var sizeClass
    @Environment(\.scenePhase) private var scenePhase

    /// 宽屏的新闻大脑入口在侧栏。
    private var sidebarLayout: Bool { sizeClass == .regular }
    private var feeds: FeedsResponse? { session.newsFeeds }
    private var homeSections: [FeedSection] {
        feeds?.homeSections(showDeep: session.supports(.deep),
                            showThaiEntertainment: session.newsroom == .thailand) ?? []
    }
    private var currentSection: FeedSection? {
        homeSections.first { $0.id == sectionID } ?? homeSections.first
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                header
                // 米卡快剪普通版：今天还能做几次。
                if session.isCreator { CreatorQuotaBar(quota: $creatorQuota) }
                // 管理员一进首页就能看到 Facebook 采集是否掉线。
                if session.user?.role == "admin" { FacebookCollectionNotice() }
                if session.isCreator { creatorLinkCard } else { linkCard }
                if session.isCreator && !homeTools.isEmpty {
                    VStack(alignment: .leading, spacing: 8) {
                        Text("创作工具").font(NewsFonts.system(size: 17, weight: .bold)).foregroundStyle(Theme.ink)
                        toolRow
                    }
                    .whiteCard()
                } else if !homeTools.isEmpty { toolRow }
                if session.isCreator {
                    creatorWorkingRow
                } else if session.lastSubmittedJob != nil {
                    Button { session.showHistory() } label: {
                        LinkRow(icon: "checkmark.circle", title: "已提交后台生成", detail: session.isCreator ? "可以接着做下一条，进度和成片在记录里看" : "可以继续选新闻，进度和成片在记录中查看")
                    }.buttonStyle(.plain).accessibilityLabel("已提交后台生成，查看记录")
                }
                // 普通版没有新闻列表，只留创作工具。
                if !session.isCreator { newsSection }
            }
            .padding(.horizontal, 20)
            .padding(.top, 8)
            .padding(.bottom, 28)
            .readableWidth()
        }
        .scrollDismissesKeyboard(.interactively)
        .background(session.isCreator ? Theme.groupedPage : Theme.surface)
        .toolbar(.hidden, for: .navigationBar)
        .refreshable { await session.loadNewsFeeds(refresh: true) }
        .task(id: scenePhase) {
            guard scenePhase == .active else { return }
            while !Task.isCancelled {
                await session.loadNewsFeeds()
                do { try await Task.sleep(for: .seconds(300)) }
                catch { return }
            }
        }
        .sheet(item: $draft) { draft in
            GenerateSheet(draft: draft, newsroom: session.newsroom) { job in
                link = ""
                // 普通版提交后直接进「正在生成」页（设计图《生成过程》第 2 屏）。
                session.submitted(job, openProgress: session.isCreator)
            }
        }
        .navigationDestination(item: $previewItem) { item in
            ArticlePreviewView(url: item.url, fallbackTitle: item.title)
        }
        .navigationDestination(item: $createdJob) { job in
            JobDetailView(jobID: job.id, initial: job)
        }
        .navigationDestination(item: $editorTool) { EditorToolPage(tool: $0, backTitle: session.isCreator ? "首页" : "新闻") }
        // 粘贴链接的「下一步」：和点一条新闻进的是同一个文章预览页，在那里选快讯 / 深度。
        .navigationDestination(item: $pastedLink) { pasted in
            ArticlePreviewView(url: pasted.url, fallbackTitle: "")
        }
        .sheet(isPresented: $showAllTools, onDismiss: openPendingTool) {
            AllToolsSheet(tools: homeTools) { tool in
                pendingTool = tool
                showAllTools = false
            }
        }
        .navigationDestination(isPresented: $showBrain) { NewsBrainView() }
        .onChange(of: session.sidebarRequest, initial: true) { _, request in
            guard let request else { return }
            session.sidebarRequest = nil
            if request == "brain" {
                editorTool = nil
                showBrain = true
            } else if let tool = EditorTool(rawValue: request) {
                showBrain = false
                editorTool = tool
            }
        }
    }

    // MARK: 米卡快剪普通版首页（设计图《米卡快剪-登录和首页》第 2、3 屏）

    /// 视频次数用完时，链接卡片和做视频的工具变灰。
    private var creatorVideoUsedUp: Bool { creatorQuota.map { $0.video.left == 0 } ?? false }

    /// 紫色大卡片：「一条链接，一键成片」+ 白色输入框；贴好链接点「成片」直接进「一键成片」设置页。
    private var creatorLinkCard: some View {
        let url = CreatorLinks.articleURL(in: link)
        let usedUp = creatorVideoUsedUp
        let invalid = url == nil && !link.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        return VStack(alignment: .leading, spacing: 12) {
            Text("一条链接，一键成片")
                .font(NewsFonts.system(size: 17, weight: .heavy))
                .foregroundStyle(.white)
            HStack(spacing: 8) {
                Image(systemName: "link").foregroundStyle(Theme.inkMuted)
                TextField("粘贴文章链接", text: $link)
                    .accessibilityLabel("文章链接")
                    .keyboardType(.URL)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .submitLabel(.go)
                    .onSubmit { if let url, !usedUp { draft = GenerationDraft(url: url, title: nil) } }
                if usedUp {
                    Text("已用完").font(NewsFonts.subheadline.weight(.bold)).foregroundStyle(Theme.brand)
                } else if link.isEmpty {
                    Button {
                        if let pasted = UIPasteboard.general.string {
                            link = pasted.trimmingCharacters(in: .whitespacesAndNewlines)
                        }
                    } label: {
                        Text("粘贴").font(NewsFonts.subheadline.weight(.bold)).foregroundStyle(Theme.brand)
                            .padding(.horizontal, 6).frame(height: 40)
                    }
                    .buttonStyle(.plain)
                } else {
                    Button { link = "" } label: {
                        Image(systemName: "xmark.circle.fill").foregroundStyle(Theme.lineStrong)
                    }
                    .accessibilityLabel("清空链接")
                    if let url {
                        Button { draft = GenerationDraft(url: url, title: nil) } label: {
                            Text("成片").font(NewsFonts.subheadline.weight(.heavy)).foregroundStyle(Theme.brand)
                                .padding(.horizontal, 6).frame(height: 40)
                        }
                        .buttonStyle(.plain)
                    }
                }
            }
            .padding(.leading, 12)
            .padding(.trailing, 8)
            .frame(height: 50)
            .background(Color.white, in: RoundedRectangle(cornerRadius: 12))
            .environment(\.colorScheme, .light)
            if invalid {
                Text("请粘贴 http 或 https 开头的文章链接。")
                    .font(NewsFonts.caption)
                    .foregroundStyle(.white.opacity(0.88))
            }
        }
        .padding(16)
        .background(LinearGradient(colors: [Color(light: 0x372084, dark: 0x372084), Color(light: 0x5B44A8, dark: 0x5B44A8)],
                                   startPoint: .topLeading, endPoint: .bottomTrailing),
                    in: RoundedRectangle(cornerRadius: 18))
        .opacity(usedUp ? 0.5 : 1)
        .disabled(usedUp)
    }

    /// 「1 条正在生成 · 做好在记录里看」：点「查看」去记录。生成中时每 15 秒刷新一次。
    private var creatorWorkingRow: some View {
        let running = session.cachedJobs.filter(\.isProcessing).count
        return Group {
            if running > 0 {
                Button { session.showHistory() } label: {
                    HStack(spacing: 8) {
                        Circle().fill(Color(light: 0x1F8A5F, dark: 0x2FA877)).frame(width: 8, height: 8)
                        (Text("\(running) 条正在生成").bold() + Text(" · 做好在记录里看"))
                            .font(NewsFonts.footnote)
                            .foregroundStyle(Theme.ink)
                        Spacer(minLength: 8)
                        Text("查看").font(NewsFonts.footnote.weight(.bold)).foregroundStyle(Theme.brand)
                    }
                    .padding(.horizontal, 16)
                    .frame(minHeight: 52)
                    .background(Theme.card, in: RoundedRectangle(cornerRadius: 18))
                    .overlay(RoundedRectangle(cornerRadius: 18).strokeBorder(Theme.cardLine, lineWidth: 1.5))
                }
                .buttonStyle(.plain)
            }
        }
        .task(id: session.lastSubmittedJob?.id) {
            while !Task.isCancelled {
                await session.refreshHistory()
                guard session.cachedJobs.contains(where: \.isProcessing) else { return }
                try? await Task.sleep(for: .seconds(15))
            }
        }
    }

    // MARK: Header and link card

    private var header: some View {
        HStack(spacing: 12) {
            if session.isCreator { MikaLogo(size: 40) } else { BrandLogo(size: 40, newsroom: session.newsroom) }
            Text(session.isCreator ? "米卡快剪" : session.brand)
                .font(NewsFonts.system(size: 20, weight: .bold))
                .foregroundStyle(Theme.ink)
                .lineLimit(1)
                .minimumScaleFactor(0.75)
            Spacer(minLength: 4)
            if session.isCreator && !sidebarLayout {
                Button { session.selectedTab = "account" } label: {
                    Image(systemName: "person")
                        .font(.system(size: 21, weight: .semibold))
                        .foregroundStyle(Theme.ink)
                        .frame(width: 44, height: 44)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("我的")
            } else if session.eventsEnabled && !sidebarLayout {
                Button {
                    showBrain = true
                } label: {
                    HStack(spacing: 7) {
                        BrainPulseIcon(color: Theme.surface)
                        Text("新闻大脑")
                    }
                        .font(NewsFonts.system(size: 14, weight: .bold))
                        .lineLimit(1)
                        .foregroundStyle(Theme.surface)
                        .padding(.horizontal, 12)
                        .frame(minHeight: 40)
                        .background(Theme.brandDeep, in: RoundedRectangle(cornerRadius: 11))
                        .padding(.vertical, 2)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            } else if session.newsroom != .thailand {
                Text(Date.now, format: .dateTime.month().day().weekday(.wide).locale(Locale(identifier: "zh_CN")))
                    .font(NewsFonts.caption.weight(.medium))
                    .foregroundStyle(Theme.inkMuted)
            }
        }
    }

    /// 首页能用的全部工具，按固定顺序。「手工剪辑」就是原来底部栏的「上传」。
    private var homeTools: [HomeTool] {
        if session.isCreator {
            // 普通版顺序照设计图：手工剪辑、一键剪辑、下载素材 / 提取口播、改写风格。
            var tools: [HomeTool] = []
            if session.supports(.upload) { tools.append(.manual) }
            if session.options?.downloadTools == true, session.options?.editorTools == true { tools.append(.oneclick) }
            if session.options?.downloadTools == true { tools.append(.download) }
            if session.options?.editorTools == true { tools += [.script, .restyle] }
            return tools
        }
        var tools: [HomeTool] = []
        if session.supports(.upload) && (sidebarLayout || session.options?.worksBoard == true || session.isCreator) { tools.append(.manual) }
        if session.options?.downloadTools == true { tools.append(.download) }
        if session.options?.downloadTools == true, session.options?.editorTools == true { tools.append(.oneclick) }
        if session.eventDiscoveryEnabled { tools.append(.discover) }
        if session.options?.editorTools == true { tools += [.script, .restyle] }
        return tools
    }

    private func open(_ tool: HomeTool) {
        switch tool {
        case .all: showAllTools = true
        case .manual: session.selectedTab = "upload"
        default: if let editor = tool.editor { editorTool = editor }
        }
    }

    private func openPendingTool() {
        guard let tool = pendingTool else { return }
        pendingTool = nil
        if homeTools.contains(tool) { open(tool) }
    }

    @ViewBuilder
    private var toolRow: some View {
        let tools = homeTools
        if sidebarLayout {
            ViewThatFits(in: .horizontal) {
                toolStrip(tools, minimumWidth: 80)
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 80), spacing: 4)], spacing: 10) {
                    ForEach(tools) { tool in toolButton(tool) }
                }
                .padding(.vertical, 6)
            }
        } else if session.isCreator {
            // 普通版首页没有新闻，工具铺开成三列大图标。
            LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 8), count: 3), spacing: 18) {
                ForEach(tools) { tool in toolButton(tool) }
            }
            .padding(.vertical, 6)
        } else if tools.count > 4 {
            ViewThatFits(in: .horizontal) {
                toolStrip(tools, minimumWidth: 80)
                toolStrip(Array(tools.prefix(3)) + [.all])
            }
        } else {
            toolStrip(tools)
        }
    }

    private func toolStrip(_ tools: [HomeTool], minimumWidth: CGFloat = 0) -> some View {
        HStack(alignment: .top, spacing: 4) {
            ForEach(tools) { tool in toolButton(tool).frame(minWidth: minimumWidth) }
        }
        .padding(.vertical, 6)
    }

    private func toolButton(_ tool: HomeTool) -> some View {
        // 普通版视频次数用完：要扣视频次数的工具（手工剪辑、一键剪辑）变灰，其他工具照常用。
        let blocked = session.isCreator && creatorVideoUsedUp && (tool == .manual || tool == .oneclick)
        return Button { open(tool) } label: {
            VStack(spacing: 6) {
                HomeToolIcon(tool: tool, size: 56)
                Text(tool.title)
                    .font(NewsFonts.system(size: 13, weight: .semibold))
                    .foregroundStyle(Theme.ink)
                    .lineLimit(1)
                    .minimumScaleFactor(0.8)
            }
            .frame(maxWidth: .infinity)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(tool.title)
        .opacity(blocked ? 0.4 : 1)
        .disabled(blocked)
    }

    /// 只有一行输入框。粘贴了能用的链接，「下一步」才出现；不在首页放「做快讯 / 做深度」。
    private var linkCard: some View {
        // 普通版接受任何文章链接；员工版只认本站和公众号。
        let url = session.isCreator ? CreatorLinks.articleURL(in: link) : session.newsroom.homepageArticleURL(in: link)
        let invalid = url == nil && !link.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        return VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                Image(systemName: "link").foregroundStyle(Theme.inkMuted)
                TextField(session.isCreator ? "粘贴文章链接，一键成片" : "粘贴\(session.brand)或公众号链接", text: $link)
                    .accessibilityLabel("新闻或公众号链接")
                    .keyboardType(.URL)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .submitLabel(.go)
                    .onSubmit { if let url { pastedLink = PastedLink(url: url) } }
                if link.isEmpty {
                    Button {
                        if let pasted = UIPasteboard.general.string {
                            link = pasted.trimmingCharacters(in: .whitespacesAndNewlines)
                        }
                    } label: {
                        Text("粘贴").font(NewsFonts.subheadline.weight(.semibold))
                            .foregroundStyle(Theme.brand)
                            .padding(.horizontal, 10)
                            .frame(height: 36)
                    }
                    .buttonStyle(.plain)
                } else {
                    Button {
                        link = ""
                    } label: {
                        Image(systemName: "xmark.circle.fill").foregroundStyle(Theme.lineStrong)
                    }
                    .accessibilityLabel("清空链接")
                    if let url {
                        Button { pastedLink = PastedLink(url: url) } label: {
                            Text("下一步").font(NewsFonts.subheadline.weight(.bold))
                                .foregroundStyle(Theme.onBrand)
                                .padding(.horizontal, 12)
                                .frame(height: 36)
                                .background(Theme.brand, in: RoundedRectangle(cornerRadius: 9))
                        }
                        .buttonStyle(.plain)
                    }
                }
            }
            .padding(.leading, 12)
            .padding(.trailing, 6)
            .frame(height: 48)
            .background(Theme.sunken, in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).stroke(url == nil ? Theme.line : Theme.brand, lineWidth: url == nil ? 1 : 1.5))
            if invalid {
                Text(session.isCreator ? "请粘贴 http 或 https 开头的文章链接。" : "请粘贴\(session.brand)或微信公众号的文章链接。")
                    .font(NewsFonts.caption)
                    .foregroundStyle(Theme.cautionInk)
            }
        }
    }

    // MARK: News

    private var tabs: [UnderlineTabs.Item] {
        homeSections.map { section in
            UnderlineTabs.Item(id: section.id, name: section.name, dot: false)
        }
    }

    private var periodFilter: some View {
        HStack(spacing: 8) {
            ForEach(HomeNewsPeriod.allCases, id: \.self) { option in
                let selected = period == option
                Button {
                    period = option
                } label: {
                    Text(option.title)
                        .font(NewsFonts.subheadline.weight(selected ? .semibold : .medium))
                        .padding(.horizontal, 12)
                        .frame(minHeight: 32)
                        .foregroundStyle(selected ? Theme.brandDeep : Theme.inkMuted)
                        .background(selected ? Theme.brandSoft : Theme.sunken, in: Capsule())
                        // 看起来小一号，点按范围仍是 44。
                        .frame(minHeight: 44)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityAddTraits(selected ? .isSelected : [])
            }
        }
    }

    private var newsSection: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .firstTextBaseline) {
                Text("热门新闻").sectionTitle()
                Spacer()
                if let fetched = feeds?.fetchedAt, !fetched.isEmpty {
                    Text("\(Format.time(fetched)) 更新").font(NewsFonts.caption.weight(.medium)).foregroundStyle(Theme.inkMuted)
                }
            }
            if feeds != nil {
                UnderlineTabs(items: tabs, selection: $sectionID)
                periodFilter
            }
            if let error = session.newsFeedError {
                HStack {
                    Label(error, systemImage: "exclamationmark.triangle")
                        .font(NewsFonts.subheadline)
                        .foregroundStyle(Theme.cautionInk)
                    Spacer()
                    Button("重试") { Task { await session.loadNewsFeeds(refresh: feeds != nil) } }
                        .buttonStyle(.bordered)
                        .tint(Theme.brand)
                        .fixedSize()
                }
            } else if feeds == nil {
                HStack { Spacer(); ProgressView("正在加载新闻…"); Spacer() }.padding(.vertical, 28)
            }
            if let section = currentSection {
                TimelineView(.periodic(from: .now, by: 60)) { context in
                    let recent = section.published(in: period, through: context.date)
                    if recent.id == "deep" {
                        deepSection(recent)
                    } else {
                        rankedSection(recent)
                    }
                }
            }
        }
        .onChange(of: tabs.map(\.id), initial: true) { _, ids in
            guard let first = ids.first, !ids.contains(sectionID) else { return }
            sectionID = first
        }
    }

    private var emptyPeriod: some View {
        Text("最近\(period.title)暂无新闻")
            .foregroundStyle(Theme.inkMuted)
            .padding(.vertical, 12)
    }

    @ViewBuilder
    private func rankedSection(_ section: FeedSection) -> some View {
        if !section.error.isEmpty {
            Text(section.error).font(NewsFonts.footnote).foregroundStyle(Theme.cautionInk)
        } else if section.items.isEmpty {
            emptyPeriod
        }
        let topHeat = section.items.compactMap(\.mediaCount).max() ?? 0
        VStack(spacing: 0) {
            ForEach(Array(section.items.enumerated()), id: \.element.id) { index, item in
                Button {
                    previewItem = item
                } label: {
                    RankedRow(rank: index + 1, item: item, topHeat: topHeat)
                }
                .buttonStyle(.plain)
                .contextMenu { menu(for: item) }
                if index < section.items.count - 1 {
                    Rectangle().fill(Theme.line).frame(height: 1)
                }
            }
        }
    }

    @ViewBuilder
    private func deepSection(_ section: FeedSection) -> some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: "sparkles").foregroundStyle(Theme.accentInk)
            Text("适合做深度的新闻：事情还在发展、多家本地媒体在报、找得到现场画面。")
                .font(NewsFonts.footnote)
                .foregroundStyle(Theme.ink)
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.panel, in: RoundedRectangle(cornerRadius: 6))

        if !section.error.isEmpty {
            Text(section.error).font(NewsFonts.footnote).foregroundStyle(Theme.inkMuted).padding(.vertical, 6)
        } else if section.items.isEmpty {
            emptyPeriod
        }
        // One column on phones, two on a wide screen (iPhone Duo opened, iPad).
        LazyVGrid(columns: [GridItem(.adaptive(minimum: 280), spacing: 12, alignment: .top)], spacing: 12) {
            ForEach(section.items) { item in
                DeepTopicCard(
                    item: item,
                    onPreview: { previewItem = item },
                    onDeep: { draft = GenerationDraft(url: item.url, title: item.title, deep: true) }
                )
            }
        }
    }

    @ViewBuilder
    private func menu(for item: FeedItem) -> some View {
        if session.supports(.quick) {
            Button {
                draft = GenerationDraft(url: item.url, title: item.title, deep: false)
            } label: { Label("做快讯", systemImage: "bolt") }
        }
        if session.supports(.deep) {
            Button {
                draft = GenerationDraft(url: item.url, title: item.title, deep: true)
            } label: { Label("做深度解析", systemImage: "magnifyingglass") }
        }
        Button {
            if let url = URL(string: item.url) { openURL(url) }
        } label: { Label("打开原网页", systemImage: "safari") }
        Button {
            UIPasteboard.general.string = item.url
        } label: { Label("复制链接", systemImage: "doc.on.doc") }
    }

}

/// A news story in a ranked list: big rank number, title, source and time.
struct RankedRow: View {
    let rank: Int
    let item: FeedItem
    var topHeat: Int = 0

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            VStack(spacing: 2) {
                Text("\(rank)")
                    .font(NewsFonts.system(size: 26, weight: .heavy, design: .rounded).monospacedDigit())
                    .foregroundStyle(rank <= 3 ? Theme.brand : Theme.lineStrong)
                RankMove(move: item.move, by: item.moveBy ?? 0)
            }
            .frame(width: 32)
            VStack(alignment: .leading, spacing: 5) {
                Text(item.title)
                    .font(NewsFonts.body.weight(.semibold))
                    .foregroundStyle(Theme.ink)
                    .multilineTextAlignment(.leading)
                EditedByBadge(tails: item.editedByTails, editing: item.editingByTails)
                if !item.reason.isEmpty {
                    Text([item.topic, item.reason].filter { !$0.isEmpty }.joined(separator: " · "))
                        .font(NewsFonts.caption)
                        .foregroundStyle(Theme.brand)
                        .lineLimit(2)
                }
                HStack(spacing: 8) {
                    if let heat = item.mediaCount, heat > 0, topHeat > 0 {
                        HeatBar(value: heat, top: topHeat)
                        Text("\(heat)家媒体")
                            .font(NewsFonts.caption.weight(.medium))
                            .foregroundStyle(Theme.inkMuted)
                    }
                    Text([item.mediaCount.map { $0 > 0 } == true ? "" : item.displayMedia,
                          Format.relative(item.date)].filter { !$0.isEmpty }.joined(separator: " · "))
                        .font(NewsFonts.caption.weight(.medium))
                        .foregroundStyle(Theme.inkMuted)
                        .lineLimit(1)
                }
            }
            Spacer(minLength: 0)
            Image(systemName: "chevron.right")
                .font(NewsFonts.footnote.weight(.semibold))
                .foregroundStyle(Theme.lineStrong)
                .padding(.top, 6)
        }
        .padding(.vertical, 14)
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
        .accessibilityValue(RankMove.spoken(move: item.move, by: item.moveBy ?? 0))
    }
}

/// Up/down marker next to a rank. Red for rising, green for falling (Chinese market convention).
struct RankMove: View {
    let move: String?
    let by: Int

    static func spoken(move: String?, by: Int) -> String {
        switch move {
        case "up": return "较上一轮上升\(by)名"
        case "down": return "较上一轮下降\(by)名"
        case "new": return "新上榜"
        default: return ""
        }
    }

    var body: some View {
        switch move {
        case "up":
            Label("\(by)", systemImage: "arrowtriangle.up.fill")
                .labelStyle(.compactIcon)
                .foregroundStyle(Theme.rise)
        case "down":
            Label("\(by)", systemImage: "arrowtriangle.down.fill")
                .labelStyle(.compactIcon)
                .foregroundStyle(Theme.fall)
        case "new":
            Text("新")
                .font(NewsFonts.system(size: 10, weight: .heavy))
                .foregroundStyle(Theme.cautionInk)
                .padding(.horizontal, 4)
                .background(Theme.cautionSoft, in: RoundedRectangle(cornerRadius: 4))
        case "same":
            Text("–").font(NewsFonts.caption.weight(.bold)).foregroundStyle(Theme.lineStrong)
        default:
            EmptyView()
        }
    }
}

/// Small horizontal icon + number, for the rank marker.
struct CompactIconLabelStyle: LabelStyle {
    func makeBody(configuration: Configuration) -> some View {
        HStack(spacing: 1) {
            configuration.icon.font(NewsFonts.system(size: 8))
            configuration.title.font(NewsFonts.system(size: 11, weight: .bold).monospacedDigit())
        }
    }
}

extension LabelStyle where Self == CompactIconLabelStyle {
    static var compactIcon: CompactIconLabelStyle { CompactIconLabelStyle() }
}

/// Heat = how many outlets carry it, relative to the top story in the same list.
struct HeatBar: View {
    let value: Int
    let top: Int

    var body: some View {
        Capsule()
            .fill(Theme.brandSoft)
            .frame(width: 40, height: 4)
            .overlay(alignment: .leading) {
                Capsule()
                    .fill(Theme.brand)
                    .frame(width: 40 * min(1, CGFloat(value) / CGFloat(max(top, 1))), height: 4)
            }
            .accessibilityHidden(true)
    }
}

/// An AI pick for a deep video, with the reason it suits one.
struct DeepTopicCard: View {
    let item: FeedItem
    let onPreview: () -> Void
    let onDeep: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                if !item.topic.isEmpty {
                    Text(item.topic).font(NewsFonts.caption.weight(.bold)).foregroundStyle(Theme.brand)
                }
                Text([item.displayMedia, Format.relative(item.date)].filter { !$0.isEmpty }.joined(separator: " · "))
                    .font(NewsFonts.caption.weight(.medium))
                    .foregroundStyle(Theme.inkMuted)
                    .lineLimit(1)
            }
            Text(item.title).font(NewsFonts.title3.weight(.bold)).foregroundStyle(Theme.ink)
            EditedByBadge(tails: item.editedByTails, editing: item.editingByTails)
            if !item.reason.isEmpty {
                Text("为什么适合深度：" + item.reason)
                    .font(NewsFonts.footnote)
                    .lineSpacing(2)
                    .foregroundStyle(Theme.brandDeep)
                    .padding(.horizontal, 12)
                    .padding(.vertical, 10)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(Theme.brandSoft, in: RoundedRectangle(cornerRadius: 6))
            }
            if let tags = item.tags, !tags.isEmpty {
                FlowLayout(spacing: 6) {
                    ForEach(tags, id: \.self) { tag in
                        Tag(text: tag, kind: tag.contains("视频") || tag.contains("现场") ? .accent : .neutral)
                    }
                }
            }
            HStack(spacing: 8) {
                Button("预览", action: onPreview)
                    .buttonStyle(OutlineButtonStyle(height: 44))
                    .frame(maxWidth: 110)
                Button(action: onDeep) {
                    Label("做深度解析", systemImage: "magnifyingglass")
                }
                .buttonStyle(PrimaryButtonStyle(height: 44))
            }
            .padding(.top, 2)
        }
        .card(radius: 8)
    }
}

/// Lays children out left to right, wrapping onto new lines.
struct FlowLayout: Layout {
    var spacing: CGFloat = 6

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let width = proposal.width ?? .infinity
        var x: CGFloat = 0, y: CGFloat = 0, line: CGFloat = 0, widest: CGFloat = 0
        for view in subviews {
            let size = view.sizeThatFits(.unspecified)
            if x > 0 && x + size.width > width {
                y += line + spacing
                x = 0
                line = 0
            }
            x += size.width + spacing
            line = max(line, size.height)
            widest = max(widest, x - spacing)
        }
        return CGSize(width: min(widest, width), height: y + line)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        var x = bounds.minX, y = bounds.minY, line: CGFloat = 0
        for view in subviews {
            let size = view.sizeThatFits(.unspecified)
            if x > bounds.minX && x + size.width > bounds.maxX {
                y += line + spacing
                x = bounds.minX
                line = 0
            }
            view.place(at: CGPoint(x: x, y: y), proposal: ProposedViewSize(size))
            x += size.width + spacing
            line = max(line, size.height)
        }
    }
}

// MARK: - Generation settings

/// Quick or deep, then voice and music, then start.
struct GenerateSheet: View {
    let draft: GenerationDraft
    let onCreated: (Job) -> Void

    @EnvironmentObject private var session: AppSession
    @Environment(\.dismiss) private var dismiss
    @AppStorage private var voice: String
    @AppStorage private var music: String
    @AppStorage private var duration: Int
    @AppStorage private var bgmVolume: Int
    @State private var deep: Bool
    /// 1分钟看懂。和 deep 不同时为真；两个都为假就是快讯。
    @State private var brief: Bool
    /// 1分钟看懂里要讲清的那个东西（选填）。
    @State private var briefTerm = ""
    /// 快讯是否带标签。
    @State private var titleTagOverride: Bool?
    private var titleTag: Bool { titleTagOverride ?? article?.quickTitleTagDefault ?? false }
    @State private var briefDuration: Int?
    @State private var deepDuration: Int?
    @State private var sourceVolume: Int?
    @State private var options: Options?
    @State private var scriptStyle: String?
    /// 口播方式；nil 表示没改过，由服务器按文案风格取默认。
    @State private var voiceDelivery: String?
    @State private var voiceRate: Double?
    @State private var busy = false
    @State private var error: String?
    @State private var processingNotice: ProcessingNotice?
    @State private var focus = ""
    @State private var referenceURL = ""
    @State private var referencePick: PhotosPickerItem?
    @State private var referenceMovie: LocalMaterial?
    @State private var articleVideo: ArticleVideoAttachment?
    @State private var referenceUploadID: String?
    @State private var importingReference = false
    @State private var uploadProgress: Double?
    @State private var submittingStatus = ""
    @State private var article: ArticlePreview?
    @State private var articleError: String?
    @State private var picturePaths: [String]
    @State private var knownPictures: Set<String>
    @State private var picturesEdited: Bool
    @State private var picturePickerPresented = false
    @State private var pickedPictures: [PhotosPickerItem] = []
    @State private var pictureUpload: Task<Void, Never>?
    @State private var pictureUploadError: String?
    @State private var useStoryBackground = true

    init(draft: GenerationDraft, newsroom: Newsroom, onCreated: @escaping (Job) -> Void) {
        _voice = AppStorage(wrappedValue: "", newsroom.preferenceKey("voice"))
        _music = AppStorage(wrappedValue: "", newsroom.preferenceKey("music"))
        _duration = AppStorage(wrappedValue: 0, newsroom.preferenceKey("duration"))
        _bgmVolume = AppStorage(wrappedValue: -1, newsroom.preferenceKey("bgm"))
        self.draft = draft
        self.onCreated = onCreated
        _deep = State(initialValue: draft.deep && !draft.brief)
        _brief = State(initialValue: draft.brief)
        _articleVideo = State(initialValue: draft.articleVideo)
        _picturePaths = State(initialValue: draft.pictures ?? [])
        _knownPictures = State(initialValue: Set(draft.pictures ?? []).union(draft.excludedPictures))
        _picturesEdited = State(initialValue: draft.pictures != nil)
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 24) {
                    if session.isCreator {
                        creatorArticleCard
                    } else {
                    VStack(alignment: .leading, spacing: 6) {
                        Text("\(session.brand)模板 · \(host)").font(NewsFonts.caption.weight(.medium)).foregroundStyle(Theme.inkMuted).lineLimit(1)
                        Text(draft.title ?? draft.url)
                            .font(NewsFonts.title3.weight(.bold))
                            .foregroundStyle(Theme.ink)
                            .lineLimit(4)
                    }
                    }
                    modePicker.disabled(busy || importingReference || pictureUpload != nil)
                    if isQuick && (options?.quickVideoUpload == true || articleVideo != nil) {
                        VStack(alignment: .leading, spacing: 8) {
                            Text(articleVideo == nil ? "上传视频（选填）" : "这篇文章的视频素材")
                                .font(NewsFonts.body.weight(.semibold)).foregroundStyle(Theme.ink)
                            videoPicker
                            Text("选了就用这段视频做画面，口播仍按新闻原文生成。")
                                .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                        }
                    }
                    if !isQuick && articleVideo != nil && (!deep || options?.deepGuidance != true) {
                        VStack(alignment: .leading, spacing: 8) {
                            Text("这篇文章的参考视频").font(NewsFonts.body.weight(.semibold)).foregroundStyle(Theme.ink)
                            attachedVideo
                            Text("核对为同一事件后采用。")
                                .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                        }
                    }
                    if let background = draft.storyBackground, !background.isEmpty {
                        // 从「来龙去脉」进来：明说带了什么，编辑可以不带。
                        VStack(alignment: .leading, spacing: 6) {
                            Toggle(isOn: $useStoryBackground) {
                                Text("带入事件正文（\(background.count) 字）")
                                    .font(NewsFonts.body.weight(.semibold)).foregroundStyle(Theme.ink)
                            }
                            .tint(Theme.brand)
                            Text(useStoryBackground
                                 ? "口播会用它交代前因后果，自然写进句子里。" + (picturesEdited ? "已带入你选好的 \(picturePaths.count) 张图。" : "")
                                 : "只按这篇原文生成。")
                                .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                        }
                        .padding(14)
                        .background(Theme.brandSoft, in: RoundedRectangle(cornerRadius: 8))
                        .disabled(busy)
                    }
                    articleAndPictures
                    if let options {
                        if deep && options.deepGuidance == true { guidance }
                        if brief { briefSettings }
                        if isQuick && options.quickTitleTag == true && !session.isCreator { titleTagToggle }
                        if let styles = options.scriptStyles, !styles.isEmpty {
                            ScriptStylePicker(styles: styles, selection: $scriptStyle).disabled(busy)
                        }
                        settings(options)
                    } else if error == nil {
                        HStack { Spacer(); ProgressView(); Spacer() }.padding(.vertical, 20)
                    }
                    if let error {
                        Text(error).font(NewsFonts.footnote).foregroundStyle(Theme.cautionInk)
                    }
                }
                .padding(20)
                .readableWidth(600)
            }
            .background(session.isCreator ? Theme.groupedPage : Theme.surface)
            .safeAreaInset(edge: .bottom) {
                VStack(spacing: 8) {
                if let uploadProgress {
                    ProgressView(value: uploadProgress).accessibilityLabel("视频上传进度")
                }
                Button {
                    Task { await submit() }
                } label: {
                    HStack(spacing: 8) {
                        if busy { ProgressView().tint(Theme.onBrand) }
                        if session.isCreator && !busy {
                            // 设计图：「开始生成」下面一行小字说明扣次数。
                            VStack(spacing: 1) {
                                Text("开始生成")
                                Text("用掉今天 1 条视频 · 失败不扣").font(NewsFonts.caption2).opacity(0.85)
                            }
                        } else {
                            Text(busy ? submittingStatus : "开始生成" + CreatorWording.kind(deep ? "深度解析" : brief ? "1分钟看懂" : "快讯"))
                        }
                    }
                }
                .buttonStyle(PrimaryButtonStyle())
                .disabled(busy || importingReference || pictureUpload != nil || options == nil || article == nil
                          || pictureError != nil || !session.supports(isQuick ? .quick : .deep)
                          || (brief && briefTerm.count > 40))
                if session.isCreator {
                    Text("改口播重做不另扣")
                        .multilineTextAlignment(.center)
                        .font(NewsFonts.caption)
                        .foregroundStyle(Theme.inkMuted)
                        .frame(maxWidth: .infinity)
                }
                }
                .readableWidth(560)
                .padding(.horizontal, 20)
                .padding(.vertical, 12)
                .background(Theme.surface)
            }
            .navigationTitle(session.isCreator ? "一键成片" : "生成设置")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("取消") { dismiss() }.disabled(busy) }
            }
            .task { await load() }
            .task { await loadArticle() }
        }
        .interactiveDismissDisabled(busy)
        .onChange(of: referencePick) { _, item in
            if let item { Task { await loadReference(item) } }
        }
        .photosPicker(isPresented: $picturePickerPresented, selection: $pickedPictures,
                      maxSelectionCount: max(1, freePictureSlots), matching: .images)
        .onChange(of: pickedPictures) { _, items in
            guard !items.isEmpty, pictureUpload == nil else { return }
            pickedPictures = []
            pictureUpload = Task { await uploadPictures(items) }
        }
        .onDisappear {
            pictureUpload?.cancel()
            if !busy, let referenceMovie { LocalStorage.delete([referenceMovie.fileURL]) }
        }
        .sheet(item: $processingNotice) { notice in
            ProcessingConsentView(notice: notice) {
                Task { await submit() }
            }
        }
    }

    private var host: String {
        (URL(string: draft.url)?.host ?? draft.url).replacingOccurrences(of: "www.", with: "")
    }

    private var originalPictures: [String] { picturePaths.filter { $0.hasPrefix("/article/images/") } }
    private var referencePictures: [String] { picturePaths.filter { $0.hasPrefix("/tuwen/files/") } }
    private var freePictureSlots: Int { max(0, 8 - referencePictures.count) }
    private var usesQuickVideo: Bool {
        isQuick && (articleVideo != nil || (options?.quickVideoUpload == true && referenceMovie != nil))
    }
    private var isQuick: Bool { !deep && !brief }

    private var pictureError: String? {
        if usesQuickVideo { return nil }
        guard let article else { return nil }
        if referencePictures.count > 8 { return "剪辑最多可用 8 张候选图，请移除多出的图。" }
        let siteMinimum = article.minimumArticleImages ?? (session.newsroom == .malaysia ? 2 : 0)
        let minimum = picturesEdited ? max(2, siteMinimum) : siteMinimum
        if originalPictures.count + referencePictures.count < minimum {
            let action = options?.articlePictureUpload == true ? "请上传图片或用一键找图补足。" : "可以用一键找图补足。"
            return "剪辑至少需要 \(minimum) 张图片。\(action)"
        }
        return nil
    }

    /// 普通版「一键成片」顶部：读到的文章（标题、配图张数）。
    private var creatorArticleCard: some View {
        HStack(spacing: 12) {
            Image(systemName: "doc.text.image")
                .font(.system(size: 24, weight: .semibold))
                .foregroundStyle(Theme.brand)
                .frame(width: 56, height: 56)
                .background(Theme.brandSoft, in: RoundedRectangle(cornerRadius: 10))
            VStack(alignment: .leading, spacing: 4) {
                Text(article?.title ?? draft.title ?? draft.url)
                    .font(NewsFonts.subheadline.weight(.bold))
                    .foregroundStyle(Theme.ink)
                    .lineLimit(2)
                Text(article == nil ? (articleError == nil ? "正在读取文章…" : "文章没读到") : "已读取文章 · \(picturePaths.count) 张配图")
                    .font(NewsFonts.caption)
                    .foregroundStyle(Theme.inkMuted)
            }
            Spacer(minLength: 0)
        }
        .whiteCard(padding: 12)
    }

    @ViewBuilder
    private var articleAndPictures: some View {
        if let article {
            DisclosureGroup(session.isCreator ? "查看文章正文" : "查看新闻正文") {
                VStack(alignment: .leading, spacing: 10) {
                    ForEach(Array(article.paragraphs.enumerated()), id: \.offset) { _, paragraph in
                        Text(paragraph).font(NewsFonts.body).textSelection(.enabled)
                    }
                }.padding(.top, 8)
            }
            if !usesQuickVideo {
                EditableNewsPictures(url: article.url, title: article.title, paths: picturePaths,
                                     knownPaths: knownPictures, records: session.tuwen,
                                     uploadPictures: options?.articlePictureUpload == true ? { picturePickerPresented = true } : nil,
                                     canUploadPictures: freePictureSlots > 0) { path in
                    picturesEdited = true
                    picturePaths.removeAll { $0 == path }
                } onAppend: { paths in
                    picturesEdited = true
                    knownPictures.formUnion(paths)
                    picturePaths.append(contentsOf: paths)
                } onRestore: { path in
                    picturesEdited = true
                    picturePaths.append(path)
                }
                .disabled(busy || pictureUpload != nil)
                if pictureUpload != nil {
                    ProgressView("正在上传图片…").font(NewsFonts.footnote)
                }
                if let pictureUploadError {
                    Text(pictureUploadError).font(NewsFonts.footnote).foregroundStyle(Theme.cautionInk)
                }
            }
            if let pictureError {
                Text(pictureError).font(NewsFonts.footnote).foregroundStyle(Theme.cautionInk)
            }
        } else if let articleError {
            VStack(alignment: .leading, spacing: 8) {
                Text(articleError).font(NewsFonts.footnote).foregroundStyle(Theme.cautionInk)
                Button(session.isCreator ? "重新读取文章" : "重新读取新闻") { Task { await loadArticle() } }
            }
        } else {
            ProgressView(session.isCreator ? "正在读取文章和配图…" : "正在读取新闻和原图…").font(NewsFonts.footnote)
        }
    }

    private func uploadPictures(_ items: [PhotosPickerItem]) async {
        defer { pictureUpload = nil }
        pictureUploadError = nil
        let scope = session.accountScope
        let api = session.api
        let selected = items.prefix(freePictureSlots)
        var failed = 0
        var lastError = ""
        for item in selected {
            do {
                try Task.checkCancellation()
                guard scope == session.accountScope, session.isLoggedIn, freePictureSlots > 0 else { return }
                let photo = try await MediaPrep.load(item)
                defer { LocalStorage.delete([photo.fileURL]) }
                guard photo.kind == .image else { throw MediaError.unreadable }
                try Task.checkCancellation()
                let request = try api.request("POST", "/tuwen/pictures")
                let result: UploadedArticlePicture = try await Transfer.upload(
                    photo.fileURL, filename: "picture.jpg", mimeType: "image/jpeg", request: request
                ) { _ in }
                try Task.checkCancellation()
                guard scope == session.accountScope, session.isLoggedIn else { return }
                if freePictureSlots == 0 {
                    pictureUploadError = "配图已满 8 张候选图，请移除一张再上传。"
                    return
                }
                if knownPictures.insert(result.path).inserted {
                    picturesEdited = true
                    picturePaths.append(result.path)
                }
            } catch is CancellationError {
                return
            } catch {
                guard scope == session.accountScope, session.isLoggedIn else { return }
                failed += 1
                lastError = session.message(for: error)
            }
        }
        if failed > 0 {
            pictureUploadError = "\(failed) 张图片上传失败。\(lastError)"
        }
    }

    private struct UploadedArticlePicture: Decodable {
        let path: String
    }

    private func loadArticle() async {
        articleError = nil
        let scope = session.accountScope
        do {
            let result: ArticlePreview = try await session.api.get(
                "/article", query: [URLQueryItem(name: "url", value: draft.url)])
            guard scope == session.accountScope, !Task.isCancelled else { return }
            if draft.pictures == nil {
                picturePaths = ArticleShareDraft.unique(result.images)
            }
            knownPictures.formUnion(result.images)
            article = result
        } catch is CancellationError {
        } catch {
            guard scope == session.accountScope, !Task.isCancelled else { return }
            articleError = session.message(for: error)
        }
    }

    private var modePicker: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(session.isCreator ? "做什么样" : "做成哪种视频").font(NewsFonts.body.weight(.semibold)).foregroundStyle(Theme.ink)
            // 普通版片型名字长（30秒短视频 / 一分钟讲清楚），三张卡并排会折行，改成竖排三行。
            let stack = session.isCreator ? AnyLayout(VStackLayout(spacing: 8)) : AnyLayout(HStackLayout(spacing: 10))
            stack {
                if session.supports(.quick) {
                    ModeCard(title: CreatorWording.kind("快讯"), icon: "bolt",
                             detail: session.isCreator ? "一条重点，节奏快" : "按原文改写口播", selected: isQuick, compact: session.isCreator) { deep = false; brief = false }
                }
                if session.supports(.deep), options?.briefVideo == true {
                    ModeCard(title: CreatorWording.kind("1分钟看懂"), icon: "lightbulb",
                             detail: session.isCreator ? "前因后果讲明白" : "60秒以内\n讲清一个名词或手法",
                             selected: brief, compact: session.isCreator) { deep = false; brief = true }
                }
                if session.supports(.deep) {
                    ModeCard(title: CreatorWording.kind("深度解析"), icon: "magnifyingglass", detail: session.isCreator ? "2 分钟以上，分段讲" : "2到3分钟\n自动查背景和经过、配现场视频",
                             selected: deep, compact: session.isCreator) { deep = true; brief = false }
                }
            }
            Text(session.isCreator
                 ? (deep ? "会联网查背景，长度由内容决定。" : brief ? "按四段写：发生了什么、这是什么、怎么回事、为什么要紧。" : "按原文写稿，时长可选，短原文不凑时长。")
                 : deep ? "深度解析会联网查背景，长度由内容决定。"
                 : brief ? "1分钟看懂按四段写：发生了什么、这是什么、怎么回事、为什么要紧。"
                 : "快讯按原文写稿，时长可选，短原文不凑时长。")
                .font(NewsFonts.caption.weight(.medium))
                .foregroundStyle(Theme.inkMuted)
        }
    }

    /// 1分钟看懂可由编辑指定要解释的内容。
    private var briefSettings: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("要讲清的是什么（选填）")
                .font(NewsFonts.body.weight(.semibold)).foregroundStyle(Theme.ink)
            TextField("例如：0字头身份证", text: $briefTerm)
                .accessibilityLabel("要讲清的名词、手法或规定")
                .padding(12)
                .background(Theme.sunken, in: RoundedRectangle(cornerRadius: 6))
            Text(briefTerm.count > 40 ? "最多40字。" : "不填就由系统从报道里找出观众最不懂的那个词。")
                .font(NewsFonts.footnote).foregroundStyle(briefTerm.count > 40 ? Theme.cautionInk : Theme.inkMuted)
            if session.newsroom != .vietnam {
                HStack(alignment: .top, spacing: 12) {
                    Image(systemName: "play.rectangle").font(.title3).foregroundStyle(Theme.brand)
                        .frame(width: 44, height: 44)
                        .background(Theme.brandSoft, in: RoundedRectangle(cornerRadius: 10))
                        .accessibilityHidden(true)
                    VStack(alignment: .leading, spacing: 2) {
                        Text("AI 生成画面 · 1 段 · 10–15 秒")
                            .font(NewsFonts.subheadline.weight(.bold)).foregroundStyle(Theme.ink)
                        Text("每条都有，用在「这是什么」那一段，画面上标「AI 生成示意」。只生成一次。")
                            .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(12)
                .overlay(RoundedRectangle(cornerRadius: 10).stroke(Theme.line))
            }
            Text("封面和画面左上角带黄色的「\(CreatorWording.kind("1分钟看懂"))」标签。")
                .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
        }
        .disabled(busy)
    }

    private var titleTagToggle: some View {
        let tag = session.newsroom == .vietnam ? "越南快讯" : "THAIS快讯"
        return VStack(alignment: .leading, spacing: 4) {
            Toggle(isOn: Binding(get: { titleTag }, set: { titleTagOverride = $0 })) {
                Text("带「\(tag)」标签").font(NewsFonts.body.weight(.semibold)).foregroundStyle(Theme.ink)
            }
            .tint(Theme.brand)
            Text("新闻、政治类的带上；不是新闻的内容请关掉，成片就不加标签。")
                .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
        }
        .disabled(busy)
    }

    private var guidance: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("给\(CreatorWording.kind("深度解析"))一个方向")
                .font(NewsFonts.body.weight(.semibold)).foregroundStyle(Theme.ink)
            Text("选填。想追哪个问题、人物或时间点？系统会按这个方向找来源。")
                .font(NewsFonts.footnote).foregroundStyle(Theme.inkMuted)
            TextField("例如：查这项规定什么时候生效", text: $focus, axis: .vertical)
                .lineLimit(2...4)
                .accessibilityLabel("调查方向或关键词")
                .padding(12)
                .background(Theme.sunken, in: RoundedRectangle(cornerRadius: 6))
            TextField("粘贴公开 YouTube 视频链接", text: $referenceURL)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .keyboardType(.URL)
                .accessibilityLabel("参考视频链接")
                .padding(12)
                .background(Theme.sunken, in: RoundedRectangle(cornerRadius: 6))
            videoPicker
            Text("视频会核对是否为同一事件的现场画面。其他平台的视频可从相册上传。")
                .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
        }
        .disabled(busy)
    }

    private var videoPicker: some View {
        VStack(alignment: .leading, spacing: 6) {
            attachedVideo
            HStack {
                PhotosPicker(selection: $referencePick, matching: .videos) {
                    Label(importingReference ? "正在读取视频…" : referenceMovie == nil && articleVideo == nil ? "从相册选视频" : "从相册更换视频",
                          systemImage: "video.badge.plus")
                }
                .disabled(importingReference || busy)
                if referenceMovie != nil {
                    Spacer()
                    Button("移除") { removeReference() }.disabled(busy)
                }
            }
            .font(NewsFonts.subheadline.weight(.semibold))
            if let referenceMovie {
                Text("已选视频 · \(Int(referenceMovie.duration.rounded())) 秒")
                    .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
            }
        }
    }

    @ViewBuilder private var attachedVideo: some View {
        if let articleVideo {
            HStack(alignment: .top, spacing: 8) {
                VStack(alignment: .leading, spacing: 4) {
                    Link(articleVideo.title, destination: articleVideo.url)
                        .font(NewsFonts.subheadline).lineLimit(2)
                    Text(articleVideo.source).font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                }
                Spacer()
                Button("移除视频") { removeReference() }
                    .font(NewsFonts.caption).disabled(busy || importingReference)
            }
        }
    }

    private func removeReference() {
        if let referenceMovie { LocalStorage.delete([referenceMovie.fileURL]) }
        referenceMovie = nil
        referenceUploadID = nil
        articleVideo = nil
    }

    private func loadReference(_ item: PhotosPickerItem) async {
        importingReference = true
        defer { importingReference = false; referencePick = nil }
        do {
            let material = try await MediaPrep.load(item)
            guard material.kind == .video, material.duration > 0, material.duration <= 180 else {
                LocalStorage.delete([material.fileURL])
                error = "请选一段不超过3分钟的视频。"
                return
            }
            removeReference()
            referenceMovie = material
            error = nil
        } catch {
            self.error = "视频无法读取，请重新选择。"
        }
    }

    private func uploadReference(_ material: LocalMaterial, api: API) async throws -> String {
        if let referenceUploadID { return referenceUploadID }
        guard FileManager.default.fileExists(atPath: material.fileURL.path) else {
            removeReference()
            throw APIError.server("视频已从本机清除，请重新选择。")
        }
        submittingStatus = "正在准备视频…"
        let file = try await MediaPrep.uploadFile(for: material)
        defer { if file != material.fileURL { LocalStorage.delete([file]) } }
        submittingStatus = "正在上传视频…"
        uploadProgress = 0
        let request = try api.request("POST", "/uploads", timeout: 600)
        let response: UploadResponse = try await Transfer.upload(
            file, filename: "reference.\(file.pathExtension.lowercased())",
            mimeType: MediaPrep.mimeType(for: file), request: request
        ) { fraction in
            Task { @MainActor in if uploadProgress != nil { uploadProgress = fraction } }
        }
        uploadProgress = nil
        referenceUploadID = response.uploadId
        return response.uploadId
    }

    private func durationSelection(_ options: Options) -> Binding<Int> {
        Binding(get: {
            let choices = options.durationChoices(deep: deep, brief: brief)
            let current = brief ? briefDuration : (deep ? deepDuration : duration)
            if let current, choices.contains(current) { return current }
            return options.durationDefault(deep: deep, brief: brief)
        }, set: { value in
            if brief { briefDuration = value }
            else if deep { deepDuration = value }
            else { duration = value }
        })
    }

    private func settings(_ options: Options) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            GenerationDurationPicker(durations: options.durationChoices(deep: deep, brief: brief),
                                     selection: durationSelection(options))
            GenerationSoundSettings(options: options, voice: $voice, music: $music, bgmVolume: $bgmVolume,
                                    voiceDelivery: $voiceDelivery, voiceRate: $voiceRate, style: scriptStyle,
                                    defaultRate: session.newsroom.defaultNarrationRate())
            if usesQuickVideo {
                GenerationSourceVolume(options: options, volume: Binding(
                    get: { sourceVolume ?? options.sourceVolume.defaultValue },
                    set: { sourceVolume = $0 }))
            }
        }
        .disabled(busy)
    }

    private func load() async {
        do {
            let loaded = try await session.loadOptions(force: true)
            let choice = GenerationChoice(voice: voice, music: music, duration: duration, bgmVolume: bgmVolume)
                .normalized(with: loaded, durations: loaded.durationChoices())
            voice = choice.voice
            music = choice.music
            duration = choice.duration
            bgmVolume = choice.bgmVolume
            scriptStyle = try await session.preferredScriptStyle(in: loaded)
            options = loaded
        } catch {
            self.error = session.message(for: error)
        }
    }

    private func submit() async {
        guard !busy, pictureUpload == nil, article != nil, pictureError == nil else { return }
        guard let notice = options?.processing else {
            error = AppEdition.staffOrPublic("服务器需要更新数据处理说明，请联系管理员。")
            return
        }
        guard session.hasProcessingConsent(notice) else { processingNotice = notice; return }
        let useGuidance = deep && options?.deepGuidance == true
        let angle = focus.trimmingCharacters(in: .whitespacesAndNewlines)
        let link = referenceURL.trimmingCharacters(in: .whitespacesAndNewlines)
        if useGuidance && angle.count > 300 {
            error = "调查方向最多300字。"
            return
        }
        if useGuidance && !link.isEmpty {
            let address = URL(string: link)
            let allowed = ["www.youtube.com", "youtube.com", "m.youtube.com", "youtu.be"]
            guard address?.scheme == "https", allowed.contains(address?.host?.lowercased() ?? "") else {
                error = "请填写公开的 YouTube 视频链接，或从相册上传视频。"
                return
            }
        }
        busy = true
        error = nil
        submittingStatus = "正在提交任务…"
        let scope = session.accountScope
        let api = session.api
        let useQuickVideo = usesQuickVideo
        let selectedOriginals = picturesEdited && !useQuickVideo ? originalPictures : nil
        let selectedReferences = picturesEdited && !useQuickVideo ? referencePictures : nil
        defer { busy = false; uploadProgress = nil }
        do {
            var uploadID = articleVideo?.uploadID
            if uploadID == nil, useGuidance || useQuickVideo, let referenceMovie {
                uploadID = try await uploadReference(referenceMovie, api: api)
            }
            guard session.accountScope == scope, session.isLoggedIn else { throw CancellationError() }
            submittingStatus = "正在提交任务…"
            let job: Job = try await api.post(
                "/jobs", CreateJobBody(url: draft.url, duration: duration, voice: voice,
                                       music: music, bgmVolume: bgmVolume, deep: deep,
                                       brief: brief ? true : nil,
                                       briefTerm: brief && !briefTerm.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                                           ? briefTerm.trimmingCharacters(in: .whitespacesAndNewlines) : nil,
                                       titleTag: session.isCreator ? false : (isQuick && options?.quickTitleTag == true ? titleTag : nil),
                                       scriptStyle: scriptStyle,
                                       voiceDelivery: voiceDelivery,
                                       voiceRate: voiceRate ?? session.newsroom.defaultNarrationRate(),
                                       deepFocus: useGuidance && !angle.isEmpty ? angle : nil,
                                       deepVideoUrl: useGuidance && !link.isEmpty ? link : nil,
                                       deepVideoUploadId: isQuick ? nil : uploadID,
                                       quickVideoUploadId: useQuickVideo ? uploadID : nil,
                                       originalPictures: selectedOriginals,
                                       referencePictures: selectedReferences,
                                       storyBackground: useStoryBackground ? draft.storyBackground : nil,
                                       targetDuration: options.map { durationSelection($0).wrappedValue },
                                       sourceVolume: useQuickVideo ? sourceVolume : nil))
            removeReference()
            dismiss()
            onCreated(job)
        } catch {
            self.error = session.message(for: error)
        }
    }
}

/// One of the two video types, as a selectable card.
struct ModeCard: View {
    let title: String
    let icon: String
    let detail: String
    let selected: Bool
    /// 竖排一行（米卡快剪普通版用）：图标、名字和说明在一行里。
    var compact = false
    let action: () -> Void

    init(title: String, icon: String, detail: String, selected: Bool, compact: Bool = false, action: @escaping () -> Void) {
        self.title = title
        self.icon = icon
        self.detail = detail
        self.selected = selected
        self.compact = compact
        self.action = action
    }

    var body: some View {
        if compact { row } else { card }
    }

    private var row: some View {
        Button(action: action) {
            HStack(spacing: 12) {
                Image(systemName: selected ? "largecircle.fill.circle" : "circle")
                    .font(NewsFonts.title3)
                    .foregroundStyle(selected ? Theme.brand : Theme.lineStrong)
                VStack(alignment: .leading, spacing: 2) {
                    Text(title).font(NewsFonts.headline.weight(.bold)).foregroundStyle(selected ? Theme.brandDeep : Theme.ink)
                    Text(detail.replacingOccurrences(of: "\n", with: " · "))
                        .font(NewsFonts.caption.weight(.medium))
                        .foregroundStyle(selected ? Theme.brandDeep : Theme.inkMuted)
                }
                Spacer(minLength: 8)
            }
            .padding(.horizontal, 14)
            .frame(maxWidth: .infinity, minHeight: 64, alignment: .leading)
            .background(selected ? Theme.brandSoft : Theme.surface, in: RoundedRectangle(cornerRadius: 10))
            .overlay(RoundedRectangle(cornerRadius: 10).stroke(selected ? Theme.brand : Theme.line, lineWidth: selected ? 2 : 1))
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(selected ? .isSelected : [])
    }

    private var card: some View {
        Button(action: action) {
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Image(systemName: icon).font(NewsFonts.title3).foregroundStyle(selected ? Theme.brand : Theme.inkMuted)
                    Spacer()
                    if selected {
                        Image(systemName: "checkmark.circle.fill").foregroundStyle(Theme.brand)
                    }
                }
                Text(title).font(NewsFonts.title3.weight(.bold)).foregroundStyle(selected ? Theme.brandDeep : Theme.ink)
                Text(detail)
                    .font(NewsFonts.caption.weight(.medium))
                    .foregroundStyle(selected ? Theme.brandDeep : Theme.inkMuted)
                    .multilineTextAlignment(.leading)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 0)
            }
            .padding(16)
            .frame(maxWidth: .infinity, minHeight: 140, alignment: .topLeading)
            .background(selected ? Theme.brandSoft : Theme.surface, in: RoundedRectangle(cornerRadius: 8))
            .overlay(RoundedRectangle(cornerRadius: 8).stroke(selected ? Theme.brand : Theme.line,
                                                                lineWidth: selected ? 2 : 1))
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(selected ? .isSelected : [])
    }
}

/// Icon, title, detail and a trailing action word, in a bordered row.
struct SettingRow: View {
    enum Tint { case brand, accent }

    let icon: String
    let tint: Tint
    let title: String
    let detail: String
    let action: String

    var body: some View {
        HStack(spacing: 12) {
            Image(systemName: icon)
                .font(NewsFonts.body.weight(.semibold))
                .frame(width: 40, height: 40)
                .foregroundStyle(tint == .accent ? Theme.accentInk : Theme.brand)
                .background(tint == .accent ? Theme.accentSoft : Theme.brandSoft, in: Circle())
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(NewsFonts.body.weight(.semibold)).foregroundStyle(Theme.ink).lineLimit(1)
                if !detail.isEmpty {
                    Text(detail).font(NewsFonts.caption.weight(.medium)).foregroundStyle(Theme.inkMuted).lineLimit(1)
                }
            }
            Spacer(minLength: 8)
            Text(action).font(NewsFonts.subheadline.weight(.semibold)).foregroundStyle(Theme.brand)
        }
        .padding(.horizontal, 16)
        .frame(minHeight: 64)
        .background(Theme.surface, in: RoundedRectangle(cornerRadius: 6))
        .overlay(RoundedRectangle(cornerRadius: 6).stroke(Theme.line))
        .contentShape(Rectangle())
    }
}


/// 首页粘贴的链接：只为了带着它跳到文章预览页。
struct PastedLink: Identifiable, Hashable {
    let id = UUID()
    let url: String
}

/// 首页工具栏里的一项。颜色只用在小图标上：一个工具一个颜色，方便一眼认出来。
enum HomeTool: String, Identifiable, CaseIterable {
    case manual, download, oneclick, discover, script, restyle, all
    var id: Self { self }

    var title: String {
        switch self {
        case .manual: "手工剪辑"
        case .download: "下载素材"
        case .oneclick: "一键剪辑"
        case .discover: "找素材"
        case .script: "提取口播"
        case .restyle: "改写风格"
        case .all: "全部"
        }
    }

    var detail: String {
        switch self {
        case .manual: "自己传素材，系统配音出片"
        case .download: "粘贴链接，下载视频和图片"
        case .oneclick: "粘贴视频链接，自动识别并剪辑"
        case .discover: "按新闻找相关的视频和图片"
        case .script: "把视频里说的话转成文字"
        case .restyle: "把文案改成我们的口播风格"
        case .all: ""
        }
    }

    var symbol: String {
        switch self {
        case .manual: "scissors"
        case .download: "arrow.down.to.line"
        case .oneclick: "wand.and.stars"
        case .discover: "magnifyingglass"
        case .script: "waveform"
        case .restyle: "pencil"
        case .all: "square.grid.2x2.fill"
        }
    }

    var editor: EditorTool? {
        switch self {
        case .download: EditorTool.download
        case .oneclick: EditorTool.oneclick
        case .discover: EditorTool.discover
        case .script: EditorTool.script
        case .restyle: EditorTool.restyle
        case .manual, .all: nil
        }
    }

    /// 图标上色、图标下色、厚度色、框底色、框线色（和设计图「首页工具图标」一致）。
    var colours: (top: UInt, bottom: UInt, deep: UInt, fill: UInt, line: UInt) {
        switch self {
        case .manual: (0xA493DC, 0x5A4690, 0x3B2E66, 0xF7F4FE, 0xCFC6EA)
        case .download: (0x6DB6F7, 0x2468C8, 0x17468C, 0xF1F7FE, 0xBBD7F5)
        case .oneclick: (0xFF9C82, 0xDE4466, 0xA3264A, 0xFFF4F2, 0xF7C6C4)
        case .discover: (0x55D6BA, 0x178A76, 0x0E5F52, 0xEFFBF8, 0xB5E6DA)
        case .script: (0xFFCB5C, 0xE5851A, 0xA85C0C, 0xFFF8EA, 0xF5DCA8)
        case .restyle: (0x7ADD88, 0x22964F, 0x156636, 0xF0FBF2, 0xBDE8C5)
        case .all: (0xA9AEBA, 0x666A75, 0x3F434D, 0xF5F6F8, 0xD5D9E0)
        }
    }
}

/// 细线框里的小图标：图标下面垫一层深色，看着有一点厚度。
struct HomeToolIcon: View {
    let tool: HomeTool
    var size: CGFloat = 48
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        let colours = tool.colours
        let glyph = Image(systemName: tool.symbol).font(.system(size: size * 0.42, weight: .bold))
        ZStack {
            RoundedRectangle(cornerRadius: size * 0.28)
                .fill(scheme == .dark ? Color(hex: colours.deep).opacity(0.35) : Color(hex: colours.fill))
            RoundedRectangle(cornerRadius: size * 0.28)
                .stroke(Color(hex: colours.line).opacity(scheme == .dark ? 0.45 : 1), lineWidth: 1.2)
            glyph.foregroundStyle(Color(hex: colours.deep)).offset(y: size * 0.035)
            glyph.foregroundStyle(LinearGradient(colors: [Color(hex: colours.top), Color(hex: colours.bottom)],
                                                 startPoint: .top, endPoint: .bottom))
                .shadow(color: Color(hex: colours.deep).opacity(0.25), radius: 2, y: 2)
        }
        .frame(width: size, height: size)
        .accessibilityHidden(true)
    }
}

private extension Color {
    /// 只给首页工具图标用的固定颜色（不随深浅色变）。
    init(hex: UInt) {
        self.init(red: Double((hex >> 16) & 0xFF) / 255, green: Double((hex >> 8) & 0xFF) / 255,
                  blue: Double(hex & 0xFF) / 255)
    }
}

/// 点首页工具栏的「全部」：所有工具列在这里。
struct AllToolsSheet: View {
    let tools: [HomeTool]
    let choose: (HomeTool) -> Void
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            List(tools) { tool in
                Button { choose(tool) } label: {
                    HStack(spacing: 12) {
                        HomeToolIcon(tool: tool, size: 44)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(tool.title).font(NewsFonts.body.weight(.bold)).foregroundStyle(Theme.ink)
                            Text(tool.detail).font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                        }
                        Spacer(minLength: 0)
                        Image(systemName: "chevron.right").font(.footnote.weight(.semibold)).foregroundStyle(Theme.lineStrong)
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            }
            .listStyle(.plain)
            .navigationTitle("全部工具")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("关闭") { dismiss() } } }
        }
        .presentationDetents([.medium, .large])
    }
}

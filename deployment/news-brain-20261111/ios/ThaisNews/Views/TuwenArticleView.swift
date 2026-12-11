import SwiftUI

/// One article's 图文 tools: share, find pictures, the story so far, make a video.
struct TuwenArticleView: View {
    let url: String
    let fallbackTitle: String
    let start: TuwenTool?
    /// 从事件详情直接点某个工具进来时为 true：看完工具页返回，直接回到来的地方，不停在这个工具列表页。
    let returnsToCaller: Bool
    let supplementalPictures: [String]

    @EnvironmentObject private var session: AppSession
    @Environment(\.dismiss) private var dismiss
    @Environment(\.openURL) private var openURL
    @State private var article: ArticlePreview?
    @State private var error: String?
    @State private var tool: TuwenRecordRoute?
    @State private var showShare = false
    @State private var started = false
    @State private var draft: GenerationDraft?
    @State private var processingNotice: ProcessingNotice?
    @State private var pendingTool: TuwenTool?
    @State private var toolError: String?
    @State private var photoIndex: Int?
    @State private var heroIndex = 0
    @State private var fullText = false
    @StateObject private var imageExport = ArticleExport()
    @State private var savedImages = Set<String>()
    @State private var savingImages = false
    @State private var imageSaveError: String?
    @State private var imageSaveToast: String?

    init(url: String, fallbackTitle: String, start: TuwenTool? = nil, initial: ArticlePreview? = nil,
         returnsToCaller: Bool = false, supplementalPictures: [String] = []) {
        self.url = url
        self.fallbackTitle = fallbackTitle
        self.start = start
        self.returnsToCaller = returnsToCaller
        self.supplementalPictures = supplementalPictures
        _article = State(initialValue: initial)
    }

    private var title: String { article?.title ?? fallbackTitle }
    private var sourceURL: String { article?.url ?? url }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                if let article {
                    header(article)
                } else if let error {
                    Text(fallbackTitle).font(NewsFonts.title2.weight(.bold)).foregroundStyle(Theme.ink)
                    Label(error, systemImage: "exclamationmark.triangle")
                        .font(NewsFonts.subheadline)
                        .foregroundStyle(Theme.cautionInk)
                    Button("重新提取图文") { Task { await load() } }
                        .buttonStyle(OutlineButtonStyle())
                } else {
                    Text(fallbackTitle).font(NewsFonts.title2.weight(.bold)).foregroundStyle(Theme.ink)
                    HStack { Spacer(); ProgressView("正在提取图文…"); Spacer() }.padding(.vertical, 30)
                }
                if let article {
                    VStack(alignment: .leading, spacing: 10) {
                        let visible = fullText ? article.paragraphs : Array(article.paragraphs.prefix(2))
                        ForEach(Array(visible.enumerated()), id: \.offset) { _, paragraph in
                            Text(paragraph)
                                .font(NewsFonts.body)
                                .lineSpacing(6)
                                .foregroundStyle(Theme.ink)
                                .textSelection(.enabled)
                        }
                        if article.paragraphs.count > 2 {
                            Button(fullText ? "收起全文" : "展开全文（\(article.chars) 字）") { fullText.toggle() }
                                .font(NewsFonts.subheadline.weight(.semibold))
                                .frame(maxWidth: .infinity, minHeight: 44)
                        }
                    }
                }
                tools
                if let toolError { Text(toolError).foregroundStyle(Theme.cautionInk) }
                if let article { ArticleSocialSearch(article: article) }
            }
            .padding(.horizontal, 20)
            .padding(.top, 4)
            .padding(.bottom, 28)
            .readableWidth()
        }
        .background(Theme.surface)
        .navigationTitle("文章")
        .navigationBarTitleDisplayMode(.inline)
        .safeAreaInset(edge: .bottom) {
            VStack(spacing: 6) {
                Button("生成图文") { Task { await openTool(.share) } }
                    .buttonStyle(PrimaryButtonStyle(height: 48))
                if let article {
                    Text(article.images.isEmpty
                         ? "系统按编辑规范写好平台文案，下一步可以改"
                         : "系统写好平台文案，并带上原文配图（最多 9 张），下一步可以改")
                        .font(NewsFonts.caption)
                        .foregroundStyle(Theme.inkMuted)
                        .multilineTextAlignment(.center)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            .padding(.horizontal, 20)
            .padding(.vertical, 8)
            .readableWidth()
            .background(Theme.surface.overlay(alignment: .top) { Divider() })
        }
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button {
                    if let link = URL(string: sourceURL) { openURL(link) }
                } label: {
                    Label("打开原网页", systemImage: "arrow.up.right.square")
                }
            }
        }
        .task {
            if !started, let start {
                started = true
                await openTool(start)
            }
            if article == nil { await load() }
        }
        .navigationDestination(item: $tool) { page in
            TuwenRecordDetail(id: page.id)
        }
        .onChange(of: tool) { old, new in
            if returnsToCaller, old != nil, new == nil { dismiss() }
        }
        .navigationDestination(isPresented: $showShare) {
            ShareTuwenFlow(url: sourceURL, title: title, pictures: article?.images ?? [],
                           supplementalPictures: supplementalPictures)
        }
        .sheet(item: $draft) { draft in
            GenerateSheet(draft: draft, newsroom: session.newsroom) { job in session.submitted(job) }
        }
        .sheet(item: $processingNotice) { notice in
            ProcessingConsentView(notice: notice) { if let pendingTool { enqueue(pendingTool) } }
        }
        .fullScreenCover(item: Binding(get: { photoIndex.map { TuwenPhotoPage(id: $0) } },
                                       set: { photoIndex = $0?.id })) { page in
            PhotoViewer(paths: article?.images ?? [], index: page.id)
        }
        .toast($imageSaveToast)
    }

    @ViewBuilder
    private func header(_ article: ArticlePreview) -> some View {
        Text(article.title)
            .font(NewsFonts.title2.weight(.bold))
            .foregroundStyle(Theme.ink)
            .textSelection(.enabled)
        HStack(spacing: 8) {
            Tag(text: article.displaySource)
            Text([article.date, "\(article.chars)字", "\(article.images.count)张图"].filter { !$0.isEmpty }
                .joined(separator: " · "))
                .font(NewsFonts.caption.weight(.medium))
                .foregroundStyle(Theme.inkMuted)
        }
        if article.images.indices.contains(heroIndex) {
            Button { photoIndex = heroIndex } label: {
                Color.clear.aspectRatio(16.0 / 10, contentMode: .fit)
                    .overlay {
                        AuthImage(path: article.images[heroIndex], maxSide: 1100)
                    }
                    .clipped()
                    .overlay(alignment: .bottomTrailing) {
                        Text("\(heroIndex + 1) / \(article.images.count)")
                            .font(NewsFonts.caption.bold())
                            .foregroundStyle(.white)
                            .padding(5)
                            .background(.black.opacity(0.65), in: Capsule())
                            .padding(8)
                    }
                    .clipShape(RoundedRectangle(cornerRadius: 12))
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("查看第 \(heroIndex + 1) 张配图")
        }
        if article.images.count > 1 {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 6) {
                    ForEach(Array(article.images.enumerated()), id: \.offset) { index, path in
                        Button {
                            heroIndex = index
                        } label: {
                            AuthImage(path: path, maxSide: 180)
                                .frame(width: 74, height: 50)
                                .clipShape(RoundedRectangle(cornerRadius: 7))
                                .overlay {
                                    if heroIndex == index {
                                        RoundedRectangle(cornerRadius: 7).strokeBorder(Theme.brand, lineWidth: 2)
                                    }
                                }
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel("配图 \(index + 1)")
                        .accessibilityAddTraits(heroIndex == index ? .isSelected : [])
                    }
                }
            }
        }
        if article.images.indices.contains(heroIndex) {
            imageSaveControls(article.images, current: article.images[heroIndex])
        }
        if article.foreign {
            Text("原文不是中文，分享文案会按\(session.brand)规范写成中文。")
                .font(NewsFonts.footnote)
                .foregroundStyle(Theme.accentDeep)
                .padding(10)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(Theme.accentSoft, in: RoundedRectangle(cornerRadius: 10))
        }
    }

    private func imageSaveControls(_ paths: [String], current: String) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                Button {
                    Task { await saveImages([current]) }
                } label: {
                    Label(savedImages.contains(current) ? "已保存" : paths.count == 1 ? "存到相册" : "存这张",
                          systemImage: savedImages.contains(current) ? "checkmark" : "arrow.down.to.line")
                        .frame(maxWidth: .infinity)
                }
                .buttonStyle(SoftButtonStyle())
                .disabled(savingImages || savedImages.contains(current))

                if paths.count > 1 {
                    let allSaved = paths.allSatisfy(savedImages.contains)
                    Button {
                        Task { await saveImages(paths) }
                    } label: {
                        Text(allSaved ? "已全部保存" : "全部存到相册")
                            .frame(maxWidth: .infinity)
                    }
                    .buttonStyle(SoftButtonStyle())
                    .disabled(savingImages || allSaved)
                }
            }
            if savingImages {
                ProgressView(imageExport.progress.isEmpty ? "正在准备图片…" : imageExport.progress)
                    .font(NewsFonts.caption)
            }
            if let imageSaveError {
                Text(imageSaveError).font(NewsFonts.caption).foregroundStyle(Theme.cautionInk)
            }
        }
    }

    private func saveImages(_ paths: [String]) async {
        guard !savingImages, session.isLoggedIn else { return }
        let pending = ArticleShareDraft.unique(paths).filter { !savedImages.contains($0) }
        guard !pending.isEmpty else { return }
        let scope = session.accountScope
        savingImages = true
        imageSaveError = nil
        defer { savingImages = false }
        do {
            try await imageExport.save(pending, api: session.api) {
                guard scope == session.accountScope, session.isLoggedIn else { throw CancellationError() }
            }
            guard scope == session.accountScope, session.isLoggedIn else { return }
            savedImages.formUnion(pending)
            imageSaveToast = "已保存 \(pending.count) 张到相册"
        } catch is CancellationError {
        } catch {
            guard scope == session.accountScope, session.isLoggedIn else { return }
            imageSaveError = session.message(for: error)
        }
    }

    private var tools: some View {
        LazyVGrid(columns: [GridItem(.flexible(), spacing: 10), GridItem(.flexible(), spacing: 10)], spacing: 10) {
            ToolTile(title: "一键找图", detail: "原文和本地媒体的图，AI 去掉广告和重复",
                     icon: "photo.on.rectangle.angled") {
                Task { await openTool(.images) }
            }
            ToolTile(title: "来龙去脉", detail: "前因后果和各方说法", icon: TuwenTool.story.icon) {
                Task { await openTool(.story) }
            }
            if session.supports(.quick) || session.supports(.deep) {
                ToolTile(title: "做视频", detail: session.supports(.deep) ? "快讯或深度解析" : "快讯", icon: "play.rectangle") {
                    draft = GenerationDraft(url: sourceURL, title: title, deep: !session.supports(.quick))
                }
            }
        }
    }

    private func openTool(_ kind: TuwenTool) async {
        toolError = nil
        if kind == .share {
            showShare = true
            return
        }
        do {
            if let notice = session.options?.processing {
                if session.hasProcessingConsent(notice) { enqueue(kind) }
                else { pendingTool = kind; processingNotice = notice }
                return
            }
            // Existing consent lets an offline editor queue this request on the phone.
            if session.hasStoredProcessingConsent { enqueue(kind); return }
            let options = try await session.loadOptions()
            guard let notice = options.processing else {
                throw APIError.server("服务器未提供图文处理说明，请稍后重试。")
            }
            if session.hasProcessingConsent(notice) { enqueue(kind) }
            else { pendingTool = kind; processingNotice = notice }
        } catch is CancellationError {
        } catch {
            guard !Task.isCancelled else { return }
            toolError = session.message(for: error)
        }
    }

    private func enqueue(_ kind: TuwenTool) {
        let id = session.tuwen.add(kind, url: sourceURL, title: title, pictures: article?.images ?? [])
        tool = TuwenRecordRoute(id: id)
    }

    private func load() async {
        error = nil
        let scope = session.accountScope
        do {
            let loaded: ArticlePreview = try await session.api.get(
                "/article", query: [URLQueryItem(name: "url", value: url)], timeout: 12)
            try Task.checkCancellation()
            guard scope == session.accountScope else { return }
            article = loaded
        } catch is CancellationError {
        } catch {
            guard !Task.isCancelled, scope == session.accountScope else { return }
            self.error = session.message(for: error)
        }
    }
}

private struct TuwenPhotoPage: Identifiable {
    let id: Int
}

private struct ToolTile: View {
    let title: String
    let detail: String
    let icon: String
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            VStack(alignment: .leading, spacing: 6) {
                Image(systemName: icon)
                    .font(NewsFonts.title3.weight(.semibold))
                    .foregroundStyle(Theme.brand)
                Text(title)
                    .font(NewsFonts.body.weight(.bold))
                    .foregroundStyle(Theme.ink)
                Text(detail)
                    .font(NewsFonts.caption)
                    .foregroundStyle(Theme.inkMuted)
                    .multilineTextAlignment(.leading)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .frame(maxWidth: .infinity, minHeight: 80, alignment: .topLeading)
            .padding(12)
            .background(Theme.brandSoft, in: RoundedRectangle(cornerRadius: 12))
        }
        .buttonStyle(.plain)
    }
}

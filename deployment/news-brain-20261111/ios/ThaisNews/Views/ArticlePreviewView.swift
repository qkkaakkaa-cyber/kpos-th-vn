import SwiftUI

/// The original article: read it first, then pick quick or deep.
struct ArticlePreviewView: View {
    let url: String
    let fallbackTitle: String

    @EnvironmentObject private var session: AppSession
    @Environment(\.openURL) private var openURL
    @State private var article: ArticlePreview?
    @State private var error: String?
    @State private var draft: GenerationDraft?
    @State private var createdJob: Job?
    @State private var photoIndex: Int?
    @State private var showArticleShare = false
    @State private var showMaterials = false
    @State private var materialKeywords: [String] = []

    init(url: String, fallbackTitle: String) {
        self.url = url
        self.fallbackTitle = fallbackTitle.isEmpty ? "新闻原文" : fallbackTitle
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                if let article {
                    content(article)
                } else if let error {
                    VStack(alignment: .leading, spacing: 10) {
                        Text(fallbackTitle).font(NewsFonts.title2.weight(.bold)).foregroundStyle(Theme.ink)
                        Label(error, systemImage: "exclamationmark.triangle")
                            .font(NewsFonts.subheadline)
                            .foregroundStyle(Theme.cautionInk)
                        Text("请重开预览，或打开原网页。")
                            .font(NewsFonts.footnote)
                            .foregroundStyle(Theme.inkMuted)
                    }
                } else {
                    Text(fallbackTitle).font(NewsFonts.title2.weight(.bold)).foregroundStyle(Theme.ink)
                    HStack { Spacer(); ProgressView("正在打开原文…"); Spacer() }.padding(.vertical, 40)
                }
            }
            .padding(.horizontal, 20)
            .padding(.top, 4)
            .padding(.bottom, 24)
            .readableWidth()
        }
        .background(Theme.surface)
        .navigationBarTitleDisplayMode(.inline)
        .navigationDestination(isPresented: $showArticleShare) {
            TuwenArticleView(url: url, fallbackTitle: article?.title ?? fallbackTitle, start: .share, initial: article)
        }
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button {
                    if let link = URL(string: article?.url ?? url) { openURL(link) }
                } label: {
                    Label("打开原网页", systemImage: "arrow.up.right.square").labelStyle(.titleAndIcon)
                }
            }
        }
        .safeAreaInset(edge: .bottom) {
            VStack(alignment: .leading, spacing: 8) {
                // 米卡快剪普通版没有图文。
                if session.supports(.tuwen) && !session.isCreator {
                    Button { showArticleShare = true } label: {
                        Label("分享图文 · 编辑文案与配图", systemImage: "photo.on.rectangle")
                            .frame(maxWidth: .infinity)
                    }.buttonStyle(OutlineButtonStyle()).disabled(article == nil)
                }
                if session.supports(.quick) || session.supports(.deep) {
                    Text(session.isCreator ? "用这篇文章做视频" : "用这条新闻做视频").font(NewsFonts.caption.weight(.medium)).foregroundStyle(Theme.inkMuted)
                    ModeButtons(
                        onQuick: { makeDraft(deep: false) },
                        onDeep: { makeDraft(deep: true) }
                    )
                }
            }
            .readableWidth(560)
            .padding(.horizontal, 20)
            .padding(.top, 12)
            .padding(.bottom, 8)
            .background(Theme.surface.overlay(alignment: .top) { Rectangle().fill(Theme.line).frame(height: 1) })
        }
        .task { if article == nil { await load() } }
        .sheet(item: $draft) { draft in
            GenerateSheet(draft: draft, newsroom: session.newsroom) { job in session.submitted(job) }
        }
        .sheet(isPresented: $showMaterials) {
            ArticleMaterialsSheet(keywords: $materialKeywords)
                .presentationDragIndicator(.visible)
        }
        .navigationDestination(item: $createdJob) { job in
            JobDetailView(jobID: job.id, initial: job)
        }
        .fullScreenCover(item: Binding(get: { photoIndex.map { PhotoPage(id: $0) } },
                                       set: { photoIndex = $0?.id })) { page in
            PhotoViewer(paths: article?.images ?? [], index: page.id)
        }
    }

    @ViewBuilder
    private func content(_ article: ArticlePreview) -> some View {
        HStack(spacing: 8) {
            Tag(text: article.displaySource)
            Text([article.date, "\(article.chars)字"].filter { !$0.isEmpty }.joined(separator: " · "))
                .font(NewsFonts.caption.weight(.medium))
                .foregroundStyle(Theme.inkMuted)
        }
        Text(article.title)
            .font(NewsFonts.title2.weight(.bold))
            .foregroundStyle(Theme.ink)
            .textSelection(.enabled)
        EditedByBadge(tails: article.editedByTails, editing: article.editingByTails)
        if !article.images.isEmpty {
            gallery(article.images)
        }
        if session.newsroom == .thailand {
            Button { showMaterials = true } label: {
                Label("文章素材", systemImage: "magnifyingglass").frame(maxWidth: .infinity)
            }
            .buttonStyle(SoftButtonStyle(height: 44))
        }
        if article.foreign {
            Text("原文不是中文，生成时会先翻译成中文再写口播。")
                .font(NewsFonts.footnote)
                .foregroundStyle(Theme.accentDeep)
                .padding(10)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(Theme.accentSoft, in: RoundedRectangle(cornerRadius: 6))
        }
        ForEach(Array(article.paragraphs.enumerated()), id: \.offset) { _, paragraph in
            Text(paragraph)
                .font(NewsFonts.body)
                .lineSpacing(6)
                .foregroundStyle(Theme.ink)
                .textSelection(.enabled)
        }
        ArticleSocialSearch(article: article, completeKeywords: true) { materialKeywords = $0 }
    }

    private func makeDraft(deep: Bool) {
        draft = GenerationDraft(url: url, title: article?.title ?? fallbackTitle, deep: deep)
    }

    /// One large photo and two small ones; the last tile shows how many there are.
    private func gallery(_ images: [String]) -> some View {
        HStack(spacing: 4) {
            photo(images, 0).frame(maxWidth: .infinity)
            if images.count > 1 {
                VStack(spacing: 4) {
                    photo(images, 1)
                    if images.count > 2 {
                        photo(images, 2)
                            .overlay {
                                if images.count > 3 {
                                    ZStack {
                                        Theme.ink.opacity(0.55)
                                        Text("共\(images.count)张图")
                                            .font(NewsFonts.subheadline.weight(.semibold))
                                            .foregroundStyle(.white)
                                    }
                                    .allowsHitTesting(false)
                                }
                            }
                    }
                }
                .frame(width: 118)
            }
        }
        .frame(height: 180)
        .clipShape(RoundedRectangle(cornerRadius: 6))
    }

    private func photo(_ images: [String], _ index: Int) -> some View {
        Button {
            photoIndex = index
        } label: {
            // A wide image can fill the tile without changing its measured width.
            Color.clear
                .overlay { AuthImage(path: images[index], maxSide: 900) }
                .clipped()
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel("原文配图 \(index + 1)")
    }

    private func load() async {
        do {
            let loaded: ArticlePreview = try await session.api.get(
                "/article", query: [URLQueryItem(name: "url", value: url)])
            article = loaded
            error = nil
        } catch {
            self.error = session.message(for: error)
        }
    }
}

private enum ArticlePlatform: CaseIterable {
    case facebook, youtube

    var title: String {
        self == .facebook ? "搜索 Facebook" : "搜索 YouTube"
    }

    func searchURL(_ keyword: String) -> URL? {
        let value = keyword.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !value.isEmpty else { return nil }
        var destination = URLComponents(string: self == .facebook ? "https://www.facebook.com/search/videos/" : "https://www.youtube.com/results")
        destination?.queryItems = [URLQueryItem(name: self == .facebook ? "q" : "search_query", value: value)]
        if let query = destination?.percentEncodedQuery {
            destination?.percentEncodedQuery = query.replacingOccurrences(of: "+", with: "%2B")
        }
        return destination?.url
    }
}

private struct ArticleMaterialsSheet: View {
    @Binding var keywords: [String]
    @State private var editedQuery: String?
    @Environment(\.dismiss) private var dismiss
    @Environment(\.openURL) private var openURL
    @FocusState private var editing: Bool

    private var query: String { editedQuery ?? keywords.first ?? "" }
    private var nextKeyword: String? {
        let term = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let index = keywords.firstIndex(of: term) else { return keywords.first }
        return keywords.count > 1 ? keywords[(index + 1) % keywords.count] : nil
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    HStack(spacing: 8) {
                        TextField("搜索关键词", text: Binding(get: { query }, set: { editedQuery = String($0.prefix(600)) }))
                            .focused($editing)
                            .textFieldStyle(.roundedBorder)
                            .accessibilityLabel("素材搜索关键词")
                        Button("换个词") {
                            editedQuery = nextKeyword
                            editing = false
                        }
                        .buttonStyle(.bordered)
                        .disabled(nextKeyword == nil)
                        .accessibilityIdentifier("article-material-next-keyword")
                    }
                    HStack {
                        ForEach(ArticlePlatform.allCases, id: \.self) { platform in
                            Button(platform.title) {
                                editing = false
                                if let url = platform.searchURL(query) { openURL(url) }
                            }
                            .buttonStyle(.borderedProminent)
                            .disabled(platform.searchURL(query) == nil)
                        }
                    }
                    ForEach(keywords, id: \.self) { keyword in
                        Button(keyword) {
                            editedQuery = keyword
                            editing = false
                        }
                        .buttonStyle(.bordered)
                        .accessibilityAddTraits(keyword == query ? .isSelected : [])
                    }
                }
                .padding(16)
                .readableWidth()
            }
            .navigationTitle("文章素材")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .topBarTrailing) { Button("关闭") { dismiss() } } }
        }
    }
}

struct ArticleSocialSearch: View {
    let article: ArticlePreview
    var completeKeywords = false
    var onKeywords: ([String]) -> Void = { _ in }
    @EnvironmentObject private var session: AppSession
    @State private var searches: [Search] = []
    @State private var loading = false
    @State private var searchError: String?

    private struct Search: Decodable {
        let keyword: String
        let tiktok: URL
        let facebookPosts: URL
    }

    private struct Result: Decodable { let searches: [Search] }

    private func usable(_ keyword: String) -> Bool {
        session.newsroom != .thailand || (
            keyword.range(of: "[\\u0E01-\\u0E3A\\u0E40-\\u0E4E]", options: .regularExpression) != nil &&
            keyword.range(of: "[\\p{Han}]", options: .regularExpression) == nil)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if !searches.isEmpty {
                Text(session.newsroom == .thailand ? "泰语搜索关键词" : "搜索关键词").sectionTitle()
                ForEach(searches, id: \.keyword) { search in
                    VStack(alignment: .leading, spacing: 4) {
                        Text(search.keyword).font(NewsFonts.subheadline.weight(.semibold))
                            .textSelection(.enabled)
                        HStack(spacing: 14) {
                            if session.newsroom == .thailand {
                                ForEach(ArticlePlatform.allCases, id: \.self) { platform in
                                    if let url = platform.searchURL(search.keyword) {
                                        Link(platform.title, destination: url)
                                    }
                                }
                            } else {
                                Link("搜 TikTok", destination: search.tiktok)
                                Link("搜 Facebook", destination: search.facebookPosts)
                            }
                        }
                        .font(NewsFonts.footnote.weight(.medium))
                        .foregroundStyle(Theme.brand)
                    }
                    .padding(.vertical, 4)
                }
            } else if loading {
                ProgressView(session.newsroom == .thailand ? "正在准备泰语搜索词…" : "正在准备搜索词…")
                    .font(NewsFonts.footnote)
            } else if let searchError {
                Text(searchError).font(NewsFonts.footnote).foregroundStyle(Theme.inkMuted)
                Button("重试搜索关键词") { Task { await load() } }
                    .font(NewsFonts.footnote.weight(.medium))
            }
        }
        .task(id: article.url) { await load() }
    }

    @MainActor private func load() async {
        searches = []; searchError = nil; loading = true
        let scope = session.accountScope
        defer {
            if scope == session.accountScope {
                loading = false
                if !Task.isCancelled { onKeywords(searches.map(\.keyword)) }
            }
        }
        do {
            var query = [
                URLQueryItem(name: "url", value: article.url),
                URLQueryItem(name: "title", value: String(article.title.prefix(140))),
                URLQueryItem(name: "article", value: "1")
            ]
            if completeKeywords && session.newsroom == .thailand {
                query.append(URLQueryItem(name: "complete_keywords", value: "1"))
            }
            let result: Result = try await session.api.get("/tuwen/leads", query: query)
            guard !Task.isCancelled, scope == session.accountScope else { return }
            searches = Array(result.searches.filter { usable($0.keyword) }.prefix(3))
        } catch {
            guard !Task.isCancelled, scope == session.accountScope else { return }
        }
        guard searches.isEmpty, !Task.isCancelled, scope == session.accountScope else { return }
        // Only an already native title can be used offline; never fall back to Chinese.
        let title = String(article.title.trimmingCharacters(in: .whitespacesAndNewlines).prefix(120))
        if !title.isEmpty, usable(title) {
            func destination(_ address: String) -> URL? {
                var parts = URLComponents(string: address)
                parts?.queryItems = [URLQueryItem(name: "q", value: title)]
                return parts?.url
            }
            if let tiktok = destination("https://www.tiktok.com/search/video"),
               let facebook = destination("https://www.facebook.com/search/posts/") {
                searches = [Search(keyword: title, tiktok: tiktok, facebookPosts: facebook)]
            }
        }
        if searches.isEmpty {
            searchError = session.newsroom == .thailand ? "泰语搜索词暂时未准备好，请重试。" : "搜索词暂时未准备好，请重试。"
        }
    }
}

private struct PhotoPage: Identifiable {
    let id: Int
}

/// Swipe through the article's photos full screen.
struct PhotoViewer: View {
    let paths: [String]
    @State var index: Int
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        ZStack(alignment: .topTrailing) {
            Color.black.ignoresSafeArea()
            TabView(selection: $index) {
                ForEach(Array(paths.enumerated()), id: \.offset) { offset, path in
                    AuthImage(path: path, maxSide: 1600, fill: false)
                        .tag(offset)
                }
            }
            .tabViewStyle(.page(indexDisplayMode: .always))
            Button {
                dismiss()
            } label: {
                Image(systemName: "xmark")
                    .font(NewsFonts.headline)
                    .foregroundStyle(.white)
                    .frame(width: 44, height: 44)
                    .background(.white.opacity(0.15), in: Circle())
            }
            .padding()
            .accessibilityLabel("关闭")
        }
    }
}

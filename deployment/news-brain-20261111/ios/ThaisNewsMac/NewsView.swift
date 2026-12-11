import AppKit
import SwiftUI

/// 新闻：各栏目的最新稿件。点开看全文，再决定做快讯还是深度。
struct NewsView: View {
    @EnvironmentObject private var session: MacSession
    @Environment(\.scenePhase) private var scenePhase
    @State private var sectionID = ""
    @State private var link = ""
    @State private var draft: GenerationDraft?

    private var sections: [FeedSection] {
        (session.newsFeeds?.sections ?? []).filter { $0.id != "deep" || session.supports(.deep) }
    }
    private var current: FeedSection? { sections.first { $0.id == sectionID } ?? sections.first }

    var body: some View {
        let articleURL = session.newsroom.homepageArticleURL(in: link)
        VStack(alignment: .leading, spacing: 12) {
            VStack(alignment: .leading, spacing: 12) {
                Text("今天做哪条新闻？").font(.system(size: 26, weight: .black)).foregroundStyle(Brand.deep)
                HStack(spacing: 10) {
                    HStack(spacing: 8) {
                        TextField("粘贴\(session.brand)或公众号链接", text: $link).textFieldStyle(.plain).font(BrandType.reading)
                        Button {
                            link = NSPasteboard.general.string(forType: .string) ?? link
                        } label: {
                            Text("粘贴")
                                .font(BrandType.bodyStrong)
                                .foregroundStyle(.white)
                                .padding(.horizontal, 14)
                                .frame(height: 36)
                                .background(Brand.purple, in: RoundedRectangle(cornerRadius: 10))
                        }
                        .buttonStyle(.plain)
                    }
                    .padding(.leading, 14).padding(.trailing, 6)
                    .frame(height: 48)
                    .background(Brand.surface, in: RoundedRectangle(cornerRadius: 12))
                    if session.supports(.quick) {
                        Button { if let articleURL { draft = GenerationDraft(url: articleURL, title: nil, deep: false) } } label: { Text("快讯").frame(width: 72) }
                            .buttonStyle(BrandButtonStyle(kind: .quiet, large: true)).disabled(articleURL == nil)
                    }
                    if session.supports(.deep) {
                        Button { if let articleURL { draft = GenerationDraft(url: articleURL, title: nil, deep: true) } } label: { Text("深度解析").frame(width: 72) }
                            .buttonStyle(.brandPrimaryLarge).disabled(articleURL == nil)
                    }
                }
                if let articleURL {
                    NavigationLink("看全文", value: ArticleRoute(url: articleURL, title: ""))
                        .buttonStyle(.link)
                } else if !link.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    Text("请粘贴\(session.brand)或微信公众号的文章链接。")
                        .font(BrandType.caption)
                        .foregroundStyle(Brand.inkMuted)
                }
            }
            .padding(20)
            .background(Brand.soft, in: RoundedRectangle(cornerRadius: 18))
            if !sections.isEmpty {
                VStack(alignment: .leading, spacing: 8) {
                    Text("或者先看看新闻").font(.system(size: 19, weight: .bold))
                    if sections.count > 1 {
                        ScrollView(.horizontal, showsIndicators: false) {
                            BrandSegments(selection: Binding(get: { current?.id ?? "" }, set: { sectionID = $0 }),
                                          options: sections.map { ($0.id, $0.name) })
                                .fixedSize(horizontal: true, vertical: false)
                        }
                    }
                }
                .padding(.top, 8)
            }
            if let error = session.newsFeedError {
                HStack {
                    NoteBox(text: error, caution: true)
                    Button("重试") { Task { await session.loadNewsFeeds(refresh: true) } }
                        .disabled(session.newsFeedLoading)
                }
            }
            if let current {
                if !current.error.isEmpty { NoteBox(text: current.error, caution: true) }
                ScrollView {
                    LazyVStack(spacing: 0) {
                        ForEach(current.items) { item in
                            NavigationLink(value: ArticleRoute(url: item.url, title: item.title)) {
                                HStack(spacing: 8) {
                                    VStack(alignment: .leading, spacing: 3) {
                                        Text(item.title).font(BrandType.bodyStrong).foregroundStyle(Brand.ink).lineLimit(2)
                                        Text([item.topic, TimeText.short(item.date) ?? item.date]
                                            .filter { !$0.isEmpty }.joined(separator: " · "))
                                            .font(BrandType.caption).foregroundStyle(Brand.inkMuted)
                                    }
                                    Spacer()
                                    Image(systemName: "chevron.right").foregroundStyle(Brand.inkMuted)
                                }
                                .padding(.vertical, 12)
                                .contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                            Rectangle().fill(Brand.hairline).frame(height: 1)
                        }
                    }
                }
            } else if session.newsFeedLoading {
                ProgressView("正在读取新闻…").frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if session.newsFeedError == nil {
                BrandEmpty(title: "暂时没有新闻", icon: "newspaper")
            }
        }
        .padding(.horizontal, Brand.gutter)
        .padding(.top, 20)
        .brandPage("新闻", subtitle: TimeText.short(session.newsFeeds?.fetchedAt ?? "").map { "更新于 " + $0 } ?? "", back: false) {
            Button { Task { await session.loadNewsFeeds(refresh: true) } } label: { Label("刷新", systemImage: "arrow.clockwise") }
                .disabled(session.newsFeedLoading)
        }
        .sheet(item: $draft) { GenerateSheet(draft: $0) }
        .task(id: scenePhase) {
            if scenePhase == .active { await session.loadNewsFeeds() }
        }
    }
}

/// 一篇报道的全文和配图。制作入口都在工具栏，点了之后先出确认页。
struct ArticleView: View {
    let url: String
    let title: String
    @EnvironmentObject private var session: MacSession
    @State private var article: ArticlePreview?
    @State private var error: String?
    @State private var draft: GenerationDraft?
    @EnvironmentObject private var workbench: Workbench

    var body: some View {
        let name = article?.title ?? title
        HStack(spacing: 0) {
            BrandColumn {
                if let article {
                    Text(article.title).font(.system(size: 28, weight: .heavy)).lineSpacing(4).textSelection(.enabled)
                    if article.foreign {
                        NoteBox(text: "这是外文报道。生成时会先翻译整理，请核对人名、地名和数字。")
                    }
                    ForEach(Array(article.paragraphs.enumerated()), id: \.offset) { _, paragraph in
                        Text(paragraph).font(.system(size: 18)).lineSpacing(9).textSelection(.enabled)
                    }
                } else if let error {
                    NoteBox(text: error, caution: true)
                    Button("重试") { Task { await load() } }
                } else {
                    ProgressView("正在读取全文…").frame(maxWidth: .infinity).padding(.top, 80)
                }
            }
            BrandColumn(width: 400, tinted: true) {
                StepTitle(title: "制作视频")
                HStack(spacing: 8) {
                    if session.supports(.quick) {
                        Button { draft = makeDraft(deep: false) } label: { Text("制作快讯").wide() }
                            .buttonStyle(BrandButtonStyle(kind: .quiet, large: true))
                    }
                    if session.supports(.deep) {
                        Button { draft = makeDraft(deep: true) } label: { Text("制作深度").wide() }
                            .buttonStyle(.brandPrimaryLarge)
                    }
                }
                if session.supports(.tuwen) {
                    StepTitle(title: "工具")
                    NavigationLink(value: ImagesRoute(url: url, title: name)) {
                        Text(workbench.pictures(for: url).map { "一键找图 · 已选 \($0.count) 张" } ?? "一键找图").wide()
                    }
                    NavigationLink(value: CopyRoute(url: url, title: name)) { Text("图文稿").wide() }
                    Text("每个工具开自己的页面，返回回到这篇文章，已选的图和结果都在。")
                        .font(BrandType.body).foregroundStyle(Brand.inkMuted)
                }
                if let article, !article.images.isEmpty {
                    StepTitle(title: "原文配图", detail: "\(article.images.count) 张")
                    LazyVGrid(columns: [GridItem(.flexible(), spacing: 10), GridItem(.flexible())], spacing: 10) {
                        ForEach(article.images, id: \.self) { path in
                            AuthImage(path: path).frame(height: 96).clipShape(RoundedRectangle(cornerRadius: 10))
                        }
                    }
                }
                HStack(spacing: 8) {
                    Button {
                        guard let article else { return }
                        Clipboard.copy(([article.title, ""] + article.paragraphs).joined(separator: "\n\n"))
                    } label: { Text("复制全文").wide() }
                    .disabled(article == nil)
                    if let link = URL(string: url) {
                        Button { NSWorkspace.shared.open(link) } label: { Text("在浏览器打开").wide() }
                    }
                }
            }
        }
        .brandPage("全文", subtitle: article.map {
            [$0.displaySource, TimeText.short($0.date) ?? $0.date, "\($0.chars) 字"]
                .filter { !$0.isEmpty }.joined(separator: " · ")
        } ?? "")
        .sheet(item: $draft) { GenerateSheet(draft: $0) }
        .task { if article == nil { await load() } }
    }

    /// 带上在「一键找图」里选好的图（至少 2 张才带）。
    private func makeDraft(deep: Bool) -> GenerationDraft {
        GenerationDraft(url: url, title: article?.title ?? title, deep: deep, pictures: workbench.pictures(for: url))
    }

    private func load() async {
        error = nil
        do {
            article = try await session.api.get("/article", query: [URLQueryItem(name: "url", value: url)])
        } catch {
            self.error = session.message(for: error)
        }
    }
}

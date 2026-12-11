import SwiftUI
import UIKit

/// Article sharing starts from the same authenticated feeds and preview API.
struct PhotoStoriesView: View {
    @EnvironmentObject private var session: AppSession
    @State private var feeds: FeedsResponse?
    @State private var sectionID = "hot_day"
    @State private var link = ""
    @State private var selectedURL: String?
    @State private var error: String?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                Text("图文分享").font(NewsFonts.title.weight(.bold))
                Text("选文章 → 改文案、选图排序 → 保存或分享")
                    .font(NewsFonts.subheadline).foregroundStyle(Theme.inkMuted)
                HStack {
                    TextField("粘贴文章链接", text: $link).keyboardType(.URL)
                        .textInputAutocapitalization(.never).autocorrectionDisabled()
                    Button("粘贴") { link = UIPasteboard.general.string ?? "" }
                }.padding(12).background(Theme.sunken, in: RoundedRectangle(cornerRadius: 6))
                Button("提取图文") { selectedURL = link.trimmingCharacters(in: .whitespacesAndNewlines) }
                    .buttonStyle(PrimaryButtonStyle()).disabled(!link.trimmingCharacters(in: .whitespacesAndNewlines).lowercased().hasPrefix("http"))
                if let feeds {
                    UnderlineTabs(items: feeds.sections.filter { $0.id != "deep" }.map {
                        UnderlineTabs.Item(id: $0.id, name: $0.name, dot: false)
                    }, selection: $sectionID)
                    if let section = feeds.sections.first(where: { $0.id == sectionID }) ?? feeds.sections.first {
                        if !section.error.isEmpty { Text(section.error).foregroundStyle(Theme.cautionInk) }
                        let topHeat = section.items.compactMap(\.mediaCount).max() ?? 0
                        ForEach(Array(section.items.enumerated()), id: \.element.id) { index, item in
                            Button { selectedURL = item.url } label: {
                                RankedRow(rank: index + 1, item: item, topHeat: topHeat)
                            }.buttonStyle(.plain)
                            Divider()
                        }
                    }
                } else if error == nil { ProgressView("正在加载文章…") }
                if let error {
                    Text(error).foregroundStyle(Theme.cautionInk)
                    Button("重新加载") { Task { await load() } }
                }
            }.padding(20).readableWidth()
        }
        .background(Theme.surface).navigationBarTitleDisplayMode(.inline)
        .task { if feeds == nil { await load() } }
        .refreshable { await load() }
        .navigationDestination(isPresented: Binding(get: { selectedURL != nil }, set: { if !$0 { selectedURL = nil } })) {
            if let selectedURL { ArticleShareView(url: selectedURL) }
        }
    }

    private func load() async {
        do {
            let loaded: FeedsResponse = try await session.api.get("/feeds")
            try Task.checkCancellation()
            feeds = loaded; error = nil
        } catch { if !Task.isCancelled { self.error = session.message(for: error) } }
    }
}

struct ArticleShareView: View {
    let url: String
    var initial: ArticlePreview? = nil
    @EnvironmentObject private var session: AppSession
    @State private var article: ArticlePreview?
    @State private var draft = ArticleShareDraft(title: "", paragraphs: [], images: [])
    @StateObject private var export = ArticleExport()
    @State private var showImagePicker = false
    @State private var share: PreparedShare?
    @State private var copiedShareCaption = false
    @State private var showDouyinConsent = false
    @StateObject private var douyinReview = DouyinArticleReview()
    @State private var error: String?
    @State private var toast: String?
    @State private var busy = false

    private var images: [String] { ArticleShareDraft.unique(article?.images ?? []) }
    private var douyinSnapshot: DouyinArticleReview.Snapshot {
        .init(scope: session.accountScope, title: draft.title, caption: draft.caption, pictures: draft.selected)
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                if let article {
                    Text("\(article.displaySource) · \(article.date)").font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                    editor
                    Button { showImagePicker = true } label: {
                        Label("选图排序 · 已选\(draft.selected.count)张", systemImage: "photo.stack")
                            .frame(maxWidth: .infinity)
                    }.buttonStyle(OutlineButtonStyle()).disabled(busy)
                    if article.foreign {
                        Text("这是原文，尚未翻译。请核对并编辑文案后再分享。")
                            .font(NewsFonts.footnote).foregroundStyle(Theme.cautionInk)
                    }
                } else if error == nil { ProgressView("正在提取图文…").frame(maxWidth: .infinity).padding(.vertical, 40) }
                if let error, article == nil {
                    Text(error).foregroundStyle(Theme.cautionInk)
                    if article == nil { Button("重新提取") { Task { await load() } } }
                }
                if !export.progress.isEmpty { ProgressView(export.progress) }
            }.padding(20).readableWidth()
        }
        .background(Theme.surface).navigationTitle("编辑图文").navigationBarTitleDisplayMode(.inline)
        .safeAreaInset(edge: .bottom) { if article != nil { actions } }
        .toast($toast)
        .task { if article == nil { await load() } }
        .sheet(item: $share) { request in
            NativeContentShare(request: request) { outcome in
                toast = outcome.articleMessage(copiedCaption: copiedShareCaption)
            }
        }
        .sheet(isPresented: $showDouyinConsent) {
            DouyinShareConsent { shareArticle(to: .douyin) }
        }
        .modifier(DouyinArticleReviewPrompt(review: douyinReview, toast: $toast, current: { douyinSnapshot }))
        .sheet(isPresented: $showImagePicker) {
            NavigationStack {
                ScrollView { imagePicker.padding(20).readableWidth() }
                    .background(Theme.surface)
                    .navigationTitle("选图排序").navigationBarTitleDisplayMode(.inline)
                    .toolbar { ToolbarItem(placement: .topBarTrailing) { Button("完成") { showImagePicker = false } } }
            }
        }

    }

    private var editor: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("发布标题 · \(draft.title.count)字").font(NewsFonts.subheadline.weight(.semibold))
            TextField("标题", text: $draft.title, axis: .vertical)
                .padding(12).background(Theme.sunken, in: RoundedRectangle(cornerRadius: 6))
                .accessibilityIdentifier("articleShareTitle")
            Text("正文 · \(draft.body.count)字").font(NewsFonts.subheadline.weight(.semibold))
            TextEditor(text: $draft.body).frame(height: 220)
                .scrollContentBackground(.hidden).padding(8)
                .background(Theme.sunken, in: RoundedRectangle(cornerRadius: 6))
                .accessibilityIdentifier("articleShareBody")
            Text("按原文章预填，不自动改写或截断；分享前可以自行删改。")
                .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
            Button("复制文案") { UIPasteboard.general.string = draft.caption; toast = "标题和正文已复制" }
                .buttonStyle(OutlineButtonStyle()).disabled(draft.caption.isEmpty)
        }.disabled(busy)
    }

    private var imagePicker: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("配图 · 已选\(draft.selected.count)/\(images.count)张").font(NewsFonts.headline)
            Text("点图片选择或取消；下方第一张是封面，用箭头调整顺序。")
                .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
            if images.isEmpty { Text("原文章没有可用图片，仍可复制文案或分享文字。").foregroundStyle(Theme.inkMuted) }
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 94), spacing: 8)], spacing: 8) {
                ForEach(images, id: \.self) { path in
                    Button { draft.toggle(path) } label: {
                        GeometryReader { tile in
                            AuthImage(path: path, maxSide: 350)
                                .frame(width: tile.size.width, height: 100).clipped()
                            .overlay(alignment: .topTrailing) {
                                Text(draft.selected.firstIndex(of: path).map { "\($0 + 1)" } ?? "+")
                                    .font(NewsFonts.subheadline.weight(.bold)).foregroundStyle(.white)
                                    .frame(width: 28, height: 28).background(Theme.brand, in: Circle()).padding(5)
                            }
                                .clipShape(RoundedRectangle(cornerRadius: 6))
                        }.frame(height: 100)
                    }.buttonStyle(.plain)
                        .accessibilityLabel("配图\((images.firstIndex(of: path) ?? 0) + 1)，\(draft.selected.contains(path) ? "已选" : "未选")")
                }
            }
            ForEach(Array(draft.selected.enumerated()), id: \.element) { index, path in
                HStack(spacing: 12) {
                    AuthImage(path: path, maxSide: 100).frame(width: 48, height: 48).clipped()
                    Text(index == 0 ? "1 · 封面" : "\(index + 1)").font(NewsFonts.subheadline)
                    Spacer()
                    Button { draft.move(path, by: -1) } label: { Image(systemName: "arrow.up").frame(width: 44, height: 44) }
                        .disabled(index == 0).accessibilityLabel("第\(index + 1)张向前移")
                    Button { draft.move(path, by: 1) } label: { Image(systemName: "arrow.down").frame(width: 44, height: 44) }
                        .disabled(index == draft.selected.count - 1).accessibilityLabel("第\(index + 1)张向后移")
                }
            }
        }.disabled(busy)
    }

    private var actions: some View {
        VStack(spacing: 8) {
            if let error {
                Text(error).font(NewsFonts.caption).foregroundStyle(Theme.cautionInk)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            if session.newsroom == .thailand,
               let host = URL(string: url)?.host, ["thais.com", "www.thais.com"].contains(host) {
                PostizPublishButton(title: draft.title, message: draft.caption, taskId: nil,
                                    sourceUrl: url, pictures: { Array(draft.selected.prefix(10)) })
            }
            ShareDestinationRow(directDouyin: session.newsroom == .thailand, openDouyinManually: {
                shareArticle(to: .douyin, openDouyinManually: true)
            }) { shareArticle(to: $0) }
            .disabled(draft.caption.isEmpty && draft.selected.isEmpty)
            HStack {
                Button("选图 · \(draft.selected.count)张") { showImagePicker = true }
                    .font(NewsFonts.caption.weight(.semibold))
                Spacer()
                Button("保存\(draft.selected.count)张图") {
                    run { try await saveImages(); toast = "配图已保存，文案已复制" }
                }
                .buttonStyle(OutlineButtonStyle())
                .disabled(draft.selected.isEmpty)
                Button("系统分享") { run { share = try await prepareShare() } }
                    .buttonStyle(PrimaryButtonStyle())
                    .accessibilityHint("打开系统分享面板")
                    .disabled(draft.caption.isEmpty && draft.selected.isEmpty)
            }
        }.padding(.horizontal, 20).padding(.vertical, 10).readableWidth()
            .background(Theme.surface.overlay(alignment: .top) { Divider() }).disabled(busy)
    }

    private func load() async {
        error = nil
        let scope = session.accountScope
        do {
            let loaded: ArticlePreview
            if let initial { loaded = initial }
            else { loaded = try await session.api.get("/article", query: [URLQueryItem(name: "url", value: url)], timeout: 12) }
            try Task.checkCancellation()
            guard scope == session.accountScope else { return }
            article = loaded
            draft = ArticleShareDraft(title: loaded.title, paragraphs: loaded.paragraphs, images: loaded.images)
        } catch { if !Task.isCancelled { self.error = session.message(for: error) } }
    }

    private func shareArticle(to app: ShareDestination, openDouyinManually: Bool = false) {
        guard !busy else { return }
        if app == .xiaohongshu {
            run { share = try await prepareShare(toXiaohongshu: true) }
            return
        }
        let snapshot = app == .douyin ? douyinSnapshot : nil
        if let snapshot, !douyinReview.canSubmit(snapshot, session: session, toast: &toast) { return }
        if app == .douyin, DouyinShare.isConfigured, !openDouyinManually, !DouyinShare.hasConsent, !draft.selected.isEmpty {
            showDouyinConsent = true
            return
        }
        run {
            let scope = session.accountScope
            toast = try await export.share(to: app, paths: snapshot?.pictures ?? draft.selected, title: snapshot?.title ?? draft.title,
                                           caption: snapshot?.caption ?? draft.caption, api: session.api, openDouyinManually: openDouyinManually) {
                guard scope == session.accountScope, session.isLoggedIn else { throw CancellationError() }
                if let snapshot, snapshot != douyinSnapshot {
                    throw APIError.server("文案或配图已更新，请重新核对后投稿。")
                }
            } onResult: { message in
                if scope == session.accountScope, session.isLoggedIn { toast = message }
            }
        }
    }

    private func saveImages() async throws {
        let scope = session.accountScope, paths = draft.selected, caption = draft.caption
        try await export.save(paths, api: session.api) {
            guard scope == session.accountScope, session.isLoggedIn else { throw CancellationError() }
        }
        guard scope == session.accountScope, session.isLoggedIn else { throw CancellationError() }
        UIPasteboard.general.string = caption
    }

    private func prepareShare(toXiaohongshu: Bool = false) async throws -> PreparedShare {
        let scope = session.accountScope, paths = draft.selected, caption = draft.caption
        let request = try await export.prepareShare(paths, caption: caption, api: session.api,
                                                    requiresPhotos: toXiaohongshu)
        guard scope == session.accountScope, session.isLoggedIn else { throw CancellationError() }
        copiedShareCaption = !caption.isEmpty
        if copiedShareCaption { UIPasteboard.general.string = caption }
        return request
    }

    private func run(_ operation: @escaping @MainActor () async throws -> Void) {
        guard !busy else { return }; busy = true; error = nil
        Task { @MainActor in
            defer { busy = false }
            do { try await operation() }
            catch { self.error = session.message(for: error) }
        }
    }
}

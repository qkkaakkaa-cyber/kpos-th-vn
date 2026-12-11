import AppKit
import AVKit
import SwiftUI
import UniformTypeIdentifiers

/// 图文和素材：工具入口。每个工具打开自己的页面，返回回到这里。
struct MaterialsView: View {
    @EnvironmentObject private var session: MacSession
    @EnvironmentObject private var workbench: Workbench
    @State private var link = ""
    @State private var items: [FeedItem] = []
    @State private var selected: ArticleRoute?
    @State private var error: String?
    @State private var loading = false
    @State private var draft: GenerationDraft?
    @State private var history: [ShareHistory.Entry] = []

    private struct ShareHistory: Decodable {
        struct Entry: Decodable, Identifiable {
            let id: UUID
            let url: String
            let format: String
            let copy: ShareCopy
        }
        let records: [Entry]
    }

    private var url: String { link.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var valid: Bool { URL(string: url)?.host != nil }

    var body: some View {
        GeometryReader { geometry in
            HStack(spacing: 0) {
                BrandColumn(width: min(520, max(340, geometry.size.width - 421))) {
                    if session.supports(.tuwen) {
                        HStack {
                            TextField("粘贴一条新闻链接", text: $link).brandField()
                                .onSubmit(openLink)
                            Button("打开", action: openLink).disabled(!valid)
                        }
                        StepTitle(title: "最近的新闻")
                        if loading { ProgressView("正在读取新闻…") }
                        if let error {
                            NoteBox(text: error, caution: true)
                            Button("重新加载") { Task { await load() } }
                        } else if !loading && items.isEmpty {
                            Text("暂无新闻，可以粘贴链接。").foregroundStyle(Brand.inkMuted)
                        }
                        ForEach(items, id: \.url) { item in
                            let article = ArticleRoute(url: item.url, title: item.title)
                            Button { selected = article } label: {
                                VStack(alignment: .leading, spacing: 4) {
                                    Text(item.title).font(BrandType.rowTitle)
                                    Text([item.displayMedia, TimeText.short(item.date) ?? item.date]
                                        .filter { !$0.isEmpty }.joined(separator: " · "))
                                        .font(BrandType.note).foregroundStyle(Brand.inkMuted)
                                }
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .padding(12)
                                .background(selected == article ? Brand.soft : Brand.surface,
                                            in: RoundedRectangle(cornerRadius: 12))
                                .overlay(RoundedRectangle(cornerRadius: 12)
                                    .strokeBorder(selected == article ? Brand.purple : Brand.hairline))
                                .contentShape(Rectangle())
                            }.buttonStyle(.plain)
                        }
                        if !history.isEmpty {
                            StepTitle(title: "图文记录")
                            ForEach(history) { entry in
                                NavigationLink(value: CopyRoute(url: entry.url, title: entry.copy.title, format: entry.format)) {
                                    Label(entry.copy.title, systemImage: "doc.text")
                                        .lineLimit(2)
                                }
                            }
                        }
                    }
                }
                Divider()
                BrandColumn(tinted: true) {
                    if let selected {
                        StepTitle(title: "这篇新闻")
                        Text(selected.title.isEmpty ? selected.url : selected.title)
                            .font(BrandType.heading).textSelection(.enabled)
                        NavigationLink("生成图文", value: CopyRoute(url: selected.url, title: selected.title))
                            .buttonStyle(.brandPrimary)
                        NavigationLink("一键找图", value: ImagesRoute(url: selected.url, title: selected.title))
                        NavigationLink("打开全文", value: selected)
                        HStack {
                            if session.supports(.quick) {
                                Button("制作快讯") { generate(selected, deep: false) }
                            }
                            if session.supports(.deep) {
                                Button("制作深度") { generate(selected, deep: true) }
                            }
                        }
                    } else if session.supports(.tuwen) {
                        BrandEmpty(title: "选一篇新闻", detail: "可以生成图文、找图或制作视频。", icon: "photo.on.rectangle")
                    }
                    if session.supports(.upload) {
                        StepTitle(title: "手动上传素材")
                        NavigationLink("上传素材…", value: UploadRoute())
                    }
                }
            }
        }
        .brandPage("图文", subtitle: "选一篇新闻做图文，或者自己上传素材", back: false)
        .sheet(item: $draft) { GenerateSheet(draft: $0) }
        .task {
            guard session.supports(.tuwen) else { return }
            async let records: ShareHistory? = try? session.api.get("/tuwen/records")
            if items.isEmpty { await load() }
            if let records = await records, !Task.isCancelled {
                var seen = Set<String>()
                history = records.records.filter {
                    ["platform", "full"].contains($0.format) && seen.insert($0.url + "|" + $0.format).inserted
                }
                for entry in history where workbench.copies[entry.url + "|" + entry.format] == nil {
                    workbench.copies[entry.url + "|" + entry.format] = entry.copy
                }
            }
        }
    }

    private func openLink() {
        guard valid else { return }
        selected = items.first { $0.url == url }.map { ArticleRoute(url: $0.url, title: $0.title) }
            ?? ArticleRoute(url: url, title: "")
    }

    private func generate(_ article: ArticleRoute, deep: Bool) {
        draft = GenerationDraft(url: article.url, title: article.title.isEmpty ? nil : article.title,
                                deep: deep, pictures: workbench.pictures(for: article.url))
    }

    private func load() async {
        loading = true
        error = nil
        defer { loading = false }
        do {
            let feeds: FeedsResponse = try await session.api.get("/feeds")
            try Task.checkCancellation()
            var seen = Set<String>()
            items = feeds.sections.flatMap(\.items).filter { seen.insert($0.url).inserted }
        } catch {
            if !Task.isCancelled { self.error = session.message(for: error) }
        }
    }
}

// MARK: - 一键找图

struct FindImagesView: View {
    let url: String
    let title: String
    @EnvironmentObject private var session: MacSession
    @EnvironmentObject private var workbench: Workbench
    @State private var running = false
    @State private var step = ""
    @State private var error: String?
    @State private var notice: ProcessingNotice?
    @State private var status: String?
    @State private var facebookLink = ""

    private var found: FoundImages? { workbench.images[url] }
    private var picked: Set<String> { workbench.picked[url] ?? [] }

    var body: some View {
        HStack(spacing: 0) {
            BrandColumn {
                if let found {
                    HStack {
                        StepTitle(title: "候选图", detail: "\(found.images.count) 张 · 已去掉重复和不适合用的图")
                        Spacer()
                        Button("重新找") { workbench.images[url] = nil; session.withConsent($notice, error: $error) { start() } }
                            .disabled(running)
                    }
                    if let status { NoteBox(text: status) }
                    LazyVGrid(columns: [GridItem(.adaptive(minimum: 220), spacing: 12)], spacing: 12) {
                        ForEach(found.images) { picture in
                            let chosen = picked.contains(picture.path)
                            VStack(alignment: .leading, spacing: 5) {
                                AuthImage(path: picture.path)
                                    .frame(height: 150)
                                    .clipShape(RoundedRectangle(cornerRadius: 10))
                                    .overlay(RoundedRectangle(cornerRadius: 10)
                                        .strokeBorder(chosen ? Brand.purple : Color.clear, lineWidth: 3))
                                    .overlay(alignment: .topTrailing) {
                                        Image(systemName: chosen ? "checkmark.circle.fill" : "circle")
                                            .font(.title2).foregroundStyle(chosen ? Brand.purple : Color.white)
                                            .shadow(radius: 2).padding(8)
                                    }
                                    .onTapGesture { toggle(picture.path) }
                                Text("\(picture.source) · \(picture.width)×\(picture.height)")
                                    .font(BrandType.note).foregroundStyle(Brand.inkMuted).lineLimit(1)
                            }
                        }
                    }
                    if found.images.isEmpty { NoteBox(text: "没有找到可用的图。可以贴一条 Facebook 帖子链接，或换一条报道再试。", caution: true) }
                    Text("点图勾选；选 2 张以上，回到文章生成时会带入。").font(BrandType.body).foregroundStyle(Brand.inkMuted)
                } else if running {
                    ProgressView()
                    Text(step.isEmpty ? "正在找图…" : step).font(BrandType.reading).foregroundStyle(Brand.inkMuted)
                } else {
                    Text("为这条新闻找可用的配图").font(BrandType.title)
                    if let error { NoteBox(text: error, caution: true) }
                    Button(error == nil ? "开始找图" : "重试") { session.withConsent($notice, error: $error) { start() } }
                        .buttonStyle(.brandPrimaryLarge)
                }
            }
            BrandColumn(width: 400, tinted: true) {
                StepTitle(title: "从 Facebook 帖子取图")
                Text("自动候选不够时，贴当事方或媒体的公开帖子链接，把帖子里的图一起找进来。")
                    .font(BrandType.body).foregroundStyle(Brand.inkMuted)
                TextField("https://www.facebook.com/…", text: $facebookLink).brandField()
                Button {
                    workbench.images[url] = nil
                    session.withConsent($notice, error: $error) { start() }
                } label: { Text("带上这条帖子重新找").wide() }
                .buttonStyle(.brandPrimaryLarge)
                .disabled(running || facebookLink.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                Rectangle().fill(Brand.hairline).frame(height: 1)
                StepTitle(title: "已选 \(picked.count) 张")
                if let found, !found.images.isEmpty {
                    Button { save(found.images.filter { picked.contains($0.path) }) } label: { Text("保存已选…").wide() }
                        .disabled(picked.isEmpty)
                    Button { save(found.images) } label: { Text("全部保存…").wide() }
                }
                Text("选好后点左上角「返回」，回到原来的文章或事件，已选的图会保留。")
                    .font(BrandType.body).foregroundStyle(Brand.inkMuted)
            }
        }
        .brandPage("一键找图", subtitle: title)
        .consentGate($notice) { start() }
    }

    private func toggle(_ path: String) {
        var chosen = picked
        if chosen.contains(path) { chosen.remove(path) } else { chosen.insert(path) }
        workbench.picked[url] = chosen
    }

    private func start() {
        guard !running else { return }
        running = true
        let again = error != nil
        error = nil
        Task {
            defer { running = false }
            do {
                var query = [URLQueryItem(name: "url", value: url)]
                let post = facebookLink.trimmingCharacters(in: .whitespacesAndNewlines)
                if !post.isEmpty { query.append(URLQueryItem(name: "facebook_url", value: post)) }
                let result: FoundImages = try await TaskPoller.run(
                    session.api, path: "/tuwen/images", query: query, retry: again) { step = $0 }
                workbench.images[url] = result
            } catch is CancellationError {
            } catch {
                self.error = session.message(for: error)
            }
        }
    }

    /// 让编辑选一个文件夹，把图片存进去。
    private func save(_ pictures: [FoundImages.Picture]) {
        guard !pictures.isEmpty else { return }
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.canCreateDirectories = true
        panel.prompt = "保存到这里"
        guard panel.runModal() == .OK, let folder = panel.url else { return }
        status = "正在保存 \(pictures.count) 张图…"
        Task {
            var saved = 0
            for (index, picture) in pictures.enumerated() {
                let name = "配图-\(index + 1)-\(picture.path.suffix(6)).jpg"
                if (try? await session.download(picture.path, to: folder.appendingPathComponent(name))) != nil { saved += 1 }
            }
            status = "已保存 \(saved) 张到「\(folder.lastPathComponent)」。" + (saved < pictures.count ? "有 \(pictures.count - saved) 张没有存成。" : "")
        }
    }
}

// MARK: - 图文稿

struct ShareCopyView: View {
    let url: String
    let title: String
    @EnvironmentObject private var session: MacSession
    @EnvironmentObject private var workbench: Workbench
    @State private var format: String
    @State private var running = false
    @State private var step = ""
    @State private var error: String?
    @State private var notice: ProcessingNotice?
    @State private var copied = false

    init(url: String, title: String, format: String = "platform") {
        self.url = url
        self.title = title
        _format = State(initialValue: format)
    }

    private var key: String { url + "|" + format }
    private var copy: ShareCopy? { workbench.copies[key] }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                BrandSegments(selection: $format, options: [("platform", "平台版"), ("full", "完整版")])
                    .disabled(running)
                if let copy {
                    let edited = workbench.editedCopies[key] ?? (copy.title, copy.body)
                    TextField("图文标题", text: Binding(
                        get: { workbench.editedCopies[key]?.title ?? copy.title },
                        set: { workbench.editedCopies[key] = ($0, workbench.editedCopies[key]?.body ?? copy.body); copied = false }
                    )).brandField()
                    TextEditor(text: Binding(
                        get: { workbench.editedCopies[key]?.body ?? copy.body },
                        set: { workbench.editedCopies[key] = (workbench.editedCopies[key]?.title ?? copy.title, $0); copied = false }
                    )).frame(minHeight: 240).brandEditor().accessibilityLabel("图文正文")
                    if !copy.signoff.isEmpty { Text(copy.signoff).foregroundStyle(Brand.inkMuted) }
                    if !copy.tags.isEmpty { Text(copy.tags.map { "#" + $0 }.joined(separator: " ")).foregroundStyle(Palette.brand) }
                    Text("\(edited.body.count) 字" + (copy.limit > 0 ? "，上限 \(copy.limit) 字" : "")).font(BrandType.caption).foregroundStyle(Brand.inkMuted)
                    Button(copied ? "已复制" : "一键复制") {
                        let tail = [copy.signoff, copy.tags.map { "#" + $0 }.joined(separator: " ")].filter { !$0.isEmpty }
                        Clipboard.copy(([edited.title, "", edited.body] + tail).joined(separator: "\n"))
                        copied = true
                    }
                    .buttonStyle(.brandPrimary)
                    FacebookPublishButton(content: .article,
                                          message: ([edited.title, "", edited.body] + [copy.signoff].filter { !$0.isEmpty }).joined(separator: "\n"))
                } else if running {
                    ProgressView()
                    Text(step.isEmpty ? "正在写图文稿…" : step).foregroundStyle(Brand.inkMuted)
                } else {
                    if let error { NoteBox(text: error, caution: true) }
                    Button(error == nil ? "生成图文稿" : "重试") { session.withConsent($notice, error: $error) { start() } }
                        .buttonStyle(.brandPrimary)
                }
            }
            .padding(.horizontal, Brand.gutter)
            .padding(.vertical, 22)
            .frame(maxWidth: 980, alignment: .leading)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .brandPage("图文稿", subtitle: title)
        .onChange(of: format) { _, _ in copied = false; error = nil }
        .consentGate($notice) { start() }
    }

    private func start() {
        guard !running else { return }
        running = true
        let again = error != nil
        let target = key
        let chosen = format
        error = nil
        Task {
            defer { running = false }
            do {
                let result: ShareCopy = try await TaskPoller.run(
                    session.api, path: "/tuwen/copy",
                    query: [URLQueryItem(name: "url", value: url), URLQueryItem(name: "format", value: chosen)],
                    retry: again) { step = $0 }
                workbench.copies[target] = result
            } catch is CancellationError {
            } catch {
                self.error = session.message(for: error)
            }
        }
    }
}

// MARK: - 下载素材

struct DownloadJob: Decodable {
    struct Result: Decodable {
        let platform: String
        let title: String
        let description: String
        let author: String
        let sourceUrl: String
        let published: String
        let duration: Double?
        let photoCount: Int?
        let fileType: String
        let bytes: Int
    }
    let jobId: String
    let state: String
    let result: Result?
    let error: String?
    var pending: Bool { state == "queued" || state == "running" }
}

struct DownloadToolView: View {
    let prefill: String
    /// 从侧栏直接打开时是栏目首页，没有返回。
    var root = false
    @EnvironmentObject private var session: MacSession
    @State private var text = ""
    @State private var job: DownloadJob?
    @State private var busy = false
    @State private var error: String?
    @State private var status: String?
    /// 下载到本机临时目录的文件，用来预览和上传。
    @State private var localFile: URL?
    @State private var player: AVPlayer?
    // 制作视频
    @State private var making = false
    @State private var deep = false
    @State private var copyText = ""
    @State private var style: [String] = []
    @State private var writing = false
    @State private var script: ScriptResult?
    @State private var submitting = false
    @State private var notice: ProcessingNotice?
    @State private var pending: (() -> Void)?

    private struct Input: Encodable { let text: String }

    private var styles: [ScriptStyleOption] { session.options?.scriptStyles ?? [] }
    private var seconds: Int { deep ? 90 : 60 }
    private var isVideo: Bool { ["mp4", "mov", "webm", "mkv"].contains(job?.result?.fileType ?? "") }
    private var copyReady: Bool {
        let count = copyText.trimmingCharacters(in: .whitespacesAndNewlines).count
        return (10...8000).contains(count) && !writing
    }

    var body: some View {
        HStack(spacing: 0) {
            BrandColumn(width: 330) {
                StepTitle(number: 1, title: "下载")
                TextEditor(text: $text).frame(height: 76).brandEditor()
                Button { start() } label: { Text(busy ? "正在处理…" : "开始下载").wide() }
                    .buttonStyle(.brandPrimaryLarge)
                    .disabled(busy || text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                Text("支持公开的 TikTok、Facebook、YouTube、Instagram、X 视频和 TikTok 图集。只下载你有权使用的内容。")
                    .font(BrandType.body).foregroundStyle(Brand.inkMuted)
                if let error { NoteBox(text: error, caution: true) }
                if let result = job?.result {
                    Group {
                        if let player {
                            VideoPlayer(player: player)
                        } else {
                            ZStack {
                                Brand.soft
                                if isVideo { ProgressView("正在准备预览…") } else {
                                    Label("\(result.photoCount ?? 0) 张图片", systemImage: "photo.on.rectangle.angled").foregroundStyle(Brand.purple)
                                }
                            }
                        }
                    }
                    .frame(height: 300)
                    .clipShape(RoundedRectangle(cornerRadius: 12))
                    Text("\(result.platform) · \(result.fileType.uppercased()) · \(ByteCountFormatter.string(fromByteCount: Int64(result.bytes), countStyle: .file))")
                        .font(BrandType.body).foregroundStyle(Brand.inkMuted)
                    Button { save(result) } label: { Text("下载到本机…").wide() }
                    if isVideo && session.supports(.upload) {
                        HStack(spacing: 8) {
                            Button { beginMaking(deep: false, result) } label: { Text("制作快讯").wide() }
                                .buttonStyle(BrandButtonStyle(kind: .quiet, large: true))
                            Button { beginMaking(deep: true, result) } label: { Text("制作深度").wide() }
                                .buttonStyle(.brandPrimaryLarge)
                        }
                    }
                    if let status { Text(status).font(BrandType.body).foregroundStyle(Brand.inkMuted) }
                } else if busy {
                    ProgressView("正在取回素材…")
                }
            }
            BrandColumn(width: 360, tinted: true) {
                StepTitle(number: 2, title: "原帖文案")
                if let result = job?.result {
                    BrandSection {
                        Text(result.title).font(BrandType.rowTitle).textSelection(.enabled)
                        if !result.author.isEmpty {
                            Text([result.platform, result.author].joined(separator: " · ")).font(BrandType.body).foregroundStyle(Brand.inkMuted)
                        }
                        if !result.description.isEmpty && result.description != result.title {
                            Text(result.description).font(BrandType.body).lineSpacing(5).textSelection(.enabled)
                        }
                    }
                    HStack(spacing: 8) {
                        Button {
                            Clipboard.copy([result.title, result.description == result.title ? "" : result.description, result.sourceUrl]
                                .filter { !$0.isEmpty }.joined(separator: "\n\n"))
                        } label: { Text("复制").wide() }
                        if session.eventsEnabled {
                            NavigationLink(value: DiscoverRoute(text: [result.title, result.description].filter { !$0.isEmpty }.joined(separator: "\n"))) {
                                Text("深度搜索").wide()
                            }
                            .buttonStyle(.brandPrimary)
                        }
                    }
                    HStack(spacing: 8) {
                        Button { openSearch("https://www.facebook.com/search/posts/", result.title) } label: { Text("搜索 Facebook").wide() }
                        Button { openSearch("https://www.tiktok.com/search", result.title) } label: { Text("搜索 TikTok").wide() }
                    }
                } else {
                    Text("下载后，这里显示原帖的标题和文案，可以复制、深度搜索，或到 Facebook、TikTok 找同一件事的其他帖子。")
                        .font(BrandType.body).foregroundStyle(Brand.inkMuted)
                }
                if making {
                    StepTitle(number: 3, title: "输入文案", detail: deep ? "深度 · 90 秒" : "快讯 · 60 秒")
                    TextEditor(text: $copyText).frame(minHeight: 130).brandEditor()
                    HStack(spacing: 8) {
                        Button { copyText = NSPasteboard.general.string(forType: .string) ?? copyText } label: { Text("粘贴").wide() }
                        Button {
                            if let result = job?.result { copyText = [result.title, result.description].filter { !$0.isEmpty }.joined(separator: "\n") }
                        } label: { Text("带入原帖文案").wide() }
                    }
                    StepTitle(title: "写作风格")
                    StyleChips(styles: styles, chosen: $style, single: true)
                    Button { guarded { writeScript() } } label: { Text(writing ? "正在写文案…" : "写文案").wide() }
                        .buttonStyle(.brandPrimaryLarge)
                        .disabled(!copyReady)
                    Text("写好后先列出来给你确认，这一步还不生成视频。").font(BrandType.body).foregroundStyle(Brand.inkMuted)
                }
            }
            BrandColumn {
                StepTitle(number: 4, title: "确认文案")
                if let script, let title = script.title, let body = script.script {
                    DraftCard(tag: styles.first { $0.id == style.first }?.title ?? "中文社标准",
                              detail: script.seconds.map { "预计 \($0) 秒" } ?? "", title: title, text: body, issues: script.check ?? []) {
                        Button("重写一版") { guarded { writeScript() } }.disabled(writing)
                    }
                    Text("请逐段看一遍。数字、人名、日期来自你输入的文案，没有另外查证。")
                        .font(BrandType.body).foregroundStyle(Brand.inkMuted)
                    Button { guarded { generate(title: title, script: body) } } label: {
                        Text(submitting ? "正在提交…" : (deep ? "确认，生成深度视频" : "确认，生成快讯视频")).wide()
                    }
                    .buttonStyle(.brandPrimaryLarge)
                    .disabled(submitting || writing)
                    Text("点了才提交：先把下载的视频传上去，再生成。提交后到「记录」看整体进度。")
                        .font(BrandType.body).foregroundStyle(Brand.inkMuted)
                } else if writing {
                    HStack { ProgressView().controlSize(.small); Text("正在写文案…").foregroundStyle(Brand.inkMuted) }
                } else {
                    Text("下载好视频后点「制作快讯」或「制作深度」，输入文案并写好，这里会把文案逐段列出来。确认后才生成视频。")
                        .font(BrandType.body).foregroundStyle(Brand.inkMuted)
                }
            }
        }
        .brandPage("下载素材", subtitle: "粘贴链接 → 下载 → 直接制作视频：输入文案 → 确认 → 生成", back: !root)
        .consentGate($notice) { pending?() }
        .onAppear { if text.isEmpty { text = prefill } }
        .task { if style.isEmpty, let first = try? await session.loadOptions().defaultScriptStyle { style = [first] } }
    }

    private func guarded(_ action: @escaping () -> Void) {
        pending = action
        session.withConsent($notice, error: $error, action)
    }

    private func openSearch(_ base: String, _ words: String) {
        guard var parts = URLComponents(string: base) else { return }
        parts.queryItems = [URLQueryItem(name: "q", value: String(words.prefix(60)))]
        if let url = parts.url { NSWorkspace.shared.open(url) }
    }

    private func beginMaking(deep: Bool, _ result: DownloadJob.Result) {
        self.deep = deep
        making = true
        script = nil
    }

    private func start() {
        busy = true
        error = nil
        job = nil
        status = nil
        localFile = nil
        player = nil
        making = false
        script = nil
        Task {
            defer { busy = false }
            do {
                var current: DownloadJob = try await session.api.post("/tools/download", Input(text: text))
                while current.pending {
                    try await Task.sleep(nanoseconds: 2_000_000_000)
                    current = try await session.api.get("/tools/download/\(current.jobId)")
                }
                if current.result == nil { throw APIError.server(current.error ?? "没有下载成功，请换一条链接。") }
                job = current
                if isVideo { _ = try? await fetchLocal() }
            } catch is CancellationError {
            } catch {
                self.error = session.message(for: error)
            }
        }
    }

    /// 把服务器上的文件取到 App 的临时目录，预览和上传都用它。
    private func fetchLocal() async throws -> URL {
        if let localFile { return localFile }
        guard let job, let result = job.result else { throw APIError.server("还没有下载结果。") }
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent("download-" + job.jobId)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        let target = folder.appendingPathComponent("素材." + result.fileType)
        try await session.download("/tools/download/\(job.jobId)/file", to: target)
        localFile = target
        if isVideo { player = AVPlayer(url: target) }
        return target
    }

    private func save(_ result: DownloadJob.Result) {
        guard let job else { return }
        let panel = NSSavePanel()
        let base = result.title.isEmpty ? "下载素材" : String(result.title.prefix(40))
        panel.nameFieldStringValue = base.replacingOccurrences(of: "/", with: "-") + "." + result.fileType
        guard panel.runModal() == .OK, let target = panel.url else { return }
        status = "正在保存…"
        Task {
            do {
                try await session.download("/tools/download/\(job.jobId)/file", to: target)
                status = "已保存到「\(target.lastPathComponent)」。"
            } catch {
                status = session.message(for: error)
            }
        }
    }

    /// 按所选风格和时长把输入的文案写成口播。
    private func writeScript() {
        guard copyReady else { return }
        writing = true
        error = nil
        script = nil
        let source = copyText.trimmingCharacters(in: .whitespacesAndNewlines)
        Task {
            defer { writing = false }
            do {
                script = try await ToolRunner.run(
                    session.api, submit: "/tools/script", kind: "script",
                    body: ScriptResult.Request(url: nil, text: source, style: style.first, styles: nil, seconds: seconds))
            } catch is CancellationError {
            } catch {
                self.error = session.message(for: error)
            }
        }
    }

    /// 确认后：上传下载的视频，按确认的文案照念生成。
    private func generate(title: String, script: String) {
        guard !submitting else { return }
        submitting = true
        error = nil
        Task {
            defer { submitting = false; status = nil }
            do {
                let options = try await session.loadOptions()
                status = "正在准备视频…"
                let file = try await fetchLocal()
                status = "正在上传视频…"
                let mime = UTType(filenameExtension: file.pathExtension)?.preferredMIMEType ?? "video/mp4"
                let uploaded = try await session.upload(file, filename: file.lastPathComponent, mimeType: mime)
                status = "正在提交生成任务…"
                let formatter = DateFormatter()
                formatter.calendar = Calendar(identifier: .gregorian)
                formatter.locale = Locale(identifier: "en_US_POSIX")
                formatter.dateFormat = "yyyy-MM-dd"
                let created: Job = try await session.api.post("/jobs/upload", UploadJobBody(
                    uploadIds: [uploaded.uploadId], mode: "verbatim", text: script, title: title,
                    date: formatter.string(from: Date()), signoff: true, sourceVolume: options.sourceVolume.defaultValue,
                    duration: options.uploadDurations.last ?? 90,
                    voice: options.voice(options.defaultVoice)?.id ?? options.voices.first?.id ?? "",
                    music: options.music.contains { $0.id == options.defaultMusic } ? options.defaultMusic : (options.music.first?.id ?? ""),
                    bgmVolume: options.bgmVolume.defaultValue))
                session.submitted(created)
            } catch is CancellationError {
            } catch {
                self.error = session.message(for: error)
            }
        }
    }
}

// MARK: - 上传素材生成视频

struct UploadView: View {
    let prefillTitle: String
    let prefillText: String
    var root = false
    @EnvironmentObject private var session: MacSession
    @State private var files: [URL] = []
    @State private var picking = false
    @State private var title = ""
    @State private var text = ""
    @State private var rewrite = true
    @State private var layout = "newsroom"
    @State private var frameFit = "contain"
    @State private var scriptStyle: String?
    @State private var voiceDelivery: String?
    @State private var signoff = true
    @State private var date = Date()
    @State private var duration = 60
    @State private var voice = ""
    @State private var music = ""
    @State private var bgmVolume = 25
    @State private var sourceVolume = 100
    @State private var options: Options?
    @State private var busy = false
    @State private var status: String?
    @State private var error: String?
    @State private var notice: ProcessingNotice?
    @State private var confirming = false
    @State private var didLoadDraft = false
    @State private var uploadedIDs: [URL: String] = [:]

    private var textLimit: Int {
        rewrite ? (options?.uploadLimits.materialChars ?? 6000) : (options?.uploadLimits.scriptChars ?? 800)
    }

    private var trimmedText: String { text.trimmingCharacters(in: .whitespacesAndNewlines) }

    private var problem: String? {
        if files.isEmpty { return "请先选择图片或视频" }
        if trimmedText.count < (rewrite ? 40 : 10) { return rewrite ? "新闻资料至少 40 字" : "口播文案至少 10 字" }
        if trimmedText.count > textLimit { return "文稿超过 \(textLimit) 字" }
        return nil
    }

    private var uploading: Bool { session.uploadStatus.map { $0.failure == nil } ?? false }
    private var ready: Bool { !busy && !uploading && options != nil && problem == nil }

    private var materialColumn: some View {
        VStack(alignment: .leading, spacing: 16) {
            BrandSection("素材（\(files.count)/\(options?.uploadLimits.files ?? 8)）") {
                ForEach(files, id: \.self) { file in
                    HStack {
                        Image(systemName: UTType(filenameExtension: file.pathExtension)?.conforms(to: .movie) == true ? "film" : "photo")
                        Text(file.lastPathComponent).lineLimit(1)
                        Spacer()
                        Button("移除") {
                            files.removeAll { $0 == file }
                            uploadedIDs.removeValue(forKey: file)
                        }.buttonStyle(.link)
                    }
                    if let transfer = session.uploadStatus, let index = transfer.files.firstIndex(of: file) {
                        ProgressView(value: transfer.fractions[index]).tint(Brand.purple)
                    }
                }
                Button("选择视频或图片…") { picking = true }
                    .disabled(files.count >= (options?.uploadLimits.files ?? 8))
                if let limits = options?.uploadLimits {
                    Text("最多 \(limits.files) 个文件；视频不超过 \(limits.videoMb) MB，图片不超过 \(limits.imageMb) MB。")
                        .font(BrandType.caption).foregroundStyle(Brand.inkMuted)
                }
            }
            BrandSection("文稿") {
                BrandSegments(selection: $rewrite, options: [(true, "按材料改写"), (false, "照原文念")])
                TextField("自定义标题（留空自动生成）", text: $title).brandField()
                TextEditor(text: $text)
                    .frame(minHeight: 220)
                    .brandEditor()
                    .accessibilityLabel(rewrite ? "新闻资料或文稿" : "口播文案")
                Text("\(trimmedText.count)/\(textLimit) 字")
                    .font(BrandType.caption)
                    .foregroundStyle(trimmedText.count > textLimit ? Brand.caution : Brand.inkMuted)
                    .frame(maxWidth: .infinity, alignment: .trailing)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private var settingsColumn: some View {
        VStack(alignment: .leading, spacing: 16) {
            BrandSection("成片设置") {
                if let layouts = options?.uploadLayouts, !layouts.isEmpty {
                    Picker("版式", selection: $layout) {
                        ForEach(layouts.filter(\.available)) { Text($0.name).tag($0.id) }
                    }
                    if layout == "fullscreen" {
                        Picker("画面处理", selection: $frameFit) {
                            Text("保留完整画面").tag("contain")
                            Text("裁切铺满").tag("cover")
                        }
                    }
                }
                if rewrite, let styles = options?.scriptStyles, !styles.isEmpty {
                    Picker("文案风格", selection: $scriptStyle) {
                        ForEach(styles) { Text($0.title).tag(Optional($0.id)) }
                    }
                }
                if let deliveries = options?.voiceDeliveries, !deliveries.isEmpty {
                    Picker("口播风格", selection: Binding(
                        get: { voiceDelivery ?? options?.defaultVoiceDelivery(for: rewrite ? scriptStyle : nil) },
                        set: { voiceDelivery = $0 })) {
                        ForEach(deliveries) { Text($0.label).tag(Optional($0.id)) }
                    }
                }
                DatePicker("报道日期", selection: $date, displayedComponents: .date)
                if !rewrite { Toggle("结尾加署名", isOn: $signoff) }
            }
            if let options {
                BrandSection("声音") {
                    if rewrite {
                        Picker("时长", selection: $duration) {
                            ForEach(options.uploadDurations, id: \.self) { Text("\($0) 秒").tag($0) }
                        }
                    }
                    Picker("配音", selection: $voice) { ForEach(options.voices) { Text($0.title).tag($0.id) } }
                    Picker("配乐", selection: $music) { ForEach(options.music) { Text($0.name).tag($0.id) } }
                    Stepper("配乐音量 \(bgmVolume)%", value: $bgmVolume, in: 0...max(1, options.bgmVolume.max), step: 5)
                    Stepper("原声音量 \(sourceVolume)%", value: $sourceVolume, in: 0...max(1, options.sourceVolume.max), step: 10)
                }
            }
        }
    }

    var body: some View {
        VStack(spacing: 0) {
            GeometryReader { geometry in
                HStack(spacing: 0) {
                    BrandColumn { materialColumn }
                    BrandColumn(width: min(460, max(340, geometry.size.width - 421)), tinted: true) {
                        settingsColumn
                    }
                }
                .disabled(busy || uploading)
            }
            Divider()
            VStack(alignment: .leading, spacing: 8) {
                if let failure = error ?? session.uploadStatus?.failure {
                    NoteBox(text: failure, caution: true)
                }
                if let transfer = session.uploadStatus, transfer.failure == nil {
                    ProgressView(value: transfer.progress).tint(Brand.purple)
                    Text("正在上传 · \(Int(transfer.progress * 100))%").font(BrandType.noteStrong)
                }
                HStack(spacing: 12) {
                    if busy { ProgressView().controlSize(.small) }
                    if let message = status ?? problem {
                        Text(message).font(BrandType.note).foregroundStyle(Brand.inkMuted)
                    }
                    Spacer()
                    if uploading { Button("去记录看进度") { session.showRecords() } }
                    if !uploading { Button("保存草稿") { saveDraft(); status = "草稿已保存，可在本次登录期间继续编辑。" } }
                    Button(busy || uploading ? "正在处理…" : "生成视频…") { confirming = true }
                        .buttonStyle(.brandPrimary)
                        .disabled(!ready)
                }
            }
            .padding(.horizontal, Brand.gutter)
            .padding(.vertical, 12)
        }
        .background(Brand.sunken)
        .brandPage("上传素材", subtitle: "用本机素材和文稿制作视频", back: !root)
        .fileImporter(isPresented: $picking, allowedContentTypes: [.movie, .image], allowsMultipleSelection: true) { result in
            switch result {
            case .success(let urls):
                let remaining = max(0, (options?.uploadLimits.files ?? 8) - files.count)
                let additions = urls.filter { !files.contains($0) }
                files.append(contentsOf: additions.prefix(remaining))
                error = additions.count > remaining ? "素材已达上限，只添加了前 \(remaining) 个新文件。" : nil
            case .failure(let failure):
                error = session.message(for: failure)
            }
        }
        .confirmationDialog("确认上传 \(files.count) 个素材并生成视频？", isPresented: $confirming) {
            Button("确认生成") { session.withConsent($notice, error: $error) { submit() } }
            Button("取消", role: .cancel) {}
        }
        .consentGate($notice) { submit() }
        .task { await load() }
    }

    private func load() async {
        if !didLoadDraft {
            didLoadDraft = true
            if prefillTitle.isEmpty, prefillText.isEmpty, let draft = session.uploadDraft {
                files = draft.files
                title = draft.title
                text = draft.text
                rewrite = draft.rewrite
                uploadedIDs = draft.uploadedIDs
            } else {
                title = prefillTitle
                text = prefillText
            }
        }
        guard options == nil else { return }
        do {
            let loaded = try await session.loadOptions()
            duration = loaded.uploadDurations.contains(loaded.defaultDuration) ? loaded.defaultDuration : (loaded.uploadDurations.first ?? 60)
            voice = loaded.voice(loaded.defaultVoice)?.id ?? loaded.voices.first?.id ?? ""
            music = loaded.music.contains { $0.id == loaded.defaultMusic } ? loaded.defaultMusic : (loaded.music.first?.id ?? "")
            bgmVolume = loaded.bgmVolume.defaultValue
            sourceVolume = loaded.sourceVolume.defaultValue
            scriptStyle = loaded.defaultScriptStyle
            options = loaded
        } catch {
            self.error = session.message(for: error)
        }
    }

    private func saveDraft() {
        session.uploadDraft = MacUploadDraft(files: files, title: title, text: text, rewrite: rewrite, uploadedIDs: uploadedIDs)
    }

    private func submit() {
        guard ready, let options else { return }
        busy = true
        error = nil
        saveDraft()
        let scope = session.accountScope
        let token = session.token
        let transferID = UUID()
        let selectedFiles = files
        session.uploadStatus = MacUploadStatus(id: transferID, title: title, files: selectedFiles,
                                               fractions: selectedFiles.map { uploadedIDs[$0] == nil ? 0 : 1 })
        Task {
            defer { busy = false; status = nil }
            do {
                var ids: [String] = []
                for (index, file) in selectedFiles.enumerated() {
                    guard scope == session.accountScope, token == session.token, !Task.isCancelled else { return }
                    status = "正在上传第 \(index + 1) / \(selectedFiles.count) 个：\(file.lastPathComponent)"
                    if let cached = uploadedIDs[file] {
                        ids.append(cached)
                    } else {
                        let mime = UTType(filenameExtension: file.pathExtension)?.preferredMIMEType ?? "application/octet-stream"
                        let uploaded = try await session.upload(file, filename: file.lastPathComponent, mimeType: mime) { fraction in
                            guard session.uploadStatus?.id == transferID, session.uploadStatus?.failure == nil else { return }
                            if let current = session.uploadStatus?.fractions[index], fraction > current {
                                session.uploadStatus?.fractions[index] = fraction
                            }
                        }
                        guard scope == session.accountScope, token == session.token else { return }
                        uploadedIDs[file] = uploaded.uploadId
                        saveDraft()
                        ids.append(uploaded.uploadId)
                    }
                    session.uploadStatus?.fractions[index] = 1
                }
                status = "正在提交生成任务…"
                let formatter = DateFormatter()
                formatter.calendar = Calendar(identifier: .gregorian)
                formatter.locale = Locale(identifier: "en_US_POSIX")
                formatter.dateFormat = "yyyy-MM-dd"
                let job: Job = try await session.api.post("/jobs/upload", UploadJobBody(
                    layout: layout == "fullscreen" ? layout : nil,
                    frameFit: layout == "fullscreen" ? frameFit : nil,
                    scriptStyle: rewrite ? scriptStyle : nil,
                    voiceDelivery: voiceDelivery,
                    uploadIds: ids, mode: rewrite ? "rewrite" : "verbatim",
                    text: trimmedText,
                    title: title.trimmingCharacters(in: .whitespacesAndNewlines),
                    date: formatter.string(from: date), signoff: signoff, sourceVolume: max(0, sourceVolume),
                    duration: rewrite ? duration : (options.uploadDurations.last ?? 90),
                    voice: voice, music: music, bgmVolume: bgmVolume))
                guard scope == session.accountScope, token == session.token else { return }
                files = []
                uploadedIDs = [:]
                session.uploadDraft = nil
                session.uploadStatus = nil
                session.submitted(job)
            } catch {
                guard scope == session.accountScope, token == session.token else { return }
                let message = session.message(for: error)
                if message.contains("素材不存在") || message.contains("已过期") {
                    uploadedIDs = [:]
                    saveDraft()
                }
                self.error = message
                session.uploadStatus?.failure = message
            }
        }
    }
}

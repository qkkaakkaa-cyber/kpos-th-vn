import SwiftUI

// 侧栏里的三个工具：找素材、提取口播、改写风格。

// MARK: - 共用的任务模型（/tools/{kind}/{id}）

struct ToolIssue: Decodable, Hashable {
    let value: String
    let reason: String
}

private struct ToolJob<Result: Decodable>: Decodable {
    let jobId: String
    let state: String
    let result: Result?
    let error: String?
}

enum ToolRunner {
    /// 提交一个文案任务并等它完成。服务器 2 秒问一次，最多等 6 分钟。
    static func run<Body: Encodable, Result: Decodable>(_ api: API, submit path: String, kind: String, body: Body) async throws -> Result {
        let job: ToolJob<Result> = try await api.post(path, body)
        for _ in 0..<180 {
            let response: ToolJob<Result> = try await api.get("/tools/\(kind)/\(job.jobId)")
            if response.state == "done", let result = response.result { return result }
            if response.state == "failed" { throw APIError.server(response.error ?? "生成暂时未完成。") }
            try await Task.sleep(nanoseconds: 2_000_000_000)
        }
        throw APIError.server("生成时间过长，请稍后重试。")
    }
}

/// 风格选择：全部列出，不隐藏。single 为 true 时只能选一个。
struct StyleChips: View {
    let styles: [ScriptStyleOption]
    @Binding var chosen: [String]
    var limit = 3
    var single = false

    var body: some View {
        FlowLayout(spacing: 8, lineSpacing: 8) {
            ForEach(styles) { preset in
                let on = chosen.contains(preset.id)
                Button { toggle(preset.id) } label: {
                    HStack(spacing: 4) {
                        if on && !single { Image(systemName: "checkmark").font(BrandType.captionStrong) }
                        Text(preset.title).font(BrandType.bodyStrong)
                    }
                    .foregroundStyle(on ? Color.white : Brand.deep)
                    .padding(.horizontal, 16)
                    .frame(height: 38)
                    .background(on ? Brand.purple : Brand.soft, in: Capsule())
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .help(preset.mediaReference.map { "参考 " + $0 } ?? "")
            }
        }
    }

    private func toggle(_ id: String) {
        if single {
            chosen = [id]
        } else if chosen.contains(id) {
            chosen.removeAll { $0 == id }
        } else if chosen.count < limit {
            chosen.append(id)
        }
    }
}

/// 一篇写好的稿：风格标签、标题、正文、核对提示和复制按钮。
struct DraftCard<Extra: View>: View {
    let tag: String
    let detail: String
    let title: String
    let text: String
    var footer = ""
    var issues: [ToolIssue] = []
    @ViewBuilder let extra: Extra
    @State private var copied = ""

    var body: some View {
        BrandSection {
            HStack {
                BrandTag(text: tag)
                Spacer()
                Text(detail).font(BrandType.caption).foregroundStyle(Brand.inkMuted)
            }
            Text(title).font(BrandType.heading).foregroundStyle(Brand.ink).textSelection(.enabled)
            if !text.isEmpty { Text(text).font(BrandType.reading).lineSpacing(8).textSelection(.enabled) }
            if !footer.isEmpty { Text(footer).font(BrandType.note).foregroundStyle(Brand.inkMuted) }
            ForEach(issues, id: \.self) { issue in
                NoteBox(text: "请核对 \(issue.value)：\(issue.reason)", caution: true)
            }
            HStack {
                Button(copied == "t" ? "已复制" : "复制标题") { Clipboard.copy(title); copied = "t" }
                if !text.isEmpty {
                    Button(copied == "b" ? "已复制" : "复制正文") { Clipboard.copy(text); copied = "b" }
                }
                Button(copied == "a" ? "已复制" : "复制全文") {
                    Clipboard.copy([title, text, footer].filter { !$0.isEmpty }.joined(separator: "\n\n"))
                    copied = "a"
                }
                extra
            }
        }
    }
}

// MARK: - 找素材：找报道 → 核对链条 → 写稿选风格 → 发出去

private struct Discovery: Decodable {
    let events: [BrainItem]
    let reports: [BrainSource]
    let terms: [String]
    let expanded: Bool
    struct Query: Encodable { let text: String; let expand: Bool }
}

private struct SourceDraft: Decodable {
    struct Link: Decodable, Identifiable {
        let id: Int
        let title: String
        let outlet: String
        let url: String
        let date: String?
        let facebook: Bool?
    }
    struct Step: Decodable, Identifiable {
        let key: String
        let label: String
        let value: String
        let sources: Int
        let state: String      // ok / conflict / missing
        let note: String
        var id: String { key }
    }
    let chain: [Step]
    let title: String
    let text: String
    let style: String
    let signoff: String
    let chars: Int
    let check: [ToolIssue]
    let sources: [Link]
    let unread: [Link]
    struct Request: Encodable { let text: String; let sourceIds: [Int]; let style: String }
}

private struct RestyleResult: Decodable {
    struct Variant: Decodable, Identifiable {
        let style: String
        let title: String
        let text: String
        let check: [ToolIssue]
        let changes: [String]?
        let chars: Int?
        let sourceChars: Int?
        var id: String { style }
    }
    let variants: [Variant]
    struct Request: Encodable {
        let text: String
        let styles: [String]
        let form: String
        var instruction: String? = nil
        var targetChars: Int? = nil
    }
}

private struct PlatformCopy: Decodable {
    let platform: String
    let title: String
    let text: String
    let tags: [String]
    let chars: Int
    let check: [ToolIssue]
    struct Request: Encodable { let platform: String; let title: String; let text: String }
}

struct DiscoverToolView: View {
    /// 从别处带来的文字（下载页的深度搜索）。
    var prefill = ""
    /// 从侧栏打开是栏目首页；从别的页面推入时带返回。
    var root = true
    @EnvironmentObject private var session: MacSession
    @State private var step = 0
    @State private var plan = ""
    @State private var expand = true
    @State private var busy = false
    @State private var status = ""
    @State private var found: Discovery?
    @State private var picked: Set<Int> = []
    @State private var draft: SourceDraft?
    @State private var style = ["standard"]
    @State private var versions: [String: RestyleResult.Variant] = [:]
    @State private var chosenStyle: String?
    @State private var copies: [String: PlatformCopy] = [:]
    @State private var error: String?
    @State private var notice: ProcessingNotice?
    @State private var pending: (() -> Void)?

    private var trimmed: String { plan.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var canCompose: Bool { session.options?.editorToolsAdvanced == true }
    private var styles: [ScriptStyleOption] { session.options?.scriptStyles ?? [] }
    private var currentStyle: String { style.first ?? "standard" }
    private func styleName(_ id: String) -> String { styles.first { $0.id == id }?.title ?? id }

    /// 当前风格下的标题和正文：标准稿来自成稿任务，其他风格来自改写。
    private var current: (title: String, text: String, issues: [ToolIssue])? {
        guard let draft else { return nil }
        if currentStyle == draft.style { return (title: draft.title, text: draft.text, issues: draft.check) }
        guard let version = versions[currentStyle] else { return nil }
        return (title: version.title, text: version.text, issues: version.check)
    }

    var body: some View {
        GeometryReader { geometry in
        HStack(spacing: 0) {
            BrandColumn(width: canCompose ? 370 : nil) {
                StepTitle(number: 1, title: "找报道")
                if let error { NoteBox(text: error, caution: true) }
                if busy {
                    HStack { ProgressView().controlSize(.small); Text(status).font(BrandType.body).foregroundStyle(Brand.inkMuted) }
                }
                search
            }
            if canCompose {
                if geometry.size.width + Brand.sidebarWidth < 1280 {
                    BrandColumn(tinted: true) {
                        StepTitle(number: 2, title: "核对链条")
                        chain
                        draftColumn
                    }
                } else {
                    BrandColumn(width: 330, tinted: true) {
                        StepTitle(number: 2, title: "核对链条")
                        chain
                    }
                    BrandColumn {
                        draftColumn
                    }
                }
            }
        }
        }
        .brandPage("找素材", subtitle: canCompose ? "发一条新闻或案件 → 找出报道 → 核对并写稿" : "按新闻或案件查找相关报道和事件", back: !root)
        .consentGate($notice) { pending?() }
        .onChange(of: style) { _, _ in loadVersion() }
        .onAppear { if plan.isEmpty { plan = prefill } }
    }

    @ViewBuilder private var draftColumn: some View {
        StepTitle(number: 3, title: "新闻稿 · 选风格")
        article
        if chosenStyle != nil {
            StepTitle(number: 4, title: "发出去")
            publish
        }
    }

    private func guarded(_ action: @escaping () -> Void) {
        pending = action
        session.withConsent($notice, error: $error, action)
    }

    // 1 找报道
    @ViewBuilder private var search: some View {
        BrandSection("新闻或案件") {
            TextEditor(text: $plan).frame(minHeight: 96).brandEditor()
            Toggle("同时用泰语关键词找", isOn: $expand)
            Button { guarded { find() } } label: { Text("找报道").wide() }
                .buttonStyle(.brandPrimaryLarge)
                .disabled(busy || !(4...4000).contains(trimmed.count))
        }
        if let found {
            if found.events.isEmpty && found.reports.isEmpty {
                NoteBox(text: "采集库里暂没找到相关报道。可以补充时间、地点或机构名再找。", caution: true)
            }
            let facebook = found.reports.filter { $0.facebook == true }
            let media = found.reports.filter { $0.facebook != true }
            if !facebook.isEmpty {
                Text("① Facebook 监控主页 · \(facebook.count) 条").font(BrandType.section).foregroundStyle(Brand.deep)
                ForEach(facebook) { pickRow($0) }
            }
            if !media.isEmpty {
                Text("② 新闻大脑 · \(media.count) 条报道").font(BrandType.section).foregroundStyle(Brand.deep)
                ForEach(media) { pickRow($0) }
            }
            if !found.events.isEmpty {
                Text("相关事件").font(BrandType.section).foregroundStyle(Brand.deep)
                ForEach(found.events) { item in
                    BrandRow(value: BrainOpen(id: item.id, title: item.title)) {
                        Text(item.title).font(BrandType.bodyStrong).foregroundStyle(Brand.ink)
                    }
                }
            }
            if canCompose && !found.reports.isEmpty {
                Button { guarded { compose() } } label: { Text("用勾选的 \(picked.count) 条核对并写稿").wide() }
                    .buttonStyle(.brandPrimaryLarge)
                    .disabled(busy || picked.isEmpty || picked.count > 12)
                Text("勾选 1 到 12 条。先读这些报道的正文，核对前因、经过和最新进展，再按中文社标准写稿。")
                    .font(BrandType.caption).foregroundStyle(Brand.inkMuted)
            }
        }
    }

    @ViewBuilder private func pickRow(_ source: BrainSource) -> some View {
        if canCompose {
            let on = picked.contains(source.id)
            HStack(spacing: 12) {
                Button {
                    if on { picked.remove(source.id) } else { picked.insert(source.id) }
                } label: {
                    Image(systemName: on ? "checkmark.square.fill" : "square")
                        .font(.system(size: 20)).foregroundStyle(on ? Brand.purple : Brand.inkMuted)
                }
                .buttonStyle(.plain)
                SourceRow(source: source)
            }
        } else {
            SourceRow(source: source)
        }
    }

    // 2 核对链条
    @ViewBuilder private var chain: some View {
        if let draft {
            BrandSection("事件链条 · 依据 \(draft.sources.count) 条读到正文的来源") {
                ForEach(draft.chain) { item in
                    HStack(alignment: .top, spacing: 10) {
                        Image(systemName: item.state == "ok" ? "checkmark.circle.fill" : "exclamationmark.circle.fill")
                            .foregroundStyle(item.state == "ok" ? Brand.accent : Brand.caution)
                        VStack(alignment: .leading, spacing: 3) {
                            HStack {
                                Text(item.label).font(BrandType.bodyStrong)
                                Spacer()
                                Text(item.state == "missing" ? "来源没有提到" : "\(item.sources) 条来源")
                                    .font(BrandType.caption).foregroundStyle(Brand.inkMuted)
                            }
                            if !item.value.isEmpty {
                                Text(item.value).font(BrandType.body)
                                    .foregroundStyle(item.state == "ok" ? Brand.ink : Brand.caution).textSelection(.enabled)
                            }
                            if item.state == "conflict" {
                                Text("说法不一：" + item.note).font(BrandType.caption).foregroundStyle(Brand.caution)
                            } else if item.state == "missing" {
                                Text("稿子里不写，不补空话").font(BrandType.caption).foregroundStyle(Brand.caution)
                            }
                        }
                    }
                    .padding(.vertical, 3)
                }
            }
            if !draft.unread.isEmpty {
                NoteBox(text: "有 \(draft.unread.count) 条来源读不到正文，没有用上：" + draft.unread.map(\.title).joined(separator: "；"), caution: true)
            }
        } else {
            Text("在左边找报道、勾选来源后，这里列出时间地点、人物、起因、经过、调查处理、金额、最新进展和当事人回应，标出说法不一和来源没提到的。")
                .font(BrandType.body).foregroundStyle(Brand.inkMuted)
        }
    }

    // 3 写稿选风格
    @ViewBuilder private var article: some View {
        if let draft {
            BrandSection("风格 · 全部列出，点一个换一种写法") {
                StyleChips(styles: styles, chosen: $style, single: true)
            }
            if let current {
                DraftCard(tag: styleName(currentStyle), detail: "\(current.text.count) 字 · 依据 \(draft.sources.count) 条来源",
                          title: current.title, text: current.text, footer: draft.signoff, issues: current.issues) {
                    EmptyView()
                }
                Button("选定「\(styleName(currentStyle))」，下一步") { chosenStyle = currentStyle; copies = [:]; step = 3 }
                    .buttonStyle(.brandPrimaryLarge)
            }
            if current == nil && !busy {
                Button("写「\(styleName(currentStyle))」这一版") { guarded { loadVersion() } }
            }
            BrandSection("来源和核对记录 · 只给编辑看，不进正文") {
                ForEach(draft.sources) { source in
                    NavigationLink(value: ArticleRoute(url: source.url, title: source.title)) {
                        Text([source.date ?? "", source.facebook == true ? "Facebook 主页" : source.outlet, source.title]
                            .filter { !$0.isEmpty }.joined(separator: "  "))
                    }
                    .buttonStyle(.link)
                }
            }
        } else {
            Text("核对完成后，这里是按中文社标准写好的新闻稿，上面一排风格可以切换比较。")
                .font(BrandType.body).foregroundStyle(Brand.inkMuted)
        }
    }

    // 4 发出去
    @ViewBuilder private var publish: some View {
        if let draft, let chosenStyle, let current {
            BrandSection("已选定 · \(styleName(chosenStyle))") {
                Text(current.title).font(BrandType.rowTitle)
                HStack {
                    NavigationLink("制作视频", value: UploadRoute(title: current.title, text: current.text))
                        .buttonStyle(.brandPrimary)
                    Button("复制完整版") {
                        Clipboard.copy([current.title, current.text, draft.signoff].joined(separator: "\n\n"))
                    }
                }
                Text("制作视频会带着这篇稿去上传素材页，在那里选素材、确认后再生成。")
                    .font(BrandType.caption).foregroundStyle(Brand.inkMuted)
            }
            ForEach([("xiaohongshu", "小红书"), ("channels", "视频号"), ("douyin", "抖音")], id: \.0) { platform in
                if let copy = copies[platform.0] {
                    DraftCard(tag: platform.1, detail: "\(copy.chars) 字", title: copy.title, text: copy.text,
                              footer: copy.tags.map { "#" + $0 }.joined(separator: " "), issues: copy.check) { EmptyView() }
                } else {
                    BrandSection {
                        HStack {
                            Text(platform.1).font(BrandType.bodyStrong)
                            Spacer()
                            Button("写这一版") { guarded { writeCopy(platform.0, title: current.title, text: current.text) } }
                                .disabled(busy)
                        }
                    }
                }
            }
        } else {
            NoteBox(text: "先在第 3 步选定一个风格。")
        }
    }

    private func run(_ message: String, _ work: @escaping () async throws -> Void) {
        guard !busy else { return }
        busy = true
        status = message
        error = nil
        Task {
            defer { busy = false }
            do { try await work() } catch is CancellationError {} catch { self.error = session.message(for: error) }
        }
    }

    private func find() {
        run("正在找报道…") {
            let result: Discovery = try await session.api.post("/brain/discover", Discovery.Query(text: trimmed, expand: expand))
            found = result
            // 默认勾上排在前面的几条，编辑再增减。
            picked = Set(result.reports.prefix(5).map(\.id))
            draft = nil
            versions = [:]
        }
    }

    private func compose() {
        let ids = (found?.reports ?? []).map(\.id).filter { picked.contains($0) }
        run("正在读来源、核对链条并写稿，通常要一两分钟…") {
            let result: SourceDraft = try await ToolRunner.run(
                session.api, submit: "/brain/draft", kind: "brain-draft",
                body: SourceDraft.Request(text: trimmed, sourceIds: ids, style: "standard"))
            draft = result
            versions = [:]
            style = [result.style]
            step = 1
        }
    }

    /// 换风格：用已核对的标准稿改写，事实不变。写过的风格不重复请求。
    private func loadVersion() {
        guard let draft, currentStyle != draft.style, versions[currentStyle] == nil else { return }
        let wanted = currentStyle
        run("正在换成「\(styleName(wanted))」…") {
            let result: RestyleResult = try await ToolRunner.run(
                session.api, submit: "/tools/restyle", kind: "restyle",
                body: RestyleResult.Request(text: draft.text, styles: [wanted], form: "article"))
            if let variant = result.variants.first { versions[wanted] = variant }
        }
    }

    private func writeCopy(_ platform: String, title: String, text: String) {
        run("正在写平台文案…") {
            let result: PlatformCopy = try await ToolRunner.run(
                session.api, submit: "/tools/platform", kind: "platform",
                body: PlatformCopy.Request(platform: platform, title: title, text: text))
            copies[platform] = result
        }
    }
}

// MARK: - 提取口播、改写风格

struct ScriptResult: Decodable {
    struct Item: Decodable, Identifiable {
        let style: String
        let title: String
        let script: String
        let seconds: Int
        let check: [ToolIssue]
        var id: String { style }
    }
    let title: String?
    let script: String?
    let seconds: Int?
    let source: String?
    let check: [ToolIssue]?
    /// 新服务器按所选风格逐篇列出；旧服务器只有上面那一篇。
    let scripts: [Item]?
    struct Request: Encodable {
        var url: String?
        var text: String?
        var style: String?
        var styles: [String]?
        var seconds: Int
    }
}

struct EditorToolView: View {
    enum Kind: String { case script, restyle }
    let kind: Kind

    @EnvironmentObject private var session: MacSession
    @State private var text = ""
    @State private var useLink = false
    @State private var preset = 60
    @State private var custom = ""
    @State private var choices: [String] = []
    @State private var form = "article"
    @State private var instruction = ""
    @State private var shorten = false
    @State private var target = "150"
    @State private var busy = false
    @State private var scripts: ScriptResult?
    @State private var variants: [RestyleResult.Variant] = []
    @State private var error: String?
    @State private var notice: ProcessingNotice?

    private var advanced: Bool { session.options?.editorToolsAdvanced == true }
    private var styles: [ScriptStyleOption] { session.options?.scriptStyles ?? [] }
    private var trimmed: String { text.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var isLink: Bool { kind == .script && useLink }
    /// 口播秒数：预设 30/60/90，或自己填 15 到 180。
    private var seconds: Int? {
        guard preset == 0 else { return preset }
        guard let value = Int(custom.trimmingCharacters(in: .whitespaces)), (15...180).contains(value) else { return nil }
        return value
    }
    private var targetChars: Int? {
        guard shorten else { return nil }
        guard let value = Int(target.trimmingCharacters(in: .whitespaces)), (50...950).contains(value) else { return nil }
        return value
    }
    private var ready: Bool {
        let minimum = kind == .script ? (isLink ? 8 : 10) : 12
        guard !busy, trimmed.count >= minimum, trimmed.count <= 8000, !choices.isEmpty else { return false }
        if kind == .script { return seconds != nil }
        return !shorten || targetChars != nil
    }
    private func styleName(_ id: String) -> String { styles.first { $0.id == id }?.title ?? id }

    var body: some View {
        HStack(spacing: 0) {
            BrandColumn(width: kind == .script ? 440 : 480) {
                if kind == .script {
                    BrandSegments(selection: $useLink, options: [(false, "粘贴文章"), (true, "文章链接")])
                    StepTitle(title: "文章", detail: "泰语或中文都可以")
                } else {
                    StepTitle(title: "你的文案", detail: "完整的一篇 · \(trimmed.count) 字")
                }
                if isLink {
                    TextField("https://…", text: $text).brandField()
                } else {
                    TextEditor(text: $text).frame(minHeight: 220).brandEditor()
                }
                if kind == .script {
                    StepTitle(title: "口播时长", detail: advanced ? "可以自己填秒数" : "")
                    HStack {
                        BrandSegments(selection: $preset,
                                      options: [(30, "30 秒"), (60, "60 秒"), (90, "90 秒")] + (advanced ? [(0, "自己填")] : []))
                        if preset == 0 {
                            TextField("43", text: $custom).brandField().frame(width: 76)
                            Text("秒").font(BrandType.body).foregroundStyle(Brand.inkMuted)
                        }
                    }
                    if preset == 0 {
                        Text("填 15 到 180 秒。口播按这个时长写成完整的一篇，不是把长稿截断。")
                            .font(BrandType.body).foregroundStyle(Brand.inkMuted)
                    }
                } else {
                    StepTitle(title: "怎么改")
                    if advanced {
                        HStack {
                            Toggle("缩短", isOn: $shorten).toggleStyle(.checkbox)
                            if shorten {
                                Text("到")
                                TextField("150", text: $target).brandField().frame(width: 84)
                                Text("字以内").foregroundStyle(Brand.inkMuted)
                            }
                        }
                    }
                    HStack {
                        Text("改成")
                        BrandSegments(selection: $form, options: [("article", "图文正文"), ("script", "口播"), ("headline", "短标题")])
                    }
                    if advanced {
                        TextField("还有什么要求（可不填），例如：第一句先说抓到人了", text: $instruction, axis: .vertical)
                            .lineLimit(2...4).brandField()
                    }
                }
                StepTitle(title: "风格", detail: kind == .script && !advanced ? "选择一种" : "最多选 3 种")
                StyleChips(styles: styles, chosen: $choices, single: kind == .script && !advanced)
                Button { session.withConsent($notice, error: $error) { submit() } } label: {
                    Text(busy ? "正在生成…" : (kind == .script ? "提取口播" : "按我的文案改")).wide()
                }
                .buttonStyle(.brandPrimaryLarge)
                .disabled(!ready)
                if let error { NoteBox(text: error, caution: true) }
            }
            BrandColumn(tinted: true) {
                if busy {
                    HStack { ProgressView().controlSize(.small); Text("正在写，通常不到一分钟…").foregroundStyle(Brand.inkMuted) }
                }
                if let scripts {
                    if let items = scripts.scripts, !items.isEmpty {
                        StepTitle(title: "口播", detail: "\(items.count) 篇，每种风格都是完整的一篇")
                        ForEach(items) { item in
                            DraftCard(tag: styleName(item.style), detail: "预计 \(item.seconds) 秒", title: item.title, text: item.script,
                                      footer: scripts.source.map { $0.isEmpty ? "" : "来源：" + $0 } ?? "", issues: item.check) {
                                NavigationLink("用它做视频", value: UploadRoute(title: item.title, text: item.script))
                            }
                        }
                    } else if let title = scripts.title, let script = scripts.script {
                        StepTitle(title: "口播")
                        DraftCard(tag: styleName(choices.first ?? "standard"), detail: scripts.seconds.map { "预计 \($0) 秒" } ?? "",
                                  title: title, text: script, issues: scripts.check ?? []) {
                            NavigationLink("用它做视频", value: UploadRoute(title: title, text: script))
                        }
                    }
                }
                if !variants.isEmpty { StepTitle(title: "改好的文案", detail: "\(variants.count) 篇") }
                ForEach(variants) { variant in
                    DraftCard(tag: styleName(variant.style),
                              detail: variant.sourceChars.map { "\($0) 字 → \(variant.chars ?? variant.text.count) 字" } ?? "\(variant.text.count) 字",
                              title: variant.title, text: variant.text, issues: variant.check) {
                        NavigationLink("用它做视频", value: UploadRoute(title: variant.title, text: variant.text))
                    }
                    if let changes = variant.changes, !changes.isEmpty {
                        BrandSection("改了什么") {
                            ForEach(changes, id: \.self) { Text("· " + $0).font(BrandType.body) }
                        }
                    }
                }
                if scripts == nil && variants.isEmpty && !busy {
                    Text(kind == .script ? "生成的口播会显示在这里。" : "改好的文案会显示在这里。")
                        .font(BrandType.body).foregroundStyle(Brand.inkMuted)
                }
            }
        }
        .brandPage(kind == .script ? "提取口播" : "改写风格",
                   subtitle: kind == .script ? "给一段文章，泰语或中文都行，出各种风格的完整口播" : "给一篇完整的文案，说怎么改，按你的文案改",
                   back: false)
        .consentGate($notice) { submit() }
        .task {
            if choices.isEmpty, let first = session.options?.defaultScriptStyle { choices = [first] }
        }
    }

    private func submit() {
        guard ready else { return }
        busy = true
        error = nil
        scripts = nil
        variants = []
        Task {
            defer { busy = false }
            do {
                if kind == .script {
                    scripts = try await ToolRunner.run(
                        session.api, submit: "/tools/script", kind: "script",
                        body: ScriptResult.Request(url: isLink ? trimmed : nil, text: isLink ? nil : trimmed,
                                                   style: choices.first, styles: advanced ? choices : nil, seconds: seconds ?? 60))
                } else {
                    let wish = instruction.trimmingCharacters(in: .whitespacesAndNewlines)
                    let result: RestyleResult = try await ToolRunner.run(
                        session.api, submit: "/tools/restyle", kind: "restyle",
                        body: RestyleResult.Request(text: trimmed, styles: choices, form: form,
                                                    instruction: wish.isEmpty ? nil : wish, targetChars: targetChars))
                    variants = result.variants
                }
            } catch is CancellationError {
            } catch {
                self.error = session.message(for: error)
            }
        }
    }
}

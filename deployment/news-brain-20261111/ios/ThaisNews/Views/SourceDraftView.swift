import SwiftUI
import UIKit

// 找素材的后三步：核对链条 → 写稿选风格 → 发出去。
// 来源由编辑在「找素材」里勾选；这里只用读得到正文的来源，读不到的会列出来。

struct DraftIssue: Codable, Hashable {
    let value: String
    let reason: String
}

struct SourceDraft: Codable {
    struct Link: Codable, Identifiable {
        let id: Int
        let title: String
        let outlet: String
        let url: String
        let date: String?
        let facebook: Bool?
        let cited: Bool?
    }
    struct Step: Codable, Identifiable {
        let key: String
        let label: String
        let value: String
        let sources: Int
        let state: String      // ok / conflict / missing
        let note: String
        var id: String { key }
    }
    struct Moment: Codable, Hashable {
        let date: String
        let event: String
        let sourceIds: [Int]
    }
    let chain: [Step]
    let title: String
    let text: String
    let style: String
    let signoff: String
    let check: [DraftIssue]
    let sources: [Link]
    let unread: [Link]
    let timeline: [Moment]?
    let searchEmpty: Bool?

    var toolResult: ToolResult {
        ToolResult(title: title, script: text, seconds: nil, source: signoff, sourceUrl: nil,
                   check: check.map { ToolIssue(value: $0.value, reason: $0.reason) },
                   variants: nil, scripts: nil)
    }
}

private struct DraftRequest: Encodable {
    var text: String? = nil
    var sourceIds: [Int]? = nil
    let style: String
    let stage: String
    var reviewId: String? = nil
    var research: Bool? = nil
}

private struct StyleVersion: Decodable {
    struct Variant: Decodable {
        let style: String
        let title: String
        let text: String
        let check: [DraftIssue]
    }
    let variants: [Variant]
}

private struct StyleRequest: Encodable {
    let text: String
    let styles: [String]
    let form: String
}

private struct PlatformCopy: Decodable {
    let title: String
    let text: String
    let tags: [String]
    let check: [DraftIssue]
    let publicationChars: Int?
}

private struct PlatformRequest: Encodable {
    let platform: String
    let title: String
    let text: String
}

private struct DraftJob<Result: Decodable>: Decodable {
    let jobId: String
    let state: String
    let result: Result?
    let error: String?
    let stage: String?
}

struct SourceDraftView: View {
    let topic: String
    let sourceIDs: [Int]
    var automatic = false
    var savedDraft: SourceDraft? = nil

    @EnvironmentObject private var session: AppSession
    @State private var draft: SourceDraft?
    @State private var style = "standard"
    @State private var versions: [String: StyleVersion.Variant] = [:]
    @State private var stage = 2
    @State private var reviewID: String?
    @State private var reviewed: SourceDraft?
    @State private var editing = false
    @State private var edited: [String: String] = [:]
    @Environment(\.dismiss) private var dismiss
    @State private var copies: [String: PlatformCopy] = [:]
    @State private var busy = false
    @State private var status = ""
    @State private var error: String?
    @State private var toast: String?
    @State private var notice: ProcessingNotice?
    @State private var videoDraft: GenerationDraft?
    @State private var videoSourceID: Int?

    private var styles: [ScriptStyleOption] { session.options?.scriptStyles ?? [] }
    private func styleName(_ id: String) -> String { styles.first { $0.id == id }?.title ?? id }
    private let platforms = [("xiaohongshu", "小红书"), ("channels", "视频号"), ("douyin", "抖音完整版")]

    private var currentTitle: String? {
        guard let draft else { return nil }
        return style == draft.style ? draft.title : versions[style]?.title
    }
    private var currentText: String? {
        guard let draft else { return nil }
        return edited[style] ?? (style == draft.style ? draft.text : versions[style]?.text)
    }
    private var currentIssues: [DraftIssue] {
        guard let draft else { return [] }
        return style == draft.style ? draft.check : (versions[style]?.check ?? [])
    }

    var body: some View {
        EditorToolScreen(title: automatic ? "查证与成稿" : stage == 2 ? "核对链条" : (stage == 3 ? "新闻稿" : "发出去"),
                         subtitle: !automatic && stage == 2 ? "核对所选来源的事实和有出入的地方" : "",
                         backTitle: savedDraft != nil ? "记录" : stage == 2 ? "找素材" : (stage == 3 ? "核对链条" : "新闻稿"),
                         onBack: {
            if stage == 2 { dismiss() }
            else { stage -= 1; error = nil }
        }) {
            if !automatic { SourceFlowSteps(active: stage) }
            if busy { ProgressView(status) }
            if let error { Text(error).foregroundStyle(Theme.cautionInk) }
            switch stage {
            case 2:
                if automatic {
                    if let draft = draft ?? savedDraft {
                        researchResult(draft)
                    } else if !busy && error != nil {
                        Button("重试联网查稿") { Task { await compose() } }.buttonStyle(PrimaryButtonStyle())
                    }
                } else { reviewSection }
            case 3: draftSection
            default: publishSection
            }
        }
        .id(stage)
        .toast($toast)
        .sheet(item: $videoDraft) { item in
            GenerateSheet(draft: item, newsroom: session.newsroom) { job in
                videoDraft = nil
                session.submitted(job)
            }
        }
        .sheet(item: $notice) { item in
            ProcessingConsentView(notice: item) { Task { await compose() } }
        }
        .task { if reviewed == nil && savedDraft == nil { await compose() } }
    }

    @ViewBuilder private func researchResult(_ draft: SourceDraft) -> some View {
        Text("来龙去脉").font(NewsFonts.headline)
        ForEach(draft.timeline ?? [], id: \.self) { moment in
            VStack(alignment: .leading, spacing: 5) {
                Text(moment.date).font(NewsFonts.subheadline.weight(.semibold))
                Text(moment.event).textSelection(.enabled)
                ForEach(draft.sources.filter { moment.sourceIds.contains($0.id) }) { source in
                    if let url = URL(string: source.url) { Link(source.outlet, destination: url).font(NewsFonts.caption) }
                }
            }
        }
        if draft.timeline?.isEmpty != false {
            ForEach(draft.chain.filter { !$0.value.isEmpty }) { row in
                Text(row.label).font(NewsFonts.subheadline.weight(.semibold))
                Text(row.value).textSelection(.enabled)
            }
        }
        ForEach(draft.chain.filter { $0.state == "conflict" && !$0.note.isEmpty }) { row in
            Text(row.label + " · " + row.note).foregroundStyle(Theme.cautionInk)
        }
        Text("泰国中文社新闻稿").font(NewsFonts.headline)
        Text(draft.title).font(NewsFonts.headline).textSelection(.enabled)
        Text(draft.text).textSelection(.enabled)
        Text(draft.signoff).font(NewsFonts.caption)
        ForEach(draft.check, id: \.self) { issue in
            Text("请核对 \(issue.value)：\(issue.reason)").foregroundStyle(Theme.cautionInk)
        }
        videoEntries(draft, title: draft.title, text: draft.text)
        Button("复制全文") { copy([draft.title, draft.text, draft.signoff].joined(separator: "\n\n")) }
            .buttonStyle(SoftButtonStyle())
        Text("报道与素材来源").font(NewsFonts.headline)
        if draft.searchEmpty == true {
            Text("联网搜索未返回新来源，以下按已读取的报道整理。").font(NewsFonts.caption)
        }
        ForEach(draft.sources + draft.unread) { source in
            if let url = URL(string: source.url) {
                Link(destination: url) {
                    VStack(alignment: .leading, spacing: 5) {
                        Text(source.title)
                        Text(source.outlet + (draft.unread.contains { $0.id == source.id } ? " · 正文未读取，供人工核对" :
                                              source.cited == true ? " · 已引用" : " · 已读取正文"))
                            .font(NewsFonts.caption)
                    }
                }
            }
            if source.facebook == true && session.options?.downloadTools == true {
                NavigationLink("带到下载素材") {
                    DownloadToolView(backTitle: "查证与成稿", initialLink: source.url)
                }.buttonStyle(SoftButtonStyle())
            }
        }
    }

    @ViewBuilder private func videoEntries(_ draft: SourceDraft, title: String, text: String) -> some View {
        let candidates = draft.sources.filter { $0.facebook != true && $0.cited != false }
        if let source = candidates.first(where: { $0.id == videoSourceID }) ?? candidates.first {
            if candidates.count > 1 && (session.supports(.quick) || session.supports(.deep)) {
                Picker("剪辑使用的报道", selection: Binding(
                    get: { videoSourceID ?? source.id }, set: { videoSourceID = $0 }
                )) {
                    ForEach(candidates) { item in Text(item.outlet + " · " + item.title).tag(item.id) }
                }
            }
            if session.supports(.quick) {
                videoButton("生成快讯", source: source, title: title, text: text, deep: false)
                    .buttonStyle(PrimaryButtonStyle())
            }
            if session.supports(.deep), session.options?.briefVideo == true {
                videoButton("1分钟看懂", source: source, title: title, text: text, deep: false, brief: true)
                    .buttonStyle(SoftButtonStyle())
            }
            if session.supports(.deep) {
                videoButton("深度解析", source: source, title: title, text: text, deep: true)
                    .buttonStyle(SoftButtonStyle())
            }
        }
        if session.supports(.upload) {
            NavigationLink("手工剪辑") {
                MakeVideoView(seed: MakeVideoSeed(backTitle: "新闻稿", title: title, material: text))
            }.buttonStyle(SoftButtonStyle())
        }
    }

    @ViewBuilder private var reviewSection: some View {
        if let reviewed {
            VStack(alignment: .leading, spacing: 12) {
                ForEach(reviewed.chain) { item in
                    VStack(alignment: .leading, spacing: 4) {
                        HStack {
                            Label(item.label, systemImage: item.state == "ok" ? "checkmark.circle.fill" : "exclamationmark.circle.fill")
                                .font(NewsFonts.subheadline.weight(.semibold))
                                .foregroundStyle(item.state == "ok" ? Theme.accentInk : Theme.cautionInk)
                            Spacer()
                            Text(item.state == "missing" ? "来源未提及" : "\(item.sources) 条来源")
                                .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                        }
                        if !item.value.isEmpty { Text(item.value).textSelection(.enabled) }
                        if item.state == "conflict" {
                            Text("说法不一：" + item.note).font(NewsFonts.caption).foregroundStyle(Theme.cautionInk)
                        }
                    }
                    if item.id != reviewed.chain.last?.id { Divider() }
                }
                if !reviewed.unread.isEmpty {
                    Text("有 \(reviewed.unread.count) 条来源读不到正文：" + reviewed.unread.map(\.title).joined(separator: "；"))
                        .font(NewsFonts.caption).foregroundStyle(Theme.cautionInk)
                }
            }.padding(14).editorToolBorder()
            Button("回去再加来源") { dismiss() }.buttonStyle(SoftButtonStyle())
            Button("按中文社标准写新闻稿") {
                stage = 3
                if draft == nil { Task { await writeStandard() } }
            }.buttonStyle(PrimaryButtonStyle()).disabled(busy)
        } else if !busy && error != nil {
            Button("重新核对") { Task { await compose() } }.buttonStyle(PrimaryButtonStyle())
        }
    }

    @ViewBuilder private var draftSection: some View {
        if let draft {
            Text("风格 · 点一个换一种写法").font(NewsFonts.subheadline.weight(.semibold))
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 104))], spacing: 8) {
                ForEach(styles) { preset in
                    Button(preset.title) { pick(preset.id) }
                        .buttonStyle(.plain)
                        .font(NewsFonts.caption.weight(.semibold))
                        .lineLimit(1).minimumScaleFactor(0.8)
                        .foregroundStyle(style == preset.id ? Theme.onBrand : Theme.brandDeep)
                        .frame(maxWidth: .infinity, minHeight: 40)
                        .background(style == preset.id ? Theme.brand : Theme.brandSoft, in: Capsule())
                        .disabled(busy)
                }
            }
            if let title = currentTitle, let text = currentText {
                VStack(alignment: .leading, spacing: 10) {
                    Text(styleName(style) + " · " + String(text.count) + " 字")
                        .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                    Text(title).font(NewsFonts.headline).textSelection(.enabled)
                    if editing {
                        EditorToolField(title: "修改正文", placeholder: "输入新闻稿", text: Binding(
                            get: { edited[style] ?? text }, set: { edited[style] = $0 }
                        ), height: 200)
                    } else {
                        Text(text).textSelection(.enabled)
                    }
                    Text(draft.signoff).font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                }.frame(maxWidth: .infinity, alignment: .leading).padding(14).editorToolBorder()
                ForEach(currentIssues, id: \.self) { issue in
                    Text("请核对 \(issue.value)：\(issue.reason)").foregroundStyle(Theme.cautionInk)
                }
                HStack {
                    Button(editing ? "完成修改" : "改稿") { editing.toggle() }
                    Button("重写一版") {
                        if style == "standard" { Task { await writeStandard() } }
                        else { Task { await loadVersion(style, from: draft.text) } }
                    }.disabled(busy)
                    Button("复制全文") { copy([title, text, draft.signoff].joined(separator: "\n\n")) }
                }.buttonStyle(SoftButtonStyle())
                DisclosureGroup("来源链接和核对记录") {
                    ForEach(draft.sources) { source in
                        NavigationLink {
                            ArticlePreviewView(url: source.url, fallbackTitle: source.title)
                                .modifier(EditorToolReturn(label: "新闻稿"))
                        } label: { Text(source.title).frame(maxWidth: .infinity, alignment: .leading).padding(.vertical, 8) }
                    }
                }.font(NewsFonts.caption).foregroundStyle(Theme.brandDeep)
                Button("选定「\(styleName(style))」，下一步") {
                    stage = 4
                    copies = [:]
                }.buttonStyle(PrimaryButtonStyle()).disabled(busy || editing || text.isEmpty)
            }
        } else if !busy && error != nil {
            Button("重新写稿") { Task { await writeStandard() } }.buttonStyle(PrimaryButtonStyle())
        }
    }

    @ViewBuilder private var publishSection: some View {
        if let draft, let title = currentTitle, let text = currentText {
            VStack(alignment: .leading, spacing: 8) {
                Text("已选定 · \(styleName(style))").font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                Text(title).font(NewsFonts.headline)
            }.frame(maxWidth: .infinity, alignment: .leading).padding(14).editorToolBorder()
            if (session.supports(.quick) || session.supports(.deep)), let source = draft.sources.first(where: { $0.facebook != true }) {
                Text("制作视频").font(NewsFonts.headline)
                // 和其他工具同一个出口：带着核对过的稿和这篇报道去「做成视频」，在那一页写成口播、选声音。
                if session.supports(.quick) {
                    NavigationLink {
                        MakeVideoView(seed: MakeVideoSeed(backTitle: "发出去", articleURL: source.url, title: title, material: text))
                    } label: {
                        Label("做成视频", systemImage: "film").frame(maxWidth: .infinity)
                    }.buttonStyle(PrimaryButtonStyle(height: 44))
                }
                if session.supports(.deep) {
                    // 深度是另一种片子：约两分钟，会再联网查背景，所以单独留着。
                    videoButton("做两分钟深度", source: source, title: title, text: text, deep: true)
                        .buttonStyle(OutlineButtonStyle())
                }
            } else if session.supports(.upload) {
                NavigationLink {
                    MakeVideoView(seed: MakeVideoSeed(backTitle: "发出去", title: title, material: text))
                } label: {
                    Label("做成视频", systemImage: "film").frame(maxWidth: .infinity)
                }.buttonStyle(PrimaryButtonStyle(height: 44))
            }
            Text("分享文案").font(NewsFonts.headline)
            VStack(alignment: .leading, spacing: 12) {
                ForEach(platforms, id: \.0) { platform in
                    HStack {
                        Text(platform.1).font(NewsFonts.subheadline.weight(.semibold))
                        Spacer()
                        if let made = copies[platform.0] {
                            Button("复制") {
                                copy([made.title, made.text, made.tags.map { "#" + $0 }.joined(separator: " ")]
                                    .filter { !$0.isEmpty }.joined(separator: "\n\n"))
                            }.buttonStyle(SoftButtonStyle())
                        } else {
                            Button("写这一版") { Task { await writeCopy(platform.0, title: title, text: text) } }
                                .buttonStyle(SoftButtonStyle()).disabled(busy)
                        }
                    }
                    if let made = copies[platform.0] {
                        if let count = made.publicationChars {
                            Text(platform.0 == "douyin" ? "全文 \(count) 字" : "全文 \(count)/1000 字")
                                .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                        }
                        Text(made.title).font(NewsFonts.body.weight(.semibold))
                        Text(made.text).textSelection(.enabled)
                        ForEach(made.check, id: \.self) { issue in
                            Text("请核对 \(issue.value)：\(issue.reason)").foregroundStyle(Theme.cautionInk)
                        }
                    }
                    Divider()
                }
                HStack {
                    Text("完整版").font(NewsFonts.subheadline.weight(.semibold))
                    Spacer()
                    Button("复制全文") { copy([title, text, draft.signoff].joined(separator: "\n\n")) }
                        .buttonStyle(SoftButtonStyle())
                }
            }.padding(12).editorToolBorder()
        }
    }

    private func videoButton(_ label: String, source: SourceDraft.Link, title: String, text: String,
                             deep: Bool, brief: Bool = false) -> some View {
        Button(label) {
            videoDraft = GenerationDraft(url: source.url, title: title, deep: deep, brief: brief, storyBackground: String(text.prefix(6000)))
        }
    }

    @MainActor private func copy(_ value: String) {
        UIPasteboard.general.string = value
        toast = "已复制"
    }

    /// 提交一个文案任务并等它完成。
    private func run<Body: Encodable, Result: Decodable>(_ path: String, kind: String, _ body: Body,
                                                         onSubmitted: ((String) -> Void)? = nil,
                                                         onStage: ((String?) -> Void)? = nil) async throws -> Result {
        let client = session.api
        let scope = session.accountScope
        let job: DraftJob<Result> = try await client.post(path, body)
        guard scope == session.accountScope, client.token == session.token else { throw CancellationError() }
        onSubmitted?(job.jobId)
        for _ in 0..<180 {
            let response: DraftJob<Result> = try await client.get("/tools/\(kind)/\(job.jobId)", retryOnConnectionFailure: true)
            guard scope == session.accountScope, client.token == session.token else { throw CancellationError() }
            if response.state == "done", let result = response.result { return result }
            if response.state == "failed" { throw APIError.server(response.error ?? "生成暂时未完成。") }
            onStage?(response.stage)
            try await Task.sleep(nanoseconds: 2_000_000_000)
        }
        throw APIError.server("生成时间过长，请稍后重试。")
    }

    @MainActor private func compose() async {
        guard !busy else { return }
        if let consent = session.options?.processing, !session.hasProcessingConsent(consent) {
            notice = consent
            return
        }
        busy = true; error = nil
        status = automatic ? "正在联网查找同一事件的报道和通报…" : "正在读来源、核对链条…"
        let scope = session.accountScope
        let token = session.token
        var submittedID: String?
        defer { busy = false }
        do {
            if automatic {
                let result: SourceDraft = try await run("/brain/draft", kind: "brain-draft",
                    DraftRequest(text: topic, style: "standard", stage: "both", research: true),
                    onSubmitted: { id in
                        submittedID = id
                        session.saveEditorRecord(EditorRecord(id: id, tool: .discover, createdAt: .now,
                                                              fallback: "联网查稿", result: nil, error: nil))
                    },
                    onStage: { if $0 == "checking" { status = "正在读取原文、核对时间线和写稿…" } })
                draft = result
                reviewed = result
                if let submittedID {
                    session.finishEditorRecord(submittedID, result: result.toolResult, error: nil, sourceDraft: result)
                }
                return
            }
            let result: SourceDraft = try await run("/brain/draft", kind: "brain-draft",
                                                    DraftRequest(text: topic, sourceIds: sourceIDs, style: "standard", stage: "review"),
                                                    onSubmitted: { reviewID = $0 })
            reviewed = result
        } catch {
            if error is CancellationError || Task.isCancelled {
                if let submittedID, scope == session.accountScope, token == session.token {
                    session.resumeSourceDraft(submittedID)
                }
                return
            }
            self.error = session.message(for: error)
            if let submittedID, scope == session.accountScope, token == session.token {
                session.finishEditorRecord(submittedID, result: nil, error: self.error)
            }
        }
    }

    @MainActor private func writeStandard() async {
        guard !busy, let reviewID else { return }
        busy = true; error = nil; status = "正在按中文社标准写稿…"
        let scope = session.accountScope
        let token = session.token
        var submittedID: String?
        defer { busy = false }
        do {
            let result: SourceDraft = try await run("/brain/draft", kind: "brain-draft",
                                                    DraftRequest(style: "standard", stage: "write", reviewId: reviewID),
                                                    onSubmitted: { id in
                submittedID = id
                session.saveEditorRecord(EditorRecord(id: id, tool: .discover, createdAt: .now,
                                                      fallback: topic, result: nil, error: nil))
            })
            draft = result
            style = result.style
            versions = [:]
            edited = [:]
            if let submittedID {
                let saved = ToolResult(title: result.title, script: result.text, seconds: nil,
                                       source: result.signoff, sourceUrl: nil,
                                       check: result.check.map { ToolIssue(value: $0.value, reason: $0.reason) },
                                       variants: nil, scripts: nil)
                session.finishEditorRecord(submittedID, result: saved, error: nil)
            }
        } catch is CancellationError {
        } catch {
            self.error = session.message(for: error)
            if let submittedID, scope == session.accountScope, token == session.token {
                session.finishEditorRecord(submittedID, result: nil, error: self.error)
            }
        }
    }

    /// 换风格：用已核对的标准稿改写，事实不变。写过的风格不重复请求。
    @MainActor private func pick(_ id: String) {
        guard let draft, !busy else { return }
        style = id
        editing = false
        guard id != draft.style, versions[id] == nil else { return }
        Task { await loadVersion(id, from: draft.text) }
    }

    @MainActor private func loadVersion(_ id: String, from text: String) async {
        busy = true; error = nil
        status = "正在换成「\(styleName(id))」…"
        defer { busy = false }
        do {
            let result: StyleVersion = try await run("/tools/restyle", kind: "restyle",
                                                     StyleRequest(text: text, styles: [id], form: "article"))
            if let variant = result.variants.first { versions[id] = variant; edited[id] = nil }
        } catch is CancellationError {
        } catch { self.error = session.message(for: error) }
    }

    @MainActor private func writeCopy(_ platform: String, title: String, text: String) async {
        guard !busy else { return }
        busy = true; error = nil
        status = "正在写平台文案…"
        defer { busy = false }
        do {
            let result: PlatformCopy = try await run("/tools/platform", kind: "platform",
                                                     PlatformRequest(platform: platform, title: title, text: text))
            copies[platform] = result
        } catch is CancellationError {
        } catch { self.error = session.message(for: error) }
    }
}

extension AppSession {
    func resumeSourceDraft(_ id: String) {
        let scope = accountScope
        let client = api
        Task {
            do {
                for _ in 0..<180 {
                    guard scope == accountScope, client.token == token else { return }
                    let job: DraftJob<SourceDraft> = try await client.get("/tools/brain-draft/\(id)", retryOnConnectionFailure: true)
                    guard scope == accountScope, client.token == token else { return }
                    if job.state == "done", let result = job.result {
                        finishEditorRecord(id, result: result.toolResult, error: nil, sourceDraft: result)
                        return
                    }
                    if job.state == "failed" {
                        finishEditorRecord(id, result: nil, error: job.error ?? "查稿没有完成。")
                        return
                    }
                    try await Task.sleep(for: .seconds(2))
                }
                finishEditorRecord(id, result: nil, error: "查稿暂未返回结果，请重新查稿。")
            } catch {
                guard scope == accountScope, client.token == token else { return }
                finishEditorRecord(id, result: nil, error: message(for: error))
            }
        }
    }
}


struct SourceFlowSteps: View {
    let active: Int
    private let labels = ["找报道", "核对链条", "写稿选风格", "发出去"]

    var body: some View {
        HStack(spacing: 5) {
            ForEach(labels.indices, id: \.self) { index in
                Text("\(index + 1) " + labels[index])
                    .font(NewsFonts.caption.weight(.semibold))
                    .lineLimit(1).minimumScaleFactor(0.65)
                    .foregroundStyle(active == index + 1 ? Theme.onBrand : Theme.brandDeep)
                    .frame(maxWidth: .infinity, minHeight: 34)
                    .background(active == index + 1 ? Theme.brand : Theme.brandSoft, in: RoundedRectangle(cornerRadius: 6))
            }
        }.accessibilityElement(children: .combine)
    }
}

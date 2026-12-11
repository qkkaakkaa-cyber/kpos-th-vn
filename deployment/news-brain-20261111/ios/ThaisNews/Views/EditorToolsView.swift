import SwiftUI
import UIKit

enum EditorTool: String, Codable, Identifiable {
    case script, restyle, download, discover, oneclick
    var id: Self { self }
    var title: String {
        switch self {
        case .download: "下载素材"
        case .oneclick: "一键剪辑"
        case .discover: "按方案找素材"
        case .script: "提取口播"
        case .restyle: "改写风格"
        }
    }
}

struct EditorToolPage: View {
    let tool: EditorTool
    var backTitle = "返回"

    var body: some View {
        switch tool {
        case .download: DownloadToolView(backTitle: backTitle)
        case .oneclick: OneClickView(backTitle: backTitle)
        case .discover: BrainDiscoverView(backTitle: backTitle)
        case .script, .restyle: EditorToolsView(tool: tool, backTitle: backTitle)
        }
    }
}

struct EditorToolScreen<Content: View>: View {
    let title: String
    let subtitle: String
    let backTitle: String
    var onBack: (() -> Void)? = nil
    @ViewBuilder let content: Content
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                VStack(alignment: .leading, spacing: 6) {
                    Button { if let onBack { onBack() } else { dismiss() } } label: {
                        Label(backTitle, systemImage: "chevron.left")
                            .font(NewsFonts.subheadline.weight(.semibold))
                            .foregroundStyle(Theme.brand)
                            .frame(minWidth: 44, minHeight: 44, alignment: .leading)
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("返回" + (backTitle == "返回" ? "" : backTitle))
                    Text(title).font(NewsFonts.system(size: 26, weight: .heavy))
                        .accessibilityAddTraits(.isHeader)
                    if !subtitle.isEmpty {
                        Text(subtitle).font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                    }
                }
                content
            }
            .padding(.horizontal, 20)
            .padding(.bottom, 32)
            .readableWidth()
        }
        .scrollDismissesKeyboard(.interactively)
        .foregroundStyle(Theme.ink)
        // 米卡快剪：灰底白卡片，和其他页一致；泰国中文社不变。
        .background(AppEdition.isMika ? Theme.groupedPage : Theme.surface)
        .toolbar(.hidden, for: .navigationBar)
    }
}

/// An explicit back action for destinations pushed from a tool's hidden navigation bar.
struct EditorToolReturn: ViewModifier {
    let label: String
    @Environment(\.dismiss) private var dismiss

    func body(content: Content) -> some View {
        content
            .navigationBarBackButtonHidden()
            .toolbar(.visible, for: .navigationBar)
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Button { dismiss() } label: {
                        Label(label, systemImage: "chevron.left")
                    }
                    .accessibilityLabel("返回" + label)
                }
            }
    }
}

struct EditorToolField: View {
    let title: String
    let placeholder: String
    @Binding var text: String
    var height: CGFloat = 112
    @ScaledMetric(relativeTo: .body) private var textScale: CGFloat = 1

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title).font(NewsFonts.subheadline.weight(.semibold))
            TextEditor(text: $text)
                .font(NewsFonts.body)
                .foregroundStyle(Theme.ink)
                .scrollContentBackground(.hidden)
                .padding(8)
                .frame(height: height * textScale)
                .overlay(alignment: .topLeading) {
                    if text.isEmpty {
                        Text(placeholder).foregroundStyle(Theme.inkMuted)
                            .padding(.horizontal, 13).padding(.top, 16)
                            .allowsHitTesting(false).accessibilityHidden(true)
                    }
                }
                .editorToolBorder()
                .accessibilityLabel(title)
        }
    }
}

extension View {
    func editorToolBorder() -> some View {
        let radius: CGFloat = AppEdition.isMika ? 14 : 10
        return background(AppEdition.isMika ? Theme.card : Theme.surface, in: RoundedRectangle(cornerRadius: radius))
            .overlay(RoundedRectangle(cornerRadius: radius)
                .strokeBorder(AppEdition.isMika ? Theme.cardLine : Theme.line).allowsHitTesting(false))
    }
}

struct ToolIssue: Codable, Hashable {
    let value: String
    let reason: String
}

struct ToolVariant: Codable, Identifiable {
    let style: String
    let title: String
    let text: String
    let check: [ToolIssue]
    /// 改了什么。旧服务器没有。
    let changes: [String]?
    let chars: Int?
    let sourceChars: Int?
    let platform: String?
    let publicationChars: Int?
    var id: String { style }
}

/// 一种风格的完整口播。
struct ToolScript: Codable, Identifiable {
    let style: String
    let title: String
    let script: String
    let seconds: Int
    let check: [ToolIssue]
    var id: String { style }
}

struct ToolResult: Codable {
    let title: String?
    let script: String?
    let seconds: Int?
    let source: String?
    let sourceUrl: String?
    let check: [ToolIssue]?
    let variants: [ToolVariant]?
    /// 新服务器按所选风格逐篇列出口播；旧服务器只有上面那一篇。
    let scripts: [ToolScript]?
}

struct EditorRecordRoute: Hashable { let id: String }

struct MaterialSearchRecord: Codable {
    let query: String
    let expand: Bool
    let response: Data?
    let reportCount: Int
    let eventCount: Int
}

struct EditorRecord: Codable, Identifiable {
    let id: String
    let tool: EditorTool
    let createdAt: Date
    let fallback: String
    var result: ToolResult?
    var error: String?
    var sourceDraft: SourceDraft? = nil
    var materialSearch: MaterialSearchRecord? = nil

    var title: String {
        result?.scripts?.first?.title ?? result?.title ?? result?.variants?.first?.title ?? fallback
    }
    var isComplete: Bool { error == nil && (result != nil || materialSearch?.response != nil) }
    var status: String {
        if error != nil { return "失败" }
        if let search = materialSearch, search.response != nil {
            return "\(search.reportCount) 条报道 · \(search.eventCount) 个事件"
        }
        return isComplete ? "已完成" : "生成中"
    }
}

private struct ToolJob: Decodable {
    let jobId: String
    let state: String
    let result: ToolResult?
    let error: String?
}

private struct ToolRequest: Encodable {
    var url: String?
    var text: String?
    var style: String?
    var styles: [String]?
    var seconds: Int?
    var form: String?
    var instruction: String?
    var targetChars: Int?
    var platform: String?
}

struct EditorToolsView: View {
    let tool: EditorTool
    @EnvironmentObject private var session: AppSession
    var backTitle = "返回"
    var recordID: String? = nil
    @State private var text = ""
    @State private var link = ""
    @State private var useLink = false
    @State private var duration = 60
    @State private var customSeconds = ""
    @FocusState private var numericField: NumericField?
    private enum NumericField { case seconds, length }
    @State private var instruction = ""
    @State private var shorten = false
    @State private var changeStyle = true
    @State private var simpler = false
    @State private var target = "150"
    @State private var choices: [String] = ["standard"]
    @State private var form = "article"
    @State private var platform = ""
    @State private var result: ToolResult?
    @State private var jobId: String?
    @State private var isStarting = false
    @State private var error: String?
    @State private var toast: String?
    @State private var processingNotice: ProcessingNotice?

    private var trimmed: String { (isLink ? link : text).trimmingCharacters(in: .whitespacesAndNewlines) }
    private var isLink: Bool { tool == .script && useLink }
    private var isBusy: Bool { isStarting || jobId != nil }
    /// 口播秒数：30、60、90，或自己填 15 到 180。
    private var seconds: Int? {
        guard duration == 0 else { return duration }
        guard let value = Int(customSeconds.trimmingCharacters(in: .whitespaces)), (15...180).contains(value) else { return nil }
        return value
    }
    private var targetChars: Int? {
        guard shorten, let value = Int(target.trimmingCharacters(in: .whitespaces)), (50...950).contains(value) else { return nil }
        return value
    }
    private var styles: [ScriptStyleOption] { session.options?.scriptStyles ?? [] }
    private var record: EditorRecord? { session.editorRecords.first { $0.id == recordID } }
    private var maxScriptStyles: Int { session.options?.editorToolsAdvanced == true ? 3 : 1 }

    var body: some View {
        EditorToolScreen(title: tool.title, subtitle: tool == .script
                         ? "粘贴文章链接或正文，生成中文口播"
                         : "同一段稿子，换一种写法", backTitle: backTitle) {
            if recordID != nil {
                if let saved = record?.result {
                    if tool == .discover, let title = saved.title, let body = saved.script {
                        draft(title, body: body, source: saved.source, url: saved.sourceUrl,
                              seconds: nil, issues: saved.check ?? [], video: true)
                    } else { output(saved) }
                }
                else if let error = record?.error { Text(error).foregroundStyle(Theme.cautionInk) }
                else if record != nil { ProgressView("正在生成…") }
                else { Text("找不到这条记录。") }
            } else {
            input
            if tool == .script { scriptSettings } else { rewriteSettings }
            Button {
                Task { await submit() }
            } label: {
                Label(isBusy ? "正在生成…" : (tool == .script ? "生成口播" : "开始改写"),
                      systemImage: tool == .script ? "waveform" : "pencil")
            }
            .buttonStyle(PrimaryButtonStyle())
            .disabled(isBusy || trimmed.count < (tool == .script ? (isLink ? 8 : 10) : 12) ||
                      trimmed.count > 8000 || (tool == .script && (seconds == nil || choices.isEmpty)) ||
                      (tool == .restyle && ((changeStyle && choices.isEmpty) || (shorten && targetChars == nil))))
            if let error { Text(error).foregroundStyle(Theme.cautionInk) }
            if let result { output(result) }
            }
        }
        .toast($toast)
        .sheet(item: $processingNotice) { notice in
            ProcessingConsentView(notice: notice) { Task { await submit() } }
        }
    }

    private var input: some View {
        VStack(alignment: .leading, spacing: 14) {
            if tool == .script {
                Picker("输入方式", selection: $useLink) {
                    Text("粘贴文案").tag(false)
                    Text("文章链接").tag(true)
                }
                .pickerStyle(.segmented)
            }
            if isLink {
                Text(session.isCreator ? "文章链接" : "新闻链接").font(NewsFonts.subheadline.weight(.semibold))
                TextField("https://…", text: $link)
                    .keyboardType(.URL).textInputAutocapitalization(.never).autocorrectionDisabled()
                    .padding(12).editorToolBorder()
            } else {
                EditorToolField(title: tool == .script ? "文章正文" : "原稿",
                                placeholder: tool == .script ? "粘贴文章正文" : "粘贴要改写的文案",
                                text: $text)
            }
        }
    }

    private var scriptSettings: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("口播时长").font(NewsFonts.subheadline.weight(.semibold))
            HStack(spacing: 6) {
                ForEach([30, 60, 90, 0], id: \.self) { value in
                    toolChip(value == 0 ? "自己填" : "\(value) 秒", selected: value == duration) { duration = value }
                }
            }
            if duration == 0 {
                HStack {
                    TextField("秒数", text: $customSeconds)
                        .keyboardType(.numberPad).font(NewsFonts.footnote)
                        .focused($numericField, equals: .seconds)
                        .padding(8).frame(maxWidth: 100).editorToolBorder()
                    if numericField == .seconds {
                        Button("完成") { numericField = nil }.buttonStyle(SoftButtonStyle())
                    }
                }
            }
            Text("15 至 180 秒").font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
            styleChips(title: "要出的风格 · 可多选", maximum: maxScriptStyles)
        }
    }

    private var rewriteSettings: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("发布版本").font(NewsFonts.subheadline.weight(.semibold))
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 96))], alignment: .leading, spacing: 8) {
                toolChip("通用改写", selected: platform.isEmpty) { platform = "" }
                toolChip("小红书", selected: platform == "xiaohongshu") { selectPlatform("xiaohongshu") }
                toolChip("视频号", selected: platform == "channels") { selectPlatform("channels") }
                toolChip("抖音完整版", selected: platform == "douyin") { selectPlatform("douyin") }
            }
            if !platform.isEmpty {
                Text(session.isCreator
                     ? (platform == "douyin" ? "保留完整内容，按抖音的写法排版。" : "复制全文不超过 1000 字，含标题。")
                     : platform == "douyin"
                     ? "保留完整内容，结尾自动加报道日期和 #泰国中文社。"
                     : "复制全文不超过 1000 字，含标题、署名和 #泰国中文社。")
                    .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
            }
            Text("怎么改 · 可多选").font(NewsFonts.subheadline.weight(.semibold))
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 88))], alignment: .leading, spacing: 8) {
                toolChip("换风格", selected: changeStyle) { changeStyle.toggle() }
                if platform != "douyin" { toolChip("缩短", selected: shorten) { shorten.toggle() } }
                if platform.isEmpty {
                    toolChip("改成口播", selected: form == "script") { form = form == "script" ? "article" : "script" }
                    toolChip("做标题", selected: form == "headline") { form = form == "headline" ? "article" : "headline" }
                }
                toolChip("更口语", selected: simpler) { simpler.toggle() }
            }
            if changeStyle { styleChips(title: "风格", maximum: 3) }
            if shorten {
                HStack {
                    LabeledContent("缩到") {
                        TextField("50–950 字", text: $target)
                            .keyboardType(.numberPad).multilineTextAlignment(.trailing)
                            .focused($numericField, equals: .length)
                    }
                    if numericField == .length {
                        Button("完成") { numericField = nil }.buttonStyle(SoftButtonStyle())
                    }
                }.padding(12).editorToolBorder()
            }
            EditorToolField(title: "还有什么要求（可不填）",
                            placeholder: "例：第一句先交代最新进展", text: $instruction, height: 70)
        }
    }

    private func selectPlatform(_ value: String) {
        platform = value
        form = "article"
        if value == "douyin" { shorten = false }
    }

    private func platformName(_ value: String) -> String {
        switch value {
        case "xiaohongshu": "小红书"
        case "channels": "视频号"
        case "douyin": "抖音完整版"
        default: value
        }
    }

    private func styleChips(title: String, maximum: Int) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(maximum > 1 ? title : "写作风格").font(NewsFonts.subheadline.weight(.semibold))
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 96))], alignment: .leading, spacing: 7) {
                ForEach(styles) { preset in
                    toolChip(preset.title, selected: choices.contains(preset.id)) {
                        if maximum == 1 { choices = [preset.id] }
                        else if choices.contains(preset.id) { choices.removeAll { $0 == preset.id } }
                        else if choices.count < maximum { choices.append(preset.id) }
                    }
                    .accessibilityHint(preset.mediaReference.map { "参考 " + $0 } ?? "")
                    .contextMenu {
                        if let reference = preset.mediaReference { Text("参考 " + reference) }
                    }
                }
            }
        }
    }

    private func toolChip(_ title: String, selected: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            if AppEdition.isMika {
                // 米卡快剪：和作品详情的小按钮一样，没选白底细框，选中淡紫底紫字。
                Text(title).font(NewsFonts.subheadline.weight(.semibold))
                    .lineLimit(1).minimumScaleFactor(0.8)
                    .frame(maxWidth: .infinity, minHeight: 44)
                    .foregroundStyle(selected ? Theme.brand : Theme.ink)
                    .background(selected ? Theme.brandSoft : Theme.card, in: RoundedRectangle(cornerRadius: 12))
                    .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(selected ? Color.clear : Theme.cardLine, lineWidth: 1.5))
            } else {
                Text(title).font(NewsFonts.caption.weight(.semibold))
                    .lineLimit(1).minimumScaleFactor(0.8)
                    .frame(maxWidth: .infinity, minHeight: 40)
                    .foregroundStyle(selected ? Theme.onBrand : Theme.brandDeep)
                    .background(selected ? Theme.brand : Theme.brandSoft, in: Capsule())
            }
        }.buttonStyle(.plain).accessibilityAddTraits(selected ? .isSelected : [])
    }

    @ViewBuilder private func output(_ result: ToolResult) -> some View {
        if let scripts = result.scripts, !scripts.isEmpty {
            Text("口播 · \(scripts.count) 篇").font(NewsFonts.headline)
            ForEach(scripts) { item in
                VStack(alignment: .leading, spacing: 10) {
                    Text(styles.first { $0.id == item.style }?.title ?? item.style)
                        .font(NewsFonts.caption.weight(.semibold)).foregroundStyle(Theme.brandDeep)
                    draft(item.title, body: item.script, source: result.source, url: result.sourceUrl,
                          seconds: item.seconds, issues: item.check, video: true)
                }
            }
        } else if let script = result.script, let title = result.title {
            Text("口播").font(NewsFonts.headline)
            draft(title, body: script, source: result.source, url: result.sourceUrl,
                  seconds: result.seconds, issues: result.check ?? [], video: true)
        }
        if let variants = result.variants, !variants.isEmpty {
            Text("改好的文案").font(NewsFonts.headline)
            ForEach(variants) { current in
                VStack(alignment: .leading, spacing: 10) {
                    HStack {
                        Text([current.platform.map(platformName), styles.first { $0.id == current.style }?.title ?? current.style]
                            .compactMap { $0 }.joined(separator: " · "))
                        Spacer()
                        if let count = current.publicationChars {
                            Text(current.platform == "douyin" ? "全文 \(count) 字" : "全文 \(count)/1000 字").monospacedDigit()
                        } else if let before = current.sourceChars, let after = current.chars {
                            Text("\(before) 字 → \(after) 字").monospacedDigit()
                        }
                    }.font(NewsFonts.caption).foregroundStyle(Theme.brandDeep)
                    draft(current.title, body: current.text, source: nil, url: nil, seconds: nil,
                          issues: current.check, video: current.text.count >= 10)
                    if let changes = current.changes, !changes.isEmpty {
                        VStack(alignment: .leading, spacing: 6) {
                            Text("改了什么").font(NewsFonts.subheadline.weight(.semibold))
                            ForEach(changes.indices, id: \.self) { index in
                                Text(changes[index]).font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                            }
                        }.frame(maxWidth: .infinity, alignment: .leading).padding(12).editorToolBorder()
                    }
                }
            }
            if recordID == nil {
                Button("再改一次") { Task { await submit() } }.buttonStyle(SoftButtonStyle()).disabled(isBusy)
            }
        }
    }

    @ViewBuilder private func draft(_ title: String, body: String, source: String?, url: String?,
                                    seconds: Int?, issues: [ToolIssue], video: Bool) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            if !title.isEmpty { Text(title).font(NewsFonts.headline).textSelection(.enabled) }
            if let seconds { Text("预计 \(seconds) 秒").font(NewsFonts.caption).foregroundStyle(Theme.inkMuted) }
            if !body.isEmpty { Text(body).textSelection(.enabled) }
            if let source, !source.isEmpty {
                Text("来源：\(source)").font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
            }
            if let url, !url.isEmpty, let address = URL(string: url) { Link("查看原文", destination: address) }
        }
        .frame(maxWidth: .infinity, alignment: .leading).padding(14).editorToolBorder()
        ForEach(issues, id: \.self) { issue in
            Text("\(issue.value)：\(issue.reason)").font(NewsFonts.caption)
                .foregroundStyle(Theme.cautionInk).padding(10)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(Theme.cautionSoft, in: RoundedRectangle(cornerRadius: 8))
        }
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 6) { copyButtons(title, body: body, source: source, url: url) }
            VStack(alignment: .leading, spacing: 6) { copyButtons(title, body: body, source: source, url: url) }
        }.buttonStyle(SoftButtonStyle())
        // 每个工具的出口都一样：带着已有的口播（从网址提取的还带上那篇报道）去「做成视频」，缺的在那一页补。
        if video, issues.isEmpty, session.supports(.upload) || session.supports(.quick) {
            NavigationLink {
                MakeVideoView(seed: MakeVideoSeed(
                    backTitle: recordID == nil ? tool.title : "记录",
                    articleURL: (url ?? "").lowercased().hasPrefix("http") && session.supports(.quick) ? url : nil,
                    title: title, narration: body))
            } label: {
                Label("做成视频", systemImage: "film").frame(maxWidth: .infinity)
            }.buttonStyle(PrimaryButtonStyle())
        }
    }

    @ViewBuilder private func copyButtons(_ title: String, body: String, source: String?, url: String?) -> some View {
        if !title.isEmpty { Button("复制标题") { copy(title) } }
        if !body.isEmpty { Button("复制正文") { copy(body) } }
        Button("复制全文") {
            copy([title, body, source.map { $0.isEmpty ? "" : "来源：\($0)" } ?? "", url ?? ""]
                .filter { !$0.isEmpty }.joined(separator: "\n\n"))
        }
    }

    @MainActor private func copy(_ value: String) {
        UIPasteboard.general.string = value
        toast = "已复制"
    }

    @MainActor private func submit() async {
        guard !isBusy else { return }
        if let notice = session.options?.processing, !session.hasProcessingConsent(notice) {
            processingNotice = notice
            return
        }
        error = nil
        result = nil
        isStarting = true
        defer { isStarting = false }
        do {
            let requestedStyles = changeStyle ? choices : ["standard"]
            let notes = [simpler ? "用更口语的写法。" : "", instruction.trimmingCharacters(in: .whitespacesAndNewlines)]
                .filter { !$0.isEmpty }.joined(separator: " ")
            let request: ToolRequest = tool == .script
                ? .init(url: isLink ? trimmed : nil, text: isLink ? nil : trimmed, style: choices.first,
                        styles: maxScriptStyles > 1 ? choices : nil, seconds: seconds)
                : .init(text: trimmed, styles: requestedStyles, form: form,
                        instruction: notes.isEmpty ? nil : String(notes.prefix(300)), targetChars: targetChars,
                        platform: platform.isEmpty ? nil : platform)
            let api = session.api
            let scope = session.accountScope
            let job: ToolJob = try await api.post("/tools/\(tool.rawValue)", request)
            guard scope == session.accountScope, api.token == session.token else { return }
            let id = job.jobId
            jobId = id
            session.saveEditorRecord(EditorRecord(id: id, tool: tool, createdAt: .now,
                                                 fallback: String(trimmed.prefix(55)), result: job.result, error: job.error))
            isStarting = false
            if job.result != nil || job.error != nil {
                result = job.result
                error = job.error
                jobId = nil
            } else {
                await poll(id, api: api, scope: scope)
            }
        } catch { self.error = session.message(for: error) }
    }

    @MainActor private func poll(_ id: String, api: API, scope: String) async {
        do {
            for _ in 0..<180 {
                let response: ToolJob = try await api.get("/tools/\(tool.rawValue)/\(id)")
                guard !Task.isCancelled, id == jobId, scope == session.accountScope, api.token == session.token else { return }
                if response.state == "done" {
                    result = response.result
                    session.finishEditorRecord(id, result: result, error: result == nil ? "服务器没有返回文案。" : nil)
                    jobId = nil
                    return
                }
                if response.state == "failed" {
                    error = response.error ?? "生成暂时未完成。"
                    session.finishEditorRecord(id, result: nil, error: error)
                    jobId = nil
                    return
                }
                try await Task.sleep(for: .seconds(3))
            }
            error = "这次生成等待过久，请稍后重试。"
            if scope == session.accountScope, api.token == session.token {
                session.finishEditorRecord(id, result: nil, error: error)
            }
            jobId = nil
        } catch {
            if !Task.isCancelled && id == jobId && scope == session.accountScope && api.token == session.token {
                self.error = session.message(for: error)
                session.finishEditorRecord(id, result: nil, error: self.error)
                jobId = nil
            }
        }
    }
}

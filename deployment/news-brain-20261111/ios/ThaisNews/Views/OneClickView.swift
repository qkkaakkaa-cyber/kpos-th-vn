import SwiftUI

/// 服务器识别完一条视频链接后给回来的东西：素材已经在服务器上，文案写好了，版式也选好了。
struct OneClickResult: Codable {
    struct Source: Codable, Hashable {
        let url: String
        let title: String
    }
    let uploadId: String
    let layout: String          // newsroom / fullscreen
    let layoutLabel: String
    let frameFit: String
    let width: Int
    let height: Int
    let duration: Double
    var hasAudio: Bool? = nil
    let title: String
    let script: String
    let check: [ToolIssue]?
    let platform: String?
    let author: String?
    let sourceUrl: String?
    let heard: Bool?
    let heardNote: String?
    let researchNote: String?
    let shouldGenerateNarration: Bool?
    let footageType: String?
    let caption: String?
    let reviewItems: [String]?
    let maxScriptChars: Int?
    let sources: [Source]?
}

/// 一键剪辑：贴一条视频链接 → 服务器下载、识别、写口播、按原视频的横竖选版式 → 编辑看过文案点一下出片。
struct OneClickView: View {
    @EnvironmentObject private var session: AppSession
    @EnvironmentObject private var records: OneClickRecords
    var backTitle = "返回"
    var recordID: String?
    var takenOver: Job?
    var onTakeoverGenerated: ((Job) -> Void)?
    var onTakeoverAbandon: (() -> Void)?

    @State private var selectedID: String?
    @State private var startingNew = false
    private var activeRecord: OneClickRecord? {
        (selectedID ?? (startingNew ? nil : recordID)).flatMap(records.record)
    }
    private var recognising: Bool { working || activeRecord?.job.pending == true }

    @State private var text = ""
    @State private var style = "standard"
    @State private var narrationProfile: String?
    @State private var working = false
    @State private var result: OneClickResult?
    @State private var title = ""
    @State private var script = ""
    @State private var selectedDuration: Int?
    @State private var sourceTrimStart = 0.0
    @State private var layout = "newsroom"
    @State private var issues: [ToolIssue] = []
    @State private var wish = ""
    @State private var rewriting = false
    @State private var changes: [String] = []
    /// 上一版的标题和文案，重写后不满意可以撤回。
    @State private var previous: (title: String, script: String, issues: [ToolIssue])?
    @State private var voice = ""
    @State private var music = ""
    @State private var bgmVolume = -1
    @State private var sourceVolume = -1
    @State private var voiceDelivery: String?
    @State private var voiceRate: Double?
    @State private var busy = false
    @State private var submitted = false
    @State private var draftReviewed = false
    @State private var narrationEnabled = false
    @State private var translateSource = false
    @State private var showingSubtitles = false
    @State private var subtitleDraftKey = UUID().uuidString
    @State private var generationKey = UUID().uuidString
    @State private var error: String?
    @State private var notice: ProcessingNotice?

    /// 重写用的是已有的「改写风格」接口：只改写法，不加原稿没有的事实。
    private struct RewriteRequest: Encodable {
        let text: String
        let styles: [String]
        let form: String
        let instruction: String
        let targetChars: Int
    }

    private struct RewriteResponse: Decodable {
        let jobId: String
        let state: String
        let result: ToolResult?
        let error: String?
    }

    private var trimmedScript: String { script.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var estimatedSeconds: Int {
        let day = Format.reportDay(.now).split(separator: "-")
        let dateSpoken = day.count == 3 ? "\(day[1])月\(day[2])日" : ""
        let signoff = session.isCreator ? "" : session.brand + dateSpoken + "报道。"
        let body = trimmedScript.replacingOccurrences(
            of: "(?:泰国|越南|马来西亚)中文社\\d{1,2}月\\d{1,2}日报道[。.]?$", with: "", options: .regularExpression)
        return max(1, Int((Double(body.count + signoff.count) / (4.6 * selectedVoiceRate)).rounded()))
    }
    private var selectedVoiceRate: Double {
        let rate = voiceRate ?? defaultVoiceRate
        return session.options?.speechRate.clamped(rate) ?? rate
    }
    private var defaultVoiceRate: Double {
        session.newsroom.defaultNarrationRate(layout: layout) ?? 1.02
    }
    private var scriptFits: Bool {
        (10...800).contains(trimmedScript.count) &&
        trimmedScript.filter { !$0.isWhitespace }.count <= (result?.maxScriptChars ?? 800)
    }
    private var supportsSourceAudio: Bool { takenOver != nil || session.options?.oneClickSourceAudio == true }
    private var usesNarration: Bool { !supportsSourceAudio || narrationEnabled }
    private var usesTranslation: Bool {
        !usesNarration && session.options?.manualSubtitleTranslation == true && translateSource
    }
    private var editedTitle: String { title.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var readyForNext: Bool {
        result?.uploadId.isEmpty == false && (1...100).contains(editedTitle.count) && (!usesNarration || scriptFits)
    }
    private var targetDuration: Int? {
        guard let options = session.options else { return nil }
        if let selectedDuration, options.uploadDurations.contains(selectedDuration) {
            return selectedDuration
        }
        return options.uploadDurations.contains(options.defaultDuration)
            ? options.defaultDuration : options.uploadDurations.first
    }
    /// 竖版全屏要服务器开了这个版式才能选。
    private var fullscreenAvailable: Bool {
        guard let options = session.options else { return false }
        let layouts = supportsSourceAudio ? (options.manualSubtitleLayouts ?? options.uploadLayouts) : options.uploadLayouts
        return layouts?.first { $0.id == "fullscreen" }?.available == true
    }
    private var chosenDelivery: String? {
        voiceDelivery ?? session.options?.defaultVoiceDelivery(for: style)
    }

    var body: some View {
        ScrollViewReader { scroll in
            screen
                .onChange(of: draftReviewed) {
                    withAnimation { scroll.scrollTo("oneclick-steps", anchor: .top) }
                }
        }
    }

    private var screen: some View {
        EditorToolScreen(title: takenOver == nil ? "一键剪辑" : "手工编辑",
                         subtitle: takenOver == nil ? "贴入视频链接，确认标题、声音和版式后生成" : "",
                         backTitle: backTitle) {
            if let name = takenOver?.automationTakeoverName {
                Text("自动推送-接管人：\(name)")
                    .font(NewsFonts.caption.weight(.semibold)).foregroundStyle(Theme.brand)
            }
            if let result {
                recognised(result)
            } else if let job = takenOver {
                if working {
                    ProgressView("正在读取原视频…")
                } else if error != nil {
                    Button("重新读取原视频") { Task { await loadTakeover(job) } }
                        .buttonStyle(OutlineButtonStyle())
                }
                Button("放弃稿件", role: .destructive) { onTakeoverAbandon?() }
                    .buttonStyle(OutlineButtonStyle())
                    .disabled(working)
            } else {
                if recognising {
                    lockedVideoLink
                } else {
                    EditorToolField(title: "视频链接", placeholder: "粘贴 Instagram Reels 等公开视频链接或分享文字",
                                    text: $text, height: 94)
                    if !session.isCreator, let choices = session.options?.oneClickNarrationStyles, let first = choices.first {
                        Picker("口播写法", selection: Binding(
                            get: { narrationProfile ?? first.id },
                            set: { narrationProfile = $0 }
                        )) {
                            ForEach(choices) { choice in Text(choice.label).tag(choice.id) }
                        }
                    }
                }
                if recognising {
                    VStack(alignment: .leading, spacing: 10) {
                        ProgressView(value: activeRecord?.job.progress ?? 0, total: 1) {
                            HStack {
                                Text(activeRecord?.job.status ?? "正在提交识别")
                                Spacer()
                                Text("\(Int((activeRecord?.job.progress ?? 0) * 100))%")
                                    .foregroundStyle(Theme.brand).monospacedDigit()
                            }
                            .font(NewsFonts.subheadline.weight(.semibold))
                        }
                        .tint(Theme.brand)
                        ForEach(Array(Self.stages.enumerated()), id: \.offset) { index, stage in
                            stageRow(stage.title, state: stageState(index))
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading).padding(14).editorToolBorder()
                    Text("可以离开此页，进度和结果会保存在「记录」。")
                        .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                } else {
                    Button {
                        Task { await recognise() }
                    } label: {
                        Label(activeRecord?.job.failed == true ? "重新识别" : "开始识别",
                              systemImage: "wand.and.stars")
                    }
                    .buttonStyle(PrimaryButtonStyle())
                    .disabled(text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || text.count > 4096)
                    if let job = activeRecord?.job, job.failed {
                        Text(job.error ?? "识别失败，请重试。").font(NewsFonts.footnote)
                            .foregroundStyle(Theme.cautionInk)
                        if session.supports(.upload) {
                            // 链接识别失败时，可以从相册选视频做手工剪辑。
                            Button {
                                session.selectedTab = "upload"
                            } label: {
                                Label("改用手工剪辑（从相册选视频）", systemImage: "photo.on.rectangle.angled")
                                    .frame(maxWidth: .infinity)
                            }
                            .buttonStyle(SoftButtonStyle())
                        }
                    }
                }
            }
            if let error { Text(error).font(NewsFonts.footnote).foregroundStyle(Theme.cautionInk) }
        }
        .onAppear {
            if let options = session.options {
                if voice.isEmpty { voice = options.defaultVoice }
                if music.isEmpty { music = options.defaultMusic }
                if bgmVolume < 0 { bgmVolume = takenOver == nil ? options.bgmVolume.defaultValue : 0 }
                if sourceVolume < 0 { sourceVolume = options.sourceVolume.defaultValue }
            }
        }
        .onChange(of: sourceTrimStart) { _, _ in subtitleDraftKey = UUID().uuidString }
        .sheet(isPresented: $showingSubtitles) {
            if let review = session.subtitleReview {
                SubtitleReviewView(review: review, layouts: session.options?.manualSubtitleLayouts ?? [],
                                   onExport: { job in
                    submitted = true
                    if takenOver != nil { onTakeoverGenerated?(job) }
                    if let id = activeRecord?.id { records.markSubmitted(id, jobID: job.id) }
                })
            }
        }
        .onChange(of: activeRecord?.id, initial: true) {
            guard let record = activeRecord else { return }
            text = record.text
            narrationProfile = record.style
            style = record.style == "newsroom_story" ? "standard" : record.style
            submitted = record.renderJobID != nil
        }
        .onChange(of: activeRecord?.job.result?.uploadId, initial: true) {
            guard let output = activeRecord?.job.result else { return }
            load(output)
        }
        .task(id: takenOver?.id) {
            if let job = takenOver, result == nil { await loadTakeover(job) }
        }
        .sheet(item: $notice) { disclosure in
            ProcessingConsentView(notice: disclosure) { Task { await recognise() } }
        }
    }

    private var lockedVideoLink: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("视频链接").font(NewsFonts.subheadline.weight(.semibold))
            HStack(alignment: .top, spacing: 12) {
                Text(verbatim: activeRecord?.text ?? text)
                    .font(NewsFonts.body)
                    .lineLimit(3)
                    .frame(maxWidth: .infinity, alignment: .leading)
                Image(systemName: "lock")
                    .font(NewsFonts.caption)
                    .accessibilityHidden(true)
            }
            .foregroundStyle(Theme.inkMuted)
            .padding(13)
            .frame(minHeight: 94, alignment: .topLeading)
            .background(Theme.well, in: RoundedRectangle(cornerRadius: 10))
            .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(Theme.wellLine))
            .accessibilityElement(children: .ignore)
            .accessibilityLabel("视频链接")
            .accessibilityValue(activeRecord?.text ?? text)
            .accessibilityHint("识别期间只读")
        }
    }

    @ViewBuilder private func recognised(_ result: OneClickResult) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("识别结果").font(NewsFonts.headline).accessibilityAddTraits(.isHeader)
            Text(facts(result)).font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
            if usesNarration, result.heard == false, let note = result.heardNote, !note.isEmpty {
                Text("没有用到原声：" + note + "请核对配文和来源。")
                    .font(NewsFonts.caption).foregroundStyle(Theme.cautionInk)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading).padding(14).editorToolBorder()
        .id("oneclick-steps")

        if submitted {
            Label("已经开始生成，在「记录」里看进度。", systemImage: "checkmark.circle.fill").foregroundStyle(Theme.brand)
        } else {
            if !draftReviewed || takenOver != nil {
                draftOptions(result)
            }
            if draftReviewed || takenOver != nil {
                if takenOver == nil {
                    Button {
                        draftReviewed = false
                    } label: {
                        Label(usesNarration ? "返回核对文案" : "返回确认", systemImage: "chevron.left")
                    }
                    .font(NewsFonts.subheadline.weight(.semibold))
                    .disabled(busy)
                }
                clipOptions(result)
                durationCard(result)
                if usesNarration { voiceCard }
                Button {
                    Task { await generate(result) }
                } label: {
                    Label(busy ? "正在提交…" : (usesTranslation ? "识别并翻译字幕" : "生成成片"), systemImage: "film")
                }
                .buttonStyle(PrimaryButtonStyle())
                .disabled(busy || rewriting || !readyForNext || (usesNarration && voice.isEmpty))
            }
        }

        if takenOver != nil {
            Button("放弃稿件", role: .destructive) { onTakeoverAbandon?() }
                .buttonStyle(OutlineButtonStyle())
                .disabled(busy || rewriting)
        } else {
            restartButton
        }
    }

    @ViewBuilder private func draftOptions(_ result: OneClickResult) -> some View {
        if supportsSourceAudio {
            NewsSegmentedPicker(choices: [(false, "不口播（原声）"), (true, "加口播")],
                                selection: $narrationEnabled)
                .disabled(rewriting || busy)
                .accessibilityElement(children: .contain)
                .accessibilityLabel("声音")
            if !usesNarration && result.hasAudio != false && session.options?.manualSubtitleTranslation == true {
                Toggle("识别原声并翻译成中文字幕", isOn: $translateSource)
                    .tint(Theme.brand)
                    .disabled(busy)
            }
        }
        draftReview(result).disabled(busy)
        if usesNarration { rewriteCard(result) }
        if takenOver == nil {
            Button {
                draftReviewed = true
            } label: {
                Label(usesNarration ? "文案已核对，下一步" : "下一步", systemImage: "checkmark")
            }
            .buttonStyle(PrimaryButtonStyle())
            .disabled(rewriting || !readyForNext)
        }
    }

    private var restartButton: some View {
        Button("换一条链接") {
            self.result = nil
            selectedID = nil
            startingNew = true
            text = ""
            narrationProfile = nil
            submitted = false
            draftReviewed = false
            error = nil
            previous = nil
            changes = []
            wish = ""
        }
        .font(NewsFonts.subheadline.weight(.semibold))
        .disabled(busy || rewriting)
    }

    private func clipOptions(_ result: OneClickResult) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("成片版式").font(NewsFonts.subheadline.weight(.semibold)).padding(.top, 4)
            if fullscreenAvailable {
                layoutCard("fullscreen", title: "竖版全屏", detail: session.isCreator ? "画面铺满整个屏幕。竖视频用这个" : "画面铺满整个屏幕，角上台标。竖视频用这个")
            }
            layoutCard("newsroom", title: session.isCreator ? "标准版式" : "中文社标准版式",
                       detail: session.isCreator ? "上面标题，中间画面，下面字幕。横视频用这个" : "上面台标和标题，中间画面，下面字幕。横视频用这个")
            Text(layout == result.layout ? "按原视频的方向选的，可以改。" : "已改成你选的版式。")
                .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
        }
        .frame(maxWidth: .infinity, alignment: .leading).padding(14).editorToolBorder()
    }

    @ViewBuilder private func draftReview(_ result: OneClickResult) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(usesNarration ? "核对文案" : (takenOver == nil ? "确认标题" : "核对标题"))
                .font(NewsFonts.headline).accessibilityAddTraits(.isHeader)
            if usesNarration {
                Text("请对照原视频和报道，核对人名、日期、数字和说法。标题和口播都可以直接改。")
                    .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
            }
            if usesNarration || result.shouldGenerateNarration == false,
               let note = result.researchNote, !note.isEmpty {
                Text(note).font(NewsFonts.caption).foregroundStyle(Theme.cautionInk)
            }
            if usesNarration, let type = result.footageType {
                Text("稿件类型 " + type).font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
            }
            if let value = result.sourceUrl, let url = webSource(value) {
                Link("查看原视频", destination: url)
            }
            ForEach(result.sources ?? [], id: \.self) { source in
                if let url = webSource(source.url) {
                    Link(source.title.isEmpty ? "补充报道" : source.title, destination: url)
                        .font(NewsFonts.caption)
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading).padding(14).editorToolBorder()
        EditorToolField(title: "标题", placeholder: "标题", text: $title, height: 96)
        if usesNarration {
            EditorToolField(title: "口播文案", placeholder: "口播文案", text: $script, height: 240)
            Text("\(trimmedScript.count) 字")
                .font(NewsFonts.caption).foregroundStyle(scriptFits ? Theme.inkMuted : Theme.cautionInk)
            if let caption = result.caption, !caption.isEmpty {
                Text("配文").font(NewsFonts.subheadline.weight(.semibold))
                Text(caption).font(NewsFonts.body).textSelection(.enabled)
            }
        }
        if (usesNarration || result.shouldGenerateNarration == false), let items = result.reviewItems, !items.isEmpty {
            VStack(alignment: .leading, spacing: 6) {
                Text("待核对").font(NewsFonts.subheadline.weight(.semibold))
                ForEach(Array(items.enumerated()), id: \.offset) { _, item in
                    Text(item).font(NewsFonts.caption).foregroundStyle(Theme.cautionInk)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading).padding(14).editorToolBorder()
        }
        if usesNarration, !issues.isEmpty {
            VStack(alignment: .leading, spacing: 6) {
                Text("请核对").font(NewsFonts.subheadline.weight(.semibold))
                ForEach(issues, id: \.self) { issue in
                    Text("“\(issue.value)”：\(issue.reason)").font(NewsFonts.caption).foregroundStyle(Theme.cautionInk)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading).padding(14).editorToolBorder()
        }

    }

    private func webSource(_ value: String) -> URL? {
        guard let url = URL(string: value), url.host != nil,
              ["https", "http"].contains(url.scheme?.lowercased() ?? "") else { return nil }
        return url
    }

    /// 不满意时：换个风格，或者写一句要求，让它在现在这版文案上重写。也可以直接在上面手改。
    @ViewBuilder private func rewriteCard(_ result: OneClickResult) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("让它改").font(NewsFonts.headline).accessibilityAddTraits(.isHeader)
            if let styles = session.options?.scriptStyles, !styles.isEmpty {
                ScriptStylePicker(styles: styles, selection: Binding(
                    get: { style }, set: { if let value = $0 { style = value } }
                ))
                .disabled(rewriting || busy)
            }
            EditorToolField(title: "想怎么改（可以不填）", placeholder: "比如：短一点；开头先说结果；语气再口语一些",
                            text: $wish, height: 72)
            HStack(spacing: 10) {
                Button {
                    Task { await rewrite(result) }
                } label: {
                    Label(rewriting ? "正在重写…" : "按这个重写", systemImage: "arrow.triangle.2.circlepath")
                        .frame(maxWidth: .infinity)
                }
                .buttonStyle(SoftButtonStyle())
                .disabled(rewriting || busy || trimmedScript.count < 12 || wish.count > 300)
                if previous != nil {
                    Button("撤回") {
                        if let old = previous {
                            title = old.title
                            script = old.script
                            issues = old.issues
                        }
                        previous = nil
                        changes = []
                    }
                    .font(NewsFonts.subheadline.weight(.semibold))
                    .disabled(rewriting)
                }
            }
            if !changes.isEmpty {
                VStack(alignment: .leading, spacing: 4) {
                    Text("这次改了").font(NewsFonts.caption.weight(.semibold)).foregroundStyle(Theme.inkMuted)
                    ForEach(changes, id: \.self) { Text("· " + $0).font(NewsFonts.caption).foregroundStyle(Theme.inkMuted) }
                }
            }
            Text("重写只调整写法、顺序和长短，不会加原文没有的事实。")
                .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
        }
        .frame(maxWidth: .infinity, alignment: .leading).padding(14).editorToolBorder()
    }

    @ViewBuilder private func durationCard(_ result: OneClickResult) -> some View {
        let retained = result.duration - sourceTrimStart
        VStack(alignment: .leading, spacing: 8) {
            LabeledContent("原视频时长", value: durationLabel(result.duration))
            LabeledContent("预计成片时长", value: "约 " + durationLabel(retained))
            if usesNarration {
                LabeledContent("预计口播时长",
                               value: trimmedScript.isEmpty ? "填写口播后显示" : "约 " + durationLabel(Double(estimatedSeconds)))
            }
            if !submitted {
                let maximumTrim = max(0, ((result.duration - 1) * 10).rounded(.down) / 10)
                if maximumTrim > 0 {
                    Stepper(value: $sourceTrimStart, in: 0...maximumTrim, step: 0.1) {
                        Text("裁掉片头 \(sourceTrimStart, specifier: "%.1f") 秒")
                    }
                    .disabled(busy || rewriting)
                    Slider(value: $sourceTrimStart, in: 0...maximumTrim, step: 0.1)
                        .accessibilityLabel("裁掉片头秒数")
                        .disabled(busy || rewriting)
                }
                if let source = result.sourceUrl.flatMap(URL.init(string:)),
                   ["http", "https"].contains(source.scheme?.lowercased() ?? "") {
                    Link("查看原视频", destination: source)
                }
            }
            if usesNarration, !submitted, let options = session.options, let targetDuration {
                GenerationDurationPicker(durations: options.durationChoices(),
                                    selection: Binding(get: { targetDuration }, set: { selectedDuration = $0 }))
                    .disabled(rewriting || busy)
                let exceedsTarget = !trimmedScript.isEmpty && estimatedSeconds > targetDuration
                let exceedsSource = !trimmedScript.isEmpty && Double(estimatedSeconds) > retained
                Text(exceedsSource ? "预计口播超过裁剪后的视频时长，可以缩短口播或少裁一点片头。"
                     : exceedsTarget ? "预计口播超过所选档位，可以按该档位重写或选更长一档。"
                     : "口播结束后，视频继续按原速播放。")
                    .font(NewsFonts.caption).foregroundStyle(exceedsTarget || exceedsSource ? Theme.cautionInk : Theme.inkMuted)
            }
        }
        .font(NewsFonts.subheadline)
        .frame(maxWidth: .infinity, alignment: .leading).padding(14).editorToolBorder()
    }

    private func durationLabel(_ seconds: Double) -> String {
        let total = max(1, Int(seconds.rounded()))
        return total < 60 ? "\(total) 秒" : "\(total / 60) 分 \(total % 60) 秒"
    }

    @ViewBuilder private var voiceCard: some View {
        if let options = session.options {
            VStack(alignment: .leading, spacing: 16) {
                GenerationSoundSettings(options: options, voice: $voice, music: $music,
                                        bgmVolume: $bgmVolume, voiceDelivery: $voiceDelivery,
                                        voiceRate: $voiceRate, style: style,
                                        defaultRate: defaultVoiceRate, rateStep: 0.01)
                GenerationSourceVolume(options: options, volume: Binding(
                    get: { max(0, sourceVolume) }, set: { sourceVolume = $0 }))
                Text("这里调的是口播期间的原声。口播结束后恢复原片音量，设为 0 则全程静音。")
                    .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
            }
            .disabled(busy || rewriting)
        }
    }

    private static let stages: [(id: String, title: String)] = [
        ("download", "下载视频"), ("recognise", "识别原声"), ("script", "写稿并核对事实"), ("save", "保存素材"),
    ]

    /// 0 还没到，1 正在做，2 做完了。
    private func stageState(_ index: Int) -> Int {
        guard let stage = activeRecord?.job.stage,
              let current = Self.stages.firstIndex(where: { $0.id == stage }) else { return 0 }
        return index < current ? 2 : (index == current ? 1 : 0)
    }

    private func stageRow(_ title: String, state: Int) -> some View {
        HStack(spacing: 10) {
            Group {
                if state == 2 {
                    Image(systemName: "checkmark.circle.fill").foregroundStyle(Theme.accentInk)
                } else if state == 1 {
                    ProgressView().controlSize(.small)
                } else {
                    Image(systemName: "circle").foregroundStyle(Theme.lineStrong)
                }
            }
            .frame(width: 22, height: 22)
            Text(state == 1 ? "正在" + title : title)
                .font(state == 1 ? NewsFonts.subheadline.weight(.semibold) : NewsFonts.subheadline)
                .foregroundStyle(state == 1 ? Theme.brand : (state == 2 ? Theme.ink : Theme.inkMuted))
        }
        .accessibilityElement(children: .combine)
        .accessibilityValue(state == 2 ? "已完成" : (state == 1 ? "进行中" : "未开始"))
    }

    /// 版式选项：左边一个小样，右边名字和说明，选中的带勾。
    private func layoutCard(_ id: String, title: String, detail: String) -> some View {
        let on = layout == id
        return Button { layout = id } label: {
            HStack(spacing: 12) {
                layoutSample(fullscreen: id == "fullscreen")
                VStack(alignment: .leading, spacing: 3) {
                    Text(title).font(NewsFonts.subheadline.weight(.bold)).foregroundStyle(Theme.ink)
                    Text(detail).font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                        .multilineTextAlignment(.leading)
                }
                Spacer(minLength: 0)
                Image(systemName: on ? "checkmark.circle.fill" : "circle")
                    .font(.title3).foregroundStyle(on ? Theme.brand : Theme.lineStrong)
            }
            .padding(10)
            .background(on ? Theme.brandSoft : Theme.surface, in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).stroke(on ? Theme.brand : Theme.line, lineWidth: on ? 1.5 : 1))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(submitted || busy)
        .accessibilityAddTraits(on ? .isSelected : [])
    }

    @ViewBuilder private func layoutSample(fullscreen: Bool) -> some View {
        let picture = Color(light: 0xD6E6F2, dark: 0x2B3A46)
        if fullscreen {
            ZStack {
                picture
                VStack {
                    HStack { Circle().fill(Theme.brand).frame(width: 12, height: 12); Spacer() }
                    Spacer()
                    RoundedRectangle(cornerRadius: 3).fill(Color.black.opacity(0.55)).frame(height: 11)
                }
                .padding(5)
            }
            .frame(width: 50, height: 88).clipShape(RoundedRectangle(cornerRadius: 8)).accessibilityHidden(true)
        } else {
            VStack(spacing: 0) {
                Theme.brand.frame(height: 15)
                picture.clipShape(RoundedRectangle(cornerRadius: 3)).padding(5)
                Color(light: 0x2B2F36, dark: 0x0B0D0F).frame(height: 18)
            }
            .frame(width: 50, height: 88).background(Theme.surface)
            .clipShape(RoundedRectangle(cornerRadius: 8))
            .overlay(RoundedRectangle(cornerRadius: 8).stroke(Theme.line))
            .accessibilityHidden(true)
        }
    }

    private func facts(_ result: OneClickResult) -> String {
        let shape = result.height > result.width ? "竖" : (result.height == result.width ? "方" : "横")
        return [result.platform ?? "", result.author ?? "", "\(shape) \(result.width)×\(result.height)",
                "\(Int(result.duration)) 秒"].filter { !$0.isEmpty }.joined(separator: " · ")
    }

    private func load(_ output: OneClickResult) {
        title = output.title
        script = output.script
        draftReviewed = false
        narrationEnabled = false
        translateSource = false
        subtitleDraftKey = UUID().uuidString
        generationKey = UUID().uuidString
        issues = output.check ?? []
        selectedDuration = nil
        voiceRate = nil
        sourceTrimStart = 0
        layout = output.layout == "fullscreen" && fullscreenAvailable ? "fullscreen" : "newsroom"
        result = output
    }

    @MainActor private func loadTakeover(_ job: Job) async {
        guard !working else { return }
        let scope = session.accountScope
        working = true
        error = nil
        defer { working = false }
        do {
            let output: OneClickResult = try await session.api.get("/jobs/\(job.id)/author/editor")
            guard scope == session.accountScope, !Task.isCancelled else { return }
            load(output)
        } catch is CancellationError {
            return
        } catch {
            if scope == session.accountScope { self.error = session.message(for: error) }
        }
    }

    @MainActor private func recognise() async {
        guard !working else { return }
        guard let processing = session.options?.processing else {
            error = "服务器暂未提供数据处理说明。"
            return
        }
        guard session.hasProcessingConsent(processing) else { notice = processing; return }
        working = true; error = nil
        defer { working = false }
        do {
            let profile = narrationProfile ?? (session.isCreator ? nil : session.options?.oneClickNarrationStyles?.first?.id) ?? style
            selectedID = try await records.submit(text, style: profile, accountScope: session.accountScope)
        } catch is CancellationError {
            return
        } catch { self.error = session.message(for: error) }
    }

    /// 只在编辑点了「按这个重写」时调用。按原视频和所选上限中较短的时长写。
    @MainActor private func rewrite(_ result: OneClickResult) async {
        guard !rewriting else { return }
        rewriting = true; error = nil
        defer { rewriting = false }
        let client = session.api
        let scope = session.accountScope
        let before = (title: title, script: script, issues: issues)
        let retained = result.duration - sourceTrimStart
        let seconds = min(retained, targetDuration.map(Double.init) ?? retained)
        let limit = min(800, max(60, Int(seconds * 0.8 * 4.6 * selectedVoiceRate)))
        do {
            let first: RewriteResponse = try await client.post(
                "/tools/restyle", RewriteRequest(text: trimmedScript, styles: [style], form: "script",
                                                 instruction: wish.trimmingCharacters(in: .whitespacesAndNewlines),
                                                 targetChars: limit))
            var response = first
            for _ in 0..<90 {
                guard scope == session.accountScope, client.token == session.token else { return }
                if response.state == "done", let variant = response.result?.variants?.first {
                    previous = before
                    title = variant.title
                    script = variant.text
                    issues = variant.check
                    changes = variant.changes ?? []
                    return
                }
                if response.state == "failed" { throw APIError.server(response.error ?? "重写没有完成。") }
                try await Task.sleep(for: .seconds(2))
                response = try await client.get("/tools/restyle/\(first.jobId)")
            }
            error = "重写等待过久，请稍后重试。"
        } catch { self.error = session.message(for: error) }
    }

    /// 只在编辑点了「生成成片」时调用。素材已经在服务器上，这里只提交文案和选项。
    @MainActor private func generate(_ result: OneClickResult) async {
        guard (draftReviewed || takenOver != nil), !busy, !rewriting, !submitted, readyForNext,
              !usesNarration || !voice.isEmpty,
              let options = session.options else { return }
        busy = true; error = nil
        defer { busy = false }
        let scope = session.accountScope
        let fullscreen = layout == "fullscreen"
        if usesTranslation {
            if let pending = session.subtitleReview {
                if pending.sourceUploadID == result.uploadId {
                    showingSubtitles = true
                } else {
                    error = "请先完成或放弃当前的字幕校对草稿。"
                }
                return
            }
            struct Request: Encodable {
                let idempotencyKey: String
                let uploadIds: [String]
                let sourceTrimStart: Double
                let takeoverJobId: String?
            }
            struct Reply: Decodable { let id: String }
            do {
                let reply: Reply = try await session.api.post("/subtitles",
                    Request(idempotencyKey: subtitleDraftKey, uploadIds: takenOver == nil ? [result.uploadId] : [],
                            sourceTrimStart: sourceTrimStart, takeoverJobId: takenOver?.id))
                guard scope == session.accountScope, session.subtitleReview == nil else { return }
                let file = SubtitleEditStore.media(jobID: reply.id, index: 0, scope: scope)
                let material = LocalMaterial(kind: .video, fileURL: file, thumbnail: nil, duration: result.duration,
                                             pixelSize: CGSize(width: result.width, height: result.height))
                session.adoptSubtitleReview(SubtitleReviewSession(id: reply.id, materials: [material], title: editedTitle,
                                            layout: layout, frameFit: fullscreen ? "cover" : "contain",
                                            sourceUploadID: result.uploadId))
                showingSubtitles = true
            } catch { self.error = session.message(for: error) }
            return
        }
        let body = UploadJobBody(idempotencyKey: options.uploadIdempotency == true ? generationKey : nil,
                                 layout: fullscreen ? "fullscreen" : nil, frameFit: fullscreen ? "cover" : nil,
                                 voiceDelivery: usesNarration ? chosenDelivery : nil,
                                 voiceRate: usesNarration ? selectedVoiceRate : nil,
                                 targetDuration: usesNarration ? targetDuration : nil,
                                 sourceTrimStart: sourceTrimStart,
                                 uploadIds: takenOver == nil ? [result.uploadId] : [],
                                 mode: usesNarration ? "verbatim" : "source",
                                 text: usesNarration ? trimmedScript : "", title: editedTitle,
                                 date: Format.reportDay(.now), signoff: usesNarration && !session.isCreator,
                                 sourceVolume: sourceVolume < 0 ? options.sourceVolume.defaultValue : sourceVolume,
                                 duration: nil, voice: voice,
                                 music: music, bgmVolume: bgmVolume < 0 && takenOver == nil
                                     ? options.bgmVolume.defaultValue : max(0, bgmVolume))
        do {
            let path = takenOver.map { "/jobs/\($0.id)/author/generate" } ?? "/jobs/upload"
            let job: Job = try await session.api.post(path, body)
            guard scope == session.accountScope else { return }
            submitted = true
            if takenOver != nil {
                onTakeoverGenerated?(job)
            } else {
                if let id = activeRecord?.id { records.markSubmitted(id, jobID: job.id) }
                session.submitted(job)
            }
        } catch { self.error = session.message(for: error) }
    }
}

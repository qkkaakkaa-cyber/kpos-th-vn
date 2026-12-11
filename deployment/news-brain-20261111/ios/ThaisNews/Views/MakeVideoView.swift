import PhotosUI
import SwiftUI
import UIKit

/// 一个工具做完后带去「做成视频」的东西：有什么带什么，缺的在那一页补。
struct MakeVideoSeed: Hashable {
    /// 返回按钮上写的来处，例如「下载素材」。
    var backTitle = "返回"
    /// 已经下到本机的视频（下载素材）。
    var videoFile: URL? = nil
    var videoSeconds: Double? = nil
    /// 画面可以取自这篇报道的配图（从网址提取口播时就是那个网址）。
    var articleURL: String? = nil
    /// 已经写好并确认过的口播。
    var title = ""
    var narration = ""
    /// 原帖文字，供「给文案」时一键带入。
    var sourceText = ""
    /// 已经整理好的资料（例如找素材里核对过的稿）。不是口播，到了这页按风格写成口播。
    var material = ""
    /// 从新闻大脑的事件来：事件名和这件事归到一起的报道。可以改用这些报道一起写。
    var eventTopic = ""
    var eventSourceIDs: [Int] = []
}

/// 所有工具共用的出片页：画面、文案、声音三样，带来的直接显示，缺的在这里补，齐了才生成。
struct MakeVideoView: View {
    let seed: MakeVideoSeed
    @EnvironmentObject private var session: AppSession
    @Environment(\.dismiss) private var dismiss

    // 画面
    @State private var extra: [LocalMaterial] = []
    @State private var selectedPhotos: [PhotosPickerItem] = []
    @State private var importing = false
    @State private var articleURL: String
    @State private var askingPictureLink = false
    @State private var pictureLink = ""
    // 文案
    @State private var title: String
    @State private var narration: String
    @State private var issues: [ToolIssue] = []
    @State private var editing = false
    @State private var source = ScriptSource.link
    @State private var link = ""
    @State private var text = ""
    @State private var followOriginal = false
    @State private var style = "standard"
    @State private var seconds: Int?
    @State private var writing = false
    // 声音
    @State private var voice = ""
    @State private var music = ""
    @State private var voiceDelivery: String?
    @State private var voiceRate: Double?
    @State private var bgmVolume: Int?
    @State private var sourceVolume: Int?

    @State private var busy = false
    @State private var error: String?
    @State private var notice: ProcessingNotice?
    @State private var submitted = false

    enum ScriptSource: String, CaseIterable, Identifiable {
        case link, text
        var id: Self { self }
        var title: String { self == .link ? "给网址" : "给文案" }
    }

    private struct ScriptRequest: Encodable {
        var url: String? = nil
        var text: String? = nil
        let title: String
        let style: String
        let seconds: Int
    }

    private struct ScriptResponse: Decodable {
        let jobId: String
        let state: String
        let result: ToolResult?
        let error: String?
    }

    init(seed: MakeVideoSeed) {
        self.seed = seed
        _articleURL = State(initialValue: seed.articleURL ?? "")
        _title = State(initialValue: seed.title)
        _narration = State(initialValue: seed.narration)
        // 带了报道网址时，「给网址」里先填好它，直接点「写文案」就行。
        _link = State(initialValue: seed.articleURL ?? "")
        if !seed.material.isEmpty {
            _text = State(initialValue: String(seed.material.prefix(8000)))
            _source = State(initialValue: .text)
        }
    }

    // MARK: 三样东西齐不齐

    private var hasLocalMaterials: Bool { seed.videoFile != nil || !extra.isEmpty }
    private var usesArticlePictures: Bool { !hasLocalMaterials && !articleURL.isEmpty }
    private var hasPictures: Bool { hasLocalMaterials || usesArticlePictures }
    private var script: String { narration.trimmingCharacters(in: .whitespacesAndNewlines) }
    /// 照念的口播长度：自带素材最多 800 字，配原文配图最多 950 字。
    private var scriptLimit: Int { usesArticlePictures ? 950 : 800 }
    private var hasScript: Bool { (10...scriptLimit).contains(script.count) }
    private var hasVoice: Bool { !voice.isEmpty }
    private var targetDuration: Int { seconds ?? session.options?.durationDefault() ?? 60 }
    private var estimatedSeconds: Int {
        let rate = session.options?.speechRate.clamped(voiceRate ?? session.newsroom.defaultNarrationRate()) ?? 1.05
        return max(1, Int(Double(script.count) / (4.6 * rate)))
    }

    private var trimmedLink: String { link.trimmingCharacters(in: .whitespacesAndNewlines) }
    private func looksLikeLink(_ value: String) -> Bool {
        let lowered = value.lowercased()
        return (lowered.hasPrefix("https://") || lowered.hasPrefix("http://")) && value.count <= 4096 && !value.contains(" ")
    }
    private var readsAloud: Bool { source == .text && followOriginal }
    private var inputReady: Bool {
        if source == .link { return looksLikeLink(trimmedLink) }
        return (10...(followOriginal ? 800 : 8000)).contains(text.trimmingCharacters(in: .whitespacesAndNewlines).count)
    }
    private var chosenDelivery: String? {
        voiceDelivery ?? session.options?.defaultVoiceDelivery(for: style)
    }
    private var subtitle: String {
        if !hasPictures && !hasScript { return "还缺画面和文案，在下面补上" }
        if !hasPictures { return "还缺画面" }
        if !hasScript { return "还缺文案" }
        return "三样都齐了，确认后生成"
    }

    var body: some View {
        EditorToolScreen(title: "做成视频", subtitle: subtitle, backTitle: seed.backTitle) {
            HStack(spacing: 8) {
                statusChip("画面", ready: hasPictures)
                statusChip("文案", ready: hasScript)
                statusChip("声音", ready: hasVoice)
            }
            picturesCard
            scriptCard
            if hasScript, !issues.isEmpty { checkCard }
            voiceCard
            if let error { Text(error).font(NewsFonts.footnote).foregroundStyle(Theme.cautionInk) }
            mainButton
        }
        .onAppear {
            if let options = session.options {
                if voice.isEmpty { voice = options.defaultVoice }
                if music.isEmpty { music = options.defaultMusic }
                if style == "standard", let preferred = options.defaultScriptStyle { style = preferred }
            }
        }
        .onChange(of: selectedPhotos) { _, items in
            guard !items.isEmpty else { return }
            Task { await importPhotos(items) }
        }
        .alert("用哪篇报道的配图？", isPresented: $askingPictureLink) {
            TextField("粘贴报道网址", text: $pictureLink)
                .textInputAutocapitalization(.never).autocorrectionDisabled()
            Button("用它的配图") {
                let value = pictureLink.trimmingCharacters(in: .whitespacesAndNewlines)
                if looksLikeLink(value) { articleURL = value; error = nil } else { error = "请粘贴完整的报道网址。" }
            }
            Button("取消", role: .cancel) {}
        } message: {
            Text("系统会打开这个网址，用里面的新闻配图做画面。")
        }
        .sheet(item: $notice) { disclosure in
            ProcessingConsentView(notice: disclosure) { Task { await write() } }
        }
    }

    // MARK: 最上面的三个标签

    private func statusChip(_ name: String, ready: Bool) -> some View {
        HStack(spacing: 6) {
            Text(ready ? "✓" : "缺")
                .font(NewsFonts.caption.weight(.bold))
                .padding(.horizontal, 6).padding(.vertical, 1)
                .background(Theme.surface, in: Capsule())
            Text(name).font(NewsFonts.subheadline.weight(.bold))
        }
        .foregroundStyle(ready ? Theme.accentInk : Theme.cautionInk)
        .frame(maxWidth: .infinity, minHeight: 40)
        .background(ready ? Theme.accentSoft : Theme.cautionSoft, in: RoundedRectangle(cornerRadius: 10))
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(name + (ready ? "，已有" : "，还缺"))
    }

    private func card<Content: View>(_ number: Int, _ name: String, ready: Bool,
                                     @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                Text("\(number)").font(NewsFonts.footnote.weight(.heavy)).foregroundStyle(Theme.brandDeep)
                    .frame(width: 24, height: 24).background(Theme.brandSoft, in: Circle())
                Text(name).font(NewsFonts.headline)
                Spacer(minLength: 0)
                Text(ready ? "已带入" : "还缺，补一下").font(NewsFonts.caption.weight(.bold))
                    .foregroundStyle(ready ? Theme.accentInk : Theme.cautionInk)
            }
            content()
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.card, in: RoundedRectangle(cornerRadius: 14))
        .overlay {
            RoundedRectangle(cornerRadius: 14)
                .strokeBorder(ready ? Theme.cardLine : Theme.cautionInk.opacity(0.45), lineWidth: 1.5)
        }
    }

    // MARK: 1 画面

    private var picturesCard: some View {
        card(1, "画面", ready: hasPictures) {
            if seed.videoFile != nil {
                HStack(spacing: 12) {
                    Image(systemName: "play.rectangle.fill").font(.title2).foregroundStyle(Theme.brand)
                        .frame(width: 56, height: 72).background(Theme.brandSoft, in: RoundedRectangle(cornerRadius: 8))
                    VStack(alignment: .leading, spacing: 3) {
                        Text("带来的视频").font(NewsFonts.body.weight(.semibold))
                        if let duration = seed.videoSeconds, duration > 0 {
                            Text("\(Int(duration.rounded())) 秒").font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                        }
                    }
                }
            }
            ForEach(Array(extra.enumerated()), id: \.element.id) { index, material in
                HStack {
                    Label("补充素材 \(index + 1)", systemImage: material.kind == .video ? "video" : "photo")
                    Spacer()
                    Button {
                        LocalStorage.delete([material.fileURL])
                        extra.removeAll { $0.id == material.id }
                    } label: { Image(systemName: "xmark.circle.fill").foregroundStyle(Theme.inkMuted) }
                        .accessibilityLabel("删除补充素材 \(index + 1)")
                }.font(NewsFonts.footnote)
            }
            if usesArticlePictures {
                VStack(alignment: .leading, spacing: 4) {
                    Label("用这篇报道的配图", systemImage: "photo.on.rectangle").font(NewsFonts.body.weight(.semibold))
                    Text(articleURL).font(NewsFonts.caption).foregroundStyle(Theme.inkMuted).lineLimit(2)
                    Text("广告和无关图片会自动去掉；可用的图不够时会提示你换一种补法。")
                        .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                }
            } else if !articleURL.isEmpty {
                Text("已经加了自己的素材，这条视频只用这些素材，不再取报道配图。")
                    .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
            }
            HStack(spacing: 8) {
                PhotosPicker(selection: $selectedPhotos,
                             maxSelectionCount: max(1, (session.options?.uploadLimits.files ?? 8) - extra.count - (seed.videoFile == nil ? 0 : 1)),
                             matching: .any(of: [.images, .videos]), preferredItemEncoding: .compatible) {
                    Text(importing ? "正在读取…" : "从相册加")
                }.disabled(importing || busy)
                Button(usesArticlePictures ? "换一篇报道" : "给网址取配图") {
                    pictureLink = articleURL
                    askingPictureLink = true
                }.disabled(busy)
            }.buttonStyle(SoftButtonStyle())
            if !hasPictures {
                Text("两种补法：相册里的图片或视频；给一个报道网址，用它的配图。也可以先回去用「找素材」找这件事的报道和帖子视频。")
                    .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
            }
        }
    }

    // MARK: 2 文案

    private var scriptCard: some View {
        card(2, "文案", ready: hasScript) {
            if !script.isEmpty && !writing {
                VStack(alignment: .leading, spacing: 6) {
                    if !title.isEmpty { Text(title).font(NewsFonts.body.weight(.heavy)) }
                    if editing {
                        EditorToolField(title: "修改口播", placeholder: "输入口播", text: $narration, height: 180)
                    } else {
                        Text(script).font(NewsFonts.subheadline).textSelection(.enabled)
                    }
                    Text("\(script.count) 字 · 预计 \(estimatedSeconds) 秒")
                        .font(NewsFonts.caption).foregroundStyle(hasScript ? Theme.inkMuted : Theme.cautionInk)
                    if !hasScript {
                        Text("照念的口播需要 10 到 \(scriptLimit) 字，请改短或重写。")
                            .font(NewsFonts.caption).foregroundStyle(Theme.cautionInk)
                    }
                }
                .padding(12).frame(maxWidth: .infinity, alignment: .leading)
                .background(Theme.well, in: RoundedRectangle(cornerRadius: 12))
                HStack(spacing: 8) {
                    Button(editing ? "完成修改" : "改文案") { editing.toggle() }
                    Button("重新准备") { narration = ""; title = ""; issues = []; editing = false }
                    Button("复制") { UIPasteboard.general.string = [title, script].filter { !$0.isEmpty }.joined(separator: "\n\n") }
                }.buttonStyle(SoftButtonStyle()).disabled(busy)
            } else {
                Picker("文案来源", selection: $source) {
                    ForEach(ScriptSource.allCases) { item in Text(item.title).tag(item) }
                }.pickerStyle(.segmented)
                if source == .link {
                    TextField("粘贴这条新闻的报道网址", text: $link)
                        .textInputAutocapitalization(.never).autocorrectionDisabled().keyboardType(.URL)
                        .padding(12).editorToolBorder()
                    HStack(spacing: 8) {
                        Button("粘贴") {
                            if let pasted = UIPasteboard.general.string { link = pasted.trimmingCharacters(in: .whitespacesAndNewlines) }
                        }
                        if !articleURL.isEmpty { Button("用取配图的那篇") { link = articleURL } }
                    }.buttonStyle(SoftButtonStyle())
                    Text("系统打开网址读完整报道，按选的风格写。写好先给你看。")
                        .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                    if !seed.eventSourceIDs.isEmpty {
                        // 只读一篇不够时：把这件事的多家报道一起核对、写稿，写完同样回到「做成视频」。
                        NavigationLink {
                            SourceDraftView(topic: seed.eventTopic, sourceIDs: Array(seed.eventSourceIDs.prefix(12)))
                        } label: {
                            Label("改用本事件 \(min(12, seed.eventSourceIDs.count)) 条报道一起写", systemImage: "square.stack.3d.up")
                                .frame(maxWidth: .infinity)
                        }.buttonStyle(SoftButtonStyle())
                        Text("会先读这些报道的正文，核对前因、经过和最新进展，再写稿。比只读一篇慢，但来龙去脉更全。")
                            .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                    }
                } else {
                    EditorToolField(title: "文案", placeholder: "输入要点、粘贴资料或输入已经写好的口播", text: $text)
                    HStack(spacing: 8) {
                        Button("粘贴") { if let pasted = UIPasteboard.general.string { text = pasted } }
                        if !seed.sourceText.isEmpty { Button("用原帖文字") { text = seed.sourceText } }
                    }.buttonStyle(SoftButtonStyle())
                    Picker("写作方式", selection: $followOriginal) {
                        Text("按所选风格写").tag(false)
                        Text("照我写的念").tag(true)
                    }.pickerStyle(.segmented)
                }
                if !readsAloud, let options = session.options, let styles = options.scriptStyles {
                    ScriptStylePicker(styles: styles, selection: Binding(
                        get: { style }, set: { if let value = $0 { style = value } }))
                }
            }
        }
    }

    private var checkCard: some View {
        VStack(alignment: .leading, spacing: 8) {
            ForEach(issues, id: \.self) { issue in
                Text("请核对 \(issue.value)：\(issue.reason)").font(NewsFonts.caption).foregroundStyle(Theme.cautionInk)
            }
        }
        .padding(12).frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.cautionSoft, in: RoundedRectangle(cornerRadius: 10))
    }

    // MARK: 3 声音

    private var voiceCard: some View {
        card(3, "声音", ready: hasVoice) {
            if let options = session.options {
                GenerationDurationPicker(durations: options.durationChoices(), selection: Binding(
                    get: { targetDuration }, set: { seconds = $0 }))
                GenerationSoundSettings(options: options, voice: $voice, music: $music, bgmVolume: Binding(
                    get: { bgmVolume ?? options.bgmVolume.defaultValue }, set: { bgmVolume = $0 }),
                    voiceDelivery: $voiceDelivery, voiceRate: $voiceRate, style: style,
                    defaultRate: session.newsroom.defaultNarrationRate())
                if seed.videoFile != nil || extra.contains(where: { $0.kind == .video }) {
                    GenerationSourceVolume(options: options, volume: Binding(
                        get: { sourceVolume ?? options.sourceVolume.defaultValue }, set: { sourceVolume = $0 }))
                }
            } else {
                Text("正在读取配音和配乐…").font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
            }
        }
    }

    // MARK: 主按钮：缺文案时是「写文案」，缺画面时不可点，齐了才是「生成视频」

    @ViewBuilder private var mainButton: some View {
        if submitted {
            Label("已提交，到「记录」看进度", systemImage: "checkmark.circle.fill")
                .font(NewsFonts.body.weight(.semibold)).foregroundStyle(Theme.accentInk)
                .frame(maxWidth: .infinity, minHeight: 52)
            Button("查看记录") { dismiss(); session.showHistory() }.buttonStyle(SoftButtonStyle())
        } else if script.isEmpty || writing {
            Button { Task { await write() } } label: {
                Label(writing ? "正在写文案…" : (readsAloud ? "用这段文案" : "写文案"), systemImage: "pencil")
            }
            .buttonStyle(PrimaryButtonStyle())
            .disabled(writing || importing || !inputReady)
        } else {
            Button { Task { await generate() } } label: {
                Label(generateLabel, systemImage: "film")
            }
            .buttonStyle(PrimaryButtonStyle())
            .disabled(busy || editing || importing || !hasPictures || !hasScript || !hasVoice
                      || (hasLocalMaterials && session.uploadProgress?.active == true))
        }
    }

    private var generateLabel: String {
        if busy { return "正在提交…" }
        if !hasPictures { return "补上画面后可生成" }
        if !hasScript { return "文案改好后可生成" }
        return "生成视频"
    }

    // MARK: 动作

    @MainActor private func importPhotos(_ items: [PhotosPickerItem]) async {
        guard !importing else { return }
        importing = true
        error = nil
        defer { importing = false; selectedPhotos = [] }
        let room = (session.options?.uploadLimits.files ?? 8) - extra.count - (seed.videoFile == nil ? 0 : 1)
        for item in items.prefix(max(0, room)) {
            do { extra.append(try await MediaPrep.load(item)) }
            catch { self.error = "有素材无法读取，请重新选择。" }
        }
    }

    @MainActor private func write() async {
        guard !writing else { return }
        let input = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if readsAloud {
            narration = input
            if title.isEmpty { title = seed.title }
            issues = []
            return
        }
        guard let processing = session.options?.processing else {
            error = "服务器暂未提供数据处理说明。"
            return
        }
        guard session.hasProcessingConsent(processing) else { notice = processing; return }
        writing = true; error = nil
        defer { writing = false }
        let client = session.api
        let scope = session.accountScope
        let fromLink = source == .link
        let address = trimmedLink
        do {
            let request = fromLink
                ? ScriptRequest(url: address, title: "", style: style, seconds: targetDuration)
                : ScriptRequest(text: input, title: String(seed.title.prefix(180)), style: style, seconds: targetDuration)
            let first: ScriptResponse = try await client.post("/tools/script", request)
            var response = first
            for _ in 0..<120 {
                guard scope == session.accountScope, client.token == session.token else { return }
                if response.state == "done", let output = response.result, let body = output.script {
                    title = output.title ?? seed.title
                    narration = body
                    issues = output.check ?? []
                    // 文案来自一篇报道而画面还空着时，顺手用这篇报道的配图。
                    if fromLink, !hasLocalMaterials, articleURL.isEmpty { articleURL = address }
                    return
                }
                if response.state == "failed" { throw APIError.server(response.error ?? "口播生成失败。") }
                try await Task.sleep(for: .seconds(2))
                response = try await client.get("/tools/script/\(first.jobId)")
            }
            error = "写文案等待过久，请稍后重试。"
        } catch { self.error = session.message(for: error) }
    }

    @MainActor private func generate() async {
        guard !busy, !editing, !importing, hasPictures, hasScript, hasVoice else { return }
        busy = true; error = nil
        defer { busy = false }
        let scope = session.accountScope
        let chosenTitle = title
        let chosenText = script
        let chosenVoice = voice
        let chosenMusic = music
        let delivery = chosenDelivery
        let chosenVoiceRate = voiceRate ?? session.newsroom.defaultNarrationRate()
        let musicVolume = bgmVolume ?? session.options?.bgmVolume.defaultValue ?? 0
        let originalVolume = sourceVolume ?? session.options?.sourceVolume.defaultValue ?? 10
        let length = targetDuration
        do {
            if hasLocalMaterials {
                var materials = extra
                if let file = seed.videoFile {
                    let video = try await MediaPrep.copyVideoMaterial(file)
                    guard scope == session.accountScope, session.uploadProgress?.active != true else {
                        LocalStorage.delete([video.fileURL])
                        return
                    }
                    materials.insert(video, at: 0)
                }
                let day = Format.reportDay(.now)
                session.startUpload(materials: materials, title: chosenTitle, openProgress: false) { ids in
                    UploadJobBody(voiceDelivery: delivery, voiceRate: chosenVoiceRate, targetDuration: length,
                                  uploadIds: ids, mode: "verbatim", text: chosenText,
                                  title: chosenTitle, date: day, signoff: true, sourceVolume: originalVolume, duration: nil,
                                  voice: chosenVoice, music: chosenMusic, bgmVolume: musicVolume)
                }
                extra = []
            } else {
                let job: Job = try await session.api.post(
                    "/jobs", CreateJobBody(url: articleURL, duration: length,
                                           voice: chosenVoice, music: chosenMusic, bgmVolume: musicVolume, deep: false,
                                           voiceDelivery: delivery, voiceRate: chosenVoiceRate,
                                           narration: chosenText, targetDuration: length))
                guard scope == session.accountScope else { return }
                session.submitted(job)
            }
            submitted = true
        } catch { self.error = session.message(for: error) }
    }
}

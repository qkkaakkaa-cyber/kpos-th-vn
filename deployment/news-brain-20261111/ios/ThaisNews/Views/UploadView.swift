import PhotosUI
import SwiftUI
import UIKit

struct UploadView: View {
    @EnvironmentObject private var session: AppSession
    @Environment(\.scenePhase) private var scenePhase
    private let onBack: (() -> Void)?
    private let openProgressAfterSubmit: Bool
    private let editingWork: Bool
    @AppStorage private var voice: String
    @AppStorage private var music: String
    @AppStorage private var duration: Int
    @AppStorage private var bgmVolume: Int
    @AppStorage private var sourceVolume: Int
    @State private var keepSourceIntro = false

    init(newsroom: Newsroom, draftTitle: String? = nil, narration: String? = nil,
         workMaterials: [LocalMaterial]? = nil, workLayout: String? = nil,
         workFrameFit: String? = nil, workScriptStyle: String? = nil,
         originalAudio: Bool = false, originalSubtitles: Bool = true,
         openProgressAfterSubmit: Bool = false, onBack: (() -> Void)? = nil) {
        self.onBack = onBack
        self.openProgressAfterSubmit = openProgressAfterSubmit
        self.editingWork = workMaterials != nil
        _voice = AppStorage(wrappedValue: "", newsroom.preferenceKey("voice"))
        _music = AppStorage(wrappedValue: "", newsroom.preferenceKey("music"))
        let durationKey = newsroom == .thailand ? "manualNarrationDuration" : "uploadDuration"
        _duration = AppStorage(wrappedValue: 0, newsroom.preferenceKey(durationKey))
        _bgmVolume = AppStorage(wrappedValue: -1, newsroom.preferenceKey("bgm"))
        _sourceVolume = AppStorage(wrappedValue: -1, newsroom.preferenceKey("sourceVolume"))
        if let narration {
            _text = State(initialValue: narration)
            _title = State(initialValue: draftTitle ?? "")
            _rewrite = State(initialValue: false)
        }
        if let workMaterials {
            _materials = State(initialValue: workMaterials)
            _layout = State(initialValue: workLayout ?? "newsroom")
            _frameFit = State(initialValue: workFrameFit ?? "contain")
            _scriptStyle = State(initialValue: workScriptStyle)
            _subtitleOnly = State(initialValue: originalAudio)
            _sourceSubtitles = State(initialValue: originalSubtitles)
        }
    }

    @State private var recoveryReady = false
    @State private var recoveryScope = ""
    @State private var recoveryPending = false
    @State private var recoverySubmitting = false
    @State private var options: Options?
    @FocusState private var textFocused: Bool
    @State private var scriptStyle: String?
    /// 口播方式；nil 表示没改过，由服务器按文案风格取默认。
    @State private var voiceDelivery: String?
    @State private var voiceRate: Double?
    @State private var pickerItems: [PhotosPickerItem] = []
    @State private var materials: [LocalMaterial] = []
    @State private var importing = false
    @State private var rewrite = true
    @State private var subtitleOnly = false
    @State private var sourceSubtitles = true
    @State private var showingSubtitleReview = false
    @State private var layout = "newsroom"
    @State private var frameFit = "contain"
    @State private var brandImage: UIImage?
    @State private var text = ""
    @State private var title = ""
    @State private var reportDate = Date()
    @State private var signoff = true
    @State private var error: String?
    @State private var processingNotice: ProcessingNotice?
    @State private var savedDraft: UploadDraftStore.Preview?
    @State private var draftWorking = false
    @State private var draftMessage: String?
    @State private var draftPreview: UploadDraftStore.Preview?
    @State private var confirmDraftRestore = false
    @State private var confirmDraftRemoval = false
    @State private var showingFinishedWork = false
    /// 已经从别处带进来的文件，同一条不重复加。
    @State private var handedFiles: [URL: UUID] = [:]

    private var busy: Bool { session.uploadProgress?.active == true }
    private var maxFiles: Int { options?.uploadLimits.files ?? 8 }
    private var subtitleLayouts: [UploadLayout] { options?.manualSubtitleLayouts ?? [] }
    private var availableLayouts: [UploadLayout] {
        subtitleOnly ? subtitleLayouts : options?.uploadLayouts ?? []
    }
    private var textLimit: Int {
        rewrite ? (options?.uploadLimits.materialChars ?? 6000) : (options?.uploadLimits.scriptChars ?? 800)
    }
    private var trimmedText: String { text.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var hasDraftContent: Bool {
        !materials.isEmpty || !trimmedText.isEmpty || !title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }
    private var draftControlsDisabled: Bool { busy || importing || draftWorking }
    private var problem: String? {
        if subtitleOnly {
            if session.subtitleReview != nil { return nil }
            if materials.isEmpty { return "请先选择带原声的视频" }
            if materials.contains(where: { $0.kind != .video }) { return "请移除图片素材" }
            if materials.reduce(0, { $0 + $1.duration }) > 600 { return "视频合计最多 10 分钟" }
            let limit = options?.uploadLimits.videoChunkUpload == true
                ? Int64(options?.uploadLimits.videoMb ?? 200) * 1024 * 1024 : MediaPrep.uploadLimitBytes
            if options?.uploadLimits.unrestrictedVideoSize != true,
               materials.contains(where: { $0.fileSize > limit }) {
                return "单段视频最多 \(limit / 1024 / 1024) MB"
            }
            if !availableLayouts.contains(where: { $0.id == layout && $0.available }) {
                return "请选择可用的成片版式"
            }
            if title.trimmingCharacters(in: .whitespacesAndNewlines).count > 100 { return "标题最多 100 字" }
            return nil
        }
        if materials.isEmpty { return session.isCreator ? "请先选择图片或视频" : "请先选择新闻图片或视频" }
        if layout == "fullscreen" {
            if options?.uploadLayouts?.first(where: { $0.id == layout })?.available != true {
                return "此工作区暂不能使用全屏竖版"
            }
            if materials.contains(where: { $0.pixelSize.width <= 0 || $0.pixelSize.height <= 0 }) {
                return "有素材的尺寸无法读取，请重新选择"
            }
        }
        if rewrite && trimmedText.count < 40 { return "资料至少40字" }
        if !rewrite && trimmedText.count < 10 { return "口播文案至少10字" }
        if trimmedText.count > textLimit { return "文字超过\(textLimit)字" }
        if title.trimmingCharacters(in: .whitespacesAndNewlines).count > 100 { return "标题最多 100 字" }
        return nil
    }

    var body: some View {
        GeometryReader { geometry in
            if UIDevice.current.userInterfaceIdiom == .pad && geometry.size.width >= 700 {
                HStack(spacing: 0) {
                    uploadForm {
                        modeSection
                        materialSections
                        if !subtitleOnly { writingSection }
                    }
                    .frame(width: (geometry.size.width - 1) * 0.54)
                    Divider()
                    uploadForm {
                        layoutOptions
                        settingsSections
                    }
                }
            } else {
                uploadForm {
                    modeSection
                    materialSections
                    layoutOptions
                    if !subtitleOnly { writingSection }
                    settingsSections
                }
            }
        }
        .background(Theme.groupedPage)
        .disabled(draftWorking || busy)
        .safeAreaInset(edge: .bottom) {
            VStack(alignment: .leading, spacing: 8) {
                if let error {
                    Text(error).font(NewsFonts.footnote).foregroundStyle(Theme.cautionInk)
                }
                if subtitleOnly, let progress = session.uploadProgress {
                    Text(progress.failure ?? progress.message)
                        .font(NewsFonts.footnote)
                        .foregroundStyle(progress.failure == nil ? Theme.inkMuted : Theme.cautionInk)
                    if progress.active {
                        ProgressView(value: Double(progress.overallPercent), total: 100)
                    } else {
                        HStack {
                            Button("继续上传") { session.retryUpload() }
                            Button("返回编辑") { session.editStoppedUpload() }
                        }
                        .buttonStyle(.borderless)
                    }
                }
                Button {
                    if busy { session.showHistory() }
                    else if subtitleOnly, session.subtitleReview != nil { showingSubtitleReview = true }
                    else { submit() }
                } label: {
                    Text(busy ? "查看上传进度" : problem ?? (subtitleOnly
                        ? (session.subtitleReview == nil ? (sourceSubtitles ? "生成中文字幕" : "预览无字幕成片") : "继续编辑成片")
                        : "用这些素材生成视频"))
                }
                .buttonStyle(PrimaryButtonStyle())
                .disabled(!busy && (draftControlsDisabled || problem != nil || options == nil))
            }
            .padding(.horizontal, 20)
            .padding(.vertical, 12)
            .bottomActionBar()
        }
        .navigationTitle(HomeTool.manual.title)
        .toolbar {
            if let onBack {
                ToolbarItem(placement: .topBarLeading) {
                    Button(action: onBack) { Label("返回", systemImage: "chevron.left") }
                        .labelStyle(.iconOnly)
                        .disabled(busy)
                }
            }
            ToolbarItemGroup(placement: .topBarTrailing) {
                Button("查看草稿") { Task { await viewDraft() } }
                    .disabled(draftControlsDisabled)
                Button("保存草稿") { Task { await saveDraft() } }
                    .disabled(draftControlsDisabled || !hasDraftContent)
            }
        }
        .toast($draftMessage)
        .sheet(isPresented: $showingFinishedWork) {
            FinishedWorkUploadView()
        }
        .sheet(isPresented: $showingSubtitleReview) {
            if let review = session.subtitleReview {
                SubtitleReviewView(review: review, layouts: subtitleLayouts)
            }
        }
        .onChange(of: session.subtitleReview?.id, initial: true) { previous, id in
            showingSubtitleReview = id != nil
            if let review = session.subtitleReview {
                subtitleOnly = true
                sourceSubtitles = review.subtitleEnabled
            }
            if previous != nil, id == nil, recoveryScope == session.accountScope {
                recoveryPending = false
                title = ""; text = ""
                Task { try? await UploadDraftStore.recovery.remove(scope: recoveryScope) }
            }
        }
        .onChange(of: showingSubtitleReview) { _, showing in
            if !showing, let review = session.subtitleReview {
                sourceSubtitles = review.subtitleEnabled
            }
        }
        .sheet(item: $draftPreview) { draft in
            NavigationStack {
                Form {
                    Section {
                        Text(draft.displayTitle)
                            .font(NewsFonts.body.weight(.semibold))
                        Text(draft.date.formatted(date: .abbreviated, time: .shortened))
                            .foregroundStyle(Theme.inkMuted)
                        Label("\(draft.materialCount) 个素材", systemImage: "photo.on.rectangle")
                    }
                    Section("正文") {
                        Text(draft.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? "未填写正文" : draft.text)
                            .textSelection(.enabled)
                    }
                    Section {
                        Button("继续编辑") {
                            if hasDraftContent { confirmDraftRestore = true }
                            else { openDraft() }
                        }
                    }
                }
                .confirmationDialog("用本地草稿替换当前编辑？", isPresented: $confirmDraftRestore, titleVisibility: .visible) {
                    Button("载入草稿", role: .destructive) { openDraft() }
                    Button("取消", role: .cancel) {}
                }
                .navigationTitle("本地草稿")
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) {
                        Button("关闭") { draftPreview = nil }
                    }
                }
            }
        }
        .confirmationDialog("删除本地草稿？", isPresented: $confirmDraftRemoval, titleVisibility: .visible) {
            Button("删除草稿", role: .destructive) { Task { await removeDraft() } }
            Button("取消", role: .cancel) {}
        }
        .sheet(item: $processingNotice) { notice in
            ProcessingConsentView(notice: notice) {
                submit()
            }
        }
        .disabled(recoverySubmitting)
        .scrollDismissesKeyboard(.interactively)
        .task { await loadOptions() }
        .task(id: session.accountScope) {
            draftPreview = nil
            savedDraft = nil
            recoveryReady = false
            recoveryScope = session.accountScope
            await loadDraft()
            if !editingWork, !hasDraftContent, !busy, session.subtitleReview == nil {
                await restoreDraft(from: .recovery, automatic: true)
            }
            if recoveryScope == session.accountScope { recoveryReady = !editingWork }
        }
        .task(id: recoveryKey) {
            guard recoveryReady, !recoveryPending, !importing, !busy else { return }
            do { try await Task.sleep(for: .milliseconds(500)) } catch { return }
            await saveRecovery()
        }
        .onChange(of: scenePhase) { _, phase in
            if phase != .active { Task { await saveRecovery() } }
        }
        .onDisappear { Task { await saveRecovery() } }
        .onChange(of: session.lastSubmittedJob?.id) { _, id in
            guard id != nil, recoveryPending, recoveryScope == session.accountScope else { return }
            recoveryPending = false
            if !hasDraftContent { Task { try? await UploadDraftStore.recovery.remove(scope: recoveryScope) } }
        }
        .task(id: "\(layout)-\(subtitleOnly)") {
            guard layout == "fullscreen", brandImage == nil else { return }
            do {
                let request = try session.api.request("GET", subtitleOnly
                    ? "/subtitles/appearance/fullscreen" : "/layouts/brand.png")
                let (data, response) = try await URLSession.shared.data(for: request)
                try Task.checkCancellation()
                if (response as? HTTPURLResponse)?.statusCode == 200 { brandImage = UIImage(data: data) }
            } catch { }
        }
        .onChange(of: session.uploadFormReturn?.id, initial: true) { _, _ in
            guard !editingWork, let form = session.uploadFormReturn else { return }
            session.uploadFormReturn = nil
            restore(form)
        }
        .onChange(of: session.uploadHandoff?.id, initial: true) { _, _ in
            guard !editingWork, onBack != nil, let handoff = session.uploadHandoff else { return }
            session.uploadHandoff = nil
            Task { await accept(handoff) }
        }
        .onChange(of: pickerItems) { _, items in
            guard !items.isEmpty else { return }
            Task { await importItems(items) }
        }
    }

    private func uploadForm<Content: View>(@ViewBuilder content: () -> Content) -> some View {
        Form(content: content)
            .groupedPage()
            .listSectionSpacing(20)
            .scrollDismissesKeyboard(.interactively)
    }

    @ViewBuilder
    private var modeSection: some View {
        if options?.manualSubtitleTranslation == true {
            Section {
                if session.newsroom == .thailand {
                    NewsSegmentedPicker(choices: [(0, "口播成片"), (1, "原声字幕"), (2, "原声无字幕")],
                                        selection: Binding(
                                            get: { subtitleOnly ? (sourceSubtitles ? 1 : 2) : 0 },
                                            set: { mode in
                                                subtitleOnly = mode != 0
                                                sourceSubtitles = mode != 2
                                                if mode != 0 {
                                                    session.subtitleReview?.subtitleEnabled = sourceSubtitles
                                                }
                                            }))
                } else {
                    NewsSegmentedPicker(choices: [(false, "口播成片"), (true, "仅翻译字幕")],
                                        selection: $subtitleOnly)
                }
                if subtitleOnly {
                    Text(sourceSubtitles ? "保留原声，按素材顺序生成中文字幕。出片前可以逐句试听和校对。"
                         : "保留原声、画面、标题和封面，不添加新字幕。原视频自带的文字保留。")
                        .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                }
            }
            .cardRows()
        }
    }

    @ViewBuilder
    private var materialSections: some View {
        if onBack == nil, options?.finishedWorkImport == true, options?.worksBoard != true, !session.isCreator {
            Section {
                Button { showingFinishedWork = true } label: {
                    LinkRow(icon: "film", title: "上传已剪作品", detail: "自动提取封面，保存到记录")
                }
                .buttonStyle(.plain)
            }
            .cardRows()
        }
        if let savedDraft {
            Section {
                Button {
                    Task { await viewDraft() }
                } label: {
                    HStack {
                        Label {
                            VStack(alignment: .leading) {
                                Text("查看本地草稿")
                                Text(savedDraft.displayTitle)
                                    .font(NewsFonts.caption)
                                    .foregroundStyle(Theme.inkMuted)
                                    .lineLimit(2)
                            }
                        } icon: {
                            Image(systemName: "doc.text")
                        }
                        Spacer()
                        Text(savedDraft.date.formatted(date: .abbreviated, time: .shortened))
                            .font(NewsFonts.caption)
                            .foregroundStyle(Theme.inkMuted)
                    }
                }
                .disabled(draftControlsDisabled)
                Button("删除本地草稿", role: .destructive) { confirmDraftRemoval = true }
                    .disabled(draftControlsDisabled)
            }
            .cardRows()
        }
        Section {
            if !materials.isEmpty {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 10) {
                        ForEach(materials) { material in
                            MaterialThumb(material: material) {
                                materials.removeAll { $0.id == material.id }
                                LocalStorage.delete([material.fileURL])
                            }
                        }
                    }
                    .padding(8)
                }
                .inputWell()
                .listRowSeparator(.hidden)
            }
            PhotosPicker(selection: $pickerItems,
                         maxSelectionCount: max(1, maxFiles - materials.count),
                         matching: subtitleOnly ? .videos : .any(of: [.images, .videos]),
                         preferredItemEncoding: .compatible) {
                HStack {
                    Label(materials.isEmpty
                          ? (subtitleOnly ? "从相册选择视频" : "从相册选择图片或视频")
                          : "继续添加", systemImage: "plus.circle.fill")
                        .foregroundStyle(Theme.brand)
                    Spacer()
                    if importing { ProgressView() }
                }
            }
            .disabled(busy || importing || materials.count >= maxFiles)
        } header: {
            FormSectionTitle((session.isCreator ? "素材" : "新闻素材") + "（\(materials.count)/\(maxFiles)）")
        } footer: {
            Text(subtitleOnly ? "视频按添加顺序播放，合计最多 10 分钟。"
                 : "视频和图片可以混用。证件、车牌、未打码的人脸请先自行打码。")
        }
        .cardRows()
    }

    @ViewBuilder
    private var layoutOptions: some View {
        if !availableLayouts.isEmpty {
            layoutSection(availableLayouts).cardRows()
        }
    }

    private var writingSection: some View {
        Section {
            NewsSegmentedPicker(choices: [(true, "按模板改写"), (false, "原样配音")], selection: $rewrite)
                .listRowSeparator(.hidden)
            ZStack(alignment: .topLeading) {
                if text.isEmpty {
                    Text(rewrite ? (session.isCreator
                                    ? "粘贴文章、资料或自己写的要点，中文、泰文、英文都可以。系统写成口播。"
                                    : "粘贴新闻原文、通稿或自己整理的资料，中文、泰文、英文都可以。系统按中文社模板写成口播。")
                                 : "这段文字会原样配音并生成字幕，系统不改写。")
                        .foregroundStyle(.tertiary)
                        .padding(.top, 8)
                        .padding(.leading, 4)
                }
                TextEditor(text: $text)
                    .frame(minHeight: 160)
                    .scrollContentBackground(.hidden)
                    .focused($textFocused)
            }
            .padding(.horizontal, 8)
            .padding(.vertical, 4)
            .inputWell(focused: textFocused)
            .listRowSeparator(.hidden)
            HStack {
                Spacer()
                Text("\(trimmedText.count)/\(textLimit)字")
                    .font(NewsFonts.caption)
                    .foregroundStyle(trimmedText.count > textLimit ? Theme.cautionInk : Theme.inkMuted)
            }
        } header: {
            FormSectionTitle(rewrite ? (session.isCreator ? "资料或文稿" : "新闻资料或文稿") : "口播文案")
        }
        .cardRows()
    }

    @ViewBuilder
    private var settingsSections: some View {
        if subtitleOnly {
            Section("成片信息") {
                TextField("标题（选填）", text: $title)
            }
            .cardRows()
        } else {
            narrationSettings
        }
    }

    @ViewBuilder
    private var narrationSettings: some View {
        if rewrite, let styles = options?.scriptStyles, !styles.isEmpty {
            Section {
                ScriptStylePicker(styles: styles, selection: $scriptStyle).disabled(busy)
            }
            .cardRows()
        }

        Section {
            // 普通版不加「X月X日报道」署名，报道日期用不上。
            if !session.isCreator {
                DatePicker("报道日期", selection: $reportDate, displayedComponents: .date)
            }
            if !rewrite && !session.isCreator {
                Toggle("结尾加“\(session.brand)X月X日报道”", isOn: $signoff)
            }
            TextField("自定义标题（留空自动生成）", text: $title)
        } header: {
            FormSectionTitle("其他设置")
        }
        .cardRows()

        if let options {
            Section {
                if let seconds = options.manualSourceIntroSeconds, seconds > 0,
                   materials.contains(where: { $0.kind == .video }) {
                    Toggle("片头保留 \(seconds) 秒原声", isOn: $keepSourceIntro)
                        .disabled(sourceIntroLength == nil)
                    Text(sourceIntroLength == nil
                         ? "请把至少 \(seconds) 秒、带声音的视频放在第一位。"
                         : "适合现场声或采访。口播、字幕和配乐在原声之后接入。")
                        .font(NewsFonts.caption)
                        .foregroundStyle(Theme.inkMuted)
                }
                GenerationDurationPicker(durations: manualDurations(options), selection: $duration,
                                         automaticNarration: session.newsroom == .thailand)
                GenerationSoundSettings(options: options, voice: $voice, music: $music,
                                        bgmVolume: $bgmVolume, voiceDelivery: $voiceDelivery,
                                        voiceRate: $voiceRate,
                                        style: rewrite ? scriptStyle : nil,
                                        defaultRate: session.newsroom.defaultNarrationRate(layout: layout))
                if materials.contains(where: { $0.kind == .video }) {
                    GenerationSourceVolume(options: options, volume: Binding(
                        get: { max(0, sourceVolume) }, set: { sourceVolume = $0 }))
                }
            }
            .disabled(busy)
            .cardRows()
        }
    }

    private var sourceIntroLength: Int? {
        guard let seconds = options?.manualSourceIntroSeconds, seconds > 0,
              let first = materials.first, first.kind == .video,
              first.duration >= Double(seconds) else { return nil }
        return seconds
    }

    @ViewBuilder
    private func layoutSection(_ layouts: [UploadLayout]) -> some View {
        Section {
            ForEach(layouts) { choice in
                Button { layout = choice.id } label: {
                    HStack(alignment: .top, spacing: 10) {
                        Image(systemName: layout == choice.id ? "checkmark.circle.fill" : "circle")
                            .foregroundStyle(choice.available ? Theme.brand : Theme.inkMuted)
                        VStack(alignment: .leading, spacing: 4) {
                            Text(choice.name).font(NewsFonts.subheadline.weight(.semibold))
                            Text(choice.available ? choice.description : (choice.reason ?? "此工作区暂不能选择"))
                                .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .choiceRow(selected: layout == choice.id)
                }
                .buttonStyle(.plain)
                .listRowSeparator(.hidden)
                .listRowInsets(EdgeInsets(top: 5, leading: 14, bottom: 5, trailing: 14))
                .disabled(busy || !choice.available)
                .accessibilityLabel(choice.name)
                .accessibilityAddTraits(layout == choice.id ? .isSelected : [])
            }
            if layout == "fullscreen" {
                if materials.contains(where: { !isVertical($0) }) {
                    Text("包含横屏或非标准竖屏素材，请选择画面处理方式。")
                        .font(NewsFonts.caption).foregroundStyle(Theme.cautionInk)
                    Picker("画面处理", selection: $frameFit) {
                        Text("完整保留，模糊补边").tag("contain")
                        Text("裁满画面").tag("cover")
                    }
                    .disabled(busy)
                }
                ScrollView(.horizontal) {
                    HStack(alignment: .top, spacing: 12) {
                        ForEach(Array(materials.enumerated()), id: \.element.id) { index, material in
                            VStack(alignment: .leading, spacing: 4) {
                                layoutPreview(material)
                                Text("第\(index + 1)个 · \(Int(material.pixelSize.width))×\(Int(material.pixelSize.height))")
                                    .font(NewsFonts.caption2).foregroundStyle(Theme.inkMuted)
                            }
                        }
                    }
                }
            }
        } header: {
            FormSectionTitle("成片版式")
        }
    }

    private func isVertical(_ material: LocalMaterial) -> Bool {
        let size = material.pixelSize
        return size.height > 0 && (0.50...0.62).contains(size.width / size.height)
    }

    private func layoutPreview(_ material: LocalMaterial) -> some View {
        ZStack {
            Color.black
            if let thumbnail = material.thumbnail {
                Image(uiImage: thumbnail).resizable().scaledToFill().blur(radius: 12).opacity(0.7)
                Image(uiImage: thumbnail).resizable()
                    .aspectRatio(material.pixelSize.width / max(1, material.pixelSize.height),
                                 contentMode: frameFit == "cover" || isVertical(material) ? .fill : .fit)
            }
            if let brandImage { Image(uiImage: brandImage).resizable().scaledToFit() }
        }
        .frame(width: 126, height: 224)
        .clipped()
        .clipShape(RoundedRectangle(cornerRadius: 8))
        .accessibilityLabel("第一个画面的版式预览")
    }

    private func manualDurations(_ options: Options) -> [Int] {
        let choices = options.uploadDurations
        return session.newsroom == .thailand ? [0] + choices : choices
    }

    private func loadOptions() async {
        if options == nil { options = session.options }
        do {
            let loaded = try await session.loadOptions(force: true)
            let choice = GenerationChoice(voice: voice, music: music, duration: duration, bgmVolume: bgmVolume)
                .normalized(with: loaded, durations: manualDurations(loaded))
            voice = choice.voice
            music = choice.music
            duration = choice.duration
            bgmVolume = choice.bgmVolume
            if sourceVolume < 0 { sourceVolume = loaded.sourceVolume.defaultValue }
            let layouts = subtitleOnly ? loaded.manualSubtitleLayouts : loaded.uploadLayouts
            if layouts?.first(where: { $0.id == layout })?.available != true { layout = "newsroom" }
            options = loaded
            if scriptStyle == nil {
                let preferred = try await session.preferredScriptStyle(in: loaded)
                if scriptStyle == nil { scriptStyle = preferred }
            }
        } catch APIError.cancelled { }
        catch is CancellationError { }
        catch { if !Task.isCancelled { self.error = session.message(for: error) } }
    }

    private func loadDraft() async {
        let scope = session.accountScope
        do {
            let draft = try await UploadDraftStore.shared.preview(scope: scope)
            if !Task.isCancelled, scope == session.accountScope { savedDraft = draft }
        } catch {
            if !Task.isCancelled, scope == session.accountScope { draftMessage = "无法读取本地草稿。" }
        }
    }

    private func viewDraft() async {
        guard !draftControlsDisabled else { return }
        let scope = session.accountScope
        draftWorking = true
        defer { draftWorking = false }
        do {
            let draft = try await UploadDraftStore.shared.preview(scope: scope)
            guard !Task.isCancelled, scope == session.accountScope, session.isLoggedIn else { return }
            savedDraft = draft
            if let draft {
                draftPreview = draft
            } else {
                draftMessage = "这台设备还没有保存草稿"
            }
        } catch {
            if scope == session.accountScope { draftMessage = "无法读取本地草稿。" }
        }
    }

    private func openDraft() {
        draftPreview = nil
        Task { await restoreDraft() }
    }

    private var currentDraft: UploadDraft {
        UploadDraft(title: title, text: text, reportDate: reportDate, rewrite: rewrite,
                    signoff: signoff, layout: layout, frameFit: frameFit, scriptStyle: scriptStyle,
                    voice: voice, music: music, duration: duration, bgmVolume: bgmVolume,
                    sourceVolume: sourceVolume, keepSourceIntro: keepSourceIntro, subtitleOnly: subtitleOnly,
                    voiceDelivery: voiceDelivery, voiceRate: voiceRate, sourceSubtitles: sourceSubtitles)
    }
    private var currentInputs: [UploadDraftStore.Input] {
        materials.map { material in
            UploadDraftStore.Input(file: material.fileURL, material: .init(
                isVideo: material.kind == .video, duration: material.duration,
                width: Double(material.pixelSize.width), height: Double(material.pixelSize.height),
                thumbnail: material.thumbnail?.jpegData(compressionQuality: 0.8)))
        }
    }
    private var recoveryKey: Int {
        var key = Hasher()
        key.combine(recoveryReady); key.combine(recoveryPending); key.combine(importing); key.combine(busy)
        key.combine(title); key.combine(text); key.combine(reportDate); key.combine(rewrite)
        key.combine(signoff); key.combine(layout); key.combine(frameFit); key.combine(scriptStyle)
        key.combine(voice); key.combine(music); key.combine(duration); key.combine(bgmVolume)
        key.combine(sourceVolume); key.combine(keepSourceIntro); key.combine(subtitleOnly)
        key.combine(sourceSubtitles)
        key.combine(voiceDelivery); key.combine(voiceRate)
        materials.forEach { key.combine($0.id) }
        return key.finalize()
    }
    private func saveRecovery(force: Bool = false) async {
        guard recoveryReady, recoveryScope == session.accountScope,
              session.isLoggedIn, !importing, force || (!busy && !recoveryPending) else { return }
        let scope = recoveryScope
        let draft = currentDraft, inputs = currentInputs
        do {
            if hasDraftContent { _ = try await UploadDraftStore.recovery.save(draft, materials: inputs, scope: scope) }
            else { try await UploadDraftStore.recovery.remove(scope: scope) }
        } catch {
            if scope == session.accountScope { draftMessage = "当前编辑暂未保存，请检查手机空间。" }
        }
    }

    private func saveDraft() async {
        guard !draftControlsDisabled, hasDraftContent else { return }
        let scope = session.accountScope
        draftWorking = true
        defer { draftWorking = false }
        let draft = currentDraft
        let inputs = currentInputs
        do {
            let saved = try await UploadDraftStore.shared.save(draft, materials: inputs, scope: scope)
            if scope == session.accountScope {
                savedDraft = saved
                draftMessage = "草稿已保存在本机"
            }
        } catch {
            draftMessage = "草稿保存失败，请确认素材仍可读取且手机有足够空间。"
        }
    }

    private func restoreDraft(from store: UploadDraftStore = .shared, automatic: Bool = false) async {
        guard !draftControlsDisabled, !automatic || !hasDraftContent else { return }
        let scope = session.accountScope
        draftWorking = true
        defer { draftWorking = false }
        do {
            guard let (draft, inputs) = try await store.restore(
                scope: scope, workingFolder: MediaPrep.workFolder
            ) else {
                if !automatic { savedDraft = nil }
                return
            }
            guard scope == session.accountScope, session.isLoggedIn, !automatic || !hasDraftContent else {
                LocalStorage.delete(inputs.map(\.file))
                return
            }
            LocalStorage.delete(materials.map(\.fileURL))
            materials = inputs.map { input in
                let item = input.material
                return LocalMaterial(kind: item.isVideo ? .video : .image, fileURL: input.file,
                                     thumbnail: item.thumbnail.flatMap { UIImage(data: $0) },
                                     duration: item.duration,
                                     pixelSize: CGSize(width: item.width, height: item.height))
            }
            title = draft.title
            text = draft.text
            reportDate = draft.reportDate
            rewrite = draft.rewrite
            subtitleOnly = (draft.subtitleOnly ?? false) && options?.manualSubtitleTranslation != false
            sourceSubtitles = draft.sourceSubtitles ?? true
            signoff = draft.signoff
            layout = draft.layout
            frameFit = draft.frameFit
            scriptStyle = draft.scriptStyle
            voice = draft.voice
            music = draft.music
            duration = draft.duration
            bgmVolume = draft.bgmVolume
            sourceVolume = draft.sourceVolume
            keepSourceIntro = draft.keepSourceIntro ?? false
            voiceDelivery = draft.voiceDelivery
            voiceRate = draft.voiceRate
            if let options {
                let choice = GenerationChoice(voice: voice, music: music, duration: duration, bgmVolume: bgmVolume)
                    .normalized(with: options, durations: manualDurations(options))
                voice = choice.voice
                music = choice.music
                duration = choice.duration
                bgmVolume = choice.bgmVolume
                if sourceVolume < 0 { sourceVolume = options.sourceVolume.defaultValue }
                if let scriptStyle, options.scriptStyles?.contains(where: { $0.id == scriptStyle }) != true {
                    self.scriptStyle = options.defaultScriptStyle
                }
            }
            error = nil
            draftMessage = automatic ? "已恢复上次编辑内容" : "已恢复本地草稿"
        } catch {
            draftMessage = "无法恢复本地草稿，当前编辑已保留。"
        }
    }

    private func removeDraft() async {
        guard !draftControlsDisabled else { return }
        let scope = session.accountScope
        draftWorking = true
        defer { draftWorking = false }
        do {
            try await UploadDraftStore.shared.remove(scope: scope)
            if scope == session.accountScope {
                savedDraft = nil
                draftMessage = "本地草稿已删除"
            }
        } catch {
            draftMessage = "无法删除本地草稿，请稍后重试。"
        }
    }

    /// 接收从下载素材带来的视频：复制一份放进素材栏，原来的下载文件不动。
    /// 已经写了的标题和文字不覆盖；不会自动上传或生成。
    private func accept(_ handoff: UploadHandoff) async {
        let source = handoff.file.standardizedFileURL
        if let id = handedFiles[source], materials.contains(where: { $0.id == id }) {
            draftMessage = "这条视频已经在素材里了"
            return
        }
        guard !busy, !importing, !draftWorking else {
            draftMessage = "手工剪辑正在处理素材，完成后再试。"
            return
        }
        guard materials.count < maxFiles else {
            error = "素材已经有\(maxFiles)个，先删掉一个再带进来。"
            return
        }
        importing = true
        defer { importing = false }
        do {
            let scope = session.accountScope
            let material = try await MediaPrep.copyVideoMaterial(source)
            guard scope == session.accountScope, session.isLoggedIn else {
                LocalStorage.delete([material.fileURL])
                return
            }
            materials.append(material)
            handedFiles[source] = material.id
            if title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { title = String(handoff.title.prefix(180)) }
            if trimmedText.isEmpty {
                text = [handoff.title, handoff.sourceText].filter { !$0.isEmpty }.joined(separator: "\n\n")
            }
            error = nil
            draftMessage = "视频已带到手工剪辑"
        } catch {
            self.error = "这条视频带不过来：请确认它已经下载到本机，手机还有空间。"
        }
    }

    private func importItems(_ items: [PhotosPickerItem]) async {
        importing = true
        defer {
            importing = false
            pickerItems = []
        }
        var failed = 0
        for item in items where materials.count < maxFiles {
            do {
                materials.append(try await MediaPrep.load(item))
            } catch {
                failed += 1
            }
        }
        error = failed > 0 ? "有\(failed)个文件无法读取，已跳过。" : nil
    }

    private func submit() {
        guard !recoverySubmitting else { return }
        recoverySubmitting = true
        Task { @MainActor in
            defer { recoverySubmitting = false }
            let scope = session.accountScope
            await saveRecovery(force: true)
            guard scope == session.accountScope, !Task.isCancelled else { return }
            submitPrepared()
        }
    }

    private func submitPrepared() {
        guard !draftControlsDisabled, let options, problem == nil else { return }
        guard let notice = options.processing else {
            error = AppEdition.staffOrPublic("服务器需要更新数据处理说明，请联系管理员。")
            return
        }
        guard session.hasProcessingConsent(notice) else { processingNotice = notice; return }
        let missing = materials.filter { !FileManager.default.fileExists(atPath: $0.fileURL.path) }
        if !missing.isEmpty {
            materials.removeAll { missing.contains($0) }
            error = "有\(missing.count)个素材已被清除，请重新选择。"
            return
        }

        let reportDay = reportDate
        let chosenLayout = layout
        let chosenFit = frameFit
        let chosenStyle = rewrite ? scriptStyle : nil
        let chosenDelivery = voiceDelivery
        let chosenVoiceRate = voiceRate ?? session.newsroom.defaultNarrationRate(layout: chosenLayout)
        let chosenMode = rewrite ? "rewrite" : "verbatim"
        let chosenText = trimmedText
        let chosenTitle = title.trimmingCharacters(in: .whitespacesAndNewlines)
        recoveryPending = true
        if subtitleOnly {
            session.startSubtitleReview(materials: materials, title: chosenTitle, layout: chosenLayout,
                                        frameFit: chosenFit, subtitleEnabled: sourceSubtitles)
            session.lastUploadForm = UploadFormSnapshot(
                materials: materials, title: title, text: text, reportDate: reportDay, rewrite: rewrite,
                signoff: signoff, layout: chosenLayout, frameFit: chosenFit, scriptStyle: scriptStyle,
                voiceDelivery: chosenDelivery, voiceRate: voiceRate, keepSourceIntro: keepSourceIntro,
                subtitleOnly: true, sourceSubtitles: sourceSubtitles)
            error = nil
            materials = []
            title = ""
            return
        }
        // 普通版不加泰国中文社署名。
        let chosenSignoff = signoff && !session.isCreator
        let chosenSourceVolume = max(0, sourceVolume)
        let chosenSourceIntro = keepSourceIntro ? sourceIntroLength : nil
        let durations = manualDurations(options)
        let selection = durations.contains(duration) ? duration : durations.first ?? options.durationDefault()
        let chosenDuration = selection == 0 ? nil : selection
        let chosenVoice = voice
        let chosenMusic = music
        let chosenBGM = bgmVolume
        error = nil
        session.startUpload(materials: materials, title: chosenTitle, openProgress: openProgressAfterSubmit) { ids in
            UploadJobBody(layout: chosenLayout == "fullscreen" ? chosenLayout : nil,
                          frameFit: chosenLayout == "fullscreen" ? chosenFit : nil,
                          scriptStyle: chosenStyle, voiceDelivery: chosenDelivery, voiceRate: chosenVoiceRate,
                          targetDuration: chosenDuration, sourceIntroSeconds: chosenSourceIntro,
                          uploadIds: ids, mode: chosenMode,
                          text: chosenText, title: chosenTitle, date: Format.reportDay(reportDay),
                          signoff: chosenSignoff, sourceVolume: chosenSourceVolume,
                          duration: chosenDuration, voice: chosenVoice, music: chosenMusic, bgmVolume: chosenBGM)
        }
        // 记下这次填的东西：上传没成时，可以从记录里点「改一下再传」带回来。
        session.lastUploadForm = UploadFormSnapshot(
            materials: materials, title: title, text: text, reportDate: reportDay, rewrite: rewrite,
            signoff: chosenSignoff, layout: chosenLayout, frameFit: chosenFit, scriptStyle: scriptStyle,
            voiceDelivery: chosenDelivery, voiceRate: voiceRate, keepSourceIntro: chosenSourceIntro != nil)
        keepSourceIntro = false
        materials = []
        text = ""
        title = ""
    }

    /// 从记录里点了「改一下再传」：把那次的素材和设置放回来。文件已经不在的素材跳过并说明。
    private func restore(_ form: UploadFormSnapshot) {
        recoveryPending = false
        let kept = form.materials.filter { FileManager.default.fileExists(atPath: $0.fileURL.path) }
        LocalStorage.delete(materials.map(\.fileURL).filter { url in !kept.contains { $0.fileURL == url } })
        materials = kept
        title = form.title
        text = form.text
        reportDate = form.reportDate
        rewrite = form.rewrite
        subtitleOnly = form.subtitleOnly && options?.manualSubtitleTranslation == true
        sourceSubtitles = form.sourceSubtitles
        signoff = form.signoff
        layout = form.layout
        frameFit = form.frameFit
        scriptStyle = form.scriptStyle
        voiceDelivery = form.voiceDelivery
        voiceRate = form.voiceRate
        keepSourceIntro = form.keepSourceIntro
        let missing = form.materials.count - kept.count
        error = missing > 0 ? "有\(missing)个素材已被清除，请重新选择。" : nil
        draftMessage = "已带回上次的素材和设置，改好再点生成"
    }
}

private struct MaterialThumb: View {
    let material: LocalMaterial
    let onRemove: () -> Void

    var body: some View {
        ZStack(alignment: .topTrailing) {
            Group {
                if let thumbnail = material.thumbnail {
                    Image(uiImage: thumbnail).resizable().scaledToFill()
                } else {
                    Rectangle().fill(Color(.tertiarySystemFill))
                }
            }
            .frame(width: 84, height: 112)
            .clipShape(RoundedRectangle(cornerRadius: 6))
            .overlay { RoundedRectangle(cornerRadius: 6).strokeBorder(Theme.wellLine) }
            .overlay(alignment: .bottomLeading) {
                if material.kind == .video {
                    Label(String(format: "%d:%02d", Int(material.duration) / 60, Int(material.duration) % 60),
                          systemImage: "video.fill")
                        .font(NewsFonts.caption2.weight(.semibold))
                        .foregroundStyle(.white)
                        .padding(4)
                        .background(.black.opacity(0.55), in: RoundedRectangle(cornerRadius: 5))
                        .padding(4)
                }
            }
            Button(action: onRemove) {
                Image(systemName: "xmark.circle.fill")
                    .symbolRenderingMode(.palette)
                    .foregroundStyle(.white, .black.opacity(0.6))
                    .font(NewsFonts.title3)
            }
            .buttonStyle(.plain)
            .padding(4)
        }
    }
}

import AVFoundation
import SwiftUI

struct GenerationDurationPicker: View {
    let durations: [Int]
    @Binding var selection: Int
    var automaticNarration = false

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(automaticNarration ? "口播时长" : "成片时长上限")
                .font(NewsFonts.body.weight(.semibold))
            NewsSegmentedPicker(
                choices: durations.map { ($0, $0 == 0 ? "自动" : "\($0) 秒") },
                selection: $selection
            )
            if automaticNarration {
                Text("自动按文案判断。改写时选了时长，资料充足会尽量用到约九成。")
                    .font(NewsFonts.caption).foregroundStyle(.secondary)
            }
        }
    }
}

struct GenerationSourceVolume: View {
    let options: Options
    @Binding var volume: Int

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text("视频原声音量").font(NewsFonts.body.weight(.semibold))
                Spacer()
                Text("\(volume)%").font(NewsFonts.caption.monospacedDigit())
            }
            Slider(value: Binding(get: { Double(volume) }, set: { volume = Int($0.rounded()) }),
                   in: 0...Double(max(1, options.sourceVolume.max)), step: 1)
                .accessibilityLabel("视频原声音量")
        }
    }
}

/// Last-used settings are kept with @AppStorage("pref.*") in each screen;
/// stale or empty choices fall back to the server's defaults.
struct GenerationChoice {
    var voice: String
    var music: String
    var duration: Int
    var bgmVolume: Int

    func normalized(with options: Options, durations: [Int]) -> GenerationChoice {
        var result = self
        if options.voice(voice) == nil { result.voice = options.defaultVoice }
        if !options.music.contains(where: { $0.id == music }) { result.music = options.defaultMusic }
        if !durations.contains(duration) {
            result.duration = durations.contains(options.defaultDuration)
                ? options.defaultDuration : (durations.first ?? 60)
        }
        if bgmVolume < 0 || bgmVolume > options.bgmVolume.max { result.bgmVolume = options.bgmVolume.defaultValue }
        return result
    }
}

struct VoicePickerView: View {
    let options: Options
    @Binding var selection: String
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        List {
            ForEach(options.providers) { provider in
                Section {
                    ForEach(options.voices.filter { $0.provider == provider.id }) { voice in
                        Button {
                            selection = voice.id
                            dismiss()
                        } label: {
                            HStack {
                                VStack(alignment: .leading, spacing: 3) {
                                    Text(voice.title).foregroundStyle(provider.ready ? Color.primary : Color.secondary)
                                    if !voice.detail.isEmpty {
                                        Text(voice.detail).font(NewsFonts.caption).foregroundStyle(.secondary)
                                    }
                                }
                                Spacer()
                                if selection == voice.id {
                                    Image(systemName: "checkmark").foregroundStyle(Theme.purple)
                                }
                            }
                        }
                        .disabled(!provider.ready)
                    }
                } header: {
                    Text(provider.ready ? provider.name : "\(provider.name)（后台未配置接口Key）")
                }
            }
        }
        .navigationTitle("选择配音")
        .navigationBarTitleDisplayMode(.inline)
    }
}


struct GenerationSoundSettings: View {
    let options: Options
    @Binding var voice: String
    @Binding var music: String
    @Binding var bgmVolume: Int
    @Binding var voiceDelivery: String?
    @Binding var voiceRate: Double?
    var style: String? = nil
    var defaultRate: Double? = nil
    var rateStep: Double? = nil
    @EnvironmentObject private var session: AppSession
    @State private var choosingVoice = false
    @State private var preview: Preview?
    @State private var player: AVAudioPlayer?
    @State private var previewError: String?

    private struct Preview: Equatable {
        let voice: String
        let rate: Double
    }

    private var selectedRate: Double { options.speechRate.clamped(voiceRate ?? defaultRate) }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if let deliveries = options.voiceDeliveries, !deliveries.isEmpty {
                VoiceDeliveryPicker(deliveries: deliveries, fallback: options.defaultVoiceDelivery(for: style),
                                    selection: $voiceDelivery)
            }
            Text("配音").font(NewsFonts.body.weight(.semibold))
            Button { choosingVoice = true } label: {
                SettingRow(icon: "mic", tint: .accent,
                           title: options.voice(voice)?.title ?? "选择配音",
                           detail: options.provider(options.voice(voice)?.provider ?? "")?.name ?? "",
                           action: "更换")
            }
            .buttonStyle(.plain)
            .sheet(isPresented: $choosingVoice) {
                NavigationStack {
                    VoicePickerView(options: options, selection: $voice)
                        .toolbar {
                            ToolbarItem(placement: .cancellationAction) {
                                Button("关闭") { choosingVoice = false }
                            }
                        }
                }
            }
            HStack {
                Text("语速").font(NewsFonts.body.weight(.semibold))
                Spacer()
                Text("\(selectedRate, specifier: "%.2f")×").font(NewsFonts.caption.monospacedDigit())
                if options.voicePreview == true {
                    Button {
                        if preview == nil {
                            preview = Preview(voice: voice, rate: selectedRate)
                        } else {
                            stopPreview()
                        }
                    } label: {
                        Label(preview == nil ? "试听" : "停止试听", systemImage: preview == nil ? "play.circle" : "stop.circle")
                            .font(NewsFonts.subheadline)
                    }
                    .buttonStyle(.borderless)
                    .disabled(options.voice(voice).flatMap { options.provider($0.provider) }?.ready != true)
                }
            }
            Slider(value: Binding(get: { selectedRate }, set: { voiceRate = $0 }),
                   in: options.speechRate.min...options.speechRate.max, step: rateStep ?? options.speechRate.step)
                .accessibilityLabel("配音语速")
                .accessibilityValue(Text("\(selectedRate, specifier: "%.2f")倍"))
            if let previewError {
                Text(previewError).font(NewsFonts.footnote).foregroundStyle(Theme.cautionInk)
            }
            Text("背景音乐").font(NewsFonts.body.weight(.semibold))
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 132))], spacing: 8) {
                ForEach(options.music) { option in
                    Button { music = option.id } label: {
                        Label(option.name, systemImage: music == option.id ? "checkmark.circle.fill" : "circle")
                            .font(NewsFonts.subheadline.weight(.semibold))
                            .multilineTextAlignment(.leading)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .choiceRow(selected: music == option.id)
                    }
                    .buttonStyle(.plain)
                    .accessibilityAddTraits(music == option.id ? .isSelected : [])
                }
            }
            HStack {
                Text("音乐音量上限").font(NewsFonts.caption)
                Spacer()
                Text("\(bgmVolume)%").font(NewsFonts.caption.monospacedDigit())
            }
            Slider(value: Binding(get: { Double(bgmVolume) }, set: { bgmVolume = Int($0.rounded()) }),
                   in: 0...Double(max(1, options.bgmVolume.max)), step: 1)
                .accessibilityLabel("音乐音量上限")
        }
        .task(id: preview) {
            if let preview { await playPreview(preview) }
        }
        .onChange(of: voice) { stopPreview() }
        .onChange(of: selectedRate) { stopPreview() }
        .onChange(of: session.accountScope) { stopPreview() }
        .onDisappear { stopPreview() }
    }

    private func stopPreview() {
        player?.stop()
        player = nil
        preview = nil
        previewError = nil
    }

    @MainActor private func playPreview(_ selection: Preview) async {
        previewError = nil
        do {
            let data = try await session.api.voicePreview(voice: selection.voice, rate: selection.rate)
            try Task.checkCancellation()
            guard preview == selection else { return }
            let audio = try AVAudioPlayer(data: data)
            guard audio.play() else { throw APIError.network("试听音频无法播放。") }
            player = audio
            try await Task.sleep(for: .seconds(audio.duration))
            if preview == selection { stopPreview() }
        } catch {
            guard !Task.isCancelled, preview == selection else { return }
            stopPreview()
            previewError = session.message(for: error)
        }
    }
}

struct RegenerationSettingsView: View {
    let job: Job
    let replacingMaterial: Bool
    let submit: (RegenerationSettings) async throws -> Void

    @EnvironmentObject private var session: AppSession
    @Environment(\.dismiss) private var dismiss
    @State private var options: Options?
    @State private var settings: RegenerationSettings?
    @State private var notice: ProcessingNotice?
    @State private var error: String?
    @State private var busy = false

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 20) {
                    Text(job.title).font(NewsFonts.title3.weight(.bold))
                    Text(job.kindLabel).font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                    if let options, let selection = Binding($settings) {
                        let manual = settings?.automaticDurationAvailable == true
                        let choices = options.durationChoices(deep: job.isDeep, brief: job.isBrief)
                        GenerationDurationPicker(durations: manual ? [0] + choices : choices,
                                                 selection: Binding(
                                                    get: { settings?.targetDuration ?? (manual ? 0 : options.durationDefault(deep: job.isDeep, brief: job.isBrief)) },
                                                    set: { settings?.targetDuration = $0 }),
                                                 automaticNarration: manual)
                        GenerationSoundSettings(options: options, voice: selection.voice,
                                                music: selection.music, bgmVolume: selection.bgmVolume,
                                                voiceDelivery: selection.voiceDelivery, voiceRate: selection.voiceRate)
                        if job.uploaded || settings?.sourceVolume != nil {
                            GenerationSourceVolume(options: options, volume: Binding(
                                get: { settings?.sourceVolume ?? options.sourceVolume.defaultValue },
                                set: { settings?.sourceVolume = $0 }))
                        }
                    } else if error == nil {
                        ProgressView().frame(maxWidth: .infinity)
                    }
                    if let error {
                        Text(error).font(NewsFonts.footnote).foregroundStyle(Theme.cautionInk)
                        if settings == nil {
                            Button("重新加载参数") { Task { await load() } }
                        }
                    }
                }
                .padding(20)
                .readableWidth()
                .disabled(busy)
            }
            .background(Theme.surface)
            .navigationTitle("生成参数")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") { dismiss() }.disabled(busy)
                }
            }
            .safeAreaInset(edge: .bottom) {
                Button {
                    Task { await generate() }
                } label: {
                    Text(busy ? (replacingMaterial ? "正在上传替换素材…" : "正在提交…") : "确认生成")
                }
                .buttonStyle(PrimaryButtonStyle())
                .disabled(busy || settings == nil)
                .padding(16)
                .background(Theme.surface)
            }
        }
        .interactiveDismissDisabled(busy)
        .sheet(item: $notice) { notice in
            ProcessingConsentView(notice: notice) { Task { await generate() } }
        }
        .task { await load() }
    }

    private func load() async {
        error = nil
        do {
            let available = try await session.loadOptions()
            var original: RegenerationSettings = try await session.api.get("/jobs/\(job.id)/generation-settings")
            let normalized = GenerationChoice(voice: original.voice, music: original.music,
                                              duration: available.defaultDuration, bgmVolume: original.bgmVolume)
                .normalized(with: available, durations: available.durations)
            original.voice = normalized.voice
            original.music = normalized.music
            original.bgmVolume = normalized.bgmVolume
            let durations = available.durationChoices(deep: job.isDeep, brief: job.isBrief)
            if original.automaticDurationAvailable == true && original.targetDuration == nil {
                original.targetDuration = 0
            } else if !durations.contains(original.targetDuration ?? 0) {
                original.targetDuration = available.durationDefault(deep: job.isDeep, brief: job.isBrief)
            }
            if job.uploaded || original.sourceVolume != nil {
                original.sourceVolume = min(available.sourceVolume.max, max(0, original.sourceVolume ?? 10))
            } else {
                original.sourceVolume = nil
            }
            settings = original
            options = available
        } catch {
            self.error = session.message(for: error)
        }
    }

    private func generate() async {
        guard !busy, let settings else { return }
        busy = true
        error = nil
        defer { busy = false }
        do {
            let available = try await session.loadOptions(force: true)
            guard let processing = available.processing else {
                error = AppEdition.staffOrPublic("服务器需要更新数据处理说明，请联系管理员。")
                return
            }
            guard session.hasProcessingConsent(processing) else { notice = processing; return }
            try await submit(settings)
            dismiss()
        } catch {
            self.error = session.message(for: error)
        }
    }
}

import SwiftUI
import UniformTypeIdentifiers

/// 制作确认：快讯和深度都先到这里，编辑核对后点「确认生成」才提交任务。
struct GenerateSheet: View {
    let draft: GenerationDraft
    @EnvironmentObject private var session: MacSession
    @Environment(\.dismiss) private var dismiss
    @State private var options: Options?
    @State private var deep = false
    @State private var duration = 60
    @State private var voice = ""
    @State private var music = ""
    @State private var bgmVolume = 25
    @State private var scriptStyle = ""
    /// 口播方式；空表示没改过，由服务器按写作风格取默认。
    @State private var voiceDelivery = ""
    @State private var focus = ""
    @State private var referenceLink = ""
    @State private var referenceFile: URL?
    @State private var pickingReference = false
    @State private var useStoryBackground = true
    @State private var busy = false
    @State private var error: String?
    @State private var notice: ProcessingNotice?

    private var background: String? {
        guard let text = draft.storyBackground, !text.isEmpty else { return nil }
        return text
    }

    var body: some View {
        VStack(spacing: 0) {
            HStack(alignment: .firstTextBaseline) {
                VStack(alignment: .leading, spacing: 4) {
                    Text(deep ? "确认生成深度视频" : "确认生成快讯视频").font(BrandType.title)
                    Text(draft.title?.isEmpty == false ? draft.title! : draft.url)
                        .font(BrandType.body).foregroundStyle(Brand.inkMuted).lineLimit(1)
                }
                Spacer()
            }
            .padding(.horizontal, 28).padding(.top, 24).padding(.bottom, 16)
            Rectangle().fill(Brand.hairline).frame(height: 1)
            HStack(spacing: 0) {
                BrandColumn(width: 560) {
                    if let options {
                        if session.supports(.quick) && session.supports(.deep) {
                            BrandSegments(selection: $deep, options: [(false, "快讯"), (true, "深度")])
                        }
                        BrandSection {
                            Picker("时长", selection: $duration) {
                                ForEach(options.durations, id: \.self) { Text("\($0) 秒").tag($0) }
                            }
                            Picker("配音", selection: $voice) {
                                ForEach(options.voices) { Text($0.title).tag($0.id) }
                            }
                            Picker("配乐", selection: $music) {
                                ForEach(options.music) { Text($0.name).tag($0.id) }
                            }
                            HStack {
                                Text("配乐音量")
                                Slider(value: Binding(get: { Double(bgmVolume) }, set: { bgmVolume = Int($0) }),
                                       in: 0...Double(max(1, options.bgmVolume.max)))
                                Text("\(bgmVolume)%").monospacedDigit().frame(width: 48, alignment: .trailing)
                            }
                        }
                        if let styles = options.scriptStyles, !styles.isEmpty {
                            StepTitle(title: "写作风格", detail: "全部列出")
                            StyleChips(styles: styles,
                                       chosen: Binding(get: { scriptStyle.isEmpty ? [] : [scriptStyle] },
                                                       set: { scriptStyle = $0.first ?? scriptStyle }),
                                       single: true)
                        }
                        if let deliveries = options.voiceDeliveries, !deliveries.isEmpty {
                            StepTitle(title: "口播风格", detail: "和写作风格分开选")
                            BrandSegments(selection: Binding(
                                get: { voiceDelivery.isEmpty ? (options.defaultVoiceDelivery(for: scriptStyle) ?? "") : voiceDelivery },
                                set: { voiceDelivery = $0 }), options: deliveries.map { ($0.id, $0.label) })
                        }
                        if deep && options.deepGuidance == true {
                            StepTitle(title: "深度角度", detail: "可不填")
                            TextField("例如：重点讲这类骗局怎么得手", text: $focus, axis: .vertical).lineLimit(2...4).brandField()
                            StepTitle(title: "参考视频", detail: "可不填")
                            if let referenceFile {
                                HStack {
                                    Label(referenceFile.lastPathComponent, systemImage: "film").lineLimit(1)
                                    Spacer()
                                    Button("移除") { self.referenceFile = nil }
                                }
                            } else {
                                TextField("公开视频链接", text: $referenceLink).brandField()
                                Button("选择本机视频…") { pickingReference = true }
                            }
                        }
                    } else if error == nil {
                        ProgressView("正在读取生成选项…").frame(maxWidth: .infinity).padding(40)
                    }
                }
                BrandColumn(tinted: true) {
                    StepTitle(title: "这次会带入")
                    BrandSection {
                        LabeledContent("新闻链接") { Text(URL(string: draft.url)?.host ?? draft.url).foregroundStyle(Brand.deep) }
                        if let pictures = draft.pictures {
                            LabeledContent("已选的图") { Text("\(pictures.count) 张").foregroundStyle(Brand.deep) }
                        }
                        if let background {
                            Toggle("带入事件正文（\(background.count) 字）", isOn: $useStoryBackground)
                        }
                    }
                    if let pictures = draft.pictures, !pictures.isEmpty {
                        LazyVGrid(columns: [GridItem(.adaptive(minimum: 96), spacing: 8)], spacing: 8) {
                            ForEach(pictures, id: \.self) { path in
                                AuthImage(path: path).frame(height: 84).clipShape(RoundedRectangle(cornerRadius: 8))
                            }
                        }
                    }
                    if background != nil {
                        NoteBox(text: "口播会把整理好的经过当作前情依据，不会照抄。")
                    }
                    if let error { NoteBox(text: error, caution: true) }
                    Spacer(minLength: 12)
                    HStack(spacing: 8) {
                        Button("取消") { dismiss() }.keyboardShortcut(.cancelAction)
                        Button { session.withConsent($notice, error: $error) { submit() } } label: {
                            Text(busy ? "正在提交…" : "确认生成").wide()
                        }
                        .buttonStyle(.brandPrimaryLarge)
                        .keyboardShortcut(.defaultAction)
                        .disabled(busy || options == nil)
                    }
                    Text("点「确认生成」后才会提交任务，然后到「记录」看整体进度。")
                        .font(BrandType.body).foregroundStyle(Brand.inkMuted)
                }
            }
        }
        .frame(width: 1000, height: 640)
        .background(Brand.surface)
        .foregroundStyle(Brand.ink)
        .buttonStyle(.brand)
        .tint(Brand.purple)
        .consentGate($notice) { submit() }
        .fileImporter(isPresented: $pickingReference, allowedContentTypes: [.movie]) { result in
            switch result {
            case .success(let file):
                referenceFile = file
                referenceLink = ""
            case .failure(let failure):
                error = session.message(for: failure)
            }
        }
        .task { await load() }
    }

    private func load() async {
        deep = draft.deep && session.supports(.deep) || !session.supports(.quick)
        do {
            let loaded = try await session.loadOptions()
            duration = loaded.durations.contains(loaded.defaultDuration) ? loaded.defaultDuration : (loaded.durations.first ?? 60)
            voice = loaded.voice(loaded.defaultVoice)?.id ?? loaded.voices.first?.id ?? ""
            music = loaded.music.contains { $0.id == loaded.defaultMusic } ? loaded.defaultMusic : (loaded.music.first?.id ?? "")
            bgmVolume = loaded.bgmVolume.defaultValue
            scriptStyle = loaded.defaultScriptStyle ?? ""
            options = loaded
        } catch {
            self.error = session.message(for: error)
        }
    }

    private func submit() {
        guard !busy else { return }
        busy = true
        error = nil
        let scope = session.accountScope
        let client = session.api
        let usesReference = deep && options?.deepGuidance == true
        Task {
            defer { busy = false }
            do {
                let angle = focus.trimmingCharacters(in: .whitespacesAndNewlines)
                let link = referenceLink.trimmingCharacters(in: .whitespacesAndNewlines)
                if usesReference, !link.isEmpty {
                    guard let url = URL(string: link), let scheme = url.scheme?.lowercased(),
                          ["http", "https"].contains(scheme), url.host != nil else {
                        throw APIError.server("请输入有效的参考视频链接。")
                    }
                }
                var referenceUploadID: String?
                if usesReference, let file = referenceFile {
                    let mime = UTType(filenameExtension: file.pathExtension)?.preferredMIMEType ?? "video/mp4"
                    referenceUploadID = try await session.upload(file, filename: file.lastPathComponent, mimeType: mime).uploadId
                }
                guard scope == session.accountScope, client.token == session.token else { return }
                let job: Job = try await client.post("/jobs", CreateJobBody(
                    url: draft.url, duration: duration, voice: voice, music: music, bgmVolume: bgmVolume,
                    deep: deep, scriptStyle: scriptStyle.isEmpty ? nil : scriptStyle,
                    voiceDelivery: voiceDelivery.isEmpty ? nil : voiceDelivery,
                    deepFocus: deep && !angle.isEmpty ? angle : nil,
                    deepVideoUrl: usesReference && referenceUploadID == nil && !link.isEmpty ? link : nil,
                    deepVideoUploadId: referenceUploadID,
                    originalPictures: draft.pictures.map { $0.filter { $0.hasPrefix("/article/images/") } },
                    referencePictures: draft.pictures.map { $0.filter { $0.hasPrefix("/tuwen/files/") } },
                    storyBackground: useStoryBackground ? background : nil))
                guard scope == session.accountScope, client.token == session.token else { return }
                dismiss()
                session.submitted(job)
            } catch {
                self.error = session.message(for: error)
            }
        }
    }
}

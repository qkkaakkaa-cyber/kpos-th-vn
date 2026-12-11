import SwiftUI

/// The narration of a job: read it paragraph by paragraph, or edit it and make the video again.
struct ScriptView: View {
    let jobID: String
    let editOnOpen: Bool
    let regenerationSource: Job?
    let onCreated: (Job) -> Void

    @EnvironmentObject private var session: AppSession
    @Environment(\.dismiss) private var dismiss
    @State private var script: JobScript?
    @State private var drafts: [String] = []
    @State private var editing = false
    @State private var error: String?
    @State private var busy = false
    @State private var parameterJob: Job?
    @State private var toast: String?
    @State private var generationDraft: GenerationDraft?
    @State private var improveInstruction = ""
    @State private var improving = false
    @State private var beforeImprovement: [String]?

    private static let charsPerSecond = 4.4
    private static let maxChars = 1500

    init(jobID: String, editOnOpen: Bool = false, regenerationSource: Job? = nil,
         onCreated: @escaping (Job) -> Void) {
        self.jobID = jobID
        self.editOnOpen = editOnOpen
        self.regenerationSource = regenerationSource
        self.onCreated = onCreated
    }

    private var initialDrafts: [String] {
        guard let script else { return [] }
        return script.editable && script.segments.isEmpty ? [""] : script.segments
    }
    private var changed: Bool { drafts != initialDrafts }
    private var totalChars: Int { drafts.reduce(0) { $0 + $1.count } }
    private var canRegenerate: Bool {
        script?.editable == true && !busy && !improving && (20...Self.maxChars).contains(totalChars)
            && (regenerationSource != nil || changed)
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                if let script {
                    NewsSegmentedPicker(choices: [(false, "预览"), (true, "修改")], selection: $editing)
                    .disabled(!script.editable || improving)

                    HStack {
                        Text("\(drafts.count)段 · \(totalChars)字 · 约\(Format.duration(seconds: Int(Double(totalChars) / Self.charsPerSecond)))")
                        Spacer()
                        if !script.editable && regenerationSource == nil {
                            Text(script.ready ? "视频做好后可以修改" : "")
                        }
                    }
                    .font(NewsFonts.caption.weight(.medium))
                    .foregroundStyle(Theme.inkMuted)

                    if let target = script.narrationTargetSeconds {
                        Text("口播上限 \(target, specifier: "%.1f") 秒 · 片尾预留至少 3 秒")
                            .font(NewsFonts.caption)
                            .foregroundStyle(Theme.inkMuted)
                    }

                    if !script.ready {
                        Text(script.editable ? "可以粘贴或输入你要播报的文案。" : "口播文案还没写好，稍后再来看。")
                            .foregroundStyle(Theme.inkMuted)
                            .padding(.vertical, 20)
                    }
                    ForEach(drafts.indices, id: \.self) { index in
                        paragraph(index)
                    }
                    if script.canImprove == true {
                        improveCard
                    }
                } else if let error {
                    Label(error, systemImage: "exclamationmark.triangle").foregroundStyle(Theme.cautionInk)
                } else {
                    HStack { Spacer(); ProgressView(); Spacer() }.padding(.top, 60)
                }
                if let regenerationSource, script != nil || error != nil {
                    alternativeSource(regenerationSource)
                        .disabled(busy)
                }
            }
            .padding(.horizontal, 20)
            .padding(.top, 8)
            .padding(.bottom, 24)
            .readableWidth()
        }
        .scrollDismissesKeyboard(.interactively)
        .background(Theme.surface)
        .navigationTitle(regenerationSource == nil ? "口播文案" : "重新生成")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar(.visible, for: .navigationBar)
        .toolbar {
            if editing && changed {
                ToolbarItem(placement: .topBarTrailing) {
                    Button("还原") {
                        drafts = initialDrafts
                        beforeImprovement = nil
                    }
                        .disabled(improving)
                }
            }
        }
        .safeAreaInset(edge: .bottom) {
            if editing || (regenerationSource != nil && script?.editable == true) {
                VStack(spacing: 8) {
                    Text(regenerationSource != nil
                         ? "可以直接沿用这份口播，也可以修改后再生成。"
                         : editOnOpen ? "按修改后的文案重新配音和剪辑。" : "改了文案会重新配音和剪辑，原来查到的资料和配图照用，不会重新搜索。")
                        .font(NewsFonts.caption.weight(.medium))
                        .foregroundStyle(Theme.cautionInk)
                        .padding(.horizontal, 12)
                        .padding(.vertical, 8)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(Theme.cautionSoft, in: RoundedRectangle(cornerRadius: 6))
                    Button {
                        Task { await openParameters() }
                    } label: {
                        HStack(spacing: 8) {
                            if busy { ProgressView().tint(Theme.onBrand) }
                            Text(regenerationSource == nil ? "按修改后的文案重新生成" : "开始生成")
                        }
                    }
                    .buttonStyle(PrimaryButtonStyle())
                    .disabled(!canRegenerate)
                }
                .padding(.horizontal, 20)
                .padding(.vertical, 12)
                .background(Theme.surface.overlay(alignment: .top) { Rectangle().fill(Theme.line).frame(height: 1) })
            }
        }
        .toast($toast)
        .sheet(item: $parameterJob) { source in
            RegenerationSettingsView(job: source, replacingMaterial: false) { settings in
                let body = RescriptBody(segments: drafts, generationSettings: settings)
                let job: Job = try await session.api.post("/jobs/\(jobID)/rescript", body)
                onCreated(job)
            }
        }
        .sheet(item: $generationDraft) { draft in
            GenerateSheet(draft: draft, newsroom: session.newsroom, onCreated: onCreated)
        }
        .task { await load() }
    }

    @ViewBuilder
    private func alternativeSource(_ source: Job) -> some View {
        if source.uploaded, session.supports(.upload) {
            NavigationLink {
                UploadView(newsroom: session.newsroom, draftTitle: source.title,
                           narration: drafts.isEmpty ? nil : drafts.joined(separator: "\n\n"),
                           openProgressAfterSubmit: true)
            } label: {
                LinkRow(icon: "photo.on.rectangle.angled", title: "重新选择素材", detail: "打开手工剪辑")
            }
            .buttonStyle(.plain)
        } else if let url = URL(string: source.sourceUrl), ["https", "http"].contains(url.scheme?.lowercased() ?? ""),
                  url.host != nil {
            Button {
                generationDraft = GenerationDraft(url: source.sourceUrl, title: source.title, deep: source.isDeep)
            } label: {
                LinkRow(icon: "doc.text", title: session.isCreator ? "从原文重新生成" : "从原新闻重新生成", detail: "打开生成设置")
            }
            .buttonStyle(.plain)
        }
    }

    @ViewBuilder
    private func paragraph(_ index: Int) -> some View {
        let edited = script.map { index < $0.segments.count && drafts[index] != $0.segments[index] } ?? false
        HStack(alignment: .top, spacing: 10) {
            Text("\(index + 1)")
                .font(NewsFonts.caption2.weight(.bold))
                .foregroundStyle(edited ? Theme.onBrand : Theme.brandDeep)
                .frame(width: 22, height: 22)
                .background(edited ? Theme.brand : Theme.brandSoft, in: Circle())
                .padding(.top, 10)
            VStack(alignment: .trailing, spacing: 6) {
                if editing {
                    TextField("第\(index + 1)段", text: $drafts[index], axis: .vertical)
                        .disabled(improving)
                        .font(NewsFonts.body)
                        .lineSpacing(5)
                        .padding(12)
                        .background(Theme.surface, in: RoundedRectangle(cornerRadius: 6))
                        .overlay(RoundedRectangle(cornerRadius: 6)
                            .stroke(edited ? Theme.brand : Theme.line, lineWidth: edited ? 2 : 1))
                    if edited { Tag(text: "已修改", kind: .accent) }
                } else {
                    Text(drafts[index])
                        .font(NewsFonts.body)
                        .lineSpacing(5)
                        .foregroundStyle(Theme.ink)
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.vertical, 8)
                }
            }
        }
    }

    private var improveCard: some View {
        VStack(alignment: .leading, spacing: 10) {
            TextField("想怎么改（选填）", text: $improveInstruction, axis: .vertical)
                .lineLimit(2...3)
                .disabled(improving || busy)
            Button {
                Task { await improveDraft() }
            } label: {
                HStack {
                    if improving { ProgressView() }
                    Label(improving ? "正在完善…" : "一键完善文案", systemImage: "wand.and.stars")
                        .frame(maxWidth: .infinity)
                }
            }
            .buttonStyle(SoftButtonStyle())
            .disabled(improving || busy || !(6...Self.maxChars).contains(totalChars)
                      || improveInstruction.count > 300)
            if let previous = beforeImprovement {
                Button("撤回这次完善") {
                    drafts = previous
                    beforeImprovement = nil
                }
                .disabled(improving || busy)
            }
        }
        .padding(.top, 10)
    }

    @MainActor private func improveDraft() async {
        guard !improving, !busy else { return }
        improving = true
        defer { improving = false }
        let scope = session.accountScope
        let body = ImproveScriptBody(segments: drafts, instruction: improveInstruction)
        do {
            let suggestion: ImprovedJobScript = try await session.api.post("/jobs/\(jobID)/script/improve", body)
            guard scope == session.accountScope else { return }
            beforeImprovement = drafts
            drafts = suggestion.segments
            editing = true
            toast = "文案已完善，可以继续修改。"
        } catch {
            guard scope == session.accountScope else { return }
            toast = session.message(for: error)
        }
    }

    private func load() async {
        do {
            let loaded: JobScript = try await session.api.get("/jobs/\(jobID)/script")
            script = loaded
            drafts = initialDrafts
            editing = editOnOpen && loaded.editable
            error = nil
        } catch {
            self.error = session.message(for: error)
        }
    }

    private func openParameters() async {
        guard canRegenerate else { return }
        busy = true
        defer { busy = false }
        do {
            let source: Job = try await session.api.get("/jobs/\(jobID)")
            parameterJob = source
        } catch {
            toast = session.message(for: error)
        }
    }
}

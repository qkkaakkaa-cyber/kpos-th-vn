import AppKit
import AVKit
import SwiftUI

/// 任务记录：左边列表，右边进度和成片。处理中的任务每 3 秒刷新一次。
struct JobsView: View {
    @EnvironmentObject private var session: MacSession
    @State private var selected: String?
    @State private var filter = "全部"

    static func kind(_ job: Job) -> String { job.uploaded ? "上传" : job.isDeep ? "深度" : "快讯" }
    private var shown: [Job] { filter == "全部" ? session.jobs : session.jobs.filter { JobsView.kind($0) == filter } }

    var body: some View {
        GeometryReader { geometry in
        HStack(spacing: 0) {
            ScrollView {
                LazyVStack(spacing: 8) {
                    if let upload = session.uploadStatus, filter == "全部" || filter == "上传" {
                        VStack(alignment: .leading, spacing: 8) {
                            HStack {
                                KindTag(kind: "上传")
                                Spacer()
                                Text(upload.failure == nil ? "\(Int(upload.progress * 100))%" : "上传失败")
                            }
                            Text(upload.title.isEmpty ? "上传素材" : upload.title).font(BrandType.rowTitle)
                            ForEach(Array(upload.files.enumerated()), id: \.offset) { index, file in
                                Text(file.lastPathComponent).font(BrandType.caption).lineLimit(1)
                                ProgressView(value: upload.fractions[index]).tint(Brand.purple)
                            }
                            if let failure = upload.failure {
                                NoteBox(text: failure, caution: true)
                                NavigationLink("返回上传并重试", value: UploadRoute())
                            }
                        }
                        .padding(12)
                        .background(Brand.soft, in: RoundedRectangle(cornerRadius: 12))
                    }
                    ForEach(shown) { job in
                        let chosen = selected == job.id
                        Button { selected = job.id } label: {
                            VStack(alignment: .leading, spacing: 6) {
                                HStack(spacing: 6) {
                                    KindTag(kind: JobsView.kind(job))
                                    if let time = TimeText.short(job.createdAt) {
                                        Text(time).font(BrandType.note).foregroundStyle(Brand.inkMuted)
                                    }
                                    Spacer()
                                    Text(job.isProcessing ? "进行中 \(job.progress)%" : job.stateText)
                                        .font(BrandType.noteStrong)
                                        .foregroundStyle(job.state == "failed" ? Brand.danger : job.isComplete ? Color(hex: 0x2F6B5C) : Brand.inkMuted)
                                }
                                Text(job.displayTitle).font(.system(size: 16, weight: .bold)).foregroundStyle(Brand.ink)
                                    .lineLimit(2).multilineTextAlignment(.leading)
                            }
                            .padding(.vertical, 11).padding(.horizontal, 12)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .background(chosen ? Brand.soft : Brand.surface, in: RoundedRectangle(cornerRadius: 12))
                            .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(chosen ? Brand.purple : Brand.hairline))
                            .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                    }
                }
                .padding(.horizontal, Brand.gutter)
                .padding(.vertical, 20)
            }
            .frame(width: min(460, max(340, geometry.size.width - 421)))
            .overlay {
                if shown.isEmpty && (session.uploadStatus == nil || (filter != "全部" && filter != "上传")) {
                    if session.jobsLoaded {
                        BrandEmpty(title: "还没有任务", detail: session.jobsError ?? "在新闻或事件里确认生成后，任务会出现在这里。", icon: "film.stack")
                    } else {
                        ProgressView()
                    }
                }
            }
            Rectangle().fill(Brand.hairline).frame(width: 1)
            Group {
                if let selected, session.jobs.contains(where: { $0.id == selected }) {
                    JobDetailView(jobID: selected).id(selected)
                } else {
                    BrandEmpty(title: "选一条任务看进度和成片", icon: "sidebar.right")
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(Brand.sunken)
        }
        }
        .brandPage("记录", subtitle: "生成进度、成片和口播稿", back: false) {
            ForEach(["全部", "快讯", "深度", "上传"], id: \.self) { name in
                Button { filter = name } label: {
                    if name == "全部" {
                        Text("全部 \(session.jobs.count)").font(BrandType.bodyStrong)
                            .foregroundStyle(filter == name ? Color.white : Brand.ink)
                            .padding(.horizontal, 15).frame(height: 38)
                            .background(filter == name ? Brand.ink : Brand.sunken, in: Capsule())
                    } else {
                        KindTag(kind: name, large: true)
                            .overlay(Capsule().strokeBorder(filter == name ? Brand.ink : Color.clear, lineWidth: 2))
                    }
                }
                .buttonStyle(.plain)
            }
            Button { Task { await session.refreshJobs() } } label: { Label("刷新", systemImage: "arrow.clockwise") }
        }
        .task {
            await session.refreshJobs()
            if selected == nil { selected = session.jobs.first?.id }
        }
        .onChange(of: session.jobsRevision) { _, _ in selected = session.jobs.first?.id }
    }
}

struct JobDetailView: View {
    let jobID: String
    @EnvironmentObject private var session: MacSession
    @State private var script: JobScript?
    @State private var status: String?
    @State private var error: String?
    @State private var shareFile: URL?
    @State private var sharingVideo: URL?
    @State private var player: AVPlayer?
    @State private var downloadingVideo = false
    @State private var downloadPercent: Int?
    @State private var busy = false
    @State private var confirmCancel = false
    @State private var retryKey = UUID().uuidString
    @State private var confirmRetry = false
    @State private var editingScript = false
    @State private var scriptDraft: [String] = []
    @State private var notice: ProcessingNotice?
    @State private var rescripting = false

    private struct RetryBody: Encodable { let idempotencyKey: String }

    private var job: Job? { session.jobs.first { $0.id == jobID } }

    var body: some View {
        ScrollView {
            if let job {
                VStack(alignment: .leading, spacing: 12) {
                    HStack(spacing: 8) {
                        KindTag(kind: JobsView.kind(job))
                        Text(job.stateText).font(BrandType.note)
                            .foregroundStyle(job.state == "failed" ? Brand.danger : Brand.inkMuted)
                    }
                    Text(job.displayTitle).font(.system(size: 23, weight: .heavy)).textSelection(.enabled)
                    if job.isProcessing {
                        HStack(alignment: .firstTextBaseline) {
                            Text("整体进度").font(.system(size: 16)).foregroundStyle(Brand.inkMuted)
                            Spacer()
                            Text("\(min(100, max(0, job.progress)))%")
                                .font(.system(size: 42, weight: .bold)).monospacedDigit()
                                .foregroundStyle(Brand.deep)
                        }
                        ProgressView(value: Double(min(100, max(0, job.progress))), total: 100).tint(Brand.purple)
                        if !job.phase.isEmpty { Text(job.phase).font(BrandType.body).foregroundStyle(Brand.inkMuted) }
                    }
                    if job.state == "failed" {
                        NoteBox(text: job.error.isEmpty ? "没有生成成功。" : job.error, caution: true)
                        if let failed = job.steps?.first(where: { $0.state == "failed" }) {
                            Text("停在\(failed.name)").foregroundStyle(Brand.inkMuted)
                        }
                        if job.scriptReady == true {
                            Text("已保存的口播稿可以查看，重新生成时会优先复用。").foregroundStyle(Brand.inkMuted)
                        }
                    } else if job.state == "cancelled" {
                        Text(job.phase.isEmpty ? "任务已终止。可以沿用原设置重新生成。" : job.phase)
                            .foregroundStyle(Brand.inkMuted)
                    } else if !job.error.isEmpty {
                        NoteBox(text: job.error, caution: true)
                    }
                    if let source = URL(string: job.sourceUrl), ["https", "http"].contains(source.scheme ?? "") {
                        Link("打开新闻原文", destination: source)
                    }
                    if let steps = job.steps, !steps.isEmpty {
                        VStack(alignment: .leading, spacing: 6) {
                            ForEach(steps) { step in
                                HStack(alignment: .top, spacing: 8) {
                                    Image(systemName: icon(step.state))
                                        .foregroundStyle(step.state == "failed" ? Color.red : Palette.brand)
                                    VStack(alignment: .leading) {
                                        Text(step.name)
                                        if !step.detail.isEmpty {
                                            Text(step.detail).font(BrandType.caption).foregroundStyle(Brand.inkMuted)
                                        }
                                    }
                                }
                            }
                        }
                    }
                    videoPreview(job)
                    HStack {
                        if job.isComplete && job.hasVideo && job.serverVideoDeleted != true {
                            Button("保存视频…") { save(job, cover: false) }.buttonStyle(.brandPrimary)
                            Button("分享…") { prepareShare(job, play: false) }
                                .background(VideoSharePicker(file: $sharingVideo))
                            Button("播放成片") { prepareShare(job, play: true) }
                        }
                        if job.isComplete && job.hasVideo && job.serverVideoDeleted != true {
                            // 服务器开通后才出现；点开先核对主页和文案，确认后由后台发布。
                            FacebookPublishButton(content: .video(taskID: job.id), message: job.publicationTitle)
                        }
                        if job.hasCover { Button("保存封面…") { save(job, cover: true) } }
                        if job.canCancel && !job.cancelRequested { Button("终止任务", role: .destructive) { confirmCancel = true } }
                        if job.state == "failed" || job.state == "cancelled" {
                            Button("重新生成") { confirmRetry = true }
                        }
                    }
                    .disabled(busy)
                    if job.serverVideoDeleted == true {
                        NoteBox(text: "服务器上的成片已按期清理。需要时请重新生成。")
                    } else if let expires = TimeText.short(job.videoExpiresAt), job.isComplete {
                        Text("成片在服务器保留到 \(expires)，请及时保存。").font(BrandType.caption).foregroundStyle(Brand.inkMuted)
                    }
                    if let status { Text(status).font(BrandType.body).foregroundStyle(Brand.inkMuted) }
                    if let error { NoteBox(text: error, caution: true) }
                    if let script, !script.segments.isEmpty {
                        HStack {
                            Text("口播稿（\(script.chars) 字，约 \(script.seconds) 秒）").font(BrandType.bodyStrong)
                            Spacer()
                            Button("复制") { Clipboard.copy(script.segments.joined(separator: "\n\n")) }
                            if script.editable {
                                Button("修改口播稿") {
                                    scriptDraft = script.segments
                                    editingScript = true
                                }.disabled(busy)
                            }
                        }
                        .padding(.top, 8)
                        ForEach(Array(script.segments.enumerated()), id: \.offset) { _, segment in
                            Text(segment).lineSpacing(5).textSelection(.enabled)
                        }
                    }
                }
                .padding(.horizontal, Brand.gutter).padding(.vertical, 20)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .confirmationDialog("终止这条任务？", isPresented: $confirmCancel) {
            Button("终止任务", role: .destructive) { cancel() }
            Button("继续生成", role: .cancel) {}
        }
        .sheet(isPresented: $confirmRetry) {
            VStack(alignment: .leading, spacing: 16) {
                Text("再次生成").font(BrandType.heading)
                Text(job?.displayTitle ?? "").font(BrandType.bodyStrong)
                Text("沿用原任务的素材、模式、配音和配乐。").foregroundStyle(Brand.inkMuted)
                if job?.scriptReady == true {
                    Text("服务器会优先复用已保存的口播稿。").foregroundStyle(Brand.inkMuted)
                }
                HStack {
                    Spacer()
                    Button("取消") { confirmRetry = false }
                    Button("确认生成") {
                        confirmRetry = false
                        requestGeneration(editing: false)
                    }.buttonStyle(.brandPrimary)
                }
            }
            .padding(24).frame(width: 520)
        }
        .sheet(isPresented: $editingScript) {
            VStack(alignment: .leading, spacing: 12) {
                Text("修改口播稿").font(BrandType.heading)
                ScrollView {
                    VStack(alignment: .leading, spacing: 12) {
                        ForEach(scriptDraft.indices, id: \.self) { index in
                            TextEditor(text: $scriptDraft[index])
                                .frame(minHeight: 82).brandEditor()
                                .accessibilityLabel("口播第\(index + 1)段")
                        }
                    }
                }
                HStack {
                    Spacer()
                    Button("取消") { editingScript = false }
                    Button("按修改后的文案重新生成") {
                        editingScript = false
                        requestGeneration(editing: true)
                    }.buttonStyle(.brandPrimary)
                        .disabled(scriptDraft.isEmpty || scriptDraft.contains { $0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty })
                }
            }.padding(24).frame(width: 620, height: 500)
        }
        .consentGate($notice) { if rescripting { regenerateScript() } else { retry() } }
        .task { await poll() }
        .onDisappear {
            player?.pause()
            player = nil
        }
    }

    private func icon(_ state: String) -> String {
        switch state {
        case "done": "checkmark.circle.fill"
        case "running": "arrow.triangle.2.circlepath"
        case "failed": "xmark.circle.fill"
        default: "circle"
        }
    }

    private func poll() async {
        while !Task.isCancelled {
            if let latest: Job = try? await session.api.get("/jobs/\(jobID)") {
                session.replace(latest)
                if script == nil, latest.scriptReady == true || latest.isComplete {
                    script = try? await session.api.get("/jobs/\(jobID)/script")
                }
                if !latest.isProcessing { return }
            }
            try? await Task.sleep(nanoseconds: 3_000_000_000)
        }
    }

    @ViewBuilder
    private func videoPreview(_ job: Job) -> some View {
        if player != nil || job.hasCover || downloadingVideo {
            Group {
                if let player {
                    VideoPlayer(player: player).frame(height: 320)
                } else if job.hasCover {
                    AuthImage(path: "/jobs/\(job.id)/cover").frame(width: 180, height: 320)
                } else {
                    Color.black.frame(width: 180, height: 320)
                }
            }
            .clipShape(RoundedRectangle(cornerRadius: 10))
            .overlay(alignment: .bottom) {
                if downloadingVideo {
                    HStack(spacing: 10) {
                        if let downloadPercent {
                            ProgressView(value: Double(downloadPercent), total: 100)
                            Text("\(downloadPercent)%").monospacedDigit()
                        } else {
                            ProgressView().controlSize(.small)
                            Text("下载中")
                        }
                    }
                    .font(BrandType.caption)
                    .foregroundStyle(.white)
                    .padding(8)
                    .background(.black.opacity(0.85), in: RoundedRectangle(cornerRadius: 8))
                    .padding(.horizontal, 10)
                    .padding(.bottom, player == nil ? 12 : 44)
                    .allowsHitTesting(false)
                    .accessibilityLabel("成片下载进度")
                    .accessibilityValue(downloadPercent.map { "\($0)%" } ?? "下载中")
                }
            }
        }
    }

    private func save(_ job: Job, cover: Bool) {
        let panel = NSSavePanel()
        let name = (job.publicationTitle.isEmpty ? job.displayTitle : job.publicationTitle)
            .replacingOccurrences(of: "/", with: "-").replacingOccurrences(of: ":", with: "：")
        panel.nameFieldStringValue = String(name.prefix(50)) + (cover ? "-封面.jpg" : ".mp4")
        guard panel.runModal() == .OK, let target = panel.url else { return }
        busy = true
        error = nil
        status = cover ? "正在保存封面…" : "正在下载成片…"
        downloadingVideo = !cover
        downloadPercent = nil
        Task {
            defer {
                downloadingVideo = false
                downloadPercent = nil
                busy = false
            }
            do {
                if cover {
                    try await session.download("/jobs/\(job.id)/cover", to: target)
                } else {
                    try await session.download("/jobs/\(job.id)/video", to: target,
                                               expectedBytes: Int64(job.videoBytes)) { percent in
                        if downloadingVideo { downloadPercent = percent }
                    }
                }
                status = "已保存到「\(target.lastPathComponent)」。"
                NSWorkspace.shared.activateFileViewerSelecting([target])
            } catch {
                status = nil
                self.error = session.message(for: error)
            }
        }
    }

    /// 分享要先把成片下到本机缓存，再交给系统分享菜单（隔空投送、信息、邮件等）。
    private func prepareShare(_ job: Job, play: Bool) {
        guard !busy else { return }
        busy = true
        error = nil
        status = play ? "正在加载视频…" : "正在准备分享…"
        let scope = session.accountScope
        Task {
            defer { busy = false }
            do {
                let target: URL
                if let shareFile, FileManager.default.fileExists(atPath: shareFile.path) {
                    target = shareFile
                } else {
                    let folder = FileManager.default.temporaryDirectory.appendingPathComponent("share-" + UUID().uuidString)
                    try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
                    let name = (job.publicationTitle.isEmpty ? "新闻视频" : String(job.publicationTitle.prefix(40)))
                        .replacingOccurrences(of: "/", with: "-")
                    target = folder.appendingPathComponent(name + ".mp4")
                    try await session.download("/jobs/\(job.id)/video", to: target)
                }
                guard session.isLoggedIn, session.accountScope == scope else { return }
                shareFile = target
                status = nil
                if play {
                    let video = AVPlayer(url: target)
                    player = video
                    video.play()
                } else {
                    Clipboard.copy(job.publicationTitle.isEmpty ? job.displayTitle : job.publicationTitle)
                    sharingVideo = target
                }
            } catch {
                status = nil
                self.error = session.message(for: error)
            }
        }
    }

    private func requestGeneration(editing: Bool) {
        rescripting = editing
        session.withConsent($notice, error: $error) { if editing { regenerateScript() } else { retry() } }
    }

    private func regenerateScript() {
        guard !busy else { return }
        busy = true
        error = nil
        Task {
            defer { busy = false }
            do {
                let segments = scriptDraft.map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
                let next: Job = try await session.api.post("/jobs/\(jobID)/rescript", RescriptBody(segments: segments))
                session.submitted(next)
            } catch {
                self.error = session.message(for: error)
            }
        }
    }

    private func cancel() {
        Task {
            do {
                let latest: Job = try await session.api.post("/jobs/\(jobID)/cancel", EmptyBody())
                session.replace(latest)
            } catch {
                self.error = session.message(for: error)
            }
        }
    }

    private func retry() {
        busy = true
        Task {
            defer { busy = false }
            do {
                let next: Job = try await session.api.post("/jobs/\(jobID)/retry", RetryBody(idempotencyKey: retryKey))
                retryKey = UUID().uuidString
                session.submitted(next)
            } catch {
                self.error = session.message(for: error)
            }
        }
    }
}

private struct VideoSharePicker: NSViewRepresentable {
    @Binding var file: URL?

    final class Coordinator {
        var picker: NSSharingServicePicker?
        var pending = false
    }

    func makeCoordinator() -> Coordinator { Coordinator() }
    func makeNSView(context: Context) -> NSView { NSView() }

    func updateNSView(_ view: NSView, context: Context) {
        let coordinator = context.coordinator
        guard let file, !coordinator.pending else { return }
        coordinator.pending = true
        DispatchQueue.main.async {
            coordinator.pending = false
            self.file = nil
            guard view.window != nil else { return }
            let picker = NSSharingServicePicker(items: [file])
            coordinator.picker = picker
            picker.show(relativeTo: view.bounds, of: view, preferredEdge: .minY)
        }
    }
}

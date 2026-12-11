import AVKit
import PhotosUI
import SwiftUI
import UIKit

struct JobDetailView: View {
    let jobID: String
    @EnvironmentObject private var session: AppSession
    @EnvironmentObject private var albums: AlbumDelivery
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.openURL) private var openURL
    @State private var isVisible = false
    @State private var job: Job?
    @State private var player: AVPlayer?
    @State private var previewReady = false
    @State private var previewStarted = false
    @State private var downloadPreview = false
    @State private var localVideo: URL?
    @State private var downloadError: String?
    @State private var publishTitle = ""
    @State private var showVideoTitleEditor = false
    @State private var editedVideoTitle = ""
    @State private var savingVideoTitle = false
    @State private var toast: String?
    @State private var confirmCancel = false
    @State private var confirmAbandon = false
    @State private var working = false
    @State private var savingVideo = false
    @State private var workingLabel = ""
    @State private var showSteps = false
    @State private var showLogs = false
    @State private var pushNotice: ProcessingNotice?
    @State private var retryDownload = UUID()
    @State private var nextJob: Job?
    @State private var retryKey = UUID().uuidString
    @State private var generationJob: Job?
    @State private var subtitleRevisionJob: Job?
    @State private var subtitleDraftJob: Job?
    @State private var coverVersion = UUID()
    @State private var coverUpdating = false
    @State private var subtitleCoverJob: Job?
    @State private var replacementItem: PhotosPickerItem?
    @State private var resumedItems: [PhotosPickerItem] = []
    @State private var playerObservation: NSKeyValueObservation?
    @State private var authorTitle = ""
    @State private var authorScript = ""
    @State private var authorDraftLoaded = false
    @State private var pollRevision = UUID()

    init(jobID: String, initial: Job?) {
        self.jobID = jobID
        _job = State(initialValue: initial)
        _publishTitle = State(initialValue: UserDefaults.standard.string(forKey: "title.\(jobID)")
                              ?? initial?.publicationTitle ?? "")
    }

    private var cachedVideoURL: URL { LocalStorage.videoURL(for: jobID) }
    private var onWorksBoard: Bool { job?.finishedWork == true && session.options?.worksBoard == true }

    var body: some View {
        Group {
            if let job, job.state == "review", job.automationDraft == true, job.automationTakeoverMine == true {
                OneClickView(backTitle: "自动推送", takenOver: job, onTakeoverGenerated: updateAuthorJob,
                             onTakeoverAbandon: { confirmAbandon = true })
            } else {
                detail
            }
        }
        .background(session.isCreator ? Theme.groupedPage : Theme.surface)
        .safeAreaInset(edge: .bottom) { bottomBar.readableWidth(600) }
        .navigationTitle(job?.awaitsSubtitleReview == true ? "待校对字幕"
                         : job?.state == "review" ? (job?.automationTakeoverMine == true ? "手工编辑"
                         : job?.needsAutomationTakeover == true ? "待审核" : "确认稿件")
                         : job?.finishedWork == true ? "已剪作品"
                         : job?.isComplete == true ? (session.isCreator ? "成片好了" : "成片")
                         : (session.isCreator && job?.isProcessing == true ? "正在生成" : ""))
        .navigationBarTitleDisplayMode(.inline)
        .toast($toast)
        .alert("修改成片标题", isPresented: $showVideoTitleEditor) {
            TextField("成片标题", text: $editedVideoTitle)
            Button("取消", role: .cancel) {}
            Button("按新标题重新生成") {
                let title = editedVideoTitle.trimmingCharacters(in: .whitespacesAndNewlines)
                Task { await regenerateTitle(title) }
            }
            .disabled(editedVideoTitle.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                      || editedVideoTitle.count > 100 || editedVideoTitle == job?.title)
        } message: {
            Text("沿用原口播文案和素材，重新生成封面和成片。")
        }
        .sheet(item: $pushNotice) { notice in
            ProcessingConsentView(notice: notice) { Task { await pushToWorks() } }
        }
        .sheet(item: $generationJob, onDismiss: { replacementItem = nil }) { source in
            RegenerationSettingsView(job: source, replacingMaterial: replacementItem != nil) { settings in
                try await submitRegeneration(source, settings: settings)
            }
        }
        .sheet(item: $subtitleRevisionJob) { source in
            SubtitleRevisionView(jobID: source.id, title: source.title, scope: session.accountScope)
        }
        .sheet(item: $subtitleDraftJob, onDismiss: { pollRevision = UUID() }) { source in
            SubtitleDraftRecoveryView(job: source, session: session)
        }
        .sheet(item: $subtitleCoverJob) { source in
            SubtitleCoverView(jobID: source.id) { coverVersion = UUID(); toast = "封面已更新" }
        }
        .confirmationDialog("确定终止这条视频的生成？", isPresented: $confirmCancel, titleVisibility: .visible) {
            Button("终止生成", role: .destructive) { Task { await cancel() } }
        }
        .alert("放弃这条稿件？", isPresented: $confirmAbandon) {
            Button("取消", role: .cancel) {}
            Button("放弃稿件", role: .destructive) { Task { await submitAuthorDraft(.abandon) } }
        } message: {
            Text(job?.automationDraft == true ? "这条稿件会标记为已放弃。"
                 : "这条稿件会退出待确认，已保存的内容会留在「记录」里。")
        }
        .toolbar {
            if localVideo != nil {
                ToolbarItem(placement: .topBarTrailing) {
                    Menu {
                        Button(role: .destructive) {
                            removeLocalCopy()
                        } label: {
                            Label("清理这条视频的App缓存", systemImage: "trash")
                        }
                    } label: {
                        Image(systemName: "ellipsis.circle")
                    }
                    .accessibilityLabel("更多")
                }
            }
        }
        .navigationDestination(item: $nextJob) { next in
            JobDetailView(jobID: next.id, initial: next)
        }
        .task(id: "\(scenePhase)-\(isVisible)-\(showLogs)-\(pollRevision)") {
            if scenePhase == .active && isVisible { await poll() }
        }
        .task(id: "\(retryDownload)-\(job?.isComplete == true)-\(job?.hasVideo == true)-\(session.accountScope)") {
            if let job, job.isComplete, !onWorksBoard { await loadPreview(job, download: downloadPreview) }
        }
        .onChange(of: replacementItem) { _, item in
            if item != nil, let job, job.failedMaterialIndex != nil {
                generationJob = job
            }
        }
        .onChange(of: resumedItems) { _, items in
            if !items.isEmpty, let job, job.isAwaitingUpload { Task { await resumeUpload(job, items: items) } }
        }
        .onAppear { isVisible = true }
        .onDisappear {
            isVisible = false
            UIApplication.shared.isIdleTimerDisabled = false
            player?.pause()
        }
    }

    private var detail: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                if let job {
                    switch job.state {
                    case "complete":
                        if session.isCreator { creatorCompleteSection(job) } else { completeSection(job) }
                    case "review": authorReviewSection(job)
                    case "cancelled" where job.authorAbandoned == true: abandonedDraftSection(job)
                    case "processing" where job.awaitsSubtitleReview: subtitleDraftSection(job)
                    case "processing" where job.isAwaitingUpload: awaitingUploadSection(job)
                    case "processing" where job.isQueued: queuedSection(job)
                    case "processing":
                        if session.isCreator { creatorProcessingSection(job) } else { processingSection(job) }
                    default: failedSection(job)
                    }
                    if session.user?.role == "admin" && !job.isProcessing {
                        DisclosureGroup("各阶段耗时", isExpanded: $showLogs) {
                            if let times = job.timings, !times.rows.isEmpty {
                                ForEach(Array(times.rows.enumerated()), id: \.offset) { _, row in
                                    LabeledContent(row.stage, value: "\(row.seconds.formatted(.number.precision(.fractionLength(0...2)))) 秒")
                                }
                            } else {
                                Text("这条任务没有记录耗时。")
                            }
                        }
                        .font(NewsFonts.footnote).tint(Theme.brand)
                    }
                } else {
                    HStack { Spacer(); ProgressView(); Spacer() }.padding(.top, 80)
                }
            }
            .padding(.horizontal, 20)
            .padding(.top, 8)
            .padding(.bottom, 24)
            .readableWidth()
        }
    }

    private func authorReviewSection(_ job: Job) -> some View {
        Group {
            if let draft = job.authorDraft {
                let title = authorTitle.trimmingCharacters(in: .whitespacesAndNewlines)
                let script = authorScript.trimmingCharacters(in: .whitespacesAndNewlines)
                let saved = draft.confirmed && title == draft.title && script == draft.script
                VStack(alignment: .leading, spacing: 12) {
                    Text(job.automationTakeoverName.map { "自动推送-接管人：\($0)" }
                         ?? (draft.automatic == true ? "自动推送" : "口播草稿"))
                        .font(NewsFonts.caption.weight(.semibold)).foregroundStyle(Theme.brand)
                    if job.needsAutomationTakeover {
                        Text(draft.title).font(NewsFonts.title3.weight(.bold)).textSelection(.enabled)
                        if !draft.script.isEmpty {
                            Text("口播文案").font(NewsFonts.headline)
                            Text(draft.script).font(NewsFonts.body).textSelection(.enabled)
                        }
                    } else {
                        TextField("成片标题", text: $authorTitle)
                            .textFieldStyle(.roundedBorder)
                        Text("口播文案").font(NewsFonts.headline)
                        TextEditor(text: $authorScript)
                            .frame(minHeight: 160)
                            .padding(5)
                            .editorToolBorder()
                            .accessibilityLabel("口播文案")
                    }
                    if let url = URL(string: job.sourceUrl), !job.sourceUrl.isEmpty {
                        Button("打开原帖") { openURL(url) }
                            .font(NewsFonts.footnote.weight(.semibold))
                    }
                    if job.needsAutomationTakeover {
                        Button("人工接管") { Task { await submitAuthorDraft(.takeover) } }
                            .buttonStyle(PrimaryButtonStyle())
                            .disabled(working)
                    } else {
                        Button(saved ? "稿件已确认" : "确认稿件") {
                            Task { await submitAuthorDraft(.confirm(title: title, script: script)) }
                        }
                        .buttonStyle(OutlineButtonStyle())
                        .disabled(working || saved || title.isEmpty || title.count > 100)
                        Button("生成视频") { Task { await submitAuthorDraft(.generate) } }
                            .buttonStyle(PrimaryButtonStyle())
                            .disabled(working || !saved)
                    }
                    Button("放弃稿件", role: .destructive) { confirmAbandon = true }
                        .buttonStyle(OutlineButtonStyle())
                        .disabled(working)
                }
            } else {
                ProgressView("正在读取稿件…")
            }
        }
    }

    private enum AuthorDraftAction {
        case confirm(title: String, script: String)
        case generate
        case abandon
        case takeover
    }

    @MainActor private func submitAuthorDraft(_ action: AuthorDraftAction) async {
        struct Empty: Encodable {}
        guard !working else { return }
        let scope = session.accountScope
        working = true
        defer { working = false }
        do {
            let path = "/jobs/\(jobID)/author"
            let updated: Job
            switch action {
            case let .confirm(title, script):
                updated = try await session.api.post(path + "/confirm", ["title": title, "script": script])
            case .generate:
                updated = try await session.api.post(path + "/generate", Empty())
            case .abandon:
                updated = try await session.api.post(path + "/abandon", Empty())
            case .takeover:
                updated = try await session.api.post(path + "/takeover", Empty())
            }
            guard scope == session.accountScope else { return }
            updateAuthorJob(updated)
        } catch {
            if scope == session.accountScope { toast = session.message(for: error) }
        }
    }

    @MainActor private func updateAuthorJob(_ updated: Job) {
        job = updated
        session.rememberJob(updated)
        if let draft = updated.authorDraft {
            authorTitle = draft.title
            authorScript = draft.script
            authorDraftLoaded = true
        }
        if updated.state != "review" { pollRevision = UUID() }
    }

    private func abandonedDraftSection(_ job: Job) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            heading(job)
            if let draft = job.authorDraft, !draft.script.isEmpty {
                Text("口播文案").font(NewsFonts.headline)
                Text(draft.script).font(NewsFonts.body).textSelection(.enabled)
            }
            if let url = URL(string: job.sourceUrl), !job.sourceUrl.isEmpty {
                Button("打开原帖") { openURL(url) }
                    .font(NewsFonts.footnote.weight(.semibold))
            }
        }
    }

    // MARK: - Sections

    private func heading(_ job: Job) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 6) {
                StateBadge(job: job)
                Tag(text: job.kindLabel,
                    kind: job.isDeep ? .brand : .neutral)
            }
            Text(job.displayTitle)
                .font(NewsFonts.title2.weight(.bold))
                .foregroundStyle(Theme.ink)
                .textSelection(.enabled)
        }
    }

    private func queuedSection(_ job: Job) -> some View {
        VStack(alignment: .leading, spacing: 20) {
            heading(job)
            Label("排队等待", systemImage: "clock")
                .font(NewsFonts.title3.weight(.semibold))
                .foregroundStyle(Theme.brand)
            Text(job.uploaded ? "手工出片有独立的制作位置。前一条手工任务结束后，这条会自动开始。"
                 : "前一个任务完成或终止后，会自动开始这条任务。")
                .font(NewsFonts.body)
                .foregroundStyle(Theme.inkMuted)
            Text("可以离开这个页面，稍后在记录里查看。")
                .font(NewsFonts.footnote)
                .foregroundStyle(Theme.inkMuted)
        }
    }

    private func awaitingUploadSection(_ job: Job) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            heading(job)
            Text(job.phase).font(NewsFonts.body.weight(.semibold))
            if job.uploadSubmissionId != nil {
                PhotosPicker(selection: $resumedItems, maxSelectionCount: 8,
                             matching: .any(of: [.images, .videos])) {
                    Text(working ? workingLabel : "重新选择素材并继续")
                }
                .buttonStyle(PrimaryButtonStyle())
                .disabled(working || session.uploadProgress?.active == true)
                Text("文章和出片设置仍保留。").font(NewsFonts.footnote).foregroundStyle(Theme.inkMuted)
            }
        }
    }

    private func subtitleDraftSection(_ job: Job) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            heading(job)
            Text("中文字幕已生成，校对后即可出片。")
                .font(NewsFonts.subheadline).foregroundStyle(Theme.inkMuted)
            Button("继续校对字幕") { subtitleDraftJob = job }
                .buttonStyle(PrimaryButtonStyle())
        }
    }

    @ViewBuilder
    private func processingSection(_ job: Job) -> some View {
        heading(job)
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .firstTextBaseline) {
                Text(job.cancelRequested ? "正在终止" : "正在生成")
                    .font(NewsFonts.body.weight(.semibold))
                    .foregroundStyle(Theme.ink)
                Spacer()
                Text("\(job.displayProgress)%")
                    .font(NewsFonts.system(size: 30, weight: .bold, design: .rounded).monospacedDigit())
                    .foregroundStyle(Theme.ink)
                    .contentTransition(.numericText())
            }
            ProgressBar(value: Double(job.displayProgress) / 100, active: true)
        }

        currentStep(job)
        TimelineView(.periodic(from: .now, by: 1)) { context in
            let seconds = max(0, Int(context.date.timeIntervalSince(Format.parse(job.createdAt) ?? context.date)))
            Text(seconds >= 120 ? "已用 \(seconds / 60)分\(seconds % 60)秒 · \(job.phase.isEmpty ? "仍在生成" : job.phase)"
                 : "提交已过 \(seconds / 60)分\(seconds % 60)秒 · 关闭 App 或锁屏后仍会继续生成")
                .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
        }
        // 运行日志只给管理员看；员工只看上面的大白话进度。
        if session.user?.role == "admin" {
            DisclosureGroup(isExpanded: $showLogs) {
                VStack(alignment: .leading, spacing: 6) {
                    if let logs = job.logs, !logs.isEmpty {
                        Text(logs.suffix(20).reversed().map { String($0.prefix(350)) }.joined(separator: "\n\n")).font(NewsFonts.caption)
                            .textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
                    } else {
                        Text("正在读取后台日志…").font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                    }
                    Text("最新日志显示在上方；编码进度持续更新，运行日志约每30秒更新一次。")
                        .font(NewsFonts.caption2).foregroundStyle(Theme.inkMuted)
                }.padding(.top, 8)
            } label: {
                Label("运行日志", systemImage: "text.alignleft").font(NewsFonts.subheadline.weight(.semibold))
            }
        }

        if job.scriptReady == true {
            NavigationLink {
                ScriptView(jobID: job.id, onCreated: { session.submitted($0) })
            } label: {
                LinkRow(icon: "doc.text", title: "口播文案已写好", detail: "可以先预览，做好后可以改了重新生成")
            }
            .buttonStyle(.plain)
        }

        if let steps = job.steps, !steps.isEmpty {
            DisclosureGroup(isExpanded: $showSteps) {
                StepList(steps: steps).padding(.top, 8)
            } label: {
                Text("查看全部步骤").font(NewsFonts.subheadline.weight(.semibold)).foregroundStyle(Theme.brand)
            }
            .tint(Theme.brand)
        }

        Text("可以离开这个页面或锁屏，做好后在“记录”里查看。")
            .font(NewsFonts.caption.weight(.medium))
            .foregroundStyle(Theme.inkMuted)
            .frame(maxWidth: .infinity)
    }

    private func currentStep(_ job: Job) -> some View {
        let running = job.steps?.first { $0.state == "running" }
        let title = running?.name ?? (job.phase.isEmpty ? "配音、字幕和剪辑" : "处理中")
        let detail = running.map { $0.detail.isEmpty ? job.phase : $0.detail } ?? job.phase
        return HStack(alignment: .top, spacing: 12) {
            ProgressView().tint(Theme.brand)
                .frame(width: 22, height: 22)
                .padding(.top, 2)
            VStack(alignment: .leading, spacing: 2) {
                Text("现在这一步").font(NewsFonts.caption.weight(.medium)).foregroundStyle(Theme.onPanelMuted)
                Text(title).font(NewsFonts.title3.weight(.bold)).foregroundStyle(Theme.ink)
                if !detail.isEmpty {
                    Text(detail).font(NewsFonts.footnote).foregroundStyle(Theme.onPanelMuted)
                }
            }
            Spacer(minLength: 0)
        }
        .padding(16)
        .background(Theme.panel, in: RoundedRectangle(cornerRadius: 8))
    }

    /// 成片预览（员工版和普通版共用）。
    @ViewBuilder
    private func videoPreview(_ job: Job, radius: CGFloat = 8) -> some View {
        ZStack {
            RoundedRectangle(cornerRadius: radius).fill(Theme.brandSoft)
            if onWorksBoard {
                AuthImage(path: "/jobs/\(job.id)/cover?v=\(coverVersion)", maxSide: 900, fill: false)
            } else if let player, previewReady && previewStarted {
                VideoPlayer(player: player)
                    .clipShape(RoundedRectangle(cornerRadius: radius))
            } else {
                AuthImage(path: "/jobs/\(job.id)/cover?v=\(coverVersion)", maxSide: 900, fill: false)
                    .accessibilityHidden(true)
                VStack(spacing: 10) {
                    if previewReady, let player {
                        Button {
                            try? AVAudioSession.sharedInstance().setCategory(.playback, mode: .moviePlayback)
                            previewStarted = true
                            player.play()
                        } label: {
                            Label("播放视频", systemImage: "play.fill")
                        }
                        .buttonStyle(SoftButtonStyle())
                    } else if job.serverVideoDeleted == true {
                        Text(albums.isSaved(jobID, scope: session.accountScope)
                             ? "服务器副本已到期，请在手机相册查看。"
                             : "服务器副本已超过7天保留期。")
                    } else if let downloadError {
                        Text(downloadError).multilineTextAlignment(.center)
                        Button("重试在线播放") { reloadPreview(download: false) }
                            .buttonStyle(SoftButtonStyle())
                        Button("下载后播放") { reloadPreview(download: true) }
                            .buttonStyle(SoftButtonStyle())
                    } else if job.hasVideo {
                        ProgressView().tint(Theme.brand)
                        Text(downloadPreview ? "正在下载预览…" : "正在加载在线预览…")
                    }
                }
                .font(NewsFonts.footnote)
                .foregroundStyle(Theme.brandDeep)
                .padding(12)
                .background(.regularMaterial, in: RoundedRectangle(cornerRadius: radius))
            }
        }
        .aspectRatio(9 / 16, contentMode: .fit)
        .clipShape(RoundedRectangle(cornerRadius: radius))
        .frame(maxHeight: 440)
        .frame(maxWidth: .infinity)
    }

    @ViewBuilder
    private func completeSection(_ job: Job) -> some View {
        videoPreview(job)

        heading(job)
        if onWorksBoard {
            Button("前往作品") { session.showWorks() }
                .buttonStyle(OutlineButtonStyle())
        }
        if job.finishedWork != true, job.hasVideo || localVideo != nil {
            Button {
                Task { await saveVideo(job) }
            } label: {
                if savingVideo {
                    ProgressView().accessibilityLabel("正在保存视频")
                } else {
                    Label(albums.isSaved(job.id, scope: session.accountScope) ? "已保存相册" : "保存视频到相册",
                          systemImage: "square.and.arrow.down")
                }
            }
            .buttonStyle(OutlineButtonStyle())
            .disabled(savingVideo)
        }
        Text(job.serverVideoDeleted == true ? "服务器成片已清除。已保存到相册的副本仍可播放。"
             : [albums.statuses[jobID], job.retentionText.map { "服务器保留期\($0)" }]
                .compactMap { $0 }.joined(separator: " · "))
            .font(NewsFonts.footnote).foregroundStyle(Theme.inkMuted)
        HStack(spacing: 16) {
            Text([Format.relative(job.createdAt) + (job.finishedWork == true ? " 上传" : " 生成"),
                  job.videoBytes > 0 ? Format.megabytes(Int64(job.videoBytes)) : ""]
                .filter { !$0.isEmpty }.joined(separator: " · "))
                .font(NewsFonts.caption.weight(.medium))
                .foregroundStyle(Theme.inkMuted)
            Spacer()
            Button {
                Task { await saveCover(job) }
            } label: {
                Label("保存封面", systemImage: "photo").font(NewsFonts.footnote.weight(.semibold))
            }
            .disabled(!job.hasCover || working)
        }

        if job.hasCover {
            ThreeCoverChoices(prefix: "/jobs/\(job.id)", refreshKey: coverVersion.uuidString, onBusy: { coverUpdating = $0 }) {
                coverVersion = UUID(); toast = "封面和视频已更新"
                if let latest: Job = try? await session.api.get("/jobs/\(job.id)") { self.job = latest }
                LocalStorage.deleteVideo(jobID: job.id); localVideo = nil
                reloadPreview(download: false)
                await session.refreshHistory()
            }
        }

        if job.subtitleOnly == true {
            Button {
                subtitleRevisionJob = job
            } label: {
                Label("返回修改", systemImage: "square.and.pencil")
            }
            .buttonStyle(OutlineButtonStyle())
            .disabled(working)
            Text("回到字幕校对页修改标题、字幕或版式，确认后再出片。")
                .font(NewsFonts.footnote).foregroundStyle(Theme.inkMuted)
        }

        if job.finishedWork != true, job.subtitleOnly != true {
            Button {
                generationJob = job
            } label: {
                Label("重新生成", systemImage: "arrow.clockwise")
            }
            .buttonStyle(OutlineButtonStyle())

            NavigationLink {
                ScriptView(jobID: job.id, onCreated: { session.submitted($0) })
            } label: {
                LinkRow(icon: "doc.text", title: "口播文案", detail: "预览 · 修改后重新生成")
            }
            .buttonStyle(.plain)
        }

        VStack(alignment: .leading, spacing: 8) {
            Text("发布标题").font(NewsFonts.caption.weight(.medium)).foregroundStyle(Theme.inkMuted)
            TextField("发布标题", text: $publishTitle, axis: .vertical)
                .lineLimit(1...4)
                .font(NewsFonts.subheadline)
                .onChange(of: publishTitle) { _, value in
                    UserDefaults.standard.set(value, forKey: "title.\(jobID)")
                }
            Button {
                UIPasteboard.general.string = titleForSharing(publishTitle, newsroom: session.newsroom)
                toast = "标题已复制"
            } label: {
                Label("复制标题", systemImage: "doc.on.doc")
            }
            .buttonStyle(SoftButtonStyle(height: 36))
            if job.titleEditable == true {
                Button {
                    editedVideoTitle = job.title
                    showVideoTitleEditor = true
                } label: {
                    Label(savingVideoTitle ? "正在提交…" : "修改成片标题", systemImage: "pencil")
                }
                .buttonStyle(SoftButtonStyle(height: 36))
                .disabled(savingVideoTitle)
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.sunken, in: RoundedRectangle(cornerRadius: 6))

        if let url = URL(string: job.sourceUrl), !job.sourceUrl.isEmpty {
            Button("打开新闻原文") { openURL(url) }
                .font(NewsFonts.footnote.weight(.semibold))
        }
    }

    /// 米卡快剪普通版生成中，照设计图《米卡快剪-生成过程》第 2 屏：片型 + 百分比 + 五步清单，口播写好后可以先看。
    @ViewBuilder
    private func creatorProcessingSection(_ job: Job) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(alignment: .firstTextBaseline) {
                Text(job.kindLabel).font(NewsFonts.headline.weight(.bold)).foregroundStyle(Theme.ink)
                Spacer()
                Text("\(job.displayProgress)%")
                    .font(NewsFonts.system(size: 30, weight: .bold, design: .rounded).monospacedDigit())
                    .foregroundStyle(Theme.ink)
                    .contentTransition(.numericText())
            }
            ProgressBar(value: Double(job.displayProgress) / 100, active: true)
            if let steps = job.steps, !steps.isEmpty {
                VStack(alignment: .leading, spacing: 12) {
                    ForEach(steps) { step in
                        HStack(spacing: 10) {
                            Image(systemName: step.state == "done" ? "checkmark.circle.fill" : "circle")
                                .font(.system(size: 19, weight: step.state == "running" ? .bold : .regular))
                                .foregroundStyle(step.state == "done" ? Theme.accentInk
                                                 : step.state == "running" ? Theme.brand : Theme.lineStrong)
                            Text(step.name)
                                .font(NewsFonts.subheadline.weight(step.state == "running" ? .bold : .regular))
                                .foregroundStyle(step.state == "pending" ? Theme.inkMuted : Theme.ink)
                            if step.state == "running" {
                                Text("进行中").font(NewsFonts.caption.weight(.semibold)).foregroundStyle(Theme.brand)
                            }
                        }
                    }
                }
                .padding(.top, 2)
            } else {
                currentStep(job)
            }
        }
        .whiteCard()
        if job.scriptEditable == true {
            NavigationLink {
                ScriptView(jobID: job.id, onCreated: { session.submitted($0) })
            } label: {
                LinkRow(icon: "doc.text", title: "口播写好了", detail: "可以先看看，不满意改了重做")
            }
            .buttonStyle(.plain)
        }
        Text("可以离开这页，做好后在「记录」里能看到。\n关掉 App 或锁屏也会继续生成。")
            .font(NewsFonts.caption)
            .foregroundStyle(Theme.inkMuted)
            .multilineTextAlignment(.center)
            .frame(maxWidth: .infinity)
    }

    /// 米卡快剪普通版成片页，照效果图「成片好了」：视频 → 一行信息 → 发到抖音 / 存相册 / 分享 → 不扣次数的修改。
    @ViewBuilder
    private func creatorCompleteSection(_ job: Job) -> some View {
        VStack(spacing: 10) {
            videoPreview(job, radius: 16)
            CreatorResultMeta(job: job)
        }
        VStack(alignment: .leading, spacing: 12) {
            Text("分享发布").font(NewsFonts.system(size: 17, weight: .bold)).foregroundStyle(Theme.ink)
            CreatorShareBar(job: job)
        }
        .whiteCard()
        if job.subtitleOnly == true {
            Button {
                subtitleRevisionJob = job
            } label: {
                Label("返回修改字幕", systemImage: "square.and.pencil")
            }
            .buttonStyle(OutlineButtonStyle())
            .disabled(working)
        } else if job.finishedWork != true {
            VStack(alignment: .leading, spacing: 12) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("不满意？").font(NewsFonts.system(size: 17, weight: .bold)).foregroundStyle(Theme.ink)
                    Text("下面的修改不扣次数").font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                }
                NavigationLink {
                    ScriptView(jobID: job.id, onCreated: { session.submitted($0) })
                } label: {
                    Label("改口播重做", systemImage: "doc.text")
                }
                .buttonStyle(ChipButtonStyle())
            }
            .whiteCard()
            if job.hasCover {
                ThreeCoverChoices(prefix: "/jobs/\(job.id)", refreshKey: coverVersion.uuidString, onBusy: { coverUpdating = $0 }) {
                    coverVersion = UUID(); toast = "封面和视频已更新"
                    if let latest: Job = try? await session.api.get("/jobs/\(job.id)") { self.job = latest }
                    LocalStorage.deleteVideo(jobID: job.id); localVideo = nil
                    reloadPreview(download: false)
                    await session.refreshHistory()
                }
                .whiteCard()
            }
        }
    }

    @ViewBuilder
    private func failedSection(_ job: Job) -> some View {
        heading(job)
        VStack(alignment: .leading, spacing: 8) {
            Text(job.state == "cancelled" ? "这条视频已终止生成。" : "这条视频没有生成成功。")
                .font(NewsFonts.body.weight(.semibold))
                .foregroundStyle(Theme.cautionInk)
            if !job.error.isEmpty {
                Text(job.error).font(NewsFonts.subheadline).foregroundStyle(Theme.ink)
            }
            if let stage = job.failedStageText {
                Text("失败步骤：\(stage)").font(NewsFonts.footnote).foregroundStyle(Theme.inkMuted)
            }
            if job.state == "cancelled", job.scriptEditable == true {
                NavigationLink {
                    ScriptView(jobID: job.id, editOnOpen: true, onCreated: { session.submitted($0) })
                } label: {
                    Text("修改口播")
                }
                .buttonStyle(PrimaryButtonStyle())
                .disabled(working)
            }
            if job.subtitleOnly == true {
                if job.failedMaterialIndex == nil {
                    Button("返回修改") {
                        if job.subtitleDraftState != nil { subtitleDraftJob = job }
                        else { subtitleRevisionJob = job }
                    }
                        .buttonStyle(PrimaryButtonStyle()).disabled(working)
                } else {
                    Text("请在手工剪辑里重新选择视频并识别字幕。")
                        .font(NewsFonts.footnote).foregroundStyle(Theme.inkMuted)
                }
            } else {
                let retry = Button("再次生成") { generationJob = job }.disabled(working)
                if let index = job.failedMaterialIndex {
                    PhotosPicker(selection: $replacementItem, matching: .any(of: [.images, .videos])) {
                        Text("替换第 \(index) 个素材")
                    }
                    .buttonStyle(PrimaryButtonStyle()).disabled(working)
                } else if job.scriptEditable == true {
                    retry.buttonStyle(OutlineButtonStyle())
                } else {
                    retry.buttonStyle(PrimaryButtonStyle())
                }
                Text(job.failedMaterialIndex != nil ? "选好替换素材后，可以确认生成参数。"
                     : "先检查生成参数，确认后再提交。")
                    .font(NewsFonts.footnote)
                    .foregroundStyle(Theme.inkMuted)
            }
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.cautionSoft, in: RoundedRectangle(cornerRadius: 6))
        if let steps = job.steps, !steps.isEmpty {
            StepList(steps: steps)
        }
        // 日志只给管理员；员工看上面的失败原因和「再次生成」。
        if session.user?.role == "admin", let logs = job.logs, !logs.isEmpty {
            DisclosureGroup("任务日志（仅管理员可见）") {
                Text(logs.joined(separator: "\n"))
                    .font(NewsFonts.caption.monospaced())
                    .textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            .tint(Theme.brand)
        }
        if let url = URL(string: job.sourceUrl), !job.sourceUrl.isEmpty {
            Button("打开新闻原文") { openURL(url) }
                .font(NewsFonts.footnote.weight(.semibold))
        }
    }

    @ViewBuilder
    private var bottomBar: some View {
        // 米卡快剪普通版的发到抖音 / 存相册 / 分享放在页面里，紧跟视频（creatorCompleteSection），不占底栏。
        if let job, job.isComplete, (job.finishedWork != true || job.withdrawnFromWorks == true), session.options?.worksBoard == true, !session.isCreator {
            pushButton(job)
                .padding(.horizontal, 20)
                .padding(.vertical, 12)
                .background(Theme.surface.overlay(alignment: .top) { Rectangle().fill(Theme.line).frame(height: 1) })
        } else if let job, job.isProcessing, job.canCancel {
            Button {
                confirmCancel = true
            } label: {
                Text(job.cancelRequested ? "正在终止…" : (job.isQueued ? "取消排队" : "终止生成"))
            }
            .buttonStyle(OutlineButtonStyle(tint: Theme.inkMuted, height: 44))
            .disabled(job.cancelRequested || working)
            .padding(.horizontal, 20)
            .padding(.vertical, 12)
            .background(Theme.surface)
        }
    }

    // MARK: - Actions

    private func poll() async {
        var failures = 0
        while !Task.isCancelled {
            do {
                let wantsLogs = session.user?.role == "admin"
                    && (showLogs || (job.map { !$0.isProcessing && !$0.isComplete } ?? false))
                let query = wantsLogs ? [URLQueryItem(name: "logs", value: "1")] : []
                let latest: Job = try await session.api.get("/jobs/\(jobID)", query: query)
                try Task.checkCancellation()
                failures = 0
                withAnimation { job = latest }
                if let draft = latest.authorDraft, !authorDraftLoaded {
                    authorTitle = draft.title
                    authorScript = draft.script
                    authorDraftLoaded = true
                }
                session.rememberJob(latest)
                if latest.isComplete {
                    UIApplication.shared.isIdleTimerDisabled = false
                    if publishTitle.isEmpty {
                        publishTitle = UserDefaults.standard.string(forKey: "title.\(jobID)") ?? latest.publicationTitle
                    }
                    return
                }
                if !latest.isProcessing || latest.awaitsSubtitleReview {
                    // Failed/cancelled jobs come back with their logs.
                    UIApplication.shared.isIdleTimerDisabled = false
                    return
                }
                UIApplication.shared.isIdleTimerDisabled = false
            } catch {
                if Task.isCancelled { return }
                failures += 1
                toast = session.message(for: error)
            }
            let seconds = min(30, 5 * max(1, failures))
            do { try await Task.sleep(nanoseconds: UInt64(seconds) * 1_000_000_000) }
            catch { return }
        }
    }

    private struct RetryBody: Encodable {
        let idempotencyKey: String
        let generationSettings: RegenerationSettings
        var replaceMaterialIndex: Int? = nil
        var replacementUploadId: String? = nil
    }

    private struct PreviewTicket: Decodable { let ticket: String }

    @MainActor
    private func resumeUpload(_ job: Job, items: [PhotosPickerItem]) async {
        guard !working, let key = job.uploadSubmissionId, session.uploadProgress?.active != true else { return }
        let scope = session.accountScope
        working = true
        workingLabel = "正在准备素材…"
        defer { working = false; resumedItems = [] }
        var materials: [LocalMaterial] = []
        do {
            for item in items { materials.append(try await MediaPrep.load(item)) }
            guard scope == session.accountScope, !Task.isCancelled else { throw CancellationError() }
            session.startUpload(materials: materials, title: job.displayTitle, openProgress: true,
                                batch: key, existingPreparationID: job.id) { ids in
                UploadJobBody(uploadIds: ids, mode: "", text: "", title: "", date: "",
                              signoff: false, sourceVolume: 0, duration: 0, voice: "", music: "", bgmVolume: 0)
            }
        } catch {
            LocalStorage.delete(materials.map(\.fileURL))
            if scope == session.accountScope { toast = session.message(for: error) }
        }
    }

    private func reloadPreview(download: Bool) {
        downloadPreview = download
        retryDownload = UUID()
    }

    @MainActor
    private func loadPreview(_ job: Job, download: Bool) async {
        playerObservation = nil
        player?.pause()
        player = nil
        previewReady = false
        previewStarted = false
        downloadError = nil
        let scope = session.accountScope
        if let local = validLocalVideo(job) {
            LocalStorage.touch(local)
            localVideo = local
            observePreviewItem(AVPlayerItem(url: local), scope: scope)
        } else if job.hasVideo {
            localVideo = nil
            do {
                let api = session.api
                if download {
                    let target = cachedVideoURL
                    let request = try api.request("GET", "/jobs/\(jobID)/video", timeout: 600)
                    try await Transfer.download(request, to: target, expectedBytes: job.videoBytes) { _ in }
                    try Task.checkCancellation()
                    guard scope == session.accountScope else { return }
                    LocalStorage.touch(target)
                    localVideo = target
                    observePreviewItem(AVPlayerItem(url: target), scope: scope)
                } else {
                    let resource = "/jobs/\(jobID)/preview"
                    let ticket: PreviewTicket = try await api.post(resource, EmptyBody())
                    try Task.checkCancellation()
                    guard scope == session.accountScope else { return }
                    let url = try api.url(resource, query: [URLQueryItem(name: "ticket", value: ticket.ticket)])
                    observePreviewItem(AVPlayerItem(url: url), scope: scope)
                }
            } catch {
                if !Task.isCancelled, scope == session.accountScope { downloadError = session.message(for: error) }
            }
        }
        guard let item = player?.currentItem else { return }
        try? await Task.sleep(for: .seconds(15))
        if !Task.isCancelled, scope == session.accountScope, player?.currentItem === item, !previewReady {
            player = nil
            downloadError = "预览加载超时，请重试。"
        }
    }

    @MainActor
    private func observePreviewItem(_ item: AVPlayerItem, scope: String) {
        player = AVPlayer(playerItem: item)
        playerObservation = item.observe(\.status, options: [.initial, .new]) { item, _ in
            Task { @MainActor in
                guard player?.currentItem === item, scope == session.accountScope else { return }
                if item.status == .readyToPlay {
                    previewReady = true
                } else if item.status == .failed {
                    previewReady = false
                    player = nil
                    if localVideo != nil {
                        LocalStorage.deleteVideo(jobID: jobID)
                        localVideo = nil
                    }
                    downloadError = "视频预览失败，请重试。"
                }
            }
        }
    }

    @MainActor
    private func regenerateTitle(_ title: String) async {
        guard !savingVideoTitle else { return }
        savingVideoTitle = true
        defer { savingVideoTitle = false }
        let scope = session.accountScope
        do {
            let next: Job = try await session.api.post("/jobs/\(jobID)/rescript", ["title": title])
            guard scope == session.accountScope else { return }
            session.submitted(next, openProgress: true)
        } catch {
            if scope == session.accountScope { toast = error.localizedDescription }
        }
    }

    @MainActor
    private func submitRegeneration(_ source: Job, settings: RegenerationSettings) async throws {
        let scope = session.accountScope
        let client = session.api
        var body = RetryBody(idempotencyKey: retryKey, generationSettings: settings)
        if let index = source.failedMaterialIndex, let replacementItem {
            let material = try await MediaPrep.load(replacementItem)
            defer { LocalStorage.delete([material.fileURL]) }
            let file = try await MediaPrep.uploadFile(for: material)
            defer { if file != material.fileURL { LocalStorage.delete([file]) } }
            guard scope == session.accountScope else { throw CancellationError() }
            let request = try client.request("POST", "/uploads", timeout: 600)
            let response: UploadResponse = try await Transfer.upload(
                file, filename: "replacement.\(file.pathExtension.lowercased())",
                mimeType: MediaPrep.mimeType(for: file), request: request
            ) { _ in }
            body.replaceMaterialIndex = index
            body.replacementUploadId = response.uploadId
        }
        guard scope == session.accountScope else { throw CancellationError() }
        let next: Job = try await client.post("/jobs/\(source.id)/retry", body)
        guard scope == session.accountScope else { throw CancellationError() }
        retryKey = UUID().uuidString
        session.submitted(next, openProgress: true)
    }

    private func validLocalVideo(_ job: Job) -> URL? {
        let target = cachedVideoURL
        let attributes = try? FileManager.default.attributesOfItem(atPath: target.path)
        let size = (attributes?[.size] as? NSNumber)?.intValue ?? 0
        if size > 0 && (job.videoBytes == 0 || size == job.videoBytes) {
            return target
        }
        return nil
    }

    /// Clear the app cache; the independent Photos copy is preserved.
    private func removeLocalCopy() {
        player?.pause()
        player = nil
        localVideo = nil
        LocalStorage.deleteVideo(jobID: jobID)
        reloadPreview(download: false)
        toast = "App缓存已清理，相册视频不受影响；服务器副本保留7天"
    }

    private func pushButton(_ job: Job) -> some View {
        VStack(spacing: 4) {
            if job.inWorks == true {
                Button {
                    session.showWorks()
                } label: {
                    Label("已内部推送 · 前往作品", systemImage: "checkmark.circle.fill")
                }
                .buttonStyle(OutlineButtonStyle(tint: Theme.accentInk))
            } else {
                Button {
                    if let notice = session.options?.processing, !session.hasProcessingConsent(notice) {
                        pushNotice = notice
                    } else {
                        Task { await pushToWorks() }
                    }
                } label: {
                    Label(working ? workingLabel : "内部推送", systemImage: "arrow.up.circle.fill")
                }
                .buttonStyle(PrimaryButtonStyle())
                .disabled(!job.hasVideo || working)
            }
            Text(job.inWorks == true ? "在「作品」里能看到，等有权限的人发布。" : "一键把成片放进「作品」，同事可以直接查看。")
                .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
        }
    }

    @MainActor private func pushToWorks() async {
        struct Empty: Encodable {}
        guard let current = job, current.hasVideo, current.inWorks != true, !working, !coverUpdating else { return }
        let scope = session.accountScope
        working = true
        workingLabel = "正在推送…"
        defer { working = false }
        do {
            let updated: Job
            do {
                updated = try await session.api.post("/jobs/\(current.id)/push", Empty())
            } catch APIError.network(let message) {
                guard scope == session.accountScope else { return }
                workingLabel = "正在确认推送结果…"
                guard let latest: Job = try? await session.api.get("/jobs/\(current.id)", timeout: 6),
                      latest.inWorks == true else { throw APIError.network(message) }
                updated = latest
            }
            guard scope == session.accountScope else { return }
            job = updated
            session.workPushed(updated)
            WorkLocalDrafts.shared.remove(current.id, scope: scope)
            toast = "已内部推送，大家在「作品」里能看到"
        } catch { toast = session.message(for: error) }
    }

    @MainActor private func saveVideo(_ job: Job) async {
        guard !savingVideo, !coverUpdating, job.isComplete, job.finishedWork != true else { return }
        let scope = session.accountScope
        savingVideo = true
        defer { savingVideo = false }
        do {
            try await albums.save(job, api: session.api, scope: scope)
            guard scope == session.accountScope else { return }
            toast = "视频已保存到相册"
        } catch {
            if scope == session.accountScope, !(error is CancellationError) {
                toast = session.message(for: error)
            }
        }
    }

    private func retrySubtitleExport(_ job: Job) async {
        struct Retry: Encodable { let idempotencyKey: String }
        working = true
        defer { working = false }
        let scope = session.accountScope
        do {
            let result: Job = try await session.api.post("/jobs/\(job.id)/retry", Retry(idempotencyKey: retryKey))
            guard scope == session.accountScope else { return }
            session.submitted(result, openProgress: true)
        } catch {
            if scope == session.accountScope { toast = session.message(for: error) }
        }
    }

    private func saveCover(_ job: Job) async {
        guard !working else { return }
        working = true
        workingLabel = "正在保存封面…"
        defer { working = false }
        let target = FileManager.default.temporaryDirectory.appendingPathComponent("cover-\(jobID).jpg")
        defer { LocalStorage.delete([target]) }
        do {
            let request = try session.api.request("GET", "/jobs/\(jobID)/cover")
            try await Transfer.download(request, to: target) { _ in }
            try await PhotoSaver.saveImage(target)
            toast = "封面已保存到相册"
        } catch {
            toast = (error as? LocalizedError)?.errorDescription ?? "保存失败"
        }
    }

    private func cancel() async {
        working = true
        defer { working = false }
        do {
            let latest: Job = try await session.api.post("/jobs/\(jobID)/cancel", EmptyBody())
            job = latest
            toast = "已发送终止请求"
        } catch {
            toast = session.message(for: error)
        }
    }
}

/// Deep mode's steps as a route: done = filled purple, now = mint ring, waiting = hollow circle.
struct StepList: View {
    let steps: [JobStep]

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            ForEach(Array(steps.enumerated()), id: \.element.id) { index, step in
                HStack(alignment: .top, spacing: 12) {
                    VStack(spacing: 0) {
                        marker(step.state)
                        if index < steps.count - 1 {
                            Rectangle()
                                .fill(step.state == "done" ? Theme.brand : Theme.line)
                                .frame(width: 2)
                                .frame(maxHeight: .infinity)
                        }
                    }
                    .frame(width: 22)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(step.name)
                            .font(NewsFonts.subheadline.weight(step.state == "running" ? .bold : .semibold))
                            .foregroundStyle(step.state == "pending" ? Theme.inkMuted : Theme.ink)
                        if !step.detail.isEmpty {
                            Text(step.detail)
                                .font(NewsFonts.caption)
                                .foregroundStyle(step.state == "running" ? Theme.accentInk : Theme.inkMuted)
                        }
                    }
                    .padding(.bottom, 12)
                    Spacer(minLength: 0)
                }
            }
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.sunken, in: RoundedRectangle(cornerRadius: 6))
    }

    @ViewBuilder
    private func marker(_ state: String) -> some View {
        switch state {
        case "done":
            Image(systemName: "checkmark")
                .font(NewsFonts.system(size: 11, weight: .heavy))
                .foregroundStyle(Theme.onBrand)
                .frame(width: 22, height: 22)
                .background(Theme.brand, in: Circle())
        case "running":
            ProgressView().tint(Theme.brand).frame(width: 22, height: 22)
        case "failed":
            Image(systemName: "xmark")
                .font(NewsFonts.system(size: 11, weight: .heavy))
                .foregroundStyle(Theme.cautionInk)
                .frame(width: 22, height: 22)
                .background(Theme.cautionSoft, in: Circle())
        default:
            Circle().strokeBorder(Theme.lineStrong, lineWidth: 2)
                .frame(width: 18, height: 18)
                .padding(2)
        }
    }
}

/// Thick rounded progress bar in the brand colour with a mint tip.
struct ProgressBar: View {
    let value: Double
    var active = false

    var body: some View {
        GeometryReader { proxy in
            let filled = max(0, min(1, value)) * proxy.size.width
            ZStack(alignment: .leading) {
                Capsule().fill(Theme.line)
                HStack(spacing: 0) {
                    Rectangle().fill(Theme.brand)
                    Rectangle().fill(Theme.accent).frame(width: min(10, filled / 3))
                }
                .frame(width: filled)
                .clipShape(Capsule())
                .animation(.easeOut(duration: 0.4), value: value)
                if active {
                    TimelineView(.animation(minimumInterval: 0.05, paused: !active)) { context in
                        let phase = context.date.timeIntervalSinceReferenceDate.truncatingRemainder(dividingBy: 2) / 2
                        LinearGradient(colors: [.clear, .white.opacity(0.45), .clear], startPoint: .leading, endPoint: .trailing)
                            .frame(width: 34).offset(x: (max(34, filled) + 34) * phase - 34)
                    }
                    .frame(width: max(8, filled), alignment: .leading)
                    .clipShape(Capsule())
                    .accessibilityHidden(true)
                }
            }
        }
        .frame(height: 10)
        .accessibilityElement()
        .accessibilityLabel("进度")
        .accessibilityValue("\(Int(value * 100))%")
    }
}

/// A bordered row that opens another screen.
struct LinkRow: View {
    let icon: String
    let title: String
    let detail: String

    var body: some View {
        HStack(spacing: 12) {
            Image(systemName: icon)
                .font(NewsFonts.title3)
                .foregroundStyle(Theme.brand)
                .frame(width: 28)
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(NewsFonts.body.weight(.semibold)).foregroundStyle(Theme.ink)
                if !detail.isEmpty {
                    Text(detail).font(NewsFonts.caption.weight(.medium)).foregroundStyle(Theme.inkMuted)
                }
            }
            Spacer()
            Image(systemName: "chevron.right").font(NewsFonts.footnote.weight(.semibold)).foregroundStyle(Theme.lineStrong)
        }
        .padding(.horizontal, 16)
        .frame(minHeight: 60)
        .background(Theme.surface, in: RoundedRectangle(cornerRadius: 6))
        .overlay(RoundedRectangle(cornerRadius: 6).stroke(Theme.line))
        .contentShape(Rectangle())
    }
}

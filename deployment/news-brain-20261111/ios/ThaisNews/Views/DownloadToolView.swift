import AVKit
import SwiftUI
import UIKit

struct DownloadRecordRoute: Hashable { let id: String }

struct DownloadToolView: View {
    @EnvironmentObject private var session: AppSession
    @EnvironmentObject private var downloads: DownloadRecords
    var recordID: String? = nil
    var backTitle = "返回"
    /// 从别的工具带来的链接（例如找素材里的 Facebook 帖子）；打开时先填好，由编辑点下载。
    var initialLink: String? = nil
    @Environment(\.dismiss) private var dismiss
    @State private var text = ""
    @State private var submittedID: String?
    @State private var player: AVPlayer?
    @State private var busy = false
    @State private var playWhenReady = false
    @State private var transferring = false
    @State private var progress = 0.0
    @State private var error: String?
    @State private var toast: String?
    @State private var making = false
    @State private var photoRevision = 0

    /// 从记录里重新下载后，看的是新的那一次。
    private var job: DownloadJob? { (submittedID ?? recordID).flatMap(downloads.record)?.job }
    /// 失败的记录：留着当时的链接就能直接重试。
    private var retryLink: String? {
        guard let job, !job.pending, !job.complete else { return nil }
        return (submittedID ?? recordID).flatMap(downloads.record)?.link
    }
    private var active: Bool { job?.pending == true }

    private var localFile: URL? {
        guard let job, let target = downloads.destination(for: job) else { return nil }
        let legacy = MediaPrep.workFolder.appendingPathComponent(target.lastPathComponent)
        return [target, legacy].first { file in
            let size = (try? file.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0
            let expected = job.result?.bytes ?? 0
            return size > 0 && (expected <= 0 || size == expected)
        }
    }

    var body: some View {
        EditorToolScreen(title: "下载素材", subtitle: "粘贴链接，下载视频、图集和原帖文字",
                         backTitle: backTitle) {
            if recordID == nil {
                EditorToolField(title: "视频或图集链接", placeholder: "粘贴链接或分享文字", text: $text, height: 94)
                Button {
                    Task { await submit() }
                } label: {
                    Label(busy || active ? "正在准备文件…" : "开始下载", systemImage: "arrow.down.to.line")
                }
                .buttonStyle(PrimaryButtonStyle())
                .disabled(busy || active || transferring || text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || text.count > 4096)
            } else if job == nil {
                Text("找不到这条下载记录。")
            }

            if active { ProgressView("正在下载素材…") }
            if let message = error ?? job?.error { Text(message).foregroundStyle(Theme.cautionInk) }
            if let job, !job.pending, !job.complete {
                // 失败的记录：说明没下载成，给一个重试入口。
                VStack(alignment: .leading, spacing: 10) {
                    Label("这次没有下载成功", systemImage: "exclamationmark.triangle")
                        .font(NewsFonts.headline).foregroundStyle(Theme.cautionInk)
                    if job.error == nil, error == nil {
                        Text("服务器没有给出原因，请重试。").font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                    }
                    if let retryLink {
                        Button {
                            Task { await submit(retryLink) }
                        } label: {
                            Label(busy ? "正在重新提交…" : "重新下载", systemImage: "arrow.clockwise").frame(maxWidth: .infinity)
                        }
                        .buttonStyle(SoftButtonStyle())
                        .disabled(busy || transferring)
                    } else if recordID != nil {
                        Text("这条记录没有留下链接，请回到「下载素材」重新粘贴。")
                            .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading).padding(14).editorToolBorder()
            }
            if let job, let result = job.result {
                if result.isPhotoGallery {
                    photoSection(result, jobID: job.jobId)
                } else {
                    mediaSection
                }
                VStack(alignment: .leading, spacing: 12) {
                    Text("原帖文案").font(NewsFonts.headline).accessibilityAddTraits(.isHeader)
                    VStack(alignment: .leading, spacing: 10) {
                        if !result.title.isEmpty { Text(result.title).font(NewsFonts.headline) }
                        if !result.platform.isEmpty || !result.author.isEmpty {
                            Text([result.platform, result.author].filter { !$0.isEmpty }.joined(separator: " · "))
                                .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                        }
                        if !result.description.isEmpty && result.description != result.title {
                            Text(result.description).textSelection(.enabled)
                        }
                        if let url = URL(string: result.sourceUrl), !result.sourceUrl.isEmpty {
                            Link("打开原帖", destination: url)
                        }
                    }.frame(maxWidth: .infinity, alignment: .leading).padding(14).editorToolBorder()

                    Button {
                        UIPasteboard.general.string = [result.title, result.description == result.title ? "" : result.description,
                                                       [result.platform, result.author, result.sourceUrl].filter { !$0.isEmpty }.joined(separator: " · ")]
                            .filter { !$0.isEmpty }.joined(separator: "\n\n")
                        toast = "已复制"
                    } label: {
                        Label("复制原帖文字和来源", systemImage: "doc.on.doc").frame(maxWidth: .infinity)
                    }.buttonStyle(SoftButtonStyle())
                }
                searchSection(result)
            }
            if recordID == nil, submittedID != nil {
                Button("查看记录") {
                    dismiss()
                    session.showHistory()
                }.font(NewsFonts.subheadline.weight(.semibold))
            }
        }
        .navigationDestination(isPresented: $making) {
            if let file = localFile, let result = job?.result {
                MakeVideoView(seed: MakeVideoSeed(
                    backTitle: "下载素材", videoFile: file, videoSeconds: result.duration, title: result.title,
                    sourceText: [result.title, result.description == result.title ? "" : result.description]
                        .filter { !$0.isEmpty }.joined(separator: "\n\n")))
            }
        }
        .onAppear {
            if recordID == nil, submittedID == nil, text.isEmpty, let initialLink, !initialLink.isEmpty { text = initialLink }
        }
        .task(id: localFile) {
            player?.pause()
            player = localFile.flatMap { file in
                guard ["mp4", "mov", "m4v"].contains(file.pathExtension.lowercased()) else { return nil }
                return AVPlayer(url: file)
            }
            if playWhenReady, let player {
                playWhenReady = false
                player.play()
            }
        }
        .onDisappear { player?.pause() }
        .toast($toast)
    }

    private func photoSection(_ result: DownloadJob.Result, jobID: String) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("图片预览").font(NewsFonts.headline).accessibilityAddTraits(.isHeader)
            if let file = localFile {
                DownloadPhotoGallery(file: file, expectedCount: result.photoCount, retrying: transferring) {
                    Task { await transfer(replacingPhotoArchive: true) }
                }
                .id(photoRevision)
            } else if transferring {
                ProgressView(value: progress) { Text("正在下载图片…") }
            } else {
                Button {
                    Task { await transfer() }
                } label: {
                    Label("下载图片", systemImage: "arrow.down.to.line").frame(maxWidth: .infinity)
                }
                .buttonStyle(PrimaryButtonStyle())
                .disabled(busy)
            }
            if error != nil, !result.sourceUrl.isEmpty {
                Button("从原帖重新下载") { Task { await submit(result.sourceUrl) } }
                    .buttonStyle(SoftButtonStyle())
                    .disabled(busy || transferring)
            }
        }
        .task(id: jobID) {
            if localFile == nil { await transfer() }
        }
    }

    private var mediaSection: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("预览与文件").font(NewsFonts.headline).accessibilityAddTraits(.isHeader)
            if let player, localFile != nil {
                VideoPlayer(player: player)
                    .frame(height: 270)
                    .clipShape(RoundedRectangle(cornerRadius: 8))
            } else if localFile == nil {
                Button {
                    playWhenReady = true
                    Task { await transfer() }
                } label: {
                    VStack(spacing: 8) {
                        Image(systemName: "play.fill").font(.title2)
                        Text("下载后预览").font(NewsFonts.caption)
                    }
                    .frame(maxWidth: .infinity, minHeight: 180)
                    .foregroundStyle(Theme.brand)
                    .background(Theme.brandSoft, in: RoundedRectangle(cornerRadius: 8))
                    .contentShape(Rectangle())
                }.buttonStyle(.plain).disabled(transferring)
            }
            if let file = localFile {
                ShareLink(item: file) {
                    Label("分享或存到文件", systemImage: "square.and.arrow.up").frame(maxWidth: .infinity)
                }.buttonStyle(SoftButtonStyle())
            } else if transferring {
                ProgressView(value: progress) { Text("正在下载到本机…") }
            } else {
                Button {
                    Task { await transfer() }
                } label: {
                    Label("下载到本机", systemImage: "arrow.down.to.line").frame(maxWidth: .infinity)
                }.buttonStyle(SoftButtonStyle()).disabled(busy)
            }
            if session.supports(.upload) && session.options?.editorTools == true {
                Button {
                    guard let file = localFile, let result = job?.result else { return }
                    player?.pause()
                    session.sendToUpload(file: file, title: result.title,
                                         sourceText: result.description == result.title ? "" : result.description)
                } label: {
                    Label("剪辑", systemImage: "scissors").frame(maxWidth: .infinity)
                }
                .buttonStyle(PrimaryButtonStyle(height: 44))
                .disabled(localFile == nil || player == nil || session.uploadProgress?.active == true)
                Button { making = true } label: {
                    Label("做成视频（自动补文案和声音）", systemImage: "film").frame(maxWidth: .infinity)
                }
                .buttonStyle(SoftButtonStyle())
                .disabled(localFile == nil || player == nil)
                Text("「剪辑」会把这条视频带到手工剪辑，素材一直留在那里，直到你自己删掉或提交生成。")
                    .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
            }
            if localFile == nil {
                Text("可返回，下载会在后台继续。完成后可到「记录」查看。")
                    .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
            }
        }
    }

    private func searchSection(_ result: DownloadJob.Result) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("用这条素材继续找").font(NewsFonts.headline)
            let query = result.title.trimmingCharacters(in: .whitespacesAndNewlines)
            if session.eventsEnabled, query.count >= 4 {
                NavigationLink {
                    BrainDiscoverView(backTitle: "下载素材", initialPlan: query)
                } label: {
                    Label("深度搜索", systemImage: "magnifyingglass").frame(maxWidth: .infinity)
                }.buttonStyle(PrimaryButtonStyle(height: 44))
            }
            if !query.isEmpty {
                HStack(spacing: 8) {
                    searchLink("搜索 Facebook", base: "https://www.facebook.com/search/posts/", query: query)
                    searchLink("搜索 TikTok", base: "https://www.tiktok.com/search", query: query)
                }
            }
        }
    }

    @ViewBuilder private func searchLink(_ label: String, base: String, query: String) -> some View {
        if let url = searchURL(base: base, query: query) {
                Link(destination: url) {
                    Label(label, systemImage: "magnifyingglass").frame(maxWidth: .infinity)
                }.buttonStyle(SoftButtonStyle())
        }
    }

    private func searchURL(base: String, query: String) -> URL? {
        var address = URLComponents(string: base)
        address?.queryItems = [URLQueryItem(name: "q", value: String(query.prefix(150)))]
        return address?.url
    }

    /// `link` 有值时是从失败记录重试，否则用输入框里的内容。只在编辑点了按钮时调用。
    @MainActor private func submit(_ link: String? = nil) async {
        guard !active && !busy && !transferring else { return }
        UIApplication.shared.sendAction(#selector(UIResponder.resignFirstResponder), to: nil, from: nil, for: nil)
        busy = true; error = nil; playWhenReady = false
        if link == nil { submittedID = nil }
        defer { busy = false }
        do { submittedID = try await downloads.submit(link ?? text, accountScope: session.accountScope) }
        catch is CancellationError {}
        catch { self.error = session.message(for: error) }
    }

    @MainActor private func transfer(replacingPhotoArchive: Bool = false) async {
        guard !transferring, let job, let media = job.result,
              let target = downloads.destination(for: job) else { return }
        transferring = true; error = nil; progress = 0
        defer { transferring = false }
        do {
            let request = try session.api.request("GET", "/tools/download/\(job.jobId)/file")
            let update: @Sendable (Double) -> Void = { value in
                Task { @MainActor in progress = value }
            }
            do {
                try await Transfer.download(request, to: target, expectedBytes: media.bytes,
                                            inBackground: !replacingPhotoArchive, progress: update)
            } catch where media.isPhotoGallery && !replacingPhotoArchive && !Task.isCancelled {
                try await Transfer.download(request, to: target, expectedBytes: media.bytes, progress: update)
            }
            if media.isPhotoGallery { photoRevision += 1 }
        } catch is CancellationError {
        } catch {
            playWhenReady = false
            self.error = session.message(for: error)
        }
    }
}

private extension DownloadJob.Result {
    var isPhotoGallery: Bool { fileType.lowercased() == "zip" || (photoCount ?? 0) > 0 }
}

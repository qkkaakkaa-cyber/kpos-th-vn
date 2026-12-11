import SwiftUI
import UIKit

/// 米卡快剪普通版成片页底部：发到抖音（主按钮）、存到相册、系统分享。
/// 抖音开放平台的发布能力（aweme.share）批下来之前，SDK 会返回「没有投稿权限」；
/// 这时自动改成「存相册 + 复制标题 + 打开抖音」，用户在抖音里点「＋」选这条视频发布。
struct CreatorShareBar: View {
    let job: Job
    @EnvironmentObject private var session: AppSession
    @EnvironmentObject private var albums: AlbumDelivery
    @State private var working: String?
    @State private var toast: String?
    @State private var sharing: CreatorShareItems?
    @State private var askingDouyinConsent = false
    @State private var publishedAt: Date?

    private var caption: String { job.displayTitle }
    private var publishedKey: String { Self.publishedKey(jobID: job.id, scope: session.accountScope) }

    static func publishedKey(jobID: String, scope: String) -> String {
        "creator.douyin.published." + AlbumDelivery.scopeKey(scope) + "." + jobID
    }

    /// 这条成片在本机记过「已发布到抖音」的时间（记录列表也用它标「已发到抖音」）。
    static func publishedDate(jobID: String, scope: String) -> Date? {
        let stamp = UserDefaults.standard.double(forKey: publishedKey(jobID: jobID, scope: scope))
        return stamp > 0 ? Date(timeIntervalSince1970: stamp) : nil
    }

    var body: some View {
        VStack(spacing: 10) {
            if let publishedAt {
                HStack(spacing: 10) {
                    Image(systemName: "checkmark.circle.fill").font(.system(size: 22)).foregroundStyle(Color(light: 0x1F8A5F, dark: 0x2FA877))
                    VStack(alignment: .leading, spacing: 1) {
                        Text("已发布到抖音").font(NewsFonts.subheadline.weight(.bold)).foregroundStyle(Color(light: 0x1F6B4A, dark: 0x8FD6C2))
                        Text(publishedAt.formatted(.relative(presentation: .named)) + " · 记录里也能看到")
                            .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                    }
                    Spacer()
                }
                .padding(12)
                .background(Color(light: 0xEAF6F0, dark: 0x18332C), in: RoundedRectangle(cornerRadius: 14))
            }
            Button { start(.douyin) } label: {
                VStack(spacing: 2) {
                    HStack(spacing: 8) {
                        if working != nil { ProgressView().tint(.white) } else {
                            Image(systemName: "music.note").font(.system(size: 17, weight: .bold))
                        }
                        Text(working ?? (publishedAt == nil ? "发到抖音" : "再发一次到抖音"))
                            .font(NewsFonts.body.weight(.bold))
                    }
                    if working == nil && publishedAt == nil {
                        Text("在抖音里预览、由你确认发布")
                            .font(NewsFonts.caption2)
                            .foregroundStyle(.white.opacity(0.72))
                    }
                }
                .foregroundStyle(.white)
                .frame(maxWidth: .infinity, minHeight: 58)
                .background(Color(light: 0x161823, dark: 0x161823), in: RoundedRectangle(cornerRadius: 14))
            }
            .buttonStyle(.plain)
            .accessibilityHint("把这条视频交给抖音，由你在抖音里确认发布")

            HStack(spacing: 10) {
                Button { start(.photos) } label: { Text("存到相册") }
                    .buttonStyle(OutlineButtonStyle(tint: Theme.ink, height: 46))
                Button { start(.system) } label: { Text("分享…") }
                    .buttonStyle(OutlineButtonStyle(tint: Theme.ink, height: 46))
            }
            if publishedAt != nil {
                Button("再做一条") { session.showNews() }
                    .font(NewsFonts.subheadline.weight(.semibold))
                    .foregroundStyle(Theme.brand)
                    .padding(.top, 4)
            }
        }
        .disabled(working != nil)
        .sheet(item: $sharing) { CreatorShareSheet(items: $0.items) }
        .sheet(isPresented: $askingDouyinConsent) {
            DouyinShareConsent { start(.douyin) }
        }
        .toast($toast)
        .onAppear {
            publishedAt = Self.publishedDate(jobID: job.id, scope: session.accountScope)
        }
    }

    private enum Target { case douyin, photos, system }

    private func start(_ target: Target) {
        if target == .douyin, DouyinShare.isConfigured, !DouyinShare.hasConsent {
            askingDouyinConsent = true
            return
        }
        Task { await run(target) }
    }

    @MainActor private func run(_ target: Target) async {
        let scope = session.accountScope
        defer { working = nil }
        do {
            working = "正在准备视频…"
            let source = try await localVideo(scope: scope)
            let url = target == .douyin ? try await douyinVideo(from: source) : source
            guard scope == session.accountScope else { return }
            if target == .system {
                sharing = CreatorShareItems(items: [url])
                return
            }
            working = "正在保存到相册…"
            // 同一条成片只存一次相册：重复点「存到相册」或「发到抖音」不会多出副本。
            let version: String
            if url == source {
                version = "\(job.id).\(job.videoBytes)"
            } else {
                version = try await Task.detached(priority: .utility) { try PhotosReceipt.forFile(url).sha256 }.value
            }
            guard scope == session.accountScope else { return }
            let saved = try await albums.saveWorkVideo(url, workID: "creator-\(job.id)", scope: scope,
                                                       version: version, requiresIdentifier: true)
            guard scope == session.accountScope else { return }
            if target == .photos {
                toast = saved.alreadySaved ? "这条视频已经在相册里了" : "已保存到相册"
                return
            }
            if !caption.isEmpty { UIPasteboard.general.string = caption }
            if DouyinShare.isConfigured, let identifier = saved.identifier {
                working = "正在打开抖音…"
                do {
                    try await DouyinShare.shared.open([url], isVideo: true, title: caption, caption: caption,
                                                      savedVideoIdentifier: identifier,
                                                      onPublicationResult: { published in
                                                          guard published, scope == session.accountScope else { return }
                                                          let now = Date()
                                                          UserDefaults.standard.set(now.timeIntervalSince1970, forKey: publishedKey)
                                                          publishedAt = now
                                                      },
                                                      validate: { guard scope == session.accountScope else { throw CancellationError() } },
                                                      onResult: { message in toast = message })
                    return
                } catch {
                    // 发布能力还没批下来、没装抖音或 SDK 打不开时，走手动发布。
                }
            }
            openDouyinManually()
        } catch {
            if !(error is CancellationError) { toast = session.message(for: error) }
        }
    }

    private func douyinVideo(from source: URL) async throws -> URL {
        guard job.videoCoverEmbedded != true else { return source }
        working = "正在读取封面…"
        let request = try session.api.request("GET", "/jobs/\(job.id)/cover", timeout: 15)
        let (cover, response) = try await URLSession.shared.data(for: request)
        guard (response as? HTTPURLResponse)?.statusCode == 200, UIImage(data: cover) != nil else {
            throw APIError.server("封面没有加载成功，请重新选择封面后再分享。")
        }
        working = "正在把封面加到片头…"
        return try await VideoCoverExport.file(for: cover, source: source, overlaySeconds: job.coverOverlaySeconds ?? 0)
    }

    /// 没有直达发布页时：视频已在相册、标题已复制，打开抖音让用户自己点「＋」选这条视频。
    @MainActor private func openDouyinManually() {
        if let douyin = URL(string: "snssdk1128://"), UIApplication.shared.canOpenURL(douyin) {
            UIApplication.shared.open(douyin)
            toast = "视频已存相册、标题已复制。在抖音点「＋」，从相册选这条视频发布。"
        } else {
            toast = "视频已存相册、标题已复制。安装抖音后，从相册选这条视频发布。"
        }
    }

    /// 成片下载到手机（已下载过就直接用）。
    private func localVideo(scope: String) async throws -> URL {
        let target = LocalStorage.videoURL(for: job.id)
        let size = (try? target.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0
        if size > 0 && (job.videoBytes == 0 || size == job.videoBytes) { return target }
        guard job.hasVideo else { throw APIError.server("服务器上的成片已清理，请到相册里找已保存的副本。") }
        let request = try session.api.request("GET", "/jobs/\(job.id)/video", timeout: 600)
        try await Transfer.download(request, to: target, expectedBytes: job.videoBytes, inBackground: true) { fraction in
            Task { @MainActor in working = "正在下载 \(Int(fraction * 100))%" }
        }
        return target
    }
}

/// 成片预览下面的一行信息：片型 · 竖屏 · 今天还能做几条（效果图「0:58 · 竖屏 · 今天还能做 1 条」）。
struct CreatorResultMeta: View {
    let job: Job
    @EnvironmentObject private var session: AppSession
    @State private var quota: CreatorQuota?

    var body: some View {
        Text(parts.joined(separator: " · "))
            .font(NewsFonts.caption)
            .foregroundStyle(Theme.inkMuted)
            .frame(maxWidth: .infinity)
            .task(id: job.id) {
                if let fresh = try? await session.creatorQuota() { quota = fresh }
            }
    }

    private var parts: [String] {
        var items = [job.kindLabel, "竖屏"]
        if let quota {
            items.append(quota.video.left > 0 ? "今天还能做 \(quota.video.left) 条" : "今天的视频已用完")
        }
        return items.filter { !$0.isEmpty }
    }
}

struct CreatorShareItems: Identifiable {
    let id = UUID()
    let items: [Any]
}

struct CreatorShareSheet: UIViewControllerRepresentable {
    let items: [Any]

    func makeUIViewController(context: Context) -> UIActivityViewController {
        UIActivityViewController(activityItems: items, applicationActivities: nil)
    }

    func updateUIViewController(_ controller: UIActivityViewController, context: Context) {}
}

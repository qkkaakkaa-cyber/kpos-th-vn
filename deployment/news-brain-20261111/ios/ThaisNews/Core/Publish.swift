import SwiftUI
import UIKit
import LinkPresentation
import UniformTypeIdentifiers

func titleForSharing(_ title: String, newsroom: Newsroom) -> String {
    var text = title.trimmingCharacters(in: .whitespacesAndNewlines)
    guard newsroom != .malaysia, !text.isEmpty else { return text }
    let tag = "#\(newsroom.brand)"
    while text.hasSuffix(tag) {
        text = String(text.dropLast(tag.count)).trimmingCharacters(in: .whitespacesAndNewlines)
    }
    let words = text.split(whereSeparator: \.isWhitespace).filter { $0 != tag }
    return (words.map(String.init) + [tag]).joined(separator: " ")
}

enum ShareDestination: String, CaseIterable, Identifiable {
    case xiaohongshu = "小红书"
    case channels = "视频号"
    case douyin = "抖音"
    case facebook = "Facebook"
    case wechat = "微信"
    case tiktok = "TikTok"
    case kuaishou = "快手"
    case youtube = "YouTube"

    var id: String { rawValue }
    var addsTags: Bool { self == .xiaohongshu || self == .douyin }
    static var sharingDestinations: [Self] { allCases.filter { $0 != .wechat } }

    private var schemes: [String] {
        switch self {
        case .xiaohongshu: ["xhsdiscover://"]
        case .channels, .wechat: ["weixin://"]
        case .douyin: ["snssdk1128://", "douyin://"]
        case .facebook: ["fb://", "facebook://"]
        case .tiktok: ["tiktok://", "snssdk1233://", "musically://"]
        case .kuaishou: ["kwai://", "ksnebula://"]
        case .youtube: ["https://www.youtube.com/"]
        }
    }

    @MainActor
    func open() async -> Bool {
        for scheme in schemes {
            if let url = URL(string: scheme), await UIApplication.shared.open(url) { return true }
        }
        return false
    }
}

struct ShareDestinationRow: View {
    var video = false
    var directDouyin = false
    var openDouyinManually: (() -> Void)? = nil
    var hidesDouyin = false
    var postizTikTok = false
    var published: Set<ShareDestination> = []
    var registered: Set<ShareDestination> = []
    var shared: Set<ShareDestination> = []
    var awaitingConfirmation: Set<ShareDestination> = []
    var confirmPublication: ((ShareDestination) -> Void)? = nil
    let select: (ShareDestination) -> Void

    var body: some View {
        LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 6), count: 4), spacing: 6) {
            ForEach(ShareDestination.sharingDestinations.filter { (video || $0 != .youtube) && (!hidesDouyin || $0 != .douyin) }) { app in
                let usesPostizTikTok = app == .tiktok && postizTikTok
                let label = !video && app == .douyin ? "抖音图文" : app.rawValue
                let isPublished = published.contains(app)
                let isRegistered = registered.contains(app)
                let isShared = shared.contains(app)
                let isComplete = isPublished || isShared
                let isPending = awaitingConfirmation.contains(app) && !isComplete
                let status = isPublished ? "已发布" : isRegistered ? "已登记" : isShared ? "已分享" : isPending ? "待确认" : nil
                let manualOpen = app == .douyin && DouyinShare.isConfigured ? openDouyinManually : nil
                let canConfirm = !isPublished && confirmPublication != nil
                    && (app == .douyin || isPending || (isShared && app != .facebook))
                let registrationTitle = app == .douyin ? "仅登记抖音已发布" : "确认已发布到\(app.rawValue)"
                Group {
                    if usesPostizTikTok || (app == .douyin && directDouyin) {
                        Button { select(app) } label: {
                            destinationLabel(label, status: status, complete: isComplete)
                        }
                        .accessibilityIdentifier(usesPostizTikTok ? "tiktokPostiz" : "douyinDirectPost")
                        .contextMenu {
                            if let manualOpen {
                                Button("保存素材并打开抖音", action: manualOpen)
                            }
                            if canConfirm {
                                Button(registrationTitle, systemImage: "checkmark.circle") {
                                    confirmPublication?(app)
                                }
                            }
                        }
                    } else if manualOpen != nil || canConfirm {
                        Menu {
                            if canConfirm, isPending {
                                Button(registrationTitle, systemImage: "checkmark.circle") {
                                    confirmPublication?(app)
                                }
                            }
                            Button(app == .douyin && manualOpen != nil ? "抖音投稿" : "分享到\(label)") { select(app) }
                            if let manualOpen { Button("保存素材并打开抖音", action: manualOpen) }
                            if canConfirm, !isPending {
                                Button(registrationTitle, systemImage: "checkmark.circle") {
                                    confirmPublication?(app)
                                }
                            }
                        } label: {
                            destinationLabel(label, status: status, complete: isComplete)
                        }
                    } else {
                        Button { select(app) } label: {
                            destinationLabel(label, status: status, complete: isComplete)
                        }
                    }
                }
                    .font(NewsFonts.caption.weight(.semibold))
                    .lineLimit(1)
                    .minimumScaleFactor(0.8)
                    .buttonStyle(OutlineButtonStyle(tint: isComplete ? Theme.accentInk : isPending ? Theme.cautionInk : Theme.brand,
                                                    height: 44,
                                                    fill: isComplete ? Theme.accentSoft : isPending ? Theme.cautionSoft : Theme.surface))
                    .accessibilityLabel([label, status].compactMap { $0 }.joined(separator: "，"))
            }
        }
    }

    @ViewBuilder private func destinationLabel(_ label: String, status: String?, complete: Bool) -> some View {
        if let status {
            VStack(spacing: 1) {
                Text(label).font(NewsFonts.caption.weight(.semibold))
                Label(status, systemImage: complete ? "checkmark.circle.fill" : "clock")
                    .font(NewsFonts.caption2.weight(.semibold))
            }
        } else {
            Text(label)
        }
    }
}

struct PreparedShare: Identifiable {
    let id = UUID()
    let items: [Any]
    var allowsPhotoSave = true

    init(video: URL, title: String, allowsPhotoSave: Bool = true) {
        items = [VideoShareItem(file: video, title: title)]
        self.allowsPhotoSave = allowsPhotoSave
    }

    init(photos: [UIImage], caption: String) {
        items = photos.isEmpty && !caption.isEmpty ? [caption] : photos
    }
}

final class VideoShareItem: NSObject, UIActivityItemSource {
    private let file: URL
    private let title: String

    init(file: URL, title: String) {
        self.file = file
        self.title = title
    }

    func activityViewControllerPlaceholderItem(_ activityViewController: UIActivityViewController) -> Any {
        file
    }

    func activityViewController(_ activityViewController: UIActivityViewController,
                                itemForActivityType activityType: UIActivity.ActivityType?) -> Any? {
        file
    }

    func activityViewController(_ activityViewController: UIActivityViewController,
                                dataTypeIdentifierForActivityType activityType: UIActivity.ActivityType?) -> String {
        (UTType(filenameExtension: file.pathExtension) ?? .movie).identifier
    }

    func activityViewControllerLinkMetadata(_ activityViewController: UIActivityViewController) -> LPLinkMetadata? {
        guard !title.isEmpty else { return nil }
        let metadata = LPLinkMetadata()
        metadata.title = title
        return metadata
    }
}

struct NativeContentShare: UIViewControllerRepresentable {
    let request: PreparedShare
    var onFinish: ((ShareOutcome) -> Void)? = nil
    func makeUIViewController(context: Context) -> UIActivityViewController {
        let controller = UIActivityViewController(activityItems: request.items, applicationActivities: nil)
        if !request.allowsPhotoSave { controller.excludedActivityTypes = [.saveToCameraRoll] }
        ShareApps.observe(controller, onFinish)
        return controller
    }
    func updateUIViewController(_ controller: UIActivityViewController, context: Context) {}
}

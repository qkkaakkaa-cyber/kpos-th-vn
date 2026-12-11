import AVFoundation
import UIKit

/// The system can confirm handover to the destination, but not publication there.
enum ShareOutcome: Equatable {
    case cancelled
    case handedOver(appName: String)
    case unconfirmed(appName: String)
    case failed(String)

    var message: String {
        switch self {
        case .cancelled:
            return "已取消分享，素材和文案仍可继续使用。"
        case .handedOver(let name):
            return "已交给\(name)，请在接收端查看结果。"
        case .unconfirmed(let name):
            return "\(name)未确认分享结果，请在接收端核对。"
        case .failed(let reason):
            return "没有分享出去：\(reason)"
        }
    }

    func articleMessage(copiedCaption: Bool) -> String {
        if copiedCaption, self == .handedOver(appName: "小红书") {
            return "文案已复制，请在小红书编辑页粘贴。"
        }
        return message
    }
}

enum ShareApps {
    /// 系统分享返回的 activityType → 中文名（按前缀认；认不出就说「所选 App」）
    private static let known: [(String, String)] = [
        ("com.tencent.xin", "微信"),
        ("com.ss.iphone.ugc.aweme", "抖音"),
        ("com.xingin.discover", "小红书"),
        ("com.jiangjia.gif", "快手"),
        ("com.kuaishou", "快手"),
        ("com.zhiliaoapp.musically", "TikTok"),
        // App Store Thailand uses this bundle; the US app uses musically.
        ("com.ss.iphone.ugc.ame", "TikTok"),
        ("com.facebook.facebook", "Facebook"),
        ("com.apple.uikit.activity.savetocameraroll", "相册"),
        ("com.apple.uikit.activity.airdrop", "隔空投送"),
        ("com.apple.uikit.activity.message", "信息"),
        ("com.apple.uikit.activity.mail", "邮件"),
        ("com.apple.uikit.activity.copytopasteboard", "剪贴板"),
        ("com.apple.documentmanageruicore.savetofiles", "文件"),
    ]

    static func name(for activity: UIActivity.ActivityType?) -> String {
        guard let raw = activity?.rawValue.lowercased() else { return "所选 App" }
        return known.first { raw.hasPrefix($0.0) }?.1 ?? "所选 App"
    }

    /// 给 UIActivityViewController 接上结果回调
    static func observe(_ controller: UIActivityViewController, _ onFinish: ((ShareOutcome) -> Void)?) {
        guard let onFinish else { return }
        controller.completionWithItemsHandler = { activity, completed, _, error in
            let outcome: ShareOutcome
            if let error { outcome = .failed(error.localizedDescription) }
            else if completed { outcome = .handedOver(appName: name(for: activity)) }
            else if name(for: activity) == "TikTok" { outcome = .unconfirmed(appName: "TikTok") }
            else { outcome = .cancelled }
            DispatchQueue.main.async { onFinish(outcome) }
        }
    }
}

enum ShareFileProblem: LocalizedError {
    case missing, broken

    var errorDescription: String? {
        switch self {
        case .missing: return "手机上找不到这条视频，正在重新下载，好了再分享。"
        case .broken: return "手机上的视频不完整，正在重新下载，好了再分享。"
        }
    }
}

enum ShareCheck {
    /// 交出去之前确认：文件在、大小和服务器一致、能读出时长。不对就重新下载，绝不把坏文件交给别的 App。
    static func verify(_ url: URL, expectedBytes: Int) async -> ShareFileProblem? {
        let size = (try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0
        guard size > 0 else { return .missing }
        if expectedBytes > 0 && size != expectedBytes { return .broken }
        let asset = AVURLAsset(url: url)
        guard let (playable, duration) = try? await MediaAssetInspection.load(asset, operation: {
            try await asset.load(.isPlayable, .duration)
        }), playable, duration.seconds.isFinite, duration.seconds > 0 else {
            return .broken
        }
        return nil
    }
}

/// A local movie can stall while AVFoundation reads its metadata. Cancel the
/// asset's actual pending loads, so the caller can discard bad cache and retry.
enum MediaAssetInspection {
    static func load<T>(_ asset: AVAsset, seconds: Double = 15,
                        operation: () async throws -> T) async rethrows -> T {
        let deadline = Task<Void, Never> {
            do {
                try await Task.sleep(for: .seconds(seconds))
                asset.cancelLoading()
            } catch { }
        }
        defer { deadline.cancel() }
        return try await withTaskCancellationHandler(operation: operation, onCancel: {
            asset.cancelLoading()
        })
    }
}

import TikTokOpenSDKCore
import TikTokOpenShareSDK
import UIKit

@MainActor
final class TikTokShare {
    enum Result {
        case shared
        case missingAsset
        case incomplete(String)

        var message: String {
            switch self {
            case .shared: return "TikTok 分享已完成"
            case .missingAsset: return "TikTok 找不到相册中的视频，请重试。"
            case .incomplete(let message): return message
            }
        }
    }

    static let shared = TikTokShare()
    private static let redirectURI = "https://thais.com/app-share/tiktok/callback/"
    private var pendingRequest: TikTokShareRequest?

    private static var clientKey: String {
        Bundle.main.object(forInfoDictionaryKey: "TikTokClientKey") as? String ?? ""
    }

    static var isConfigured: Bool {
        !clientKey.isEmpty && !clientKey.hasPrefix("$(")
    }

    static func checkAvailability() throws {
        guard isConfigured else { throw ShareError.configuration }
        guard TikTokUtils.isTikTokInstalled() else { throw ShareError.notInstalled }
    }

    func openVideo(assetID: String, caption: String,
                   onResult: @escaping (Result) -> Void) throws {
        try Self.checkAvailability()
        let request = TikTokShareRequest(localIdentifiers: [assetID],
                                         mediaType: .video,
                                         redirectURI: Self.redirectURI)
        if let previous = pendingRequest { TikTokAPI.remove(requestID: previous.requestID) }
        pendingRequest = request
        let started = request.send { [weak self, weak request] response in
            Task { @MainActor in
                guard let self, let request, self.pendingRequest === request else { return }
                TikTokAPI.remove(requestID: request.requestID)
                self.pendingRequest = nil
                onResult(Self.result(for: response as? TikTokShareResponse))
            }
        }
        guard started else {
            TikTokAPI.remove(requestID: request.requestID)
            pendingRequest = nil
            throw ShareError.couldNotOpen
        }
        if !caption.isEmpty { UIPasteboard.general.string = caption }
    }

    static func handleCallback(_ url: URL) -> Bool {
        guard let request = shared.pendingRequest,
              matchesCallback(url, requestID: request.requestID) else { return false }
        return TikTokURLHandler.handleOpenURL(url)
    }

    private static func matchesCallback(_ url: URL, requestID: String) -> Bool {
        guard let redirect = URL(string: redirectURI),
              url.scheme == redirect.scheme, url.host == redirect.host,
              url.port == redirect.port, url.path == redirect.path,
              let query = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems,
              query.filter({ $0.name == "request_id" }).map(\.value) == [requestID] else { return false }
        return query.contains { item in
            guard let value = item.value.flatMap(Int.init) else { return false }
            return item.name == "share_state" || (value != 0 && ["error_code", "errCode"].contains(item.name))
        }
    }

    private static func result(for response: TikTokShareResponse?) -> Result {
        guard let response else { return .incomplete("未收到 TikTok 的分享结果") }
        if response.errorCode == .cancelled { return .incomplete("已取消 TikTok 分享") }
        switch response.shareState {
        case .saveAsDraft: return .incomplete("已保存到 TikTok 草稿")
        case .cancelled: return .incomplete("已取消 TikTok 分享")
        case .success where response.errorCode == .noError: return .shared
        case .getMediaError: return .missingAsset
        case .userNotLogin: return .incomplete("请先登录 TikTok，再试一次")
        case .noPhotoLibraryPermission: return .incomplete("请在系统设置中允许 TikTok 访问相册")
        case .videoTimeLimitError: return .incomplete("该视频时长超出 TikTok 的分享限制")
        case .videoResolutionError, .videoFormatError: return .incomplete("视频尺寸或格式不符合 TikTok 的要求")
        case .sharePermissionDenied: return .incomplete("TikTok 尚未授权这个账号使用分享功能")
        default: return .incomplete("TikTok 未完成分享，请重试")
        }
    }

    private enum ShareError: LocalizedError {
        case configuration, notInstalled, couldNotOpen

        var errorDescription: String? {
            switch self {
            case .configuration: return "TikTok 分享配置未启用"
            case .notInstalled: return "请先安装 TikTok，再分享作品"
            case .couldNotOpen: return "无法打开 TikTok 编辑页，请重试"
            }
        }
    }
}

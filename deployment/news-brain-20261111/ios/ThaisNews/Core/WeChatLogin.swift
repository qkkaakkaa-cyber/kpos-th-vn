import Foundation
import UIKit

#if canImport(WechatOpenSDK)
import WechatOpenSDK
#endif

/// 米卡快剪普通版的微信登录：拉起微信授权，拿到一次性 code 交给服务器换账号。
/// 需要：
/// - 工程里加入微信 OpenSDK（`WechatOpenSDK`，SPM 或 xcframework）；没加时微信按钮自动隐藏。
/// - Info.plist：`WeChatAppID`（wx 开头）、`WeChatUniversalLink`（https://…/，和微信开放平台登记一致）；
///   URL Types 加一个 scheme = WeChatAppID；LSApplicationQueriesSchemes 加 weixin、weixinULAPI、weixinURLParamsAPI。
/// - Associated Domains 加微信开放平台登记的 Universal Link 域名。
@MainActor
final class WeChatLogin: NSObject {
    static let shared = WeChatLogin()

    enum Failure: LocalizedError {
        case unavailable, cancelled, denied, busy, failed

        var errorDescription: String? {
            switch self {
            case .unavailable: return "请先安装微信，或改用 Apple 登录。"
            case .cancelled: return "已取消微信登录。"
            case .denied: return "微信没有授权登录，请重试。"
            case .busy: return "正在等待微信返回，请稍候。"
            case .failed: return "微信登录没有完成，请重试。"
            }
        }
    }

    private static var appID: String? {
        guard let value = Bundle.main.object(forInfoDictionaryKey: "WeChatAppID") as? String,
              value.hasPrefix("wx"), !value.contains("unconfigured") else { return nil }
        return value
    }

    private static var universalLink: String? {
        guard let value = Bundle.main.object(forInfoDictionaryKey: "WeChatUniversalLink") as? String,
              value.hasPrefix("https://") else { return nil }
        return value
    }

    private var registered = false
    private var pending: CheckedContinuation<String, Error>?
    private var state = ""

    /// 装了微信、接了 SDK、配了 AppID 才显示微信登录按钮。
    static var isAvailable: Bool {
        #if canImport(WechatOpenSDK)
        guard appID != nil, universalLink != nil else { return false }
        shared.register()
        return WXApi.isWXAppInstalled()
        #else
        return false
        #endif
    }

    func register() {
        #if canImport(WechatOpenSDK)
        guard !registered, let appID = Self.appID, let link = Self.universalLink else { return }
        registered = WXApi.registerApp(appID, universalLink: link)
        #endif
    }

    /// 打开微信授权页，用户同意后返回一次性 code（5 分钟内有效，只能用一次）。
    func authorize() async throws -> String {
        #if canImport(WechatOpenSDK)
        register()
        guard registered, WXApi.isWXAppInstalled() else { throw Failure.unavailable }
        guard pending == nil else { throw Failure.busy }
        state = UUID().uuidString
        let request = SendAuthReq()
        request.scope = "snsapi_userinfo"
        request.state = state
        return try await withCheckedThrowingContinuation { continuation in
            pending = continuation
            WXApi.send(request) { [weak self] sent in
                Task { @MainActor in
                    guard !sent, let self, let waiting = self.pending else { return }
                    self.pending = nil
                    waiting.resume(throwing: Failure.failed)
                }
            }
        }
        #else
        throw Failure.unavailable
        #endif
    }

    /// 微信通过 URL scheme 回到 App。返回 true 表示已处理。
    @discardableResult
    static func handle(_ url: URL) -> Bool {
        #if canImport(WechatOpenSDK)
        return WXApi.handleOpen(url, delegate: shared)
        #else
        return false
        #endif
    }

    /// 微信通过 Universal Link 回到 App。返回 true 表示已处理。
    @discardableResult
    static func handle(_ activity: NSUserActivity) -> Bool {
        #if canImport(WechatOpenSDK)
        return WXApi.handleOpenUniversalLink(activity, delegate: shared)
        #else
        return false
        #endif
    }

    #if canImport(WechatOpenSDK)
    fileprivate func finish(_ response: SendAuthResp) {
        guard let waiting = pending else { return }
        pending = nil
        switch response.errCode {
        case 0:
            if response.state == state, let code = response.code, !code.isEmpty {
                waiting.resume(returning: code)
            } else {
                waiting.resume(throwing: Failure.failed)
            }
        case -2: waiting.resume(throwing: Failure.cancelled)   // WXErrCodeUserCancel
        case -4: waiting.resume(throwing: Failure.denied)      // WXErrCodeAuthDeny
        default: waiting.resume(throwing: Failure.failed)
        }
    }
    #endif

    /// 用户在微信里没操作就切回 App 时，结束等待，按钮恢复可点。
    func appBecameActive() {
        guard let waiting = pending else { return }
        Task { @MainActor in
            try? await Task.sleep(for: .seconds(2))
            guard self.pending != nil else { return }
            self.pending = nil
            waiting.resume(throwing: Failure.cancelled)
        }
    }
}

#if canImport(WechatOpenSDK)
extension WeChatLogin: WXApiDelegate {
    nonisolated func onReq(_ req: BaseReq) {}

    nonisolated func onResp(_ resp: BaseResp) {
        guard let auth = resp as? SendAuthResp else { return }
        Task { @MainActor in WeChatLogin.shared.finish(auth) }
    }
}
#endif

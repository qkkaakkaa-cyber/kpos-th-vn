import AuthenticationServices
import CryptoKit
import Foundation

/// 米卡快剪普通版的 Apple 登录辅助（苹果审核会查的三件事）：
/// 1. 每次登录带一次性 nonce：SHA256 后交给 Apple 写进 identityToken，原文交给服务器核对，防止令牌被重放。
/// 2. 把 authorizationCode 交给服务器：服务器用它向 Apple 换 refresh_token 存起来，用户注销账号时调
///    `https://appleid.apple.com/auth/revoke` 撤销授权（App Store 审核指南 5.1.1(v)）。
/// 3. 记住 Apple 用户 ID：用户在「设置 → Apple ID → 使用 Apple 登录」里停用米卡快剪后，App 回到前台时自动退出登录。
enum AppleLogin {
    private static let userKey = "creator.apple.user"

    static func makeNonce(length: Int = 32) -> String {
        let charset = Array("0123456789ABCDEFGHIJKLMNOPQRSTUVXYZabcdefghijklmnopqrstuvwxyz-._")
        var bytes = [UInt8](repeating: 0, count: length)
        guard SecRandomCopyBytes(kSecRandomDefault, length, &bytes) == errSecSuccess else {
            return UUID().uuidString + UUID().uuidString
        }
        return String(bytes.map { charset[Int($0) % charset.count] })
    }

    static func sha256(_ text: String) -> String {
        SHA256.hash(data: Data(text.utf8)).map { String(format: "%02x", $0) }.joined()
    }

    /// 登录成功后记下 Apple 用户 ID；退出登录、注销时清掉。
    static func remember(_ user: String?) {
        if let user, !user.isEmpty {
            UserDefaults.standard.set(user, forKey: userKey)
        } else {
            UserDefaults.standard.removeObject(forKey: userKey)
        }
    }

    /// 用 Apple 登录、且用户已在系统设置里停用米卡快剪（或 Apple 账号已换）时返回 true。
    static func isRevoked() async -> Bool {
        guard let user = UserDefaults.standard.string(forKey: userKey) else { return false }
        guard let state = try? await ASAuthorizationAppleIDProvider().credentialState(forUserID: user) else { return false }
        return state == .revoked || state == .notFound
    }

    /// 给用户看的错误说明；用户自己点了取消时返回 nil，不提示。
    static func message(for error: Error) -> String? {
        guard let code = (error as? ASAuthorizationError)?.code else { return "Apple 登录没有完成，请重试。" }
        switch code {
        case .canceled: return nil
        case .unknown: return "Apple 登录没有完成。请确认手机已在「设置」里登录 Apple 账号，然后重试。"
        default: return "Apple 登录没有完成，请重试。"
        }
    }
}

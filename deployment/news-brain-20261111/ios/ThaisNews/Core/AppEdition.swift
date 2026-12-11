import Foundation

/// 同一套代码打两个 App（用户 2026-12-02 17:13 定：分两个 App，泰国中文社不变）：
/// - 泰国中文社：Bundle ID `com.thaichinese.newsvideo`，员工工号登录，和以前一样。
/// - 米卡快剪：Bundle ID `app.mika.videoassistant`，普通用户微信 / Apple 登录（role = creator），按角色隐藏员工内容。
/// 在 Xcode 里复制 ThaisNews target 得到米卡快剪 target，只改 Bundle ID、显示名、图标和各平台 key，代码不用分叉。
enum AppEdition {
    static let isMika: Bool = Bundle.main.bundleIdentifier?.hasPrefix("app.mika.") == true
    static var displayName: String { isMika ? "米卡快剪" : "泰国中文社" }

    /// 出错提示：员工看到「请联系管理员」；米卡快剪的普通用户没有管理员可找，只提示稍后再试。
    static func staffOrPublic(_ staff: String, _ everyone: String = "服务暂时不可用，请稍后再试。") -> String {
        isMika ? everyone : staff
    }
}

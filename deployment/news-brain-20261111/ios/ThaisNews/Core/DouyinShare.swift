import OSLog
import SwiftUI
import UIKit

#if canImport(DouyinOpenSDK) && !targetEnvironment(simulator)
import DouyinOpenSDK
#endif

@MainActor
final class DouyinShare {
    static let shared = DouyinShare()
    private static let log = Logger(subsystem: "com.thaichinese.newsvideo", category: "douyin-sharing")
    static let consentKey = "douyin-sharing-consent-v1"
    static var hasConsent: Bool { UserDefaults.standard.bool(forKey: consentKey) }
    private var preparing = false

    #if canImport(DouyinOpenSDK) && !targetEnvironment(simulator)
    private var initialized = false
    private var request: DouyinOpenSDKShareRequest?
    #endif

    private static var clientKey: String? {
        guard let key = Bundle.main.object(forInfoDictionaryKey: "DouyinAppID") as? String,
              !key.isEmpty, !key.hasPrefix("$(") else { return nil }
        return key
    }

    static var isConfigured: Bool {
        #if canImport(DouyinOpenSDK) && !targetEnvironment(simulator)
        return clientKey != nil
        #else
        return false
        #endif
    }

    func open(_ files: [URL], isVideo: Bool, title: String, caption: String,
              savedVideoIdentifier: String? = nil,
              onPublicationResult: ((Bool) -> Void)? = nil,
              onStarted: (() -> Void)? = nil,
              validate: () throws -> Void, onResult: @escaping (String) -> Void) async throws {
        #if canImport(DouyinOpenSDK) && !targetEnvironment(simulator)
        guard let key = Self.clientKey, Self.hasConsent else { throw ShareError.unavailable }
        guard UIApplication.shared.canOpenURL(URL(string: "snssdk1128://")!) else { throw ShareError.notInstalled }
        guard !preparing else { throw ShareError.busy }
        preparing = true
        defer { preparing = false }

        try validate()
        let identifiers: [String]
        if isVideo {
            guard let savedVideoIdentifier else { throw ShareError.unavailable }
            identifiers = [savedVideoIdentifier]
        } else {
            identifiers = try await PhotoSaver.saveShareAssets(files, as: .photo)
        }
        try Task.checkCancellation()
        try validate()

        let sdk = DouyinOpenSDKApplicationDelegate.sharedInstance()
        if !initialized {
            sdk.openAutoTracker = false
            sdk.application(UIApplication.shared, didFinishLaunchingWithOptions: nil)
            sdk.openAutoTracker = false
            guard sdk.registerAppId(key) else { throw ShareError.unavailable }
            initialized = true
        }

        let share = DouyinOpenSDKShareRequest()
        share.localIdentifiers = identifiers
        share.mediaType = isVideo ? .video : .image
        share.landedPageType = .publish
        share.publishStory = false
        let shareTitle = DouyinOpenSDKShareTitle()
        shareTitle.text = String(caption.prefix(500))
        if !isVideo && !title.isEmpty { shareTitle.shortTitle = String(title.prefix(20)) }
        share.title = shareTitle
        request = share
        let started = share.send { [weak self, weak share] response in
            Task { @MainActor in
                guard let self, let share, self.request === share else { return }
                self.request = nil
                let state = Int(response.shareState.rawValue)
                let error = Int(response.errCode.rawValue)
                Self.log.info("Douyin callback: shareState=\(state, privacy: .public), error=\(error, privacy: .public)")
                onResult(Self.message(state: state, error: error, succeeded: response.isSucceed))
                onPublicationResult?(response.isSucceed && state == 20000)
            }
        }
        guard started else {
            request = nil
            throw ShareError.couldNotOpen
        }
        onStarted?()
        let fullText = isVideo || title.isEmpty ? caption : "\(title)\n\n\(caption)"
        if !fullText.isEmpty { UIPasteboard.general.string = fullText }
        #else
        throw ShareError.unavailable
        #endif
    }

    static func handleCallback(_ url: URL) {
        #if canImport(DouyinOpenSDK) && !targetEnvironment(simulator)
        guard shared.initialized, shared.request != nil,
              let key = clientKey, url.scheme?.lowercased() == key.lowercased() else { return }
        _ = DouyinOpenSDKApplicationDelegate.sharedInstance()
            .application(UIApplication.shared, open: url, sourceApplication: nil, annotation: nil)
        #endif
    }

    static func sensitiveText(_ text: String) -> Bool {
        let pattern = #"(?:中国|中國|中华人民共和国|中華人民共和國)\s*(?:的\s*)?(?:政府|官方|官员|官員|外交部|国防部|國防部|国务院|國務院|公安部|主席|总理|總理|大使|使馆|使館|领事|領事)|(?:中国|中國)[驻駐][^，。\s]{0,12}(?:大使|使馆|使館|领事|領事)|中方(?:政府|官员|官員|外交部|大使|发言人|發言人)|中共中央|中共(?:总书记|總書記)|习近平|習近平|血腥(?:画面|畫面|场面|場面)|血肉模糊|肢体残骸|肢體殘骸|遗体特写|遺體特寫|\b(?:Xi Jinping|Tập Cận Bình|(?:Chinese|China(?:['’]s)?|PRC)\s+(?:government|authorities|officials?|president|premier|ambassador|embassy|consulate|foreign ministry)|(?:Chính phủ|Chủ tịch|Thủ tướng|Quan chức|Đại sứ|Bộ Ngoại giao)\s+Trung Quốc)\b"#
        return text.precomposedStringWithCompatibilityMapping.range(of: pattern, options: [.regularExpression, .caseInsensitive]) != nil
    }

    private static func message(state: Int, error: Int, succeeded: Bool) -> String {
        if succeeded && state == 20000 { return "抖音已确认本次投稿（20000）" }
        if state == 20013 || error == -2 { return "抖音返回已取消（状态 \(state)，错误 \(error)）" }

        let reason: String
        switch state {
        case 20002, 21002: reason = "抖音无法读取本次投稿参数。"
        case 20003: reason = "抖音拒绝了应用的投稿权限，可选「保存素材并打开抖音」。"
        case 20004: reason = "请先登录抖音，再试一次。"
        case 20005: reason = "请在 iPhone 设置中允许抖音访问本次分享的相册素材。"
        case 20006: reason = "抖音网络连接失败。"
        case 20007: reason = "视频时长不符合抖音要求。"
        case 20008: reason = "配图尺寸不符合抖音要求。"
        case 20011, 20012: reason = "视频尺寸或格式不符合抖音要求。"
        case 20014: reason = "抖音里有未完成的作品，请先处理那条作品。"
        case 20015: reason = "本次未发布，请在抖音查看草稿或账号状态。"
        case 20016: reason = "抖音未能发布本次投稿。"
        case 20017: reason = "抖音登录账号不匹配，请在抖音切换到投稿账号。"
        case 21001, 21003: reason = "抖音暂时读不到相册里的素材。"
        default:
            reason = error == -4 ? "抖音拒绝了应用的投稿权限。" : "抖音未完成投稿。"
        }
        return "\(reason)（抖音状态 \(state)，错误 \(error)）"
    }

    private enum ShareError: LocalizedError {
        case unavailable, notInstalled, busy, couldNotOpen

        var errorDescription: String? {
            switch self {
            case .unavailable: return "抖音投稿尚未启用"
            case .notInstalled: return "请先安装抖音，再分享作品"
            case .busy: return "正在准备另一份抖音作品"
            case .couldNotOpen: return "无法打开抖音发布页，请重试"
            }
        }
    }
}

@MainActor
final class DouyinArticleReview: ObservableObject {
    struct Snapshot: Equatable {
        let scope: String
        let title: String
        let caption: String
        let pictures: [String]
    }

    @Published var showingPrompt = false
    private(set) var candidate: Snapshot?
    private var approved: Snapshot?

    func canSubmit(_ snapshot: Snapshot, session: AppSession, toast: inout String?) -> Bool {
        guard session.newsroom == .thailand || session.newsroom == .vietnam,
              DouyinShare.sensitiveText(snapshot.caption), approved != snapshot else { return true }
        guard session.user?.role == "admin" else {
            toast = "这条图文需要管理员人工审核后才能投稿到抖音。"
            return false
        }
        candidate = snapshot
        showingPrompt = true
        return false
    }

    func approve(_ snapshot: Snapshot, current: Snapshot, session: AppSession) -> String {
        guard session.user?.role == "admin", session.isLoggedIn, current == snapshot else {
            return "文案或配图已更新，请重新核对。"
        }
        approved = snapshot
        return "本次审核已通过，可以继续抖音投稿。"
    }
}

struct DouyinArticleReviewPrompt: ViewModifier {
    @ObservedObject var review: DouyinArticleReview
    @EnvironmentObject private var session: AppSession
    @Binding var toast: String?
    let current: () -> DouyinArticleReview.Snapshot

    func body(content: Content) -> some View {
        content.alert("抖音图文人工审核", isPresented: $review.showingPrompt, presenting: review.candidate) { snapshot in
            Button("审核通过") {
                toast = review.approve(snapshot, current: current(), session: session)
            }
            Button("取消", role: .cancel) {}
        } message: { _ in
            Text("文案涉及需人工审核的内容。请先核对文案和所选配图。")
        }
    }
}

struct DouyinShareConsent: View {
    @Environment(\.dismiss) private var dismiss
    let onConfirm: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("首次使用抖音投稿").font(NewsFonts.headline)
            Text("同意后，App 会通过抖音 SDK 将你选择的成片或图片交给抖音。抖音 SDK 会处理本次投稿的素材和分享记录。")
                .font(NewsFonts.body)
            Link("抖音开放平台 SDK 隐私政策",
                 destination: URL(string: "https://developer.open-douyin.com/docs/resource/zh-CN/dop/operation-standard/service-protocol/douyin-sdk-privacy-policy")!)
            Button("同意并继续") {
                UserDefaults.standard.set(true, forKey: DouyinShare.consentKey)
                dismiss()
                onConfirm()
            }.buttonStyle(PrimaryButtonStyle())
            Button("取消", role: .cancel) { dismiss() }
        }
        .padding(24)
        .presentationDetents([.medium, .large])
    }
}

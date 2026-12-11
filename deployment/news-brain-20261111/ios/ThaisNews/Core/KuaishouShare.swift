import Foundation
#if canImport(KwaiSDK) && !targetEnvironment(simulator)
import KwaiSDK
#endif

@MainActor
enum KuaishouShare {
    #if canImport(KwaiSDK) && !targetEnvironment(simulator)
    private static let appID = Bundle.main.object(forInfoDictionaryKey: "KuaishouAppID") as? String ?? ""
    private static let callback = (Bundle.main.object(forInfoDictionaryKey: "KuaishouUniversalLink") as? String)
        .flatMap { URL(string: $0) }

    private static let registered: Bool = {
        guard appID.range(of: "^ks[0-9]+$", options: .regularExpression) != nil,
              let callback, callback.scheme == "https", callback.host != nil,
              callback.query == nil, callback.fragment == nil,
              callback.absoluteString.hasSuffix("/") else { return false }
        return KSApi.registerApp(appID, universalLink: callback.absoluteString, delegate: nil)
    }()
    #endif

    static func register() {
        #if canImport(KwaiSDK) && !targetEnvironment(simulator)
        _ = registered
        #endif
    }

    static var canOpenVideo: Bool {
        #if canImport(KwaiSDK) && !targetEnvironment(simulator)
        return registered && KSApi.isAppInstalled(for: .kwai)
            && (KSApi.isKSAppSupportMediaApiV2() || KSApi.isKSAppSupportMediaApi())
        #else
        return false
        #endif
    }

    static func openVideo(assetID: String) async -> Bool {
        #if canImport(KwaiSDK) && !targetEnvironment(simulator)
        guard !Task.isCancelled, !assetID.isEmpty, canOpenVideo else { return false }
        let media = KSShareMediaObject()
        media.multipartAssets = [KSShareMediaAsset(forPhotoLibrary: assetID, isImage: false)]
        media.disableFallback = false
        let request = KSShareMediaRequest()
        request.mediaObject = media
        request.mediaFeature = KSApi.isKSAppSupportMediaApiV2() ? .videoPublish : .preprocess
        return await withCheckedContinuation { continuation in
            KSApi.send(request) { accepted in continuation.resume(returning: accepted) }
        }
        #else
        return false
        #endif
    }

    static func handleCallback(_ url: URL) -> Bool {
        #if canImport(KwaiSDK) && !targetEnvironment(simulator)
        guard registered else { return false }
        if url.scheme?.lowercased() == appID.lowercased() { return KSApi.handleOpen(url) }
        if let callback, url.absoluteString.hasPrefix(callback.absoluteString) {
            return KSApi.handleOpenUniversalLinkURL(url)
        }
        #endif
        return false
    }
}

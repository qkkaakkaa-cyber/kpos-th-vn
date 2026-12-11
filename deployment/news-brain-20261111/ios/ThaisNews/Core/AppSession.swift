import Foundation
import Combine
import CryptoKit
import SwiftUI
import UIKit

/// Login state, server address and the cached generation options.
@MainActor
final class AppSession: ObservableObject {
    static let defaultServer = API.sharedServer

    @Published private(set) var token: String?
    @Published private(set) var user: User?
    @Published var showSessionReplaced = false
    @Published private(set) var options: Options?
    @Published var serverAddress: String {
        didSet {
            UserDefaults.standard.set(serverAddress, forKey: "serverAddress")
            if oldValue != serverAddress {
                resetUpload()
                discardSubtitleReview(preserveRecovery: true)
                loadHistory()
                loadNewsFeedCache()
                options = nil
                restoreOptions()
                lastSubmittedJob = nil
                jobToOpen = nil
            }
        }
    }

    @Published var selectedTab = "news" {
        didSet { if token != nil, user != nil { WorkspaceOptionsCache.saveTab(selectedTab, scope: workspaceCacheScope) } }
    }
    /// 从别处（比如下载素材）送到手工模式的素材。手工模式接走以后清空。
    @Published var uploadHandoff: UploadHandoff?
    /// 上传页最近一次提交时填的东西；上传没成时，编辑可以带着它回上传页改了再传。
    var lastUploadForm: UploadFormSnapshot?
    /// 要交还给上传页的那一份。上传页接走以后清空。
    @Published var uploadFormReturn: UploadFormSnapshot?
    @Published private(set) var subtitleReview: SubtitleReviewSession?
    private var subtitleReviewScope = ""
    private func restorePendingSubtitles() {
        guard token != nil, user != nil, subtitleReview == nil,
              let saved = SubtitleEditStore.pending(scope: accountScope) else { return }
        subtitleReview = saved
        subtitleReviewScope = accountScope
        selectedTab = "upload"
    }
    /// iPad 侧栏点了「新闻大脑」或某个工具：首页据此打开对应页面。值是 "brain" 或工具的名字。
    @Published var sidebarRequest: String?
    /// 「工具」菜单选中的工具；放在这里，导航栏被隐藏的页面也能从页头打开。
    @Published var homeNavigationID = UUID()
    @Published var jobsNavigationID = UUID()
    @Published private(set) var worksNavigationID = UUID()
    @Published private(set) var worksRevision = 0
    private let workWithdrawals = PassthroughSubject<String, Never>()
    var withdrawnWorks: AnyPublisher<String, Never> { workWithdrawals.eraseToAnyPublisher() }
    @Published private(set) var cachedJobs: [Job] = []
    @Published private(set) var newsFeeds: FeedsResponse?
    @Published private(set) var newsFeedError: String?
    private var newsFeedTask: Task<Void, Never>?
    private var newsFeedRequestID: UUID?
    private var newsFeedLoadedAt: Date?
    @Published private(set) var jobsRevision = 0
    @Published private(set) var lastSubmittedJob: Job?
    private(set) var completedWorkUpload: String?
    private var keepQueuedWorkFile = false
    private(set) var jobToOpen: Job?
    let albums = AlbumDelivery()
    let tuwen = TuwenRecords()
    let downloads = DownloadRecords()
    let oneClick = OneClickRecords()
    @Published private(set) var historyLoaded = false
    @Published private(set) var historyError: String?
    @Published private(set) var editorRecords: [EditorRecord] = []
    @Published private(set) var uploadProgress: UploadProgress?
    @Published private(set) var workSimilarityPrompt: WorkSimilarityPrompt?
    private var workSimilarityWaiter: (promptID: UUID, uploadID: UUID, continuation: CheckedContinuation<Bool, Never>)?
    private var uploadTask: Task<Void, Never>?
    private var uploadPreparationID: String?
    private var activeUploadTicket: UUID?
    private var currentFileTask: Task<UploadResponse, Error>?
    private var pauseWaiter: CheckedContinuation<Void, Never>?
    private var pauseRequested = false
    private var uploadRetry: (() -> Void)?
    private var uploadFiles: [URL] = []
    private var historyRequestID: UUID?
    private var unconfirmedSubmissions = Set<String>()
    var accountScope: String { serverAddress + "|" + (user?.employeeId ?? "") }
    var newsroom: Newsroom { user?.newsroom ?? .thailand }
    private var workspaceCacheScope: String { accountScope + "|" + newsroom.rawValue }
    var worksBoardEnabled: Bool {
        !isCreator && WorkspaceOptionsCache.worksEnabled(known: options?.worksBoard,
                                                         newsroom: newsroom, upload: supports(.upload))
    }
    var militaryUpdatesEnabled: Bool {
        newsroom == .thailand && worksBoardEnabled && options?.militaryUpdates == true
    }
    private func restoreOptions() {
        guard token != nil, user != nil else { return }
        options = WorkspaceOptionsCache.load(Options.self, scope: workspaceCacheScope, decoder: API.decoder)
        if let options { tuwen.setConsent(options.processing.map(hasProcessingConsent) ?? false) }
    }
    var brand: String { newsroom.brand }
    /// 米卡快剪普通版不提供新闻和新闻大脑（定位是创作工具，见项目文档 v0.5）。
    var eventsEnabled: Bool { !isCreator && options?.newsBrain == true && (newsroom == .thailand || newsroom == .vietnam) }
    var eventDiscoveryEnabled: Bool {
        eventsEnabled && (newsroom == .thailand || options?.newsBrainEditor == true)
    }
    var toolsAvailable: Bool {
        options?.editorTools == true || options?.downloadTools == true || eventDiscoveryEnabled
    }

    /// 同一台服务器只有一种写法：去掉首尾空白和末尾的 /，协议和域名转小写。
    /// 草稿、图文记录、历史缓存都按「服务器 + 工号」存，写法不同会被当成两台服务器。
    static func normalizedServer(_ raw: String) -> String {
        var value = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        while value.hasSuffix("/") { value.removeLast() }
        if !value.lowercased().hasPrefix("http") { value = "https://" + value }
        guard var parts = URLComponents(string: value) else { return value }
        parts.scheme = parts.scheme?.lowercased()
        parts.host = parts.host?.lowercased()
        return parts.string ?? value
    }
    var isDefaultServer: Bool {
        let server = Self.normalizedServer(serverAddress)
        return API.isSharedServer(server) || server == API.thailandServer
    }

    static func routedServer(_ address: String, for newsroom: Newsroom?) -> String {
        API.routedServer(normalizedServer(address), for: newsroom)
    }
    var isTrialServer: Bool {
        let parts = URLComponents(string: Self.normalizedServer(serverAddress))
        return parts?.scheme == "https" && parts?.host == "thais.com" && parts?.path == "/kpos-trial"
    }
    /// 给编辑看的服务器名，不显示网址。
    var serverLabel: String {
        if isDefaultServer { return "正式" }
        if isTrialServer { return "泰国试用" }
        return URLComponents(string: Self.normalizedServer(serverAddress))?.host ?? serverAddress
    }
    func supports(_ feature: WorkspaceFeature) -> Bool {
        (user?.features ?? newsroom.fallbackFeatures).contains(feature)
    }

    private var historyURL: URL? {
        guard user != nil else { return nil }
        let digest = SHA256.hash(data: Data(accountScope.utf8)).map { String(format: "%02x", $0) }.joined()
        guard let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first else { return nil }
        let folder = base.appendingPathComponent("JobHistory", isDirectory: true)
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        return folder.appendingPathComponent(digest + ".json")
    }

    private var newsFeedCacheURL: URL? {
        guard isLoggedIn, user != nil,
              let base = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first else { return nil }
        let scope = accountScope + "|" + newsroom.rawValue
        let digest = SHA256.hash(data: Data(scope.utf8)).map { String(format: "%02x", $0) }.joined()
        return base.appendingPathComponent("news-feed-" + digest + ".json")
    }

    private func loadNewsFeedCache() {
        newsFeedTask?.cancel()
        newsFeedTask = nil
        newsFeedRequestID = nil
        newsFeedLoadedAt = nil
        newsFeedError = nil
        newsFeeds = newsFeedCacheURL.flatMap { try? Data(contentsOf: $0) }
            .flatMap { try? JSONDecoder().decode(FeedsResponse.self, from: $0) }
    }

    func loadNewsFeeds(refresh: Bool = false) async {
        guard isLoggedIn, user != nil else { return }
        if !refresh {
            if let newsFeedLoadedAt, Date.now.timeIntervalSince(newsFeedLoadedAt) < 300 { return }
            if let newsFeedTask {
                await newsFeedTask.value
                return
            }
        }
        newsFeedTask?.cancel()
        let requestID = UUID()
        newsFeedRequestID = requestID
        newsFeedError = nil
        let task = Task {
            defer {
                if newsFeedRequestID == requestID { newsFeedTask = nil }
            }
            do {
                let query = refresh ? [URLQueryItem(name: "refresh", value: "1")] : []
                let feeds: FeedsResponse = try await api.get("/feeds", query: query, timeout: 12,
                                                             retryOnConnectionFailure: !refresh)
                guard newsFeedRequestID == requestID, !Task.isCancelled else { return }
                newsFeeds = feeds
                newsFeedLoadedAt = .now
                if let url = newsFeedCacheURL, let data = try? JSONEncoder().encode(feeds) {
                    try? data.write(to: url, options: .atomic)
                }
            } catch {
                guard newsFeedRequestID == requestID, !Task.isCancelled else { return }
                if refresh || newsFeeds == nil || (error as? APIError)?.isUnauthorized == true {
                    newsFeedError = message(for: error)
                }
            }
        }
        newsFeedTask = task
        await task.value
    }

    private func loadHistory() {
        historyRequestID = nil
        editorRecords = token == nil ? [] : (UserDefaults.standard.data(forKey: editorHistoryKey)
            .flatMap { try? JSONDecoder().decode([EditorRecord].self, from: $0) } ?? [])

        cachedJobs = historyURL.flatMap { try? Data(contentsOf: $0) }
            .flatMap { try? JSONDecoder().decode([Job].self, from: $0) } ?? []
        unconfirmedSubmissions = []
        historyLoaded = !cachedJobs.isEmpty
        historyError = nil
    }

    private var editorHistoryKey: String {
        let hash = SHA256.hash(data: Data(accountScope.utf8)).map { String(format: "%02x", $0) }.joined()
        return "editorHistory." + hash
    }

    func saveEditorRecord(_ record: EditorRecord) {
        editorRecords.removeAll { $0.id == record.id }
        editorRecords.insert(record, at: 0)
        editorRecords = Array(editorRecords.prefix(50))
        persistEditorHistory()
    }

    func finishEditorRecord(_ id: String, result: ToolResult?, error: String?, sourceDraft: SourceDraft? = nil) {
        guard let index = editorRecords.firstIndex(where: { $0.id == id }) else { return }
        editorRecords[index].result = result
        editorRecords[index].error = error
        editorRecords[index].sourceDraft = sourceDraft
        persistEditorHistory()
    }

    private func persistEditorHistory() {
        // In-flight requests cannot be restored when the app is relaunched.
        let finished = editorRecords.filter { $0.isComplete || $0.error != nil }
        if let data = try? JSONEncoder().encode(finished) {
            UserDefaults.standard.set(data, forKey: editorHistoryKey)
        }
    }

    private func saveHistory() {
        if let url = historyURL, let data = try? JSONEncoder().encode(cachedJobs) {
            try? data.write(to: url, options: .atomic)
            try? FileManager.default.setAttributes([.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication], ofItemAtPath: url.path)
        }
    }

    func rememberJob(_ job: Job) {
        cachedJobs.removeAll { $0.id == job.id }
        cachedJobs.append(job)
        cachedJobs.sort { $0.createdAt > $1.createdAt }
        cachedJobs = Array(cachedJobs.prefix(100))
        saveHistory()
    }

    func acceptHistory(_ jobs: [Job]) {
        let received = Set(jobs.map(\.id))
        unconfirmedSubmissions.subtract(received)
        let pending = cachedJobs.filter { unconfirmedSubmissions.contains($0.id) }
        cachedJobs = (jobs + pending).sorted { $0.createdAt > $1.createdAt }
        saveHistory()
    }

    func showNews() {
        homeNavigationID = UUID()
        selectedTab = "news"
    }

    func showHistory(opening job: Job? = nil) {
        jobToOpen = job
        jobsNavigationID = UUID()
        selectedTab = "jobs"
    }

    func showWorks() {
        worksNavigationID = UUID()
        selectedTab = "works"
    }

    func workPushed(_ job: Job) {
        rememberJob(job)
        worksRevision += 1
    }

    func workWithdrawn(_ id: String, scope: String, newsroom: Newsroom) {
        WorksPageCache.removeWithdrawn(id, account: scope, newsroom: newsroom.rawValue)
        guard scope == accountScope else { return }
        workWithdrawals.send(id)
        worksRevision += 1
    }

    func submitted(_ job: Job, openProgress: Bool = false) {
        unconfirmedSubmissions.insert(job.id)
        rememberJob(job)
        lastSubmittedJob = job
        jobsRevision += 1
        homeNavigationID = UUID()
        showHistory(opening: openProgress ? job : nil)
    }

    var isLoggedIn: Bool { token != nil }
    /// 普通版账号（手机号 / Apple 注册）。员工专用的入口按这个隐藏。
    var isCreator: Bool { user?.isCreator == true }
    var api: API {
        API(server: Self.routedServer(serverAddress, for: user?.newsroom), token: token)
    }

    init() {
        serverAddress = UserDefaults.standard.string(forKey: "serverAddress") ?? AppSession.defaultServer
        token = Keychain.load()
        if let data = UserDefaults.standard.data(forKey: "user") {
            user = try? JSONDecoder().decode(User.self, from: data)
        }
        loadHistory()
        loadNewsFeedCache()
        restoreOptions()
        selectedTab = WorkspaceOptionsCache.lastTab(scope: workspaceCacheScope) ?? "news"
        restorePendingSubtitles()
        tuwen.onUnauthorized = { [weak self] in self?.signOutLocally() }
    }

    func login(employeeID: String) async throws {
        let expected = Newsroom(employeeCode: employeeID)
        let client = API(server: Self.routedServer(serverAddress, for: expected), token: nil)
        let response: LoginResponse = try await client.post("/login", LoginBody(employeeId: employeeID))
        if let expected, expected != response.user.newsroom {
            throw APIError.server("工号和服务器返回的工作区不一致，请联系管理员。")
        }
        finish(response)
    }

    func adminLogin(username: String, password: String) async throws {
        let client = API(server: Self.routedServer(serverAddress, for: .thailand), token: nil)
        let response: LoginResponse = try await client.post(
            "/login", LoginBody(username: username, password: password))
        finish(response)
    }

    /// 工号、管理员、米卡快剪普通版（CreatorAccess.swift）登录都走这里。
    func finish(_ response: LoginResponse) {
        let sameWorkspace = user?.employeeId == response.user.employeeId && newsroom == response.user.newsroom
        showSessionReplaced = false
        Keychain.save(response.token)
        options = nil
        token = response.token
        setUser(response.user)
        if sameWorkspace { loadNewsFeedCache() }
    }

    private func setUser(_ value: User?) {
        CreatorWording.active = value?.isCreator == true
        let changed = user?.employeeId != value?.employeeId
        let previousNewsroom = newsroom
        user = value
        if changed {
            resetUpload()
            discardSubtitleReview(preserveRecovery: true)
            loadHistory()
            lastSubmittedJob = nil
            jobToOpen = nil
        }
        if changed || previousNewsroom != newsroom {
            options = nil
            restoreOptions()
            selectedTab = WorkspaceOptionsCache.lastTab(scope: workspaceCacheScope) ?? "news"
            restorePendingSubtitles()
            loadNewsFeedCache()
        } else if options == nil { restoreOptions() }
        if let value, let data = try? JSONEncoder().encode(value) {
            UserDefaults.standard.set(data, forKey: "user")
        } else {
            UserDefaults.standard.removeObject(forKey: "user")
        }
    }

    /// Check the current login without clearing a newer login when an older request finishes.
    func validate() async {
        guard let currentToken = token else { return }
        let currentServer = serverAddress
        do {
            let me: MeResponse = try await api.get("/me")
            guard currentToken == token, currentServer == serverAddress else { return }
            setUser(me.user)
        } catch let error as APIError where error.isUnauthorized {
            guard !Task.isCancelled, currentToken == token, currentServer == serverAddress else { return }
            signOutLocally()
            if case .sessionReplaced = error { showSessionReplaced = true }
        } catch {
            // Offline: keep the saved login.
        }
    }

    func logout() async {
        let _: OKResponse? = try? await api.post("/logout", EmptyBody())
        signOutLocally()
    }

    func signOutLocally() {
        AppleLogin.remember(nil)
        downloads.configure(scope: "", api: nil, active: false)
        oneClick.configure(scope: "", api: nil, active: false)
        tuwen.configure(scope: "", api: nil, active: false, hasConsent: false)
        albums.setContext(scope: "", active: false)
        Keychain.delete()
        token = nil
        options = nil
        setUser(nil)
        cachedJobs = []
        unconfirmedSubmissions = []
        selectedTab = "news"
    }

    func refreshHistory() async {
        guard let currentToken = token, historyRequestID == nil else { return }
        let requestID = UUID()
        historyRequestID = requestID
        defer {
            if historyRequestID == requestID { historyRequestID = nil }
        }
        let scope = workspaceCacheScope
        let client = api
        do {
            let response: JobsResponse
            if user?.newsroom == .thailand {
                response = try await client.thailandJobHistory()
            } else {
                response = try await client.get("/jobs")
            }
            try Task.checkCancellation()
            guard historyRequestID == requestID, scope == workspaceCacheScope, currentToken == token else { return }
            acceptHistory(response.jobs)
            historyError = nil
            historyLoaded = true
        } catch {
            guard !Task.isCancelled, historyRequestID == requestID,
                  scope == workspaceCacheScope, currentToken == token else { return }
            historyError = message(for: error)
            historyLoaded = true
        }
    }

    private static let legacyConsentKey = "privacy.processingConsent"

    private var processingConsentKey: String {
        let scope = SHA256.hash(data: Data(accountScope.utf8))
        let identifier = scope.map { String(format: "%02x", $0) }.joined()
        return "privacy.processingConsent." + identifier
    }

    private var legacyProcessingConsent: String? {
        let prefix = accountScope + "|"
        guard let value = UserDefaults.standard.string(forKey: Self.legacyConsentKey),
              value.hasPrefix(prefix) else { return nil }
        return String(value.dropFirst(prefix.count))
    }

    var hasStoredProcessingConsent: Bool {
        guard user != nil else { return false }
        if let notice = options?.processing { return hasProcessingConsent(notice) }
        return UserDefaults.standard.string(forKey: processingConsentKey) != nil || legacyProcessingConsent != nil
    }

    func hasProcessingConsent(_ notice: ProcessingNotice) -> Bool {
        guard user != nil else { return false }
        if let saved = UserDefaults.standard.string(forKey: processingConsentKey) {
            return saved == notice.id
        }
        return legacyProcessingConsent.map(notice.matchesLegacyID) ?? false
    }

    func allowProcessing(_ notice: ProcessingNotice) {
        guard user != nil else { return }
        objectWillChange.send()
        UserDefaults.standard.set(notice.id, forKey: processingConsentKey)
        if legacyProcessingConsent != nil {
            UserDefaults.standard.removeObject(forKey: Self.legacyConsentKey)
        }
        tuwen.setConsent(true)
    }

    func revokeProcessingConsent() {
        guard user != nil else { return }
        objectWillChange.send()
        UserDefaults.standard.removeObject(forKey: processingConsentKey)
        if legacyProcessingConsent != nil {
            UserDefaults.standard.removeObject(forKey: Self.legacyConsentKey)
        }
        tuwen.setConsent(false)
        options = nil
    }

    /// `force` asks for fresh options, but a copy fetched in the last minute for the same login and server is
    /// fresh enough: opening the generate sheet, the upload page and the script page one after another
    /// used to wait for the same request each time.
    func loadOptions(force: Bool = false) async throws -> Options {
        let currentToken = token
        let currentServer = serverAddress
        let stamp = currentServer + "|" + (currentToken ?? "")
        if let options, optionsStamp == stamp,
           !force || Date.now.timeIntervalSince(optionsLoadedAt) < 60 { return options }
        let (loaded, snapshot) = try await api.optionsSnapshot()
        guard token == currentToken, serverAddress == currentServer else { throw CancellationError() }
        options = loaded
        WorkspaceOptionsCache.save(snapshot, scope: workspaceCacheScope)
        tuwen.setConsent(loaded.processing.map(hasProcessingConsent) ?? false)
        optionsLoadedAt = .now
        optionsStamp = stamp
        return loaded
    }
    private var optionsLoadedAt = Date.distantPast
    private var optionsStamp = ""

    func preferredScriptStyle(in options: Options) async throws -> String? {
        guard let fallback = options.defaultScriptStyle else { return nil }
        let scope = accountScope
        do {
            let saved: CreativeStyle = try await api.get("/creative-style")
            guard scope == accountScope else { throw CancellationError() }
            return options.scriptStyles?.contains { $0.id == saved.style } == true ? saved.style : fallback
        } catch {
            if Task.isCancelled || scope != accountScope { throw CancellationError() }
            if let apiError = error as? APIError, apiError.isUnauthorized { throw error }
            return fallback
        }
    }

    /// A user-facing message; an expired login sends the user back to sign in.
    func message(for error: Error) -> String {
        if let apiError = error as? APIError, case .sessionReplaced = apiError {
            // A delayed response from an old upload may arrive after signing in again.
            Task { await validate() }
        } else if let apiError = error as? APIError, apiError.isUnauthorized {
            signOutLocally()
        }
        return (error as? LocalizedError)?.errorDescription ?? error.localizedDescription
    }
}

/// 上传页提交时的素材和设置（配音、配乐、音量是记在本机偏好里的，不用带）。
struct UploadFormSnapshot {
    let id = UUID()
    let materials: [LocalMaterial]
    let title: String
    let text: String
    let reportDate: Date
    let rewrite: Bool
    let signoff: Bool
    let layout: String
    let frameFit: String
    let scriptStyle: String?
    let voiceDelivery: String?
    let voiceRate: Double?
    var keepSourceIntro = false
    var subtitleOnly = false
    var sourceSubtitles = true
}

extension AppSession {
    /// 上传停下了（失败或已终止），而且是从上传页提交的：可以回去改。
    var canEditStoppedUpload: Bool { uploadProgress?.active == false && lastUploadForm != nil }

    /// 回到上传页，素材和设置都带回去。不上传、不生成；改完由编辑再点生成。
    /// 已经确认过的素材留在账本里，再提交时不用重传。
    func editStoppedUpload() {
        guard uploadProgress?.active == false, let form = lastUploadForm else { return }
        returnUploadForm(form)
    }
}

/// 送去手工模式的一条素材：本机视频文件，加上原帖标题和文字。
struct UploadHandoff: Equatable {
    let id = UUID()
    let file: URL
    let title: String
    let sourceText: String
}

extension AppSession {
    /// 把一条已经在本机的视频送到手工模式并切过去。只在编辑点了「剪辑」时调用；不上传、不生成。
    func sendToUpload(file: URL, title: String, sourceText: String) {
        uploadHandoff = UploadHandoff(file: file, title: title, sourceText: sourceText)
        selectedTab = "upload"
    }
}

struct UploadProgress {
    let id = UUID()
    let title: String
    let submissionID: String
    var filename = ""
    var message = "正在准备素材…"
    var fraction = 0.0
    var sent: Int64 = 0
    var total: Int64 = 0
    var paused = false
    var submitting = false
    var failure: String?
    var interrupted = false
    var cancelled = false

    var active: Bool { failure == nil && !cancelled }
    var overallPercent: Int {
        UploadTaskProgress.preparing(sent: sent, total: total, submitting: submitting)
    }
}

extension AppSession {
    private enum UploadDestination {
        case generation(([String]) -> UploadJobBody)
        case finishedWork(title: String)
        case subtitleReview(title: String, layout: String, frameFit: String, subtitleEnabled: Bool)
    }

    /// `batch` 是这一次提交的编号：重试时沿用同一个，服务器据此只建一个生成任务。
    func startUpload(materials: [LocalMaterial], title: String, openProgress: Bool,
                     batch: String = UUID().uuidString, existingPreparationID: String? = nil,
                     body: @escaping ([String]) -> UploadJobBody) {
        startUpload(materials: materials, title: title, openProgress: openProgress, batch: batch,
                    existingPreparationID: existingPreparationID, destination: .generation(body))
    }

    /// `quiet`：「作品」的上传队列用，一条接一条传，不跳到记录页。
    func importFinishedWork(_ material: LocalMaterial, title: String, queueID: UUID? = nil) {
        startUpload(materials: [material], title: title, openProgress: queueID == nil,
                    batch: (queueID ?? UUID()).uuidString,
                    existingPreparationID: nil, destination: .finishedWork(title: title))
    }

    func startSubtitleReview(materials: [LocalMaterial], title: String, layout: String, frameFit: String,
                             subtitleEnabled: Bool = true) {
        guard subtitleReview == nil else { return }
        startUpload(materials: materials, title: title, openProgress: false, batch: UUID().uuidString,
                    existingPreparationID: nil, destination: .subtitleReview(title: title, layout: layout,
                                                                            frameFit: frameFit, subtitleEnabled: subtitleEnabled))
    }

    func adoptSubtitleReview(_ review: SubtitleReviewSession) {
        subtitleReview = review
        subtitleReviewScope = accountScope
        SubtitleEditStore.markPending(review, scope: accountScope)
    }

    func discardSubtitleReview(preserveRecovery: Bool = false) {
        if let subtitleReview {
            let scope = subtitleReviewScope.isEmpty ? accountScope : subtitleReviewScope
            if preserveRecovery { SubtitleEditStore.markPending(subtitleReview, scope: scope) }
            else { SubtitleEditStore.clearPending(id: subtitleReview.id, scope: scope) }
            let cachedPrefix = LocalStorage.videoFolder.path + "/"
            LocalStorage.delete(subtitleReview.materials.map(\.fileURL).filter { !$0.path.hasPrefix(cachedPrefix) })
        }
        subtitleReview = nil
        subtitleReviewScope = ""
    }

    func openSubtitleExport(_ job: Job) {
        discardSubtitleReview()
        submitted(job, openProgress: true)
    }

    private func startUpload(materials: [LocalMaterial], title: String, openProgress: Bool, batch: String,
                             existingPreparationID: String?, destination: UploadDestination) {
        guard uploadProgress?.active != true, !materials.isEmpty else { return }
        let importing: Bool
        if case .finishedWork = destination { importing = true } else { importing = false }
        let files = materials.map(\.fileURL)
        resetUpload(keeping: files)
        keepQueuedWorkFile = importing && !openProgress
        uploadFiles = files
        uploadRetry = { [weak self] in
            self?.startUpload(materials: materials, title: title, openProgress: openProgress, batch: batch,
                              existingPreparationID: existingPreparationID, destination: destination)
        }
        let transfer = UploadProgress(title: title.isEmpty ? (importing ? "上传已剪作品" : "手工剪辑") : title,
                                      submissionID: batch)
        uploadProgress = transfer
        uploadPreparationID = existingPreparationID
        if case .subtitleReview = destination {
            // Stay on the manual form while the source uploads.
        } else if openProgress || !importing {
            showHistory()
        }
        let client = api
        uploadTask = Task { [weak self] in
            guard let self else { return }
            var background = UIBackgroundTaskIdentifier.invalid
            background = UIApplication.shared.beginBackgroundTask(withName: "上传新闻素材") {
                // 后台时间用完不算失败：素材由系统的后台传输接着传，回到 App 时这里的流程从停下的地方继续。
                if background != .invalid {
                    UIApplication.shared.endBackgroundTask(background)
                    background = .invalid
                }
            }
            defer { if background != .invalid { UIApplication.shared.endBackgroundTask(background) } }
            await performUpload(materials, using: client, id: transfer.id, openProgress: openProgress,
                                batch: batch, existingPreparationID: existingPreparationID, destination: destination)
        }
    }

    func toggleUploadPause() {
        guard let uploadProgress, uploadProgress.active, !uploadProgress.submitting else { return }
        pauseRequested.toggle()
        self.uploadProgress?.paused = pauseRequested
        if pauseRequested {
            currentFileTask?.cancel()
        } else {
            pauseWaiter?.resume()
            pauseWaiter = nil
        }
    }

    func cancelUpload() {
        guard uploadProgress?.active == true, uploadProgress?.submitting == false else { return }
        uploadProgress?.cancelled = true
        uploadProgress?.paused = false
        if let prepID = uploadPreparationID {
            let client = api
            Task { let _: EmptyBody? = try? await client.post("/jobs/upload/prepare/\(prepID)/cancel", EmptyBody()) }
        }
        stopUpload()
    }

    func retryUpload() {
        guard uploadProgress?.active == false else { return }
        uploadRetry?()
    }

    fileprivate func returnUploadForm(_ form: UploadFormSnapshot) {
        resetUpload(keeping: form.materials.map(\.fileURL))
        uploadFormReturn = form
        selectedTab = "upload"
    }

    /// 作品队列里的一条传失败了：收掉失败提示，文件留着，等队列重试。
    func clearStoppedUpload() {
        guard let uploadProgress, !uploadProgress.active else { return }
        resetUpload(keeping: uploadFiles)
    }

    private func resetUpload(keeping files: [URL] = []) {
        stopUpload()
        lastUploadForm = nil
        uploadProgress = nil
        uploadPreparationID = nil
        uploadRetry = nil
        if !keepQueuedWorkFile {
            LocalStorage.delete(uploadFiles.filter { !files.contains($0) })
        }
        keepQueuedWorkFile = false
        uploadFiles = []
    }

    private func stopUpload() {
        uploadTask?.cancel()
        uploadTask = nil
        currentFileTask?.cancel()
        currentFileTask = nil
        pauseRequested = false
        pauseWaiter?.resume()
        pauseWaiter = nil
    }

    private func performUpload(_ materials: [LocalMaterial], using client: API, id: UUID, openProgress: Bool,
                               batch: String, existingPreparationID: String?, destination: UploadDestination) async {
        let prepare = options?.manualUploadPreparation == true
        let canRecoverReceipts = options?.uploadReceiptLookup == true
        let preparation = Task { () throws -> String? in
            guard case let .generation(body) = destination else { return nil }
            if let existingPreparationID { return existingPreparationID }
            guard prepare else { return nil }
            var draftSettings = body([])
            draftSettings.idempotencyKey = batch
            let reply: UploadPreparation = try await client.post("/jobs/upload/prepare", draftSettings)
            if self.uploadProgress?.id == id, self.uploadProgress?.active == true {
                self.uploadPreparationID = reply.id
            } else if self.uploadProgress?.id == id, self.uploadProgress?.cancelled == true {
                let _: EmptyBody? = try? await client.post("/jobs/upload/prepare/\(reply.id)/cancel", EmptyBody())
            }
            return reply.id
        }
        let originalSizes = materials.map(\.fileSize)
        var total = originalSizes.reduce(0, +)
        var uploaded: Int64 = 0
        var compressed: [URL] = []
        var ids: [String] = []
        var workClient = client
        let scope = accountScope
        let ledgerScope: String
        if case .finishedWork = destination {
            ledgerScope = scope + ":finished-work"
        } else if options?.uploadLimits.videoChunkUpload == true,
                  options?.uploadLimits.unrestrictedVideoSize == true {
            ledgerScope = scope + ":original-material-v1"
        } else { ledgerScope = scope }
        let keys = materials.enumerated().map { index, material in
            UploadLedger.key(scope: ledgerScope, file: material.fileURL, size: originalSizes[index])
        }
        defer { LocalStorage.delete(compressed) }
        uploadProgress?.total = total
        do {
            for (index, material) in materials.enumerated() {
                try await waitForUpload(id)
                if let known = UploadLedger.uploadID(for: keys[index]) {
                    // 上一次已经传到服务器并确认过：直接用，不再传。
                    ids.append(known)
                    uploaded += originalSizes[index]
                    uploadProgress?.sent = uploaded
                    continue
                }
                uploadProgress?.filename = "素材 \(index + 1).\(material.fileURL.pathExtension)"
                uploadProgress?.message = "正在准备第 \(index + 1) / \(materials.count) 个素材…"
                uploadProgress?.fraction = 0
                let file: URL
                switch destination {
                case .generation:
                    let originalVideoAllowed = material.kind == .video && options?.uploadLimits.videoChunkUpload == true &&
                        (options?.uploadLimits.unrestrictedVideoSize == true ||
                         material.fileSize <= Int64(options?.uploadLimits.videoMb ?? 200) * 1024 * 1024)
                    file = originalVideoAllowed ? material.fileURL : try await MediaPrep.uploadFile(for: material)
                case .finishedWork, .subtitleReview: file = material.fileURL
                }
                if file != material.fileURL { compressed.append(file) }
                try await waitForUpload(id)
                let size = Int64((try file.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0)
                total += size - originalSizes[index]
                uploadProgress?.total = total
                let key = keys[index]
                let chunkedVideo = material.kind == .video && options?.uploadLimits.videoChunkUpload == true
                let finishedVideo: Bool
                if case .finishedWork = destination { finishedVideo = true } else { finishedVideo = false }
                let partThreshold = finishedVideo ? Transfer.workUploadPartBytes : MediaPrep.uploadLimitBytes
                let useParts = size > partThreshold && (finishedVideo || chunkedVideo)
                let maySwitchWorkRoute = finishedVideo && client.server == API.thailandServer && (canRecoverReceipts || useParts)
                var networkRetries = 0
                while true {
                    try await waitForUpload(id)
                    let confirmedBytes = uploaded
                    let ticket = UUID()
                    activeUploadTicket = ticket
                    let task = Task { @MainActor () throws -> UploadResponse in
                        if maySwitchWorkRoute {
                            uploadProgress?.message = "正在检查上传线路…"
                            workClient = try await workClient.availableThailandUploadRoute()
                            try Task.checkCancellation()
                        }
                        let uploadClient = finishedVideo ? workClient : client
                        var request = try uploadClient.request("POST", "/uploads", timeout: 600)
                        if finishedVideo {
                            request.setValue("finished-work", forHTTPHeaderField: "X-KPOS-Upload-Purpose")
                        }
                        if canRecoverReceipts {
                            request.setValue(key, forHTTPHeaderField: "X-KPOS-Upload-Key")
                        }
                        uploadProgress?.message = networkRetries > 0
                            ? "正在重新连接并上传第 \(index + 1) 个素材…"
                            : "正在上传第 \(index + 1) / \(materials.count) 个素材"
                        let lookupReceipt: (@MainActor () async -> Data?)?
                        if canRecoverReceipts {
                            lookupReceipt = { @MainActor in
                                guard let result: UploadReceiptStatus = try? await uploadClient.get(
                                    "/uploads/receipts/\(key)", timeout: 4
                                ), !Task.isCancelled, self.activeUploadTicket == ticket, !self.pauseRequested else {
                                    return nil
                                }
                                guard result.state == "received", let receipt = result.receipt else {
                                    self.uploadProgress?.message = "第 \(index + 1) / \(materials.count) 个素材已发出，服务器尚未确认存妥…"
                                    return nil
                                }
                                return try? API.encoder.encode(receipt)
                            }
                        } else {
                            lookupReceipt = nil
                        }
                        let onProgress: @Sendable (Double) -> Void = { [weak self] fraction in
                            Task { @MainActor [weak self] in
                                guard let self, self.uploadProgress?.id == id, self.activeUploadTicket == ticket,
                                      self.uploadProgress?.active == true, !self.pauseRequested else { return }
                                let value = max(self.uploadProgress?.fraction ?? 0, fraction)
                                self.uploadProgress?.fraction = value
                                self.uploadProgress?.sent = confirmedBytes + Int64(Double(size) * value)
                                if value >= 1 {
                                    if self.uploadProgress?.message.contains("尚未确认存妥") != true {
                                        self.uploadProgress?.message = "第 \(index + 1) / \(materials.count) 个素材已发出，正在确认服务器是否收到…"
                                    }
                                } else if value > 0 {
                                    self.uploadProgress?.message = "正在上传第 \(index + 1) / \(materials.count) 个素材"
                                }
                            }
                        }
                        let filename = "material-\(index + 1).\(file.pathExtension.lowercased())"
                        if useParts {
                            return try await Transfer.uploadWork(file, size: size, filename: filename, api: uploadClient,
                                                                 key: key, material: !finishedVideo,
                                                                 retryIfStalledAtStart: maySwitchWorkRoute, progress: onProgress)
                        }
                        if finishedVideo, canRecoverReceipts,
                           let saved: UploadReceiptStatus = try? await uploadClient.get("/uploads/receipts/\(key)", timeout: 4),
                           saved.state == "received", let receipt = saved.receipt {
                            try Task.checkCancellation()
                            return receipt
                        }
                        try Task.checkCancellation()
                        let response: UploadResponse = try await Transfer.upload(
                            file, filename: filename, mimeType: MediaPrep.mimeType(for: file),
                            request: request, resumeKey: key, lookupReceipt: lookupReceipt,
                            retryIfStalledAtStart: maySwitchWorkRoute, progress: onProgress
                        )
                        return response
                    }
                    currentFileTask = task
                    do {
                        let response = try await task.value
                        activeUploadTicket = nil
                        UploadLedger.confirm(key, uploadID: response.uploadId)
                        uploadProgress?.message = "服务器已收到第 \(index + 1) / \(materials.count) 个素材"
                        try await waitForUpload(id)
                        ids.append(response.uploadId)
                        uploaded += size
                        uploadProgress?.sent = uploaded
                        break
                    } catch {
                        guard !Task.isCancelled, uploadProgress?.id == id,
                              uploadProgress?.active == true else { throw error }
                        activeUploadTicket = nil
                        uploadProgress?.fraction = 0
                        uploadProgress?.sent = uploaded
                        // 编辑点了暂停：不是失败，回到循环开头等继续。
                        if task.isCancelled || (error as? UploadStop) == .byEditor { continue }
                        // 其余按原因分开处理。能自动重传的自动重传（素材重传不会多建任务），用完次数才交给编辑点重试。
                        let waiting: String
                        let allowed: Int
                        switch error {
                        case UploadStop.bySystem:
                            waiting = "系统中断了上传，正在重传当前素材…"
                            allowed = 2
                        case UploadStop.unconfirmed:
                            waiting = "暂未查到素材回执，正在重试当前素材…"
                            allowed = 1
                        case APIError.network(let reason) where reason.contains("暂时不可用"):
                            waiting = "服务器暂时不可用，稍后自动重试…"
                            allowed = 3
                        case APIError.network:
                            waiting = "网络中断，正在重试当前素材…"
                            allowed = 3
                        default:
                            throw error
                        }
                        guard networkRetries < allowed else { throw error }
                        networkRetries += 1
                        if maySwitchWorkRoute, let alternate = workClient.otherThailandRoute { workClient = alternate }
                        uploadProgress?.message = waiting
                        try await Task.sleep(for: .seconds(4 * networkRetries))
                    }
                }
            }
            try await waitForUpload(id)
            currentFileTask = nil
            uploadProgress?.submitting = true
            let job: Job
            switch destination {
            case .generation(let body):
                uploadProgress?.message = "素材已收齐，正在提交生成任务…"
                var submission = body(ids)
                submission.idempotencyKey = batch
                submission.preparationId = try await preparation.value
                job = try await submitUploadJob(submission, at: "/jobs/upload", using: client,
                                                safeToResend: options?.uploadIdempotency == true)
            case .finishedWork(let title):
                uploadProgress?.message = options?.worksBoard == true ? "正在保存到作品…" : "正在保存到记录…"
                job = try await submitFinishedWork(uploadId: ids[0], title: title,
                                                   originalFilename: materials[0].originalFilename,
                                                   using: workClient, progressID: id, scope: scope,
                                                   switchThailandRoute: client.server == API.thailandServer)
            case let .subtitleReview(title, layout, frameFit, subtitleEnabled):
                uploadProgress?.message = "正在提交字幕识别任务…"
                let reply: UploadPreparation = try await client.post(
                    "/subtitles", SubtitleDraftSubmission(idempotencyKey: batch, uploadIds: ids))
                guard uploadProgress?.id == id, scope == accountScope, !Task.isCancelled else { return }
                UploadLedger.forget(keys)
                resetUpload(keeping: materials.map(\.fileURL))
                let review = SubtitleReviewSession(id: reply.id, materials: materials, title: title,
                                                  layout: layout, frameFit: frameFit)
                review.subtitleEnabled = subtitleEnabled
                adoptSubtitleReview(review)
                return
            }
            guard uploadProgress?.id == id, scope == accountScope, !Task.isCancelled else { return }
            UploadLedger.forget(keys)
            let onHistory = selectedTab == "jobs"
            let fromWorksQueue = keepQueuedWorkFile
            resetUpload()
            if fromWorksQueue {
                completedWorkUpload = batch
                return
            }
            if case .finishedWork = destination, options?.worksBoard == true { return }
            unconfirmedSubmissions.insert(job.id)
            rememberJob(job)
            lastSubmittedJob = job
            jobsRevision += 1
            if onHistory && openProgress { showHistory(opening: job) }
        } catch {
            if case APIError.server(let reason) = error, reason.contains("素材不存在") {
                // 服务器上的素材已经清掉了：忘掉旧编号，重试时重新上传。
                UploadLedger.forget(keys)
            }
            guard uploadProgress?.id == id, uploadProgress?.active == true, !Task.isCancelled else { return }
            let wasSubmitting = uploadProgress?.submitting == true
            uploadProgress?.submitting = false
            switch error {
            case APIError.network, UploadStop.bySystem, UploadStop.unconfirmed:
                uploadProgress?.interrupted = true
            default: break
            }
            if wasSubmitting, case .generation = destination, case APIError.network = error,
               options?.uploadIdempotency != true {
                // 旧服务器不认提交编号：这一次到底提交上没有，App 无从知道，不能替编辑再提交一遍。
                uploadProgress?.failure = "素材已上传，但提交生成时网络断了，结果不确定。请先看下面的记录里有没有这一条，没有再点重试。"
            } else {
                uploadProgress?.failure = message(for: error)
            }
        }
    }

    private struct UploadPreparation: Decodable { let id: String }
    private struct SubtitleDraftSubmission: Encodable {
        let idempotencyKey: String
        let uploadIds: [String]
    }
    private struct FinishedWorkSubmission: Encodable {
        let uploadId: String
        let title: String
        let originalFilename: String?
        let similarityConfirmationToken: String?
        let supportsSimilarityConfirmation = true
    }

    func resolveWorkSimilarity(_ accepted: Bool, promptID: UUID) {
        guard let waiter = workSimilarityWaiter, waiter.promptID == promptID else { return }
        workSimilarityWaiter = nil
        workSimilarityPrompt = nil
        waiter.continuation.resume(returning: accepted)
    }

    private func cancelWorkSimilarity(uploadID: UUID) {
        guard let waiter = workSimilarityWaiter, waiter.uploadID == uploadID else { return }
        resolveWorkSimilarity(false, promptID: waiter.promptID)
    }

    private func confirmWorkSimilarity(_ check: WorkSimilarityCheck, title: String,
                                       progressID: UUID, scope: String) async -> Bool {
        await withTaskCancellationHandler {
            await withCheckedContinuation { continuation in
                guard !Task.isCancelled, uploadProgress?.id == progressID, scope == accountScope else {
                    continuation.resume(returning: false)
                    return
                }
                if let previous = workSimilarityWaiter { resolveWorkSimilarity(false, promptID: previous.promptID) }
                let prompt = WorkSimilarityPrompt(title: title, check: check)
                workSimilarityWaiter = (prompt.id, progressID, continuation)
                workSimilarityPrompt = prompt
            }
        } onCancel: {
            Task { @MainActor in self.cancelWorkSimilarity(uploadID: progressID) }
        }
    }

    private func submitFinishedWork(uploadId: String, title: String, originalFilename: String?,
                                    using client: API, progressID: UUID, scope: String,
                                    switchThailandRoute: Bool) async throws -> Job {
        var confirmationToken: String?
        while true {
            try Task.checkCancellation()
            guard uploadProgress?.id == progressID, scope == accountScope else { throw CancellationError() }
            uploadProgress?.submitting = true
            do {
                let identity = "\(scope)|\(uploadId)|\(confirmationToken ?? "")"
                let key = "work-import-" + SHA256.hash(data: Data(identity.utf8)).map { String(format: "%02x", $0) }.joined()
                return try await submitUploadJob(
                    FinishedWorkSubmission(uploadId: uploadId, title: title, originalFilename: originalFilename,
                                           similarityConfirmationToken: confirmationToken),
                    at: "/jobs/import", using: client, safeToResend: true, backgroundKey: key,
                    switchThailandRoute: switchThailandRoute)
            } catch APIError.similarWork(let check) {
                uploadProgress?.submitting = false
                uploadProgress?.message = "与已有成片相似，请确认是否仍要上传"
                let accepted = await confirmWorkSimilarity(check, title: title.isEmpty ? originalFilename ?? "上传作品" : title,
                                                          progressID: progressID, scope: scope)
                try Task.checkCancellation()
                guard uploadProgress?.id == progressID, scope == accountScope else { throw CancellationError() }
                guard accepted else {
                    uploadProgress?.cancelled = true
                    throw CancellationError()
                }
                confirmationToken = check.confirmationToken
                uploadProgress?.message = "已确认，正在保存到作品…"
            }
        }
    }

    /// 提交生成任务。服务器认提交编号时，网络断了可以放心带着同一个编号重发，只会建一个任务。
    private func submitUploadJob<Body: Encodable>(_ submission: Body, at route: String, using client: API,
                                                  safeToResend: Bool, backgroundKey: String? = nil,
                                                  switchThailandRoute: Bool = false) async throws -> Job {
        var attempt = 0
        var submissionClient = client
        while true {
            do {
                if let backgroundKey {
                    return try await Transfer.submitWork(submission, api: submissionClient, key: backgroundKey,
                                                         retryIfStalledAtStart: switchThailandRoute)
                }
                return try await submissionClient.post(route, submission, timeout: route == "/jobs/import" ? 180 : 60)
            } catch APIError.network(let reason) {
                attempt += 1
                guard safeToResend, attempt < 4, !Task.isCancelled else { throw APIError.network(reason) }
                if switchThailandRoute, let alternate = submissionClient.otherThailandRoute { submissionClient = alternate }
                uploadProgress?.message = "网络中断，正在重新提交…"
                try await Task.sleep(for: .seconds(2 * attempt))
            }
        }
    }

    private func waitForUpload(_ id: UUID) async throws {
        while pauseRequested, uploadProgress?.id == id, !Task.isCancelled {
            await withCheckedContinuation { pauseWaiter = $0 }
        }
        try Task.checkCancellation()
        guard uploadProgress?.id == id, uploadProgress?.active == true else { throw CancellationError() }
    }
}

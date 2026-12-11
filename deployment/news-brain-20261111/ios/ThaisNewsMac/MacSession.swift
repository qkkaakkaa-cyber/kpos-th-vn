import AppKit
import CryptoKit
import Foundation
import SwiftUI

struct MacUploadStatus {
    let id: UUID
    let title: String
    let files: [URL]
    var fractions: [Double]
    var failure: String?

    var progress: Double { fractions.reduce(0, +) / Double(max(1, files.count)) }
}

struct MacUploadDraft {
    var files: [URL]
    var title: String
    var text: String
    var rewrite: Bool
    var uploadedIDs: [URL: String]
}

/// 登录状态、服务器地址、生成选项和任务列表。登录、/me、/options、/jobs 的调用方式和 iPhone 版的 AppSession 一致。
@MainActor
final class MacSession: ObservableObject {
    static let defaultServer = API.sharedServer

    @Published private(set) var token: String?
    @Published private(set) var user: User?
    @Published private(set) var options: Options?
    @Published private(set) var newsFeeds: FeedsResponse?
    @Published private(set) var newsFeedError: String?
    @Published private(set) var newsFeedLoading = false
    @Published private(set) var jobs: [Job] = []
    @Published private(set) var jobsError: String?
    @Published private(set) var jobsLoaded = false
    /// 每提交一条任务加一，主窗口据此跳到「任务记录」。
    @Published private(set) var jobsRevision = 0
    @Published var uploadStatus: MacUploadStatus?
    var uploadDraft: MacUploadDraft?
    @Published private(set) var recordsRevision = 0
    @Published var serverAddress: String {
        didSet {
            UserDefaults.standard.set(serverAddress, forKey: "serverAddress")
            if oldValue != serverAddress {
                options = nil
                jobs = []
                jobsLoaded = false
                uploadStatus = nil
                uploadDraft = nil
                restoreNewsFeed()
            }
        }
    }

    private let images = NSCache<NSString, NSImage>()
    private var newsFeedTask: Task<Void, Never>?
    private var newsFeedLoadedAt: Date?

    init() {
        serverAddress = Self.normalizedServer(UserDefaults.standard.string(forKey: "serverAddress") ?? Self.defaultServer)
        token = Keychain.load()
        if let data = UserDefaults.standard.data(forKey: "user") {
            user = try? JSONDecoder().decode(User.self, from: data)
        }
        images.countLimit = 300
        restoreNewsFeed()
    }

    var isLoggedIn: Bool { token != nil }
    var api: API {
        API(server: API.routedServer(serverAddress, for: user?.newsroom), token: token)
    }
    var accountScope: String { serverAddress + "|" + (user?.employeeId ?? "") }
    var newsroom: Newsroom { user?.newsroom ?? .thailand }
    var brand: String { newsroom.brand }
    var isAdmin: Bool { user?.role == "admin" }
    var eventsEnabled: Bool { newsroom == .thailand && options?.newsBrain == true }

    func supports(_ feature: WorkspaceFeature) -> Bool {
        (user?.features ?? newsroom.fallbackFeatures).contains(feature)
    }

    static func normalizedServer(_ raw: String) -> String {
        var value = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        while value.hasSuffix("/") { value.removeLast() }
        if value.isEmpty { return defaultServer }
        if !value.contains("://") { value = "https://" + value }
        guard var parts = URLComponents(string: value) else { return value }
        parts.scheme = parts.scheme?.lowercased()
        parts.host = parts.host?.lowercased()
        return parts.string ?? value
    }

    var isDefaultServer: Bool {
        API.isSharedServer(serverAddress) || serverAddress == API.thailandServer
    }

    var serverLabel: String {
        if isDefaultServer { return "正式" }
        let parts = URLComponents(string: serverAddress)
        if parts?.scheme == "https", parts?.host == "thais.com", parts?.path == "/kpos-trial" { return "泰国试用" }
        return parts?.host ?? serverAddress
    }

    func message(for error: Error) -> String {
        if let api = error as? APIError, api.isUnauthorized { signOutLocally() }
        return (error as? LocalizedError)?.errorDescription ?? "操作没有完成，请稍后重试。"
    }

    // MARK: 登录

    func login(employeeID: String) async throws {
        guard employeeID.utf8.count == 7, employeeID.utf8.allSatisfy({ (48...57).contains($0) }) else {
            throw APIError.server("请输入7位工号。")
        }
        let server = serverAddress
        let endpoint = API.routedServer(server, for: Newsroom(employeeCode: employeeID))
        let response: LoginResponse = try await API(server: endpoint, token: nil)
            .post("/login", LoginBody(employeeId: employeeID))
        guard server == serverAddress else { throw CancellationError() }
        if let expected = Newsroom(employeeCode: employeeID), expected != response.user.newsroom {
            throw APIError.server("工号和服务器返回的工作区不一致，请联系管理员。")
        }
        finish(response)
    }

    func adminLogin(username: String, password: String) async throws {
        let server = serverAddress
        let endpoint = API.routedServer(server, for: .thailand)
        let response: LoginResponse = try await API(server: endpoint, token: nil)
            .post("/login", LoginBody(username: username, password: password))
        guard server == serverAddress else { throw CancellationError() }
        finish(response)
    }

    private func finish(_ response: LoginResponse) {
        Keychain.save(response.token)
        options = nil
        jobs = []
        jobsLoaded = false
        uploadStatus = nil
        uploadDraft = nil
        token = response.token
        setUser(response.user)
        restoreNewsFeed()
    }

    private func setUser(_ value: User?) {
        user = value
        if let value, let data = try? JSONEncoder().encode(value) {
            UserDefaults.standard.set(data, forKey: "user")
        } else {
            UserDefaults.standard.removeObject(forKey: "user")
        }
    }

    /// 启动时核对保存的登录是否还有效。
    func validate() async {
        guard let current = token else { return }
        do {
            let me: MeResponse = try await api.get("/me")
            guard current == token else { return }
            let previousScope = accountScope
            let previousNewsroom = newsroom
            setUser(me.user)
            if previousScope != accountScope || previousNewsroom != newsroom { restoreNewsFeed() }
        } catch let error as APIError where error.isUnauthorized {
            if current == token { signOutLocally() }
        } catch {
            // 网络不通时保留登录，联网后再核对。
        }
    }

    func logout() async {
        let _: OKResponse? = try? await api.post("/logout", EmptyBody())
        signOutLocally()
    }

    func signOutLocally() {
        Keychain.delete()
        token = nil
        options = nil
        jobs = []
        jobsLoaded = false
        uploadStatus = nil
        uploadDraft = nil
        setUser(nil)
        restoreNewsFeed()
    }

    // MARK: 新闻列表

    private var newsFeedCacheURL: URL? {
        guard isLoggedIn, user != nil,
              let directory = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first else {
            return nil
        }
        let scope = accountScope + "|" + newsroom.rawValue
        let digest = SHA256.hash(data: Data(scope.utf8)).map { String(format: "%02x", $0) }.joined()
        return directory.appendingPathComponent("mac-news-feed-" + digest + ".json")
    }

    private func restoreNewsFeed() {
        newsFeedTask?.cancel()
        newsFeedTask = nil
        newsFeedLoadedAt = nil
        newsFeedLoading = false
        newsFeedError = nil
        newsFeeds = newsFeedCacheURL.flatMap { try? Data(contentsOf: $0) }
            .flatMap { try? JSONDecoder().decode(FeedsResponse.self, from: $0) }
    }

    func loadNewsFeeds(refresh: Bool = false) async {
        guard isLoggedIn, user != nil else { return }
        if let newsFeedTask {
            await newsFeedTask.value
            return
        }
        if !refresh, let newsFeedLoadedAt, Date.now.timeIntervalSince(newsFeedLoadedAt) < 300 { return }

        let cacheURL = newsFeedCacheURL
        let client = api
        newsFeedLoading = true
        newsFeedError = nil
        let task = Task {
            defer {
                if !Task.isCancelled {
                    newsFeedTask = nil
                    newsFeedLoading = false
                }
            }
            do {
                let query = refresh ? [URLQueryItem(name: "refresh", value: "1")] : []
                let feeds: FeedsResponse = try await client.get("/feeds", query: query, timeout: 12)
                try Task.checkCancellation()
                newsFeeds = feeds
                newsFeedLoadedAt = .now
                if let cacheURL, let data = try? JSONEncoder().encode(feeds) {
                    try? FileManager.default.createDirectory(at: cacheURL.deletingLastPathComponent(),
                                                            withIntermediateDirectories: true)
                    try? data.write(to: cacheURL, options: .atomic)
                }
            } catch {
                guard !Task.isCancelled else { return }
                if (error as? APIError)?.isUnauthorized == true {
                    signOutLocally()
                } else if refresh || newsFeeds == nil {
                    newsFeedError = message(for: error)
                }
            }
        }
        newsFeedTask = task
        await task.value
    }

    // MARK: 选项和任务

    @discardableResult
    func loadOptions() async throws -> Options {
        if let options { return options }
        let loaded: Options = try await api.get("/options")
        options = loaded
        return loaded
    }

    func refreshJobs() async {
        guard isLoggedIn else { return }
        do {
            let response: JobsResponse = try await api.get("/jobs")
            jobs = response.jobs.sorted { $0.createdAt > $1.createdAt }
            jobsError = nil
        } catch {
            if !Task.isCancelled { jobsError = message(for: error) }
        }
        jobsLoaded = true
    }

    /// 任务提交成功后调用：放进列表并跳到「任务记录」。
    func submitted(_ job: Job) {
        jobs.removeAll { $0.id == job.id }
        jobs.insert(job, at: 0)
        jobsRevision += 1
    }

    func replace(_ job: Job) {
        if let index = jobs.firstIndex(where: { $0.id == job.id }) { jobs[index] = job }
    }

    func showRecords() { recordsRevision += 1 }

    // MARK: AI 处理说明（和 iPhone 版一样，同意记录只存在本机）

    private func consentKey(_ notice: ProcessingNotice) -> String {
        "processingConsent|" + accountScope + "|" + notice.id
    }

    func hasProcessingConsent(_ notice: ProcessingNotice) -> Bool {
        UserDefaults.standard.bool(forKey: consentKey(notice))
    }

    func grantProcessingConsent(_ notice: ProcessingNotice) {
        UserDefaults.standard.set(true, forKey: consentKey(notice))
        objectWillChange.send()
    }

    func revokeProcessingConsent() {
        let prefix = "processingConsent|" + accountScope + "|"
        for key in UserDefaults.standard.dictionaryRepresentation().keys where key.hasPrefix(prefix) {
            UserDefaults.standard.removeObject(forKey: key)
        }
        objectWillChange.send()
    }

    // MARK: 带登录的图片和文件

    func image(_ path: String) async -> NSImage? {
        if let cached = images.object(forKey: path as NSString) { return cached }
        guard let request = try? fileRequest(path),
              let (data, response) = try? await URLSession.shared.data(for: request),
              (response as? HTTPURLResponse)?.statusCode == 200,
              let image = NSImage(data: data) else { return nil }
        images.setObject(image, forKey: path as NSString)
        return image
    }

    private func fileRequest(_ path: String) throws -> URLRequest {
        if path.lowercased().hasPrefix("http"), let url = URL(string: path) { return URLRequest(url: url) }
        return try api.request("GET", path, timeout: 600)
    }

    /// 把服务器上的文件下载到用户选的位置（保存面板或文件夹选择器给出的地址，沙盒允许写入）。
    func download(_ path: String, to destination: URL, expectedBytes: Int64 = 0,
                  progress: (@MainActor @Sendable (Int) -> Void)? = nil) async throws {
        let request = try fileRequest(path)
        let temporary: URL
        let response: URLResponse
        let delegate = progress.map { DownloadProgressDelegate(expectedBytes: expectedBytes, report: $0) }
        do { (temporary, response) = try await URLSession.shared.download(for: request, delegate: delegate) }
        catch { throw APIError.transport(error) }
        guard let http = response as? HTTPURLResponse else { throw APIError.network("服务器没有响应。") }
        guard (200..<300).contains(http.statusCode) else {
            let data = (try? Data(contentsOf: temporary)) ?? Data()
            throw APIError.from(status: http.statusCode, data: data)
        }
        let manager = FileManager.default
        if manager.fileExists(atPath: destination.path) { try manager.removeItem(at: destination) }
        try manager.moveItem(at: temporary, to: destination)
    }

    /// 上传用户在文件选择器里选中的一个文件（multipart 字段名 file）。
    func upload(_ file: URL, filename: String, mimeType: String,
                progress: (@MainActor @Sendable (Double) -> Void)? = nil) async throws -> UploadResponse {
        let boundary = "Boundary-" + UUID().uuidString
        let body = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString + ".upload")
        defer { try? FileManager.default.removeItem(at: body) }
        let scoped = file.startAccessingSecurityScopedResource()
        defer { if scoped { file.stopAccessingSecurityScopedResource() } }
        guard FileManager.default.createFile(atPath: body.path, contents: nil),
              let output = FileHandle(forWritingAtPath: body.path),
              let input = FileHandle(forReadingAtPath: file.path) else {
            throw APIError.network("无法读取所选文件。")
        }
        defer { try? output.close(); try? input.close() }
        let safeName = filename.filter { !$0.isNewline && $0 != "\"" && $0 != "\\" }
        let head = "--\(boundary)\r\nContent-Disposition: form-data; name=\"file\"; filename=\"\(safeName)\"\r\n"
            + "Content-Type: \(mimeType)\r\n\r\n"
        try output.write(contentsOf: Data(head.utf8))
        while let chunk = try input.read(upToCount: 1 << 20), !chunk.isEmpty {
            try output.write(contentsOf: chunk)
        }
        try output.write(contentsOf: Data("\r\n--\(boundary)--\r\n".utf8))
        try output.close()
        var request = try api.request("POST", "/uploads", timeout: 600)
        request.setValue("multipart/form-data; boundary=\(boundary)", forHTTPHeaderField: "Content-Type")
        let result: (Data, URLResponse)
        let delegate = progress.map(UploadProgressDelegate.init)
        do { result = try await URLSession.shared.upload(for: request, fromFile: body, delegate: delegate) }
        catch { throw APIError.transport(error) }
        return try API.decode(result.0, result.1)
    }
}

private final class DownloadProgressDelegate: NSObject, URLSessionDownloadDelegate, Sendable {
    let expectedBytes: Int64
    let report: @MainActor @Sendable (Int) -> Void

    init(expectedBytes: Int64, report: @escaping @MainActor @Sendable (Int) -> Void) {
        self.expectedBytes = expectedBytes
        self.report = report
    }

    func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask,
                    didFinishDownloadingTo location: URL) {}

    func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didWriteData bytesWritten: Int64,
                    totalBytesWritten: Int64, totalBytesExpectedToWrite: Int64) {
        let total = totalBytesExpectedToWrite > 0 ? totalBytesExpectedToWrite : expectedBytes
        guard total > 0 else { return }
        let percent = Int(min(99, Double(totalBytesWritten) * 100 / Double(total)))
        Task { @MainActor in report(percent) }
    }
}

private final class UploadProgressDelegate: NSObject, URLSessionTaskDelegate, Sendable {
    private let progress: @MainActor @Sendable (Double) -> Void

    init(_ progress: @escaping @MainActor @Sendable (Double) -> Void) {
        self.progress = progress
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didSendBodyData bytesSent: Int64,
                    totalBytesSent: Int64, totalBytesExpectedToSend: Int64) {
        guard totalBytesExpectedToSend > 0 else { return }
        let fraction = min(1, Double(totalBytesSent) / Double(totalBytesExpectedToSend))
        Task { @MainActor in progress(fraction) }
    }
}

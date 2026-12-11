import CryptoKit
import Foundation
import os
import UIKit

/// 一次素材上传为什么停下。四种情况分开，界面和重试才不会混在一起：
/// 以前它们都落成同一句「已取消。」，看不出是谁停的。
enum UploadStop: LocalizedError, Equatable {
    /// 编辑点了暂停或终止。不算失败，不提示。
    case byEditor
    /// 系统中断了后台传输（比如 App 被从多任务里划掉、系统资源不足）。可以重传。
    case bySystem(String)
    /// 素材已经完整传到服务器，但服务器在限定时间内没有回话。服务器可能已经收下，也可能没有；重传是安全的。
    case unconfirmed(seconds: Int)

    var errorDescription: String? {
        switch self {
        case .byEditor: return "已暂停或终止上传。"
        case .bySystem(let reason): return "系统中断了这次上传（\(reason)）。已经确认的素材还在，点重试继续。"
        case .unconfirmed(let seconds): return "素材已发出，但 \(seconds) 秒内没有收到检查结果。点重试可继续，已通过检查的素材不用重传。"
        }
    }
}

/// 素材上传走系统的后台传输：切到后台、锁屏之后系统接着传，回到 App 时把结果接回来。
///
/// 每个素材有一个固定的 key（见 `UploadLedger.key`）。同一个 key：
/// - 还在传：接上那一次，不重新开始；
/// - App 不在时已经传完：结果先存在本机，下次来取；
/// - 都没有：新开一次上传。
@MainActor
final class BackgroundUploads: NSObject, URLSessionDataDelegate {
    static let identifier = "com.thaichinese.newsvideo.material-uploads"
    static let shared = BackgroundUploads()

    private struct Outcome: Codable {
        let status: Int
        let body: Data
        let at: Date
    }

    private struct Observer {
        let continuation: CheckedContinuation<(Data, Int), Error>
        let progress: @Sendable (Double) -> Void
        let lookupReceipt: (@MainActor () async -> Data?)?
        let confirmationSeconds: Int
    }

    // 旧服务器没有回执查询。新服务器上传完毕后会主动查询。
    static let confirmationLimit = 150

    private lazy var session: URLSession = {
        let configuration = URLSessionConfiguration.background(withIdentifier: Self.identifier)
        configuration.isDiscretionary = false
        configuration.sessionSendsLaunchEvents = true
        configuration.timeoutIntervalForRequest = TimeInterval(Self.confirmationLimit)
        configuration.timeoutIntervalForResource = 3600
        let queue = OperationQueue()
        queue.maxConcurrentOperationCount = 1
        return URLSession(configuration: configuration, delegate: self, delegateQueue: queue)
    }()
    private static let log = Logger(subsystem: "com.thaichinese.newsvideo", category: "uploads")
    private var observers: [Int: Observer] = [:]
    private var startTimers: [Int: Task<Void, Never>] = [:]
    private var confirmationTimers: [Int: Task<Void, Never>] = [:]
    /// 我们自己取消的传输（编辑暂停/终止，或等确认超时）。它们随后的「已取消」回调不是系统中断。
    private var stoppedByApp: Set<Int> = []
    private var received: [Int: Data] = [:]
    private var completionHandler: (() -> Void)?
    private var wakeWindow = UIBackgroundTaskIdentifier.invalid

    private static var folder: URL {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        let folder = base.appendingPathComponent("PendingUploads", isDirectory: true)
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        return folder
    }

    private static func bodyFile(_ key: String) -> URL { folder.appendingPathComponent(key + ".body") }
    private static var outcomeFile: URL { folder.appendingPathComponent("outcomes.json") }

    private var outcomes: [String: Outcome] {
        get {
            guard let data = try? Data(contentsOf: Self.outcomeFile),
                  let saved = try? JSONDecoder().decode([String: Outcome].self, from: data) else { return [:] }
            // 一天前的结果不再可信（服务器上的素材也可能清掉了）。
            return saved.filter { Date().timeIntervalSince($0.value.at) < 86400 }
        }
        set {
            guard let data = try? JSONEncoder().encode(newValue) else { return }
            try? data.write(to: Self.outcomeFile, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
        }
    }

    /// App 启动时调一次，让系统把后台传完的结果送回来。
    func warmUp() { _ = session }

    func reconnect(completion: @escaping () -> Void) {
        completionHandler = completion
        allowBackgroundContinuation()
        _ = session
    }

    /// Keep the app awake long enough to hand the next segment or submission to URLSession.
    private func allowBackgroundContinuation() {
        guard UIApplication.shared.applicationState != .active, wakeWindow == .invalid else { return }
        wakeWindow = UIApplication.shared.beginBackgroundTask(withName: "接续后台上传") { [weak self] in
            self?.endContinuationWindow()
        }
    }

    func endContinuationWindow() {
        guard wakeWindow != .invalid else { return }
        let window = wakeWindow
        wakeWindow = .invalid
        UIApplication.shared.endBackgroundTask(window)
    }

    /// 上传 `bodyFile`（已经拼好的 multipart 请求体）。返回服务器的回应和状态码。
    func upload(bodyFile: URL, request: URLRequest, key: String,
                lookupReceipt: (@MainActor () async -> Data?)? = nil,
                confirmationSeconds: Int = BackgroundUploads.confirmationLimit,
                retryIfStalledAtStart: Bool = false,
                progress: @escaping @Sendable (Double) -> Void) async throws -> (Data, Int) {
        var saved = outcomes
        if let done = saved.removeValue(forKey: key) {
            outcomes = saved
            progress(1)
            return (done.body, done.status)
        }
        let tasks = await session.allTasks
        saved = outcomes
        if let done = saved.removeValue(forKey: key) {
            outcomes = saved
            progress(1)
            return (done.body, done.status)
        }
        try Task.checkCancellation()
        let existing = tasks.first { task in
            guard let description = task.taskDescription,
                  description == key || description.hasPrefix(key + "|") else { return false }
            return task.state == .running || task.state == .suspended
        }
        let task: URLSessionTask
        if let existing {
            task = existing
        } else {
            let description = key + "|" + UUID().uuidString
            let stored = Self.bodyFile(description)
            do { try FileManager.default.moveItem(at: bodyFile, to: stored) }
            catch { throw APIError.network("素材暂存失败：请检查手机可用空间。") }
            let created = session.uploadTask(with: request, fromFile: stored)
            created.taskDescription = description
            task = created
        }
        return try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { continuation in
                observers[task.taskIdentifier] = Observer(continuation: continuation, progress: progress,
                                                          lookupReceipt: lookupReceipt, confirmationSeconds: confirmationSeconds)
                let fraction = max(0, min(1, task.progress.fractionCompleted))
                progress(fraction)
                if retryIfStalledAtStart, task.countOfBytesSent == 0 { waitForFirstBytes(task) }
                if fraction >= 1 { waitForConfirmation(task) }
                if task.state == .suspended { task.resume() }
                endContinuationWindow()
            }
        } onCancel: {
            // 上传流程被取消（编辑暂停或终止）：先记下是我们停的，再停传输，回调里才不会当成系统中断。
            Task { @MainActor in
                // 已经有结果的传输不用再记（否则这个编号会一直留在名单里）。
                guard self.observers[task.taskIdentifier] != nil else { return }
                self.stoppedByApp.insert(task.taskIdentifier)
                task.cancel()
            }
        }
    }

    private func waitForFirstBytes(_ task: URLSessionTask) {
        let id = task.taskIdentifier
        startTimers[id]?.cancel()
        startTimers[id] = Task { [weak self] in
            do {
                try await Task.sleep(for: .seconds(30))
                // Let iOS continue managing the background transfer while the app is inactive.
                while UIApplication.shared.applicationState != .active {
                    try await Task.sleep(for: .seconds(5))
                }
            } catch { return }
            guard let self, !Task.isCancelled else { return }
            self.startTimers.removeValue(forKey: id)
            guard task.state == .running, task.countOfBytesSent == 0, task.response == nil,
                  !self.stoppedByApp.contains(id), let live = self.observers.removeValue(forKey: id) else { return }
            self.stoppedByApp.insert(id)
            task.cancel()
            live.continuation.resume(throwing: APIError.network("连接服务器超时，请稍后重试。"))
        }
    }

    nonisolated func urlSession(_ session: URLSession, task: URLSessionTask, didSendBodyData bytesSent: Int64,
                                totalBytesSent: Int64, totalBytesExpectedToSend: Int64) {
        guard totalBytesExpectedToSend > 0 else { return }
        let fraction = min(1, Double(totalBytesSent) / Double(totalBytesExpectedToSend))
        DispatchQueue.main.async {
            if totalBytesSent > 0 { self.startTimers.removeValue(forKey: task.taskIdentifier)?.cancel() }
            self.observers[task.taskIdentifier]?.progress(fraction)
            if fraction >= 1 { self.waitForConfirmation(task) }
        }
    }

    private func waitForConfirmation(_ task: URLSessionTask) {
        let id = task.taskIdentifier
        guard confirmationTimers[id] == nil, let observer = observers[id] else { return }
        let lookup = observer.lookupReceipt
        let limit = lookup == nil ? observer.confirmationSeconds : 30
        confirmationTimers[id] = Task { [weak self] in
            let clock = ContinuousClock()
            let deadline = clock.now.advanced(by: .seconds(limit))
            do {
                if let lookup {
                    while clock.now < deadline {
                        try await Task.sleep(for: .seconds(2))
                        guard self?.observers[id] != nil, !Task.isCancelled else { return }
                        if let receipt = await lookup() {
                            guard !Task.isCancelled, let self,
                                  let live = self.observers.removeValue(forKey: id) else { return }
                            self.confirmationTimers.removeValue(forKey: id)
                            self.stoppedByApp.insert(id)
                            live.continuation.resume(returning: (receipt, 200))
                            task.cancel()
                            return
                        }
                    }
                } else {
                    try await clock.sleep(until: deadline)
                }
            } catch { return }
            guard let self, !Task.isCancelled else { return }
            self.confirmationTimers.removeValue(forKey: id)
            guard let live = self.observers.removeValue(forKey: id) else { return }
            Self.log.error("upload \(id) sent but not confirmed in \(limit)s")
            self.stoppedByApp.insert(id)
            live.continuation.resume(throwing: UploadStop.unconfirmed(seconds: limit))
            task.cancel()
        }
    }

    nonisolated func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        let id = dataTask.taskIdentifier
        DispatchQueue.main.async { self.received[id, default: Data()].append(data) }
    }

    nonisolated func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        let id = task.taskIdentifier
        let description = task.taskDescription
        let status = (task.response as? HTTPURLResponse)?.statusCode ?? 0
        DispatchQueue.main.async {
            self.startTimers.removeValue(forKey: id)?.cancel()
            self.confirmationTimers.removeValue(forKey: id)?.cancel()
            let body = self.received.removeValue(forKey: id) ?? Data()
            guard let description, let key = description.split(separator: "|").first else { return }
            try? FileManager.default.removeItem(at: Self.bodyFile(description))
            let observer = self.observers.removeValue(forKey: id)
            let ours = self.stoppedByApp.remove(id) != nil
            if (200..<300).contains(status) || (observer != nil && !ours) {
                self.allowBackgroundContinuation()
            }
            if let error {
                let failure: Error
                if (error as? URLError)?.code == .cancelled {
                    if ours {
                        failure = UploadStop.byEditor
                    } else {
                        // 不是我们停的：系统中断。原因码在 userInfo 里，记下来。
                        let code = (error as NSError).userInfo[NSURLErrorBackgroundTaskCancelledReasonKey] as? Int
                        let reason: String
                        switch code {
                        case NSURLErrorCancelledReasonUserForceQuitApplication: reason = "App 被关闭"
                        case NSURLErrorCancelledReasonBackgroundUpdatesDisabled: reason = "系统关闭了后台刷新"
                        case NSURLErrorCancelledReasonInsufficientSystemResources: reason = "系统资源不足"
                        default: reason = "原因未知"
                        }
                        Self.log.error("upload \(id) cancelled by system: \(reason) code \(code ?? -1)")
                        failure = UploadStop.bySystem(reason)
                    }
                } else {
                    Self.log.error("upload \(id) failed: \(error.localizedDescription)")
                    failure = APIError.transport(error)
                }
                observer?.continuation.resume(throwing: failure)
            } else if let observer {
                if !(200..<300).contains(status) { Self.log.error("upload \(id) answered HTTP \(status)") }
                observer.continuation.resume(returning: (body, status))
            } else if (200..<300).contains(status) {
                // App 当时不在：把结果留下，等上传流程回来取。失败的不留，下次重新传。
                var saved = self.outcomes
                saved[String(key)] = Outcome(status: status, body: body, at: Date())
                self.outcomes = saved
            }
        }
    }

    nonisolated func urlSessionDidFinishEvents(forBackgroundURLSession session: URLSession) {
        DispatchQueue.main.async {
            let completion = self.completionHandler
            self.completionHandler = nil
            completion?()
        }
    }
}

/// 记住哪些素材已经在服务器上了（上传成功后服务器给的 upload_id），重试时直接用，不再传一遍。
enum UploadLedger {
    private static let store = "upload.confirmed.v1"
    private static let lifetime: TimeInterval = 12 * 3600

    /// 同一个账号下同一个文件（路径名 + 大小）算同一个素材。
    static func key(scope: String, file: URL, size: Int64) -> String {
        let text = "\(scope)|\(file.lastPathComponent)|\(size)"
        return SHA256.hash(data: Data(text.utf8)).map { String(format: "%02x", $0) }.joined()
    }

    private static func load() -> [String: [String: String]] {
        let saved = UserDefaults.standard.dictionary(forKey: store) as? [String: [String: String]] ?? [:]
        let now = Date().timeIntervalSince1970
        return saved.filter { now - (Double($0.value["at"] ?? "") ?? 0) < lifetime }
    }

    static func uploadID(for key: String) -> String? { load()[key]?["id"] }

    static func confirm(_ key: String, uploadID: String) {
        var saved = load()
        saved[key] = ["id": uploadID, "at": String(Date().timeIntervalSince1970)]
        UserDefaults.standard.set(saved, forKey: store)
    }

    static func forget(_ keys: [String]) {
        var saved = load()
        for key in keys { saved.removeValue(forKey: key) }
        UserDefaults.standard.set(saved, forKey: store)
    }
}

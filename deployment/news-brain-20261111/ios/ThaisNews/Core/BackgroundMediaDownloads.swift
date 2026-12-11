import Foundation
import UIKit

@MainActor
final class BackgroundMediaDownloads: NSObject, URLSessionDownloadDelegate {
    static let identifier = "com.thaichinese.newsvideo.offline-media"
    static let shared = BackgroundMediaDownloads()

    private struct Media: Codable, Equatable {
        let fileName: String
        let expectedBytes: Int
        let isWork: Bool?

        var destination: URL? {
            guard !fileName.isEmpty, fileName != ".", fileName != "..", !fileName.contains("/") else { return nil }
            let folder = isWork == true ? LocalStorage.workVideoFolder : LocalStorage.videoFolder
            return folder.appendingPathComponent(fileName)
        }

        init(fileName: String, expectedBytes: Int, isWork: Bool) {
            self.fileName = fileName
            self.expectedBytes = expectedBytes
            self.isWork = isWork ? true : nil
        }

        init?(_ task: URLSessionTask) {
            guard let description = task.taskDescription,
                  let value = try? JSONDecoder().decode(Self.self, from: Data(description.utf8)) else { return nil }
            self = value
        }
    }

    private struct Observer {
        let continuation: CheckedContinuation<Void, Error>
        let progress: @Sendable (Double) -> Void
    }

    private lazy var session: URLSession = {
        let configuration = URLSessionConfiguration.background(withIdentifier: Self.identifier)
        configuration.isDiscretionary = false
        configuration.sessionSendsLaunchEvents = true
        configuration.timeoutIntervalForRequest = 90
        configuration.timeoutIntervalForResource = 6 * 3600
        let queue = OperationQueue()
        queue.maxConcurrentOperationCount = 1
        return URLSession(configuration: configuration, delegate: self, delegateQueue: queue)
    }()
    private var observers: [Int: [UUID: Observer]] = [:]
    private var completionHandler: (() -> Void)?

    func cancel(to destination: URL) async {
        for task in await session.allTasks where Media(task)?.destination == destination {
            task.cancel()
        }
    }

    func reconnect(completion: @escaping () -> Void) {
        completionHandler = completion
        _ = session
    }

    func download(_ base: URLRequest, to destination: URL, expectedBytes: Int,
                  progress: @escaping @Sendable (Double) -> Void) async throws {
        let media = Media(fileName: destination.lastPathComponent, expectedBytes: expectedBytes,
                          isWork: destination.deletingLastPathComponent() == LocalStorage.workVideoFolder)
        guard destination == media.destination else {
            throw APIError.network("本机下载路径无效。")
        }
        let tasks = await session.allTasks
        for old in tasks where Media(old)?.destination == destination && Media(old) != media {
            old.cancel() // A superseded version must not overwrite the refreshed movie.
        }
        let size = (try? destination.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0
        if size > 0 && (expectedBytes <= 0 || size == expectedBytes) { return }

        var request = base
        request.timeoutInterval = 90
        request.cachePolicy = .reloadIgnoringLocalCacheData
        request.setValue("*/*", forHTTPHeaderField: "Accept")
        let existing = tasks.first { Media($0) == media && $0.state == .running }
        let task = existing ?? session.downloadTask(with: request)
        if existing == nil {
            task.taskDescription = String(decoding: try JSONEncoder().encode(media), as: UTF8.self)
        }
        let observerID = UUID()
        try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, Error>) in
                guard !Task.isCancelled else { continuation.resume(throwing: CancellationError()); return }
                observers[task.taskIdentifier, default: [:]][observerID] = Observer(continuation: continuation, progress: progress)
                progress(max(0, min(1, task.progress.fractionCompleted)))
                if existing == nil { task.resume() }
            }
        } onCancel: {
            Task { @MainActor in
                let observer = self.observers[task.taskIdentifier]?.removeValue(forKey: observerID)
                if self.observers[task.taskIdentifier]?.isEmpty == true { self.observers[task.taskIdentifier] = nil }
                observer?.continuation.resume(throwing: CancellationError())
                // The file can finish in the background and be reused on the next attempt.
            }
        }
    }

    nonisolated func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask,
                                didWriteData bytesWritten: Int64, totalBytesWritten: Int64,
                                totalBytesExpectedToWrite: Int64) {
        guard totalBytesExpectedToWrite > 0 else { return }
        let id = downloadTask.taskIdentifier
        let fraction = min(1, Double(totalBytesWritten) / Double(totalBytesExpectedToWrite))
        DispatchQueue.main.async { self.observers[id]?.values.forEach { $0.progress(fraction) } }
    }

    nonisolated func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask,
                                didFinishDownloadingTo location: URL) {
        let result = Result<Void, Error> {
            guard let media = Media(downloadTask), let destination = media.destination,
                  let response = downloadTask.response as? HTTPURLResponse else {
                throw APIError.network("无法读取下载结果。")
            }
            if media.isWork == true { try LocalStorage.prepareWorkVideoFolder() }
            try Transfer.storeDownload(location, response: response, to: destination,
                                       expectedBytes: media.expectedBytes)
            LocalStorage.touch(destination)
        }
        let id = downloadTask.taskIdentifier
        DispatchQueue.main.async {
            self.observers.removeValue(forKey: id)?.values.forEach { $0.continuation.resume(with: result) }
        }
    }

    nonisolated func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        guard let error else { return }
        let id = task.taskIdentifier
        DispatchQueue.main.async {
            self.observers.removeValue(forKey: id)?.values.forEach {
                $0.continuation.resume(throwing: APIError.transport(error))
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

final class MediaDownloadAppDelegate: NSObject, UIApplicationDelegate {
    @MainActor static let appSession = AppSession()

    func application(_ application: UIApplication,
                     didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil) -> Bool {
        // 上次在后台传完的素材，结果要等这个会话建起来才送得回来。
        BackgroundUploads.shared.warmUp()
        return true
    }

    func application(_ application: UIApplication, handleEventsForBackgroundURLSession identifier: String,
                     completionHandler: @escaping () -> Void) {
        if identifier == BackgroundMediaDownloads.identifier {
            BackgroundMediaDownloads.shared.reconnect(completion: completionHandler)
        } else if identifier == BackgroundUploads.identifier {
            BackgroundUploads.shared.reconnect(completion: completionHandler)
            WorksQueue.shared.resume(session: Self.appSession)
        } else {
            completionHandler()
        }
    }
}

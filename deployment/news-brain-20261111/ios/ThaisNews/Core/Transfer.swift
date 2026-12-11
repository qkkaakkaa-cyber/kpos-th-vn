import Foundation

/// File uploads/downloads with progress, for materials and finished videos.
final class Transfer: NSObject, @unchecked Sendable {
    private static let downloads = DownloadPool()
    private static let workPartSize = 2 * 1024 * 1024
    static let workUploadPartBytes: Int64 = 48 * 1024 * 1024
    private static let session: URLSession = {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 45
        configuration.timeoutIntervalForResource = 600
        configuration.waitsForConnectivity = false
        return URLSession(configuration: configuration)
    }()
    private static let rangeSession: URLSession = {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 18
        configuration.timeoutIntervalForResource = 35
        configuration.waitsForConnectivity = false
        return URLSession(configuration: configuration)
    }()
    private static let uploadSession: URLSession = {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 45
        configuration.timeoutIntervalForResource = 600
        configuration.waitsForConnectivity = true
        return URLSession(configuration: configuration)
    }()
    private let lock = NSLock()
    private var cancelled = false
    private var activeTask: URLSessionTask?
    private var observation: NSKeyValueObservation?

    deinit { observation?.invalidate() }

    /// Upload one file as multipart field "file"; returns the decoded response.
    /// 给了 `resumeKey` 时走系统后台传输：切后台、锁屏不会断，同一个 key 再来会接上或直接拿到结果。
    static func upload<T: Decodable>(_ fileURL: URL, filename: String, mimeType: String,
                                     request base: URLRequest, resumeKey: String? = nil,
                                     lookupReceipt: (@MainActor () async -> Data?)? = nil,
                                     retryIfStalledAtStart: Bool = false,
                                     progress: @escaping @Sendable (Double) -> Void) async throws -> T {
        let boundary = "Boundary-\(UUID().uuidString)"
        let body = try multipartBody(fileURL: fileURL, filename: filename, mimeType: mimeType, boundary: boundary)
        defer { try? FileManager.default.removeItem(at: body) }
        var request = base
        request.httpMethod = "POST"
        request.timeoutInterval = 600
        request.setValue("multipart/form-data; boundary=\(boundary)", forHTTPHeaderField: "Content-Type")
        if let resumeKey {
            let (data, status) = try await BackgroundUploads.shared.upload(bodyFile: body, request: request,
                                                                          key: resumeKey, lookupReceipt: lookupReceipt,
                                                                          retryIfStalledAtStart: retryIfStalledAtStart, progress: progress)
            guard (200..<300).contains(status) else { throw APIError.from(status: status, data: data) }
            do { return try API.decoder.decode(T.self, from: data) }
            catch { throw APIError.server("服务器返回的数据无法识别，请更新 App。") }
        }
        let transfer = Transfer()
        let (data, response) = try await transfer.runUpload(request, from: body, progress: progress)
        return try API.decode(data, response)
    }

    static func submitWork<Body: Encodable, Response: Decodable>(
        _ body: Body, api: API, key: String, retryIfStalledAtStart: Bool = false
    ) async throws -> Response {
        let file = FileManager.default.temporaryDirectory.appendingPathComponent("work-submit-\(UUID())")
        defer { try? FileManager.default.removeItem(at: file) }
        try API.encoder.encode(body).write(to: file, options: .completeFileProtectionUntilFirstUserAuthentication)
        var request = try api.request("POST", "/jobs/import", timeout: 180)
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        let (data, status) = try await BackgroundUploads.shared.upload(
            bodyFile: file, request: request, key: key, confirmationSeconds: 180,
            retryIfStalledAtStart: retryIfStalledAtStart, progress: { _ in }
        )
        guard (200..<300).contains(status) else { throw APIError.from(status: status, data: data) }
        do { return try API.decoder.decode(Response.self, from: data) }
        catch { throw APIError.server("服务器返回的数据无法识别，请更新 App。") }
    }

    private struct WorkPart: Codable {
        let offset: Int64
        let receipt: UploadResponse?
    }

    static func uploadWork(_ file: URL, size: Int64, filename: String, api: API, key: String,
                           material: Bool = false, retryIfStalledAtStart: Bool = false,
                           progress: @escaping @Sendable (Double) -> Void) async throws -> UploadResponse {
        let partLimit = workUploadPartBytes
        let path = "/uploads/\(material ? "material-parts" : "work-parts")/\(key)"
        var status: WorkPart = try await api.get(path, timeout: 15)
        let source = try FileHandle(forReadingFrom: file)
        defer { try? source.close() }
        while status.receipt == nil {
            try Task.checkCancellation()
            let offset = status.offset
            guard (0..<size).contains(offset), offset % partLimit == 0 else {
                throw APIError.server("服务器返回的上传位置无效。")
            }
            let length = min(partLimit, size - offset)
            try source.seek(toOffset: UInt64(offset))
            let part = FileManager.default.temporaryDirectory.appendingPathComponent("work-part-\(UUID())")
            defer { try? FileManager.default.removeItem(at: part) }
            try Data().write(to: part)
            let target = try FileHandle(forWritingTo: part)
            do {
                defer { try? target.close() }
                var remaining = Int(length)
                while remaining > 0 {
                    try Task.checkCancellation()
                    guard let data = try source.read(upToCount: min(remaining, 1024 * 1024)), !data.isEmpty else {
                        throw APIError.server("视频文件读取不完整，请重新选择。")
                    }
                    try target.write(contentsOf: data)
                    remaining -= data.count
                }
            }
            var request = try api.request("POST", path, timeout: 600)
            request.setValue(String(size), forHTTPHeaderField: "X-KPOS-Upload-Size")
            request.setValue(String(offset), forHTTPHeaderField: "X-KPOS-Upload-Offset")
            let end = offset + length
            status = try await upload(part, filename: filename, mimeType: "application/octet-stream",
                                      request: request, resumeKey: "\(material ? "material-" : "")\(key)-\(offset)", lookupReceipt: {
                guard let received: WorkPart = try? await api.get(path, timeout: 4),
                      received.receipt != nil || (end < size && received.offset >= end) else { return nil }
                return try? API.encoder.encode(received)
            }, retryIfStalledAtStart: retryIfStalledAtStart) { fraction in
                progress((Double(offset) + Double(length) * fraction) / Double(size))
            }
            guard status.receipt != nil || status.offset >= end else {
                throw APIError.server("服务器尚未确认收到分段，请重试。")
            }
        }
        guard let receipt = status.receipt else { throw APIError.server("服务器尚未确认收到视频，请重试。") }
        progress(1)
        return receipt
    }

    /// Download to `destination`, replacing any existing file.
    static func download(_ request: URLRequest, to destination: URL, expectedBytes: Int = 0,
                         inBackground: Bool = false, inParts: Bool = false, reuseComplete: Bool = false,
                         progress: @escaping @Sendable (Double) -> Void) async throws {
        let ticket = UUID()
        try Task.checkCancellation()
        let flight = await downloads.join(request, destination: destination, expectedBytes: expectedBytes,
                                          inBackground: inBackground, inParts: inParts && expectedBytes > 0,
                                          reuseComplete: reuseComplete,
                                          ticket: ticket, progress: progress)
        try await withTaskCancellationHandler {
            do {
                try await flight.value
                await downloads.leave(destination, ticket: ticket)
                try Task.checkCancellation()
            } catch {
                await downloads.leave(destination, ticket: ticket)
                throw error
            }
        } onCancel: {
            Task { await downloads.leave(destination, ticket: ticket) }
        }
    }

    static func cancelDownload(to destination: URL) async {
        await downloads.cancel(destination)
        await BackgroundMediaDownloads.shared.cancel(to: destination)
    }

    private struct WorkCheckpoint: Codable {
        let bytes: Int
        let offset: Int
        let etag: String
    }

    private struct RetriableWorkRange: Error {
        let error: APIError
    }

    /// Keep each verified range across cancellation or an App restart.
    fileprivate static func downloadInParts(_ base: URLRequest, to destination: URL, expectedBytes: Int,
                                            progress: @escaping @Sendable (Double) -> Void) async throws {
        guard expectedBytes > 0 else { throw APIError.network("连接中断，请重试。") }
        let manager = FileManager.default
        try manager.createDirectory(at: destination.deletingLastPathComponent(), withIntermediateDirectories: true)
        let temporary = destination.appendingPathExtension("partial")
        let savedState = destination.appendingPathExtension("partial-state")
        let existing = (try? Data(contentsOf: savedState)).flatMap { try? JSONDecoder().decode(WorkCheckpoint.self, from: $0) }
        let previousSize = (try? temporary.resourceValues(forKeys: [.fileSizeKey]))?.fileSize ?? 0
        let checkpoint = existing.flatMap { saved in
            saved.bytes == expectedBytes && saved.offset > 0 && saved.offset <= expectedBytes
                && saved.offset <= previousSize && !saved.etag.isEmpty && !saved.etag.hasPrefix("W/") ? saved : nil
        }
        func discardPartial() {
            try? manager.removeItem(at: savedState)
            try? manager.removeItem(at: temporary)
        }
        if checkpoint == nil {
            discardPartial()
            try Data().write(to: temporary)
        }
        let writer = try FileHandle(forWritingTo: temporary)
        defer { try? writer.close() }
        // If the App stopped just before promoting a complete partial file,
        // revalidate its version against the server before making it visible.
        var offset = min(checkpoint?.offset ?? 0, expectedBytes - 1)
        var etag = checkpoint?.etag
        try writer.truncate(atOffset: UInt64(offset))
        try writer.seek(toOffset: UInt64(offset))
        if offset > 0 { progress(Double(offset) / Double(expectedBytes)) }
        var partSize = workPartSize
        var failures = 0
        while offset < expectedBytes {
            try Task.checkCancellation()
            let end = min(offset + partSize, expectedBytes) - 1
            var request = base
            request.cachePolicy = .reloadIgnoringLocalCacheData
            request.timeoutInterval = 18
            request.setValue("bytes=\(offset)-\(end)", forHTTPHeaderField: "Range")
            request.setValue(etag, forHTTPHeaderField: "If-Range")
            request.setValue("identity", forHTTPHeaderField: "Accept-Encoding")

            let data: Data
            let http: HTTPURLResponse
            do {
                (data, http) = try await fetchPart(request, length: end - offset + 1)
                failures = 0
            } catch let retry as RetriableWorkRange {
                failures += 1
                guard failures < 3 else { throw retry.error }
                partSize = max(256 * 1024, partSize / 4)
                try await Task.sleep(for: .milliseconds(450))
                continue
            }
            if http.statusCode == 200 || http.statusCode == 416 {
                discardPartial()
                throw APIError.network("视频版本已更新，请重新打开作品后下载。")
            }
            guard http.statusCode == 206 else { throw APIError.from(status: http.statusCode, data: data) }
            guard http.value(forHTTPHeaderField: "Content-Range") == "bytes \(offset)-\(end)/\(expectedBytes)",
                  let stamp = http.value(forHTTPHeaderField: "ETag"), !stamp.hasPrefix("W/"),
                  etag == nil || etag == stamp else {
                discardPartial()
                throw APIError.network("分段与当前视频版本不符，请刷新作品后重试。")
            }
            etag = stamp
            try Task.checkCancellation()
            try writer.write(contentsOf: data)
            try writer.synchronize()
            offset = end + 1
            try JSONEncoder().encode(WorkCheckpoint(bytes: expectedBytes, offset: offset, etag: stamp))
                .write(to: savedState, options: .atomic)
            progress(Double(offset) / Double(expectedBytes))
        }
        try writer.close()
        try Task.checkCancellation()
        if manager.fileExists(atPath: destination.path) {
            _ = try manager.replaceItemAt(destination, withItemAt: temporary)
        } else {
            try manager.moveItem(at: temporary, to: destination)
        }
        try? manager.removeItem(at: savedState)
    }

    private static func fetchPart(_ request: URLRequest, length: Int) async throws -> (Data, HTTPURLResponse) {
        do {
            let (data, response) = try await rangeSession.data(for: request)
            guard let http = response as? HTTPURLResponse else {
                throw RetriableWorkRange(error: .network("服务器没有响应。"))
            }
            if http.statusCode == 206 && data.count != length {
                throw RetriableWorkRange(error: .network("视频分段未下载完整，可以从断点重试。"))
            }
            if [502, 503, 504].contains(http.statusCode) {
                throw RetriableWorkRange(error: APIError.from(status: http.statusCode, data: data))
            }
            return (data, http)
        } catch let error as URLError {
            try Task.checkCancellation()
            let failure = APIError.transport(error)
            if [.timedOut, .networkConnectionLost, .notConnectedToInternet, .cannotConnectToHost].contains(error.code) {
                throw RetriableWorkRange(error: failure)
            }
            throw failure
        }
    }

    private func cancel() {
        lock.lock()
        cancelled = true
        let task = activeTask
        lock.unlock()
        task?.cancel()
    }

    private func start(_ task: URLSessionTask, progress: @escaping @Sendable (Double) -> Void) {
        lock.lock()
        activeTask = task
        observation = task.progress.observe(\.fractionCompleted, options: [.new]) { value, _ in
            progress(max(0, min(1, value.fractionCompleted)))
        }
        let shouldCancel = cancelled
        lock.unlock()
        if shouldCancel { task.cancel() } else { task.resume() }
    }

    private func finish() {
        lock.lock()
        observation?.invalidate()
        observation = nil
        activeTask = nil
        lock.unlock()
    }

    private func runUpload(_ request: URLRequest, from body: URL,
                           progress: @escaping @Sendable (Double) -> Void) async throws -> (Data, URLResponse) {
        try await withTaskCancellationHandler {
        try await withCheckedThrowingContinuation { continuation in
            let task = Self.uploadSession.uploadTask(with: request, fromFile: body) { data, response, error in
                defer { self.finish() }
                if let error {
                    continuation.resume(throwing: APIError.transport(error))
                } else if let response {
                    continuation.resume(returning: (data ?? Data(), response))
                } else {
                    continuation.resume(throwing: APIError.network("服务器没有响应。"))
                }
            }
            start(task, progress: progress)
        }
        } onCancel: { self.cancel() }
    }

    fileprivate func runDownload(_ base: URLRequest, to destination: URL, expectedBytes: Int,
                             progress: @escaping @Sendable (Double) -> Void) async throws {
        var request = base
        request.timeoutInterval = 45
        request.cachePolicy = .reloadIgnoringLocalCacheData
        request.setValue("*/*", forHTTPHeaderField: "Accept")
        try await withTaskCancellationHandler {
        try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, Error>) in
            let task = Self.session.downloadTask(with: request) { location, response, error in
                defer { self.finish() }
                if let error {
                    continuation.resume(throwing: APIError.transport(error))
                    return
                }
                guard let location, let http = response as? HTTPURLResponse else {
                    continuation.resume(throwing: APIError.network("服务器没有响应。"))
                    return
                }
                continuation.resume(with: Result {
                    try Self.storeDownload(location, response: http, to: destination, expectedBytes: expectedBytes)
                })
            }
            start(task, progress: progress)
        }
        } onCancel: { self.cancel() }
    }

    static func storeDownload(_ location: URL, response: HTTPURLResponse, to destination: URL,
                              expectedBytes: Int) throws {
        guard response.statusCode == 200 || response.statusCode == 206 else {
            let data = (try? FileHandle(forReadingFrom: location).read(upToCount: 64 * 1024)) ?? Data()
            throw APIError.from(status: response.statusCode, data: data)
        }
        let size = try location.resourceValues(forKeys: [.fileSizeKey]).fileSize ?? 0
        let expected: Int64
        if response.statusCode == 206 {
            // A resumed download can report the final range even when URLSession
            // has assembled the full file. Content-Length then only covers that range.
            guard let contentRange = response.value(forHTTPHeaderField: "Content-Range"),
                  let total = contentRange.split(separator: "/").last.flatMap({ Int64($0) }),
                  total > 0, expectedBytes <= 0 || Int64(expectedBytes) == total else {
                throw APIError.network("媒体文件下载不完整，请重试。")
            }
            expected = total
        } else {
            expected = expectedBytes > 0 ? Int64(expectedBytes) : response.expectedContentLength
        }
        guard size > 0, expected <= 0 || Int64(size) == expected else {
            throw APIError.network("媒体文件下载不完整，请重试。")
        }
        let mime = response.mimeType ?? ""
        let zip = destination.pathExtension.lowercased() == "zip" && mime == "application/zip"
        guard mime.hasPrefix("video/") || mime.hasPrefix("image/") || mime == "application/octet-stream" || zip else {
            throw APIError.network("服务器没有返回有效的媒体文件，请重试。")
        }
        let manager = FileManager.default
        do {
            try manager.createDirectory(at: destination.deletingLastPathComponent(), withIntermediateDirectories: true)
            if manager.fileExists(atPath: destination.path) {
                _ = try manager.replaceItemAt(destination, withItemAt: location)
            } else {
                try manager.moveItem(at: location, to: destination)
            }
        } catch {
            throw APIError.network("文件保存失败：请检查手机可用空间。")
        }
    }

    private static func multipartBody(fileURL: URL, filename: String, mimeType: String,
                                      boundary: String) throws -> URL {
        let output = FileManager.default.temporaryDirectory
            .appendingPathComponent("upload-\(UUID().uuidString).body")
        FileManager.default.createFile(atPath: output.path, contents: nil)
        let writer = try FileHandle(forWritingTo: output)
        defer { try? writer.close() }
        let header = "--\(boundary)\r\n"
            + "Content-Disposition: form-data; name=\"file\"; filename=\"\(filename)\"\r\n"
            + "Content-Type: \(mimeType)\r\n\r\n"
        try writer.write(contentsOf: Data(header.utf8))
        let reader = try FileHandle(forReadingFrom: fileURL)
        defer { try? reader.close() }
        while let chunk = try reader.read(upToCount: 1 << 20), !chunk.isEmpty {
            try writer.write(contentsOf: chunk)
        }
        try writer.write(contentsOf: Data("\r\n--\(boundary)--\r\n".utf8))
        return output
    }
}

/// A detail view can be recreated while a transfer is running. Share its request,
/// and detach the progress listener when its consumer leaves.
private actor DownloadPool {
    struct Flight {
        let id: UUID
        let task: Task<Void, Error>
        let inBackground: Bool
        let expectedBytes: Int
        let inParts: Bool
        var listeners: [UUID: @Sendable (Double) -> Void]
        var fraction: Double = 0
    }
    private var flights: [URL: Flight] = [:]
    private var retiring: [URL: (id: UUID, task: Task<Void, Error>)] = [:]

    func join(_ request: URLRequest, destination: URL, expectedBytes: Int, inBackground: Bool,
              inParts: Bool, reuseComplete: Bool, ticket: UUID,
              progress: @escaping @Sendable (Double) -> Void) -> Task<Void, Error> {
        if var flight = flights[destination], flight.expectedBytes == expectedBytes, flight.inParts == inParts {
            flight.listeners[ticket] = progress
            flights[destination] = flight
            progress(flight.fraction)
            return flight.task
        }
        cancel(destination)
        let previous = retiring[destination]?.task
        let task = Task {
            defer { self.finished(destination, id: ticket) }
            if let previous { _ = await previous.result }
            try Task.checkCancellation()
            // A prefetch can complete between the view's cache check and joining this actor.
            if reuseComplete, expectedBytes > 0, LocalStorage.freshWorkVideo(destination),
               (try? destination.resourceValues(forKeys: [.fileSizeKey]).fileSize) == expectedBytes {
                progress(1)
                return
            }
            let onProgress: @Sendable (Double) -> Void = { fraction in
                Task { await self.report(destination, id: ticket, fraction: fraction) }
            }
            if inParts {
                await BackgroundMediaDownloads.shared.cancel(to: destination)
                try await Transfer.downloadInParts(request, to: destination, expectedBytes: expectedBytes,
                                                   progress: onProgress)
            } else if inBackground {
                try await BackgroundMediaDownloads.shared.download(request, to: destination,
                                                                   expectedBytes: expectedBytes, progress: onProgress)
            } else {
                try await Transfer().runDownload(request, to: destination, expectedBytes: expectedBytes,
                                                 progress: onProgress)
            }
        }
        flights[destination] = Flight(id: ticket, task: task, inBackground: inBackground && !inParts,
                                      expectedBytes: expectedBytes, inParts: inParts, listeners: [ticket: progress])
        return task
    }

    func cancel(_ destination: URL) {
        if let flight = flights.removeValue(forKey: destination) {
            retiring[destination] = (flight.id, flight.task)
            flight.task.cancel()
        }
    }

    func leave(_ destination: URL, ticket: UUID) {
        guard var flight = flights[destination], flight.listeners.removeValue(forKey: ticket) != nil else {
            return
        }
        if flight.listeners.isEmpty && !flight.inBackground {
            cancel(destination)
        } else { flights[destination] = flight }
    }

    private func finished(_ destination: URL, id: UUID) {
        if flights[destination]?.id == id { flights.removeValue(forKey: destination) }
        if retiring[destination]?.id == id { retiring.removeValue(forKey: destination) }
    }

    private func report(_ destination: URL, id: UUID, fraction: Double) {
        guard var flight = flights[destination], flight.id == id else { return }
        flight.fraction = max(flight.fraction, fraction)
        flights[destination] = flight
        for callback in flight.listeners.values { callback(flight.fraction) }
    }
}

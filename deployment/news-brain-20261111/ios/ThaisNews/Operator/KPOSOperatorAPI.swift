import Foundation

/// Uses the current App session for operator requests and private video transfers.
actor KPOSOperatorAPI: OperatorAPI {
    private let client: API
    private let onUnauthorized: @MainActor @Sendable () -> Void
    private let cacheID = UUID().uuidString

    init(client: API, onUnauthorized: @escaping @MainActor @Sendable () -> Void) {
        self.client = client
        self.onUnauthorized = onUnauthorized
    }

    private func translated(_ error: Error) async -> OperatorError {
        if let typed = error as? OperatorError { return typed }
        if (error as? APIError)?.isUnauthorized == true { await onUnauthorized() }
        return .generic
    }

    private func read<T: Decodable>(_ path: String) async throws -> T {
        do {
            let (data, response) = try await client.sendResponse(client.request("GET", path))
            return try Self.decode(data, response)
        } catch { throw await translated(error) }
    }

    private func write<T: Decodable, Body: Encodable>(
        _ method: String, _ path: String, _ body: Body
    ) async throws -> T {
        do {
            var request = try client.request(method, path)
            let encoder = JSONEncoder()
            encoder.keyEncodingStrategy = .convertToSnakeCase
            encoder.dateEncodingStrategy = .iso8601
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = try encoder.encode(body)
            let (data, response) = try await client.sendResponse(request)
            return try Self.decode(data, response)
        } catch { throw await translated(error) }
    }

    private static func decode<T: Decodable>(_ data: Data, _ response: URLResponse) throws -> T {
        guard let http = response as? HTTPURLResponse else { throw OperatorError.generic }
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        decoder.dateDecodingStrategy = .iso8601
        guard (200..<300).contains(http.statusCode) else {
            if http.statusCode != 401, let error = try? decoder.decode(OperatorError.self, from: data) {
                throw error
            }
            throw APIError.from(status: http.statusCode, data: data)
        }
        return try decoder.decode(T.self, from: data)
    }

    private func workPath(_ id: String) throws -> String {
        guard let uuid = UUID(uuidString: id) else { throw OperatorError.generic }
        return "/operator/works/" + uuid.uuidString.lowercased()
    }

    private func publishPath(_ id: String, _ publishID: String) throws -> String {
        guard publishID.range(of: "^[0-9a-f]{32}$", options: .regularExpression) != nil else {
            throw OperatorError.generic
        }
        return try workPath(id) + "/publishes/" + publishID
    }

    func me() async throws -> OperatorProfile {
        struct Response: Decodable { let user: OperatorProfile }
        let response: Response = try await read("/me")
        return response.user
    }

    func setLanguage(_ language: AppLanguage) async throws {
        struct Body: Codable { let language: AppLanguage }
        let _: Body = try await write("PUT", "/me/settings", Body(language: language))
    }

    func works() async throws -> [OperatorWork] {
        try await read("/operator/works")
    }

    func platforms() async throws -> [PublishPlatform] {
        try await read("/operator/platforms")
    }

    func approve(workID: String, checks: [Bool]) async throws {
        struct Body: Encodable { let checks: [Bool] }
        let _: OKResponse = try await write("POST", workPath(workID) + "/approve", Body(checks: checks))
    }

    func reject(workID: String, reasons: [Int], note: String) async throws {
        struct Body: Encodable { let reasons: [Int]; let note: String }
        let _: OKResponse = try await write("POST", workPath(workID) + "/reject", Body(reasons: reasons, note: note))
    }

    func publish(workID: String, platforms: [String], caption: String, scheduleAt: Date?) async throws {
        struct Body: Encodable { let platforms: [String]; let caption: String; let scheduleAt: Date? }
        let _: OKResponse = try await write("POST", workPath(workID) + "/publish",
                                           Body(platforms: platforms, caption: caption, scheduleAt: scheduleAt))
    }

    func cancelPublish(workID: String, publishID: String) async throws {
        let _: OKResponse = try await write("POST", publishPath(workID, publishID) + "/cancel", EmptyBody())
    }

    func retryPublish(workID: String, publishID: String) async throws {
        let _: OKResponse = try await write("POST", publishPath(workID, publishID) + "/retry", EmptyBody())
    }

    func markManualDone(workID: String, publishID: String, link: String) async throws {
        struct Body: Encodable { let link: String }
        let _: OKResponse = try await write("POST", publishPath(workID, publishID) + "/mark-done", Body(link: link))
    }

    func videoURL(workID: String) async throws -> URL? {
        do {
            let path = try workPath(workID)
            let output = LocalStorage.tempFolder.appendingPathComponent("operator-\(cacheID)-\(workID).mp4")
            if !FileManager.default.fileExists(atPath: output.path) {
                // Share an actual local MP4. The session token stays in the request header.
                try await Transfer.download(client.request("GET", path + "/video"), to: output) { _ in }
            }
            return output
        } catch { throw await translated(error) }
    }
}

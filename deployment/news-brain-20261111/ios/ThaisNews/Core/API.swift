import Foundation
import CryptoKit

enum APIError: LocalizedError {
    case unauthorized(String)
    case sessionReplaced(String)
    case server(String)
    case network(String)
    case cancelled
    case similarWork(WorkSimilarityCheck)

    var errorDescription: String? {
        switch self {
        case .unauthorized(let message), .sessionReplaced(let message), .server(let message), .network(let message):
            return message
        case .cancelled:
            return "已取消。"
        case .similarWork(let check):
            return "作品与已有成片相似：\(check.message)，需要确认是否继续上传。"
        }
    }

    var isUnauthorized: Bool {
        switch self {
        case .unauthorized, .sessionReplaced: return true
        default: return false
        }
    }

    static func transport(_ error: Error) -> APIError {
        if error is CancellationError { return .cancelled }
        if let urlError = error as? URLError {
            switch urlError.code {
            case .notConnectedToInternet:
                return .network("网络未连接，请检查网络后重试。")
            case .networkConnectionLost:
                return .network("连接中断，请重试。")
            case .timedOut:
                return .network("连接服务器超时，请稍后重试。")
            case .cancelled:
                return .cancelled
            default:
                break
            }
        }
        return .network("无法连接服务器，请检查网络或服务器地址。")
    }

    static func from(status: Int, data: Data) -> APIError {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        if let body = try? decoder.decode(ErrorBody.self, from: data) {
            if status == 401, body.code == "session_replaced" { return .sessionReplaced(body.error) }
            if status == 409, body.code == "work_similarity_confirmation_required",
               let check = body.similarity, check.valid { return .similarWork(check) }
            return status == 401 ? .unauthorized(body.error) : .server(body.error)
        }
        if status == 401 { return .unauthorized("登录已过期，请重新登录。") }
        // 网关报的 502/503/504 是服务器正在重启或太忙，过一会儿就好，和断网一样可以重试。
        if [502, 503, 504].contains(status) {
            return .network("服务器暂时不可用（\(status)），可能正在重启或太忙。请稍后重试。")
        }
        if status == 404 || status == 405 { return .server(AppEdition.staffOrPublic("服务器还没有开通 App 接口，请联系管理员部署。", "这个功能暂时不可用，请稍后再试。")) }
        if status == 413 { return .server("文件太大，服务器拒收。请压缩后再上传。") }
        return .server("服务器暂时出错（\(status)），请稍后重试。")
    }
}

/// Stateless request builder; AppSession hands out one with the current token.
struct API {
    static let prefix = "/api/mobile/v1"
    static let sharedServer = "https://kpos.com"
    static let thailandServer = "https://thais.com/kpos-th"

    static func isSharedServer(_ address: String) -> Bool {
        guard let parts = URLComponents(string: address),
              let scheme = parts.scheme?.lowercased(), ["http", "https"].contains(scheme),
              let host = parts.host?.lowercased(), ["kpos.com", "www.kpos.com"].contains(host),
              parts.path.isEmpty || parts.path == "/",
              parts.user == nil, parts.password == nil, parts.port == nil,
              parts.query == nil, parts.fragment == nil else { return false }
        return true
    }

    static func routedServer(_ address: String, for newsroom: Newsroom?) -> String {
        if newsroom == .thailand && isSharedServer(address) { return thailandServer }
        return address
    }

    let server: String
    let token: String?

    static let decoder: JSONDecoder = {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return decoder
    }()

    static let encoder: JSONEncoder = {
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        return encoder
    }()

    func url(_ path: String, query: [URLQueryItem] = []) throws -> URL {
        var base = server.trimmingCharacters(in: .whitespacesAndNewlines)
        while base.hasSuffix("/") { base.removeLast() }
        if !base.lowercased().hasPrefix("http") { base = "https://" + base }
        guard var components = URLComponents(string: base + API.prefix + path),
              components.host?.isEmpty == false else {
            throw APIError.network("服务器地址不正确。")
        }
        if !query.isEmpty { components.queryItems = query }
        guard let url = components.url else { throw APIError.network("服务器地址不正确。") }
        return url
    }

    func publicPage(_ path: String, for newsroom: Newsroom) throws -> URL {
        if newsroom == .vietnam, Self.isSharedServer(server),
           let page = URLComponents(string: path)?.path,
           ["/privacy", "/support"].contains(page),
           let regionalURL = URL(string: Self.sharedServer + "/vn" + page) {
            return regionalURL
        }
        return try url(path)
    }

    func request(_ method: String, _ path: String, query: [URLQueryItem] = [],
                 timeout: TimeInterval = 60) throws -> URLRequest {
        var request = URLRequest(url: try url(path, query: query))
        request.httpMethod = method
        request.cachePolicy = .reloadIgnoringLocalCacheData
        request.setValue("no-cache", forHTTPHeaderField: "Cache-Control")
        request.timeoutInterval = timeout
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.setValue("1", forHTTPHeaderField: "X-KPOS-Staff-Names")
        if let token {
            request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        }
        return request
    }

    func get<T: Decodable>(_ path: String, query: [URLQueryItem] = [],
                          timeout: TimeInterval = 60, retryOnConnectionFailure: Bool = false,
                          session: URLSession = .shared) async throws -> T {
        let primary = try request("GET", path, query: query, timeout: timeout)
        if server == Self.thailandServer, path == "/works" || path.hasPrefix("/works/"),
           let alternate = otherThailandRoute {
            return try await read(primary, then: alternate, path: path, query: query, session: session)
        }
        return try await send(primary, retryOnConnectionFailure: retryOnConnectionFailure, session: session)
    }

    func thailandJobHistory(session: URLSession = .shared) async throws -> JobsResponse {
        let primary = try request("GET", "/jobs", timeout: 8)
        return try await read(primary, then: server == Self.thailandServer ? otherThailandRoute ?? self : self,
                              path: "/jobs", session: session)
    }

    var otherThailandRoute: API? {
        switch server {
        case Self.thailandServer: return API(server: Self.sharedServer, token: token)
        case Self.sharedServer: return API(server: Self.thailandServer, token: token)
        default: return nil
        }
    }

    private func read<T: Decodable>(_ primary: URLRequest, then alternate: API, path: String,
                                    query: [URLQueryItem] = [], session: URLSession) async throws -> T {
        do {
            return try await send(primary, session: session)
        } catch let error as APIError {
            guard case .network = error else { throw error }
            try await Task.sleep(for: .milliseconds(300))
            let retry = try alternate.request("GET", path, query: query, timeout: primary.timeoutInterval)
            do {
                return try await alternate.send(retry, session: session)
            } catch let retryError as APIError where retryError.isUnauthorized && alternate.server != server {
                // Only the account's configured host can invalidate its login.
                throw error
            }
        }
    }

    // Check reachability before starting a background upload that otherwise waits for connectivity.
    func availableThailandUploadRoute(session: URLSession = .shared) async throws -> API {
        guard let alternate = otherThailandRoute else { return self }
        do {
            try await checkHealth(timeout: 6, session: session)
            return self
        } catch APIError.network {
            try Task.checkCancellation()
            try await alternate.checkHealth(timeout: 8, session: session)
            return alternate
        }
    }

    private func checkHealth(timeout: TimeInterval, session: URLSession) async throws {
        struct Health: Decodable { let ok: Bool; let service: String }
        let anonymous = API(server: server, token: nil)
        let request = try anonymous.request("GET", "/health", timeout: timeout)
        let response: Health = try await anonymous.send(request, session: session)
        guard response.ok, response.service == "thais-news-mobile" else {
            throw APIError.network("服务器暂时不可用，请稍后重试。")
        }
    }

    func post<T: Decodable, Body: Encodable>(_ path: String, _ body: Body, timeout: TimeInterval = 60) async throws -> T {
        try await write("POST", path, body, timeout: timeout)
    }

    func put<T: Decodable, Body: Encodable>(_ path: String, _ body: Body) async throws -> T {
        try await write("PUT", path, body)
    }

    private func write<T: Decodable, Body: Encodable>(_ method: String, _ path: String, _ body: Body, timeout: TimeInterval = 60) async throws -> T {
        var request = try request(method, path, timeout: timeout)
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try API.encoder.encode(body)
        return try await send(request)
    }

    func optionsSnapshot() async throws -> (Options, Data) {
        do {
            let (data, response) = try await URLSession.shared.data(for: request("GET", "/options", timeout: 20))
            let options: Options = try Self.decode(data, response)
            return (options, data)
        } catch let error as APIError { throw error }
        catch { throw APIError.transport(error) }
    }

    func voicePreview(voice: String, rate: Double) async throws -> Data {
        struct Body: Encodable {
            let voice: String
            let voiceRate: Double
        }
        var request = try request("POST", "/options/voice-preview")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue("audio/mpeg", forHTTPHeaderField: "Accept")
        request.httpBody = try API.encoder.encode(Body(voice: voice, voiceRate: rate))
        let (data, response) = try await URLSession.shared.data(for: request)
        guard let http = response as? HTTPURLResponse else {
            throw APIError.network("服务器没有响应。")
        }
        guard (200..<300).contains(http.statusCode) else {
            throw APIError.from(status: http.statusCode, data: data)
        }
        return data
    }

    func send<T: Decodable>(_ request: URLRequest, retryOnConnectionFailure: Bool = false,
                            session: URLSession = .shared) async throws -> T {
        let (data, response) = try await sendResponse(request, retryOnConnectionFailure: retryOnConnectionFailure,
                                                      session: session)
        return try Self.decode(data, response)
    }

    func sendResponse(_ request: URLRequest, retryOnConnectionFailure: Bool = false,
                      session: URLSession = .shared) async throws -> (Data, URLResponse) {
        do {
            return try await session.data(for: request)
        } catch let error as URLError where retryOnConnectionFailure &&
            [.networkConnectionLost, .notConnectedToInternet, .timedOut].contains(error.code) {
            try await Task.sleep(for: .seconds(1))
            do {
                return try await session.data(for: request)
            } catch {
                throw APIError.transport(error)
            }
        } catch {
            throw APIError.transport(error)
        }
    }

    static func decode<T: Decodable>(_ data: Data, _ response: URLResponse) throws -> T {
        guard let http = response as? HTTPURLResponse else {
            throw APIError.network("服务器没有响应。")
        }
        guard (200..<300).contains(http.statusCode) else {
            throw APIError.from(status: http.statusCode, data: data)
        }
        do {
            return try decoder.decode(T.self, from: data)
        } catch {
            let prefix = String(decoding: data.prefix(512), as: UTF8.self)
                .trimmingCharacters(in: .whitespacesAndNewlines.union(CharacterSet(charactersIn: "\u{FEFF}")))
            if http.mimeType?.lowercased() == "text/html" || prefix.hasPrefix("<") {
                throw APIError.server("服务器返回了网页，暂时无法读取数据。请稍后重试。")
            }
            throw APIError.server("服务器返回的数据格式不正确。请稍后重试。")
        }
    }
}


/// Last known UI configuration is scoped to the logged-in account and workspace.
enum WorkspaceOptionsCache {
    static var directory = URL.applicationSupportDirectory.appendingPathComponent("WorkspaceState", isDirectory: true)
    private static func file(_ scope: String, suffix: String) -> URL {
        let digest = SHA256.hash(data: Data(scope.utf8)).map { String(format: "%02x", $0) }.joined()
        return directory.appendingPathComponent(digest + suffix)
    }
    static func load<T: Decodable>(_ type: T.Type, scope: String, decoder: JSONDecoder) -> T? {
        guard let data = try? Data(contentsOf: file(scope, suffix: "-options.json")) else { return nil }
        return try? decoder.decode(type, from: data)
    }
    static func save(_ data: Data, scope: String) {
        write(data, scope: scope, suffix: "-options.json")
    }
    static func lastTab(scope: String) -> String? {
        guard let data = try? Data(contentsOf: file(scope, suffix: "-tab")),
              let tab = String(data: data, encoding: .utf8),
              ["news", "stories", "works", "upload", "jobs", "account"].contains(tab) else { return nil }
        return tab
    }
    static func saveTab(_ tab: String, scope: String) {
        guard ["news", "stories", "works", "upload", "jobs", "account"].contains(tab) else { return }
        write(Data(tab.utf8), scope: scope, suffix: "-tab")
    }
    static func worksEnabled(known: Bool?, newsroom: Newsroom, upload: Bool) -> Bool {
        known ?? (upload && (newsroom == .thailand || newsroom == .vietnam))
    }
    private static func write(_ data: Data, scope: String, suffix: String) {
        do {
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
            var excluded = directory; var values = URLResourceValues(); values.isExcludedFromBackup = true
            try excluded.setResourceValues(values)
            try data.write(to: file(scope, suffix: suffix), options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
        } catch { }
    }
}

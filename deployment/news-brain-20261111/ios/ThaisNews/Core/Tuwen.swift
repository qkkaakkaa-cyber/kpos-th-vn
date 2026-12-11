import Foundation
import UIKit

/// Polling with the same record ID is safe after a lost connection.
enum Tuwen {
    enum PollError: Error { case busy, unavailable }
    struct Result {
        let state: String
        let step: String
        let error: String
        let elapsed: Int
        var images: FoundImages?
        var story: StoryTimeline?
        var copy: ShareCopy?
        var hasContent: Bool { images != nil || story != nil || copy != nil }

        init<Value>(_ response: TuwenTask<Value>) {
            state = response.state
            step = response.step
            error = response.error
            elapsed = response.elapsed
        }
    }

    static func poll(_ api: API, _ record: TuwenRecord) async throws -> Result {
        var query = [URLQueryItem(name: "url", value: record.url),
                     URLQueryItem(name: "record_id", value: record.requestID.uuidString.lowercased())]
        if record.tool == .share { query.append(URLQueryItem(name: "format", value: record.format)) }
        if record.tool == .images, let url = record.facebookURL {
            query.append(URLQueryItem(name: "facebook_url", value: url))
        }
        let path = "/tuwen/" + (record.tool == .share ? "copy" : record.tool.rawValue)
        let request = try api.request("GET", path, query: query, timeout: 10)
        let data: Data
        let response: URLResponse
        do { (data, response) = try await URLSession.shared.data(for: request) }
        catch { throw APIError.transport(error) }
        if let http = response as? HTTPURLResponse {
            if http.statusCode == 429 { throw PollError.busy }
            if http.statusCode >= 500 { throw PollError.unavailable }
        }
        switch record.tool {
        case .share:
            let task: TuwenTask<ShareCopy> = try API.decode(data, response)
            var result = Result(task)
            result.copy = task.result
            return result
        case .images:
            let task: TuwenTask<FoundImages> = try API.decode(data, response)
            var result = Result(task)
            result.images = task.result
            return result
        case .story:
            let task: TuwenTask<StoryTimeline> = try API.decode(data, response)
            var result = Result(task)
            result.story = task.result
            return result
        }
    }
}

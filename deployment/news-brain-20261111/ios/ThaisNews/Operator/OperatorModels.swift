//
//  OperatorModels.swift
//  KPOS · 审核账户（操作员）
//
//  数据模型、平台配置、接口协议。字段名和服务端 app/services/operator_review.py 一致。
//

import Foundation
import SwiftUI

// MARK: - 语言

/// 界面语言。在个人中心设置，存到用户资料，不跟随系统语言。
enum AppLanguage: String, CaseIterable, Identifiable, Codable {
    case zh, th, my

    var id: String { rawValue }

    /// 用该语言自己的文字显示名字
    var nativeName: String {
        switch self {
        case .zh: return "中文"
        case .th: return "ไทย"
        case .my: return "မြန်မာ"
        }
    }

    var locale: Locale {
        switch self {
        case .zh: return Locale(identifier: "zh-Hans")
        case .th: return Locale(identifier: "th")
        case .my: return Locale(identifier: "my")
        }
    }

    /// 额外行距。泰语的声调、缅甸语的叠字比中文高，行距不够会上下相碰。
    var lineSpacing: CGFloat {
        switch self {
        case .zh: return 2
        case .th: return 5
        case .my: return 7
        }
    }
}

// MARK: - 作品

enum WorkType: String, Codable, CaseIterable, Identifiable {
    case flash, explain, deep

    var id: String { rawValue }

    /// 烧在成片上的标签文字，是内容，不翻译
    var tagText: String {
        switch self {
        case .flash: return "THAIS快讯"
        case .explain: return "1分钟看懂"
        case .deep: return "深度解析"
        }
    }

    /// 片型允许的时长范围（秒），取自《视频片型规则》
    var secondsRange: ClosedRange<Int> {
        switch self {
        case .flash: return 30...60
        case .explain: return 0...60
        case .deep: return 100...180
        }
    }

    var tagBackground: Color {
        switch self {
        case .flash: return Color(red: 0.784, green: 0.063, blue: 0.180)
        case .explain: return Color(red: 0.961, green: 0.769, blue: 0.0)
        case .deep: return Color(red: 0.114, green: 0.373, blue: 0.761)
        }
    }

    var tagForeground: Color {
        self == .explain ? Color(red: 0.165, green: 0.129, blue: 0.0) : .white
    }
}

enum WorkStatus: String, Codable, CaseIterable, Identifiable {
    case pending, approved, published, rejected
    var id: String { rawValue }
}

enum PublishState: String, Codable {
    case queued, scheduled, done, failed, manual
}

struct PublishRecord: Identifiable, Codable, Hashable {
    let id: String
    let platform: String
    var state: PublishState
    /// 已发布时间或定时时间
    var at: Date?
    var link: String
}

struct OperatorWork: Identifiable, Codable, Hashable {
    let id: String
    var title: String
    var type: WorkType
    /// 成片上是否带片型标签（非新闻、政治类的快讯不带）
    var labeled: Bool
    var uploader: String
    var uploadedAt: Date
    var seconds: Int
    var status: WorkStatus
    var caption: String
    /// 退回原因的序号，对应文字表里的 rejectReasons
    var rejectReasons: [Int]
    var rejectNote: String
    var publishes: [PublishRecord]
}

struct OperatorProfile: Codable {
    var name: String
    var language: AppLanguage?
}

// MARK: - 平台通道

enum ChannelMode: String, Codable { case auto, manual }

struct PublishPlatform: Identifiable, Hashable, Codable {
    let id: String
    let mode: ChannelMode
    /// 平台的视频时长上限（秒）
    let maxSeconds: Int?

    /// 正式接入后建议改成从服务端取，这样换通道不用发新版本。
    /// X 的 140 秒未核实，上线前确认。
    static let all: [PublishPlatform] = [
        .init(id: "facebook", mode: .auto, maxSeconds: nil),
        .init(id: "youtube", mode: .auto, maxSeconds: nil),
        .init(id: "tiktok", mode: .auto, maxSeconds: nil),
        .init(id: "x", mode: .auto, maxSeconds: 140),
        .init(id: "kpos", mode: .auto, maxSeconds: nil),
        .init(id: "douyin", mode: .manual, maxSeconds: nil),
        .init(id: "kuaishou", mode: .manual, maxSeconds: nil),
        .init(id: "xhs", mode: .manual, maxSeconds: nil),
        .init(id: "channels", mode: .manual, maxSeconds: nil),
    ]
}

// MARK: - 错误

/// code 和服务端 OperatorError.code 一致，界面用 "err.<code>" 取对应语言的文字。
struct OperatorError: Error, Equatable, Decodable {
    let code: String
    var params: [String: String] = [:]

    static let generic = OperatorError(code: "generic")
}

// MARK: - 接口

/// 审核账户用到的全部接口。用 App 现有的网络层实现这个协议即可，页面不用改。
protocol OperatorAPI {
    /// GET /me
    func me() async throws -> OperatorProfile
    /// PUT /me/settings  { language }
    func setLanguage(_ language: AppLanguage) async throws
    /// GET /operator/works
    func works() async throws -> [OperatorWork]
    func platforms() async throws -> [PublishPlatform]
    /// POST /operator/works/{id}/approve  { checks: [Bool] }
    func approve(workID: String, checks: [Bool]) async throws
    /// POST /operator/works/{id}/reject  { reasons: [Int], note }
    func reject(workID: String, reasons: [Int], note: String) async throws
    /// POST /operator/works/{id}/publish  { platforms, caption, schedule_at }
    func publish(workID: String, platforms: [String], caption: String, scheduleAt: Date?) async throws
    /// POST /operator/works/{id}/publishes/{pid}/cancel
    func cancelPublish(workID: String, publishID: String) async throws
    /// POST /operator/works/{id}/publishes/{pid}/retry
    func retryPublish(workID: String, publishID: String) async throws
    /// POST /operator/works/{id}/publishes/{pid}/mark-done  { link }
    func markManualDone(workID: String, publishID: String, link: String) async throws
    /// 成片地址，用于预览和下载
    func videoURL(workID: String) async throws -> URL?
}

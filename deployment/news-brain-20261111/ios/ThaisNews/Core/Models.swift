import Foundation

// Server JSON uses snake_case; API decodes with .convertFromSnakeCase.

struct User: Codable, Equatable {
    let employeeId: String
    let name: String
    let role: String
    var roles: [String]? = nil
    var workspace: String? = nil
    var features: Set<WorkspaceFeature>? = nil
    var singleDeviceLogin: Bool? = nil

    var isOperator: Bool { (roles ?? [role]).contains("operator") }
    /// 米卡快剪普通版账号：功能和员工版一样，但限次数、看不到员工专用内容。
    var isCreator: Bool { (roles ?? [role]).contains("creator") }

    var newsroom: Newsroom {
        if let workspace, let newsroom = Newsroom(rawValue: workspace) { return newsroom }
        return role == "admin" ? .thailand : (Newsroom(employeeCode: employeeId) ?? .thailand)
    }
}

enum WorkspaceFeature: String, Codable {
    case quick, deep, tuwen, upload
    case onsiteReview = "onsite_review"
    case unknown

    init(from decoder: Decoder) throws {
        let name = try decoder.singleValueContainer().decode(String.self)
        self = Self(rawValue: name) ?? .unknown
    }
}

enum Newsroom: String, CaseIterable {
    case thailand = "th", vietnam = "vn", malaysia = "my"

    func defaultNarrationRate(layout: String = "newsroom") -> Double? {
        switch self {
        case .thailand: 1.05
        case .vietnam: layout == "fullscreen" ? 1.0 : 1.05
        case .malaysia: nil
        }
    }

    var prefix: String {
        switch self {
        case .thailand: "66"
        case .vietnam: "84"
        case .malaysia: "60"
        }
    }

    init?(employeeCode: String) {
        let code = employeeCode.trimmingCharacters(in: .whitespacesAndNewlines).uppercased()
        let digits = code.hasPrefix("MK-") ? String(code.dropFirst(3)) : code
        guard let newsroom = Self.allCases.first(where: { digits.hasPrefix($0.prefix) }) else { return nil }
        self = newsroom
    }

    var brand: String {
        switch self {
        case .thailand: "泰国中文社"
        case .vietnam: "越南中文社"
        case .malaysia: "大马中文社"
        }
    }

    var sourceHost: String {
        switch self {
        case .thailand: "thais.com"
        case .vietnam: "yuenan.com"
        case .malaysia: "damanews.com"
        }
    }

    func homepageArticleURL(in input: String) -> String? {
        let text = input.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty,
              let detector = try? NSDataDetector(types: NSTextCheckingResult.CheckingType.link.rawValue)
        else { return nil }
        return detector.matches(in: text, range: NSRange(text.startIndex..., in: text))
            .compactMap(\.url)
            .first { url in
                guard let scheme = url.scheme?.lowercased(), ["http", "https"].contains(scheme),
                      let host = url.host?.lowercased(), url.user == nil, url.password == nil,
                      url.port == nil || url.port == 80 || url.port == 443 else { return false }
                if host == "mp.weixin.qq.com" {
                    return url.path.range(of: #"^/s(?:/[A-Za-z0-9_-]+)?/?$"#, options: .regularExpression) != nil
                }
                return (host == sourceHost || host == "www.\(sourceHost)") && !url.pathComponents.dropFirst().isEmpty
            }?.absoluteString
    }

    var fallbackFeatures: Set<WorkspaceFeature> {
        switch self {
        case .thailand: [.quick, .deep, .tuwen, .upload]
        case .vietnam: [.quick, .deep, .tuwen, .upload]
        case .malaysia: [.quick, .deep, .upload]
        }
    }

    func preferenceKey(_ name: String) -> String {
        self == .thailand ? "pref.\(name)" : "pref.\(rawValue).\(name)"
    }
}

struct LoginResponse: Decodable {
    let token: String
    let user: User
}

struct MeResponse: Decodable {
    let user: User
}

struct OKResponse: Decodable {
    let ok: Bool?
}

struct ErrorBody: Decodable {
    let error: String
    let code: String?
    let similarity: WorkSimilarityCheck?
}

struct VoiceOption: Decodable, Identifiable, Hashable {
    let id: String
    let provider: String
    let code: String
    let name: String
    let gender: String
    let description: String

    var title: String { "\(code) · \(name)" }
    var detail: String { [gender, description].filter { !$0.isEmpty }.joined(separator: " · ") }
}

struct ProviderOption: Decodable, Identifiable, Hashable {
    let id: String
    let name: String
    let ready: Bool
}

struct MusicOption: Decodable, Identifiable, Hashable {
    let id: String
    let name: String
}

struct VolumeRange: Decodable, Hashable {
    let defaultValue: Int
    let max: Int

    enum CodingKeys: String, CodingKey {
        case defaultValue = "default"
        case max
    }
}

struct UploadLimits: Decodable, Hashable {
    let files: Int
    let videoMb: Int
    let imageMb: Int
    let materialChars: Int
    let scriptChars: Int
    var videoChunkUpload: Bool? = nil
    var unrestrictedVideoSize: Bool? = nil
}

struct UploadLayout: Decodable, Identifiable {
    let id: String
    let name: String
    let available: Bool
    let description: String
    let reason: String?
}

struct ScriptStyleOption: Decodable, Identifiable {
    let id: String
    let label: String
    let reference: String?

    var title: String { id == "standard" ? "中文社标准" : label }

    var mediaReference: String? {
        if let reference, !reference.isEmpty { return reference }
        return Self.references[id]
    }

    private static let references = [
        "standard": "中文社编辑规范",
        "brief": "路透社 · 通讯社快讯",
        "explainer": "BBC News · 新闻解说",
        "timeline": "CNN · 实时报道",
        "qa": "美联社 · 问答解读",
        "highlights": "美联社 · 要点速览",
        "factcheck": "美联社 · 事实核查",
        "focus": "日经亚洲 · 专题分析",
        "scene": "BBC · 现场报道",
        "responses": "路透社 · 平衡报道"
    ]
}

struct CreativeStyle: Codable {
    let style: String
}

/// 口播方式（平稳播报、激情解说）。和文案风格分开选；旧服务器没有这一项，界面就不显示。
struct VoiceDeliveryOption: Decodable, Identifiable {
    let id: String
    let label: String
    let description: String?
}

struct VoiceRateRange: Decodable {
    let defaultValue: Double
    let min: Double
    let max: Double
    let step: Double

    private enum CodingKeys: String, CodingKey {
        case defaultValue = "default", min, max, step
    }

    init(from decoder: Decoder) throws {
        if let legacyDefault = try? decoder.singleValueContainer().decode(Double.self) {
            self.init(defaultValue: legacyDefault)
            return
        }
        let values = try decoder.container(keyedBy: CodingKeys.self)
        self.init(defaultValue: try values.decode(Double.self, forKey: .defaultValue),
                  min: try values.decode(Double.self, forKey: .min),
                  max: try values.decode(Double.self, forKey: .max),
                  step: try values.decode(Double.self, forKey: .step))
    }

    init(defaultValue: Double, min: Double = 0.8, max: Double = 1.5, step: Double = 0.05) {
        self.defaultValue = defaultValue
        self.min = min
        self.max = max
        self.step = step
    }

    func clamped(_ value: Double?) -> Double {
        Swift.min(max, Swift.max(min, value ?? defaultValue))
    }
}

struct Options: Decodable {
    let scriptStyles: [ScriptStyleOption]?
    let voiceDeliveries: [VoiceDeliveryOption]?
    let voiceRate: VoiceRateRange?
    let voiceRateControl: VoiceRateRange?
    let voicePreview: Bool?
    let newsBrain: Bool?
    var newsBrainEditor: Bool? = nil
    var facebookPublishing: Bool? = nil
    var postizPublishing: Bool? = nil
    let editorTools: Bool?
    let editorToolsAdvanced: Bool?
    let downloadTools: Bool?
    let deepGuidance: Bool?
    /// 服务器能做「1分钟看懂」。
    let briefVideo: Bool?
    /// 服务器能给快讯加「THAIS快讯」标签。
    let quickTitleTag: Bool?
    let quickVideoUpload: Bool?
    var articlePictureUpload: Bool? = nil
    let tuwenRecords: Bool?
    let processing: ProcessingNotice?
    let durations: [Int]
    let uploadDurations: [Int]
    let defaultDuration: Int
    let briefDurations: [Int]?
    let deepDurations: [Int]?
    let defaultDeepDuration: Int?
    let voices: [VoiceOption]
    let providers: [ProviderOption]
    let defaultVoice: String
    let music: [MusicOption]
    let defaultMusic: String
    let bgmVolume: VolumeRange
    let sourceVolume: VolumeRange
    var manualSourceIntroSeconds: Int? = nil
    let uploadLimits: UploadLimits
    let uploadLayouts: [UploadLayout]?
    /// 服务器认 /jobs/upload 的 idempotency_key 时为 true；旧服务器没有这一项。
    let uploadIdempotency: Bool?
    var manualUploadPreparation: Bool? = nil
    var oneClickSourceAudio: Bool? = nil
    var oneClickNarrationStyles: [ScriptStyleOption]? = nil
    var manualSubtitleTranslation: Bool? = nil
    var manualSubtitleLayouts: [UploadLayout]? = nil
    var uploadReceiptLookup: Bool? = nil
    var finishedWorkImport: Bool? = nil
    /// 服务器有「作品」（大家上传的成片列表）时为 true。
    var worksBoard: Bool? = nil
    var militaryUpdates: Bool? = nil
    var tuwenCover: Bool? = nil

    var speechRate: VoiceRateRange {
        voiceRateControl ?? voiceRate ?? VoiceRateRange(defaultValue: 1.05)
    }

    func durationChoices(deep: Bool = false, brief: Bool = false) -> [Int] {
        if brief { return briefDurations ?? [60] }
        if deep { return deepDurations ?? [180] }
        return uploadDurations
    }

    func durationDefault(deep: Bool = false, brief: Bool = false) -> Int {
        let durations = durationChoices(deep: deep, brief: brief)
        let preferred = deep && !brief ? (defaultDeepDuration ?? 180) : defaultDuration
        return durations.contains(preferred) ? preferred : (durations.first ?? preferred)
    }

    var defaultScriptStyle: String? {
        guard let scriptStyles, !scriptStyles.isEmpty else { return nil }
        return scriptStyles.first { $0.id == "standard" }?.id ?? scriptStyles.first?.id
    }

    /// 编辑没选口播方式时服务器会用的那一项：讲事件的稿子用激情解说，其余平稳播报。
    func defaultVoiceDelivery(for style: String?) -> String? {
        guard let voiceDeliveries, !voiceDeliveries.isEmpty else { return nil }
        let wanted = style == "story" ? "energetic" : "steady"
        return voiceDeliveries.first { $0.id == wanted }?.id ?? voiceDeliveries.first?.id
    }

    func voice(_ id: String) -> VoiceOption? { voices.first { $0.id == id } }
    func provider(_ id: String) -> ProviderOption? { providers.first { $0.id == id } }
}

struct FeedItem: Codable, Identifiable, Hashable {
    let title: String
    let url: String
    let date: String
    let media: String
    let topic: String
    let reason: String
    let tags: [String]?

    // Optional fields keep old feed responses compatible.
    let mediaCount: Int?
    let move: String?
    let moveBy: Int?
    let image: String?
    let chinese: Bool?
    var editedByTails: [String]? = nil
    var editingByTails: [String]? = nil

    var id: String { url }
    var displayMedia: String { NewsBrand.source(media, url: url) }
}

/// The original article, shown before deciding how to make the video.
struct ArticlePreview: Decodable {
    let quickTitleTagDefault: Bool?
    let url: String
    let title: String
    let source: String
    let date: String
    let chars: Int
    let paragraphs: [String]
    let images: [String]       // API paths, loaded with the login header
    let foreign: Bool
    let minimumArticleImages: Int?
    let editedByTails: [String]?
    var editingByTails: [String]? = nil

    var displaySource: String { NewsBrand.source(source, url: url) }
}

enum NewsBrand {
    static func source(_ source: String, url: String) -> String {
        let host = URL(string: url)?.host?.lowercased() ?? ""
        let ownHost = host.hasPrefix("www.") ? String(host.dropFirst(4)) : host
        return Newsroom.allCases.first(where: { $0.sourceHost == ownHost })?.brand ?? source
    }
}

/// The narration of a job, split into paragraphs.
struct JobScript: Decodable {
    let segments: [String]
    let chars: Int
    let seconds: Int
    let editable: Bool
    let ready: Bool
    let narrationTargetSeconds: Double?
    let canImprove: Bool?
}

struct ImproveScriptBody: Encodable {
    let segments: [String]
    let instruction: String
}

struct ImprovedJobScript: Decodable {
    let segments: [String]
}

struct RegenerationSettings: Codable {
    var voice: String
    var music: String
    var bgmVolume: Int
    var voiceDelivery: String?
    var voiceRate: Double?
    var sourceVolume: Int?
    var targetDuration: Int?
    var automaticDurationAvailable: Bool? = nil
}

struct RescriptBody: Encodable {
    let segments: [String]
    var generationSettings: RegenerationSettings? = nil
}

enum HomeNewsPeriod: Int, CaseIterable {
    case threeHours = 3
    case day = 24

    var title: String { "\(rawValue)小时" }
}

struct FeedSection: Codable, Identifiable {
    let id: String
    let name: String
    let items: [FeedItem]
    let error: String

    func published(in period: HomeNewsPeriod, through now: Date) -> FeedSection {
        let cutoff = now.addingTimeInterval(-TimeInterval(period.rawValue * 3600))
        let recent = items.filter { item in
            guard let date = JobTimestamp.parse(item.date) else { return false }
            return date >= cutoff && date <= now
        }
        return FeedSection(id: id, name: name, items: recent, error: error)
    }
}

struct FeedsResponse: Codable {
    let fetchedAt: String
    let sections: [FeedSection]

    func homeSections(showDeep: Bool, showThaiEntertainment: Bool) -> [FeedSection] {
        let categories = [
            ("recommended", "推荐"),
            ("latest", "最新"),
            ("huaren", "华人"),
            ("industry-investment", "产业与投资"),
            ("entertainment", "泰娱"),
            ("society", "社会"),
            ("deep", "深度"),
        ]
        return categories.compactMap { id, name in
            guard id != "deep" || showDeep, id != "entertainment" || showThaiEntertainment else { return nil }
            let section = sections.first { $0.id == id }
            if id == "industry-investment" { return section }
            return FeedSection(id: id, name: name, items: section?.items ?? [],
                               error: section?.error ?? "暂时无法读取\(name)，请下拉刷新。")
        }
    }
}

/// Display allocation for material upload and rendering in the same task.
enum UploadTaskProgress {
    static let transferEnd = 25
    static let renderStart = 30

    static func preparing(sent: Int64, total: Int64, submitting: Bool) -> Int {
        if submitting { return renderStart }
        guard total > 0 else { return 0 }
        let fraction = min(1, max(0, Double(sent) / Double(total)))
        return Int(fraction * Double(transferEnd))
    }

    static func rendering(_ progress: Int, complete: Bool) -> Int {
        if complete { return 100 }
        return renderStart + min(100, max(0, progress)) * (99 - renderStart) / 100
    }
}

enum JobTimestamp {
    static func parse(_ value: String) -> Date? {
        guard !value.isEmpty else { return nil }
        let parser = ISO8601DateFormatter()
        parser.formatOptions = [.withInternetDateTime]
        if let parsed = parser.date(from: value) { return parsed }
        parser.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return parser.date(from: value)
    }
}

struct AuthorDraft: Codable, Hashable {
    let title: String
    let script: String
    let confirmed: Bool
    var automatic: Bool? = nil
}

struct Job: Codable, Identifiable, Hashable {
    let id: String
    let state: String          // review / processing / complete / failed / cancelled
    let progress: Int
    let phase: String
    let error: String
    let title: String
    let publicationTitle: String
    var titleEditable: Bool? = nil
    let sourceUrl: String
    let uploaded: Bool
    let createdAt: String
    let hasVideo: Bool
    let hasCover: Bool
    let videoBytes: Int
    let canCancel: Bool
    let cancelRequested: Bool
    let logs: [String]?
    let deep: Bool?
    var brief: Bool? = nil
    let steps: [JobStep]?
    let scriptReady: Bool?
    let scriptEditable: Bool?
    let videoSavedToPhotos: Bool?
    let serverVideoDeleted: Bool?
    let videoExpiresAt: String?
    var failedStage: String? = nil
    var failedMaterialIndex: Int? = nil
    var uploadSubmissionId: String? = nil
    var replacesJobId: String? = nil
    var timings: JobTimings? = nil
    var finishedWork: Bool? = nil
    var inWorks: Bool? = nil
    var withdrawnFromWorks: Bool? = nil
    var canShareWorks: Bool? = nil
    var subtitleOnly: Bool? = nil
    var subtitleDraftState: String? = nil
    var coverRevision: String? = nil
    var coverOverlaySeconds: Double? = nil
    var videoCoverEmbedded: Bool? = nil
    var authorDraft: AuthorDraft? = nil
    var automationDraft: Bool? = nil
    var authorAbandoned: Bool? = nil
    var automationTakeoverName: String? = nil
    var automationTakeoverMine: Bool? = nil

    var needsAutomationTakeover: Bool { automationDraft == true && automationTakeoverMine != true }

    var isDeep: Bool { deep ?? false }
    var isBrief: Bool { brief ?? false }
    /// 这条成片的片型名字，和画面左上角的标签一致。
    var kindLabel: String {
        if finishedWork == true { return "已剪作品" }
        if subtitleOnly == true { return "字幕成片" }
        return CreatorWording.kind(isBrief ? "1分钟看懂" : (isDeep ? "深度解析" : (uploaded ? "手工剪辑" : "快讯")))
    }

    var isProcessing: Bool { state == "processing" }
    var awaitsSubtitleReview: Bool {
        subtitleOnly == true && isProcessing &&
            (subtitleDraftState == "ready" || phase == "字幕已生成，待校对")
    }
    var isComplete: Bool { state == "complete" }
    var isQueued: Bool { isProcessing && !cancelRequested && phase.contains("等待开始") }
    var isAwaitingUpload: Bool { isProcessing && phase.hasPrefix("等待素材上传") }

    var displayProgress: Int {
        guard uploaded else { return progress }
        return isAwaitingUpload ? 0 : UploadTaskProgress.rendering(isQueued ? 0 : progress, complete: isComplete)
    }

    var retentionText: String? {
        guard isComplete else { return nil }
        if serverVideoDeleted == true { return "成片已清除" }
        guard hasVideo, let expiry = JobTimestamp.parse(videoExpiresAt ?? "") else { return nil }
        let remaining = expiry.timeIntervalSinceNow
        if remaining <= 0 { return "已到保留期限" }
        if remaining < 86_400 { return "剩不到 1 天" }
        return "还剩 \(Int(ceil(remaining / 86_400))) 天"
    }

    var failedStageText: String? {
        switch failedStage {
        case "script": "口播文案"
        case "audio": "配音"
        case "subtitle": "字幕"
        case "materials": "素材检查或剪辑"
        case "video": "成片合成"
        case "scheduling": "排队"
        case "preflight": "制作参数"
        default: nil
        }
    }

    var displayTitle: String {
        if !title.isEmpty { return title }
        if uploaded { return kindLabel }
        if let host = URL(string: sourceUrl)?.host { return "正在识别新闻 · \(host)" }
        return "新闻视频"
    }

    var stateText: String {
        switch state {
        case "complete": return "已完成"
        case "review":
            if needsAutomationTakeover { return "待审核" }
            if authorDraft?.confirmed == true || phase == "稿件已确认，待生成视频" { return "稿件已确认" }
            return automationTakeoverMine == true ? "手工编辑中" : "待确认稿件"
        case "processing":
            if awaitsSubtitleReview { return "待校对字幕" }
            if isAwaitingUpload { return "等待素材上传" }
            if cancelRequested { return "正在终止…" }
            if isQueued { return "排队等待" }
            return phase.isEmpty ? "生成中 \(displayProgress)%" : phase
        case "cancelled": return authorAbandoned == true ? "已放弃" : "已终止"
        default: return "生成失败"
        }
    }
}

struct JobTimings: Codable, Hashable {
    struct Stage: Codable, Hashable {
        let stage: String
        let seconds: Double
    }
    let stages: [Stage]?
    let totalSeconds: Double?
    let submissionToMaterialsSeconds: Double?
    let receiptSeconds: Double?
    let narrationSeconds: Double?
    let titleSeconds: Double?

    var rows: [Stage] {
        let early: [(String, Double?)] = [("提交到收齐素材", submissionToMaterialsSeconds),
            ("素材回执", receiptSeconds), ("AI 口播", narrationSeconds), ("AI 标题", titleSeconds),
            ("服务器生成合计", totalSeconds)]
        return early.compactMap { name, value in value.map { Stage(stage: name, seconds: $0) } }
            + (stages ?? [])
    }
}

/// One visible step of a deep-mode job (research steps, then voice/subtitle/render).
struct JobStep: Codable, Hashable, Identifiable {
    let key: String
    let name: String
    let state: String      // pending / running / done / failed
    let detail: String

    var id: String { key }
}

struct JobsResponse: Decodable {
    let jobs: [Job]
}

struct UploadReceiptStatus: Decodable {
    let state: String
    let receipt: UploadResponse?
}

struct UploadResponse: Codable {
    let uploadId: String
    let kind: String
    let name: String
    var duration: Double? = nil
    var width: Int? = nil
    var height: Int? = nil
}

// MARK: - Request bodies (encoded with .convertToSnakeCase)

struct LoginBody: Encodable {
    var employeeId: String?
    var username: String?
    var password: String?
}

struct EmptyBody: Codable {}

struct CreateJobBody: Encodable {
    let url: String
    let duration: Int
    let voice: String
    let music: String
    let bgmVolume: Int
    let deep: Bool
    /// 1分钟看懂：服务器走深度的流程，按四段写、不超过一分钟。
    var brief: Bool? = nil
    /// 1分钟看懂里要讲清的那个东西（选填）。
    var briefTerm: String? = nil
    /// 快讯是否带「THAIS快讯」标签；不是新闻、政治类的内容不带。
    var titleTag: Bool? = nil
    var scriptStyle: String? = nil
    var voiceDelivery: String? = nil
    var voiceRate: Double? = nil
    var deepFocus: String? = nil
    var deepVideoUrl: String? = nil
    var deepVideoUploadId: String? = nil
    var quickVideoUploadId: String? = nil
    var originalPictures: [String]? = nil
    var referencePictures: [String]? = nil
    var storyBackground: String? = nil
    /// 已确认的口播；有它时服务器不再写稿，直接配这篇报道的原图。
    var narration: String? = nil
    var targetDuration: Int? = nil
    var sourceVolume: Int? = nil
}

struct UploadJobBody: Encodable {
    /// 同一次提交的编号。断网或切后台后带着它重发，服务器只建一个任务。
    var idempotencyKey: String? = nil
    var preparationId: String? = nil
    var layout: String? = nil
    var frameFit: String? = nil
    var scriptStyle: String? = nil
    var voiceDelivery: String? = nil
    var voiceRate: Double? = nil
    var targetDuration: Int? = nil
    var sourceTrimStart: Double? = nil
    var sourceIntroSeconds: Int? = nil
    let uploadIds: [String]
    let mode: String           // rewrite / verbatim / source
    let text: String
    let title: String
    let date: String           // yyyy-MM-dd
    let signoff: Bool
    let sourceVolume: Int
    let duration: Int?
    let voice: String
    let music: String
    let bgmVolume: Int
}

struct ArticleVideoAttachment: Hashable {
    let materialID: String
    let uploadID: String
    let title: String
    let source: String
    let url: URL
}

/// What the generation screen needs to start a job from a link.
struct GenerationDraft: Identifiable, Hashable {
    let id = UUID()
    let url: String
    let title: String?
    var deep: Bool = false
    /// 1分钟看懂（和 deep 不同时为真）。
    var brief: Bool = false
    var pictures: [String]? = nil
    var excludedPictures: Set<String> = []
    /// 从「来龙去脉」带来的完整正文，作为这条视频的前情依据。
    var storyBackground: String? = nil
    var articleVideo: ArticleVideoAttachment? = nil
}

struct TuwenTask<Result: Decodable>: Decodable {
    let state: String          // running / done / error
    let step: String
    let error: String
    let elapsed: Int
    let result: Result?
}

struct FoundImages: Codable {
    struct Picture: Codable, Identifiable, Hashable {
        let path: String
        let source: String
        let width: Int
        let height: Int
        var reviewNote: String? = nil
        var id: String { path }
    }
    struct Removed: Codable {
        let duplicates: Int
        let unsuitable: Int
        let reasons: [String: Int]
    }
    struct Search: Codable, Identifiable {
        let site: String
        let keyword: String
        let url: String
        var id: String { url }
    }
    let title: String
    let images: [Picture]
    var alternatives: [Picture]? = nil
    let checked: Bool
    let candidates: Int?
    let downloaded: Int?
    let unchecked: Int?
    let masked: Int
    let removed: Removed
    let media: [String]
    let searches: [Search]
}

struct StoryTimeline: Codable {
    struct Event: Codable, Hashable {
        let date: String
        let text: String
        // 这一条出自哪篇报道。旧记录没有。
        var sourceTitle: String? = nil
        var sourceDate: String? = nil
        var sourceUrl: String? = nil
    }
    struct Fact: Codable, Hashable {
        let label: String
        let value: String
    }
    struct Related: Codable, Hashable {
        let title: String
        let date: String
        var url: String? = nil
    }
    struct Issue: Codable, Hashable {
        let value: String
        let reason: String
    }
    let title: String
    let summary: String
    let now: String
    let timeline: [Event]
    let facts: [Fact]
    let related: [Related]
    // 完整新闻稿和它依据的报道。旧版服务器和旧记录没有这些字段，全部可空。
    var headline: String? = nil
    var body: String? = nil
    var sources: [Related]? = nil
    var check: [Issue]? = nil
    var singleSource: Bool? = nil

    var hasArticle: Bool { !(headline ?? "").isEmpty && !(body ?? "").isEmpty }
    var paragraphs: [String] { (body ?? "").components(separatedBy: "\n\n").filter { !$0.isEmpty } }
    /// 依据的报道；旧记录退回到「之前的报道」。
    var basis: [Related] { sources ?? related }

    /// 复制全文：标题、正文、来源。旧记录没有正文时退回到摘要和时间线，不带流程标签。
    var text: String {
        var lines: [String]
        if hasArticle {
            lines = [headline ?? "", "", body ?? ""]
        } else {
            lines = [title, "", summary, ""] + timeline.map { "\($0.date)  \($0.text)" }
            if !now.isEmpty { lines += ["", now] }
        }
        if !basis.isEmpty {
            lines += ["", "来源："] + basis.map { [$0.date, $0.title, $0.url ?? ""].filter { !$0.isEmpty }.joined(separator: "  ") }
        }
        return lines.joined(separator: "\n")
    }
}

struct ShareCopy: Codable {
    let format: String         // platform / full
    let title: String
    let body: String
    let signoff: String
    let chars: Int
    let limit: Int
    let tags: [String]
}

import SwiftUI

struct PostizReceipt: Decodable, Identifiable {
    struct Event: Decodable {
        let seq: Int
        let state: String
        let error: String?
        let createdAt: String
    }
    let id: String
    let channel: String
    let state: String
    let error: String?
    let permalink: String?
    let platform: String?
    let accountName: String?
    let actorName: String?
    let title: String?
    let createdAt: String?
    let updatedAt: String?
    let errorCode: String?
    let retryAt: String?
    let canRetry: Bool?
    let events: [Event]?
    let retryConfirmationRequired: Bool?
    let retryToken: String?
    var canRequestRetry: Bool { canRetry == true || retryConfirmationRequired == true }
    var isPending: Bool {
        ["sending", "submitted", "assistant_waiting", "assistant_receiving", "assistant_received",
         "assistant_queued", "assistant_uploading"].contains(state)
    }
    var platformLabel: String {
        switch platform {
        case "x": "X"
        case "youtube": "YouTube"
        case "tiktok", "tiktok-business": "TikTok"
        case "facebook": "Facebook"
        case "douyin": "抖音"
        case "weixiang": "狗子助手"
        default: "平台"
        }
    }
    static func label(_ state: String) -> String {
        switch state {
        case "sending": "正在提交"
        case "submitted": "平台处理中"
        case "published": "已发布"
        case "draft": "Postiz 草稿"
        case "skipped": "已跳过"
        case "unconfirmed": "待核对"
        case "quota_exceeded": "额度不足"
        case "rate_limited": "请求限流"
        case "auth_required": "需要重新授权"
        case "assistant_waiting": "已交接，等待领取"
        case "assistant_receiving": "正在接收作品"
        case "assistant_received", "assistant_queued": "已接收，等待上传"
        case "assistant_uploading": "正在上传"
        case "assistant_saved": "已保存到视频号草稿箱"
        case "assistant_scheduled": "已安排发布"
        case "assistant_paused": "上传已暂停"
        case "assistant_review": "请到视频号草稿箱核对"
        case "assistant_published": "小红书已发布"
        case "assistant_failed": "交接或上传失败"
        default: "提交失败"
        }
    }
    var tint: Color {
        ["published", "assistant_saved", "assistant_scheduled", "assistant_published"].contains(state)
            ? Theme.accentInk : isPending ? Theme.brand : Theme.cautionInk
    }
}

struct PostizReceipts: Decodable { let items: [PostizReceipt] }

private func receiptQuery(taskId: String?, sourceUrl: String?) -> [URLQueryItem] {
    if let taskId {
        return [URLQueryItem(name: "task_id", value: taskId), URLQueryItem(name: "assistant_receipts", value: "1")]
    }
    if let sourceUrl { return [URLQueryItem(name: "source_url", value: sourceUrl)] }
    return []
}

private func receiptTime(_ value: String?) -> String {
    guard let value else { return "" }
    let parser = ISO8601DateFormatter()
    parser.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    guard let date = parser.date(from: value) ?? ISO8601DateFormatter().date(from: value) else { return value }
    let format = DateFormatter()
    format.timeZone = TimeZone(identifier: "Asia/Bangkok")
    format.dateFormat = "MM-dd HH:mm"
    return format.string(from: date)
}

private struct PostizReceiptRow: View {
    let receipt: PostizReceipt
    var detail = false
    var retry: (() -> Void)? = nil
    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack {
                Text(receipt.platformLabel).font(NewsFonts.subheadline.weight(.bold))
                Spacer()
                Text(PostizReceipt.label(receipt.state)).foregroundStyle(receipt.tint)
            }
            .font(NewsFonts.caption.weight(.semibold))
            if detail, let title = receipt.title, !title.isEmpty { Text(title).font(NewsFonts.subheadline) }
            if let account = receipt.accountName { Text(account).font(NewsFonts.caption).foregroundStyle(Theme.inkMuted) }
            if let time = receipt.updatedAt ?? receipt.createdAt {
                Text("\(receipt.actorName ?? "编辑") · \(receiptTime(time)) · 泰国时间")
                    .font(NewsFonts.caption2).foregroundStyle(Theme.inkMuted)
            }
            if let error = receipt.error { Text(error).font(NewsFonts.caption).foregroundStyle(Theme.cautionInk) }
            if let at = receipt.retryAt { Text("平台提示可重试时间：\(receiptTime(at))")
                    .font(NewsFonts.caption2).foregroundStyle(Theme.inkMuted) }
            HStack {
                if let link = receipt.permalink, let url = URL(string: link), url.scheme == "https" {
                    Link(["published", "assistant_published"].contains(receipt.state) ? "查看已发布作品" : "到平台核对", destination: url)
                }
                if receipt.canRequestRetry, let retry { Button("再次尝试（仅\(receipt.platformLabel)）", action: retry) }
            }
            .font(NewsFonts.caption.weight(.semibold))
            if detail, let events = receipt.events, !events.isEmpty {
                DisclosureGroup("发布过程") {
                    ForEach(events, id: \.seq) { event in
                        VStack(alignment: .leading, spacing: 2) {
                            Text("\(receiptTime(event.createdAt)) · \(PostizReceipt.label(event.state))")
                            if let error = event.error { Text(error).foregroundStyle(Theme.cautionInk) }
                        }
                        .font(NewsFonts.caption).frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
                .font(NewsFonts.caption)
            }
        }
        .padding(.vertical, 6)
    }
}

struct PostizPublicationHistory: View {
    var taskId: String? = nil
    var sourceUrl: String? = nil
    @EnvironmentObject private var session: AppSession
    @State private var items: [PostizReceipt] = []
    @State private var issue: String?
    @State private var loading = true
    /// 普通版（creator 账号）不显示员工专用的内容。
    var body: some View {
        if !session.isCreator { staffBody }
    }

    @ViewBuilder private var staffBody: some View {
        List {
            Section {
                Text("平台返回公开链接后才显示已发布。手动分享记录与自动发布结果分开保留。")
                    .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
            }
            if let issue { Section { Text(issue).foregroundStyle(Theme.cautionInk) } }
            if loading && items.isEmpty { ProgressView("正在读取发布记录…") }
            else if items.isEmpty { Text("还没有一键发布记录").foregroundStyle(Theme.inkMuted) }
            ForEach(items) { PostizReceiptRow(receipt: $0, detail: true) }
        }
        .navigationTitle("发布记录")
        .refreshable { await load() }
        .task(id: session.accountScope) { await load() }
    }
    private func load() async {
        let scope = session.accountScope
        loading = true
        defer { loading = false }
        do {
            let reply: PostizReceipts = try await session.api.get("/postiz/publications", query: receiptQuery(taskId: taskId, sourceUrl: sourceUrl), timeout: 20)
            guard !Task.isCancelled, session.accountScope == scope else { return }
            items = reply.items; issue = nil
        } catch {
            if !Task.isCancelled, session.accountScope == scope { issue = session.message(for: error) }
        }
    }
}

struct PostizPublishButton: View {
    let title: String
    let message: String
    let taskId: String?
    let sourceUrl: String?
    let pictures: (() async throws -> [String])?
    var reviewState: String? = nil
    var reviewNotice: String? = nil
    var onSubmitted: (() async -> Void)? = nil
    var tikTokRequest: UUID? = nil
    @EnvironmentObject private var session: AppSession
    @State private var channels: [Channel] = []
    @State private var selected: Set<String> = []
    @State private var results: [PostizReceipt] = []
    @State private var submitting = false
    @State private var loading = false
    @State private var notice: String?
    @State private var tracking = UUID()
    @State private var confirmingReview = false
    @State private var pendingChannel: String?
    @State private var pendingTikTok: Channel?
    @State private var pendingRetry = false
    @State private var pendingReceipt: PostizReceipt?
    @State private var checkingRetry = false
    @State private var assistant = false
    private struct Channel: Decodable, Identifiable {
        let id: String
        let name: String
        let platform: String
        let draftOnly: Bool
        var label: String {
            switch platform {
            case "x": "X"
            case "youtube": "YouTube"
            case "tiktok", "tiktok-business": "TikTok"
            default: "Facebook"
            }
        }
    }
    private struct Destinations: Decodable {
        let channels: [Channel]
        let assistant: Bool?
        let notice: String?
    }
    private struct Request: Encodable {
        let title: String
        let message: String
        let taskId: String?
        let sourceUrl: String?
        let pictures: [String]
        let channels: [String]
        let retryFailed: Bool
        let reviewConfirmed: Bool
        let retryUnconfirmed: Bool
        let retryToken: String?
        let assistantReceipts: Bool
        let includeAssistant: Bool?
    }
    private var active: [Channel] { channels.filter { selected.contains($0.id) } }
    private var postizEnabled: Bool { session.options?.postizPublishing == true }
    private var available: Bool { session.newsroom == .thailand && (postizEnabled || assistant) }
    private var showsVietnamReceipts: Bool { session.newsroom == .vietnam && taskId != nil && postizEnabled }
    /// 普通版（creator 账号）不显示员工专用的内容。
    var body: some View {
        if !session.isCreator { staffBody }
    }

    @ViewBuilder private var staffBody: some View {
        VStack(alignment: .leading, spacing: 7) {
            if session.newsroom == .thailand {
                HStack(spacing: 8) {
                    Button { requestSubmit() } label: {
                        Label(checkingRetry ? "正在核对…" : submitting ? "正在提交…" : "一键发布", systemImage: "paperplane")
                    }
                    .buttonStyle(OutlineButtonStyle(height: 44))
                    .disabled(!available || submitting || checkingRetry || (active.isEmpty && !assistant) || reviewState == "checking" || reviewState == "block"
                              || message.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    if !channels.isEmpty {
                        Menu {
                            ForEach(channels) { channel in
                                Toggle(isOn: Binding(get: { selected.contains(channel.id) }, set: { include in
                                    if include { selected.insert(channel.id) } else { selected.remove(channel.id) }
                                })) { Text("\(channel.label) · \(channel.name)\(channel.draftOnly ? "（草稿）" : "")") }
                            }
                        } label: {
                            Label(active.isEmpty ? "选择账号" : active.map(\.label).joined(separator: "、"), systemImage: "chevron.down")
                                .font(NewsFonts.caption.weight(.semibold)).lineLimit(1).minimumScaleFactor(0.75)
                        }
                        .disabled(submitting || checkingRetry)
                    }
                }
                if loading { ProgressView("正在读取账号和发布记录…").font(NewsFonts.caption) }
                else if !available { Text("一键发布暂未启用，请联系管理员检查设置。")
                        .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted) }
                if assistant {
                    Text("包含狗子助手").font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                }
                if reviewState == "look" {
                    Text("这条作品有待人工确认项，核对后可继续一键发布。")
                        .font(NewsFonts.caption).foregroundStyle(Theme.cautionInk)
                } else if reviewState == "block" || reviewState == "checking" {
                    Text(reviewState == "checking" ? "作品正在检查，完成后可发布。" : "请先处理检查未通过项，再一键发布。")
                        .font(NewsFonts.caption).foregroundStyle(Theme.cautionInk)
                }
                if active.contains(where: \.draftOnly) { Text("普通 TikTok 渠道会存为 Postiz 草稿。")
                        .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted) }
                if active.contains(where: { $0.platform == "tiktok-business" || $0.platform == "youtube" }) {
                    Text("所选 TikTok、YouTube 账号将公开发布。仅重试失败平台，已成功的平台不会重复提交。")
                        .font(NewsFonts.caption2).foregroundStyle(Theme.inkMuted)
                }
            }
            if session.newsroom == .thailand || showsVietnamReceipts {
                if !results.isEmpty || showsVietnamReceipts {
                    VStack(alignment: .leading, spacing: 5) {
                        HStack {
                            Text("平台发布结果").font(NewsFonts.subheadline.weight(.bold))
                            Spacer()
                            Button("刷新") { Task { await loadHistory() } }.font(NewsFonts.caption)
                        }
                        if results.isEmpty && showsVietnamReceipts {
                            Text(loading ? "正在读取发布记录…" : "暂无自动发布记录")
                                .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                        }
                        ForEach(results.filter { !$0.id.isEmpty }) { receipt in
                            PostizReceiptRow(receipt: receipt, retry: available && !submitting && !checkingRetry
                                             && reviewState != "checking" && reviewState != "block" ? {
                                Task { await retry(receipt) }
                            } : nil)
                            Divider()
                        }
                    }
                    .padding(12).background(Theme.sunken, in: RoundedRectangle(cornerRadius: 12))
                }
                NavigationLink("查看发布记录") { PostizPublicationHistory(taskId: taskId, sourceUrl: sourceUrl) }
                    .font(NewsFonts.caption.weight(.semibold))
                if let notice { Text(notice).font(NewsFonts.caption).foregroundStyle(Theme.cautionInk) }
            }
        }
        .task(id: session.accountScope + (postizEnabled ? ":on" : ":off") + (taskId ?? "")
              + (showsVietnamReceipts ? (reviewState ?? "") : "")) { await load() }
        .task(id: tracking) { await follow() }
        .onChange(of: tikTokRequest) { _, request in
            if request != nil { requestTikTok() }
        }
        .alert(confirmationTitle, isPresented: $confirmingReview) {
            Button(confirmationAction) {
                let channel = pendingChannel, receipt = pendingReceipt, retry = pendingRetry
                pendingReceipt = nil
                pendingTikTok = nil
                Task { await submit(only: channel, retry: retry, reviewConfirmed: reviewState == "look", retryReceipt: receipt) }
            }
            Button("取消", role: .cancel) {
                pendingReceipt = nil
                pendingTikTok = nil
            }
        } message: {
            Text(confirmationMessage)
        }
    }

    private var confirmationTitle: String {
        if let pendingTikTok { return pendingTikTok.draftOnly ? "保存 TikTok 草稿" : "发布到 TikTok" }
        if let receipt = pendingReceipt, receipt.retryConfirmationRequired == true {
            return "仅重试\(receipt.platformLabel)"
        }
        return "核对后继续发布"
    }

    private var confirmationAction: String {
        if let pendingTikTok { return pendingTikTok.draftOnly ? "保存草稿" : "确认发布" }
        return pendingReceipt?.retryConfirmationRequired == true ? "确认未发出，再次尝试" : "已核对，继续发布"
    }

    private var confirmationMessage: String {
        let review = reviewState == "look" ? reviewNotice ?? "" : ""
        let detail: String
        if let pendingTikTok {
            let action = pendingTikTok.draftOnly ? "将通过 Postiz 保存草稿。" : "将通过 Postiz 公开发布。"
            detail = "\(pendingTikTok.name) · \(action)\n\n\(message)"
        } else if let receipt = pendingReceipt, receipt.retryConfirmationRequired == true {
            detail = "平台尚未确认结果。请先到\(receipt.platformLabel)核对，确认没有发出后再重试；其他平台不会重新发送。"
        } else {
            detail = "请确认已经人工核对待确认项，并决定发布到所选账号。"
        }
        return review.isEmpty ? detail : review + "\n\n" + detail
    }

    private func requestTikTok() {
        guard !submitting, !checkingRetry else { return }
        guard !loading else { notice = "正在读取 TikTok 账号，请稍候。"; return }
        guard postizEnabled, let channel = channels.first(where: { $0.platform == "tiktok-business" || $0.platform == "tiktok" }) else {
            notice = "第三方 TikTok 账号暂不可用，请联系管理员检查 Postiz 连接。"
            return
        }
        guard reviewState != "checking", reviewState != "block",
              !message.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            notice = "请先核对作品及标题，再发布到 TikTok。"
            return
        }
        if let latest = results.first(where: { $0.channel == channel.id }),
           latest.isPending || latest.state == "published" || latest.state == "draft" {
            notice = "TikTok · " + PostizReceipt.label(latest.state)
            return
        }
        pendingChannel = channel.id
        pendingRetry = false
        pendingReceipt = nil
        pendingTikTok = channel
        confirmingReview = true
    }

    private func requestSubmit(only channel: String? = nil, retry: Bool = false, receipt: PostizReceipt? = nil) {
        if reviewState == "look" || receipt?.retryConfirmationRequired == true {
            pendingChannel = channel
            pendingRetry = retry
            pendingReceipt = receipt
            confirmingReview = true
        } else { Task { await submit(only: channel, retry: retry, retryReceipt: receipt) } }
    }
    private func retry(_ receipt: PostizReceipt) async {
        guard !submitting, !checkingRetry else { return }
        let scope = session.accountScope
        checkingRetry = true; notice = nil
        defer { checkingRetry = false }
        do {
            let latest: PostizReceipt = try await session.api.get("/postiz/publications/\(receipt.id)", timeout: 20)
            guard !Task.isCancelled, session.accountScope == scope, session.isLoggedIn else { return }
            if let index = results.firstIndex(where: { $0.id == latest.id }) { results[index] = latest }
            if latest.state == "published" { notice = "\(latest.platformLabel)已发布，无需再次尝试。" }
            else if latest.isPending || latest.state == "draft" { notice = "\(latest.platformLabel)已交给平台处理，不会重复提交。" }
            else if latest.canRequestRetry { requestSubmit(only: latest.channel, retry: true, receipt: latest) }
            else { notice = latest.error ?? "请先到该平台核对当前发布结果。" }
        } catch {
            if session.accountScope == scope { notice = session.message(for: error) }
        }
    }
    private func load() async {
        channels = []; selected = []; results = []; notice = nil; assistant = false
        confirmingReview = false
        pendingTikTok = nil
        guard session.isLoggedIn, session.newsroom == .thailand || showsVietnamReceipts else { return }
        let scope = session.accountScope
        loading = true
        defer { loading = false }
        await loadHistory()
        if session.newsroom == .thailand && (postizEnabled || taskId != nil) {
            do {
                let reply: Destinations = try await session.api.get("/postiz/channels",
                    query: receiptQuery(taskId: taskId, sourceUrl: nil), timeout: 10)
                guard !Task.isCancelled, session.accountScope == scope else { return }
                channels = reply.channels.filter { taskId != nil || ["facebook", "x"].contains($0.platform) }
                selected = Set(channels.map(\.id))
                assistant = taskId != nil && reply.assistant == true
                notice = reply.notice
            } catch {
                if !Task.isCancelled, session.accountScope == scope { notice = session.message(for: error) }
            }
        }
        tracking = UUID()
    }
    private func loadHistory() async {
        let scope = session.accountScope
        do {
            let reply: PostizReceipts = try await session.api.get("/postiz/publications", query: receiptQuery(taskId: taskId, sourceUrl: sourceUrl), timeout: 20)
            guard !Task.isCancelled, session.accountScope == scope else { return }
            results = reply.items
        } catch {
            if !Task.isCancelled, session.accountScope == scope { notice = session.message(for: error) }
        }
    }
    private func submit(only: String? = nil, retry: Bool = false, reviewConfirmed: Bool = false,
                        retryReceipt: PostizReceipt? = nil) async {
        guard !submitting else { return }
        let scope = session.accountScope
        submitting = true; notice = nil
        defer { submitting = false }
        do {
            let attachments = try await pictures?() ?? []
            guard session.accountScope == scope, session.isLoggedIn else { return }
            let reply: PostizReceipts = try await session.api.post("/postiz/publications",
                Request(title: title, message: message, taskId: taskId, sourceUrl: sourceUrl,
                        pictures: attachments, channels: only.map { [$0] } ?? active.map(\.id), retryFailed: retry,
                        reviewConfirmed: reviewConfirmed,
                        retryUnconfirmed: retryReceipt?.retryConfirmationRequired == true,
                        retryToken: retryReceipt?.retryToken, assistantReceipts: taskId != nil,
                        includeAssistant: only == nil ? nil : false))
            guard session.accountScope == scope else { return }
            let skipped = reply.items.filter { $0.id.isEmpty }.compactMap(\.error)
            if !skipped.isEmpty { notice = skipped.joined(separator: "\n") }
            for item in reply.items where !item.id.isEmpty {
                if let index = results.firstIndex(where: { $0.id == item.id }) { results[index] = item }
                else { results.append(item) }
            }
            await loadHistory()
            await onSubmitted?()
            tracking = UUID()
        } catch {
            if session.accountScope == scope {
                notice = session.message(for: error)
                if retry { await loadHistory() }
            }
        }
    }
    private func follow() async {
        let scope = session.accountScope
        for _ in 0..<20 {
            guard results.contains(where: \.isPending), !Task.isCancelled, session.accountScope == scope else { return }
            try? await Task.sleep(for: .seconds(4))
            guard !Task.isCancelled else { return }
            await loadHistory()
        }
    }
}

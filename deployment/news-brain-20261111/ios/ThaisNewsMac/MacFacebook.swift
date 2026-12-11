import SwiftUI

/// 服务器上 Facebook 发布是否开通，以及会发到哪个主页。
private struct FacebookStatus: Decodable {
    let enabled: Bool
    let pageId: String?
    let pageName: String?
    let reason: String?
}

/// 一次发布的记录。状态由服务器维护。
private struct FacebookPublication: Decodable, Identifiable {
    let id: String
    let state: String            // queued / publishing / processing / published / failed / unconfirmed
    let message: String
    let permalink: String?
    let error: String?

    var isWorking: Bool { ["queued", "publishing", "processing"].contains(state) }
    var stateText: String {
        switch state {
        case "queued": "排队中"
        case "publishing": "正在上传到 Facebook"
        case "processing": "Facebook 正在处理，尚未公开"
        case "published": "已发布"
        case "unconfirmed": "无法确认是否已发出"
        default: "没有发出"
        }
    }
}

private struct FacebookPublicationEnvelope: Decodable { let publication: FacebookPublication }
private struct FacebookPublicationList: Decodable { let items: [FacebookPublication] }

private struct FacebookPublishBody: Encodable {
    let kind: String
    let taskID: String?
    let message: String
    let pictures: [String]
    let pageID: String
    let confirm = true
    let checkedPage: Bool

    enum CodingKeys: String, CodingKey {
        case kind, message, pictures, confirm
        case taskID = "task_id"
        case pageID = "page_id"
        case checkedPage = "checked_page"
    }
}

/// 要发的内容：一条成片，或一篇图文稿的文字。
enum FacebookContent {
    case video(taskID: String)
    case article
}

/// 「发布到 Facebook」按钮。服务器没开通时不显示。
struct FacebookPublishButton: View {
    let content: FacebookContent
    let message: String
    @EnvironmentObject private var session: MacSession
    @State private var status: FacebookStatus?
    @State private var showing = false

    var body: some View {
        Group {
            if let status, status.enabled, let page = status.pageName {
                Button { showing = true } label: { Label("发布到 Facebook · \(page)", systemImage: "paperplane") }
                    .sheet(isPresented: $showing) {
                        FacebookPublishSheet(content: content, initialMessage: message, status: status)
                            .environmentObject(session)
                    }
            }
        }
        .task {
            guard status == nil, session.newsroom == .thailand else { return }
            status = try? await session.api.get("/facebook")
        }
    }
}

/// 确认页：左边核对主页，右边是文案；点确认后才提交，之后只显示服务器给的状态。
private struct FacebookPublishSheet: View {
    let content: FacebookContent
    let initialMessage: String
    let status: FacebookStatus
    @EnvironmentObject private var session: MacSession
    @Environment(\.dismiss) private var dismiss
    @Environment(\.openURL) private var openURL
    @State private var message = ""
    @State private var record: FacebookPublication?
    @State private var submitting = false
    @State private var error: String?

    private var trimmed: String { message.trimmingCharacters(in: .whitespacesAndNewlines) }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                Text("发布到 Facebook").font(BrandType.title).foregroundStyle(Brand.ink)
                Spacer()
                Button("关闭") { dismiss() }.buttonStyle(.brandQuiet)
            }
            .padding(.horizontal, 28).padding(.top, 24).padding(.bottom, 16)
            HStack(alignment: .top, spacing: 0) {
                VStack(alignment: .leading, spacing: 10) {
                    Text("公司主页").font(BrandType.section).foregroundStyle(Brand.deep)
                    Label(status.pageName ?? "", systemImage: "building.2").font(BrandType.heading).foregroundStyle(Brand.ink)
                    Text("公开可见。发布后要删改，请到 Facebook 主页操作。").font(BrandType.note).foregroundStyle(Brand.inkMuted)
                    Text(contentNote).font(BrandType.note).foregroundStyle(Brand.inkMuted)
                    Spacer(minLength: 0)
                }
                .padding(24)
                .frame(width: 300, alignment: .leading)
                .frame(maxHeight: .infinity)
                .background(Brand.sunken)
                VStack(alignment: .leading, spacing: 12) {
                    if let record {
                        result(record)
                    } else {
                        Text("发布文案").font(BrandType.section).foregroundStyle(Brand.deep)
                        TextEditor(text: $message).brandEditor().frame(minHeight: 260)
                        Text("\(trimmed.count) 字").font(BrandType.caption).foregroundStyle(Brand.inkMuted)
                    }
                    if let error { NoteBox(text: error, caution: true) }
                    Spacer(minLength: 0)
                    if record == nil {
                        HStack {
                            Spacer()
                            Button(submitting ? "正在提交…" : "确认发布到 \(status.pageName ?? "主页")") {
                                Task { await submit(checkedPage: false) }
                            }
                            .buttonStyle(.brandPrimaryLarge)
                            .disabled(submitting || trimmed.isEmpty || trimmed.count > 5000)
                        }
                    }
                }
                .padding(24)
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            }
        }
        .frame(width: 900, height: 560)
        .background(Brand.surface)
        .task {
            message = initialMessage
            if case .video(let taskID) = content {
                // 这条成片发过或正在发：直接显示那条记录，不让重复提交。
                let found: FacebookPublicationList? = try? await session.api.get(
                    "/facebook/publications", query: [URLQueryItem(name: "task_id", value: taskID)])
                record = found?.items.first
            }
            await follow()
        }
    }

    private var contentNote: String {
        switch content {
        case .video: "会把这条成片和右边的文案一起发出。90 秒以内的竖屏视频发成 Reels，其他发成主页视频。"
        case .article: "只发右边的文字。要带配图，请在手机上从图文分享里发布。"
        }
    }

    @ViewBuilder
    private func result(_ record: FacebookPublication) -> some View {
        HStack(spacing: 8) {
            if record.isWorking { ProgressView().controlSize(.small) }
            Text(record.stateText).font(BrandType.heading)
                .foregroundStyle(record.state == "published" ? Brand.accent : record.isWorking ? Brand.ink : Brand.caution)
        }
        if let detail = record.error, !detail.isEmpty { NoteBox(text: detail, caution: true) }
        ScrollView {
            Text(record.message).font(BrandType.body).foregroundStyle(Brand.ink).textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(14)
        .background(Brand.sunken, in: RoundedRectangle(cornerRadius: 10))
        HStack {
            if let link = record.permalink, let url = URL(string: link) {
                Button("在 Facebook 查看") { openURL(url) }
            }
            if record.state == "failed" {
                Button("重新发布") { Task { await submit(checkedPage: false) } }.buttonStyle(.brandPrimary).disabled(submitting)
            } else if record.state == "unconfirmed" {
                Button("我核对过主页，确实没发出，重新发布") { Task { await submit(checkedPage: true) } }.disabled(submitting)
            }
        }
        if record.state == "unconfirmed" {
            Text("请先打开公司主页看一眼。已经发出来就不要重发。").font(BrandType.note).foregroundStyle(Brand.inkMuted)
        }
    }

    private func submit(checkedPage: Bool) async {
        guard !submitting, let pageID = status.pageId else { return }
        submitting = true
        error = nil
        defer { submitting = false }
        let text = record?.message ?? trimmed
        let body: FacebookPublishBody
        switch content {
        case .video(let taskID):
            body = FacebookPublishBody(kind: "video", taskID: taskID, message: text, pictures: [], pageID: pageID, checkedPage: checkedPage)
        case .article:
            body = FacebookPublishBody(kind: "article", taskID: nil, message: text, pictures: [], pageID: pageID, checkedPage: checkedPage)
        }
        do {
            let answer: FacebookPublicationEnvelope = try await session.api.post("/facebook/publications", body)
            record = answer.publication
            await follow()
        } catch {
            self.error = session.message(for: error)
        }
    }

    /// 发布在后台进行；这里只每隔几秒读一次状态，关掉窗口不影响发布。
    private func follow() async {
        while let current = record, current.isWorking, !Task.isCancelled {
            try? await Task.sleep(for: .seconds(3))
            guard !Task.isCancelled else { return }
            if let answer: FacebookPublicationEnvelope = try? await session.api.get("/facebook/publications/\(current.id)") {
                record = answer.publication
            }
        }
    }
}

/// Facebook 采集的状态。只在出问题时显示；管理员多看到一句怎么处理。
private struct FacebookCollection: Decodable {
    let configured: Bool
    let notice: String?
    let fix: String?
    let lastPost: String?
}

struct FacebookCollectionNotice: View {
    @EnvironmentObject private var session: MacSession
    @State private var collection: FacebookCollection?

    var body: some View {
        Group {
            if let collection, collection.configured, let notice = collection.notice {
                NoteBox(text: [notice, TimeText.short(collection.lastPost).map { "最近一次采到新帖：" + $0 }, collection.fix]
                    .compactMap { $0 }.joined(separator: " "), caution: true)
            }
        }
        .task {
            guard session.newsroom == .thailand else { return }
            collection = try? await session.api.get("/facebook/collection")
        }
    }
}

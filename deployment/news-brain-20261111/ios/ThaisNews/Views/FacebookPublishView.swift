import SwiftUI

/// 服务器上 Facebook 发布是否开通，以及会发到哪个主页。
private struct FacebookStatus: Decodable {
    let enabled: Bool
    let pageId: String?
    let pageName: String?
    let remainingToday: Int?
    let reason: String?
}

/// 一次发布的记录。状态由服务器维护，App 只读。
private struct FacebookPublication: Decodable, Identifiable {
    let id: String
    let state: String            // queued / publishing / processing / published / failed / unconfirmed
    let pageName: String
    let message: String
    let format: String?
    let permalink: String?
    let error: String?
    let canRetry: Bool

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
    let link: String?
    let pageID: String
    let confirm = true
    let checkedPage: Bool

    enum CodingKeys: String, CodingKey {
        case kind, message, pictures, link, confirm
        case taskID = "task_id"
        case pageID = "page_id"
        case checkedPage = "checked_page"
    }
}

/// 要发的内容：一条成片，或一篇图文。
enum FacebookContent {
    case video(taskID: String)
    /// pictures 是文章配图的接口路径；只有服务器认得的文章配图会一起发。
    case article(pictures: [String], link: String?)
}

/// 「发布到 Facebook」按钮。服务器没开通时不显示。
struct FacebookPublishButton: View {
    let content: FacebookContent
    let message: String
    var height: CGFloat = 48
    var prepareContent: (() async throws -> FacebookContent)? = nil
    @EnvironmentObject private var session: AppSession
    @State private var status: FacebookStatus?
    @State private var showing = false
    @State private var preparing = false
    @State private var preparedContent: FacebookContent?
    @State private var preparationError: String?

    /// 普通版（creator 账号）不显示员工专用的内容。
    var body: some View {
        if !session.isCreator { staffBody }
    }

    @ViewBuilder private var staffBody: some View {
        Group {
            if let status, status.enabled, let page = status.pageName {
                Button { Task { await openConfirmation() } } label: {
                    if preparing {
                        ProgressView()
                    } else {
                        Label("发布到 Facebook · \(page)", systemImage: "paperplane")
                            .lineLimit(1).minimumScaleFactor(0.8)
                    }
                }
                .buttonStyle(OutlineButtonStyle(height: height))
                .disabled(preparing)
                .sheet(isPresented: $showing) {
                    FacebookPublishView(content: preparedContent ?? content, initialMessage: message, status: status)
                        .environmentObject(session)
                }
            }
        }
        .toast($preparationError)
        .task {
            guard status == nil, session.newsroom == .thailand || session.options?.facebookPublishing == true else { return }
            status = try? await session.api.get("/facebook")
        }
    }

    private func openConfirmation() async {
        guard !preparing else { return }
        preparing = true
        defer { preparing = false }
        do {
            preparedContent = try await prepareContent?()
            showing = true
        } catch is CancellationError {
        } catch {
            preparationError = session.message(for: error)
        }
    }
}

/// 确认页：先看清主页和文案，点确认后才提交；之后只显示服务器给的状态。
private struct FacebookPublishView: View {
    let content: FacebookContent
    let initialMessage: String
    let status: FacebookStatus
    @EnvironmentObject private var session: AppSession
    @Environment(\.dismiss) private var dismiss
    @Environment(\.openURL) private var openURL
    @State private var message = ""
    @State private var record: FacebookPublication?
    @State private var submitting = false
    @State private var error: String?
    @FocusState private var editing: Bool

    private var pictureKeys: [String] {
        guard case .article(let pictures, _) = content else { return [] }
        return pictures.compactMap { path in
            let parts = path.split(separator: "/")
            guard parts.count == 3,
                  (parts[0] == "article" && parts[1] == "images") || (parts[0] == "tuwen" && parts[1] == "files"),
                  let key = parts.last, key.count == 24 else { return nil }
            return String(key)
        }.prefix(10).map { $0 }
    }

    private var skippedPictures: Int {
        guard case .article(let pictures, _) = content else { return 0 }
        return pictures.count - pictureKeys.count
    }

    private var trimmed: String { message.trimmingCharacters(in: .whitespacesAndNewlines) }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    VStack(alignment: .leading, spacing: 6) {
                        Text("发布到公司主页").font(NewsFonts.caption.weight(.medium)).foregroundStyle(Theme.inkMuted)
                        Label(status.pageName ?? "", systemImage: "building.2")
                            .font(NewsFonts.headline).foregroundStyle(Theme.ink)
                        Text("公开可见。发布后要删改，请到 Facebook 主页操作。")
                            .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                    }
                    if let record {
                        result(record)
                    } else {
                        VStack(alignment: .leading, spacing: 6) {
                            FormSectionTitle("发布文案")
                            TextEditor(text: $message)
                                .focused($editing)
                                .frame(minHeight: 180)
                                .scrollContentBackground(.hidden)
                                .padding(.horizontal, 8).padding(.vertical, 4)
                                .inputWell(focused: editing)
                            Text(contentNote).font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                        }
                        if let error {
                            Text(error).font(NewsFonts.footnote).foregroundStyle(Theme.cautionInk)
                        }
                    }
                }
                .padding(20)
                .readableWidth(600)
            }
            .background(Theme.surface)
            .navigationTitle("发布到 Facebook")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarLeading) { Button("关闭") { dismiss() } }
            }
            .safeAreaInset(edge: .bottom) {
                if record == nil {
                    Button { Task { await submit(checkedPage: false) } } label: {
                        if submitting { ProgressView().tint(.white) } else { Text("确认发布到 \(status.pageName ?? "主页")") }
                    }
                    .buttonStyle(PrimaryButtonStyle())
                    .disabled(submitting || trimmed.isEmpty || trimmed.count > 5000)
                    .padding(.horizontal, 20).padding(.vertical, 12)
                    .bottomActionBar()
                }
            }
            .scrollDismissesKeyboard(.interactively)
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
    }

    private var contentNote: String {
        switch content {
        case .video:
            return "会把这条成片和上面的文案一起发出。90 秒以内的竖屏视频发成 Reels，其他发成主页视频。"
        case .article:
            let count = pictureKeys.count
            return (count > 0 ? "会带 \(count) 张配图。" : "只发文字。")
                + (skippedPictures > 0 ? "另有 \(skippedPictures) 张图不是文章配图，不会带上。" : "")
        }
    }

    @ViewBuilder
    private func result(_ record: FacebookPublication) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                if record.isWorking { ProgressView() }
                Text(record.stateText).font(NewsFonts.body.weight(.semibold))
                    .foregroundStyle(record.state == "published" ? Theme.accentInk
                                     : record.isWorking ? Theme.ink : Theme.cautionInk)
            }
            if let detail = record.error, !detail.isEmpty {
                Text(detail).font(NewsFonts.footnote).foregroundStyle(Theme.cautionInk)
            }
            Text(record.message).font(NewsFonts.subheadline).foregroundStyle(Theme.ink)
                .padding(12)
                .frame(maxWidth: .infinity, alignment: .leading)
                .inputWell()
            if let link = record.permalink, let url = URL(string: link) {
                Button("在 Facebook 查看") { openURL(url) }.buttonStyle(OutlineButtonStyle(height: 44))
            }
            if record.state == "failed" {
                Button("重新发布") { Task { await submit(checkedPage: false) } }
                    .buttonStyle(PrimaryButtonStyle(height: 44)).disabled(submitting)
            } else if record.state == "unconfirmed" {
                Text("请先打开公司主页看一眼。已经发出来就不要重发。")
                    .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                Button("我核对过了，确实没发出，重新发布") { Task { await submit(checkedPage: true) } }
                    .buttonStyle(OutlineButtonStyle(tint: Theme.cautionInk, height: 44)).disabled(submitting)
            }
            if let error {
                Text(error).font(NewsFonts.footnote).foregroundStyle(Theme.cautionInk)
            }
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
            body = FacebookPublishBody(kind: "video", taskID: taskID, message: text, pictures: [], link: nil,
                                       pageID: pageID, checkedPage: checkedPage)
        case .article(_, let link):
            body = FacebookPublishBody(kind: "article", taskID: nil, message: text, pictures: pictureKeys, link: link,
                                       pageID: pageID, checkedPage: checkedPage)
        }
        do {
            let answer: FacebookPublicationEnvelope = try await session.api.post("/facebook/publications", body)
            record = answer.publication
            await follow()
        } catch {
            self.error = session.message(for: error)
        }
    }

    /// 发布在后台进行；这里只每隔几秒读一次状态，关掉页面不影响发布。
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

/// Facebook 采集的状态。只在出问题时显示一行提示；管理员多看到一句怎么处理。
private struct FacebookCollection: Decodable {
    let configured: Bool
    let state: String?
    let notice: String?
    let fix: String?
    let lastPost: String?
}

struct FacebookCollectionNotice: View {
    @EnvironmentObject private var session: AppSession
    @State private var collection: FacebookCollection?

    var body: some View {
        Group {
            if let collection, collection.configured, let notice = collection.notice {
                VStack(alignment: .leading, spacing: 4) {
                    Label(notice, systemImage: "exclamationmark.triangle")
                        .font(NewsFonts.footnote.weight(.semibold))
                    if let seen = collection.lastPost.flatMap({ ISO8601DateFormatter().date(from: $0) }) {
                        Text("最近一次采到新帖：" + seen.formatted(date: .abbreviated, time: .shortened))
                            .font(NewsFonts.caption)
                    }
                    if let fix = collection.fix {
                        Text(fix).font(NewsFonts.caption)
                    }
                }
                .foregroundStyle(Theme.cautionInk)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(12)
                .background(Theme.cautionSoft, in: RoundedRectangle(cornerRadius: 10))
                .accessibilityElement(children: .combine)
            }
        }
        .task {
            guard session.newsroom == .thailand else { return }
            collection = try? await session.api.get("/facebook/collection")
        }
    }
}

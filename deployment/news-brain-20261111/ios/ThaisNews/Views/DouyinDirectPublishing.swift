import AuthenticationServices
import SwiftUI

private enum DouyinDirectAPI {
    static let binding = "/douyin/app-binding"
    static let callbackScheme = "thaisnews-douyin"

    struct Binding: Decodable {
        let configured: Bool
        let accountName: String?
        let canPublish: Bool
    }

    struct Authorization: Decodable { let url: URL }
    struct EmptyRequest: Encodable {}

    struct WorkStatus: Decodable {
        let configured: Bool
        let accountName: String?
        let channel: String?
        let revision: String?
        let checks: [String]?
        let suggestedCaption: String?
        let needsReview: Bool?
        let canApprove: Bool?
        let registered: Bool?
        let result: PostizReceipt?

        var canSubmit: Bool {
            configured && accountName != nil && channel != nil && revision != nil
                && registered != true && (result == nil || result?.state == "failed")
        }

        var label: String {
            guard configured else { return "请先在「我的」绑定有代发权限的抖音账号。" }
            if let result {
                if result.state == "submitted" { return "抖音已接收，公开状态待核实" }
                return PostizReceipt.label(result.state)
            }
            if registered == true { return "已登记发布" }
            return (checks ?? []).isEmpty ? "可以投稿" : "需人工审核"
        }
    }

    struct Submission: Encodable {
        let channel: String
        let revision: String
        let confirmed = true
        let reviewConfirmed: Bool
        let caption: String
    }
}

struct DouyinDirectAccountRow: View {
    @Environment(\.webAuthenticationSession) private var authentication
    @EnvironmentObject private var session: AppSession
    @State private var binding: DouyinDirectAPI.Binding?
    @State private var busy = false
    @State private var notice: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 7) {
            Text("抖音投稿账号").font(NewsFonts.subheadline.weight(.semibold))
            if let binding {
                if let name = binding.accountName {
                    Text("已绑定「\(name)」 · " + (binding.canPublish ? "可后台投稿" : "尚无代发授权"))
                } else {
                    Text(binding.configured ? "请授权要发布的抖音账号。" : "后台代发授权暂未开通。")
                }
                if binding.configured {
                    Button(binding.accountName == nil ? "授权抖音账号" : "更换抖音账号") {
                        Task { await authorize() }
                    }
                    .disabled(busy)
                }
            } else if busy {
                ProgressView()
            }
            if let notice {
                Text(notice).foregroundStyle(Theme.cautionInk)
                Button("刷新授权状态") { Task { await refresh() } }.disabled(busy)
            }
        }
        .font(NewsFonts.caption)
        .task(id: session.accountScope) {
            binding = nil
            await refresh()
        }
    }

    @MainActor private func refresh() async {
        let scope = session.accountScope
        do {
            let binding: DouyinDirectAPI.Binding = try await session.api.get(DouyinDirectAPI.binding, timeout: 8)
            guard !Task.isCancelled, scope == session.accountScope else { return }
            self.binding = binding
            notice = nil
        } catch {
            guard !Task.isCancelled, scope == session.accountScope else { return }
            notice = "无法读取抖音代发授权状态。"
        }
    }

    @MainActor private func authorize() async {
        guard !busy else { return }
        let scope = session.accountScope
        busy = true
        defer { busy = false }
        do {
            let api = session.api
            let launch: DouyinDirectAPI.Authorization = try await api.post(
                DouyinDirectAPI.binding, DouyinDirectAPI.EmptyRequest(), timeout: 10)
            guard scope == session.accountScope else { return }
            let launchPath = "/douyin/oauth/app-start"
            let approvedURLs = try [api, api.otherThailandRoute].compactMap { try $0?.url(launchPath) }
            guard launch.url.scheme == "https", launch.url.user == nil, launch.url.password == nil,
                  approvedURLs.contains(where: {
                      $0.scheme == "https" && $0.host == launch.url.host && $0.port == launch.url.port
                          && $0.path == launch.url.path
                  }) else {
                throw APIError.server("抖音授权入口地址不正确。")
            }
            _ = try await authentication.authenticate(
                using: launch.url, callbackURLScheme: DouyinDirectAPI.callbackScheme,
                preferredBrowserSession: .ephemeral)
            guard scope == session.accountScope else { return }
            await refresh()
        } catch {
            guard scope == session.accountScope else { return }
            if (error as? ASWebAuthenticationSessionError)?.code == .canceledLogin { return }
            notice = session.message(for: error)
        }
    }
}

struct DouyinDirectWorkRow: View {
    private struct Approval {
        let status: DouyinDirectAPI.WorkStatus
        let caption: String
    }

    let workID: String
    @EnvironmentObject private var session: AppSession
    @State private var status: DouyinDirectAPI.WorkStatus?
    @State private var approval: Approval?
    @State private var editedCaption: String?
    @State private var showingReview = false
    @State private var busy = false
    @State private var refreshing = false
    @State private var notice: String?

    private var path: String { "/works/\(workID)/douyin" }
    private var caption: String {
        editedCaption ?? status?.suggestedCaption ?? ""
    }
    private var trimmedCaption: String { caption.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var validCaption: Bool { !trimmedCaption.isEmpty && trimmedCaption.utf16.count <= 1000 }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if let status {
                HStack {
                    Text(status.accountName.map { "抖音 · \($0)" } ?? "抖音")
                        .font(NewsFonts.subheadline.weight(.semibold))
                    Spacer()
                    Button("刷新状态") { Task { await refresh() } }.disabled(busy || refreshing)
                }
                Text(status.label).foregroundStyle(status.result?.tint ?? Theme.inkMuted)
                    .accessibilityIdentifier("douyinDirectStatus")
                if let error = status.result?.error, !error.isEmpty {
                    Text(error).foregroundStyle(Theme.cautionInk)
                }
                if status.suggestedCaption != nil, status.registered != true, status.result == nil || status.canSubmit {
                    captionEditor
                }
                if status.canSubmit {
                    Button("投稿到抖音 · \(status.accountName ?? "")") {
                        let draft = Approval(status: status, caption: trimmedCaption)
                        if (status.checks ?? []).isEmpty {
                            Task { await submit(draft, approved: false) }
                        } else if status.canApprove == true {
                            approval = draft
                            showingReview = true
                        } else {
                            notice = "请由管理员审核这条作品。"
                        }
                    }
                    .buttonStyle(OutlineButtonStyle(height: 40))
                    .disabled(busy || refreshing || !validCaption)
                    .accessibilityIdentifier("douyinBackendPost")
                }
            } else if let notice {
                Text(notice).foregroundStyle(Theme.cautionInk)
                Button("重新读取抖音状态") { Task { await refresh() } }.disabled(busy || refreshing)
            } else {
                ProgressView("正在读取抖音账号…")
            }
            if status != nil, let notice {
                Text(notice).foregroundStyle(Theme.cautionInk)
            }
        }
        .font(NewsFonts.caption)
        .task(id: "\(session.accountScope)/\(workID)") {
            status = nil
            approval = nil
            showingReview = false
            editedCaption = nil
            await refresh()
        }
        .task(id: status?.result?.state) {
            for _ in 0..<60 {
                guard !Task.isCancelled, status?.result?.state == "sending" else { break }
                do { try await Task.sleep(for: .seconds(4)) } catch { break }
                await refresh()
            }
        }
        .alert("审核后投稿到抖音", isPresented: $showingReview, presenting: approval) { approved in
            Button("审核通过并投稿") { Task { await submit(approved, approved: true) } }
            Button("取消", role: .cancel) {}
        } message: { approved in
            Text(((approved.status.checks ?? []) + [
                "通过后将投稿到「\(approved.status.accountName ?? "")」。",
                approved.caption
            ]).joined(separator: "\n\n"))
        }
    }

    private var captionEditor: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text("作品描述").font(NewsFonts.subheadline.weight(.semibold))
                Spacer()
                if editedCaption != nil {
                    Button("恢复默认") { editedCaption = nil }.disabled(busy)
                }
            }
            TextField("填写抖音作品描述", text: Binding(get: { caption }, set: { editedCaption = $0 }), axis: .vertical)
                .font(NewsFonts.body)
                .lineLimit(4...8)
                .padding(12)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(Theme.surface, in: RoundedRectangle(cornerRadius: 10))
                .overlay(RoundedRectangle(cornerRadius: 10).stroke(Theme.cardLine))
                .disabled(busy)
                .accessibilityIdentifier("douyinCaption")
            Text("\(trimmedCaption.utf16.count) / 1000 字")
                .foregroundStyle(trimmedCaption.utf16.count > 1000 ? Theme.cautionInk : Theme.inkMuted)
                .frame(maxWidth: .infinity, alignment: .trailing)
        }
        .padding(.vertical, 4)
    }

    @MainActor private func refresh() async {
        guard !refreshing else { return }
        refreshing = true
        defer { refreshing = false }
        let scope = session.accountScope
        do {
            let request = try session.api.request("GET", path, timeout: 10)
            let fresh: DouyinDirectAPI.WorkStatus = try await session.api.send(request)
            guard !Task.isCancelled, scope == session.accountScope else { return }
            status = fresh
            notice = nil
        } catch {
            guard !Task.isCancelled, scope == session.accountScope else { return }
            notice = "暂时无法读取抖音投稿状态。"
        }
    }

    @MainActor private func submit(_ draft: Approval, approved: Bool) async {
        guard !busy, !refreshing, draft.status.canSubmit,
              let channel = draft.status.channel, channel == status?.channel,
              let revision = draft.status.revision, revision == status?.revision else { return }
        let scope = session.accountScope
        let body = DouyinDirectAPI.Submission(channel: channel, revision: revision, reviewConfirmed: approved,
                                              caption: draft.caption)
        busy = true
        notice = nil
        defer { busy = false }
        do {
            let result: DouyinDirectAPI.WorkStatus = try await session.api.post(path, body, timeout: 20)
            guard scope == session.accountScope else { return }
            if result.needsReview == true {
                approval = Approval(status: result, caption: draft.caption)
                showingReview = true
            } else {
                status = result
            }
        } catch {
            guard scope == session.accountScope else { return }
            await refresh()
            guard scope == session.accountScope else { return }
            if self.status?.result?.isPending != true { notice = session.message(for: error) }
        }
    }
}

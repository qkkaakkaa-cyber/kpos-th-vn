import AVKit
import SwiftUI

struct AccountView: View {
    @Environment(\.scenePhase) private var scenePhase
    @EnvironmentObject private var session: AppSession
    @AppStorage(LocalStorage.keepDaysKey) private var keepDays = LocalStorage.defaultKeepDays
    @State private var usage: LocalStorage.Usage?
    @State private var confirmLogout = false
    @State private var confirmClear = false
    @State private var consentNotice: ProcessingNotice?
    @State private var loadingConsentNotice = false
    @State private var toast: String?
    @State private var showsEmployeeID = false

    /// MK-6612333 → MK-66***33：默认只露前后两位。
    private static func masked(_ code: String) -> String {
        let digits = code.filter(\.isNumber)
        guard digits.count >= 5 else { return String(repeating: "*", count: max(code.count, 4)) }
        let prefix = code.uppercased().hasPrefix("MK-") ? "MK-" : ""
        return "\(prefix)\(digits.prefix(2))***\(digits.suffix(2))"
    }

    private var isAdmin: Bool { session.user?.role == "admin" }

    private var publishingAdminURL: URL? {
        guard isAdmin, session.newsroom == .thailand else { return nil }
        return URL(string: "https://kpos.com/admin-api/console/#/publishing")
    }

    var body: some View {
        Form {
            Section {
                HStack(spacing: 14) {
                    // 普通版个人中心不放台标。
                    if session.isCreator { CreatorAvatar(size: 48) } else { BrandLogo(size: 48, newsroom: session.newsroom) }
                    VStack(alignment: .leading, spacing: 3) {
                        Text((session.user?.name).flatMap { $0.isEmpty ? nil : $0 } ?? (session.isCreator ? "米卡快剪用户" : session.brand))
                            .font(NewsFonts.system(size: 20, weight: .bold))
                            .foregroundStyle(.white)
                        if session.user?.role == "admin" {
                            Text("管理员")
                                .font(NewsFonts.caption.weight(.medium))
                                .foregroundStyle(.white.opacity(0.8))
                        } else if session.isCreator {
                            Text("米卡快剪")
                                .font(NewsFonts.caption.weight(.medium))
                                .foregroundStyle(.white.opacity(0.8))
                        } else {
                            // 默认打码；点眼睛看自己的完整工号，离开这页自动收起。
                            let code = session.user?.employeeId ?? ""
                            HStack(spacing: 4) {
                                Text("工号 " + (showsEmployeeID ? code : Self.masked(code)))
                                    .font(NewsFonts.caption.weight(.medium).monospacedDigit())
                                    .foregroundStyle(.white.opacity(0.8))
                                    .privacySensitive()
                                Button { showsEmployeeID.toggle() } label: {
                                    Image(systemName: showsEmployeeID ? "eye.slash" : "eye")
                                        .font(NewsFonts.caption.weight(.semibold))
                                        .foregroundStyle(.white)
                                        .frame(minWidth: 44, minHeight: 44)
                                        .contentShape(Rectangle())
                                }
                                .buttonStyle(.borderless)
                                .accessibilityLabel(showsEmployeeID ? "隐藏工号" : "显示完整工号")
                            }
                            .onDisappear { showsEmployeeID = false }
                            .onChange(of: scenePhase) { _, phase in
                                if phase != .active { showsEmployeeID = false }
                            }
                        }
                    }
                }
                .padding(.vertical, 10)
                .accountCardRow(.first, fill: LinearGradient(
                    colors: [Color(light: 0x2A1F55, dark: 0x1D1636), Color(light: 0x5B44A8, dark: 0x3A2B78)],
                    startPoint: .topLeading, endPoint: .bottomTrailing))
                if session.isCreator {
                    // 普通版：自己改昵称、头像；台标、署名、模板在「我的品牌」。
                    NavigationLink("编辑个人资料") { CreatorProfileView() }
                        .accountCardRow(.middle)
                    NavigationLink("我的品牌（台标、署名、模板）") { CreatorBrandView() }
                        .accountCardRow(isAdmin ? .middle : .last)
                }
                if !session.isCreator {
                    LabeledContent("工作区", value: session.brand)
                        .accountCardRow(isAdmin ? .middle : .last)
                }
                if isAdmin {
                    Label("管理员账号", systemImage: "checkmark.shield")
                        .accountCardRow(publishingAdminURL == nil ? .last : .middle)
                    if let url = publishingAdminURL {
                        Link("管理一键发布开关", destination: url)
                            .accountCardRow(.last)
                    }
                }
            }

            DefaultScriptStyleSection()

            if session.newsroom == .thailand && !session.isCreator {
                if session.user?.features?.contains(.onsiteReview) == true {
                    Section("审核") {
                        NavigationLink("现场素材审核") { OnsiteReviewList() }
                            .accountCardRow(.single)
                    }
                }
                Section("作品积分") {
                    WorkUploadPoints()
                        .accountCardRow(.first)
                    NavigationLink("我的作品与评分") {
                        WorkProfileView(route: WorkProfileRoute(workID: nil))
                    }
                    .accountCardRow(.last)
                }
                Section("发布") {
                    DouyinDirectAccountRow()
                        .accountCardRow(.first)
                    NavigationLink("一键发布记录") { PostizPublicationHistory() }
                        .accountCardRow(.last)
                }
            }

            Section {
                if let usage {
                    LabeledContent("已下载的视频", value: usage.videoCount > 0
                                   ? "\(usage.videoCount)个 · \(Format.megabytes(usage.videoBytes))" : "无")
                    LabeledContent("素材和临时文件", value: usage.otherBytes > 0 ? Format.megabytes(usage.otherBytes) : "无")
                } else {
                    ProgressView("正在读取手机存储…")
                }
                Picker("自动删除其他下载视频", selection: $keepDays) {
                    Text("3天后").tag(3)
                    Text("7天后").tag(7)
                    Text("30天后").tag(30)
                    Text("不自动删除").tag(0)
                }
                Button("清除全部缓存（\(Format.megabytes(usage?.totalBytes ?? 0))）") {
                    confirmClear = true
                }
                .foregroundStyle(Theme.ink)
                .disabled((usage?.totalBytes ?? 0) == 0)
            } header: {
                Text("手机存储")
            } footer: {
                Text((session.isCreator ? "下载的视频超过 2 GB 时会先清理最久没用的。"
                      : "「作品」下载后在本机保留 3 天。其他下载视频超过 2 GB 时会先清理最久没用的。")
                     + "上传成功后会清理素材副本。清除缓存不会删除相册中的视频。")
            }

            if session.isCreator { CreatorAccountSection() }

            Section {
                // 服务器只给管理员看；不在正式服务器时所有人都能看到并切回。
                if session.user?.role == "admin" || !session.isDefaultServer {
                    NavigationLink {
                        ServerSettingsView()
                    } label: {
                        LabeledContent("当前服务器", value: session.serverLabel)
                    }
                }
                if !session.isDefaultServer {
                    Text("本机草稿和图文记录按服务器分开保存：切回正式服务器后，这里存的草稿不会显示，切回来还在。"
                         + (session.isTrialServer ? "在试用服务器点「生成」仍会进入正式剪辑队列。" : ""))
                        .font(NewsFonts.footnote).foregroundStyle(Theme.cautionInk)
                }
                if let privacyURL = try? session.api.publicPage("/privacy", for: session.newsroom) {
                    Link("隐私政策", destination: privacyURL)
                }
                if let supportURL = try? session.api.publicPage("/support", for: session.newsroom) {
                    Link("技术支持与数据删除", destination: supportURL)
                }
                if session.hasStoredProcessingConsent {
                    Button("撤回 AI 处理授权") {
                        session.revokeProcessingConsent()
                        toast = "已撤回授权"
                    }
                } else {
                    Button("设置 AI 处理授权") { Task { await openConsentNotice() } }
                        .disabled(loadingConsentNotice)
                }
                LabeledContent("版本", value: appVersion)
            } header: {
                Text("其他")
            } footer: {
                Text("接口Token、员工工号等后台设置请在网页后台操作。")
            }
            Section {
                Button("退出登录") { confirmLogout = true }
                    .frame(maxWidth: .infinity)
                    .foregroundStyle(Theme.brand)
            }
        }
        .scrollContentBackground(.hidden)
        .background(Theme.sunken)
        .navigationTitle("我的")
        .sheet(item: $consentNotice) { notice in
            ProcessingConsentView(notice: notice) { toast = "已保存 AI 处理授权" }
        }
        .task { await refreshUsage() }
        .onChange(of: keepDays) { _, _ in
            Task {
                await Task.detached(priority: .utility) { LocalStorage.autoClean() }.value
                await refreshUsage()
            }
        }
        .confirmationDialog("清除手机上的全部缓存？", isPresented: $confirmClear, titleVisibility: .visible) {
            Button("清除 \(Format.megabytes(usage?.totalBytes ?? 0))", role: .destructive) {
                LocalStorage.clearAll()
                Task {
                    await refreshUsage()
                    toast = "缓存已清除"
                }
            }
        } message: {
            Text("App中的视频缓存和还没上传的素材会被删除；已保存的相册视频不受影响。服务器副本仅保留7天。")
        }
        .confirmationDialog("确定退出登录？", isPresented: $confirmLogout, titleVisibility: .visible) {
            Button("退出登录", role: .destructive) { Task { await session.logout() } }
        }
        .toast($toast)
    }

    private var appVersion: String {
        let info = Bundle.main.infoDictionary
        let version = info?["CFBundleShortVersionString"] as? String ?? "1.0"
        let build = info?["CFBundleVersion"] as? String ?? "1"
        return "\(version) (\(build))"
    }

    private func openConsentNotice() async {
        let scope = session.accountScope
        loadingConsentNotice = true
        defer { loadingConsentNotice = false }
        do {
            let options = try await session.loadOptions()
            guard session.accountScope == scope else { return }
            guard let notice = options.processing else {
                toast = "暂时无法读取 AI 处理说明，请重试。"
                return
            }
            if !session.hasProcessingConsent(notice) { consentNotice = notice }
        } catch is CancellationError {
        } catch {
            toast = session.message(for: error)
        }
    }

    private func refreshUsage() async {
        let current = await Task.detached(priority: .utility) { LocalStorage.usage() }.value
        guard !Task.isCancelled else { return }
        usage = current
    }
}

private enum AccountCardRow {
    case first, middle, last, single

    var roundsTop: Bool { self == .first || self == .single }
    var roundsBottom: Bool { self == .last || self == .single }
}

private extension View {
    func accountCardRow(_ row: AccountCardRow, fill: some ShapeStyle = Theme.card) -> some View {
        let cornerRadius: CGFloat = 28
        let topRadius: CGFloat = row.roundsTop ? cornerRadius : 0
        let bottomRadius: CGFloat = row.roundsBottom ? cornerRadius : 0
        let shape = UnevenRoundedRectangle(topLeadingRadius: topRadius, bottomLeadingRadius: bottomRadius,
                                           bottomTrailingRadius: bottomRadius, topTrailingRadius: topRadius)
        let lineWidth: CGFloat = 1.5
        return listRowBackground(
            shape.fill(fill).overlay {
                // Open the outline where it joins the adjacent row and keep the native row separator.
                shape.strokeBorder(Theme.cardLine, lineWidth: lineWidth)
                    .padding(.top, row.roundsTop ? 0 : -lineWidth)
                    .padding(.bottom, row.roundsBottom ? 0 : -lineWidth)
                    .clipped()
            }
        )
        .listRowSeparatorTint(Theme.cardLine)
    }
}

private let onsiteReviewPath = "/tools/onsite-reviews"

private struct OnsiteReviewItem: Decodable, Identifiable {
    let id: String
    let url: URL
    let title: String
    let description: String
    let state: String
    let error: String

    var pending: Bool { state == "awaiting_review" }
    var headline: String {
        let original = description.trimmingCharacters(in: .whitespacesAndNewlines)
        return title == "Thairath 现场视频" && !original.isEmpty ? original : title
    }

    var status: String {
        switch state {
        case "awaiting_review": "待审核"
        case "review_rejected": "已退回"
        case "queued": "等待制作"
        case "script_ready": "已写稿"
        case "rendering": "正在制作"
        case "in_works": "已进作品"
        case "in_records": "已进入编辑记录"
        case "needs_editor": "制作需处理"
        case "review_expired": "素材已过期"
        case "skipped": "已跳过"
        default: state
        }
    }
}

@MainActor
private struct OnsiteReviewList: View {
    @EnvironmentObject private var session: AppSession
    @State private var items: [OnsiteReviewItem] = []
    @State private var loaded = false
    @State private var failure: String?

    var body: some View {
        List {
            if let failure { Text(failure).foregroundStyle(.secondary) }
            if !loaded { ProgressView() }
            if loaded && items.isEmpty && failure == nil { Text("暂无现场素材") }
            ForEach(items) { item in
                NavigationLink {
                    OnsiteReviewDetail(item: item, refresh: reload)
                } label: {
                    VStack(alignment: .leading, spacing: 5) {
                        Text(item.headline).lineLimit(2)
                        Text(item.status).font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
        }
        .navigationTitle("现场素材审核")
        .task { await reload() }
        .refreshable { await reload() }
    }

    private func reload() async {
        struct Response: Decodable { let items: [OnsiteReviewItem] }
        do {
            let response: Response = try await session.api.get(onsiteReviewPath)
            items = response.items
            failure = nil
        } catch { failure = error.localizedDescription }
        loaded = true
    }
}

@MainActor
private struct OnsiteReviewDetail: View {
    @EnvironmentObject private var session: AppSession
    @Environment(\.dismiss) private var dismiss
    let item: OnsiteReviewItem
    let refresh: () async -> Void
    @State private var player: AVPlayer?
    @State private var busy = false
    @State private var failure: String?

    var body: some View {
        Form {
            Section("原片") {
                if let player {
                    VideoPlayer(player: player).frame(minHeight: 260, idealHeight: 320)
                } else {
                    Button("播放原片") { Task { await preview() } }.disabled(busy)
                }
                Link("打开 TikTok 原帖", destination: item.url)
                if !item.description.isEmpty {
                    Text(item.description).textSelection(.enabled)
                }
            }
            if !item.error.isEmpty { Text(item.error).foregroundStyle(.secondary) }
            if let failure { Text(failure).foregroundStyle(.secondary) }
            if item.pending {
                Section {
                    Button("继续制作") { Task { await decide("continue") } }.disabled(busy)
                    Button("退回", role: .destructive) { Task { await decide("reject") } }.disabled(busy)
                }
            }
        }
        .navigationTitle(item.status)
        .onDisappear { player?.pause() }
    }

    private var resource: String { onsiteReviewPath + "/" + item.id }

    private func preview() async {
        struct Ticket: Decodable { let ticket: String }
        busy = true
        defer { busy = false }
        do {
            let client = session.api
            let reply: Ticket = try await client.post(resource + "/preview", EmptyBody())
            let url = try client.url(resource + "/video", query: [URLQueryItem(name: "ticket", value: reply.ticket)])
            player = AVPlayer(url: url)
            player?.play()
            failure = nil
        } catch { failure = error.localizedDescription }
    }

    private func decide(_ value: String) async {
        struct Decision: Encodable { let decision: String }
        struct Result: Decodable { let state: String }
        busy = true
        defer { busy = false }
        do {
            let _: Result = try await session.api.post(resource + "/decision", Decision(decision: value))
            await refresh()
            dismiss()
        } catch { failure = error.localizedDescription }
    }
}

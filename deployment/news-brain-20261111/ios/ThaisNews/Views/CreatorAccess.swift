import AuthenticationServices
import PhotosUI
import SwiftUI

// 米卡快剪普通版：微信 / Apple 注册登录、每日次数、注销。
// 员工仍用工号登录（LoginView），功能和次数都不变。
// 服务器接口（待 Codex 实现，见项目文档 v0.5）：
//   POST /creator/auth/wechat        {code}             → LoginResponse（user.role = "creator"）
//   POST /creator/auth/apple         {identityToken, name} → LoginResponse
//   GET  /creator/quota                                 → CreatorQuota
//   POST /creator/account/delete                        → OK（删除账号和个人作品）

struct CreatorQuota: Decodable, Equatable {
    struct Item: Decodable, Equatable {
        let used: Int
        let limit: Int
        var left: Int { max(0, limit - used) }
    }

    let video: Item
    /// 普通版没有图文，服务器可以不返回。
    let tuwen: Item?
    let tools: Item
}

private struct CreatorWeChatBody: Encodable {
    let code: String
}

private struct CreatorAppleBody: Encodable {
    let identityToken: String
    /// 服务器用它向 Apple 换 refresh_token，注销账号时撤销 Apple 授权。
    let authorizationCode: String?
    /// 登录前生成的一次性随机串原文；identityToken 里的 nonce 是它的 SHA256。
    let nonce: String
    let name: String?
}

extension AppSession {
    /// 普通版账号都在泰国工作区（同一份新闻和新闻大脑）。
    private var creatorClient: API {
        API(server: Self.routedServer(serverAddress, for: .thailand), token: nil)
    }

    /// 微信授权拿到的一次性 code 交给服务器换账号（服务器用 AppSecret 换 openid / unionid）。
    func creatorWeChatLogin(code: String) async throws {
        let response: LoginResponse = try await creatorClient.post("/creator/auth/wechat", CreatorWeChatBody(code: code))
        finish(response)
    }

    func creatorAppleLogin(identityToken: String, authorizationCode: String?, nonce: String,
                           appleUser: String, name: String?) async throws {
        let response: LoginResponse = try await creatorClient.post(
            "/creator/auth/apple", CreatorAppleBody(identityToken: identityToken, authorizationCode: authorizationCode,
                                                    nonce: nonce, name: name))
        finish(response)
        AppleLogin.remember(appleUser)
    }

    func creatorQuota() async throws -> CreatorQuota {
        try await api.get("/creator/quota")
    }

    /// 注销：服务器删账号和作品；用 Apple 登录的，服务器同时向 Apple 撤销授权。
    func deleteCreatorAccount() async throws {
        let _: OKResponse = try await api.post("/creator/account/delete", EmptyBody())
        AppleLogin.remember(nil)
        signOutLocally()
    }
}

// MARK: - 登录页

/// 米卡快剪的登录页：手机号和 Apple 登录为主，员工从右下角进工号登录。
struct CreatorLoginView: View {
    @EnvironmentObject private var session: AppSession
    @State private var busy = false
    @State private var error: String?
    @State private var showsStaffLogin = false
    @State private var appleNonce = ""
    /// 登录前要勾选同意协议（国内上架和微信、抖音开放平台审核都会看）；同意过一次就记住。
    @AppStorage("creator.agreed") private var agreed = false
    @State private var askingAgreement = false

    var body: some View {
        GeometryReader { geometry in
            ScrollView {
                VStack(spacing: -28) {
                    hero(height: min(390, max(280, geometry.size.height * 0.44)))
                    form
                        .frame(maxWidth: .infinity)
                        .background(Theme.surface, in: UnevenRoundedRectangle(topLeadingRadius: 28, topTrailingRadius: 28))
                }
                .frame(minHeight: geometry.size.height, alignment: .top)
            }
            .scrollDismissesKeyboard(.interactively)
        }
        .background(Theme.surface)
        .ignoresSafeArea(.container, edges: .top)
        .sheet(isPresented: $showsStaffLogin) {
            // 工号登录成功后 RootView 换成工作台，这个弹窗会一起消失。
            LoginView()
        }
    }

    private func hero(height: CGFloat) -> some View {
        ZStack(alignment: .topLeading) {
            LinearGradient(colors: [Color(light: 0x372084, dark: 0x372084), Color(light: 0x4A2FB0, dark: 0x4A2FB0)], startPoint: .topLeading, endPoint: .bottomTrailing)
            ZStack {
                ForEach([110, 180, 250], id: \.self) { radius in
                    Circle().stroke(.white.opacity(0.12), lineWidth: 1.5)
                        .frame(width: CGFloat(radius) * 2, height: CGFloat(radius) * 2)
                }
            }
            .offset(x: 230, y: -60)
            .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 0) {
                HStack(spacing: 10) {
                    Image(systemName: "play.rectangle.fill")
                        .font(.system(size: 22, weight: .bold))
                        .foregroundStyle(.white)
                        .frame(width: 44, height: 44)
                        .background(.white.opacity(0.16), in: RoundedRectangle(cornerRadius: 12))
                    Text("米卡快剪").font(NewsFonts.system(size: 20, weight: .heavy)).foregroundStyle(.white)
                }
                Spacer(minLength: 24)
                Text("一条链接\n一键成片")
                    .font(NewsFonts.system(size: 34, weight: .black))
                    .foregroundStyle(.white)
                    .lineSpacing(4)
                    .accessibilityAddTraits(.isHeader)
                Text("找素材、写口播、配音剪辑，全自动")
                    .font(NewsFonts.subheadline)
                    .foregroundStyle(.white.opacity(0.78))
                    .padding(.top, 10)
                    .padding(.bottom, 52)
            }
            .padding(.horizontal, 24)
            .padding(.top, 64)
        }
        .frame(height: height)
        .clipped()
    }

    private var form: some View {
        VStack(alignment: .leading, spacing: 12) {
            VStack(alignment: .leading, spacing: 4) {
                Text("登录 / 注册").font(NewsFonts.system(size: 20, weight: .heavy)).foregroundStyle(Theme.ink)
                Text("第一次登录会自动注册").font(NewsFonts.footnote).foregroundStyle(Theme.inkMuted)
            }
            // 没装微信时不显示微信按钮（苹果审核要求），只留 Apple 登录。
            if WeChatLogin.isAvailable {
                Button {
                    if agreed { Task { await weChatLogin() } } else { askingAgreement = true }
                } label: {
                    HStack(spacing: 8) {
                        if busy { ProgressView().tint(.white) } else {
                            Image(systemName: "message.fill").font(.system(size: 18, weight: .semibold))
                        }
                        Text(busy ? "正在登录…" : "微信登录")
                    }
                    .font(NewsFonts.body.weight(.semibold))
                    .foregroundStyle(.white)
                    .frame(maxWidth: .infinity, minHeight: 52)
                    .background(Color(light: 0x07C160, dark: 0x07C160), in: RoundedRectangle(cornerRadius: 14))
                }
                .buttonStyle(.plain)
                .disabled(busy)
            }

            if let error {
                Text(error).font(NewsFonts.footnote).foregroundStyle(Theme.rise)
            }

            SignInWithAppleButton(.signIn) { request in
                // 每次点都换一个 nonce；只要名字，不要邮箱。
                appleNonce = AppleLogin.makeNonce()
                request.requestedScopes = [.fullName]
                request.nonce = AppleLogin.sha256(appleNonce)
            } onCompletion: { result in
                Task { await appleLogin(result) }
            }
            .signInWithAppleButtonStyle(.black)
            .frame(height: 52)
            .clipShape(RoundedRectangle(cornerRadius: 14))
            .disabled(busy || !agreed)
            .overlay {
                // 没勾同意时，点 Apple 按钮先弹出协议确认（系统按钮本身拦不住）。
                if !agreed {
                    Color.clear.contentShape(Rectangle())
                        .onTapGesture { askingAgreement = true }
                        .accessibilityAddTraits(.isButton)
                        .accessibilityLabel("通过 Apple 登录")
                }
            }

            HStack(alignment: .firstTextBaseline) {
                agreement
                Spacer(minLength: 8)
                Button("员工登录 ›") { showsStaffLogin = true }
                    .font(NewsFonts.footnote.weight(.bold))
                    .foregroundStyle(Theme.ink)
                    .frame(minHeight: 44)
            }
        }
        .padding(.horizontal, 24)
        .padding(.top, 26)
        .padding(.bottom, 32)
        .readableWidth(480)
    }

    @ViewBuilder private var agreement: some View {
        let terms = try? session.api.publicPage("/terms", for: .thailand)
        let privacy = try? session.api.publicPage("/privacy", for: .thailand)
        HStack(spacing: 4) {
            Button { agreed.toggle() } label: {
                Image(systemName: agreed ? "checkmark.circle.fill" : "circle")
                    .font(.system(size: 17))
                    .foregroundStyle(agreed ? Theme.brand : Theme.inkMuted)
                    .frame(width: 28, height: 44)
            }
            .buttonStyle(.plain)
            .accessibilityLabel(agreed ? "已同意用户协议和隐私政策" : "同意用户协议和隐私政策")
            Text("我已阅读并同意")
            if let terms { Link("《用户协议》", destination: terms) }
            if let privacy { Link("《隐私政策》", destination: privacy) }
        }
        .font(NewsFonts.caption)
        .foregroundStyle(Theme.inkMuted)
        .alert("请先阅读并同意协议", isPresented: $askingAgreement) {
            Button("同意") { agreed = true }
            Button("取消", role: .cancel) {}
        } message: {
            Text("登录前请阅读并同意《用户协议》和《隐私政策》。同意后再点一次登录。")
        }
    }

    @MainActor private func weChatLogin() async {
        busy = true
        error = nil
        defer { busy = false }
        do {
            let code = try await WeChatLogin.shared.authorize()
            try await session.creatorWeChatLogin(code: code)
        } catch WeChatLogin.Failure.cancelled {
            // 用户在微信里取消，不提示。
        } catch {
            self.error = error.localizedDescription
        }
    }

    @MainActor private func appleLogin(_ result: Result<ASAuthorization, Error>) async {
        switch result {
        case .failure(let failure):
            error = AppleLogin.message(for: failure)
        case .success(let authorization):
            guard let credential = authorization.credential as? ASAuthorizationAppleIDCredential,
                  let data = credential.identityToken, let token = String(data: data, encoding: .utf8),
                  !appleNonce.isEmpty else {
                error = "Apple 登录没有完成，请重试。"
                return
            }
            let code = credential.authorizationCode.flatMap { String(data: $0, encoding: .utf8) }
            let name = [credential.fullName?.familyName, credential.fullName?.givenName]
                .compactMap { $0 }.joined()
            busy = true
            defer { busy = false }
            do {
                try await session.creatorAppleLogin(identityToken: token, authorizationCode: code, nonce: appleNonce,
                                                    appleUser: credential.user, name: name.isEmpty ? nil : name)
            } catch {
                self.error = error.localizedDescription
            }
        }
    }
}

// MARK: - 首页次数条

/// 普通版首页顶部：今天还能做几次；视频用完时换成提示。
struct CreatorQuotaBar: View {
    @EnvironmentObject private var session: AppSession
    /// 首页也要用它判断「视频用完」时把链接卡片和做视频的工具变灰。
    @Binding var quota: CreatorQuota?

    var body: some View {
        Group {
            if let quota {
                if quota.video.left == 0 {
                    HStack(spacing: 8) {
                        Text("今天的 \(quota.video.limit) 条视频已用完，明天再来")
                            .font(NewsFonts.footnote.weight(.bold))
                        Spacer(minLength: 4)
                        Text("工具还剩 \(quota.tools.left) 次").font(NewsFonts.caption)
                    }
                    .foregroundStyle(Color(light: 0x8A4B10, dark: 0x8A4B10))
                    .padding(12)
                    .background(Color(light: 0xFFF4E5, dark: 0xFFF4E5), in: RoundedRectangle(cornerRadius: 14))
                } else {
                    HStack(spacing: 6) {
                        Text("今天还能做").font(NewsFonts.footnote.weight(.bold)).foregroundStyle(Theme.brandDeep)
                        chip("视频", quota.video)
                        chip("工具", quota.tools)
                        Spacer(minLength: 0)
                    }
                    .padding(10)
                    .background(Theme.brandSoft, in: RoundedRectangle(cornerRadius: 14))
                }
            }
        }
        // 提交后、切回首页时都刷新（失败退回的次数也能及时显示）。
        .task(id: "\(session.lastSubmittedJob?.id ?? "")|\(session.selectedTab)") { await load() }
        .accessibilityElement(children: .combine)
    }

    private func chip(_ title: String, _ item: CreatorQuota.Item) -> some View {
        (Text("\(title) \(item.left)").bold() + Text("/\(item.limit)").foregroundColor(Theme.inkMuted))
            .font(NewsFonts.caption)
            .foregroundStyle(Theme.ink)
            .padding(.horizontal, 8).padding(.vertical, 3)
            .background(Theme.surface, in: RoundedRectangle(cornerRadius: 8))
    }

    @MainActor private func load() async {
        if let fresh = try? await session.creatorQuota() { quota = fresh }
    }
}

// MARK: - 我的：普通版专有

/// 上架必备：协议、隐私、反馈举报、注销。只在普通版账号下显示。
struct CreatorAccountSection: View {
    @EnvironmentObject private var session: AppSession
    @State private var confirming = false
    @State private var deleting = false
    @State private var error: String?

    var body: some View {
        Section {
            if let terms = try? session.api.publicPage("/terms", for: .thailand) {
                Link("用户协议", destination: terms)
            }
            if let privacy = try? session.api.publicPage("/privacy", for: .thailand) {
                Link("隐私政策", destination: privacy)
            }
            if let support = try? session.api.publicPage("/support", for: .thailand) {
                Link("意见反馈和举报", destination: support)
            }
            Button("注销账号", role: .destructive) { confirming = true }
                .disabled(deleting)
            if let error {
                Text(error).font(NewsFonts.footnote).foregroundStyle(Theme.rise)
            }
        } header: {
            Text("账号")
        } footer: {
            Text("注销后，账号和你做的作品会从服务器删除，不能恢复。已经存到相册的视频不受影响。")
        }
        .confirmationDialog("注销米卡快剪账号？", isPresented: $confirming, titleVisibility: .visible) {
            Button("注销并删除我的作品", role: .destructive) { Task { await delete() } }
        } message: {
            Text("账号和服务器上的作品会被删除，不能恢复。")
        }
    }

    @MainActor private func delete() async {
        deleting = true
        error = nil
        defer { deleting = false }
        do { try await session.deleteCreatorAccount() } catch { self.error = error.localizedDescription }
    }
}

// MARK: - 普通版的说法和链接

/// 普通版成片用通用模板：片型换成通用名字，不带台标、THAIS快讯标签、署名和水印（抖音不允许水印导流）。
/// 服务器按账号角色选模板和写稿要求；客户端这里只换显示的说法。
/// 米卡快剪的标（App 内用；正式图标素材到了换成图片）。
struct MikaLogo: View {
    var size: CGFloat = 40

    var body: some View {
        Image(systemName: "play.rectangle.fill")
            .font(.system(size: size * 0.46, weight: .bold))
            .foregroundStyle(.white)
            .frame(width: size, height: size)
            .background(LinearGradient(colors: [Color(light: 0x372084, dark: 0x372084), Color(light: 0x5B44A8, dark: 0x5B44A8)],
                                       startPoint: .topLeading, endPoint: .bottomTrailing),
                        in: RoundedRectangle(cornerRadius: size * 0.28))
            .accessibilityLabel("米卡快剪")
    }
}

enum CreatorWording {
    /// AppSession 切换账号时更新，给没有 session 的模型（如 Job.kindLabel）用。
    static var active = false

    static func kind(_ staffName: String) -> String {
        guard active else { return staffName }
        switch staffName {
        case "快讯": return "30秒短视频"
        case "1分钟看懂": return "一分钟讲清楚"
        case "深度解析", "深度": return "深度讲解"
        default: return staffName
        }
    }
}

enum CreatorLinks {
    /// 普通版接受任何 http(s) 文章链接，正文由服务器读取；员工版仍只认本站和公众号链接。
    static func articleURL(in input: String) -> String? {
        let text = input.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty,
              let detector = try? NSDataDetector(types: NSTextCheckingResult.CheckingType.link.rawValue) else { return nil }
        return detector.matches(in: text, range: NSRange(text.startIndex..., in: text))
            .compactMap(\.url)
            .first { url in
                guard let scheme = url.scheme?.lowercased(), ["http", "https"].contains(scheme),
                      let host = url.host, host.contains("."), url.user == nil, url.password == nil else { return false }
                return true
            }?.absoluteString
    }
}

// MARK: - 个人资料（普通版）
// 接口（待 Codex 实现）：
//   GET /creator/profile                                   → CreatorProfile
//   PUT /creator/profile {nickname, bio, avatar_jpeg?}     → CreatorProfile（avatar_jpeg 为 base64，最长边 400）
// 昵称会同步到 /me 的 user.name。

struct CreatorProfile: Decodable, Equatable {
    var nickname: String
    var bio: String?
    /// 服务器上的头像地址（相对路径，用 AuthImage 加载）；没设置时为空。
    var avatar: String?
}

private struct CreatorProfileUpdate: Encodable {
    let nickname: String
    let bio: String
    let avatarJpeg: String?
}

extension AppSession {
    func creatorProfile() async throws -> CreatorProfile {
        try await api.get("/creator/profile")
    }

    func saveCreatorProfile(nickname: String, bio: String, avatar: Data?) async throws -> CreatorProfile {
        let profile: CreatorProfile = try await api.put(
            "/creator/profile",
            CreatorProfileUpdate(nickname: nickname, bio: bio, avatarJpeg: avatar?.base64EncodedString()))
        await validate()
        return profile
    }
}

/// 「我的」顶部：普通版有头像就显示头像，没有就不显示。
struct CreatorAvatar: View {
    @EnvironmentObject private var session: AppSession
    var size: CGFloat = 48
    @State private var path: String?

    var body: some View {
        Group {
            if let path, !path.isEmpty {
                AuthImage(path: path, maxSide: size * 3)
                    .frame(width: size, height: size)
                    .clipShape(Circle())
                    .overlay(Circle().strokeBorder(.white.opacity(0.6), lineWidth: 1.5))
            }
        }
        .task(id: session.user?.name) { path = (try? await session.creatorProfile())?.avatar }
        .accessibilityHidden(true)
    }
}

/// 普通版自己设置头像、昵称和一句话介绍。
struct CreatorProfileView: View {
    @EnvironmentObject private var session: AppSession
    @Environment(\.dismiss) private var dismiss
    @State private var nickname = ""
    @State private var bio = ""
    @State private var avatarPath: String?
    @State private var pickedImage: UIImage?
    @State private var pick: PhotosPickerItem?
    @State private var loading = true
    @State private var saving = false
    @State private var error: String?
    @State private var original: (String, String) = ("", "")

    private static let nicknameLimit = 16
    private static let bioLimit = 40

    private var trimmedNickname: String { nickname.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var changed: Bool { pickedImage != nil || (trimmedNickname, bio) != original }
    private var canSave: Bool { !saving && !loading && changed && (2...Self.nicknameLimit).contains(trimmedNickname.count) }

    var body: some View {
        Form {
            Section {
                HStack {
                    Spacer()
                    PhotosPicker(selection: $pick, matching: .images) {
                        VStack(spacing: 8) {
                            ZStack {
                                Circle().fill(Theme.brandSoft)
                                if let pickedImage {
                                    Image(uiImage: pickedImage).resizable().scaledToFill()
                                } else if let avatarPath, !avatarPath.isEmpty {
                                    AuthImage(path: avatarPath, maxSide: 300)
                                } else {
                                    Image(systemName: "person.fill")
                                        .font(.system(size: 34))
                                        .foregroundStyle(Theme.brand.opacity(0.6))
                                }
                            }
                            .frame(width: 88, height: 88)
                            .clipShape(Circle())
                            Text("换头像").font(NewsFonts.footnote.weight(.semibold)).foregroundStyle(Theme.brand)
                        }
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("更换头像")
                    Spacer()
                }
                .listRowBackground(Color.clear)
            }

            Section {
                TextField("2 到 16 个字", text: Binding(
                    get: { nickname }, set: { nickname = String($0.prefix(Self.nicknameLimit)) }))
                    .textContentType(.nickname)
            } header: {
                Text("昵称")
            } footer: {
                Text("\(trimmedNickname.count) / \(Self.nicknameLimit)")
            }

            Section {
                TextField("介绍一下自己（选填）", text: Binding(
                    get: { bio }, set: { bio = String($0.prefix(Self.bioLimit)) }), axis: .vertical)
                    .lineLimit(1...3)
            } header: {
                Text("一句话介绍")
            } footer: {
                Text("\(bio.count) / \(Self.bioLimit) · 昵称和头像只在米卡快剪里显示，不会加到你做的视频上。")
            }

            if let error {
                Section { Text(error).foregroundStyle(Theme.rise) }
            }
        }
        .groupedPage()
        .navigationTitle("个人资料")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .confirmationAction) {
                Button(saving ? "保存中…" : "保存") { Task { await save() } }
                    .disabled(!canSave)
            }
        }
        .overlay { if loading { ProgressView() } }
        .task { await load() }
        .onChange(of: pick) { _, item in
            guard let item else { return }
            Task { await loadPicked(item) }
        }
    }

    @MainActor private func load() async {
        defer { loading = false }
        do {
            let profile = try await session.creatorProfile()
            nickname = profile.nickname
            bio = profile.bio ?? ""
            avatarPath = profile.avatar
            original = (profile.nickname, bio)
        } catch {
            nickname = session.user?.name ?? ""
            original = (nickname, "")
            self.error = "资料暂时读不到：\(error.localizedDescription)"
        }
    }

    @MainActor private func loadPicked(_ item: PhotosPickerItem) async {
        guard let data = try? await item.loadTransferable(type: Data.self), let image = UIImage(data: data) else {
            error = "这张图读取不了，请换一张。"
            return
        }
        pickedImage = image.scaledToFit(maxSide: 400)
        error = nil
    }

    @MainActor private func save() async {
        saving = true
        error = nil
        defer { saving = false }
        do {
            let avatar = pickedImage?.jpegData(compressionQuality: 0.85)
            let profile = try await session.saveCreatorProfile(nickname: trimmedNickname, bio: bio, avatar: avatar)
            avatarPath = profile.avatar
            pickedImage = nil
            original = (profile.nickname, profile.bio ?? "")
            dismiss()
        } catch {
            self.error = error.localizedDescription
        }
    }
}

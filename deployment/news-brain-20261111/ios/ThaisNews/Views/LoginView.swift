import SwiftUI

struct LoginView: View {
    @EnvironmentObject private var session: AppSession
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var code = ""
    @State private var adminMode = false
    @State private var username = ""
    @State private var password = ""
    @State private var busy = false
    @State private var error: String?
    @State private var credentialRejected = false
    @State private var failureCount = 0
    @State private var showServer = false
    @State private var showMore = false
    @FocusState private var focused: Bool

    private var brand: Newsroom { Newsroom(employeeCode: code) ?? session.newsroom }

    private var canSubmit: Bool {
        adminMode ? !username.isEmpty && !password.isEmpty : code.count == 7
    }

    var body: some View {
        GeometryReader { geometry in
            ScrollView {
                VStack(spacing: -24) {
                    hero(minimumHeight: min(370, max(270, geometry.size.height * 0.43)))
                    form
                        .frame(maxWidth: .infinity)
                        .background(Theme.surface, in: UnevenRoundedRectangle(topLeadingRadius: 24,
                                                                             topTrailingRadius: 24))
                }
                .frame(minHeight: geometry.size.height, alignment: .top)
            }
            .scrollDismissesKeyboard(.interactively)
        }
        .background(Theme.surface)
        .confirmationDialog("更多登录方式", isPresented: $showMore, titleVisibility: .visible) {
            Button(adminMode ? "用员工工号登录" : "管理员登录") {
                focused = false
                adminMode.toggle()
                clearError()
            }
            // 米卡快剪里不给普通人看服务器设置。
            if !AppEdition.isMika { Button("服务器设置") { showServer = true } }
            Button("取消", role: .cancel) {}
        }
        .sheet(isPresented: $showServer) {
            NavigationStack { ServerSettingsView() }
        }
    }

    private func hero(minimumHeight: CGFloat) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 10) {
                BrandLogo(size: 44, newsroom: brand)
                    .overlay(Circle().strokeBorder(.white.opacity(0.65), lineWidth: 1))
                    .onLongPressGesture { if !busy { showMore = true } }
                Text(brand.brand)
                    .font(NewsFonts.headline)
                    .accessibilityHidden(true)
                Spacer(minLength: 0)
                Button { showMore = true } label: {
                    Image(systemName: "ellipsis")
                        .font(.system(size: 18, weight: .semibold))
                        .frame(width: 44, height: 44)
                        .background(.white.opacity(0.10), in: Circle())
                }
                .buttonStyle(.plain)
                .disabled(busy)
                .accessibilityLabel("更多登录方式")
            }

            Spacer(minLength: 24)
            Text(adminMode ? "管理员登录" : "一条新闻链接\n一键成片")
                .font(NewsFonts.system(size: 34, weight: .black))
                .lineSpacing(4)
                .accessibilityAddTraits(.isHeader)
            if !adminMode {
                Text("找素材、写口播、剪辑，全自动")
                    .font(NewsFonts.subheadline)
                    .foregroundStyle(.white.opacity(0.82))
                    .padding(.top, 10)
            }
            Spacer(minLength: 24)
        }
        .foregroundStyle(.white)
        .padding(.horizontal, 24)
        .padding(.top, 25)
        .padding(.bottom, 24)
        .readableWidth(480)
        .frame(minHeight: minimumHeight)
        .frame(maxWidth: .infinity)
        .background {
            GeometryReader { geometry in
                ZStack {
                    RadialGradient(colors: [Color(light: 0x624AB5, dark: 0x49348A),
                                            Color(light: 0x2A1F55, dark: 0x1D1636)],
                                   center: .topTrailing, startRadius: 8, endRadius: geometry.size.width * 0.93)
                    ForEach(0..<4) { index in
                        let diameter = CGFloat(125 + index * 100)
                        Circle().strokeBorder(.white.opacity(0.13), lineWidth: 1)
                            .frame(width: diameter, height: diameter)
                            .position(x: geometry.size.width * 0.91, y: geometry.size.height * 0.22)
                    }
                }
                .clipped()
            }
            .accessibilityHidden(true)
        }
    }

    private var form: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(adminMode ? "输入管理员凭证" : "输入工号登录")
                .font(NewsFonts.title2.weight(.bold))
                .foregroundStyle(Theme.ink)
                .accessibilityAddTraits(.isHeader)

            if adminMode {
                field("管理员账号") {
                    TextField("账号", text: $username)
                        .textContentType(.username)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                }
                field("密码") {
                    SecureField("密码", text: $password)
                        .textContentType(.password)
                        .onSubmit { Task { await submit() } }
                }
            } else {
                Text("输入工牌上的 7 位数字")
                    .font(NewsFonts.footnote)
                    .foregroundStyle(Theme.inkMuted)
                staffCodeControl
                    .padding(.top, 4)
            }
            if let error {
                Label(error, systemImage: "exclamationmark.circle")
                    .font(NewsFonts.footnote)
                    .foregroundStyle(Theme.rise)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            Button {
                Task { await submit() }
            } label: {
                HStack(spacing: 8) {
                    if busy { ProgressView().tint(Theme.onBrand) }
                    Text(busy ? "正在验证…" : "登录")
                }
            }
            .buttonStyle(PrimaryButtonStyle())
            .disabled(busy || !canSubmit)
            .padding(.top, 8)

            if !session.isDefaultServer {
                Button { showServer = true } label: {
                    VStack(alignment: .leading, spacing: 4) {
                        Label("连接的服务器：\(session.serverLabel)", systemImage: "server.rack")
                            .font(NewsFonts.footnote.weight(.semibold))
                        if session.isTrialServer {
                            Text("试用服务器用于事件和工具；在这里点「生成」仍会进入正式剪辑队列。")
                                .font(NewsFonts.caption)
                        }
                    }
                    .foregroundStyle(Theme.cautionInk)
                    .padding(12)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(Theme.cautionSoft, in: RoundedRectangle(cornerRadius: 12))
                }
                .buttonStyle(.plain)
            }
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 10) { helpAndPrivacy.fixedSize() }
                VStack(spacing: 6) { helpAndPrivacy }
            }
            .font(NewsFonts.footnote)
            .foregroundStyle(Theme.inkMuted)
            .frame(maxWidth: .infinity)
            .padding(.top, 4)
        }
        .padding(.horizontal, 24)
        .padding(.top, 26)
        .padding(.bottom, 28)
        .readableWidth(480)
    }

    @ViewBuilder private var helpAndPrivacy: some View {
        Text("登录遇到问题，请联系管理员")
        if let privacyURL = try? session.api.url("/privacy") {
            Link("隐私政策", destination: privacyURL)
                .foregroundStyle(Theme.brandDeep)
                .frame(minHeight: 44)
        }
    }

    private var staffCodeControl: some View {
        HStack(spacing: 8) {
            Text("MK-")
                .font(NewsFonts.body.weight(.bold))
                .foregroundStyle(Theme.inkMuted)
                .accessibilityHidden(true)
            ZStack {
                HStack(spacing: 4) {
                    ForEach(0..<7, id: \.self) { index in
                        let active = focused && index == min(code.count, 6)
                        RoundedRectangle(cornerRadius: 10)
                            .fill(Theme.sunken)
                            .overlay {
                                Text(index < code.count ? "•" : "")
                                    .font(NewsFonts.title2.weight(.semibold))
                                    .foregroundStyle(Theme.ink)
                            }
                            .overlay {
                                RoundedRectangle(cornerRadius: 10)
                                    .strokeBorder(credentialRejected ? Theme.rise : active ? Theme.brand : .clear,
                                                  lineWidth: 2)
                            }
                            .frame(maxWidth: .infinity, minHeight: 44, maxHeight: 48)
                    }
                }
                .accessibilityHidden(true)
                .allowsHitTesting(false)
                SecureField("输入7位工号", text: $code)
                    .keyboardType(.numberPad)
                    .textContentType(.password)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .font(NewsFonts.system(size: 1))
                    .foregroundStyle(.clear)
                    .tint(.clear)
                    .opacity(0.03)
                    .frame(maxWidth: .infinity, minHeight: 44)
                    .focused($focused)
                    .accessibilityLabel("员工工号，7位数字")
                    .disabled(busy)
                    .onSubmit { Task { await submit() } }
                    .onChange(of: code) { _, value in
                        let digits = String(value.filter { "0123456789".contains($0) }.prefix(7))
                        if digits != value { code = digits }
                        clearError()
                    }
            }
            .contentShape(Rectangle())
            .onTapGesture { if !busy { focused = true } }
            .keyframeAnimator(initialValue: CGFloat.zero, trigger: failureCount) { content, offset in
                content.offset(x: reduceMotion ? 0 : offset)
            } keyframes: { _ in
                LinearKeyframe(-5, duration: 0.05)
                LinearKeyframe(5, duration: 0.08)
                LinearKeyframe(-3, duration: 0.07)
                LinearKeyframe(0, duration: 0.06)
            }
        }
        .privacySensitive()
    }

    private func field<Content: View>(_ label: String, @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(label).font(NewsFonts.footnote.weight(.medium)).foregroundStyle(Theme.inkMuted)
            content()
                .padding(.horizontal, 14)
                .frame(minHeight: 52)
                .background(Theme.sunken, in: RoundedRectangle(cornerRadius: 12))
                .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(Theme.line))
                .disabled(busy)
        }
    }

    private func clearError() {
        error = nil
        credentialRejected = false
    }

    private func submit() async {
        guard canSubmit, !busy else { return }
        busy = true
        clearError()
        defer { busy = false }
        do {
            if adminMode {
                try await session.adminLogin(username: username, password: password)
            } else {
                try await session.login(employeeID: code)
            }
        } catch {
            let message = error.localizedDescription
            self.error = message
            if !adminMode, (error as? APIError)?.isUnauthorized == true {
                credentialRejected = true
                if !reduceMotion { failureCount += 1 }
            }
            AccessibilityNotification.Announcement(message).post()
        }
    }
}

struct ServerSettingsView: View {
    @EnvironmentObject private var session: AppSession
    @Environment(\.dismiss) private var dismiss
    @State private var address = ""
    @State private var status: String?
    @State private var checking = false

    var body: some View {
        Form {
            Section {
                TextField("服务器地址", text: $address)
                    .keyboardType(.URL)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                Button("恢复默认（\(AppSession.defaultServer)）") { address = AppSession.defaultServer }
            } footer: {
                Text("一般不用改。只有服务器换了网址时才需要修改。")
            }
            Section {
                Button {
                    Task { await check() }
                } label: {
                    HStack {
                        Text("测试连接")
                        Spacer()
                        if checking { ProgressView() }
                    }
                }
                if let status { Text(status).font(NewsFonts.footnote) }
            }
        }
        .navigationTitle("服务器设置")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .cancellationAction) { Button("取消") { dismiss() } }
            ToolbarItem(placement: .confirmationAction) {
                Button("保存") {
                    session.serverAddress = AppSession.normalizedServer(address)
                    dismiss()
                }
                .disabled(address.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
        }
        .onAppear { address = session.serverAddress }
    }

    private struct Health: Decodable { let ok: Bool }

    private func check() async {
        checking = true
        defer { checking = false }
        do {
            let server = AppSession.routedServer(address, for: session.user?.newsroom)
            let health: Health = try await API(server: server, token: nil).get("/health")
            status = health.ok ? "连接正常，App 接口已开通。" : "服务器响应异常。"
        } catch {
            status = "连接失败：" + ((error as? LocalizedError)?.errorDescription ?? "无法连接")
        }
    }
}

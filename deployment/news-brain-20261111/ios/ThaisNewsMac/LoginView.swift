import SwiftUI

struct LoginView: View {
    @EnvironmentObject private var session: MacSession
    @FocusState private var codeFocused: Bool
    @State private var code = ""
    @State private var username = ""
    @State private var password = ""
    @State private var adminMode = false
    @State private var showLoginOptions = false
    @State private var showServer = false
    @State private var busy = false
    @State private var error: String?

    private var indicatedNewsroom: Newsroom? {
        adminMode ? nil : Newsroom(employeeCode: code)
    }

    private var canSubmit: Bool {
        if busy { return false }
        if adminMode { return !username.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && !password.isEmpty }
        return code.count == 7
    }

    var body: some View {
        VStack(spacing: 24) {
            header
            VStack(alignment: .leading, spacing: 12) {
                if adminMode {
                    Text("管理员账号").font(BrandType.noteStrong)
                    TextField("账号", text: $username).textContentType(.username).brandField()
                    Text("密码").font(BrandType.noteStrong)
                    SecureField("密码", text: $password).textContentType(.password).brandField().onSubmit(submit)
                } else {
                    Text("员工工号").font(BrandType.noteStrong)
                    staffCodeField
                }
                if let error {
                    Text(error).font(BrandType.body).foregroundStyle(Brand.caution)
                }
                Button(action: submit) {
                    HStack(spacing: 8) {
                        if busy { ProgressView().controlSize(.small).tint(.white) }
                        Text(busy ? "正在验证…" : "登录")
                        Image(systemName: "arrow.right")
                    }
                    .frame(maxWidth: .infinity)
                }
                .buttonStyle(.brandPrimaryLarge)
                .disabled(!canSubmit)
                if !session.isDefaultServer {
                    Button {
                        showServer = true
                    } label: {
                        Label("连接的服务器：\(session.serverLabel)", systemImage: "server.rack")
                    }
                    .buttonStyle(.link)
                    .disabled(busy)
                }
                if let privacyURL = try? session.api.url("/privacy") {
                    Link("隐私政策", destination: privacyURL)
                        .font(BrandType.caption)
                        .frame(maxWidth: .infinity)
                }
            }
            .frame(width: 360)
        }
        .padding(40)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .foregroundStyle(Brand.ink)
        .onAppear { codeFocused = !adminMode }
        .sheet(isPresented: $showServer) { MacLoginServerSettings() }
    }

    private var header: some View {
        VStack(spacing: 12) {
            Button {
                showLoginOptions.toggle()
            } label: {
                Image("BrandLogo")
                    .resizable()
                    .scaledToFit()
                    .frame(width: 60, height: 60)
                    .clipShape(Circle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("更多登录方式")
            .disabled(busy)
            .popover(isPresented: $showLoginOptions, arrowEdge: .bottom) {
                VStack(alignment: .leading, spacing: 12) {
                    Button(adminMode ? "用员工工号登录" : "管理员登录") {
                        showLoginOptions = false
                        adminMode.toggle()
                        error = nil
                        password = ""
                        if !adminMode { codeFocused = true }
                    }
                    Button("服务器设置") {
                        showLoginOptions = false
                        showServer = true
                    }
                }
                .buttonStyle(.borderless)
                .padding(14)
            }

            Text(indicatedNewsroom?.brand ?? "KPOS 新闻工作台")
                .font(BrandType.display)
                .foregroundStyle(Brand.deep)
            Text(adminMode ? "管理员登录" : "新闻视频和图文制作")
                .foregroundStyle(Brand.inkMuted)
        }
    }

    private var staffCodeField: some View {
        HStack(spacing: 10) {
            Text("MK-").font(BrandType.rowTitle)
                .accessibilityHidden(true)
            ZStack {
                HStack(spacing: 6) {
                    ForEach(0..<7, id: \.self) { index in
                        Text(index < code.count ? "•" : " ")
                            .font(BrandType.heading)
                            .frame(maxWidth: .infinity, minHeight: 32)
                            .overlay(alignment: .bottom) {
                                Rectangle()
                                    .fill(codeFocused && index == code.count ? Brand.purple : Brand.line)
                                    .frame(height: 1)
                            }
                    }
                }
                .allowsHitTesting(false)
                .accessibilityHidden(true)
                SecureField("", text: $code)
                    .textFieldStyle(.plain)
                    .font(.system(size: 1))
                    .foregroundStyle(.clear)
                    .opacity(0.03)
                    .frame(maxWidth: .infinity, minHeight: 44)
                    .focused($codeFocused)
                    .accessibilityLabel("员工工号，7位数字")
                    .disabled(busy)
                    .onSubmit(submit)
                    .onChange(of: code) { _, value in
                        let digits = String(value.filter { "0123456789".contains($0) }.prefix(7))
                        if digits != value { code = digits }
                        error = nil
                    }
            }
        }
        .padding(.horizontal, 14)
        .frame(height: 48)
        .background(Brand.sunken, in: RoundedRectangle(cornerRadius: 8))
        .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(codeFocused ? Brand.purple : Brand.line))
        .contentShape(Rectangle())
        .onTapGesture { if !busy { codeFocused = true } }
        .privacySensitive()
    }

    private func submit() {
        guard canSubmit else { return }
        let admin = adminMode
        let staffCode = code
        let account = username.trimmingCharacters(in: .whitespacesAndNewlines)
        let secret = password
        busy = true
        error = nil
        Task {
            defer { busy = false }
            do {
                if admin {
                    try await session.adminLogin(username: account, password: secret)
                } else {
                    try await session.login(employeeID: staffCode)
                }
                password = ""
            } catch {
                self.error = error.localizedDescription
            }
        }
    }
}

private struct MacLoginServerSettings: View {
    @EnvironmentObject private var session: MacSession
    @Environment(\.dismiss) private var dismiss
    @State private var address = ""
    @State private var result: String?
    @State private var checking = false

    private var server: String? {
        guard !address.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return nil }
        let value = MacSession.normalizedServer(address)
        guard let parts = URLComponents(string: value),
              let scheme = parts.scheme, ["https", "http"].contains(scheme),
              let host = parts.host, !host.isEmpty, parts.user == nil, parts.password == nil,
              parts.query == nil, parts.fragment == nil else { return nil }
        return value
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("服务器设置").font(BrandType.title)
            TextField("服务器地址", text: $address).brandField()
                .accessibilityLabel("服务器地址")
                .onChange(of: address) { _, _ in result = nil }
            Text("一般不用改。只有服务器换了网址时才需要修改。")
                .font(BrandType.caption).foregroundStyle(Brand.inkMuted)
            HStack {
                Button("恢复默认") { address = MacSession.defaultServer }
                Button("测试连接", action: check).disabled(server == nil || checking)
                if checking { ProgressView().controlSize(.small) }
            }
            .buttonStyle(.brandQuiet)
            if let result { Text(result).font(BrandType.body) }
            HStack {
                Spacer()
                Button("取消") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("保存") {
                    guard let server else { return }
                    session.serverAddress = server
                    dismiss()
                }
                .buttonStyle(.brandPrimary)
                .keyboardShortcut(.defaultAction)
                .disabled(server == nil)
            }
        }
        .padding(24)
        .frame(width: 450)
        .onAppear { address = session.serverAddress }
    }

    private struct Health: Decodable { let ok: Bool }

    private func check() {
        guard let server else { return }
        checking = true
        result = nil
        Task {
            defer { checking = false }
            let message: String
            do {
                let health: Health = try await API(server: server, token: nil).get("/health")
                message = health.ok ? "连接正常，App 接口已开通。" : "服务器响应异常。"
            } catch {
                message = "连接失败：" + error.localizedDescription
            }
            if self.server == server { result = message }
        }
    }
}

struct AccountView: View {
    @EnvironmentObject private var session: MacSession
    private var version: String {
        let info = Bundle.main.infoDictionary
        return "\(info?["CFBundleShortVersionString"] as? String ?? "") (\(info?["CFBundleVersion"] as? String ?? ""))"
    }

    var body: some View {
        HStack(spacing: 0) {
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    HStack(spacing: 14) {
                        Text(String((session.user?.name ?? "").prefix(1)))
                            .font(.system(size: 28, weight: .heavy)).foregroundStyle(.white)
                            .frame(width: 64, height: 64).background(Brand.purple, in: Circle())
                        VStack(alignment: .leading, spacing: 4) {
                            Text(session.user?.name ?? "").font(BrandType.title)
                            if let user = session.user {
                                Text((session.isAdmin ? "管理员" : "编辑") + " · 工号 " + user.employeeId.prefix(2) + "****")
                                    .font(BrandType.body).foregroundStyle(Brand.inkMuted)
                            }
                        }
                    }
                    .padding(18)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .overlay(RoundedRectangle(cornerRadius: 14).strokeBorder(Brand.hairline))

                    VStack(spacing: 0) {
                        accountRow("工作区", value: session.brand)
                        Rectangle().fill(Brand.hairline).frame(height: 1)
                        accountRow("服务器", value: session.serverLabel)
                        Rectangle().fill(Brand.hairline).frame(height: 1)
                        accountRow("版本", value: version)
                    }
                    .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(Brand.hairline))

                    Text("AI 处理说明").font(.system(size: 17, weight: .bold))
                    if let notice = session.options?.processing {
                        Text(notice.summary).font(.system(size: 16)).lineSpacing(6)
                        HStack(spacing: 8) {
                            if let link = try? session.api.url(notice.privacyPath) {
                                Link(destination: link) { Text("查看隐私政策").wide() }
                                    .buttonStyle(BrandButtonStyle(large: true))
                            }
                            if session.hasProcessingConsent(notice) {
                                Button { session.revokeProcessingConsent() } label: { Text("撤回同意").wide() }
                                    .buttonStyle(BrandButtonStyle(large: true))
                            }
                        }
                        .frame(maxWidth: 420, alignment: .leading)
                    } else {
                        Text("服务器没有提供说明。").foregroundStyle(Brand.inkMuted)
                    }
                    Button(role: .destructive) { Task { await session.logout() } } label: {
                        Text("退出登录").wide()
                    }
                    .buttonStyle(BrandButtonStyle(kind: .quiet, large: true))
                    .frame(width: 200)
                    .padding(.top, 6)
                }
                .padding(.horizontal, Brand.gutter)
                .padding(.vertical, 20)
            }
            .frame(maxWidth: 720)
            Spacer(minLength: 0)
        }
        .brandPage("账号", back: false)
    }

    private func accountRow(_ label: String, value: String) -> some View {
        HStack {
            Text(label).font(.system(size: 16))
            Spacer()
            Text(value).font(.system(size: 16, weight: .semibold)).foregroundStyle(Brand.purple)
        }
        .padding(.horizontal, 14)
        .frame(height: 48)
    }
}

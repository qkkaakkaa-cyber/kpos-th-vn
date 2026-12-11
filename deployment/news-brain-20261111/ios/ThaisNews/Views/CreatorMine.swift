import SwiftUI

/// 米卡快剪普通版的「我的」，照设计图《米卡快剪-登录和首页》第 4 屏、《我的品牌》第 1 屏：
/// 紫色资料卡（头像、昵称、编辑、今天剩余视频 / 工具、累计成片）→ 我的品牌 → 口播风格、手机存储 → 协议、隐私、举报、注销 → 退出登录。
/// 员工账号仍用原来的 AccountView。
struct CreatorAccountView: View {
    @EnvironmentObject private var session: AppSession
    @State private var quota: CreatorQuota?
    @State private var brand: CreatorBrand?
    @State private var bio = ""
    @State private var confirmLogout = false

    var body: some View {
        Form {
            Section {
                profileCard
            }
            .listRowInsets(EdgeInsets())
            .listRowBackground(Color.clear)

            // 基础版服务器还没有 /creator/brand 时读不到，入口自动不显示；服务器上线后自动出现。
            if let brand {
            Section {
                NavigationLink { CreatorBrandView() } label: {
                    HStack(spacing: 12) {
                        CreatorLogoMark(brand: brand, image: nil, size: 44)
                        VStack(alignment: .leading, spacing: 2) {
                            Text("我的品牌").font(NewsFonts.body.weight(.bold)).foregroundStyle(Theme.ink)
                            Text("台标、署名、模板 · 用在我做的每条视频上")
                                .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                        }
                    }
                    .padding(.vertical, 4)
                }
            }
            }

            Section {
                NavigationLink("口播风格") {
                    Form { DefaultScriptStyleSection() }
                        .navigationTitle("口播风格")
                        .navigationBarTitleDisplayMode(.inline)
                }
                NavigationLink("手机存储") { CreatorStorageView() }
            }

            CreatorAccountSection()

            Section {
                Button("退出登录") { confirmLogout = true }
                    .frame(maxWidth: .infinity)
                    .foregroundStyle(Theme.inkMuted)
            } footer: {
                Text("版本 \(Self.appVersion)").frame(maxWidth: .infinity)
            }
        }
        .groupedPage()
        .navigationTitle("我的")
        .navigationBarTitleDisplayMode(.inline)
        .confirmationDialog("确定退出登录？", isPresented: $confirmLogout, titleVisibility: .visible) {
            Button("退出登录", role: .destructive) { Task { await session.logout() } }
        }
        .task(id: session.user?.name) {
            async let quota = try? session.creatorQuota()
            async let brand = try? session.creatorBrand()
            async let profile = try? session.creatorProfile()
            let (q, b, p) = await (quota, brand, profile)
            self.quota = q
            self.brand = b
            self.bio = p?.bio ?? ""
            if session.cachedJobs.isEmpty { await session.refreshHistory() }
        }
    }

    private var name: String {
        (session.user?.name).flatMap { $0.isEmpty ? nil : $0 } ?? "米卡快剪用户"
    }

    private var profileCard: some View {
        VStack(alignment: .leading, spacing: 18) {
            HStack(spacing: 12) {
                ZStack {
                    Circle().fill(.white.opacity(0.18))
                    Image(systemName: "person").font(.system(size: 22, weight: .semibold)).foregroundStyle(.white)
                    CreatorAvatar(size: 52)
                }
                .frame(width: 52, height: 52)
                VStack(alignment: .leading, spacing: 3) {
                    Text(name).font(NewsFonts.system(size: 20, weight: .heavy)).foregroundStyle(.white).lineLimit(1)
                    Text(bio.isEmpty ? "米卡快剪" : bio)
                        .font(NewsFonts.caption).foregroundStyle(.white.opacity(0.78)).lineLimit(1)
                }
                Spacer(minLength: 8)
                NavigationLink { CreatorProfileView() } label: {
                    Text("编辑 ›").font(NewsFonts.footnote.weight(.semibold)).foregroundStyle(.white.opacity(0.85))
                        .frame(minHeight: 44)
                }
                .buttonStyle(.plain)
            }
            HStack(spacing: 0) {
                stat(quota.map { "\($0.video.left)/\($0.video.limit)" } ?? "–", "今天剩余视频")
                divider
                stat(quota.map { "\($0.tools.left)/\($0.tools.limit)" } ?? "–", "今天剩余工具")
                divider
                stat("\(session.cachedJobs.filter(\.isComplete).count)", "累计成片")
            }
        }
        .padding(18)
        .background(LinearGradient(colors: [Color(light: 0x372084, dark: 0x2A1F55), Color(light: 0x5B44A8, dark: 0x3A2B78)],
                                   startPoint: .topLeading, endPoint: .bottomTrailing),
                    in: RoundedRectangle(cornerRadius: 18))
    }

    private var divider: some View {
        Rectangle().fill(.white.opacity(0.22)).frame(width: 1, height: 34)
    }

    private func stat(_ value: String, _ label: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(value).font(NewsFonts.system(size: 22, weight: .heavy).monospacedDigit()).foregroundStyle(.white)
            Text(label).font(NewsFonts.caption2).foregroundStyle(.white.opacity(0.78))
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.leading, 4)
    }

    private static var appVersion: String {
        let info = Bundle.main.infoDictionary
        let version = info?["CFBundleShortVersionString"] as? String ?? "1.0"
        let build = info?["CFBundleVersion"] as? String ?? "1"
        return "\(version) (\(build))"
    }
}

/// 普通版「我的 → 手机存储」：和员工版同样的清理规则，单独一页。
struct CreatorStorageView: View {
    @AppStorage(LocalStorage.keepDaysKey) private var keepDays = LocalStorage.defaultKeepDays
    @State private var usage: LocalStorage.Usage?
    @State private var confirmClear = false
    @State private var toast: String?

    var body: some View {
        Form {
            Section {
                if let usage {
                    LabeledContent("已下载的视频", value: usage.videoCount > 0
                                   ? "\(usage.videoCount)个 · \(Format.megabytes(usage.videoBytes))" : "无")
                    LabeledContent("素材和临时文件", value: usage.otherBytes > 0 ? Format.megabytes(usage.otherBytes) : "无")
                } else {
                    ProgressView("正在读取手机存储…")
                }
                Picker("自动删除下载的视频", selection: $keepDays) {
                    Text("3天后").tag(3)
                    Text("7天后").tag(7)
                    Text("30天后").tag(30)
                    Text("不自动删除").tag(0)
                }
                Button("清除全部缓存（\(Format.megabytes(usage?.totalBytes ?? 0))）") { confirmClear = true }
                    .foregroundStyle(Theme.ink)
                    .disabled((usage?.totalBytes ?? 0) == 0)
            } footer: {
                Text("下载的视频超过 2 GB 时会先清理最久没用的。上传成功后会清理素材副本。清除缓存不会删除相册中的视频。")
            }
        }
        .navigationTitle("手机存储")
        .navigationBarTitleDisplayMode(.inline)
        .task { await refresh() }
        .onChange(of: keepDays) { _, _ in
            Task {
                await Task.detached(priority: .utility) { LocalStorage.autoClean() }.value
                await refresh()
            }
        }
        .confirmationDialog("清除手机上的全部缓存？", isPresented: $confirmClear, titleVisibility: .visible) {
            Button("清除 \(Format.megabytes(usage?.totalBytes ?? 0))", role: .destructive) {
                LocalStorage.clearAll()
                Task { await refresh(); toast = "缓存已清除" }
            }
        } message: {
            Text("App 里的视频缓存和还没上传的素材会被删除；已保存到相册的视频不受影响。")
        }
        .toast($toast)
    }

    private func refresh() async {
        let current = await Task.detached(priority: .utility) { LocalStorage.usage() }.value
        guard !Task.isCancelled else { return }
        usage = current
    }
}

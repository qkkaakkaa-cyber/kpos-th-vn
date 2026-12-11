import SwiftUI

@main
struct ThaisNewsApp: App {
    @UIApplicationDelegateAdaptor(MediaDownloadAppDelegate.self) private var mediaDownloadDelegate
    @StateObject private var session = MediaDownloadAppDelegate.appSession

    init() {
        NewsFonts.register()
        KuaishouShare.register()
    }

    var body: some Scene {
        WindowGroup {
            RootView()
                .environmentObject(session)
                .environmentObject(session.albums)
                .environmentObject(session.tuwen)
                .environmentObject(session.downloads)
                .environmentObject(session.oneClick)
                .tint(Theme.brand)
                .preferredColorScheme(.light)
                .font(NewsFonts.body)
                .onOpenURL { url in
                    // 米卡快剪普通版：微信登录回调。
                    if WeChatLogin.handle(url) { return }
                    if TikTokShare.handleCallback(url) { return }
                    if !KuaishouShare.handleCallback(url) { DouyinShare.handleCallback(url) }
                }
                .onContinueUserActivity(NSUserActivityTypeBrowsingWeb) { activity in
                    if WeChatLogin.handle(activity) { return }
                    if let url = activity.webpageURL, !TikTokShare.handleCallback(url) {
                        _ = KuaishouShare.handleCallback(url)
                    }
                }
        }
    }
}

struct RootView: View {
    @Environment(\.scenePhase) private var scenePhase
    @EnvironmentObject private var session: AppSession

    var body: some View {
        Group {
            if session.isLoggedIn {
                if session.user?.isOperator == true {
                    let client = session.api
                    OperatorRootView(api: KPOSOperatorAPI(client: client) { [weak session] in
                        guard let session, session.api.token == client.token, session.api.server == client.server else { return }
                        session.signOutLocally()
                    })
                    .id(session.accountScope)
                } else {
                    MainTabView().id(session.accountScope + "|" + session.newsroom.rawValue)
                        // 上次没传完的作品，打开 App 就接着传。
                        .task { WorksQueue.shared.resumeAfterInterruption(session: session) }
                }
            } else {
                if AppEdition.isMika {
                    // 米卡快剪：普通用户微信 / Apple 登录；页面底部「员工登录」进工号登录。
                    CreatorLoginView()
                } else {
                    // 泰国中文社：和以前一样，工号登录。
                    LoginView()
                }
            }
        }
        .animation(.default, value: session.isLoggedIn)
        .alert("此工号已在其他设备登录", isPresented: $session.showSessionReplaced) {
            Button("知道了", role: .cancel) {}
        } message: {
            Text("当前设备已退出。")
        }
        .sheet(item: Binding(get: { session.workSimilarityPrompt }, set: { _ in })) { prompt in
            WorkSimilaritySheet(prompt: prompt,
                                continueUpload: { session.resolveWorkSimilarity(true, promptID: prompt.id) },
                                cancelUpload: { session.resolveWorkSimilarity(false, promptID: prompt.id) })
                .interactiveDismissDisabled()
                .onDisappear { session.resolveWorkSimilarity(false, promptID: prompt.id) }
        }
        .task {
            await Task.detached(priority: .background) { LocalStorage.autoClean() }.value
        }
        .task(id: "\(scenePhase)|\(session.token ?? "")") {
            guard scenePhase == .active, session.isLoggedIn else { return }
            await session.validate()
            while !Task.isCancelled, session.user?.singleDeviceLogin == true {
                do { try await Task.sleep(for: .seconds(10)) }
                catch { return }
                await session.validate()
            }
        }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active {
                WeChatLogin.shared.appBecameActive()
                // 用户在系统设置里停用了米卡快剪的「通过 Apple 登录」：自动退出。
                Task { if session.isCreator, await AppleLogin.isRevoked() { session.signOutLocally() } }
                BackgroundUploads.shared.endContinuationWindow()
                if session.user?.isOperator != true {
                    WorksQueue.shared.resumeAfterInterruption(session: session)
                }
            }
        }
        .onChange(of: "\(session.accountScope)|\(session.token ?? "")|\(scenePhase)|\(session.user?.isOperator ?? false)", initial: true) {
            let hasAccount = session.isLoggedIn && session.user != nil && session.user?.isOperator != true
            session.downloads.configure(scope: hasAccount ? session.accountScope : "",
                                        api: hasAccount ? session.api : nil,
                                        active: hasAccount && scenePhase == .active)
            session.oneClick.configure(scope: hasAccount ? session.accountScope : "",
                                       api: hasAccount ? session.api : nil,
                                       active: hasAccount && scenePhase == .active)
            session.tuwen.configure(scope: hasAccount ? session.accountScope : "",
                                    api: hasAccount ? session.api : nil,
                                    active: hasAccount && scenePhase == .active,
                                    hasConsent: session.hasStoredProcessingConsent)
        }
        .task(id: "\(session.isLoggedIn)-\(session.accountScope)-\(scenePhase)-\(session.jobsRevision)-\(session.user?.isOperator ?? false)") {
            let scope = session.accountScope
            let active = session.isLoggedIn && scenePhase == .active && session.user?.isOperator != true
            session.albums.setContext(scope: scope, active: active)
            guard active else { return }
            _ = try? await session.loadOptions(force: true)
            while !Task.isCancelled {
                await session.refreshHistory()
                guard !Task.isCancelled, scope == session.accountScope else { return }
                let processing = session.cachedJobs.contains { $0.isProcessing }
                let retryingHistory = session.newsroom == .thailand && session.historyError != nil
                do { try await Task.sleep(for: .seconds(processing || retryingHistory ? 10 : 30)) }
                catch { return }
            }
        }
    }
}

struct MainTabView: View {
    @Environment(\.horizontalSizeClass) private var sizeClass
    @EnvironmentObject private var session: AppSession
    @State private var lastWorkTab = "news"
    @State private var uploadReturnTab = "news"
    @State private var showBrain = false
    @State private var toolsExpanded = false
    private var showingAccount: Bool { selected == "account" }
    private var hasVietnamWorks: Bool { session.newsroom == .vietnam && session.worksBoardEnabled }
    private var showingVietnamWorks: Bool { hasVietnamWorks && selected == "works" }
    private var workSelection: Binding<String> {
        Binding(
            get: {
                let tab = showingAccount ? lastWorkTab : selected
                return hasVietnamWorks && tab == "works" ? "news" : tab
            },
            set: { if !showingAccount && !showingVietnamWorks { session.selectedTab = $0 } }
        )
    }

    private var selected: String { session.selectedTab }
    private var manualInSidebar: Bool { session.supports(.upload) && session.worksBoardEnabled }
    private var manualTab: (id: String, title: String, icon: String) {
        ("upload", HomeTool.manual.title, HomeTool.manual.symbol)
    }
    private var destinations: [(id: String, title: String, icon: String)] { [
        session.isCreator ? ("news", "首页", "square.grid.2x2") : ("news", "新闻", "newspaper"),
        ("stories", "图文", "photo.on.rectangle"),
        ("works", "作品", "square.stack.3d.up"), manualTab,
        ("military", "军事更新记录", "shield.lefthalf.filled"),
        session.isCreator ? ("jobs", "记录", "play.rectangle") : ("jobs", "记录", "film.stack"),
        session.isCreator ? ("account", "我的", "person") : ("account", "我的", "person.crop.circle")
    ].filter { tab in
        (tab.id != "stories" || (session.supports(.tuwen) && !session.isCreator))
        && (tab.id != "works" || session.worksBoardEnabled)
        && (tab.id != "military" || session.militaryUpdatesEnabled)
        && (tab.id != "upload" || session.supports(.upload))
    } }
    private var tabs: [(id: String, title: String, icon: String)] {
        // 手工剪辑仍是可打开的页面，作品栏启用时只把入口移到工具区。
        // 米卡快剪普通版底栏只有「首页 / 记录 / 我的」，手工剪辑从首页「创作工具」进。
        destinations.filter { $0.id != "upload" || (!manualInSidebar && !session.isCreator) }
    }

    var body: some View {
        HStack(spacing: 0) {
            if sizeClass == .regular {
                sidebar
                Rectangle().fill(Theme.line).frame(width: 1)
            }
            VStack(spacing: 0) {
                ZStack {
                    workTabs
                        .opacity(showingAccount || showingVietnamWorks ? 0 : 1)
                        .allowsHitTesting(!showingAccount && !showingVietnamWorks)
                        .accessibilityHidden(showingAccount || showingVietnamWorks)
                    if hasVietnamWorks {
                        worksNavigation
                            .opacity(showingVietnamWorks ? 1 : 0)
                            .allowsHitTesting(showingVietnamWorks)
                            .accessibilityHidden(!showingVietnamWorks)
                    }
                    if showingAccount {
                        NavigationStack { if session.isCreator { CreatorAccountView() } else { AccountView() } }
                            .frame(maxWidth: .infinity, maxHeight: .infinity)
                            .background(Theme.sunken)
                    }
                }
                if sizeClass != .regular {
                    HStack(spacing: 0) {
                        ForEach(tabs.filter { $0.id != "military" }, id: \.id) { tab in navigationButton(tab, compact: true) }
                    }
                    .padding(.top, 9).padding(.bottom, 5)
                    .background(Theme.surface.overlay(alignment: .top) {
                        Rectangle().fill(Theme.line).frame(height: 1)
                    })
                }
            }
        }
        .onChange(of: selected, initial: true) { previous, current in
            if current == "upload", previous != "upload" { uploadReturnTab = previous }
            if !showingAccount { lastWorkTab = selected }
        }
        .onChange(of: destinations.map(\.id), initial: true) { _, available in
            if !available.contains(lastWorkTab) { lastWorkTab = "news" }
            if !available.contains(selected) { session.selectedTab = "news" }
        }
        .task(id: session.accountScope) {
            _ = try? await session.loadOptions()
        }
    }

    private var sidebar: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 10) {
                BrandLogo(size: 36, newsroom: session.newsroom)
                Text(session.brand).font(NewsFonts.headline)
            }
            .padding(.bottom, 8)
            ScrollView {
                VStack(alignment: .leading, spacing: 6) {
                    ForEach(tabs.filter { $0.id != "account" }.prefix(1), id: \.id) { tab in navigationButton(tab, compact: false) }
                    if session.eventsEnabled {
                        sidebarAction("新闻大脑", request: "brain") { BrainPulseIcon(color: Theme.brand) }
                    }
                    ForEach(tabs.filter { $0.id != "account" }.dropFirst(), id: \.id) { tab in navigationButton(tab, compact: false) }
                    if session.toolsAvailable || manualInSidebar {
                        DisclosureGroup(isExpanded: $toolsExpanded) {
                            VStack(alignment: .leading, spacing: 6) {
                                sidebarTools
                            }
                        } label: {
                            Text("工具").font(NewsFonts.body.weight(.semibold))
                                .foregroundStyle(Theme.inkMuted)
                                .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                                .contentShape(Rectangle())
                        }
                        .padding(.horizontal, 12)
                        .padding(.top, 6)
                    }
                }
            }
            .frame(maxHeight: .infinity)
            sidebarAccount
                .layoutPriority(1)
        }
        .padding(16)
        .frame(width: 250)
        .frame(maxHeight: .infinity)
        .background(Theme.sunken)
    }

    @ViewBuilder
    private var sidebarTools: some View {
        if manualInSidebar {
            navigationButton(manualTab, compact: false)
        }
        if session.options?.downloadTools == true {
            sidebarAction("下载素材", request: EditorTool.download.rawValue) { Image(systemName: "arrow.down.to.line") }
        }
        if session.options?.downloadTools == true, session.options?.editorTools == true {
            sidebarAction("一键剪辑", request: EditorTool.oneclick.rawValue) { Image(systemName: "wand.and.stars") }
        }
        if session.eventDiscoveryEnabled {
            sidebarAction("找素材", request: EditorTool.discover.rawValue) { Image(systemName: "magnifyingglass") }
        }
        if session.options?.editorTools == true {
            sidebarAction("提取口播", request: EditorTool.script.rawValue) { Image(systemName: "waveform") }
            sidebarAction("改写风格", request: EditorTool.restyle.rawValue) { Image(systemName: "pencil") }
        }
    }

    private var sidebarAccount: some View {
        let name = session.user?.name ?? "我的"
        return Button { session.selectedTab = "account" } label: {
            HStack(spacing: 10) {
                Text(String((session.user?.name ?? "我").prefix(1)))
                    .font(NewsFonts.system(size: 16, weight: .heavy)).foregroundStyle(Theme.onBrand)
                    .frame(width: 40, height: 40)
                    .background(Theme.brand, in: Circle())
                VStack(alignment: .leading, spacing: 2) {
                    Text(name).font(NewsFonts.body.weight(.bold)).foregroundStyle(Theme.ink)
                        .fixedSize(horizontal: false, vertical: true)
                    Text(session.brand).font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                Image(systemName: "chevron.right").font(.caption.weight(.semibold)).foregroundStyle(Theme.inkMuted)
            }
            .padding(10)
            .background(selected == "account" ? Theme.brandSoft : Theme.surface, in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(Theme.line))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel("我的账号：\(name)")
    }

    private var workTabs: some View {
        TabView(selection: workSelection) {
            NavigationStack { HomeView(showBrain: $showBrain) }
                .id(session.homeNavigationID).tag("news").toolbar(.hidden, for: .tabBar)
            if session.supports(.tuwen) {
                NavigationStack { TuwenView() }.tag("stories").toolbar(.hidden, for: .tabBar)
            }
            if session.supports(.upload) {
                NavigationStack {
                    UploadView(newsroom: session.newsroom, onBack: {
                        session.selectedTab = destinations.contains { $0.id == uploadReturnTab } ? uploadReturnTab : "news"
                    })
                }
                .tag("upload").toolbar(.hidden, for: .tabBar)
            }
            JobsTab(isActive: selected == "jobs", initialJob: session.jobToOpen)
                .id(session.jobsNavigationID).tag("jobs").toolbar(.hidden, for: .tabBar)
            if session.worksBoardEnabled && !hasVietnamWorks {
                worksNavigation.tag("works").toolbar(.hidden, for: .tabBar)
            }
            if session.militaryUpdatesEnabled {
                NavigationStack { MilitaryUpdatesView() }
                    .tag("military").toolbar(.hidden, for: .tabBar)
            }
        }
        .toolbar(.hidden, for: .tabBar)
    }

    private var worksNavigation: some View {
        NavigationStack { WorksView() }.id(session.worksNavigationID)
    }

    /// 侧栏里的新闻大脑和工具：回到新闻栏目并打开对应页面，那一页的返回回到新闻首页。
    private func sidebarAction<Icon: View>(_ title: String, request: String, @ViewBuilder icon: () -> Icon) -> some View {
        Button {
            // 先回到新闻首页（会重建首页），下一拍再发请求，由新的首页打开对应页面。
            showBrain = false
            session.showNews()
            DispatchQueue.main.async { session.sidebarRequest = request }
        } label: {
            let isSelected = request == "brain" && selected == "news" && showBrain
            HStack(spacing: 12) {
                icon().frame(width: 24)
                Text(title).font(NewsFonts.body.weight(.medium))
                Spacer()
            }
            .padding(12)
            .foregroundStyle(isSelected ? Theme.brand : Theme.inkMuted)
            .background(isSelected ? Theme.brandSoft : Color.clear, in: RoundedRectangle(cornerRadius: 6))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(title)
        .accessibilityAddTraits(request == "brain" && selected == "news" && showBrain ? .isSelected : [])
    }

    private func navigationButton(_ tab: (id: String, title: String, icon: String), compact: Bool) -> some View {
        let isSelected = selected == tab.id && (tab.id != "news" || !showBrain)
        return Button {
            if tab.id == "news" {
                showBrain = false
                session.showNews()
            }
            else if tab.id == "jobs" { session.showHistory() }
            else { session.selectedTab = tab.id }
        } label: {
            Group {
                if compact {
                    VStack(spacing: 4) {
                        Image(systemName: tab.icon).font(NewsFonts.system(size: 20, weight: .semibold))
                        Text(tab.title).font(NewsFonts.caption2.weight(.medium))
                    }.frame(maxWidth: .infinity, minHeight: 42)
                } else {
                    HStack(spacing: 12) {
                        Image(systemName: tab.icon).frame(width: 24)
                        Text(tab.title).font(NewsFonts.body.weight(.medium))
                        Spacer()
                    }.padding(12)
                        .background(isSelected ? Theme.brandSoft : Color.clear,
                                    in: RoundedRectangle(cornerRadius: 6))
                }
            }
            .foregroundStyle(isSelected ? Theme.brand : Theme.inkMuted)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(tab.title)
        .accessibilityAddTraits(isSelected ? .isSelected : [])
    }
}

/// The app already has its own sidebar. A single navigation stack keeps the
/// record list visible on foldable phones instead of nesting a second sidebar.
struct JobsTab: View {
    var isActive: Bool
    @State private var path: NavigationPath

    init(isActive: Bool, initialJob: Job?) {
        self.isActive = isActive
        var initialPath = NavigationPath()
        if let initialJob { initialPath.append(initialJob) }
        _path = State(initialValue: initialPath)
    }

    var body: some View {
        NavigationStack(path: $path) { JobsView(isActive: isActive) }
    }
}

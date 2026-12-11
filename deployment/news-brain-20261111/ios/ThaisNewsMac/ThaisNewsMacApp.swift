import AppKit
import SwiftUI

/// 泰国中文社 Mac 版。和 iPhone 版共用 Core/API.swift、Core/Models.swift、Core/Keychain.swift，
/// 连同一套 /api/mobile/v1 接口；界面是桌面布局（侧栏 + 内容区）。
@main
struct ThaisNewsMacApp: App {
    @StateObject private var session = MacSession()

    var body: some Scene {
        WindowGroup {
            RootView()
                .environmentObject(session)
                .frame(minWidth: 1120, minHeight: 720)
                .tint(Brand.purple)
                .buttonStyle(.brand)
                .background(Brand.surface)
                // 界面固定浅色：系统设成深色时也保持品牌的白底紫色。
                .preferredColorScheme(.light)
                .onAppear {
                    NSApp.appearance = NSAppearance(named: .aqua)
                    DispatchQueue.main.async {
                        for window in NSApp.windows { window.isMovableByWindowBackground = true }
                    }
                }
        }
        .defaultSize(width: 1440, height: 900)
        .windowStyle(.hiddenTitleBar)
        .commands {
            CommandGroup(replacing: .newItem) {}
        }
    }
}

struct RootView: View {
    @EnvironmentObject private var session: MacSession

    var body: some View {
        Group {
            if session.isLoggedIn {
                MainView().id(session.accountScope)
            } else {
                LoginView()
            }
        }
        .task { await session.validate() }
    }
}

enum SidebarItem: String, Hashable, Identifiable {
    case news, brain, stories, manual, jobs, download, discover, script, restyle, account
    var id: SidebarItem { self }
    var title: String {
        switch self {
        case .news: "新闻"
        case .brain: "新闻大脑"
        case .stories: "图文"
        case .manual: "手工模式"
        case .jobs: "记录"
        case .download: "下载素材"
        case .discover: "找素材"
        case .script: "提取口播"
        case .restyle: "改写风格"
        case .account: "账号"
        }
    }
    var icon: String {
        switch self {
        case .news: "newspaper"
        case .brain: "circle.hexagongrid"
        case .stories: "photo.on.rectangle"
        case .manual: "square.and.arrow.up"
        case .jobs: "film.stack"
        case .download: "arrow.down.to.line"
        case .discover: "magnifyingglass"
        case .script: "waveform"
        case .restyle: "pencil"
        case .account: "person.crop.circle"
        }
    }
}

struct MainView: View {
    @EnvironmentObject private var session: MacSession
    @State private var selection: SidebarItem? = .news
    /// 每个栏目各记各的页面层级，切到别的栏目再回来还在原来那一页。
    @State private var paths: [SidebarItem: NavigationPath] = [:]
    @StateObject private var workbench = Workbench()

    /// 按账号权限显示。新闻大脑只对泰国工作区且服务器开通时出现。
    private var pages: [SidebarItem] {
        var result: [SidebarItem] = [.news]
        if session.eventsEnabled { result.append(.brain) }
        if session.supports(.tuwen) || session.supports(.upload) { result.append(.stories) }
        if session.supports(.upload) { result.append(.manual) }
        return result + [.jobs]
    }

    /// 工具放在侧栏里，各开各的页面。
    private var tools: [SidebarItem] {
        var result: [SidebarItem] = []
        if session.options?.downloadTools == true { result.append(.download) }
        if session.eventsEnabled { result.append(.discover) }
        if session.options?.editorTools == true { result += [.script, .restyle] }
        return result
    }

    private var items: [SidebarItem] { pages + tools + [.account] }

    var body: some View {
        let section = selection ?? .news
        HStack(spacing: 0) {
            BrandSidebar(pages: pages, tools: tools, selection: $selection, brand: session.brand,
                         userName: session.user?.name ?? "", userDetail: session.serverLabel == "正式" ? session.brand : "服务器：" + session.serverLabel)
            NavigationStack(path: Binding(
                get: { paths[section] ?? NavigationPath() },
                set: { paths[section] = $0 })) {
                Group {
                    switch section {
                    case .news: NewsView()
                    case .brain: BrainView()
                    case .stories: MaterialsView()
                    case .manual: UploadView(prefillTitle: "", prefillText: "", root: true)
                    case .jobs: JobsView()
                    case .download: DownloadToolView(prefill: "", root: true)
                    case .discover: DiscoverToolView()
                    case .script: EditorToolView(kind: .script)
                    case .restyle: EditorToolView(kind: .restyle)
                    case .account: AccountView()
                    }
                }
                .appRoutes(session: session, workbench: workbench)
            }
            .id(section)
            .environmentObject(workbench)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(Brand.surface)
        }
        .ignoresSafeArea()
        .task {
            _ = try? await session.loadOptions()
            await session.refreshJobs()
        }
        .onChange(of: items) { _, visible in
            if let selection, !visible.contains(selection) { self.selection = .news }
        }
        .onChange(of: session.jobsRevision) { _, _ in selection = .jobs }
        .onChange(of: session.recordsRevision) { _, _ in selection = .jobs }
    }
}

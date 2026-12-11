import SwiftUI

struct ArticleRoute: Hashable {
    let url: String
    let title: String
}

struct StoryRoute: Hashable {
    let url: String
    let title: String
}

struct ImagesRoute: Hashable {
    let url: String
    let title: String
}

struct CopyRoute: Hashable {
    let url: String
    let title: String
    var format = "platform"
}

struct DownloadRoute: Hashable {
    var text = ""
}

/// 带着一段文字去「找素材」（下载页的深度搜索）。
struct DiscoverRoute: Hashable {
    var text = ""
}

struct UploadRoute: Hashable {
    var title = ""
    var text = ""
}

struct BrainOpen: Hashable {
    let id: Int
    let title: String
}

extension View {
    /// 各栏目共用的下一级页面。每个工具都是独立的一页，返回时回到来的那篇新闻或那个事件。
    func appRoutes(session: MacSession, workbench: Workbench) -> some View {
        self
            .navigationDestination(for: ArticleRoute.self) {
                ArticleView(url: $0.url, title: $0.title).environmentObject(session).environmentObject(workbench)
            }
            .navigationDestination(for: StoryRoute.self) {
                StoryView(url: $0.url, title: $0.title).environmentObject(session).environmentObject(workbench)
            }
            .navigationDestination(for: ImagesRoute.self) {
                FindImagesView(url: $0.url, title: $0.title).environmentObject(session).environmentObject(workbench)
            }
            .navigationDestination(for: CopyRoute.self) {
                ShareCopyView(url: $0.url, title: $0.title, format: $0.format)
                    .environmentObject(session).environmentObject(workbench)
            }
            .navigationDestination(for: DiscoverRoute.self) {
                DiscoverToolView(prefill: $0.text, root: false).environmentObject(session).environmentObject(workbench)
            }
            .navigationDestination(for: DownloadRoute.self) {
                DownloadToolView(prefill: $0.text).environmentObject(session)
            }
            .navigationDestination(for: UploadRoute.self) {
                UploadView(prefillTitle: $0.title, prefillText: $0.text).environmentObject(session)
            }
            .navigationDestination(for: BrainOpen.self) {
                BrainDetailView(eventID: $0.id, title: $0.title).environmentObject(session)
            }
            .navigationDestination(for: WatchKeywordRoute.self) { keyword in
                BrandForm {
                    ForEach(keyword.events, id: \.id) { event in
                        BrandRow(value: event) {
                            Text(event.title).font(BrandType.rowTitle)
                        }
                    }
                }
                .brandPage(keyword.keyword, subtitle: "\(keyword.events.count) 个相关事件")
            }
    }
}

/// 工具页的结果和已选素材，按新闻链接保存。从工具页返回、再进去，或回到新闻点生成，都还在。
@MainActor
final class Workbench: ObservableObject {
    @Published var images: [String: FoundImages] = [:]
    @Published var picked: [String: Set<String>] = [:]
    @Published var stories: [String: StoryTimeline] = [:]
    @Published var copies: [String: ShareCopy] = [:]
    @Published var editedCopies: [String: (title: String, body: String)] = [:]

    /// 选好的图，按找图结果的顺序；不足 2 张时不带。
    func pictures(for url: String) -> [String]? {
        guard let chosen = picked[url], chosen.count >= 2, let found = images[url] else { return nil }
        return Array(found.images.map(\.path).filter { chosen.contains($0) }.prefix(8))
    }
}

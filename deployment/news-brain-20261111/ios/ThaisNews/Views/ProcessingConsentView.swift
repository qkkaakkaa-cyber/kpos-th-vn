import SwiftUI

struct ProcessingNotice: Decodable, Identifiable {
    let version: String
    let services: [String]
    let summary: String
    let privacyPath: String
    // Reordering the same providers does not change what the user agreed to.
    var id: String { ([version] + Set(services).sorted()).joined(separator: "|") }

    func matchesLegacyID(_ value: String) -> Bool {
        guard value.hasPrefix(version) else { return false }
        let disclosed = value.dropFirst(version.count).split(separator: "|").map(String.init)
        return Set(disclosed) == Set(services)
    }
}

struct ProcessingConsentView: View {
    let notice: ProcessingNotice
    let onAllow: () -> Void
    @EnvironmentObject private var session: AppSession
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 20) {
                    Text("一次性 AI 处理授权").font(NewsFonts.title2.bold())
                    Text("同意后，此工号可直接使用写稿、配音和配图等功能。")
                        .font(NewsFonts.subheadline.weight(.medium))
                    Text(notice.summary)
                    Text("服务提供方：" + notice.services.joined(separator: "、"))
                        .font(NewsFonts.subheadline.weight(.semibold))
                    Text("可以先浏览新闻，也可以在「我的」里撤回授权。")
                    if let url = try? session.api.publicPage(notice.privacyPath, for: session.newsroom) {
                        Link("阅读隐私政策和数据删除方式", destination: url)
                    }
                }
                .padding(24)
            }
            .safeAreaInset(edge: .bottom) {
                Button("同意并继续") {
                    session.allowProcessing(notice)
                    dismiss()
                    onAllow()
                }
                .buttonStyle(PrimaryButtonStyle())
                .padding(20)
            }
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("暂不同意") { dismiss() }
                }
            }
        }
    }
}

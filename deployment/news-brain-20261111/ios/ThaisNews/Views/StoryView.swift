import SwiftUI
import UIKit

/// 来龙去脉：一篇可以直接读的完整新闻稿，另一个页签是时间线和逐条来源；
/// 底部固定「生成快讯」「生成深度」，都先进制作确认页，点「开始生成」才提交。
struct StoryView: View {
    @EnvironmentObject private var session: AppSession
    @EnvironmentObject private var records: TuwenRecords
    let record: TuwenRecord
    @State private var toast: String?
    @State private var tab = Tab.article
    @State private var draft: GenerationDraft?
    private var story: StoryTimeline? { record.story }

    private enum Tab: Hashable { case article, timeline }

    /// 同一篇稿在「一键找图」里选好的图（至少 2 张才带过去，否则确认页会因为图不够拦住）。
    private var pickedPictures: [String]? {
        guard let found = records.records.last(where: { $0.tool == .images && $0.url == record.url && $0.images != nil }),
              let images = found.images?.images.map(\.path) else { return nil }
        let chosen = found.selected ?? Set(images)
        let picked = Array(images.filter { chosen.contains($0) }.prefix(8))
        return picked.count >= 2 ? picked : nil
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                if let story {
                    Picker("内容", selection: $tab) {
                        Text("正文").tag(Tab.article)
                        Text("时间线和来源 · \(story.timeline.count)").tag(Tab.timeline)
                    }
                    .pickerStyle(.segmented)
                    if tab == .article { article(story) } else { timeline(story) }
                } else {
                    Text(record.title).font(NewsFonts.headline).foregroundStyle(Theme.ink)
                    TuwenRecordStatus(record: record, hint: "从\(session.brand)以往报道里整理这件事的完整正文和时间线。")
                }
            }
            .padding(20)
            .readableWidth()
        }
        .background(Theme.surface)
        .navigationTitle("来龙去脉")
        .navigationBarTitleDisplayMode(.inline)
        .safeAreaInset(edge: .bottom) { if let story { bottomBar(story) } }
        .sheet(item: $draft) { draft in
            GenerateSheet(draft: draft, newsroom: session.newsroom) { job in session.submitted(job) }
        }
        .toast($toast)
    }

    // MARK: 正文

    @ViewBuilder
    private func article(_ story: StoryTimeline) -> some View {
        if story.hasArticle {
            VStack(alignment: .leading, spacing: 12) {
                Text(story.headline ?? "").font(NewsFonts.title2.weight(.bold)).foregroundStyle(Theme.ink)
                    .textSelection(.enabled)
                Text(basisLine(story)).font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                ForEach(Array(story.paragraphs.enumerated()), id: \.offset) { _, paragraph in
                    Text(paragraph).font(NewsFonts.body).lineSpacing(6).foregroundStyle(Theme.ink)
                        .textSelection(.enabled)
                }
            }
            if story.singleSource == true {
                note("目前只找到这一篇报道，正文只能写到这一篇里有的内容。", caution: true)
            }
            if let issues = story.check, !issues.isEmpty {
                note("发出前请核对：" + issues.map { "\($0.value)（\($0.reason)）" }.joined(separator: "；"), caution: true)
            }
        } else {
            // 旧记录或旧版服务器：没有完整正文，先显示摘要，并给出重新整理的入口。
            VStack(alignment: .leading, spacing: 8) {
                Text(story.title).font(NewsFonts.title3.weight(.bold)).foregroundStyle(Theme.ink)
                if !story.summary.isEmpty {
                    Text(story.summary).font(NewsFonts.body).lineSpacing(5).foregroundStyle(Theme.ink)
                }
                if !story.now.isEmpty {
                    Text(story.now).font(NewsFonts.body).lineSpacing(5).foregroundStyle(Theme.ink)
                }
            }
            note("这条是之前整理的，还没有完整正文。", caution: false)
            Button("重新整理，写出完整正文") { records.retry(record.id) }
                .buttonStyle(OutlineButtonStyle())
        }
        Button {
            UIPasteboard.general.string = story.text
            toast = story.hasArticle ? "已复制标题、正文和来源" : "已复制"
        } label: {
            Label("复制全文（含标题和来源）", systemImage: "doc.on.doc")
        }
        .buttonStyle(SoftButtonStyle(height: 44))
        if !story.basis.isEmpty {
            VStack(alignment: .leading, spacing: 6) {
                Text("来源").font(NewsFonts.caption.weight(.semibold)).foregroundStyle(Theme.inkMuted)
                ForEach(story.basis, id: \.self) { sourceLink(title: $0.title, date: $0.date, url: $0.url) }
            }
        }
    }

    private func basisLine(_ story: StoryTimeline) -> String {
        let count = story.basis.count
        let chars = (story.body ?? "").filter { !$0.isWhitespace }.count
        return (count > 0 ? "依据 \(count) 篇报道整理 · " : "") + "\(chars) 字 · 发出前请编辑核对"
    }

    // MARK: 时间线和来源

    @ViewBuilder
    private func timeline(_ story: StoryTimeline) -> some View {
        Text("正文里写到的事都能在这里找到出处，点来源打开原文核对。")
            .font(NewsFonts.footnote).foregroundStyle(Theme.inkMuted)
        VStack(alignment: .leading, spacing: 0) {
            ForEach(Array(story.timeline.enumerated()), id: \.offset) { index, event in
                let last = index == story.timeline.count - 1
                HStack(alignment: .top, spacing: 12) {
                    VStack(spacing: 0) {
                        Circle()
                            .fill(last ? Theme.brand : Theme.surface)
                            .overlay(Circle().stroke(Theme.brand, lineWidth: 2))
                            .frame(width: 12, height: 12)
                            .padding(.top, 4)
                        if !last {
                            Rectangle().fill(Theme.brandLine).frame(width: 2).frame(maxHeight: .infinity)
                        }
                    }
                    .frame(width: 12)
                    VStack(alignment: .leading, spacing: 4) {
                        Text(event.date).font(NewsFonts.caption.weight(.bold)).foregroundStyle(Theme.brand)
                        Text(event.text).font(NewsFonts.subheadline).foregroundStyle(Theme.ink)
                            .fixedSize(horizontal: false, vertical: true)
                        if let title = event.sourceTitle, !title.isEmpty {
                            sourceLink(title: title, date: event.sourceDate ?? "", url: event.sourceUrl)
                        }
                    }
                    .padding(.bottom, last ? 0 : 16)
                }
            }
        }
        if story.timeline.allSatisfy({ ($0.sourceTitle ?? "").isEmpty }) && !story.basis.isEmpty {
            // 旧记录没有逐条出处，列出整理时用到的报道。
            VStack(alignment: .leading, spacing: 6) {
                Text("整理时用到的报道").font(NewsFonts.caption.weight(.semibold)).foregroundStyle(Theme.inkMuted)
                ForEach(story.basis, id: \.self) { sourceLink(title: $0.title, date: $0.date, url: $0.url) }
            }
        }
    }

    @ViewBuilder
    private func sourceLink(title: String, date: String, url: String?) -> some View {
        let label = [date, title].filter { !$0.isEmpty }.joined(separator: "  ")
        if let url, !url.isEmpty {
            NavigationLink {
                ArticlePreviewView(url: url, fallbackTitle: title)
            } label: {
                Text(label + " ›").font(NewsFonts.caption).foregroundStyle(Theme.brand)
                    .multilineTextAlignment(.leading)
            }
            .buttonStyle(.plain)
        } else {
            Text(label).font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
        }
    }

    private func note(_ text: String, caution: Bool) -> some View {
        Text(text).font(NewsFonts.footnote)
            .foregroundStyle(caution ? Theme.cautionInk : Theme.inkMuted)
            .padding(12)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(caution ? Theme.cautionSoft : Theme.sunken, in: RoundedRectangle(cornerRadius: 8))
    }

    // MARK: 制作入口

    private func bottomBar(_ story: StoryTimeline) -> some View {
        VStack(spacing: 6) {
            HStack(spacing: 8) {
                if session.supports(.quick) {
                    Button { open(story, deep: false) } label: { Text("生成快讯") }
                        .buttonStyle(OutlineButtonStyle())
                }
                if session.supports(.deep), session.options?.briefVideo == true {
                    Button { open(story, deep: false, brief: true) } label: { Text("1分钟看懂") }
                        .buttonStyle(OutlineButtonStyle())
                }
                if session.supports(.deep) {
                    Button { open(story, deep: true) } label: { Text("生成深度") }
                        .buttonStyle(PrimaryButtonStyle())
                }
            }
            Text("先进确认页，带着这篇正文" + (pickedPictures.map { "和已选的 \($0.count) 张图" } ?? "") + "；点「开始生成」才提交。")
                .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                .multilineTextAlignment(.center)
        }
        .padding(.horizontal, 20)
        .padding(.vertical, 10)
        .background(Theme.surface.overlay(alignment: .top) { Rectangle().fill(Theme.line).frame(height: 1) })
    }

    /// 只打开确认页；提交由确认页里的「开始生成」触发。
    private func open(_ story: StoryTimeline, deep: Bool, brief: Bool = false) {
        let background = story.hasArticle
            ? [story.headline ?? "", story.body ?? ""].joined(separator: "\n")
            : ([story.summary] + story.timeline.map { "\($0.date) \($0.text)" } + [story.now])
                .filter { !$0.isEmpty }.joined(separator: "\n")
        draft = GenerationDraft(url: record.url, title: story.title.isEmpty ? record.title : story.title, deep: deep, brief: brief,
                                pictures: pickedPictures, storyBackground: String(background.prefix(6000)))
    }
}

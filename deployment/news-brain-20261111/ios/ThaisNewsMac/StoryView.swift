import SwiftUI

/// 事件全文：把这件事此前的报道整理成一篇完整新闻稿（标题 + 连续正文），另一页是时间线和来源。
/// 整理和生成都要编辑点了才开始。
struct StoryView: View {
    let url: String
    let title: String
    @EnvironmentObject private var session: MacSession
    @EnvironmentObject private var workbench: Workbench
    @State private var tab = 0
    @State private var running = false
    @State private var step = ""
    @State private var error: String?
    @State private var notice: ProcessingNotice?
    @State private var draft: GenerationDraft?
    @State private var copied = false
    @State private var retry = false

    private var story: StoryTimeline? { workbench.stories[url] }

    var body: some View {
        HStack(spacing: 0) {
            if let story {
                BrandColumn {
                    HStack {
                        StepTitle(title: "全文", detail: "依据 \(story.basis.count) 条报道整理")
                        Spacer()
                        Button(copied ? "已复制" : "复制全文（含标题和来源）") {
                            Clipboard.copy(story.text)
                            copied = true
                        }
                    }
                    article(story)
                }
                BrandColumn(width: 440, tinted: true) {
                    StepTitle(title: "时间线和来源")
                    timeline(story)
                    Rectangle().fill(Brand.hairline).frame(height: 1)
                    HStack(spacing: 8) {
                        if session.supports(.quick) {
                            Button { draft = makeDraft(story, deep: false) } label: { Text("生成快讯").wide() }
                                .buttonStyle(BrandButtonStyle(kind: .quiet, large: true))
                        }
                        if session.supports(.deep) {
                            Button { draft = makeDraft(story, deep: true) } label: { Text("生成深度").wide() }
                                .buttonStyle(.brandPrimaryLarge)
                        }
                    }
                    Text("点了先进确认页，带着全文、来源和已选的图；确认后才提交。")
                        .font(BrandType.body).foregroundStyle(Brand.inkMuted)
                }
            } else {
                VStack(spacing: 16) {
                    if running {
                        ProgressView()
                        Text(step.isEmpty ? "正在读取相关报道…" : step).font(BrandType.reading).foregroundStyle(Brand.inkMuted)
                    } else {
                        Text("把这件事此前的报道整理成一篇完整新闻稿").font(BrandType.title)
                        Text("只使用当前能读取并核实的报道；来源不足时会如实说明。")
                            .font(BrandType.reading).foregroundStyle(Brand.inkMuted)
                        if let error { NoteBox(text: error, caution: true).frame(maxWidth: 520) }
                        Button(error == nil ? "开始整理" : "重试") { session.withConsent($notice, error: $error) { start() } }
                            .buttonStyle(.brandPrimaryLarge)
                    }
                }
                .padding(40)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .brandPage("来龙去脉", subtitle: title) {
            if story != nil {
                Button("重新整理") { retry = true; workbench.stories[url] = nil; session.withConsent($notice, error: $error) { start() } }
                    .disabled(running)
            }
        }
        .consentGate($notice) { start() }
        .sheet(item: $draft) { GenerateSheet(draft: $0) }
    }

    @ViewBuilder
    private func article(_ story: StoryTimeline) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            if story.hasArticle {
                Text(story.headline ?? "").font(BrandType.title).textSelection(.enabled)
                if story.singleSource == true {
                    NoteBox(text: "目前只读到一篇报道，正文只写这一篇里有的内容。", caution: true)
                }
                ForEach(Array(story.paragraphs.enumerated()), id: \.offset) { _, paragraph in
                    Text(paragraph).font(.body).lineSpacing(6).textSelection(.enabled)
                }
                if let issues = story.check, !issues.isEmpty {
                    VStack(alignment: .leading, spacing: 6) {
                        Text("发稿前请核对").font(BrandType.bodyStrong)
                        ForEach(issues, id: \.self) { issue in
                            Text("· \(issue.value)：\(issue.reason)").font(BrandType.body)
                        }
                    }
                    .padding(12)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(Palette.cautionSoft, in: RoundedRectangle(cornerRadius: 8))
                }
            } else {
                Text(story.title).font(BrandType.title)
                Text(story.summary).lineSpacing(6).textSelection(.enabled)
                NoteBox(text: "这是旧版整理的结果，没有完整正文。点右上角「重新整理」可以写出完整正文。")
            }
        }
    }

    @ViewBuilder
    private func timeline(_ story: StoryTimeline) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            ForEach(story.timeline, id: \.self) { event in
                HStack(alignment: .top, spacing: 12) {
                    Text(event.date).font(BrandType.body.monospacedDigit()).foregroundStyle(Palette.brand)
                        .frame(width: 96, alignment: .leading)
                    VStack(alignment: .leading, spacing: 3) {
                        Text(event.text).textSelection(.enabled)
                        if let source = event.sourceTitle, !source.isEmpty {
                            if let link = event.sourceUrl, !link.isEmpty {
                                NavigationLink("出自：" + source, value: ArticleRoute(url: link, title: source))
                                    .buttonStyle(.link).font(BrandType.caption)
                            } else {
                                Text("出自：" + source).font(BrandType.caption).foregroundStyle(Brand.inkMuted)
                            }
                        }
                    }
                }
            }
            if !story.facts.isEmpty {
                Text("关键事实").font(BrandType.bodyStrong).padding(.top, 8)
                ForEach(story.facts, id: \.self) { fact in
                    LabeledContent(fact.label, value: fact.value)
                }
            }
            Text("依据的报道（\(story.basis.count) 篇）").font(BrandType.bodyStrong).padding(.top, 8)
            ForEach(story.basis, id: \.self) { item in
                if let link = item.url, !link.isEmpty {
                    NavigationLink(value: ArticleRoute(url: link, title: item.title)) {
                        Text([item.date, item.title].filter { !$0.isEmpty }.joined(separator: "  "))
                    }
                    .buttonStyle(.link)
                } else {
                    Text([item.date, item.title].filter { !$0.isEmpty }.joined(separator: "  "))
                }
            }
        }
    }

    private func makeDraft(_ story: StoryTimeline, deep: Bool) -> GenerationDraft {
        let background = story.hasArticle ? [story.headline ?? "", story.body ?? ""].joined(separator: "\n\n") : story.text
        return GenerationDraft(url: url, title: story.headline ?? story.title, deep: deep,
                               pictures: workbench.pictures(for: url),
                               storyBackground: String(background.prefix(6000)))
    }

    private func start() {
        guard !running else { return }
        running = true
        let again = retry || error != nil
        error = nil
        step = ""
        copied = false
        retry = false
        Task {
            defer { running = false }
            do {
                let result: StoryTimeline = try await TaskPoller.run(
                    session.api, path: "/tuwen/story", query: [URLQueryItem(name: "url", value: url)],
                    retry: again) { step = $0 }
                workbench.stories[url] = result
            } catch is CancellationError {
            } catch {
                self.error = session.message(for: error)
            }
        }
    }
}

import SwiftUI
import UIKit

struct ShareTuwenFormatPicker: View {
    @Binding var selection: ShareTuwenView.Format

    var body: some View {
        Picker("格式", selection: $selection) {
            ForEach(ShareTuwenView.Format.allCases) { Text($0.name).tag($0) }
        }
        .pickerStyle(.segmented)
    }
}

/// Share the edited copy and selected images through the receiving app’s system extension.
struct ShareTuwenView: View {
    let record: TuwenRecord
    let formatSelection: Binding<Format>
    private var format: Format { Format(rawValue: record.format) ?? .platform }
    private var pictures: [String] { record.pictures }

    enum Format: String, CaseIterable, Identifiable {
        case platform, full
        var id: String { rawValue }
        var name: String { self == .platform ? "平台版 · 950字内" : "完整版" }
    }

    @EnvironmentObject private var session: AppSession
    @State private var preparingFiles = false
    @StateObject private var export = ArticleExport()
    @State private var systemShare: PreparedShare?
    @State private var copiedShareCaption = false
    @State private var showDouyinConsent = false
    @StateObject private var douyinReview = DouyinArticleReview()
    @State private var toast: String?
    @State private var videoDraft: GenerationDraft?
    @State private var coverPath: String?
    @State private var coverVisible = false

    private struct CoverRequest: Encodable { let title: String; let picture: String? }
    private struct CoverResult: Decodable { let path: String }

    private var copy: ShareCopy? { record.copy }
    private var selected: Set<String> { record.selected ?? Set(pictures.prefix(9)) }
    private var chosenPictures: [String] { pictures.filter { selected.contains($0) } }
    private var coverTitle: String {
        let edited = titleBinding.wrappedValue.trimmingCharacters(in: .whitespacesAndNewlines)
        return String((edited.isEmpty ? record.title : edited).prefix(100))
    }

    private var sharesPictures: Bool {
        !chosenPictures.isEmpty || (session.options?.tuwenCover == true && !coverTitle.isEmpty)
    }

    private var titleBinding: Binding<String> {
        Binding(get: { record.draft?.title ?? copy?.title ?? "" },
                set: { value in
                    let body = session.tuwen.record(record.id)?.draft?.body ?? copy?.body ?? ""
                    session.tuwen.edit(.init(title: value, body: body), for: record.id)
                })
    }

    private var bodyBinding: Binding<String> {
        Binding(get: { record.draft?.body ?? copy?.body ?? "" },
                set: { value in
                    let title = session.tuwen.record(record.id)?.draft?.title ?? copy?.title ?? ""
                    session.tuwen.edit(.init(title: title, body: value), for: record.id)
                })
    }

    private var charCount: Int {
        bodyBinding.wrappedValue.filter { !$0.isWhitespace }.count + (copy?.signoff.count ?? 0)
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                ShareTuwenFormatPicker(selection: formatSelection)

                if let copy {
                    editor(copy)
                } else {
                    TuwenRecordStatus(record: record,
                                      hint: format == .platform ? "按\(session.brand)编辑规范写平台版。" : "完整版也会整理之前的相关报道。")
                }
                if copy != nil, session.options?.tuwenCover == true {
                    Button("预览图文封面") { Task { await previewCover() } }
                        .buttonStyle(OutlineButtonStyle())
                        .disabled(preparingFiles)
                }
                pictureStrip
                if copy != nil && session.supports(.quick) {
                    Button {
                        videoDraft = GenerationDraft(url: record.url, title: titleBinding.wrappedValue,
                                                     pictures: chosenPictures,
                                                     excludedPictures: Set(pictures).subtracting(selected))
                    } label: {
                        Label("用所选配图做快讯", systemImage: "bolt")
                    }
                    .buttonStyle(OutlineButtonStyle())
                    .disabled(preparingFiles)
                }
            }
            .padding(20)
            .padding(.bottom, 8)
            .readableWidth()
        }
        .scrollDismissesKeyboard(.interactively)
        .background(Theme.surface)
        .navigationTitle("分享图文")
        .navigationBarTitleDisplayMode(.inline)
        .safeAreaInset(edge: .bottom) { if copy != nil { shareBar } }
        .toast($toast)
        .sheet(item: $systemShare) { request in
            NativeContentShare(request: request) { outcome in
                toast = outcome.articleMessage(copiedCaption: copiedShareCaption)
            }
        }
        .sheet(isPresented: $showDouyinConsent) {
            DouyinShareConsent { Task { await share(to: .douyin) } }
        }
        .modifier(DouyinArticleReviewPrompt(review: douyinReview, toast: $toast, current: { douyinSnapshot }))
        .sheet(item: $videoDraft) { draft in
            GenerateSheet(draft: draft, newsroom: session.newsroom) { job in session.submitted(job) }
        }
        .sheet(isPresented: $coverVisible) {
            if let coverPath { PhotoViewer(paths: [coverPath], index: 0) }
        }
    }

    private var pictureStrip: some View {
        EditableNewsPictures(url: record.url, title: record.title, paths: chosenPictures,
                             knownPaths: Set(pictures), records: session.tuwen) { path in
            session.tuwen.select(selected.subtracting([path]), for: record.id)
        } onAppend: { paths in
            session.tuwen.appendPictures(paths, to: record.id)
        } onRestore: { path in
            session.tuwen.select(selected.union([path]), for: record.id)
        }
        .id(record.id)
        .disabled(preparingFiles)
    }

    @ViewBuilder
    private func editor(_ copy: ShareCopy) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("文案").font(NewsFonts.subheadline.weight(.semibold)).foregroundStyle(Theme.ink)
                Spacer()
                Text("\(charCount) / \(copy.limit) 字")
                    .font(NewsFonts.caption.monospacedDigit().weight(.semibold))
                    .foregroundStyle(charCount > copy.limit ? Theme.cautionInk : Theme.accentInk)
            }
            TextField("标题", text: titleBinding, axis: .vertical)
                .font(NewsFonts.headline)
                .padding(12)
                .background(Theme.sunken, in: RoundedRectangle(cornerRadius: 10))
            TextEditor(text: bodyBinding)
                .font(NewsFonts.body)
                .lineSpacing(4)
                .scrollContentBackground(.hidden)
                .frame(minHeight: format == .platform ? 320 : 460)
                .padding(8)
                .background(Theme.sunken, in: RoundedRectangle(cornerRadius: 10))
            Text(copy.signoff)
                .font(NewsFonts.subheadline.weight(.semibold))
                .foregroundStyle(Theme.inkMuted)
                .frame(maxWidth: .infinity, alignment: .trailing)
            if !copy.tags.isEmpty {
                HStack(spacing: 6) {
                    ForEach(copy.tags, id: \.self) { Tag(text: "#\($0)", kind: .neutral) }
                }
            }
            Text("按《\(session.brand)新闻稿编辑规范》写：不出现其他媒体名称，结尾固定署名。可以直接改，改完再分享。")
                .font(NewsFonts.caption)
                .foregroundStyle(Theme.inkMuted)
        }
    }

    private var shareBar: some View {
        VStack(spacing: 8) {
            PostizPublishButton(title: titleBinding.wrappedValue, message: shareText, taskId: nil,
                                sourceUrl: record.url, pictures: { try await picturesForSharing(maximum: 10) })
            FacebookPublishButton(content: .article(pictures: chosenPictures, link: nil), message: shareText, height: 44,
                                  prepareContent: { .article(pictures: try await picturesForSharing(maximum: 10), link: nil) })
            ShareDestinationRow(directDouyin: session.newsroom == .thailand, openDouyinManually: {
                Task { await share(to: .douyin, openDouyinManually: true) }
            }) { app in Task { await share(to: app) } }
                .disabled(!sharesPictures && shareText.isEmpty)
            HStack(spacing: 8) {
                Button {
                    UIPasteboard.general.string = shareText
                    toast = "文案已复制"
                } label: { Label("复制文案", systemImage: "doc.on.doc") }
                    .buttonStyle(OutlineButtonStyle(height: 44))
                Button {
                    Task { await savePicturesOnly() }
                } label: {
                    Label("存相册", systemImage: "square.and.arrow.down")
                        .lineLimit(1).minimumScaleFactor(0.8)
                }
                .buttonStyle(OutlineButtonStyle(height: 44))
                .disabled(!sharesPictures)
                Button {
                    Task { await shareWithSystem() }
                } label: {
                    if preparingFiles { ProgressView().tint(.white) } else { Text("系统分享") }
                }
                .buttonStyle(PrimaryButtonStyle(height: 44))
                .accessibilityHint("打开系统分享面板")
                .disabled(!sharesPictures && shareText.isEmpty)
            }
        }
        .disabled(preparingFiles || systemShare != nil)
        .padding(.horizontal, 20)
        .padding(.vertical, 10)
        .readableWidth(600)
        .background(Theme.surface.overlay(alignment: .top) { Rectangle().fill(Theme.line).frame(height: 1) })
    }

    private var shareText: String {
        [titleBinding.wrappedValue, bodyBinding.wrappedValue, copy?.signoff ?? ""]
            .filter { !$0.isEmpty }
            .joined(separator: "\n\n")
    }

    private var douyinSnapshot: DouyinArticleReview.Snapshot {
        let current = session.tuwen.record(record.id) ?? record
        let title = current.draft?.title ?? current.copy?.title ?? ""
        let body = current.draft?.body ?? current.copy?.body ?? ""
        let tags = (current.copy?.tags ?? []).map { "#\($0)" }.joined(separator: " ")
        let caption = [title, body, current.copy?.signoff ?? "", tags]
            .filter { !$0.isEmpty }.joined(separator: "\n\n")
        let selection = current.selected ?? Set(current.pictures.prefix(9))
        return .init(scope: session.accountScope, title: title, caption: caption,
                     pictures: current.pictures.filter { selection.contains($0) })
    }

    private func picturesForSharing(maximum: Int = .max) async throws -> [String] {
        let selected = chosenPictures
        guard session.options?.tuwenCover == true, !coverTitle.isEmpty else { return Array(selected.prefix(maximum)) }
        let scope = session.accountScope
        let result: CoverResult = try await session.api.post("/tuwen/cover",
            CoverRequest(title: coverTitle, picture: selected.first))
        guard scope == session.accountScope, session.isLoggedIn else { throw CancellationError() }
        return [result.path] + Array(selected.dropFirst().prefix(maximum - 1))
    }

    private func previewCover() async {
        guard !preparingFiles else { return }
        preparingFiles = true
        defer { preparingFiles = false }
        do {
            guard session.options?.tuwenCover == true else { return }
            coverPath = try await picturesForSharing().first
            coverVisible = coverPath != nil
        } catch { toast = session.message(for: error) }
    }

    private func share(to app: ShareDestination, openDouyinManually: Bool = false) async {
        guard !preparingFiles else { return }
        if app == .xiaohongshu {
            let tags = (copy?.tags ?? []).map { "#\($0)" }.joined(separator: " ")
            await shareWithSystem(caption: [shareText, tags].filter { !$0.isEmpty }.joined(separator: "\n\n"),
                                  toXiaohongshu: true)
            return
        }
        let snapshot = app == .douyin ? douyinSnapshot : nil
        if let snapshot, !douyinReview.canSubmit(snapshot, session: session, toast: &toast) { return }
        if app == .douyin, DouyinShare.isConfigured, !openDouyinManually, !DouyinShare.hasConsent, sharesPictures {
            showDouyinConsent = true
            return
        }
        preparingFiles = true
        defer { preparingFiles = false }
        let scope = session.accountScope
        let tags = app.addsTags ? (copy?.tags ?? []).map { "#\($0)" }.joined(separator: " ") : ""
        let caption = [shareText, tags].filter { !$0.isEmpty }.joined(separator: "\n\n")
        do {
            let paths = try await picturesForSharing(maximum: app == .wechat ? 9 : .max)
            toast = try await export.share(to: app, paths: paths, title: snapshot?.title ?? titleBinding.wrappedValue,
                                           caption: snapshot?.caption ?? caption, api: session.api, openDouyinManually: openDouyinManually) {
                guard scope == session.accountScope, session.isLoggedIn else { throw CancellationError() }
                if let snapshot, snapshot != douyinSnapshot {
                    throw APIError.server("文案或配图已更新，请重新核对后投稿。")
                }
            } onResult: { message in
                if scope == session.accountScope, session.isLoggedIn { toast = message }
            }
        } catch is CancellationError {
            return
        } catch {
            toast = session.message(for: error)
        }
    }

    private func savePicturesOnly() async {
        guard !preparingFiles else { return }
        preparingFiles = true
        defer { preparingFiles = false }
        do {
            let paths = try await picturesForSharing()
            try await save(paths)
            toast = session.options?.tuwenCover == true ? "封面和所选配图已保存到相册" : "所选配图已保存到相册"
        } catch {
            toast = session.message(for: error)
        }
    }

    private func save(_ paths: [String]) async throws {
        let scope = session.accountScope
        try await export.save(paths, api: session.api) {
            guard scope == session.accountScope, session.isLoggedIn else { throw CancellationError() }
        }
        guard scope == session.accountScope, session.isLoggedIn else { throw CancellationError() }
    }

    private func shareWithSystem(caption: String? = nil, toXiaohongshu: Bool = false) async {
        guard !preparingFiles else { return }
        preparingFiles = true
        defer { preparingFiles = false }
        let scope = session.accountScope
        let caption = caption ?? shareText
        do {
            let paths = try await picturesForSharing()
            let request = try await export.prepareShare(paths, caption: caption, api: session.api,
                                                        requiresPhotos: toXiaohongshu)
            guard scope == session.accountScope, session.isLoggedIn else { throw CancellationError() }
            copiedShareCaption = !caption.isEmpty
            if copiedShareCaption { UIPasteboard.general.string = caption }
            systemShare = request
        } catch {
            toast = session.message(for: error)
        }
    }

}

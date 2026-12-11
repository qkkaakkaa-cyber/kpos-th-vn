import SwiftUI

struct TuwenRecordRoute: Hashable, Identifiable { let id: UUID }

struct TuwenRecordDetail: View {
    let id: UUID
    @EnvironmentObject private var records: TuwenRecords
    @State private var sharePictures: [String] = []
    @State private var showShare = false

    var body: some View {
        Group {
            if let record = records.record(id) {
                switch record.tool {
                case .share:
                    ShareTuwenFlow(url: record.url, title: record.title, pictures: record.pictures,
                                   initialFormat: ShareTuwenView.Format(rawValue: record.format) ?? .platform)
                case .images:
                    FindImagesView(record: record) { paths in
                        sharePictures = paths
                        showShare = true
                    }
                    .navigationDestination(isPresented: $showShare) {
                        ShareTuwenFlow(url: record.url, title: record.title, pictures: sharePictures,
                                       usePickedPictures: true)
                    }
                case .story:
                    StoryView(record: record)
                }
            } else {
                ContentUnavailableView("找不到这条记录", systemImage: "tray")
            }
        }
        .toolbar(.visible, for: .navigationBar)
    }
}

struct ShareTuwenFlow: View {
    private typealias Format = ShareTuwenView.Format

    let url: String
    let title: String
    let usePickedPictures: Bool
    private let supplementalPictures: [String]

    @EnvironmentObject private var session: AppSession
    @EnvironmentObject private var records: TuwenRecords
    @State private var format: Format
    @State private var pictures: [String]
    @State private var selected: Set<String>?
    @State private var submitting = false
    @State private var showingConsent: ProcessingNotice?
    @State private var message: String?

    init(url: String, title: String, pictures: [String],
         initialFormat: ShareTuwenView.Format = .platform, usePickedPictures: Bool = false,
         supplementalPictures: [String] = []) {
        self.url = url
        self.title = title
        self.usePickedPictures = usePickedPictures
        let originals = ArticleShareDraft.unique(pictures)
        let extras = ArticleShareDraft.unique(supplementalPictures).filter { !originals.contains($0) }
        self.supplementalPictures = extras
        _format = State(initialValue: initialFormat)
        _pictures = State(initialValue: originals + extras)
        if usePickedPictures {
            _selected = State(initialValue: Set(originals + extras))
        } else if !extras.isEmpty {
            _selected = State(initialValue: Set(originals.prefix(max(0, 9 - extras.count)) + extras))
        }
    }

    private var current: TuwenRecord? { records.shareRecord(url: url, format: format.rawValue) }
    private var chosen: Set<String> { selected ?? Set(pictures.prefix(9)) }
    private var selection: Binding<Format> {
        Binding(get: { format }, set: { next in
            guard next != format, !submitting else { return }
            if records.shareRecord(url: url, format: next.rawValue) == nil,
               let record = current, !record.pictures.isEmpty {
                pictures = record.pictures
                selected = record.selected
            }
            message = nil
            format = next
        })
    }

    var body: some View {
        Group {
            if let record = current {
                ShareTuwenView(record: record, formatSelection: selection)
            } else {
                setup
            }
        }
        .toolbar(.visible, for: .navigationBar)
        .task {
            if usePickedPictures, let record = current {
                records.setSharePictures(pictures, selected: selected, for: record.id)
            }
            await loadPictures()
            if !supplementalPictures.isEmpty {
                for version in Format.allCases {
                    if let record = records.shareRecord(url: url, format: version.rawValue),
                       !Set(supplementalPictures).isSubset(of: Set(record.pictures)) {
                        records.appendPictures(supplementalPictures, to: record.id)
                    }
                }
            }
        }
        .sheet(item: $showingConsent) { notice in
            ProcessingConsentView(notice: notice) { submit(format) }
        }
    }

    private var setup: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                ShareTuwenFormatPicker(selection: selection)
                    .disabled(submitting)
                Text(format == .platform ? "平台版控制在 950 字内。" : "完整版会整理这件事之前的相关报道。")
                    .font(NewsFonts.footnote)
                    .foregroundStyle(Theme.inkMuted)
                EditableNewsPictures(url: url, title: title, paths: pictures.filter { chosen.contains($0) },
                                     knownPaths: Set(pictures), records: records) { path in
                    selected = chosen.subtracting([path])
                } onAppend: { paths in
                    selected = chosen.union(paths)
                    pictures = ArticleShareDraft.unique(pictures + paths)
                } onRestore: { path in
                    selected = chosen.union([path])
                }
                if let message {
                    Text(message).font(NewsFonts.footnote).foregroundStyle(Theme.cautionInk)
                }
            }
            .padding(20)
            .readableWidth()
        }
        .background(Theme.surface)
        .navigationTitle("分享图文")
        .navigationBarTitleDisplayMode(.inline)
        .safeAreaInset(edge: .bottom) {
            Button {
                Task { await requestGeneration() }
            } label: {
                if submitting {
                    ProgressView()
                } else {
                    Text(format == .platform ? "生成平台版" : "生成完整版")
                }
            }
            .buttonStyle(PrimaryButtonStyle())
            .disabled(submitting)
            .padding(.horizontal, 20)
            .padding(.vertical, 10)
            .readableWidth(600)
            .background(Theme.surface.overlay(alignment: .top) {
                Rectangle().fill(Theme.line).frame(height: 1)
            })
        }
    }

    private func requestGeneration() async {
        guard current == nil, !submitting else { return }
        let requested = format
        let scope = session.accountScope
        submitting = true
        message = nil
        defer { submitting = false }
        if session.hasStoredProcessingConsent {
            submit(requested)
            return
        }
        do {
            let notice = try await session.loadOptions().processing
            guard !Task.isCancelled, scope == session.accountScope, format == requested else { return }
            guard let notice else {
                message = "服务器未提供处理说明。"
                return
            }
            if session.hasProcessingConsent(notice) { submit(requested) }
            else { showingConsent = notice }
        } catch is CancellationError {
        } catch {
            message = session.message(for: error)
        }
    }

    private func submit(_ requested: Format) {
        guard session.isLoggedIn, format == requested, current == nil else { return }
        let id = records.add(.share, url: url, title: title, format: requested.rawValue, pictures: pictures)
        if let selected { records.select(selected, for: id) }
    }

    private func loadPictures() async {
        let scope = session.accountScope
        if !pictures.isEmpty {
            fillExistingPictures()
            return
        }
        let article: ArticlePreview? = try? await session.api.get(
            "/article", query: [URLQueryItem(name: "url", value: url)])
        guard !Task.isCancelled, scope == session.accountScope, let article, pictures.isEmpty else { return }
        pictures = ArticleShareDraft.unique(article.images)
        fillExistingPictures()
    }

    private func fillExistingPictures() {
        for version in Format.allCases {
            if let record = records.shareRecord(url: url, format: version.rawValue) {
                records.fillPictures(pictures, for: record.id)
            }
        }
    }
}

struct TuwenRecordStatus: View {
    let record: TuwenRecord
    let hint: String
    @EnvironmentObject private var records: TuwenRecords
    @EnvironmentObject private var session: AppSession
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if record.state == .failed {
                Label(record.error, systemImage: "exclamationmark.triangle")
                    .font(NewsFonts.subheadline)
                    .foregroundStyle(Theme.cautionInk)
                if session.hasStoredProcessingConsent {
                    Button("重试") { records.retry(record.id) }
                        .buttonStyle(OutlineButtonStyle())
                }
            } else {
                TuwenWorking(step: record.step.isEmpty ? record.label : record.step, elapsed: record.elapsed, hint: hint)
                Text(record.accepted
                     ? "已加入记录。现在可以继续选题、锁屏或退出 App。"
                     : "已加入记录。联网提交成功后，服务器会继续处理。")
                    .font(NewsFonts.footnote)
                    .foregroundStyle(Theme.inkMuted)
                if session.selectedTab != "jobs" {
                    HStack {
                        Button("返回继续选题") { dismiss() }.buttonStyle(OutlineButtonStyle())
                        Button("查看记录") { session.showHistory() }.buttonStyle(PrimaryButtonStyle())
                    }
                }
            }
        }
    }
}

struct TuwenRecordRow: View {
    let record: TuwenRecord

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: record.tool.icon)
                .foregroundStyle(Theme.brand)
                .frame(width: 48, height: 52)
                .background(Theme.brandSoft, in: RoundedRectangle(cornerRadius: 6))
            VStack(alignment: .leading, spacing: 5) {
                Text(record.title).font(NewsFonts.body.weight(.semibold)).foregroundStyle(Theme.ink).lineLimit(2)
                Text(record.name + " · " + record.label)
                    .font(NewsFonts.caption.weight(.medium))
                    .foregroundStyle(record.state == .failed ? Theme.cautionInk : Theme.brandDeep)
                if record.state == .running, !record.step.isEmpty {
                    Text(record.step).font(NewsFonts.caption).foregroundStyle(Theme.inkMuted).lineLimit(1)
                }
            }
            Spacer(minLength: 6)
            Image(systemName: "chevron.right").font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
    }
}

import PhotosUI
import SwiftUI
import UniformTypeIdentifiers

struct FinishedWorkUploadView: View {
    @EnvironmentObject private var session: AppSession
    @Environment(\.dismiss) private var dismiss
    @State private var item: PhotosPickerItem?
    @State private var video: LocalMaterial?
    @State private var title = ""
    @State private var choosingFile = false
    @State private var importing = false
    @State private var notice: ProcessingNotice?
    @State private var error: String?
    @State private var handedOff = false
    @State private var visible = false

    var body: some View {
        NavigationStack {
            Form {
                if session.newsroom == .thailand {
                    Section { WorkUploadPoints() }
                }
                Section {
                    if let video {
                        HStack(spacing: 12) {
                            if let thumb = video.thumbnail {
                                Image(uiImage: thumb)
                                    .resizable()
                                    .scaledToFit()
                                    .frame(width: 60, height: 76)
                                    .accessibilityHidden(true)
                            }
                            VStack(alignment: .leading, spacing: 4) {
                                Text(video.originalFilename ?? "已选视频")
                                    .font(NewsFonts.subheadline.weight(.semibold)).lineLimit(2)
                                Text(Format.megabytes(video.fileSize))
                                    .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                            }
                        }
                    }
                    PhotosPicker(selection: $item, matching: .videos, preferredItemEncoding: .current) {
                        Label("从相册选择视频", systemImage: "photo.on.rectangle")
                    }
                    Button { choosingFile = true } label: {
                        Label("从文件选择视频", systemImage: "folder")
                    }
                    if importing { ProgressView("正在读取视频…") }
                } footer: {
                    Text(session.options?.uploadLimits.unrestrictedVideoSize == true
                         ? "支持 MP4、MOV，大视频自动分段上传。"
                         : "支持 MP4、MOV，单个视频最多 \(MediaPrep.finishedWorkLimitMB) MB。")
                }
                Section {
                    TextField("作品标题（选填）", text: $title)
                } footer: {
                    Text("留空时使用视频自带标题或文件名。")
                }
                if let error {
                    Text(error).foregroundStyle(Theme.cautionInk)
                }
            }
            .disabled(importing)
            .navigationTitle("上传已剪作品")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") { dismiss() }
                }
            }
            .safeAreaInset(edge: .bottom) {
                Button("上传到记录") { submit() }
                    .buttonStyle(PrimaryButtonStyle())
                    .disabled(video == nil || importing || session.uploadProgress?.active == true)
                    .padding(16)
                    .bottomActionBar()
            }
        }
        .task(id: item) {
            if let item { await load { try await MediaPrep.load(item) } }
        }
        .fileImporter(isPresented: $choosingFile, allowedContentTypes: [.mpeg4Movie, .quickTimeMovie]) { result in
            Task {
                await load {
                    let url = try result.get()
                    let access = url.startAccessingSecurityScopedResource()
                    defer { if access { url.stopAccessingSecurityScopedResource() } }
                    return try await MediaPrep.copyVideoMaterial(url)
                }
            }
        }
        .sheet(item: $notice) { notice in
            ProcessingConsentView(notice: notice) { submit() }
        }
        .onAppear { visible = true }
        .onDisappear {
            visible = false
            if !handedOff, let video { LocalStorage.delete([video.fileURL]) }
        }
    }

    @MainActor private func load(_ pick: () async throws -> LocalMaterial) async {
        importing = true
        error = nil
        let scope = session.accountScope
        defer { importing = false }
        do {
            let selected = try await pick()
            guard visible, scope == session.accountScope, !Task.isCancelled else {
                LocalStorage.delete([selected.fileURL])
                return
            }
            guard selected.kind == .video, selected.duration > 0 else {
                LocalStorage.delete([selected.fileURL])
                throw MediaError.unreadable
            }
            guard session.options?.uploadLimits.unrestrictedVideoSize == true ||
                    selected.fileSize <= MediaPrep.finishedWorkLimitBytes else {
                LocalStorage.delete([selected.fileURL])
                throw MediaError.tooLarge("视频超过 \(MediaPrep.finishedWorkLimitMB) MB，请导出较小的文件再上传。")
            }
            if let video { LocalStorage.delete([video.fileURL]) }
            video = selected
        } catch {
            if !Task.isCancelled { self.error = session.message(for: error) }
        }
    }

    private func submit() {
        guard let video, session.uploadProgress?.active != true else { return }
        let headline = title.trimmingCharacters(in: .whitespacesAndNewlines)
        guard headline.count <= 100 else {
            error = "标题最多 100 字。"
            return
        }
        guard let processing = session.options?.processing else {
            error = "无法读取上传说明，请返回后重新打开。"
            return
        }
        guard session.hasProcessingConsent(processing) else {
            notice = processing
            return
        }
        handedOff = true
        dismiss()
        session.importFinishedWork(video, title: headline)
    }
}

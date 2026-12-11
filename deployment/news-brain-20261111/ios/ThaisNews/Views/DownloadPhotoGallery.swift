import ImageIO
import SwiftUI
import UniformTypeIdentifiers

private struct DownloadedPhoto: Identifiable, Sendable {
    let id: Int
    let file: URL
}

private struct DownloadedPhotos: Sendable {
    private let archive: DownloadPhotoArchive
    let items: [DownloadedPhoto]

    init(file: URL, expectedCount: Int?) throws {
        let count = expectedCount.flatMap { $0 > 0 ? $0 : nil }
        let archive = try DownloadPhotoArchive.open(file, expectedCount: count)
        self.archive = archive
        items = try archive.photos.enumerated().map { index, url in
            try Task.checkCancellation()
            guard let source = CGImageSourceCreateWithURL(url as CFURL, nil),
                  let properties = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
                  let width = properties[kCGImagePropertyPixelWidth] as? Int,
                  let height = properties[kCGImagePropertyPixelHeight] as? Int,
                  (1...8192).contains(width), (1...8192).contains(height), width * height <= 40_000_000
            else { throw MediaError.unreadable }
            if ["jpg", "jpeg", "png"].contains(url.pathExtension) {
                return DownloadedPhoto(id: index, file: url)
            }

            // Photos and the share sheet can open these files even when the original is WebP or AVIF.
            let compatible = url.deletingPathExtension().appendingPathExtension("png")
            guard let output = CGImageDestinationCreateWithURL(compatible as CFURL, UTType.png.identifier as CFString, 1, nil)
            else { throw MediaError.unreadable }
            CGImageDestinationAddImageFromSource(output, source, 0, nil)
            guard CGImageDestinationFinalize(output) else { throw MediaError.unreadable }
            try FileManager.default.removeItem(at: url)
            return DownloadedPhoto(id: index, file: compatible)
        }
    }
}

struct DownloadPhotoGallery: View {
    let file: URL
    let expectedCount: Int?
    let retrying: Bool
    let retry: () -> Void
    @EnvironmentObject private var session: AppSession
    @State private var photos: DownloadedPhotos?
    @State private var selected: DownloadedPhoto?
    @State private var savedIDs = Set<Int>()
    @State private var saving = false
    @State private var loadError: String?
    @State private var saveError: String?
    @State private var toast: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if let photos {
                Text("\(photos.items.count) 张图片").font(NewsFonts.subheadline.weight(.semibold))
                let unsaved = photos.items.filter { !savedIDs.contains($0.id) }
                Button {
                    Task { await save(unsaved) }
                } label: {
                    Label(saving ? "正在保存…" : unsaved.isEmpty ? "已全部保存" : "全部存到相册",
                          systemImage: "arrow.down.to.line").frame(maxWidth: .infinity)
                }
                .buttonStyle(PrimaryButtonStyle())
                .disabled(saving || unsaved.isEmpty)

                LazyVStack(spacing: 14) {
                    ForEach(photos.items) { photo in
                        Button { selected = photo } label: {
                            VStack(alignment: .leading, spacing: 7) {
                                DownloadPhotoPreview(file: photo.file, maxPixels: 720)
                                    .frame(height: 232)
                                    .clipShape(RoundedRectangle(cornerRadius: 8))
                                Text("第 \(photo.id + 1) 张")
                                    .font(NewsFonts.caption)
                                    .foregroundStyle(Theme.inkMuted)
                            }
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel("预览第 \(photo.id + 1) 张")
                    }
                }
            } else if let loadError {
                Text(loadError).foregroundStyle(Theme.cautionInk)
                Button(retrying ? "正在重新下载…" : "重新下载图片", action: retry)
                    .buttonStyle(SoftButtonStyle())
                    .disabled(retrying)
            } else {
                ProgressView("正在准备图片…")
            }
            errorMessage
        }
        .task(id: file) { await load() }
        .sheet(item: $selected) { photo in
            NavigationStack {
                VStack(spacing: 12) {
                    DownloadPhotoPreview(file: photo.file, maxPixels: 2400)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                    Button {
                        Task { await save([photo]) }
                    } label: {
                        Label(saving ? "正在保存…" : savedIDs.contains(photo.id) ? "已保存" : "存这张到相册",
                              systemImage: "arrow.down.to.line").frame(maxWidth: .infinity)
                    }
                    .buttonStyle(PrimaryButtonStyle())
                    .disabled(saving || savedIDs.contains(photo.id))
                    ShareLink(item: photo.file) {
                        Label("分享这张", systemImage: "square.and.arrow.up").frame(maxWidth: .infinity)
                    }
                    .buttonStyle(SoftButtonStyle())
                    errorMessage
                }
                .padding()
                .presentationDragIndicator(.visible)
                .navigationTitle("第 \(photo.id + 1) 张")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar { ToolbarItem(placement: .cancellationAction) { Button("关闭") { selected = nil } } }
                .toast($toast)
            }
        }
        .toast($toast)
    }

    @ViewBuilder private var errorMessage: some View {
        if let saveError { Text(saveError).foregroundStyle(Theme.cautionInk) }
    }

    private func load() async {
        let worker = Task.detached(priority: .userInitiated) {
            try DownloadedPhotos(file: file, expectedCount: expectedCount)
        }
        do {
            let extracted = try await withTaskCancellationHandler {
                try await worker.value
            } onCancel: {
                worker.cancel()
            }
            try Task.checkCancellation()
            photos = extracted
        } catch is CancellationError {
        } catch {
            loadError = "无法打开这组图片，请重新下载。"
        }
    }

    private func save(_ selection: [DownloadedPhoto]) async {
        guard !saving, let photos, !selection.isEmpty, session.isLoggedIn else { return }
        saving = true
        saveError = nil
        defer {
            // Photos reads the files asynchronously.
            withExtendedLifetime(photos) {}
            saving = false
        }
        do {
            try await PhotoSaver.saveImages(selection.map(\.file))
            savedIDs.formUnion(selection.map(\.id))
            toast = "已保存 \(selection.count) 张到相册"
        } catch {
            saveError = session.message(for: error)
        }
    }
}

private struct DownloadPhotoPreview: View {
    let file: URL
    let maxPixels: Int
    @State private var image: UIImage?

    var body: some View {
        ZStack {
            Theme.sunken
            if let image {
                Image(uiImage: image).resizable().scaledToFit()
            } else {
                Image(systemName: "photo").foregroundStyle(Theme.inkMuted)
            }
        }
        .task(id: file) {
            let thumbnail = await Task.detached(priority: .userInitiated) {
                guard let source = CGImageSourceCreateWithURL(file as CFURL, nil) else { return nil as CGImage? }
                let options = [
                    kCGImageSourceCreateThumbnailFromImageAlways: true,
                    kCGImageSourceCreateThumbnailWithTransform: true,
                    kCGImageSourceThumbnailMaxPixelSize: maxPixels,
                ] as CFDictionary
                return CGImageSourceCreateThumbnailAtIndex(source, 0, options)
            }.value
            guard !Task.isCancelled, let thumbnail else { return }
            image = UIImage(cgImage: thumbnail)
        }
    }
}

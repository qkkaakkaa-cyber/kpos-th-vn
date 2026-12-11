import AVKit
import CryptoKit
import SwiftUI

struct SubtitleCue: Codable, Identifiable, Equatable {
    let id: String
    let clip: Int
    let start: Double
    let end: Double
    let original: String
    let text: String
    let needsReview: Bool
}

@MainActor
final class SubtitleReviewSession: ObservableObject, Identifiable {
    let id: String
    @Published var materials: [LocalMaterial]
    let regeneratingJobID: String?
    let sourceUploadID: String?
    var discardedRevision = false
    private var regenerationKeys: [Data: String] = [:]
    var cachedRequestKeys: [String: String] {
        get { Dictionary(uniqueKeysWithValues: regenerationKeys.map { ($0.key.base64EncodedString(), $0.value) }) }
        set {
            regenerationKeys = newValue.reduce(into: [:]) { result, item in
                if let payload = Data(base64Encoded: item.key), UUID(uuidString: item.value) != nil { result[payload] = item.value }
            }
        }
    }
    func regenerationKey(for payload: Data) -> String {
        if let key = regenerationKeys[payload] { return key }
        let key = UUID().uuidString
        regenerationKeys[payload] = key
        return key
    }
    @Published var title: String
    @Published var layout: String
    @Published var frameFit: String
    @Published var subtitleEnabled = true
    @Published var cues: [SubtitleCue] = []
    @Published var edits: [String: String] = [:]
    @Published private(set) var removedTexts: [String: String] = [:]
    private var removalOrder: [String] = []
    var removedIDsInOrder: [String] { removalOrder }

    var visibleCues: [SubtitleCue] { cues.filter { removedTexts[$0.id] == nil } }
    var removedCount: Int { removedTexts.count }
    var exportSubtitles: [String: String] {
        Dictionary(uniqueKeysWithValues: cues.map { ($0.id, text(for: $0)) })
    }
    var hasExportableText: Bool {
        exportSubtitles.values.contains { !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
    }
    var canExport: Bool { !materials.isEmpty && (!subtitleEnabled || hasExportableText) }

    func text(for cue: SubtitleCue) -> String {
        removedTexts[cue.id] == nil ? (edits[cue.id] ?? cue.text) : ""
    }

    func updateText(_ value: String, for cue: SubtitleCue) {
        guard removedTexts[cue.id] == nil, cues.contains(where: { $0.id == cue.id }) else { return }
        edits[cue.id] = String(value.prefix(100))
    }

    func remove(_ cue: SubtitleCue) {
        guard removedTexts[cue.id] == nil, cues.contains(where: { $0.id == cue.id }) else { return }
        removedTexts[cue.id] = text(for: cue)
        removalOrder.append(cue.id)
        edits[cue.id] = ""
    }

    func undoRemoval() {
        while let id = removalOrder.popLast() {
            if let text = removedTexts.removeValue(forKey: id) {
                edits[id] = text
                return
            }
        }
    }

    init(id: String, materials: [LocalMaterial], title: String, layout: String, frameFit: String,
         regeneratingJobID: String? = nil, sourceUploadID: String? = nil) {
        self.id = id
        self.regeneratingJobID = regeneratingJobID
        self.sourceUploadID = sourceUploadID
        self.materials = materials
        self.title = title
        self.layout = layout
        self.frameFit = frameFit
    }
}


@MainActor
enum SubtitleEditStore {
    struct Source: Codable {
        let duration: Double
        let width: Double
        let height: Double
        let file: URL
    }
    struct Saved: Codable {
        let date: Date
        let title: String
        let layout: String
        let frameFit: String
        let cues: [SubtitleCue]
        let edits: [String: String]
        let removed: [String: String]
        let removedOrder: [String]
        let requestKeys: [String: String]
        let sources: [Source]
        var initialDraft: Bool? = nil
        var subtitleEnabled: Bool? = nil
        var sourceUploadID: String? = nil
    }
    static var directory = URL.applicationSupportDirectory.appendingPathComponent("SubtitleEdits", isDirectory: true)
    private static func folder(scope: String) -> URL {
        let hash = SHA256.hash(data: Data(scope.utf8)).map { String(format: "%02x", $0) }.joined()
        return directory.appendingPathComponent(hash, isDirectory: true)
    }
    static func media(jobID: String, index: Int, scope: String) -> URL {
        let hash = SHA256.hash(data: Data((scope + "|" + jobID).utf8))
            .map { String(format: "%02x", $0) }.joined()
        return LocalStorage.videoFolder.appendingPathComponent("subtitle-\(hash)-\(index).mp4")
    }
    @discardableResult
    static func save(_ review: SubtitleReviewSession, jobID: String, scope: String, initialDraft: Bool = false) -> Bool {
        guard UUID(uuidString: jobID) != nil, initialDraft || !review.subtitleEnabled || !review.cues.isEmpty else { return false }
        let root = folder(scope: scope)
        do {
            try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
            var excluded = root
            var values = URLResourceValues(); values.isExcludedFromBackup = true
            try excluded.setResourceValues(values)
            let sources = review.materials.enumerated().map { index, item -> Source in
                let cached = media(jobID: jobID, index: index, scope: scope)
                if item.fileURL != cached, FileManager.default.fileExists(atPath: item.fileURL.path),
                   !FileManager.default.fileExists(atPath: cached.path) {
                    try? FileManager.default.createDirectory(at: cached.deletingLastPathComponent(), withIntermediateDirectories: true)
                    // Link the existing original, without copying a large video on the UI thread.
                    try? FileManager.default.linkItem(at: item.fileURL, to: cached)
                }
                return Source(duration: item.duration, width: item.pixelSize.width, height: item.pixelSize.height,
                              file: cached)
            }
            let saved = Saved(date: Date(), title: review.title, layout: review.layout, frameFit: review.frameFit,
                              cues: review.cues, edits: review.edits, removed: review.removedTexts,
                              removedOrder: review.removedIDsInOrder, requestKeys: review.cachedRequestKeys, sources: sources,
                              initialDraft: initialDraft, subtitleEnabled: review.subtitleEnabled,
                              sourceUploadID: review.sourceUploadID)
            try JSONEncoder().encode(saved).write(to: root.appendingPathComponent(jobID + ".json"), options: .atomic)
            return true
        } catch { return false }
    }
    static func markPending(_ review: SubtitleReviewSession, scope: String) {
        guard review.regeneratingJobID == nil, save(review, jobID: review.id, scope: scope, initialDraft: true) else { return }
        try? Data(review.id.utf8).write(to: folder(scope: scope).appendingPathComponent("pending"), options: .atomic)
    }
    static func pending(scope: String) -> SubtitleReviewSession? {
        guard let data = try? Data(contentsOf: folder(scope: scope).appendingPathComponent("pending")),
              let id = String(data: data, encoding: .utf8),
              let review = restore(jobID: id, scope: scope), review.regeneratingJobID == nil else { return nil }
        return review
    }
    static func clearPending(id: String, scope: String) {
        let path = folder(scope: scope).appendingPathComponent("pending")
        guard let data = try? Data(contentsOf: path), String(data: data, encoding: .utf8) == id else { return }
        try? FileManager.default.removeItem(at: path)
        if let review = restore(jobID: id, scope: scope), review.regeneratingJobID == nil {
            remove(jobID: id, scope: scope)
        }
    }
    static func remove(jobID: String, scope: String) {
        guard UUID(uuidString: jobID) != nil else { return }
        try? FileManager.default.removeItem(at: folder(scope: scope).appendingPathComponent(jobID + ".json"))
    }
    static func restore(jobID: String, scope: String) -> SubtitleReviewSession? {
        guard UUID(uuidString: jobID) != nil,
              let data = try? Data(contentsOf: folder(scope: scope).appendingPathComponent(jobID + ".json")),
              let saved = try? JSONDecoder().decode(Saved.self, from: data),
              Date().timeIntervalSince(saved.date) < 7 * 86_400 else { return nil }
        let materials = saved.sources.map {
            LocalMaterial(kind: .video, fileURL: $0.file, thumbnail: nil, duration: $0.duration,
                          pixelSize: CGSize(width: $0.width, height: $0.height))
        }
        let review = SubtitleReviewSession(id: jobID, materials: materials, title: saved.title,
                                          layout: saved.layout, frameFit: saved.frameFit,
                                          regeneratingJobID: saved.initialDraft == true ? nil : jobID,
                                          sourceUploadID: saved.sourceUploadID)
        review.cues = saved.cues
        review.subtitleEnabled = saved.subtitleEnabled ?? true
        review.edits = saved.edits
        review.cachedRequestKeys = saved.requestKeys
        for id in saved.removedOrder {
            guard let text = saved.removed[id], let cue = review.cues.first(where: { $0.id == id }) else { continue }
            review.edits[id] = text
            review.remove(cue)
        }
        return review
    }
}

struct SubtitleReviewView: View {
    private struct Draft: Decodable {
        struct Material: Decodable { let duration: Double; let width: Double; let height: Double }
        let state: String
        let message: String?
        let cues: [SubtitleCue]?
        let title: String?
        let materials: [Material]?
    }

    private struct Export: Encodable {
        let title: String
        let layout: String
        let frameFit: String
        let subtitles: [String: String]
        let subtitleEnabled: Bool
    }

    private struct Regeneration: Encodable {
        let idempotencyKey: String
        let subtitleSettings: Export
    }

    @EnvironmentObject private var session: AppSession
    @Environment(\.dismiss) private var dismiss
    @ObservedObject var review: SubtitleReviewSession
    let layouts: [UploadLayout]
    var reloadRevision: (() -> Void)? = nil
    var revisionProblem: String? = nil
    var onExport: ((Job) -> Void)? = nil
    var recoveryScope: String? = nil
    private var recoveredDraft: Bool { recoveryScope != nil }
    private var mayAccessDraft: Bool { recoveryScope == nil || recoveryScope == session.accountScope }
    @State private var player = AVPlayer()
    @State private var clipIndex = 0
    @State private var hasItem = false
    @State private var playbackTime: Double = 0
    @State private var timeObserver: Any?
    @State private var images: [String: UIImage] = [:]
    @State private var message = "正在准备识别原声…"
    @State private var problem: String?
    @State private var pollID = UUID()
    @State private var retryRecognition = false
    @State private var exporting = false
    @State private var previewTask: Task<Void, Never>?
    @State private var previewID = UUID()
    @State private var previewProgress: Double?
    @State private var previewProblem: String?
    @State private var confirmDiscard = false
    @State private var showOriginal = true
    @FocusState private var focusedCue: String?

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("输入标题（选填）", text: Binding(
                        get: { review.title },
                        set: { review.title = String($0.prefix(100)) }
                    ), axis: .vertical)
                    .lineLimit(1...3)
                    .accessibilityLabel("作品标题")
                } header: {
                    Text("标题")
                } footer: {
                    Text("\(review.title.count)/100 字 · 用于成片和封面，可随时在确认出片前修改。")
                }
                Section {
                    Picker("字幕", selection: $review.subtitleEnabled) {
                        Text("要字幕").tag(true)
                        Text("不要字幕").tag(false)
                    }.pickerStyle(.segmented)
                } header: {
                    Text("字幕")
                } footer: {
                    Text(review.subtitleEnabled ? "添加校对后的中文字幕，保留原声和画面。"
                         : "不添加新字幕，原声、画面和原视频自带文字保留。")
                }
                Section("边看边校对") {
                    HStack(alignment: .top, spacing: 16) {
                        preview
                            .frame(width: 144, height: 256)
                        VStack(alignment: .leading, spacing: 12) {
                            Picker("预览版式", selection: $review.layout) {
                                ForEach(layouts.filter(\.available)) { Text($0.name).tag($0.id) }
                            }
                            .pickerStyle(.menu)
                            if review.layout == "fullscreen" {
                                Picker("画面处理", selection: $review.frameFit) {
                                    Text("完整保留").tag("contain")
                                    Text("裁满画面").tag("cover")
                                }
                                .pickerStyle(.menu)
                            }
                            if let previewProblem {
                                Text(previewProblem).font(NewsFonts.caption).foregroundStyle(Theme.cautionInk)
                            }
                            Text("原声保留。点时间可试听对应句子。")
                                .font(NewsFonts.caption)
                                .foregroundStyle(Theme.inkMuted)
                        }
                    }
                }
                if review.subtitleEnabled && review.cues.isEmpty {
                    Section {
                        if review.regeneratingJobID != nil {
                            if let revisionProblem {
                                Text(revisionProblem).foregroundStyle(Theme.cautionInk)
                                Button("重新读取字幕") { reloadRevision?() }
                            } else {
                                ProgressView("正在读取原字幕，标题可以先修改…")
                            }
                        } else if let problem {
                            Text(problem).foregroundStyle(Theme.cautionInk)
                            Button("重新识别字幕") {
                                retryRecognition = true
                                pollID = UUID()
                            }
                        } else {
                            ProgressView(message)
                        }
                    }
                } else if review.subtitleEnabled {
                    Section {
                        Toggle("显示原文", isOn: $showOriginal)
                        ForEach(review.visibleCues) { cue in
                            VStack(alignment: .leading, spacing: 6) {
                                HStack {
                                    Button {
                                        seek(cue)
                                    } label: {
                                        Label("第 \(cue.clip + 1) 段 · \(timestamp(cue.start))", systemImage: "play.circle")
                                    }
                                    .buttonStyle(.borderless)
                                    if cue.needsReview && (review.edits[cue.id] ?? "").isEmpty {
                                        Text("待校对").font(NewsFonts.caption).foregroundStyle(Theme.cautionInk)
                                    }
                                    Spacer(minLength: 4)
                                    Button("修改") { focusedCue = cue.id }
                                        .buttonStyle(.borderless)
                                        .accessibilityLabel("修改第\(cue.id)条字幕")
                                    Button("删除", role: .destructive) {
                                        focusedCue = nil
                                        review.remove(cue)
                                    }
                                    .buttonStyle(.borderless)
                                    .accessibilityLabel("删除第\(cue.id)条字幕")
                                }
                                TextField("填写中文字幕", text: Binding(
                                    get: { review.text(for: cue) },
                                    set: { review.updateText($0, for: cue) }
                                ), axis: .vertical)
                                .lineLimit(1...4)
                                .focused($focusedCue, equals: cue.id)
                                if showOriginal {
                                    Text(cue.original).font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                                }
                            }
                            .padding(.vertical, 3)
                        }
                    } header: {
                        HStack {
                            Text("字幕 · \(review.visibleCues.count) 条")
                            if review.removedCount > 0 {
                                Spacer()
                                Button("撤销删除（\(review.removedCount)）") { review.undoRemoval() }
                                    .buttonStyle(.borderless)
                                    .textCase(nil)
                            }
                        }
                    } footer: {
                        Text("可直接修改文字。删除只去掉该条字幕，视频画面和原声保留；可撤销删除。")
                    }
                }
            }
            .navigationTitle("校对字幕")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("稍后校对") { dismiss() }.disabled(exporting)
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Button("放弃草稿", role: .destructive) { confirmDiscard = true }.disabled(exporting)
                }
            }
            .confirmationDialog("放弃这份字幕草稿？", isPresented: $confirmDiscard, titleVisibility: .visible) {
                Button("放弃草稿", role: .destructive) {
                    guard mayAccessDraft else { return }
                    review.discardedRevision = true
                    if let jobID = review.regeneratingJobID {
                        SubtitleEditStore.remove(jobID: jobID, scope: session.accountScope)
                    } else if recoveredDraft, session.subtitleReview !== review {
                        SubtitleEditStore.clearPending(id: review.id, scope: session.accountScope)
                        SubtitleEditStore.remove(jobID: review.id, scope: session.accountScope)
                    } else { session.discardSubtitleReview() }
                    dismiss()
                }
            }
            .disabled(exporting)
            .safeAreaInset(edge: .bottom) {
                VStack(alignment: .leading, spacing: 8) {
                    if let problem, !review.cues.isEmpty || !review.subtitleEnabled {
                        Text(problem).font(NewsFonts.caption).foregroundStyle(Theme.cautionInk)
                    }
                    if review.regeneratingJobID != nil {
                        Text("先检查并修改标题、字幕或版式，确认后再出片。")
                            .font(NewsFonts.footnote).foregroundStyle(Theme.inkMuted)
                    }
                    Button(exporting ? "正在提交…" : "确认出片") { Task { await export() } }
                        .buttonStyle(PrimaryButtonStyle())
                        .disabled(exporting || review.title.count > 100 || !review.canExport)
                    if review.subtitleEnabled && !review.cues.isEmpty && !review.hasExportableText {
                        Text("至少填写或保留一条字幕，才能确认出片。")
                            .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                    }
                }
                .padding()
                .bottomActionBar()
            }
        }
        .interactiveDismissDisabled(exporting)
        .task(id: "\(pollID)-\(review.subtitleEnabled)") { await poll() }
        .task(id: review.layout) { await loadAppearance() }
        .onAppear {
            loadClip(0)
            timeObserver = player.addPeriodicTimeObserver(
                forInterval: CMTime(seconds: 0.13, preferredTimescale: 600), queue: .main
            ) { time in
                Task { @MainActor in playbackTime = time.seconds }
            }
        }
        .onChange(of: review.materials) { _, _ in loadClip(clipIndex) }
        .onChange(of: review.cues, initial: true) { _, _ in savePending() }
        .onChange(of: review.title) { _, _ in savePending() }
        .onChange(of: review.edits) { _, _ in savePending() }
        .onChange(of: review.removedTexts) { _, _ in savePending() }
        .onChange(of: review.layout) { _, _ in savePending() }
        .onChange(of: review.frameFit) { _, _ in savePending() }
        .onChange(of: review.subtitleEnabled) { _, _ in problem = nil; savePending() }
        .onDisappear {
            savePending()
            previewTask?.cancel()
            player.pause()
            if let timeObserver { player.removeTimeObserver(timeObserver) }
            timeObserver = nil
        }
    }

    private func savePending() {
        guard mayAccessDraft, review.regeneratingJobID == nil, !review.discardedRevision else { return }
        if session.subtitleReview === review {
            SubtitleEditStore.markPending(review, scope: session.accountScope)
        } else if recoveredDraft {
            SubtitleEditStore.save(review, jobID: review.id, scope: session.accountScope, initialDraft: true)
        }
    }

    private var preview: some View {
        GeometryReader { geometry in
            let size = geometry.size
            let fullscreen = review.layout == "fullscreen"
            ZStack(alignment: .topLeading) {
                Color.black
                if !fullscreen, let image = images[review.layout] {
                    Image(uiImage: image).resizable().frame(width: size.width, height: size.height)
                }
                if !fullscreen {
                    Text(review.title.isEmpty ? "现场视频" : review.title)
                        .font(.caption2.bold())
                        .foregroundStyle(.white)
                        .multilineTextAlignment(.center)
                        .lineLimit(3)
                        .frame(width: size.width - 16)
                        .position(x: size.width / 2, y: size.height * 0.21)
                }
                let pictureHeight = fullscreen ? size.height : size.height * 608 / 1920
                SubtitlePreviewPlayer(player: player, fill: fullscreen && review.frameFit == "cover")
                    .frame(width: size.width, height: pictureHeight)
                    .clipped()
                    .position(x: size.width / 2, y: size.height * (fullscreen ? 0.5 : 954 / 1920))
                if fullscreen, let image = images[review.layout] {
                    Image(uiImage: image).resizable()
                        .frame(width: size.width, height: size.height)
                        .allowsHitTesting(false)
                }
                if !hasItem {
                    VStack(spacing: 8) {
                        if let previewProgress {
                            ProgressView(value: previewProgress).tint(.white)
                            Button("取消预览") { previewTask?.cancel() }.foregroundStyle(.white)
                        } else {
                            Button { prepareClip(clipIndex) } label: {
                                Label("播放原视频", systemImage: "play.circle.fill")
                            }
                            .foregroundStyle(.white)
                            .disabled(review.materials.isEmpty)
                            Text("无需播放，也可以修改字幕").font(.caption2).foregroundStyle(.white.opacity(0.8))
                        }
                    }
                    .padding(8).frame(width: size.width, height: size.height)
                }
                Text(activeCaption)
                    .font(.system(size: 9, weight: .semibold))
                    .multilineTextAlignment(.center)
                    .foregroundStyle(.white)
                    .shadow(color: .black, radius: 1)
                    .frame(width: size.width - 18)
                    .position(x: size.width / 2, y: size.height * (fullscreen ? 0.738 : 0.703))
                    .allowsHitTesting(false)
            }
            .clipped()
            .clipShape(.rect(cornerRadius: 8))
        }
    }

    private var activeCaption: String {
        guard review.subtitleEnabled else { return "" }
        guard let cue = review.cues.first(where: {
            $0.clip == clipIndex && $0.start <= playbackTime && playbackTime < $0.end
        }) else { return "" }
        return review.text(for: cue)
    }

    private func timestamp(_ value: Double) -> String {
        let seconds = Int(value)
        return String(format: "%d:%02d", seconds / 60, seconds % 60)
    }

    private func seek(_ cue: SubtitleCue) {
        guard review.materials.indices.contains(cue.clip) else { return }
        prepareClip(cue.clip, start: cue.start)
    }

    private func loadClip(_ index: Int) {
        guard (!hasItem || index != clipIndex), review.materials.indices.contains(index) else { return }
        clipIndex = index
        playbackTime = 0
        let url = review.materials[index].fileURL
        guard FileManager.default.fileExists(atPath: url.path) else {
            player.replaceCurrentItem(with: nil)
            hasItem = false
            return
        }
        player.replaceCurrentItem(with: AVPlayerItem(url: url))
        hasItem = true
    }

    private func prepareClip(_ index: Int, start: Double = 0) {
        guard mayAccessDraft, review.materials.indices.contains(index) else { return }
        previewTask?.cancel()
        previewID = UUID()
        let requestID = previewID
        previewProgress = nil
        previewProblem = nil
        player.pause()
        loadClip(index)
        let scope = session.accountScope
        let material = review.materials[index]
        let jobID = review.regeneratingJobID
        previewTask = Task { @MainActor in
            defer { if requestID == previewID { previewProgress = nil } }
            do {
                if !FileManager.default.fileExists(atPath: material.fileURL.path) {
                    let route: String
                    if let jobID {
                        route = "/jobs/\(jobID)/subtitle-materials/\(index)"
                    } else if recoveredDraft {
                        route = "/subtitles/\(review.id)/source/\(index)"
                    } else if review.sourceUploadID != nil {
                        route = "/subtitles/\(review.id)/source"
                    } else {
                        throw APIError.server("本地原视频不可用，请重新选择视频。")
                    }
                    previewProgress = 0
                    let request = try session.api.request("GET", route, timeout: 75)
                    try await Transfer.download(request, to: material.fileURL) { fraction in
                        Task { @MainActor in
                            guard scope == session.accountScope, requestID == previewID, previewProgress != nil else { return }
                            previewProgress = fraction
                        }
                    }
                }
                try Task.checkCancellation()
                guard scope == session.accountScope else { return }
                loadClip(index)
                playbackTime = start
                await player.seek(to: CMTime(seconds: start, preferredTimescale: 600), toleranceBefore: .zero, toleranceAfter: .zero)
                try Task.checkCancellation()
                guard requestID == previewID, scope == session.accountScope else { return }
                player.play()
            } catch {
                if scope == session.accountScope, requestID == previewID, !Task.isCancelled {
                    previewProblem = "原视频预览暂不可用，可继续修改字幕。" + session.message(for: error)
                }
            }
        }
    }

    private func loadAppearance() async {
        let layout = review.layout
        guard images[layout] == nil else { return }
        do {
            let request = try session.api.request("GET", "/subtitles/appearance/\(layout)")
            let (data, response) = try await URLSession.shared.data(for: request)
            try Task.checkCancellation()
            if (response as? HTTPURLResponse)?.statusCode == 200 { images[layout] = UIImage(data: data) }
        } catch { }
    }

    private func poll() async {
        guard mayAccessDraft, review.regeneratingJobID == nil,
              (review.subtitleEnabled && review.cues.isEmpty) || (recoveredDraft && review.materials.isEmpty) else { return }
        problem = nil
        let route = "/subtitles/\(review.id)"
        let scope = session.accountScope
        do {
            if retryRecognition {
                retryRecognition = false
                let _: Draft = try await session.api.post(route + "/retry", EmptyBody())
            }
            while !Task.isCancelled {
                let draft: Draft = try await session.api.get(route, timeout: 15)
                try Task.checkCancellation()
                guard scope == session.accountScope else { return }
                if recoveredDraft, review.materials.isEmpty, let materials = draft.materials {
                    review.materials = materials.enumerated().map { index, item in
                        LocalMaterial(kind: .video,
                            fileURL: SubtitleEditStore.media(jobID: review.id, index: index, scope: scope),
                            thumbnail: nil, duration: item.duration,
                            pixelSize: CGSize(width: item.width, height: item.height))
                    }
                    if review.title.isEmpty, let title = draft.title { review.title = title }
                    savePending()
                }
                if !review.subtitleEnabled && !review.materials.isEmpty { return }
                if draft.state == "ready", let cues = draft.cues {
                    if review.cues.isEmpty {
                        review.cues = cues
                        review.edits = Dictionary(uniqueKeysWithValues: cues.map { ($0.id, $0.text) })
                    }
                    if recoveredDraft, review.materials.isEmpty { problem = "暂时无法读取原视频，请稍后重试。" }
                    return
                }
                if draft.state == "failed" {
                    problem = draft.message ?? "字幕生成失败，请重试。"
                    return
                }
                message = draft.message ?? "正在识别原声…"
                try await Task.sleep(for: .seconds(2))
            }
        } catch {
            if !Task.isCancelled { problem = session.message(for: error) }
        }
    }

    private func export() async {
        guard mayAccessDraft, !exporting else { return }
        exporting = true
        problem = nil
        previewTask?.cancel()
        previewID = UUID()
        previewProgress = nil
        player.pause()
        defer { exporting = false }
        let scope = session.accountScope
        do {
            let submission = Export(title: review.title, layout: review.layout,
                                    frameFit: review.frameFit, subtitles: review.exportSubtitles,
                                    subtitleEnabled: review.subtitleEnabled)
            let job: Job
            if let source = review.regeneratingJobID {
                let encoder = JSONEncoder()
                encoder.outputFormatting = .sortedKeys
                let key = review.regenerationKey(for: try encoder.encode(submission))
                SubtitleEditStore.save(review, jobID: source, scope: scope)
                job = try await session.api.post("/jobs/\(source)/retry", Regeneration(
                    idempotencyKey: key, subtitleSettings: submission))
            } else {
                job = try await session.api.post("/subtitles/\(review.id)/export", submission)
            }
            guard scope == session.accountScope else { return }
            SubtitleEditStore.save(review, jobID: job.id, scope: scope)
            if recoveredDraft { review.discardedRevision = true }
            onExport?(job)
            dismiss()
            if review.regeneratingJobID != nil { session.submitted(job, openProgress: true) }
            else if recoveredDraft, session.subtitleReview !== review {
                SubtitleEditStore.clearPending(id: review.id, scope: scope)
                session.submitted(job, openProgress: true)
            }
            else { session.openSubtitleExport(job) }
        } catch {
            if scope == session.accountScope { problem = session.message(for: error) }
        }
    }
}

struct SubtitleDraftRecoveryView: View {
    @EnvironmentObject private var session: AppSession
    @Environment(\.dismiss) private var dismiss
    @StateObject private var review: SubtitleReviewSession
    private let scope: String

    init(job: Job, session: AppSession) {
        scope = session.accountScope
        let active = session.subtitleReview
        let saved = SubtitleEditStore.restore(jobID: job.id, scope: scope)
        _review = StateObject(wrappedValue: (active?.id == job.id ? active : nil)
            ?? (saved?.regeneratingJobID == nil ? saved : nil)
            ?? SubtitleReviewSession(id: job.id, materials: [], title: "", layout: "newsroom", frameFit: "contain"))
    }

    var body: some View {
        SubtitleReviewView(review: review, layouts: session.options?.manualSubtitleLayouts ?? [], recoveryScope: scope)
            .onChange(of: session.accountScope) { _, _ in dismiss() }
    }
}


/// Loads the original clips and approved text from an owned subtitle job.
/// No new recognition, translation or render starts until the editor submits.
struct SubtitleRevisionView: View {
    private struct Snapshot: Decodable {
        struct Material: Decodable { let bytes: Int; let duration: Double; let width: Double; let height: Double }
        let title: String
        let layout: String
        let frameFit: String
        let cues: [SubtitleCue]
        let subtitleEnabled: Bool?
        let materials: [Material]
    }
    @EnvironmentObject private var session: AppSession
    @Environment(\.dismiss) private var dismiss
    let jobID: String
    let scope: String
    @StateObject private var review: SubtitleReviewSession
    @State private var problem: String?
    @State private var attempt = UUID()
    private let initialTitle: String

    init(jobID: String, title: String, scope: String) {
        self.jobID = jobID
        self.scope = scope
        self.initialTitle = title
        _review = StateObject(wrappedValue: SubtitleEditStore.restore(jobID: jobID, scope: scope)
            ?? SubtitleReviewSession(id: jobID, materials: [], title: title, layout: "newsroom",
                                     frameFit: "contain", regeneratingJobID: jobID))
    }

    var body: some View {
        SubtitleReviewView(review: review, layouts: session.options?.manualSubtitleLayouts ?? [],
                           reloadRevision: { attempt = UUID() }, revisionProblem: problem)
            .task(id: attempt) { await load() }
            .onChange(of: review.title) { _, _ in save() }
            .onChange(of: review.layout) { _, _ in save() }
            .onChange(of: review.frameFit) { _, _ in save() }
            .onChange(of: review.edits) { _, _ in save() }
            .onChange(of: review.removedTexts) { _, _ in save() }
            .onChange(of: review.subtitleEnabled) { _, _ in save() }
            .onDisappear { save() }
            .onChange(of: session.accountScope) { _, _ in dismiss() }
    }

    private func save() {
        guard scope == session.accountScope, !review.discardedRevision else { return }
        SubtitleEditStore.save(review, jobID: jobID, scope: scope)
    }

    private func load() async {
        // A saved editor opens with its own text and files, including offline.
        guard review.cues.isEmpty, scope == session.accountScope else { return }
        problem = nil
        let initialLayout = review.layout
        let initialFit = review.frameFit
        let initialSubtitles = review.subtitleEnabled
        do {
            let snapshot: Snapshot = try await session.api.get("/jobs/\(jobID)/subtitle-review", timeout: 15)
            try Task.checkCancellation()
            guard scope == session.accountScope else { return }
            // Do not replace a title the editor already typed while old subtitles arrived.
            if review.title == initialTitle { review.title = snapshot.title }
            if review.layout == initialLayout { review.layout = snapshot.layout }
            if review.frameFit == initialFit { review.frameFit = snapshot.frameFit }
            if review.subtitleEnabled == initialSubtitles { review.subtitleEnabled = snapshot.subtitleEnabled ?? true }
            review.materials = snapshot.materials.enumerated().map { index, item in
                LocalMaterial(kind: .video, fileURL: SubtitleEditStore.media(jobID: jobID, index: index, scope: scope),
                              thumbnail: nil, duration: item.duration, pixelSize: CGSize(width: item.width, height: item.height))
            }
            review.cues = snapshot.cues
            review.edits = Dictionary(uniqueKeysWithValues: snapshot.cues.map { ($0.id, $0.text) })
            if snapshot.cues.isEmpty {
                problem = "这条成片没有保存字幕。如需添加字幕，请回到手工剪辑识别原声。"
            }
            save()
        } catch {
            if scope == session.accountScope, !Task.isCancelled { problem = session.message(for: error) }
        }
    }
}

private struct SubtitlePreviewPlayer: UIViewControllerRepresentable {
    let player: AVPlayer
    let fill: Bool

    func makeUIViewController(context: Context) -> AVPlayerViewController {
        let controller = AVPlayerViewController()
        controller.player = player
        controller.allowsPictureInPicturePlayback = false
        return controller
    }

    func updateUIViewController(_ controller: AVPlayerViewController, context: Context) {
        controller.videoGravity = fill ? .resizeAspectFill : .resizeAspect
    }
}

struct SubtitleCoverView: View {
    private struct Selection: Encodable { let number: Int }

    @EnvironmentObject private var session: AppSession
    @Environment(\.dismiss) private var dismiss
    let jobID: String
    let onSaved: () -> Void
    @State private var images: [UIImage] = []
    @State private var selected = 1
    @State private var working = false
    @State private var problem: String?
    @State private var retryID = UUID()

    var body: some View {
        NavigationStack {
            VStack(alignment: .leading, spacing: 16) {
                if let problem {
                    Text(problem).foregroundStyle(Theme.cautionInk)
                }
                if !images.isEmpty {
                    HStack(alignment: .top, spacing: 10) {
                        ForEach(images.indices, id: \.self) { index in
                            Button {
                                selected = index + 1
                            } label: {
                                VStack {
                                    Image(uiImage: images[index]).resizable().scaledToFit()
                                        .clipShape(.rect(cornerRadius: 6))
                                        .overlay {
                                            RoundedRectangle(cornerRadius: 6)
                                                .strokeBorder(selected == index + 1 ? Theme.brand : Theme.line,
                                                              lineWidth: selected == index + 1 ? 3 : 1)
                                        }
                                    Text(index == 0 ? "默认封面" : "封面 \(index + 1)")
                                }
                            }
                            .buttonStyle(.plain)
                            .accessibilityAddTraits(selected == index + 1 ? .isSelected : [])
                        }
                    }
                    Button("用这张封面") { Task { await save() } }
                        .buttonStyle(PrimaryButtonStyle())
                        .disabled(working)
                } else if problem != nil {
                    Button("重新加载") { retryID = UUID() }
                } else {
                    ProgressView("正在加载封面…")
                }
                Spacer()
            }
            .padding()
            .navigationTitle("更换封面")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("关闭") { dismiss() } }
            }
        }
        .task(id: retryID) { await load() }
    }

    private func load() async {
        problem = nil
        do {
            var loaded: [UIImage] = []
            for number in 1...3 {
                let request = try session.api.request("GET", "/subtitles/\(jobID)/covers/\(number)")
                let (data, response) = try await URLSession.shared.data(for: request)
                guard (response as? HTTPURLResponse)?.statusCode == 200, let image = UIImage(data: data) else {
                    throw APIError.server("封面暂时无法加载，请重试。")
                }
                loaded.append(image)
            }
            try Task.checkCancellation()
            images = loaded
        } catch {
            if !Task.isCancelled { problem = session.message(for: error) }
        }
    }

    private func save() async {
        working = true
        problem = nil
        defer { working = false }
        do {
            let _: OKResponse = try await session.api.post("/subtitles/\(jobID)/cover", Selection(number: selected))
            onSaved()
            dismiss()
        } catch {
            problem = session.message(for: error)
        }
    }
}

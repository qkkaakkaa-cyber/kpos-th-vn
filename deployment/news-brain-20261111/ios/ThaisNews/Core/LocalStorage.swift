import Foundation

/// Everything the app keeps on the phone, and the rules for removing it.
///
/// - Downloaded videos (Caches/videos): kept for replay and sharing; removed
///   automatically after the chosen number of days, or when over 2 GB.
/// - Works originals and exports (Application Support/work-videos): kept for 72 hours
///   from download or export, independent of the general video cache, excluded from backup.
/// - Material copies and compressed videos (tmp/materials): only needed until
///   the upload finishes; removed after a successful submit and at launch.
/// Generated server movies are retained for seven days. Photos copies are
/// independent and are never removed by this cache manager.
enum LocalStorage {
    static let keepDaysKey = "storage.keepDays"
    static let defaultKeepDays = 7
    static let maxVideoBytes: Int64 = 2 * 1024 * 1024 * 1024
    private static let workVideoLifetime: TimeInterval = 3 * 86_400

    struct Usage {
        var videoBytes: Int64 = 0
        var videoCount = 0
        var otherBytes: Int64 = 0

        var totalBytes: Int64 { videoBytes + otherBytes }
    }

    static var videoFolder: URL {
        FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("videos", isDirectory: true)
    }

    static var tempFolder: URL { FileManager.default.temporaryDirectory }

    static var workVideoFolder: URL {
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("work-videos", isDirectory: true)
    }

    static func prepareWorkVideoFolder() throws {
        var folder = workVideoFolder
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try folder.setResourceValues(values)
    }

    static func freshWorkVideo(_ url: URL, now: Date = Date()) -> Bool {
        guard let modified = (try? url.resourceValues(forKeys: [.contentModificationDateKey]))?.contentModificationDate else {
            return false
        }
        return now.timeIntervalSince(modified) < workVideoLifetime
    }

    static func restoreWorkVideo(_ url: URL) {
        let manager = FileManager.default
        guard !manager.fileExists(atPath: url.path) else { return }
        let previous = videoFolder.appendingPathComponent(url.lastPathComponent)
        guard freshWorkVideo(previous) else { return }
        do {
            try prepareWorkVideoFolder()
            try manager.moveItem(at: previous, to: url)
        } catch { return }
    }

    private static func isLegacyWorkVideo(_ url: URL) -> Bool {
        url.lastPathComponent.range(of: #"^work-.+-[0-9a-f]{24}\.mp4$"#, options: .regularExpression) != nil
            && !url.lastPathComponent.contains("-export-")
    }

    static func videoURL(for jobID: String) -> URL {
        videoFolder.appendingPathComponent("\(jobID).mp4")
    }

    static var keepDays: Int {
        UserDefaults.standard.object(forKey: keepDaysKey) as? Int ?? defaultKeepDays
    }

    // MARK: - Measuring

    private struct Entry {
        let url: URL
        let bytes: Int64
        let modified: Date
    }

    private static func entries(in folder: URL) -> [Entry] {
        let keys: [URLResourceKey] = [.isRegularFileKey, .fileAllocatedSizeKey, .fileSizeKey, .contentModificationDateKey]
        guard let enumerator = FileManager.default.enumerator(at: folder, includingPropertiesForKeys: keys) else {
            return []
        }
        var result: [Entry] = []
        for case let url as URL in enumerator {
            guard let values = try? url.resourceValues(forKeys: Set(keys)), values.isRegularFile == true else { continue }
            let bytes = Int64(values.fileAllocatedSize ?? values.fileSize ?? 0)
            result.append(Entry(url: url, bytes: bytes, modified: values.contentModificationDate ?? .distantPast))
        }
        return result
    }

    static func usage() -> Usage {
        let videos = entries(in: videoFolder) + entries(in: workVideoFolder)
        let other = entries(in: tempFolder)
        return Usage(videoBytes: videos.reduce(0) { $0 + $1.bytes }, videoCount: videos.count,
                     otherBytes: other.reduce(0) { $0 + $1.bytes })
    }

    // MARK: - Removing

    static func deleteVideo(jobID: String) {
        try? FileManager.default.removeItem(at: videoURL(for: jobID))
    }

    static func delete(_ urls: [URL]) {
        for url in urls { try? FileManager.default.removeItem(at: url) }
    }

    static func clearVideos() {
        delete([videoFolder, workVideoFolder])
    }

    /// Material copies, compressed videos, covers and upload bodies.
    static func clearTemporary() {
        let manager = FileManager.default
        for url in (try? manager.contentsOfDirectory(at: tempFolder, includingPropertiesForKeys: nil)) ?? [] {
            try? manager.removeItem(at: url)
        }
    }

    static func clearAll() {
        clearVideos()
        clearTemporary()
        ImageCache.shared.removeAllObjects()
        URLCache.shared.removeAllCachedResponses()
    }

    /// Mark a video as just used, so automatic cleanup keeps it longest.
    static func touch(_ url: URL) {
        try? FileManager.default.setAttributes([.modificationDate: Date()], ofItemAtPath: url.path)
    }

    /// Run at launch: expire old videos, cap their total size, drop leftovers.
    static func autoClean() {
        let days = keepDays
        let now = Date()
        let cachedVideos = entries(in: videoFolder)
        let legacyWorks = cachedVideos.filter { isLegacyWorkVideo($0.url) }
        for entry in legacyWorks + entries(in: workVideoFolder)
        where now.timeIntervalSince(entry.modified) >= workVideoLifetime {
            delete([entry.url])
        }
        var videos = cachedVideos.filter { !isLegacyWorkVideo($0.url) }.sorted { $0.modified > $1.modified }
        if days > 0 {
            let cutoff = Date().addingTimeInterval(-Double(days) * 86_400)
            for entry in videos where entry.modified < cutoff {
                try? FileManager.default.removeItem(at: entry.url)
            }
            videos.removeAll { $0.modified < cutoff }
        }
        var total: Int64 = 0
        for entry in videos {
            total += entry.bytes
            if total > maxVideoBytes { try? FileManager.default.removeItem(at: entry.url) }
        }
        // Nothing is uploading at launch: leftovers older than a day are stale.
        let staleTemp = Date().addingTimeInterval(-86_400)
        for entry in entries(in: tempFolder) where entry.modified < staleTemp {
            try? FileManager.default.removeItem(at: entry.url)
        }
    }
}

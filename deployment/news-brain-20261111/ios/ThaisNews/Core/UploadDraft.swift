import CryptoKit
import Foundation

struct UploadDraft: Codable, Sendable {
    struct Material: Codable, Sendable {
        var isVideo: Bool
        var duration: Double
        var width: Double
        var height: Double
        var thumbnail: Data?
    }

    var title: String
    var text: String
    var reportDate: Date
    var rewrite: Bool
    var signoff: Bool
    var layout: String
    var frameFit: String
    var scriptStyle: String?
    var voice: String
    var music: String
    var duration: Int
    var bgmVolume: Int
    var sourceVolume: Int
    var keepSourceIntro: Bool? = nil
    var subtitleOnly: Bool? = nil
    var voiceDelivery: String? = nil
    var voiceRate: Double? = nil
    var sourceSubtitles: Bool? = nil
}

actor UploadDraftStore {
    static let shared = UploadDraftStore()
    static let recovery = UploadDraftStore(base: URL.applicationSupportDirectory.appendingPathComponent("UploadRecovery", isDirectory: true))

    struct Input: Sendable {
        let file: URL
        let material: UploadDraft.Material
    }

    private struct SavedMaterial: Codable {
        let filename: String
        let material: UploadDraft.Material
        var sourceKey: String? = nil
    }

    private struct SavedDraft: Codable {
        let id: UUID
        let date: Date
        let draft: UploadDraft
        let materials: [SavedMaterial]
    }

    private let files = FileManager.default
    private let base: URL

    init(base: URL = URL.applicationSupportDirectory.appendingPathComponent("UploadDrafts", isDirectory: true)) {
        self.base = base
    }

    struct Preview: Identifiable, Sendable {
        let id: UUID
        let date: Date
        let title: String
        let text: String
        let materialCount: Int

        var displayTitle: String {
            let title = title.trimmingCharacters(in: .whitespacesAndNewlines)
            if !title.isEmpty { return title }
            let firstLine = text.split(whereSeparator: \.isNewline)
                .lazy.map { $0.trimmingCharacters(in: .whitespaces) }
                .first { !$0.isEmpty }
            guard let firstLine else { return "素材草稿" }
            return firstLine.count > 32 ? String(firstLine.prefix(32)) + "…" : firstLine
        }
    }

    func preview(scope: String) throws -> Preview? {
        try read(folder(for: scope)).map(preview)
    }

    private func preview(_ saved: SavedDraft) -> Preview {
        Preview(id: saved.id, date: saved.date, title: saved.draft.title,
                text: saved.draft.text, materialCount: saved.materials.count)
    }

    func save(_ draft: UploadDraft, materials: [Input], scope: String) throws -> Preview {
        try files.createDirectory(at: base, withIntermediateDirectories: true)
        var localOnly = base
        var attributes = URLResourceValues()
        attributes.isExcludedFromBackup = true
        try localOnly.setResourceValues(attributes)

        let folder = folder(for: scope)
        let previous = try? read(folder)
        let id = UUID()
        let assets = folder.appendingPathComponent(id.uuidString, isDirectory: true)
        try files.createDirectory(at: assets, withIntermediateDirectories: true)
        let snapshot: SavedDraft
        do {
            let saved = try materials.enumerated().map { index, input in
                let filename = "\(index).\(input.file.pathExtension)"
                let attributes = try input.file.resourceValues(forKeys: [.fileSizeKey, .contentModificationDateKey])
                let sourceKey = input.file.path + "|\(attributes.fileSize ?? 0)|\(attributes.contentModificationDate?.timeIntervalSince1970 ?? 0)"
                let reusable = previous.flatMap { old -> URL? in
                    guard let prior = old.materials.first(where: { $0.sourceKey == sourceKey }),
                          !prior.filename.isEmpty, prior.filename != ".", prior.filename != "..",
                          prior.filename == (prior.filename as NSString).lastPathComponent else { return nil }
                    return folder.appendingPathComponent(old.id.uuidString).appendingPathComponent(prior.filename)
                }
                let source = reusable ?? input.file
                let target = assets.appendingPathComponent(filename)
                do { try files.linkItem(at: source, to: target) }
                catch { try files.copyItem(at: source, to: target) }
                return SavedMaterial(filename: filename, material: input.material, sourceKey: sourceKey)
            }
            snapshot = SavedDraft(id: id, date: .now, draft: draft, materials: saved)
            try JSONEncoder().encode(snapshot).write(to: manifest(in: folder),
                options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
        } catch {
            try? files.removeItem(at: assets)
            throw error
        }

        // A failed or interrupted save leaves the previous manifest and its files intact.
        for item in (try? files.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)) ?? []
            where item.lastPathComponent != id.uuidString && UUID(uuidString: item.lastPathComponent) != nil {
            try? files.removeItem(at: item)
        }
        return preview(snapshot)
    }

    func restore(scope: String, workingFolder: URL) throws -> (UploadDraft, [Input])? {
        let folder = folder(for: scope)
        guard let snapshot = try read(folder) else { return nil }
        try files.createDirectory(at: workingFolder, withIntermediateDirectories: true)
        let assets = folder.appendingPathComponent(snapshot.id.uuidString, isDirectory: true)
        var working: [Input] = []
        do {
            for entry in snapshot.materials {
                guard !entry.filename.isEmpty, entry.filename != ".", entry.filename != "..",
                      entry.filename == (entry.filename as NSString).lastPathComponent else {
                    throw CocoaError(.fileReadCorruptFile)
                }
                let source = assets.appendingPathComponent(entry.filename)
                let target = workingFolder.appendingPathComponent(UUID().uuidString)
                    .appendingPathExtension(source.pathExtension)
                working.append(Input(file: target, material: entry.material))
                try files.copyItem(at: source, to: target)
            }
        } catch {
            for input in working { try? files.removeItem(at: input.file) }
            throw error
        }
        return (snapshot.draft, working)
    }

    func remove(scope: String) throws {
        let folder = folder(for: scope)
        if files.fileExists(atPath: folder.path) {
            try files.removeItem(at: folder)
        }
    }

    private func folder(for scope: String) -> URL {
        let key = SHA256.hash(data: Data(scope.utf8)).map { String(format: "%02x", $0) }.joined()
        return base.appendingPathComponent(key, isDirectory: true)
    }

    private func manifest(in folder: URL) -> URL {
        folder.appendingPathComponent("draft.json")
    }

    private func read(_ folder: URL) throws -> SavedDraft? {
        let url = manifest(in: folder)
        guard files.fileExists(atPath: url.path) else { return nil }
        return try JSONDecoder().decode(SavedDraft.self, from: Data(contentsOf: url))
    }
}

import Foundation

/// Selection order is the export order; deselecting never silently reorders it.
struct ArticleShareDraft {
    var title: String
    var body: String
    private(set) var selected: [String]

    init(title: String, paragraphs: [String], images: [String]) {
        self.title = title
        body = paragraphs.joined(separator: "\n\n")
        selected = Array(Self.unique(images).prefix(9))
    }

    var caption: String {
        [title, body].map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }.joined(separator: "\n\n")
    }

    mutating func toggle(_ path: String) {
        if selected.contains(path) { selected.removeAll { $0 == path } }
        else { selected.append(path) }
    }

    mutating func move(_ path: String, by offset: Int) {
        guard let index = selected.firstIndex(of: path), selected.indices.contains(index + offset) else { return }
        selected.swapAt(index, index + offset)
    }

    static func unique(_ paths: [String]) -> [String] {
        var seen = Set<String>()
        return paths.filter { seen.insert($0).inserted }
    }
}

import Foundation
import zlib

/// Reads the numbered, uncompressed photo entries produced by the download service.
final class DownloadPhotoArchive: Sendable {
    let photos: [URL]
    private let directory: URL

    private init(photos: [URL], directory: URL) {
        self.photos = photos
        self.directory = directory
    }

    deinit { try? FileManager.default.removeItem(at: directory) }

    enum Failure: LocalizedError {
        case invalid

        var errorDescription: String? {
            "图集文件不完整或无法读取。请重新下载这条图集。"
        }
    }

    private static let maxEntries = 40
    private static let maxBytes: UInt64 = 1024 * 1024 * 1024
    private static let extensions: Set<String> = ["jpg", "jpeg", "png", "webp", "avif"]

    static func open(_ url: URL, expectedCount: Int?) throws -> DownloadPhotoArchive {
        let input = try FileHandle(forReadingFrom: url)
        defer { try? input.close() }
        let length = try input.seekToEnd()
        guard (22...maxBytes).contains(length) else { throw Failure.invalid }
        let tailLength = Int(min(length, 22 + 65_535))
        let tail = try read(input, at: length - UInt64(tailLength), count: tailLength)
        guard let end = stride(from: tail.count - 22, through: 0, by: -1).first(where: {
            tail.word(at: $0) == 0x06054b50 && $0 + 22 + Int(tail.half(at: $0 + 20)) == tail.count
        }) else { throw Failure.invalid }

        let count = Int(tail.half(at: end + 10))
        let centralSize = Int(tail.word(at: end + 12))
        let central = UInt64(tail.word(at: end + 16))
        guard (1...maxEntries).contains(count), expectedCount == nil || expectedCount == count,
              tail.word(at: end + 4) == 0, tail.half(at: end + 8) == count,
              (count * 46...65_536).contains(centralSize),
              central + UInt64(centralSize) == length - UInt64(tail.count - end)
        else { throw Failure.invalid }

        let index = try read(input, at: central, count: centralSize)
        let directory = FileManager.default.temporaryDirectory
            .appendingPathComponent("downloaded-photos-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: false)
        do {
            var cursor = 0
            var photos = [URL]()
            for position in 1...count {
                try Task.checkCancellation()
                guard cursor + 46 <= index.count, index.word(at: cursor) == 0x02014b50 else { throw Failure.invalid }
                let nameCount = Int(index.half(at: cursor + 28))
                let next = cursor + 46 + nameCount + Int(index.half(at: cursor + 30)) + Int(index.half(at: cursor + 32))
                let flags = index.half(at: cursor + 8)
                let size = index.word(at: cursor + 24)
                let crc = index.word(at: cursor + 16)
                let offset = UInt64(index.word(at: cursor + 42))
                guard (5...12).contains(nameCount), next <= index.count, flags & ~0x0808 == 0,
                      index.half(at: cursor + 10) == 0, index.half(at: cursor + 34) == 0,
                      size > 0, index.word(at: cursor + 20) == size,
                      offset + 30 <= central else { throw Failure.invalid }

                let nameBytes = index.subdata(in: cursor + 46..<cursor + 46 + nameCount)
                let name = String(decoding: nameBytes, as: UTF8.self).split(separator: ".", omittingEmptySubsequences: false)
                guard name.count == 2, name[0].utf8.allSatisfy({ (48...57).contains($0) }), Int(name[0]) == position,
                      extensions.contains(String(name[1])) else { throw Failure.invalid }
                let header = try read(input, at: offset, count: 30)
                let start = offset + 30 + UInt64(nameCount) + UInt64(header.half(at: 28))
                guard header.word(at: 0) == 0x04034b50, header.half(at: 6) == flags, header.half(at: 8) == 0,
                      header.half(at: 26) == nameCount, start + UInt64(size) <= central,
                      try read(input, at: offset + 30, count: nameCount) == nameBytes
                else { throw Failure.invalid }

                let output = directory.appendingPathComponent("\(position).\(name[1])")
                try copy(input, from: start, count: Int(size), crc: crc, to: output)
                photos.append(output)
                cursor = next
            }
            guard cursor == index.count else { throw Failure.invalid }
            return DownloadPhotoArchive(photos: photos, directory: directory)
        } catch {
            try? FileManager.default.removeItem(at: directory)
            throw error
        }
    }

    private static func read(_ file: FileHandle, at offset: UInt64, count: Int) throws -> Data {
        try file.seek(toOffset: offset)
        guard let bytes = try file.read(upToCount: count), bytes.count == count else { throw Failure.invalid }
        return bytes
    }

    private static func copy(_ input: FileHandle, from offset: UInt64, count: Int, crc: UInt32, to url: URL) throws {
        guard FileManager.default.createFile(atPath: url.path, contents: nil) else { throw Failure.invalid }
        let output = try FileHandle(forWritingTo: url)
        defer { try? output.close() }
        try input.seek(toOffset: offset)
        var remaining = count
        var checksum = crc32(0, nil, 0)
        while remaining > 0 {
            try Task.checkCancellation()
            let size = min(remaining, 64 * 1024)
            guard let bytes = try input.read(upToCount: size), bytes.count == size else { throw Failure.invalid }
            checksum = bytes.withUnsafeBytes { crc32(checksum, $0.bindMemory(to: UInt8.self).baseAddress, UInt32(size)) }
            try output.write(contentsOf: bytes)
            remaining -= size
        }
        guard checksum == crc else { throw Failure.invalid }
    }
}

private extension Data {
    func half(at offset: Int) -> UInt16 {
        UInt16(self[offset]) | UInt16(self[offset + 1]) << 8
    }

    func word(at offset: Int) -> UInt32 {
        UInt32(half(at: offset)) | UInt32(half(at: offset + 2)) << 16
    }
}

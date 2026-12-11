import AVFoundation
import CryptoKit
import UIKit

enum VideoCoverExport {
    private static let fps: Int32 = 30
    private static let introDuration = CMTime(value: 1, timescale: 1)
    @MainActor private static var exports: [URL: Task<URL, Error>] = [:]

    /// Content identity survives a download retry, cache touch, or a different local filename.
    @MainActor
    static func file(for cover: Data?, source: URL, overlaySeconds: Double = 0, sourceVersion: String? = nil,
                     progress: (@MainActor (Double) -> Void)? = nil) async throws -> URL {
        let asset = AVURLAsset(url: source)
        let (sourceTrack, sourceRange) = try await mainVideoTrack(in: asset)
        let overlay = overlaySeconds.isFinite ? max(0, min(overlaySeconds, sourceRange.duration.seconds)) : 0
        let expectedDuration = sourceRange.duration + (cover == nil || overlay > 0 ? .zero : introDuration)
        let fingerprint: String
        if let sourceVersion, sourceVersion.count == 64,
           sourceVersion.allSatisfy({ $0.isHexDigit }) {
            fingerprint = sourceVersion.lowercased()
        } else {
            fingerprint = try await Task.detached(priority: .utility) { try sourceDigest(source) }.value
        }
        try Task.checkCancellation()
        var identity = Data("h264-aac-v4:overlay=\(overlay):\(fingerprint):".utf8)
        if let cover { identity.append(cover) }
        let key = SHA256.hash(data: identity).prefix(12).map { String(format: "%02x", $0) }.joined()
        let name = "cover-export-\(key).mp4"
        let output = LocalStorage.workVideoFolder.appendingPathComponent(name)
        LocalStorage.restoreWorkVideo(output)
        if LocalStorage.freshWorkVideo(output), await hasCompleteVideo(output, duration: expectedDuration) {
            try Task.checkCancellation()
            return output
        }
        if let export = exports[output] {
            let ready = try await export.value
            try Task.checkCancellation()
            return ready
        }

        let image = cover.flatMap { UIImage(data: $0)?.cgImage }
        if cover != nil, image == nil { throw ExportError.badCover }
        try LocalStorage.prepareWorkVideoFolder()
        let folder = LocalStorage.workVideoFolder
        let intro = folder.appendingPathComponent("\(UUID().uuidString).mp4")
        let silence = folder.appendingPathComponent("\(UUID().uuidString).wav")
        let result = folder.appendingPathComponent("\(UUID().uuidString).mp4")
        let export = Task {
            defer { LocalStorage.delete([intro, silence, result]) }
            progress?(0)
            try await render(source: asset, sourceTrack: sourceTrack, sourceRange: sourceRange,
                             cover: image, overlaySeconds: overlay, intro: intro, silence: silence, output: result, progress: progress)
            // Move only the fully rendered and validated MP4 into the reusable path.
            LocalStorage.delete([output])
            try FileManager.default.moveItem(at: result, to: output)
            LocalStorage.touch(output)
            progress?(1)
            return output
        }
        exports[output] = export
        defer { exports[output] = nil }
        let ready = try await export.value
        try Task.checkCancellation()
        return ready
    }

    private static func sourceDigest(_ source: URL) throws -> String {
        let file = try FileHandle(forReadingFrom: source)
        defer { try? file.close() }
        var hash = SHA256()
        while let data = try file.read(upToCount: 1024 * 1024), !data.isEmpty { hash.update(data: data) }
        return hash.finalize().map { String(format: "%02x", $0) }.joined()
    }

    private static func mainVideoTrack(in asset: AVURLAsset) async throws -> (AVAssetTrack, CMTimeRange) {
        try await MediaAssetInspection.load(asset) {
            var main: (AVAssetTrack, CMTimeRange)?
            for track in try await asset.loadTracks(withMediaType: .video) {
                let (range, enabled) = try await track.load(.timeRange, .isEnabled)
                guard enabled, range.duration.seconds.isFinite, range.duration.seconds > 0 else { continue }
                if let main, main.1.duration >= range.duration { continue }
                main = (track, range)
            }
            guard let main else { throw ExportError.badVideo }
            return main
        }
    }

    private static func hasCompleteVideo(_ url: URL, duration expected: CMTime) async -> Bool {
        guard FileManager.default.fileExists(atPath: url.path) else { return false }
        let asset = AVURLAsset(url: url)
        guard let (_, range) = try? await mainVideoTrack(in: asset),
              let duration = try? await MediaAssetInspection.load(asset, operation: { try await asset.load(.duration) }),
              abs(duration.seconds - expected.seconds) < 0.2,
              abs(range.start.seconds) < 0.12,
              abs(range.end.seconds - expected.seconds) < 0.2 else { return false }

        // A movie header can report the full duration even when its video samples stopped early.
        let probe = max(0, expected.seconds - 0.15)
        let generator = AVAssetImageGenerator(asset: asset)
        generator.maximumSize = CGSize(width: 64, height: 64)
        generator.requestedTimeToleranceBefore = CMTime(seconds: 0.25, preferredTimescale: 600)
        generator.requestedTimeToleranceAfter = CMTime(seconds: 0.08, preferredTimescale: 600)
        let deadline = Task<Void, Never> {
            do { try await Task.sleep(for: .seconds(15)); generator.cancelAllCGImageGeneration() } catch { }
        }
        defer { deadline.cancel() }
        guard let decoded = try? await generator.image(at: CMTime(seconds: probe, preferredTimescale: 600)) else {
            return false
        }
        return abs(decoded.actualTime.seconds - probe) <= 0.26
    }

    private static func render(source: AVURLAsset, sourceTrack: AVAssetTrack, sourceRange: CMTimeRange,
                               cover: CGImage?, overlaySeconds: Double, intro: URL, silence: URL, output: URL,
                               progress: (@MainActor (Double) -> Void)?) async throws {
        let (naturalSize, transform) = try await MediaAssetInspection.load(source) {
            try await sourceTrack.load(.naturalSize, .preferredTransform)
        }
        let bounds = CGRect(origin: .zero, size: naturalSize).applying(transform).standardized
        guard bounds.width.isFinite, bounds.height.isFinite, bounds.width >= 2, bounds.height >= 2,
              sourceRange.duration.seconds > 0 else { throw ExportError.badVideo }
        let size = CGSize(width: ceil(bounds.width / 2) * 2, height: ceil(bounds.height / 2) * 2)
        let coverAsset = AVURLAsset(url: intro)
        let silentAsset = AVURLAsset(url: silence)
        let composition = AVMutableComposition()
        let overlay = cover != nil && overlaySeconds > 0
        let openingDuration = overlay ? CMTime(seconds: overlaySeconds, preferredTimescale: 60_000) : introDuration
        let offset = cover == nil || overlay ? .zero : introDuration
        var instructions: [AVVideoCompositionInstructionProtocol] = []
        if let cover {
            try await makeIntro(cover, size: size, duration: openingDuration, to: intro)
            guard let introTrack = try await coverAsset.loadTracks(withMediaType: .video).first,
                  let opening = composition.addMutableTrack(withMediaType: .video, preferredTrackID: kCMPersistentTrackID_Invalid) else {
                throw ExportError.couldNotExport
            }
            let range = CMTimeRange(start: .zero, duration: openingDuration)
            try opening.insertTimeRange(range, of: introTrack, at: .zero)
            instructions.append(instruction(for: opening, range: range, transform: .identity))
        }
        guard let movie = composition.addMutableTrack(withMediaType: .video, preferredTrackID: kCMPersistentTrackID_Invalid) else {
            throw ExportError.couldNotExport
        }
        try movie.insertTimeRange(sourceRange, of: sourceTrack, at: offset)
        let moveToOrigin = CGAffineTransform(translationX: -bounds.minX, y: -bounds.minY)
        let pictureStart = overlay ? openingDuration : offset
        let pictureDuration = overlay ? sourceRange.duration - openingDuration : sourceRange.duration
        if pictureDuration > .zero {
            instructions.append(instruction(for: movie, range: CMTimeRange(start: pictureStart, duration: pictureDuration),
                                            transform: transform.concatenating(moveToOrigin)))
        }
        var firstAudio: CMTime?
        for track in try await source.loadTracks(withMediaType: .audio) {
            let audioRange = try await track.load(.timeRange)
            let overlap = audioRange.intersection(sourceRange)
            guard overlap.isValid, overlap.duration.seconds > 0 else { continue }
            guard let audio = composition.addMutableTrack(withMediaType: .audio, preferredTrackID: kCMPersistentTrackID_Invalid) else {
                throw ExportError.couldNotExport
            }
            let start = offset + (overlap.start - sourceRange.start)
            firstAudio = min(firstAudio ?? start, start)
            try audio.insertTimeRange(overlap, of: track, at: start)
        }
        if let firstAudio, firstAudio > .zero {
            try writeSilence(to: silence)
            guard let silentTrack = try await silentAsset.loadTracks(withMediaType: .audio).first,
                  let lead = composition.addMutableTrack(withMediaType: .audio, preferredTrackID: kCMPersistentTrackID_Invalid) else {
                throw ExportError.couldNotExport
            }
            try lead.insertTimeRange(CMTimeRange(start: .zero, duration: min(introDuration, firstAudio)),
                                     of: silentTrack, at: .zero)
        }

        let settings = AVMutableVideoComposition()
        settings.renderSize = size
        let sourceFPS = try await sourceTrack.load(.nominalFrameRate)
        // A slide show can report less than one frame per second. Sample the edited timeline
        // often enough to render both the one-second cover and the original picture after it.
        let frameRate = sourceFPS.isFinite && sourceFPS > 0 ? max(24, min(sourceFPS, 120)) : Float(fps)
        settings.frameDuration = CMTime(seconds: 1 / Double(frameRate), preferredTimescale: 60_000)
        settings.sourceTrackIDForFrameTiming = kCMPersistentTrackID_Invalid
        settings.instructions = instructions
        let duration = offset + sourceRange.duration
        try await writeMP4(composition, settings: settings, duration: duration, to: output, progress: progress) { time in
            try sampleCoversEnd(in: source, track: sourceTrack, range: sourceRange,
                                frameTime: sourceRange.start + time - offset)
        }
        guard await hasCompleteVideo(output, duration: duration) else { throw ExportError.incompleteVideo }
    }

    private static func writeMP4(_ asset: AVComposition, settings: AVVideoComposition,
                                 duration: CMTime, to url: URL,
                                 progress: (@MainActor (Double) -> Void)?,
                                 sourceFrameCoversEnd: (CMTime) throws -> Bool) async throws {
        let reader = try AVAssetReader(asset: asset)
        let writer = try AVAssetWriter(outputURL: url, fileType: .mp4)
        writer.shouldOptimizeForNetworkUse = true
        let video = AVAssetReaderVideoCompositionOutput(videoTracks: try await asset.loadTracks(withMediaType: .video),
            videoSettings: [kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange])
        video.videoComposition = settings
        let size = settings.renderSize
        let bitrate = Int(min(24_000_000, max(900_000, size.width * size.height * 5)))
        let videoInput = AVAssetWriterInput(mediaType: .video, outputSettings: [
            AVVideoCodecKey: AVVideoCodecType.h264, AVVideoWidthKey: Int(size.width), AVVideoHeightKey: Int(size.height),
            AVVideoCompressionPropertiesKey: [AVVideoAverageBitRateKey: bitrate, AVVideoAllowFrameReorderingKey: false],
        ])
        guard reader.canAdd(video), writer.canAdd(videoInput) else { throw ExportError.couldNotExport }
        reader.add(video)
        writer.add(videoInput)
        let videoWriter = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: videoInput, sourcePixelBufferAttributes: nil)
        var audioOutput: AVAssetReaderAudioMixOutput?
        var audioInput: AVAssetWriterInput?

        let audioTracks = try await asset.loadTracks(withMediaType: .audio)
        if !audioTracks.isEmpty {
            let audio = AVAssetReaderAudioMixOutput(audioTracks: audioTracks,
                audioSettings: [AVFormatIDKey: kAudioFormatLinearPCM, AVSampleRateKey: 48_000, AVNumberOfChannelsKey: 2])
            let input = AVAssetWriterInput(mediaType: .audio, outputSettings: [
                AVFormatIDKey: kAudioFormatMPEG4AAC, AVSampleRateKey: 48_000, AVNumberOfChannelsKey: 2, AVEncoderBitRateKey: 128_000,
            ])
            guard reader.canAdd(audio), writer.canAdd(input) else { throw ExportError.couldNotExport }
            reader.add(audio)
            writer.add(input)
            audioOutput = audio
            audioInput = input
        }

        guard reader.startReading() else { throw reader.error ?? ExportError.couldNotExport }
        guard writer.startWriting() else { throw writer.error ?? ExportError.couldNotExport }
        defer {
            if reader.status == .reading { reader.cancelReading() }
            if writer.status == .writing { writer.cancelWriting() }
        }
        writer.startSession(atSourceTime: .zero)
        var pendingVideo: CMSampleBuffer?
        var previousImage: CVPixelBuffer?
        var lastWrittenTime = CMTime.invalid
        var lastSourceTime = CMTime.invalid
        var checkedTail = false
        var videoFinished = false
        var reportedPercent = 0
        let halfFrame = CMTimeMultiplyByFloat64(settings.frameDuration, multiplier: 0.5)
        var lastProgress = ContinuousClock.now
        while !videoFinished || audioInput != nil {
            try Task.checkCancellation()
            guard writer.status == .writing else { throw writer.error ?? ExportError.couldNotExport }
            var progressed = false
            if let input = audioInput, let audioOutput, input.isReadyForMoreMediaData {
                if let sample = audioOutput.copyNextSampleBuffer() {
                    guard input.append(sample) else { throw writer.error ?? ExportError.couldNotExport }
                } else {
                    if let error = reader.error { throw error }
                    input.markAsFinished()
                    audioInput = nil
                }
                progressed = true
            }
            if !videoFinished, videoInput.isReadyForMoreMediaData {
                if pendingVideo == nil { pendingVideo = video.copyNextSampleBuffer() }
                if let error = reader.error { throw error }
                let nextSourceTime = pendingVideo.map(CMSampleBufferGetPresentationTimeStamp) ?? duration
                if pendingVideo == nil, !checkedTail, lastSourceTime.isNumeric {
                    checkedTail = true
                    if duration.seconds - lastSourceTime.seconds > 0.2,
                       try !sourceFrameCoversEnd(lastSourceTime) {
                        throw ExportError.incompleteVideo
                    }
                }
                let nextRepeat = lastWrittenTime + settings.frameDuration
                // Between source timestamps a picture is held until the next frame.
                // For the final still we verify its declared end in the original track first.
                if let previousImage, lastWrittenTime.isValid,
                   nextRepeat + halfFrame < nextSourceTime {
                    guard videoWriter.append(previousImage, withPresentationTime: nextRepeat) else {
                        throw writer.error ?? ExportError.couldNotExport
                    }
                    lastWrittenTime = nextRepeat
                } else if let sample = pendingVideo, let image = CMSampleBufferGetImageBuffer(sample) {
                    guard videoWriter.append(image, withPresentationTime: nextSourceTime) else {
                        throw writer.error ?? ExportError.couldNotExport
                    }
                    previousImage = image
                    lastWrittenTime = nextSourceTime
                    lastSourceTime = nextSourceTime
                    pendingVideo = nil
                } else {
                    guard pendingVideo == nil, lastWrittenTime.isValid,
                          duration.seconds - lastWrittenTime.seconds <= 0.2 else {
                        throw ExportError.incompleteVideo
                    }
                    videoInput.markAsFinished()
                    videoFinished = true
                }
                if let progress, lastWrittenTime.isNumeric, lastWrittenTime.seconds.isFinite {
                    let percent = Int(max(0, min(99, lastWrittenTime.seconds / duration.seconds * 100)))
                    if percent > reportedPercent {
                        reportedPercent = percent
                        await progress(Double(percent) / 100)
                    }
                }
                progressed = true
            }
            if progressed {
                lastProgress = ContinuousClock.now
            } else {
                guard ContinuousClock.now - lastProgress < .seconds(20) else { throw ExportError.couldNotExport }
                try await Task.sleep(for: .milliseconds(5))
            }
        }
        if reportedPercent < 99 { await progress?(0.99) }
        writer.endSession(atSourceTime: duration)
        let finishDeadline = Task<Void, Never> {
            do { try await Task.sleep(for: .seconds(30)); writer.cancelWriting() } catch { }
        }
        defer { finishDeadline.cancel() }
        await writer.finishWriting()
        guard writer.status == .completed else { throw writer.error ?? ExportError.couldNotExport }
    }

    private static func sampleCoversEnd(in asset: AVURLAsset, track: AVAssetTrack,
                                        range: CMTimeRange, frameTime: CMTime) throws -> Bool {
        let reader = try AVAssetReader(asset: asset)
        let trackOutput = AVAssetReaderTrackOutput(track: track, outputSettings: nil)
        guard reader.canAdd(trackOutput) else { return false }
        reader.add(trackOutput)
        guard reader.startReading() else { return false }
        defer { reader.cancelReading() }
        while let sample = trackOutput.copyNextSampleBuffer() {
            try Task.checkCancellation()
            let start = CMSampleBufferGetPresentationTimeStamp(sample)
            let length = CMSampleBufferGetDuration(sample)
            if start.isNumeric, length.isNumeric,
               abs(start.seconds - frameTime.seconds) <= 0.12,
               (start + length).seconds >= range.end.seconds - 0.12 {
                return true
            }
        }
        return false
    }

    private static func writeSilence(to url: URL) throws {
        // 48 kHz mono, 16-bit PCM. A real silent sample range starts the audio track at time zero.
        let count = 48_000 * 2
        var wave = Data("RIFF".utf8)
        func append<T: FixedWidthInteger>(_ value: T) {
            var bytes = value.littleEndian
            withUnsafeBytes(of: &bytes) { wave.append(contentsOf: $0) }
        }
        append(UInt32(36 + count))
        wave.append(contentsOf: "WAVEfmt ".utf8)
        append(UInt32(16))
        append(UInt16(1))
        append(UInt16(1))
        append(UInt32(48_000))
        append(UInt32(count))
        append(UInt16(2))
        append(UInt16(16))
        wave.append(contentsOf: "data".utf8)
        append(UInt32(count))
        wave.append(Data(count: count))
        try wave.write(to: url)
    }

    private static func instruction(for track: AVCompositionTrack, range: CMTimeRange,
                                    transform: CGAffineTransform) -> AVVideoCompositionInstructionProtocol {
        let layer = AVMutableVideoCompositionLayerInstruction(assetTrack: track)
        layer.setTransform(transform, at: range.start)
        let instruction = AVMutableVideoCompositionInstruction()
        instruction.timeRange = range
        instruction.layerInstructions = [layer]
        return instruction
    }

    private static func makeIntro(_ image: CGImage, size: CGSize, duration: CMTime, to url: URL) async throws {
        let width = Int(size.width)
        let height = Int(size.height)
        let writer = try AVAssetWriter(outputURL: url, fileType: .mp4)
        let input = AVAssetWriterInput(mediaType: .video, outputSettings: [
            AVVideoCodecKey: AVVideoCodecType.h264, AVVideoWidthKey: width, AVVideoHeightKey: height,
        ])
        let adaptor = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: input, sourcePixelBufferAttributes: [
            kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA,
            kCVPixelBufferWidthKey as String: width, kCVPixelBufferHeightKey as String: height,
        ])
        guard writer.canAdd(input) else { throw ExportError.couldNotExport }
        writer.add(input)
        guard writer.startWriting() else { throw writer.error ?? ExportError.couldNotExport }
        defer {
            if writer.status == .writing { writer.cancelWriting() }
        }
        writer.startSession(atSourceTime: .zero)
        guard let pool = adaptor.pixelBufferPool else { throw ExportError.couldNotExport }
        var buffer: CVPixelBuffer?
        guard CVPixelBufferPoolCreatePixelBuffer(nil, pool, &buffer) == kCVReturnSuccess, let buffer else {
            throw ExportError.couldNotExport
        }
        try draw(image, into: buffer)
        let deadline = ContinuousClock.now + .seconds(15)
        let frames = max(1, Int(ceil(duration.seconds * Double(fps))))
        for frame in 0..<frames {
            while !input.isReadyForMoreMediaData {
                guard writer.status == .writing else { throw writer.error ?? ExportError.couldNotExport }
                guard ContinuousClock.now < deadline else { throw ExportError.couldNotExport }
                try await Task.sleep(for: .milliseconds(10))
            }
            try Task.checkCancellation()
            guard adaptor.append(buffer, withPresentationTime: CMTime(value: CMTimeValue(frame), timescale: fps)) else {
                throw writer.error ?? ExportError.couldNotExport
            }
        }
        input.markAsFinished()
        writer.endSession(atSourceTime: duration)
        await writer.finishWriting()
        guard writer.status == .completed else { throw writer.error ?? ExportError.couldNotExport }
    }

    private static func draw(_ image: CGImage, into buffer: CVPixelBuffer) throws {
        guard CVPixelBufferLockBaseAddress(buffer, []) == kCVReturnSuccess else { throw ExportError.couldNotExport }
        defer { CVPixelBufferUnlockBaseAddress(buffer, []) }
        let width = CVPixelBufferGetWidth(buffer)
        let height = CVPixelBufferGetHeight(buffer)
        let flags = CGBitmapInfo.byteOrder32Little.rawValue | CGImageAlphaInfo.premultipliedFirst.rawValue
        guard let context = CGContext(data: CVPixelBufferGetBaseAddress(buffer), width: width, height: height,
                                      bitsPerComponent: 8, bytesPerRow: CVPixelBufferGetBytesPerRow(buffer),
                                      space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: flags) else {
            throw ExportError.couldNotExport
        }
        context.setFillColor(UIColor.black.cgColor)
        context.fill(CGRect(x: 0, y: 0, width: width, height: height))
        let scale = min(Double(width) / Double(image.width), Double(height) / Double(image.height))
        let fitted = CGSize(width: Double(image.width) * scale, height: Double(image.height) * scale)
        context.interpolationQuality = .high
        context.draw(image, in: CGRect(x: (Double(width) - fitted.width) / 2, y: (Double(height) - fitted.height) / 2,
                                       width: fitted.width, height: fitted.height))
    }

    private enum ExportError: LocalizedError {
        case badCover, badVideo, incompleteVideo, couldNotExport

        var errorDescription: String? {
            switch self {
            case .badCover: return "这张封面无法读取，请重新选一张。"
            case .badVideo: return "无法读取原视频，请重新下载作品。"
            case .incompleteVideo: return "导出的视频画面不完整，请重新导出。若仍失败，可以取消更换封面后再试。"
            case .couldNotExport: return "没能导出 MP4，请检查手机剩余空间后重试。"
            }
        }
    }
}

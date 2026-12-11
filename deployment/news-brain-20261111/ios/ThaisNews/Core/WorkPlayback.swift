import AVFoundation
import Combine
import Foundation

/// A preview owns its requests, recovery and account scope; it never saves to Photos.
@MainActor final class WorkPlayback: ObservableObject {
    struct Source {
        var isCurrent: () -> Bool
        var cached: () async -> URL?
        var stream: () async throws -> URL
        var download: (@escaping @Sendable (Double) -> Void) async throws -> URL
        var failureMessage: (Error) -> String = { _ in "视频没有加载成功，请检查网络后重新加载。" }
    }
    @Published private(set) var player: AVPlayer?
    @Published private(set) var loadingMessage: String?
    @Published private(set) var fraction: Double?
    @Published private(set) var failure: String?
    @Published private(set) var hasStarted = false

    private var source: Source?
    private var identity: UUID?
    private var operation: Task<Void, Never>?
    private var monitor: Task<Void, Never>?
    private var observation: NSKeyValueObservation?
    private var playbackEvents: [NSObjectProtocol] = []
    private var recovered = false
    private var resumeAt: Double = 0
    private let startupTimeout: TimeInterval
    private let stallTimeout: TimeInterval
    private let recoveryTimeout: TimeInterval
    private let interval: TimeInterval

    init(startupTimeout: TimeInterval = 10, stallTimeout: TimeInterval = 12,
         recoveryTimeout: TimeInterval = 75, interval: TimeInterval = 0.5) {
        self.startupTimeout = startupTimeout
        self.stallTimeout = stallTimeout
        self.recoveryTimeout = recoveryTimeout
        self.interval = interval
    }

    func start(_ source: Source, skipCache: Bool = false) {
        stop()
        let id = UUID()
        identity = id
        self.source = source
        loadingMessage = "正在加载视频…"
        operation = Task { [weak self] in
            guard let self else { return }
            do {
                let cached = skipCache ? nil : await source.cached()
                guard valid(id) else { return }
                let url: URL
                if let cached { url = cached } else { url = try await source.stream() }
                guard valid(id) else { return }
                install(url, id: id)
            } catch {
                if valid(id), !Task.isCancelled { recover(id) }
            }
        }
    }

    func stop() {
        identity = nil
        operation?.cancel(); operation = nil
        monitor?.cancel(); monitor = nil
        observation = nil
        clearPlaybackEvents()
        player?.pause(); player?.replaceCurrentItem(with: nil); player = nil
        source = nil
        recovered = false
        resumeAt = 0
        loadingMessage = nil
        fraction = nil
        failure = nil
        hasStarted = false
    }

    private func valid(_ id: UUID) -> Bool {
        identity == id && source?.isCurrent() == true && !Task.isCancelled
    }

    private func install(_ url: URL, id: UUID) {
        guard valid(id) else { return }
        observation = nil
        clearPlaybackEvents()
        player?.pause(); player?.replaceCurrentItem(with: nil)
        let item = AVPlayerItem(url: url)
        item.preferredForwardBufferDuration = 3
        let next = AVPlayer(playerItem: item)
        next.automaticallyWaitsToMinimizeStalling = false
        next.isMuted = false; next.volume = 1
        player = next
        fraction = nil
        hasStarted = false
        loadingMessage = "正在打开视频…"
        observation = item.observe(\.status, options: [.initial, .new]) { [weak self] item, _ in
            guard item.status == .failed else { return }
            Task { @MainActor in
                guard let self, self.valid(id), self.player?.currentItem === item else { return }
                self.recover(id)
            }
        }
        playbackEvents = [Notification.Name.AVPlayerItemPlaybackStalled, .AVPlayerItemFailedToPlayToEndTime].map { event in
            NotificationCenter.default.addObserver(forName: event, object: item, queue: .main) { [weak self] _ in
                Task { @MainActor in
                    guard let self, self.valid(id), self.player?.currentItem === item else { return }
                    self.recover(id)
                }
            }
        }
        if resumeAt.isFinite, resumeAt > 0 {
            next.seek(to: CMTime(seconds: resumeAt, preferredTimescale: 600))
        }
        next.play()
        monitor?.cancel()
        monitor = Task { [weak self, weak next] in
            guard let self, let next else { return }
            var elapsed: TimeInterval = 0
            var lastPosition = resumeAt
            while !Task.isCancelled {
                do { try await Task.sleep(for: .seconds(interval)) } catch { return }
                guard valid(id), player === next else { return }
                let position = next.currentTime().seconds
                if position.isFinite, position > lastPosition + 0.03 {
                    lastPosition = position; elapsed = 0
                    hasStarted = true; loadingMessage = nil
                } else if next.timeControlStatus == .paused && hasStarted {
                    elapsed = 0  // User pause and the end of a movie are not network stalls.
                    loadingMessage = nil
                } else {
                    elapsed += interval
                    if hasStarted { loadingMessage = "正在缓冲视频…" }
                    if elapsed >= (hasStarted ? stallTimeout : startupTimeout) {
                        recover(id)
                        return
                    }
                }
            }
        }
    }

    private func recover(_ id: UUID) {
        guard valid(id), let source else { return }
        guard !recovered else {
            // Multiple notifications from the failed stream must not abort its download.
            if player != nil { fail(id, "视频暂时无法播放，请重新加载。") }
            return
        }
        recovered = true
        let position = player?.currentTime().seconds ?? 0
        resumeAt = position.isFinite ? max(0, position) : 0
        observation = nil
        clearPlaybackEvents()
        monitor?.cancel()
        player?.pause(); player?.replaceCurrentItem(with: nil); player = nil
        operation?.cancel()
        loadingMessage = "正在重新连接并加载完整视频…"
        fraction = 0
        operation = Task { [weak self] in
            guard let self else { return }
            do {
                let local = try await source.download { [weak self] value in
                    Task { @MainActor in
                        guard let self, self.valid(id), self.player == nil else { return }
                        if value.isFinite { self.fraction = min(0.99, max(self.fraction ?? 0, value)) }
                    }
                }
                guard valid(id) else { return }
                install(local, id: id)
            } catch {
                if valid(id), !Task.isCancelled { fail(id, source.failureMessage(error)) }
            }
        }
        let deadline = recoveryTimeout
        monitor = Task { [weak self] in
            do { try await Task.sleep(for: .seconds(deadline)) } catch { return }
            guard let self, self.valid(id), self.player == nil else { return }
            self.fail(id, "视频加载超时，请检查网络后重新加载。")
        }
    }

    private func fail(_ id: UUID, _ message: String) {
        guard identity == id else { return }
        stop()
        failure = message
    }

    private func clearPlaybackEvents() {
        playbackEvents.forEach { NotificationCenter.default.removeObserver($0) }
        playbackEvents = []
    }
}

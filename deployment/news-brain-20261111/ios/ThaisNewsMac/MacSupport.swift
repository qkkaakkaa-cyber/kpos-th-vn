import AppKit
import SwiftUI

/// 服务器在 /options 里给的 AI 处理说明。iPhone 版定义在界面文件里，Mac 版单独放一份同样的结构。
struct ProcessingNotice: Decodable, Identifiable {
    let version: String
    let services: [String]
    let summary: String
    let privacyPath: String
    var id: String { version + services.joined(separator: "|") }
}

enum Palette {
    static let brand = Brand.purple
    static let brandDeep = Brand.deep
    static var brandSoft: Color { Brand.soft }
    static let caution = Brand.caution
    static var cautionSoft: Color { Brand.cautionSoft }
}

enum Clipboard {
    static func copy(_ text: String) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
    }
}

enum TimeText {
    /// 服务器时间（ISO 8601，可能带小数秒）转成「今天 07:10」「11月12日 07:10」。
    static func short(_ value: String?) -> String? {
        guard let value, !value.isEmpty else { return nil }
        let plain = value.replacingOccurrences(of: #"\.\d+"#, with: "", options: .regularExpression)
        guard let date = ISO8601DateFormatter().date(from: plain) else { return String(value.prefix(16)) }
        let style = Date.FormatStyle(locale: Locale(identifier: "zh_CN"))
        if Calendar.current.isDateInToday(date) { return "今天 " + date.formatted(style.hour().minute()) }
        return date.formatted(style.month().day().hour().minute())
    }
}

/// 需要登录才能取的图片（文章配图、找到的图）。
struct AuthImage: View {
    let path: String
    @EnvironmentObject private var session: MacSession
    @State private var image: NSImage?

    var body: some View {
        ZStack {
            Rectangle().fill(Brand.soft)
            if let image {
                Image(nsImage: image).resizable().scaledToFill()
            }
        }
        .clipped()
        .task(id: path) { image = await session.image(path) }
    }
}

struct NoteBox: View {
    let text: String
    var caution = false

    var body: some View {
        Text(text)
            .font(BrandType.note)
            .foregroundStyle(caution ? Brand.caution : Brand.deep)
            .padding(.horizontal, 14)
            .padding(.vertical, 10)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(caution ? Brand.cautionSoft : Brand.soft, in: RoundedRectangle(cornerRadius: 10))
    }
}

/// 一排排自动换行（热词页用）。和 iPhone 版 NewsBrainView 里的 BrainFlow 是同一个算法。
struct FlowLayout: Layout {
    var spacing: CGFloat = 10
    var lineSpacing: CGFloat = 12

    private func rows(_ subviews: Subviews, width: CGFloat) -> [[(index: Int, size: CGSize)]] {
        var result: [[(index: Int, size: CGSize)]] = [[]]
        var used: CGFloat = 0
        for (index, view) in subviews.enumerated() {
            let size = view.sizeThatFits(ProposedViewSize(width: width, height: nil))
            if used > 0, used + spacing + size.width > width {
                result.append([])
                used = 0
            }
            result[result.count - 1].append((index, size))
            used += size.width + (used == 0 ? 0 : spacing)
        }
        return result
    }

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let width = proposal.width ?? 640
        let lines = rows(subviews, width: width)
        let height = lines.reduce(CGFloat(0)) { $0 + ($1.map(\.size.height).max() ?? 0) }
            + lineSpacing * CGFloat(max(0, lines.count - 1))
        return CGSize(width: width, height: height)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        var y = bounds.minY
        for line in rows(subviews, width: bounds.width) {
            let height = line.map(\.size.height).max() ?? 0
            var x = bounds.minX
            for entry in line {
                subviews[entry.index].place(
                    at: CGPoint(x: x, y: y + (height - entry.size.height) / 2),
                    anchor: .topLeading,
                    proposal: ProposedViewSize(entry.size))
                x += entry.size.width + spacing
            }
            y += height + lineSpacing
        }
    }
}

/// 后台任务（来龙去脉、找图、图文稿）的轮询：第一次请求启动任务，之后每 2 秒问一次，直到完成或失败。
enum TaskPoller {
    static func run<Result: Decodable>(_ api: API, path: String, query: [URLQueryItem], retry: Bool,
                                       step: @MainActor @escaping (String) -> Void) async throws -> Result {
        var first = true
        // 一次整理用同一个记录号，服务器据此把结果记到「图文记录」里。
        let record = URLQueryItem(name: "record_id", value: UUID().uuidString.lowercased())
        while true {
            try Task.checkCancellation()
            var items = query + [record]
            if first && retry { items.append(URLQueryItem(name: "retry", value: "1")) }
            first = false
            let task: TuwenTask<Result> = try await api.get(path, query: items)
            if task.state == "done", let result = task.result { return result }
            if task.state == "error" || task.state == "failed" {
                throw APIError.server(task.error.isEmpty ? "没有完成，请重试。" : task.error)
            }
            await step(task.step)
            try await Task.sleep(nanoseconds: 2_000_000_000)
        }
    }
}

/// AI 处理说明：第一次使用需要 AI 的功能前请编辑确认。返回 true 表示可以继续。
struct ConsentGate: ViewModifier {
    @EnvironmentObject private var session: MacSession
    @Binding var pending: ProcessingNotice?
    let onAllow: () -> Void

    func body(content: Content) -> some View {
        content.sheet(item: $pending) { notice in
            VStack(alignment: .leading, spacing: 14) {
                Text("使用 AI 处理前请确认").font(BrandType.heading)
                Text(notice.summary)
                if !notice.services.isEmpty {
                    Text("涉及的服务：" + notice.services.joined(separator: "、")).foregroundStyle(Brand.inkMuted)
                }
                if let link = try? session.api.url(notice.privacyPath) {
                    Link("查看隐私政策", destination: link)
                }
                HStack {
                    Spacer()
                    Button("取消") { pending = nil }
                    Button("同意并继续") {
                        session.grantProcessingConsent(notice)
                        pending = nil
                        onAllow()
                    }
                    .keyboardShortcut(.defaultAction)
                }
            }
            .padding(24)
            .frame(width: 460)
        }
    }
}

extension View {
    func consentGate(_ pending: Binding<ProcessingNotice?>, onAllow: @escaping () -> Void) -> some View {
        modifier(ConsentGate(pending: pending, onAllow: onAllow))
    }
}

extension MacSession {
    /// 需要 AI 的操作统一从这里走：已同意就直接执行，否则先弹出说明。
    func withConsent(_ pending: Binding<ProcessingNotice?>, error errorMessage: Binding<String?>, _ action: @escaping () -> Void) {
        let scope = accountScope
        Task { @MainActor in
            do {
                let options = try await loadOptions()
                guard scope == accountScope, isLoggedIn else { return }
                guard let notice = options.processing else {
                    errorMessage.wrappedValue = "服务器未提供 AI 处理说明，请稍后重试。"
                    return
                }
                if hasProcessingConsent(notice) { action() }
                else { pending.wrappedValue = notice }
            } catch {
                guard scope == accountScope, !Task.isCancelled else { return }
                errorMessage.wrappedValue = message(for: error)
            }
        }
    }
}

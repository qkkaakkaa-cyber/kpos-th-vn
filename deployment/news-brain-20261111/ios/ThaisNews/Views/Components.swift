import SwiftUI
import UIKit

/// Colours from the newsroom design system ("soft purple + mint"), with dark-mode values.
enum Theme {
    static let brand = Color(light: 0x5B44A8, dark: 0xB3A6E0)
    static let onBrand = Color(light: 0xFFFFFF, dark: 0x1D1636)
    static let brandDeep = Color(light: 0x2A1F55, dark: 0xD6CFF0)
    static let brandSoft = Color(light: 0xF1EEFA, dark: 0x2A2442)
    static let brandLine = Color(light: 0xDCD6EE, dark: 0x3D3560)
    static let accent = Color(light: 0x4F9A87, dark: 0x6CC2AC)
    static let accentInk = Color(light: 0x2F6B5C, dark: 0x8FD6C2)
    static let accentDeep = Color(light: 0x2F6B5C, dark: 0xB5E6D8)
    static let accentSoft = Color(light: 0xE2F1EC, dark: 0x18332C)
    static let cautionInk = Color(light: 0x9C5B2B, dark: 0xF0B98F)
    static let cautionSoft = Color(light: 0xFBF0E6, dark: 0x36261A)
    static let panel = Color(light: 0xE5F2EE, dark: 0x1B2C28)
    static let onPanelMuted = Color(light: 0x4E6660, dark: 0xA9BFB8)
    static let surface = Color(light: 0xFFFFFF, dark: 0x121417)
    static let sunken = Color(light: 0xF6F6F8, dark: 0x1A1D21)
    static let line = Color(light: 0xE6E7EB, dark: 0x2E3338)
    static let lineStrong = Color(light: 0x9AA2A8, dark: 0x646D74)
    static let ink = Color(light: 0x16171D, dark: 0xEEF0F2)
    static let inkMuted = Color(light: 0x666A75, dark: 0xAAB0B8)

    // Use arrows as well as colour so rank changes remain distinguishable.
    static let rise = Color(light: 0xB4232C, dark: 0xFF7A7F)
    static let fall = Color(light: 0x2F6B5C, dark: 0x6CC2AC)

    /// Older name kept for code that predates the design system.
    static let purple = brand
}

extension Color {
    init(light: UInt32, dark: UInt32) {
        self.init(UIColor { traits in
            UIColor(hex: traits.userInterfaceStyle == .dark ? dark : light)
        })
    }
}

extension UIColor {
    convenience init(hex: UInt32) {
        self.init(red: CGFloat((hex >> 16) & 0xFF) / 255,
                  green: CGFloat((hex >> 8) & 0xFF) / 255,
                  blue: CGFloat(hex & 0xFF) / 255,
                  alpha: 1)
    }
}

/// The site's round THAIS NEWS logo.
struct BrandLogo: View {
    var size: CGFloat = 40
    var newsroom: Newsroom? = .thailand

    var body: some View {
        Group {
            if newsroom == .thailand {
                Image("BrandLogo").resizable().scaledToFit()
            } else {
                Image(systemName: "newspaper.fill")
                    .font(.system(size: size * 0.45, weight: .semibold))
                    .foregroundStyle(Theme.onBrand)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .background(newsroom == .malaysia ? Color(red: 0.08, green: 0.36, blue: 0.27) : Theme.brand)
            }
        }
            .frame(width: size, height: size)
            .clipShape(Circle())
            .accessibilityLabel(newsroom?.brand ?? "KPOS")
    }
}

// MARK: - Buttons

/// The one solid purple button of a screen.
struct PrimaryButtonStyle: ButtonStyle {
    var height: CGFloat = 52

    func makeBody(configuration: Configuration) -> some View {
        PrimaryLabel(configuration: configuration, height: height)
    }

    private struct PrimaryLabel: View {
        let configuration: ButtonStyleConfiguration
        let height: CGFloat
        @Environment(\.isEnabled) private var enabled

        var body: some View {
            configuration.label
                .font(NewsFonts.body.weight(.semibold))
                .frame(maxWidth: .infinity, minHeight: height)
                .foregroundStyle(enabled ? Theme.onBrand : Theme.inkMuted)
                .background(enabled ? Theme.brand : Theme.line, in: RoundedRectangle(cornerRadius: 12))
                .opacity(configuration.isPressed ? 0.85 : 1)
        }
    }
}

/// White button with a thin border (secondary actions).
struct OutlineButtonStyle: ButtonStyle {
    var tint: Color = Theme.brand
    var height: CGFloat = 52
    var fill: Color = Theme.surface

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(NewsFonts.body.weight(.semibold))
            .frame(maxWidth: .infinity, minHeight: height)
            .foregroundStyle(tint)
            .background(fill, in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).stroke(Theme.line))
            .opacity(configuration.isPressed ? 0.7 : 1)
    }
}

/// Light purple button (small, in-card actions).
struct SoftButtonStyle: ButtonStyle {
    var height: CGFloat = 40

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(NewsFonts.subheadline.weight(.semibold))
            .padding(.horizontal, 14)
            .frame(minHeight: height)
            .foregroundStyle(Theme.brandDeep)
            .background(Theme.brandSoft, in: RoundedRectangle(cornerRadius: 12))
            .opacity(configuration.isPressed ? 0.7 : 1)
    }
}

/// The two ways to turn a news story into a video, side by side.
struct ModeButtons: View {
    @EnvironmentObject private var session: AppSession
    let onQuick: () -> Void
    let onDeep: () -> Void

    var body: some View {
        HStack(spacing: 8) {
            if session.supports(.quick) {
                quickButton
            }
            if session.supports(.deep) {
                deepButton
            }
        }
        .buttonStyle(.plain)
    }

    private var quickButton: some View {
        Button(action: onQuick) {
                VStack(spacing: 1) {
                    Label(CreatorWording.kind("快讯"), systemImage: "bolt").font(NewsFonts.body.weight(.bold))
                    Text(session.isCreator ? "一条重点" : "时长可选").font(NewsFonts.caption2.weight(.semibold)).foregroundStyle(Theme.inkMuted)
                }
                .frame(maxWidth: .infinity, minHeight: 56)
                .foregroundStyle(Theme.brandDeep)
                .background(Theme.surface, in: RoundedRectangle(cornerRadius: 6))
                .overlay(RoundedRectangle(cornerRadius: 6).stroke(Theme.brandLine))
            }
    }

    private var deepButton: some View {
        Button(action: onDeep) {
                VStack(spacing: 1) {
                    Label(CreatorWording.kind("深度解析"), systemImage: "magnifyingglass").font(NewsFonts.body.weight(.bold))
                    Text("2到3分钟").font(NewsFonts.caption2.weight(.semibold)).opacity(0.85)
                }
                .frame(maxWidth: .infinity, minHeight: 56)
                .foregroundStyle(Theme.onBrand)
                .background(Theme.brand, in: RoundedRectangle(cornerRadius: 6))
        }
    }
}

// MARK: - Tags and cards

struct Tag: View {
    enum Kind { case brand, accent, caution, neutral }

    let text: String
    var kind: Kind = .brand
    var icon: String?

    var body: some View {
        HStack(spacing: 3) {
            if let icon { Image(systemName: icon).font(NewsFonts.system(size: 9, weight: .bold)) }
            Text(text)
        }
        .font(NewsFonts.caption2.weight(.semibold))
        .padding(.horizontal, 7)
        .padding(.vertical, 2)
        .foregroundStyle(foreground)
        .background(background, in: RoundedRectangle(cornerRadius: 6))
        .overlay {
            if kind == .neutral { RoundedRectangle(cornerRadius: 6).stroke(Theme.line) }
        }
    }

    private var foreground: Color {
        switch kind {
        case .brand: return Theme.brandDeep
        case .accent: return Theme.accentDeep
        case .caution: return Theme.cautionInk
        case .neutral: return Theme.inkMuted
        }
    }

    private var background: Color {
        switch kind {
        case .brand: return Theme.brandSoft
        case .accent: return Theme.accentSoft
        case .caution: return Theme.cautionSoft
        case .neutral: return Theme.sunken
        }
    }
}

extension View {
    /// Keeps text and cards at a comfortable width on big screens
    /// (iPhone Duo's inner display, iPad, landscape); phones are unaffected.
    func readableWidth(_ width: CGFloat = 680) -> some View {
        frame(maxWidth: width).frame(maxWidth: .infinity)
    }

    /// Tab bar on phones; on wide screens (iPhone Duo opened, iPad) iOS 18 can show it as a sidebar.
    @ViewBuilder
    func adaptiveTabs() -> some View {
        if #available(iOS 18.0, *) {
            self.tabViewStyle(.sidebarAdaptable)
        } else {
            self
        }
    }

    /// White card with a thin border; no shadows, layers come from colour and space.
    func card(padding: CGFloat = 16, radius: CGFloat = 8) -> some View {
        self.padding(padding)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Theme.surface, in: RoundedRectangle(cornerRadius: radius))
            .overlay(RoundedRectangle(cornerRadius: radius).stroke(Theme.line))
    }

    /// Section heading used across screens.
    func sectionTitle() -> some View {
        self.font(NewsFonts.title3.weight(.bold)).foregroundStyle(Theme.ink)
    }
}

/// Underlined tabs ("推荐 / 深度话题 / …") that scroll sideways.
struct UnderlineTabs: View {
    struct Item: Identifiable {
        let id: String
        let name: String
        var dot = false
    }

    let items: [Item]
    @Binding var selection: String

    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 20) {
                ForEach(items) { item in
                    let selected = item.id == selection
                    Button {
                        withAnimation(.snappy(duration: 0.2)) { selection = item.id }
                    } label: {
                        VStack(spacing: 7) {
                            HStack(spacing: 4) {
                                Text(item.name)
                                    .font(NewsFonts.body.weight(selected ? .bold : .medium))
                                    .foregroundStyle(selected ? Theme.ink : Theme.inkMuted)
                                if item.dot {
                                    Circle().fill(Theme.accent).frame(width: 6, height: 6)
                                }
                            }
                            Rectangle()
                                .fill(selected ? Theme.brand : .clear)
                                .frame(height: 2)
                        }
                        .fixedSize()
                    }
                    .buttonStyle(.plain)
                    .accessibilityAddTraits(selected ? .isSelected : [])
                }
            }
        }
        .overlay(alignment: .bottom) { Rectangle().fill(Theme.line).frame(height: 1) }
    }
}

/// Filter chips ("全部 / 生成中 / …").
struct ChipBar: View {
    struct Item: Identifiable {
        let id: String
        let name: String
    }

    let items: [Item]
    @Binding var selection: String

    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                ForEach(items) { item in
                    let selected = item.id == selection
                    Button {
                        selection = item.id
                    } label: {
                        Text(item.name)
                            .font(NewsFonts.subheadline.weight(selected ? .semibold : .medium))
                            .padding(.horizontal, 14)
                            .padding(.vertical, 7)
                            .foregroundStyle(selected ? Theme.onBrand : Theme.ink)
                            .background(selected ? Theme.brand : Theme.surface, in: Capsule())
                            .overlay(Capsule().stroke(selected ? .clear : Theme.line))
                    }
                    .buttonStyle(.plain)
                }
            }
        }
    }
}

enum Format {
    static func reportDay(_ date: Date) -> String {
        let formatter = DateFormatter()
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "yyyy-MM-dd"
        return formatter.string(from: date)
    }

    private static let output: DateFormatter = {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "zh_CN")
        formatter.timeZone = TimeZone(identifier: "Asia/Bangkok")
        formatter.dateFormat = "MM-dd HH:mm"
        return formatter
    }()

    private static let timeOnly: DateFormatter = {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "zh_CN")
        formatter.timeZone = TimeZone(identifier: "Asia/Bangkok")
        formatter.dateFormat = "HH:mm"
        return formatter
    }()

    static var bangkok: Calendar {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "Asia/Bangkok") ?? .current
        return calendar
    }

    static func parse(_ value: String) -> Date? {
        JobTimestamp.parse(value)
    }

    static func date(_ value: String) -> String {
        guard !value.isEmpty else { return "" }
        guard let parsed = parse(value) else {
            return String(value.replacingOccurrences(of: "T", with: " ").prefix(16))
        }
        return output.string(from: parsed)
    }

    /// "18:20" today, "昨天 21:05", otherwise "11-06 21:05".
    static func relative(_ value: String) -> String {
        guard let parsed = parse(value) else { return date(value) }
        let calendar = bangkok
        if calendar.isDateInToday(parsed) { return timeOnly.string(from: parsed) }
        if calendar.isDateInYesterday(parsed) { return "昨天 " + timeOnly.string(from: parsed) }
        return output.string(from: parsed)
    }

    static func time(_ value: String) -> String {
        guard let parsed = parse(value) else { return "" }
        return time(parsed)
    }

    static func time(_ date: Date) -> String { timeOnly.string(from: date) }

    static func megabytes(_ bytes: Int64) -> String {
        let megabytes = Double(bytes) / 1_048_576
        return megabytes >= 1024 ? String(format: "%.2fGB", megabytes / 1024) : String(format: "%.1fMB", megabytes)
    }

    static func duration(seconds: Int) -> String {
        seconds >= 60 ? "\(seconds / 60)分\(seconds % 60)秒" : "\(seconds)秒"
    }
}

/// A short message that slides up from the bottom and disappears.
struct Toast: ViewModifier {
    @Binding var message: String?

    func body(content: Content) -> some View {
        content.overlay(alignment: .bottom) {
            if let message {
                Text(message)
                    .font(NewsFonts.subheadline.weight(.medium))
                    .foregroundStyle(Theme.surface)
                    .multilineTextAlignment(.center)
                    .padding(.horizontal, 18)
                    .padding(.vertical, 11)
                    .background(Theme.ink, in: Capsule())
                    .padding(.horizontal, 24)
                    .padding(.bottom, 28)
                    .transition(.move(edge: .bottom).combined(with: .opacity))
                    .task(id: message) {
                        try? await Task.sleep(nanoseconds: UInt64(max(2.2, Double(message.count) / 12) * 1_000_000_000))
                        withAnimation { self.message = nil }
                    }
            }
        }
        .animation(.spring(duration: 0.3), value: message)
    }
}

extension View {
    func toast(_ message: Binding<String?>) -> some View { modifier(Toast(message: message)) }
}

/// Cover thumbnails need the login header, so AsyncImage can't load them.
enum ImageCache {
    static let shared = NSCache<NSString, UIImage>()
}

struct AuthImage: View {
    let path: String
    var maxSide: CGFloat = 400
    var fill = true
    var fillAlignment: Alignment = .center
    @EnvironmentObject private var session: AppSession
    @State private var image: UIImage?

    var body: some View {
        ZStack {
            Rectangle().fill(fill ? Theme.brandSoft : Color.clear)
            if let image {
                if fill && fillAlignment != .center {
                    GeometryReader { geometry in
                        Image(uiImage: image).resizable().scaledToFill()
                            .frame(width: geometry.size.width, height: geometry.size.height, alignment: fillAlignment)
                            .clipped()
                    }
                } else {
                    Image(uiImage: image).resizable().aspectRatio(contentMode: fill ? .fill : .fit)
                }
            } else if !fill {
                ProgressView().tint(.white)
            } else {
                Image(systemName: "photo").foregroundStyle(Theme.brand.opacity(0.5))
            }
        }
        .clipped()
        .task(id: path) { await load() }
    }

    private func load() async {
        let key = (session.serverAddress + path + "@\(Int(maxSide))") as NSString
        if let cached = ImageCache.shared.object(forKey: key) {
            image = cached
            return
        }
        guard let request = try? session.api.request("GET", path),
              let result = try? await URLSession.shared.data(for: request),
              (result.1 as? HTTPURLResponse)?.statusCode == 200,
              let loaded = UIImage(data: result.0) else { return }
        let small = loaded.scaledToFit(maxSide: maxSide)
        ImageCache.shared.setObject(small, forKey: key)
        image = small
    }
}

struct StateBadge: View {
    let job: Job

    var body: some View {
        switch job.state {
        case "complete": Tag(text: "已完成", kind: .brand, icon: "checkmark")
        case "processing" where job.awaitsSubtitleReview: Tag(text: "待校对", kind: .brand)
        case "processing": Tag(text: job.cancelRequested ? "正在终止" : (job.isQueued ? "排队等待" : "生成中"), kind: .accent)
        case "cancelled": Tag(text: job.stateText, kind: .neutral)
        default: Tag(text: "失败", kind: .caution)
        }
    }
}


/// Explicit labels keep all segmented choices readable without system CJK fonts.
struct NewsSegmentedPicker<Value: Hashable>: View {
    let choices: [(Value, String)]
    @Binding var selection: Value

    var body: some View {
        HStack(spacing: 3) {
            ForEach(choices.indices, id: \.self) { index in
                let choice = choices[index]
                Button { selection = choice.0 } label: {
                    Text(choice.1)
                        .font(NewsFonts.subheadline.weight(selection == choice.0 ? .semibold : .regular))
                        .foregroundStyle(selection == choice.0 ? Theme.brandDeep : Theme.inkMuted)
                        .frame(maxWidth: .infinity, minHeight: 36)
                        .background(selection == choice.0 ? Theme.surface : Color.clear,
                                    in: RoundedRectangle(cornerRadius: 5))
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityAddTraits(selection == choice.0 ? .isSelected : [])
            }
        }
        .padding(3)
        .background(Theme.sunken, in: RoundedRectangle(cornerRadius: 6))
    }
}

/// 「工具」入口。新闻、图文、记录三页隐藏了导航栏，放在页头；其余页面放在导航栏右上角（compact）。

// MARK: - Grouped form pages (upload and tool pages)

extension Theme {
    /// Page behind white cards. Darker than `sunken`, so card edges stay visible on a phone in daylight.
    static let groupedPage = Color(light: 0xEEF0F4, dark: 0x0B0D0F)
    static let card = Color(light: 0xFFFFFF, dark: 0x1B1E23)
    static let cardLine = Color(light: 0xDADDE3, dark: 0x30353B)
    /// Input areas and slots that sit inside a card.
    static let well = Color(light: 0xF5F6F8, dark: 0x111316)
    static let wellLine = Color(light: 0xC9CED6, dark: 0x3F464D)
}

extension View {
    /// 灰底页面上的一张白卡片（米卡快剪各页，和作品详情页同一种样子）：白底、18 圆角、细边框。
    func whiteCard(padding: CGFloat = 16) -> some View {
        self.padding(padding)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Theme.card, in: RoundedRectangle(cornerRadius: 18))
            .overlay(RoundedRectangle(cornerRadius: 18).strokeBorder(Theme.cardLine, lineWidth: 1.5).allowsHitTesting(false))
    }
}

/// 卡片里的小按钮（和作品详情「分享发布」「其他操作」一样）：没选白底细框，选中淡紫底紫字。
struct ChipButtonStyle: ButtonStyle {
    var selected = false

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(NewsFonts.subheadline.weight(.semibold))
            .foregroundStyle(selected ? Theme.brand : Theme.ink)
            .padding(.horizontal, 14)
            .frame(minHeight: 44)
            .background(selected ? Theme.brandSoft : Theme.card, in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(selected ? Color.clear : Theme.cardLine, lineWidth: 1.5))
            .opacity(configuration.isPressed ? 0.7 : 1)
    }
}

/// Section header that reads as a title, not as a caption.
struct FormSectionTitle: View {
    let text: String
    init(_ text: String) { self.text = text }

    var body: some View {
        Text(text)
            .font(NewsFonts.subheadline.weight(.semibold))
            .foregroundStyle(Theme.ink)
            .textCase(nil)
    }
}

extension View {
    /// A Form or List whose white cards sit on the grouped page colour.
    func groupedPage() -> some View {
        scrollContentBackground(.hidden).background(Theme.groupedPage)
    }

    /// Rows of one card. Apply to a Section.
    func cardRows() -> some View {
        listRowBackground(Theme.card).listRowSeparatorTint(Theme.cardLine)
    }

    /// Text input or a slot for picked items.
    func inputWell(focused: Bool = false) -> some View {
        background(Theme.well, in: RoundedRectangle(cornerRadius: 10))
            .overlay {
                RoundedRectangle(cornerRadius: 10)
                    .strokeBorder(focused ? Theme.brand : Theme.wellLine, lineWidth: focused ? 2 : 1)
                    .allowsHitTesting(false)
            }
    }

    /// One option in a list of choices; the selected one is filled and outlined in the brand colour.
    func choiceRow(selected: Bool) -> some View {
        padding(.horizontal, 12)
            .padding(.vertical, 10)
            .background(selected ? Theme.brandSoft : Theme.card, in: RoundedRectangle(cornerRadius: 10))
            .overlay {
                RoundedRectangle(cornerRadius: 10)
                    .strokeBorder(selected ? Theme.brand : Theme.cardLine, lineWidth: selected ? 1.5 : 1)
                    .allowsHitTesting(false)
            }
            .contentShape(RoundedRectangle(cornerRadius: 10))
    }

    /// Bar pinned under a scrolling form: a clear line and a soft shadow separate it from the cards.
    func bottomActionBar() -> some View {
        background(Theme.card.shadow(.drop(color: .black.opacity(0.10), radius: 8, y: -2)))
            .overlay(alignment: .top) { Rectangle().fill(Theme.cardLine).frame(height: 1) }
    }
}

/// A newsroom-wide edit marker. The API only exposes the final two digits.
struct EditedByBadge: View {
    @EnvironmentObject private var session: AppSession
    let tails: [String]?
    var editing: [String]? = nil

    /// 普通版（creator 账号）不显示员工专用的内容。
    var body: some View {
        if !session.isCreator { staffBody }
    }

    @ViewBuilder private var staffBody: some View {
        if Self.title(tails) != nil || Self.editingTitle(editing) != nil {
            HStack(spacing: 8) {
                if let title = Self.title(tails) {
                    Text(title).foregroundStyle(Theme.accentInk)
                        .padding(.horizontal, 8).padding(.vertical, 3)
                        .background(Theme.accentSoft, in: Capsule())
                }
                if let title = Self.editingTitle(editing) {
                    Text(title).foregroundStyle(Theme.cautionInk)
                        .padding(.horizontal, 8).padding(.vertical, 3)
                        .background(Theme.cautionSoft, in: Capsule())
                }
            }
            .font(NewsFonts.caption2.weight(.semibold))
        }
    }

    static func editingTitle(_ tails: [String]?) -> String? {
        guard let tails, !tails.isEmpty else { return nil }
        return people(tails) + " 正在剪"
    }

    static func title(_ tails: [String]?) -> String? {
        guard let tails, !tails.isEmpty else { return nil }
        return people(tails) + " 已剪辑"
    }

    /// 服务器给的是名字就直接显示；账号没起名字时给的是工号后两位，前面补「尾号」。
    private static func people(_ values: [String]) -> String {
        values.map { $0.count == 2 && $0.allSatisfy(\.isNumber) ? "尾号 \($0)" : $0 }
            .joined(separator: "、")
    }
}

/// A cover remains visible separately from the movie and its loading state.
struct CoverPreviewCard: View {
    let path: String
    var data: Data? = nil
    var landscape = false
    @EnvironmentObject private var session: AppSession
    @State private var image: UIImage?
    @State private var failure: String?
    @State private var retry = UUID()
    @State private var showing = false

    private var requestKey: String { "\(session.accountScope)|\(path)|\(data?.hashValue ?? 0)|\(retry)" }
    var body: some View {
        HStack(spacing: 14) {
            Button { showing = true } label: {
                ZStack {
                    RoundedRectangle(cornerRadius: 6).fill(Theme.brandSoft)
                    if let image { Image(uiImage: image).resizable().scaledToFit() }
                    else if failure == nil { ProgressView().tint(Theme.brand) }
                    else { Image(systemName: "photo").foregroundStyle(Theme.inkMuted) }
                }
                .frame(width: 88, height: landscape ? 56 : 144)
                .clipShape(RoundedRectangle(cornerRadius: 6))
            }
            .buttonStyle(.plain).disabled(image == nil)
            .accessibilityLabel("查看完整封面")
            VStack(alignment: .leading, spacing: 8) {
                Text("封面").font(NewsFonts.subheadline.weight(.semibold))
                if let failure {
                    Text(failure).font(NewsFonts.caption).foregroundStyle(Theme.cautionInk)
                    Button("重新加载封面") { retry = UUID() }.font(NewsFonts.footnote)
                } else {
                    Button("查看完整封面") { showing = true }.disabled(image == nil)
                        .font(NewsFonts.footnote.weight(.semibold))
                }
            }
            Spacer(minLength: 0)
        }
        .padding(14)
        .background(Theme.card, in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(Theme.cardLine))
        .task(id: requestKey) { await load() }
        .sheet(isPresented: $showing) {
            NavigationStack {
                ZStack {
                    Color.black.ignoresSafeArea()
                    if let image { Image(uiImage: image).resizable().scaledToFit().padding(12) }
                }
                .navigationTitle("封面").navigationBarTitleDisplayMode(.inline)
                .toolbar { ToolbarItem(placement: .cancellationAction) { Button("关闭") { showing = false } } }
            }
        }
        .onChange(of: session.accountScope) { _, _ in showing = false; image = nil }
        .onChange(of: session.token) { _, _ in retry = UUID() }
    }

    private func load() async {
        let key = requestKey
        let scope = session.accountScope
        let client = session.api
        image = nil; failure = nil
        if let data, let supplied = UIImage(data: data) { image = supplied; return }
        do {
            let request = try client.request("GET", path, timeout: 15)
            let (bytes, response) = try await URLSession.shared.data(for: request)
            try Task.checkCancellation()
            guard scope == session.accountScope, key == requestKey, client.token == session.token else { return }
            guard (response as? HTTPURLResponse)?.statusCode == 200, let loaded = UIImage(data: bytes) else {
                throw APIError.server("封面暂时读取失败，请重新加载。")
            }
            image = loaded.scaledToFit(maxSide: 1600)
        } catch {
            if !Task.isCancelled, scope == session.accountScope, key == requestKey {
                failure = session.message(for: error)
            }
        }
    }
}

/// Available covers are visible inline; tapping one saves the selected App cover.
struct ThreeCoverChoices: View {
    struct SelectedCover {
        let id: String
        let image: Data?
        let embedded: Bool
    }

    private struct Choice: Decodable, Identifiable { let id: String; let image: Data }
    private struct Response: Decodable {
        let covers: [Choice]
        let selectedId: String
        let canSelect: Bool
        let note: String?
        let videoCoverEmbedded: Bool?
        let update: Update?

        var selection: SelectedCover {
            SelectedCover(id: selectedId, image: covers.first { $0.id == selectedId }?.image,
                          embedded: videoCoverEmbedded == true)
        }
    }
    private struct Update: Decodable { let state: String?; let selectedId: String?; let error: String?; let progress: Double?; let stage: String?; let label: String? }
    private struct Selection: Encodable { let optionId: String }
    private struct Saved: Decodable { let ok: Bool; let selectedId: String; let state: String? }
    private struct PreparationFailure: Decodable {
        let error: String?
        let detail: String?
        let code: String?

        var isPending: Bool {
            if code == "cover_preparing" { return true }
            guard let message = error ?? detail else { return true }
            return message.contains("封面") && (message.contains("正在准备") || message.contains("正在后台准备"))
        }
    }
    @EnvironmentObject private var session: AppSession
    let prefix: String
    var landscape = false
    var refreshKey = ""
    var onBusy: (Bool) -> Void = { _ in }
    var onSelectedCover: (SelectedCover) -> Void = { _ in }
    let onSaved: () async -> Void
    @State private var choices: [Choice] = []
    @State private var selectedID = ""
    @State private var embedded = false
    @State private var canSelect = false
    @State private var note: String?
    @State private var saving = false
    @State private var renderProgress: Double?
    @State private var renderLabel = "等待合成…"
    @State private var renderFinished = false
    @State private var problem: String?
    @State private var retry = UUID()
    @State private var preview: UIImage?
    @State private var showingPreview = false

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text(choices.isEmpty ? "选择封面" : "选择封面 · \(choices.count) 张")
                    .font(NewsFonts.subheadline.weight(.semibold))
                Spacer()
            }
            if saving || renderFinished {
                VStack(alignment: .leading, spacing: 7) {
                    HStack {
                        Text(renderLabel)
                        Spacer()
                        if let renderProgress { Text("\(Int(renderProgress))%").monospacedDigit() }
                    }.font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                    if let renderProgress {
                        ProgressView(value: renderProgress, total: 100).tint(Theme.brand)
                            .accessibilityLabel("视频合成进度").accessibilityValue("\(Int(renderProgress))%")
                    } else { ProgressView().tint(Theme.brand) }
                }
            }
            if choices.isEmpty && problem == nil {
                ProgressView("正在读取封面…").font(NewsFonts.footnote)
            }
            HStack(alignment: .top, spacing: 8) {
                ForEach(Array(choices.enumerated()), id: \.element.id) { index, choice in
                    VStack(spacing: 5) {
                        Button { Task { await select(choice) } } label: {
                            VStack(spacing: 5) {
                                if let image = UIImage(data: choice.image) {
                                    Image(uiImage: image).resizable().scaledToFit()
                                        .frame(maxWidth: .infinity)
                                        .aspectRatio(landscape ? 16.0 / 9.0 : 9.0 / 16.0, contentMode: .fit)
                                        .clipShape(RoundedRectangle(cornerRadius: 5))
                                        .overlay { RoundedRectangle(cornerRadius: 5)
                                            .strokeBorder(selectedID == choice.id ? Theme.brand : Theme.line,
                                                          lineWidth: selectedID == choice.id ? 3 : 1) }
                                }
                                Label(selectedID == choice.id ? "当前封面" : "封面 \(index + 1)",
                                      systemImage: selectedID == choice.id ? "checkmark.circle.fill" : "circle")
                                    .font(NewsFonts.caption)
                            }
                        }
                        .buttonStyle(.plain).disabled(saving || !canSelect)
                        .accessibilityLabel("使用封面\(index + 1)")
                        Button("放大") { preview = UIImage(data: choice.image); showingPreview = true }
                            .font(NewsFonts.caption).disabled(saving)
                    }
                    .frame(maxWidth: .infinity)
                }
            }
            if !choices.isEmpty { Text(note ?? (canSelect ? "点选后重新合成视频，完成后即可播放、保存和分享。" : "可查看封面，由作者或管理员更换。"))
                .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted) }
            if let problem {
                Text(problem).font(NewsFonts.footnote).foregroundStyle(Theme.cautionInk)
                Button("重新读取封面") { retry = UUID() }.disabled(saving)
            }
        }
        .padding(14).background(Theme.card, in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(Theme.cardLine))
        .task(id: "\(prefix)|\(session.accountScope)|\(retry)|\(refreshKey)") { await load() }
        .onChange(of: saving) { _, value in onBusy(value) }
        .onDisappear { onBusy(false) }
        .sheet(isPresented: $showingPreview) {
            NavigationStack {
                ZStack { Color.black.ignoresSafeArea(); if let preview { Image(uiImage: preview).resizable().scaledToFit() } }
                    .navigationTitle("封面").navigationBarTitleDisplayMode(.inline)
                    .toolbar { ToolbarItem(placement: .cancellationAction) { Button("关闭") { showingPreview = false } } }
            }
        }
    }
    private func load() async {
        let scope = session.accountScope
        problem = nil
        renderProgress = nil; renderFinished = false
        do {
            let response = try await loadChoices(scope: scope)
            try Task.checkCancellation()
            guard scope == session.accountScope else { return }
            choices = response.covers.filter { UIImage(data: $0.image) != nil }
            selectedID = response.selectedId; canSelect = response.canSelect; note = response.note
            embedded = response.videoCoverEmbedded == true
            onSelectedCover(SelectedCover(id: selectedID, image: choices.first { $0.id == selectedID }?.image,
                                           embedded: embedded))
            if response.update?.state == "processing" {
                saving = true
                defer { saving = false }
                if let update = response.update { apply(update) }
                try await awaitVideo(response.update?.selectedId ?? "", scope: scope)
                await onSaved()
            } else if response.update?.state == "failed" { problem = response.update?.error }
            else if let update = response.update, update.state == "ready", update.selectedId == selectedID, embedded { apply(update) }
            if choices.isEmpty, problem == nil {
                problem = "暂无可选封面，可以继续使用现有成片。"
            }
        } catch { if scope == session.accountScope, !Task.isCancelled { problem = session.message(for: error) } }
    }
    static func selectedCover(for prefix: String, using api: API) async throws -> SelectedCover {
        let response: Response = try await api.get(prefix + "/cover-choices", timeout: 5)
        let selected = response.selection
        guard let image = selected.image, UIImage(data: image) == nil else { return selected }
        return SelectedCover(id: selected.id, image: nil, embedded: selected.embedded)
    }

    private func loadChoices(scope: String) async throws -> Response {
        let api = session.api
        let request = try api.request("GET", prefix + "/cover-choices", timeout: 25)
        for attempt in 0..<20 {
            try Task.checkCancellation()
            guard scope == session.accountScope else { throw CancellationError() }
            let (data, response) = try await api.sendResponse(request)
            try Task.checkCancellation()
            if (response as? HTTPURLResponse)?.statusCode == 503,
               (try? API.decoder.decode(PreparationFailure.self, from: data))?.isPending != false {
                if attempt < 19 { try await Task.sleep(for: .seconds(3)) }
                continue
            }
            return try API.decode(data, response)
        }
        throw APIError.server("封面准备时间较长，请稍后重新读取。")
    }

    private func awaitVideo(_ identity: String, scope: String) async throws {
        for _ in 0..<300 {
            try Task.checkCancellation()
            guard scope == session.accountScope else { throw CancellationError() }
            let update: Update = try await session.api.get(prefix + "/cover-choice-status", timeout: 20)
            try Task.checkCancellation()
            guard scope == session.accountScope else { throw CancellationError() }
            if update.state == "failed" { throw APIError.server(update.error ?? "封面合成失败，请重试。") }
            if update.selectedId == identity { apply(update) }
            if update.state == "ready", update.selectedId == identity { return }
            try await Task.sleep(for: .seconds(2))
        }
        throw APIError.server("视频仍在后台合成，请稍后重新进入查看。")
    }
    private func apply(_ update: Update) {
        if let value = update.progress, value.isFinite {
            renderProgress = max(renderProgress ?? 0, min(update.state == "ready" ? 100 : 99, max(0, value)))
        }
        renderLabel = update.label ?? (update.state == "ready" ? "合成完成" : "正在合成视频…")
        if update.state == "ready" { renderProgress = 100; renderFinished = true }
    }
    private func select(_ choice: Choice) async {
        guard canSelect, !saving, selectedID != choice.id || !embedded else { return }
        saving = true; problem = nil
        renderProgress = 0; renderFinished = false; renderLabel = "正在提交合成…"
        defer { saving = false }
        let scope = session.accountScope
        do {
            let saved: Saved = try await session.api.post(prefix + "/cover-choice", Selection(optionId: choice.id))
            guard scope == session.accountScope else { return }
            guard saved.ok, saved.selectedId == choice.id else { throw APIError.server("封面保存未确认，请重试。") }
            if saved.state == "processing" { try await awaitVideo(choice.id, scope: scope) }
            selectedID = saved.selectedId; embedded = true
            renderProgress = 100; renderFinished = true; renderLabel = "合成完成"
            onSelectedCover(SelectedCover(id: saved.selectedId, image: choice.image, embedded: true))
            await onSaved()
        } catch { if scope == session.accountScope { problem = session.message(for: error) } }
    }
}

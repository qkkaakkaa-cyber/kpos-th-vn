import AppKit
import SwiftUI

/// 泰国中文社桌面版的样式：固定浅色，和 iPhone / iPad 用户端同一套白底、紫色主按钮、浅紫色块。颜色和 iPhone 版 Theme 的浅色值一致。
enum Brand {
    static let purple = Color(hex: 0x6A55A0)
    static let deep = Color(hex: 0x3B2E66)
    static let mid = Color(hex: 0xD3CAEC)
    static let soft = Color(hex: 0xEFECF7)
    static let line = Color(hex: 0xDCD6EE)
    static let surface = Color.white
    static let sunken = Color(hex: 0xFAFAFC)
    static let hairline = Color(hex: 0xE3E7EA)
    static let ink = Color(hex: 0x262833)
    static let inkMuted = Color(hex: 0x666A75)
    static let accent = Color(hex: 0x4F9A87)
    static let accentSoft = Color(hex: 0xE2F1EC)
    static let caution = Color(hex: 0x9C5B2B)
    static let cautionSoft = Color(hex: 0xFBF0E6)
    static let danger = Color(hex: 0xB4232C)

    static let sidebarWidth: CGFloat = 250
    static let gutter: CGFloat = 24
    static let headerInset: CGFloat = 32
}

/// 全应用的文字层级。页面里只用这几种，不单独写字号；图标和热词这类按数值缩放的除外。
enum BrandType {
    /// 页面大标题
    static let display = Font.system(size: 30, weight: .heavy)
    /// 文章标题、弹窗标题
    static let title = Font.system(size: 22, weight: .heavy)
    /// 一栏或一张卡片的标题
    static let heading = Font.system(size: 18, weight: .bold)
    /// 区块小标题
    static let section = Font.system(size: 15, weight: .heavy)
    /// 列表里一行的标题
    static let rowTitle = Font.system(size: 16, weight: .semibold)
    /// 成段阅读的正文
    static let reading = Font.system(size: 17)
    static let body = Font.system(size: 15)
    static let bodyStrong = Font.system(size: 15, weight: .semibold)
    /// 说明和提示
    static let note = Font.system(size: 13)
    static let noteStrong = Font.system(size: 13, weight: .bold)
    /// 时间、来源、计数
    static let caption = Font.system(size: 12)
    static let captionStrong = Font.system(size: 12, weight: .semibold)
}

extension Color {
    init(hex: UInt32) {
        self.init(.sRGB, red: Double((hex >> 16) & 0xFF) / 255, green: Double((hex >> 8) & 0xFF) / 255,
                  blue: Double(hex & 0xFF) / 255, opacity: 1)
    }
}

// MARK: - 按钮

struct BrandButtonStyle: ButtonStyle {
    enum Kind { case primary, secondary, quiet }
    var kind: Kind = .secondary
    var large = false

    func makeBody(configuration: Configuration) -> some View {
        StyledLabel(kind: kind, large: large, configuration: configuration)
    }

    private struct StyledLabel: View {
        let kind: Kind
        let large: Bool
        let configuration: Configuration
        @Environment(\.isEnabled) private var enabled

        var body: some View {
            let fill: Color = kind == .primary ? Brand.purple : kind == .secondary ? Brand.soft : .clear
            let ink: Color = kind == .primary ? .white : Brand.deep
            configuration.label
                .font(.system(size: large ? 16 : 15, weight: .semibold))
                .foregroundStyle(ink)
                .lineLimit(1)
                .padding(.horizontal, large ? 24 : 16)
                .frame(height: large ? 48 : 40)
                .background(fill, in: RoundedRectangle(cornerRadius: large ? 10 : 8))
                .overlay {
                    if kind == .quiet { RoundedRectangle(cornerRadius: 8).strokeBorder(Brand.line) }
                }
                .opacity(enabled ? (configuration.isPressed ? 0.75 : 1) : 0.4)
                .contentShape(Rectangle())
        }
    }
}

extension ButtonStyle where Self == BrandButtonStyle {
    static var brand: BrandButtonStyle { BrandButtonStyle() }
    static var brandPrimary: BrandButtonStyle { BrandButtonStyle(kind: .primary) }
    static var brandPrimaryLarge: BrandButtonStyle { BrandButtonStyle(kind: .primary, large: true) }
    static var brandQuiet: BrandButtonStyle { BrandButtonStyle(kind: .quiet) }
}

// MARK: - 页面框架

/// 每一页的品牌页头：大标题、副标题、右侧操作。下一级页面带「返回」，回到来的那一页。
struct BrandPage<Actions: View>: ViewModifier {
    let title: String
    let subtitle: String
    let back: Bool
    @ViewBuilder let actions: Actions
    @Environment(\.dismiss) private var dismiss

    func body(content: Content) -> some View {
        VStack(spacing: 0) {
            HStack(alignment: .center, spacing: 14) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(title)
                        .font(BrandType.display)
                        .foregroundStyle(Brand.ink)
                        .lineLimit(1)
                    if !subtitle.isEmpty {
                        Text(subtitle).font(BrandType.body).foregroundStyle(Brand.inkMuted).lineLimit(1)
                    }
                }
                Spacer(minLength: 16)
                HStack(spacing: 8) {
                    actions
                    if back {
                        Button { dismiss() } label: { Label("返回", systemImage: "chevron.left") }
                            .buttonStyle(.brandQuiet)
                            .keyboardShortcut("[", modifiers: .command)
                    }
                }
            }
            .padding(.horizontal, Brand.headerInset)
            .padding(.top, 24)
            .padding(.bottom, 14)
            Rectangle().fill(Brand.hairline).frame(height: 1)
            content
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
        }
        .background(Brand.surface)
        .foregroundStyle(Brand.ink)
        .navigationBarBackButtonHidden(true)
        .toolbar(.hidden, for: .windowToolbar)
    }
}

extension View {
    func brandPage<Actions: View>(_ title: String, subtitle: String = "", back: Bool = true,
                                  @ViewBuilder actions: () -> Actions) -> some View {
        modifier(BrandPage(title: title, subtitle: subtitle, back: back, actions: actions))
    }

    func brandPage(_ title: String, subtitle: String = "", back: Bool = true) -> some View {
        modifier(BrandPage(title: title, subtitle: subtitle, back: back) { EmptyView() })
    }

    /// 白底、浅紫描边的卡片。
    func brandCard(padding: CGFloat = 18) -> some View {
        self.padding(padding)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Brand.surface, in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(Brand.line))
    }

    /// 输入框：浅底、紫色描边。
    func brandField() -> some View {
        self.textFieldStyle(.plain)
            .font(BrandType.reading)
            .padding(.horizontal, 14)
            .frame(minHeight: 44)
            .background(Brand.sunken, in: RoundedRectangle(cornerRadius: 8))
            .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(Brand.line))
    }

    func brandEditor() -> some View {
        self.font(BrandType.reading)
            .scrollContentBackground(.hidden)
            .padding(8)
            .background(Brand.sunken, in: RoundedRectangle(cornerRadius: 8))
            .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(Brand.line))
    }
}

/// 表单页：一列卡片，最宽 880。
struct BrandForm<Content: View>: View {
    @ViewBuilder let content: Content

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) { content }
                .padding(.horizontal, Brand.gutter)
                .padding(.vertical, 26)
                .frame(maxWidth: 880, alignment: .leading)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}

struct BrandSection<Content: View>: View {
    let title: String
    @ViewBuilder let content: Content

    init(_ title: String = "", @ViewBuilder content: () -> Content) {
        self.title = title
        self.content = content()
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if !title.isEmpty {
                Text(title).font(BrandType.rowTitle).foregroundStyle(Brand.ink)
            }
            content
        }
        .brandCard()
    }
}

/// 列表里的一行：整行可点，悬停变浅紫。
struct BrandRow<Value: Hashable, Label: View>: View {
    let value: Value
    @ViewBuilder let label: Label
    @State private var hovering = false

    var body: some View {
        NavigationLink(value: value) {
            HStack(spacing: 12) {
                label.frame(maxWidth: .infinity, alignment: .leading)
                Image(systemName: "chevron.right").font(BrandType.captionStrong).foregroundStyle(Brand.purple)
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 13)
            .background(hovering ? Brand.soft : Brand.surface, in: RoundedRectangle(cornerRadius: 10))
            .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(Brand.hairline))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { hovering = $0 }
    }
}

struct BrandTag: View {
    let text: String
    var strong = false

    var body: some View {
        Text(text)
            .font(BrandType.noteStrong)
            .foregroundStyle(strong ? Color.white : Brand.deep)
            .padding(.horizontal, 10)
            .frame(height: 24)
            .background(strong ? Brand.purple : Brand.soft, in: Capsule())
    }
}

struct BrandEmpty: View {
    let title: String
    var detail = ""
    var icon = "tray"

    var body: some View {
        VStack(spacing: 10) {
            Image(systemName: icon).font(.system(size: 30)).foregroundStyle(Brand.purple)
            Text(title).font(BrandType.rowTitle).foregroundStyle(Brand.deep)
            if !detail.isEmpty { Text(detail).font(BrandType.note).foregroundStyle(Brand.inkMuted) }
        }
        .multilineTextAlignment(.center)
        .padding(40)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

/// 品牌分段选择：选中是深紫底白字。
struct BrandSegments<Value: Hashable>: View {
    @Binding var selection: Value
    let options: [(Value, String)]

    var body: some View {
        HStack(spacing: 4) {
            ForEach(Array(options.enumerated()), id: \.offset) { _, option in
                let chosen = option.0 == selection
                Button { selection = option.0 } label: {
                    Text(option.1)
                        .font(BrandType.bodyStrong)
                        .foregroundStyle(chosen ? Color.white : Brand.deep)
                        .padding(.horizontal, 18)
                        .frame(height: 38)
                        .background(chosen ? Brand.deep : Color.clear, in: RoundedRectangle(cornerRadius: 7))
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityAddTraits(chosen ? .isSelected : [])
            }
        }
        .padding(3)
        .background(Brand.soft, in: RoundedRectangle(cornerRadius: 10))
    }
}

// MARK: - 一屏多栏

/// 一屏里的一栏：自己滚动，右边一条细线。不给宽度的那一栏占满剩下的地方。
struct BrandColumn<Content: View>: View {
    var width: CGFloat? = nil
    var tinted = false
    @ViewBuilder let content: Content

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) { content }
                .padding(.horizontal, 24)
                .padding(.vertical, 20)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
        .frame(width: width)
        .frame(maxWidth: width == nil ? .infinity : nil, maxHeight: .infinity)
        .background(tinted ? Brand.sunken : Brand.surface)
        .overlay(alignment: .trailing) { Rectangle().fill(Brand.hairline).frame(width: 1) }
    }
}

/// 带序号的小标题：1 找报道、2 核对链条……
struct StepTitle: View {
    var number: Int? = nil
    let title: String
    var detail = ""

    var body: some View {
        HStack(spacing: 8) {
            if let number {
                Text("\(number)").font(BrandType.noteStrong).foregroundStyle(.white)
                    .frame(width: 24, height: 24).background(Brand.purple, in: Circle())
            }
            Text(title).font(BrandType.heading).foregroundStyle(Brand.ink)
            if !detail.isEmpty { Text(detail).font(BrandType.body).foregroundStyle(Brand.inkMuted) }
        }
    }
}

/// 记录的类型标签：每类一种颜色。
struct KindTag: View {
    let kind: String
    var large = false

    static let colors: [String: (Color, Color)] = [
        "快讯": (Color(hex: 0xEFECF7), Color(hex: 0x3B2E66)), "深度": (Color(hex: 0x6A55A0), .white),
        "上传": (Color(hex: 0xE2F1EC), Color(hex: 0x2F6B5C)), "下载": (Color(hex: 0xE1ECF9), Color(hex: 0x27558F)),
        "口播": (Color(hex: 0xFBF0E6), Color(hex: 0x9C5B2B)), "改写": (Color(hex: 0xFCE8EF), Color(hex: 0x9B2C55)),
        "找素材": (Color(hex: 0xEEF2D8), Color(hex: 0x5B6B1E))]

    var body: some View {
        let pair = KindTag.colors[kind] ?? (Brand.soft, Brand.deep)
        Text(kind)
            .font(.system(size: large ? 15 : 13, weight: .bold))
            .foregroundStyle(pair.1)
            .padding(.horizontal, large ? 15 : 10)
            .frame(height: large ? 38 : 24)
            .background(pair.0, in: Capsule())
    }
}

extension View {
    /// 让按钮文字撑满一行，几个按钮并排时等宽。
    func wide() -> some View { frame(maxWidth: .infinity) }
}

// MARK: - 侧栏

/// 新闻大脑的动态图标：中心和六个节点轮流亮，外圈向外扩散。
struct BrainPulseIcon: View {
    var color: Color = Brand.purple
    @State private var animating = false

    private let nodes: [(CGFloat, CGFloat, CGFloat)] = [
        (0.5, 0.5, 5.2), (0.21, 0.29, 3.6), (0.79, 0.29, 3.6), (0.21, 0.71, 3.6), (0.79, 0.71, 3.6),
        (0.5, 0.15, 2.8), (0.5, 0.85, 2.8)]

    var body: some View {
        ZStack {
            Circle().strokeBorder(color.opacity(0.5), lineWidth: 1.5)
                .scaleEffect(animating ? 1.3 : 0.85)
                .opacity(animating ? 0 : 0.8)
                .animation(.easeOut(duration: 1.8).repeatForever(autoreverses: false), value: animating)
            Canvas { context, size in
                let center = CGPoint(x: size.width / 2, y: size.height / 2)
                for node in nodes.dropFirst() {
                    var line = Path()
                    line.move(to: center)
                    line.addLine(to: CGPoint(x: node.0 * size.width, y: node.1 * size.height))
                    context.stroke(line, with: .color(color.opacity(0.45)), lineWidth: 1.2)
                }
            }
            ForEach(Array(nodes.enumerated()), id: \.offset) { index, node in
                GeometryReader { proxy in
                    Circle().fill(color)
                        .frame(width: node.2, height: node.2)
                        .position(x: node.0 * proxy.size.width, y: node.1 * proxy.size.height)
                        .opacity(animating ? 1 : 0.4)
                        .animation(.easeInOut(duration: 0.9).repeatForever(autoreverses: true).delay(Double(index) * 0.22),
                                   value: animating)
                }
            }
        }
        .frame(width: 24, height: 24)
        .onAppear { animating = true }
        .accessibilityHidden(true)
    }
}

/// 左侧栏：栏目、新闻大脑、工具；左下角是头像和名字，点开是账号。
struct BrandSidebar: View {
    let pages: [SidebarItem]
    let tools: [SidebarItem]
    @Binding var selection: SidebarItem?
    let brand: String
    let userName: String
    let userDetail: String
    @FocusState private var focusedItem: SidebarItem?

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 10) {
                Image("BrandLogo").resizable().scaledToFit().frame(width: 36, height: 36).clipShape(Circle())
                Text(brand).font(BrandType.heading).foregroundStyle(Brand.ink)
            }
            .padding(.horizontal, 20)
            .padding(.top, 52)
            .padding(.bottom, 20)

            VStack(spacing: 4) {
                ForEach(pages) { row($0) }
            }
            .padding(.horizontal, 14)

            if !tools.isEmpty {
                Text("工具").font(.system(size: 14, weight: .bold)).foregroundStyle(Brand.inkMuted)
                    .padding(.horizontal, 26).padding(.top, 16).padding(.bottom, 10)
                VStack(spacing: 4) {
                    ForEach(tools) { row($0, compact: true) }
                }
                .padding(.horizontal, 14)
            }

            Spacer()

            Button { selection = .account } label: {
                HStack(spacing: 10) {
                    Text(String(userName.prefix(1)))
                        .font(BrandType.rowTitle).foregroundStyle(.white)
                        .frame(width: 38, height: 38)
                        .background(Brand.purple, in: Circle())
                    VStack(alignment: .leading, spacing: 2) {
                        Text(userName).font(BrandType.bodyStrong).foregroundStyle(Brand.ink).lineLimit(1)
                        Text(userDetail).font(BrandType.caption).foregroundStyle(Brand.inkMuted).lineLimit(1)
                    }
                    Spacer()
                    Image(systemName: "chevron.right")
                        .font(BrandType.captionStrong)
                        .foregroundStyle(focusedItem == .account ? Brand.purple : Brand.inkMuted)
                }
                .padding(10)
                .background(selection == .account ? Brand.soft : Brand.surface, in: RoundedRectangle(cornerRadius: 12))
                .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(Brand.hairline))
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .focused($focusedItem, equals: .account)
            .focusEffectDisabled()
            .accessibilityAddTraits(selection == .account ? .isSelected : [])
            .padding(14)
        }
        .frame(width: Brand.sidebarWidth)
        .frame(maxHeight: .infinity)
        .background(Brand.sunken)
        .overlay(alignment: .trailing) { Rectangle().fill(Brand.hairline).frame(width: 1) }
    }

    private func row(_ item: SidebarItem, compact: Bool = false) -> some View {
        let chosen = selection == item
        return Button { selection = item } label: {
            HStack(spacing: 10) {
                if item == .brain {
                    BrainPulseIcon()
                } else {
                    Image(systemName: item.icon).font(.system(size: 17, weight: .medium))
                        .foregroundStyle(chosen ? Brand.purple : Brand.inkMuted).frame(width: 19)
                }
                Text(item.title).font(.system(size: compact ? 16 : 17, weight: .semibold))
                    .foregroundStyle(chosen ? Brand.deep : Brand.ink)
                Spacer()
                if focusedItem == item && !chosen {
                    Circle().fill(Brand.purple)
                        .frame(width: 5, height: 5)
                        .accessibilityHidden(true)
                }
            }
            .padding(.horizontal, 12)
            .frame(height: compact ? 42 : 46)
            .background(chosen ? Brand.soft : Color.clear, in: RoundedRectangle(cornerRadius: 10))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .focused($focusedItem, equals: item)
        .focusEffectDisabled()
        .accessibilityAddTraits(chosen ? .isSelected : [])
    }
}

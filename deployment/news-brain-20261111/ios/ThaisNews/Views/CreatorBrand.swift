import PhotosUI
import SwiftUI
import UIKit

// 米卡快剪普通版「我的品牌」：台标、署名、模板，用在用户自己做的每条视频上。
// 不出现泰国中文社，也不出现米卡快剪。台标和署名不能含二维码、电话、微信号（抖音禁止导流），服务器检查。
// 接口（待 Codex 实现）：
//   GET /creator/brand                         → CreatorBrand（logo 为服务器上的台标地址）
//   PUT /creator/brand {…设置, logo_png?}       → CreatorBrand（logo_png 为 base64 PNG，最长边 512；不传表示不改台标）
// 服务器出片时按这些设置叠台标、署名、片尾落款，并套用模板配色。

struct CreatorBrand: Codable, Equatable {
    enum Position: String, Codable, CaseIterable { case topLeading, topTrailing, bottomLeading, bottomTrailing, custom, hidden }
    enum Shape: String, Codable, CaseIterable { case rounded, circle, square, textOnly }
    enum Font: String, Codable, CaseIterable { case sans, rounded, serif }
    enum Source: String, Codable { case text, image }
    /// 画面上能拖动的三样东西。
    enum Part: String, CaseIterable { case logo, title, subtitle }
    enum TitleStyle: String, Codable, CaseIterable { case card, outline, plain }
    enum SubtitleStyle: String, Codable, CaseIterable { case box, outline }

    /// 标题、字幕在画面里的位置（中心点，占画面宽高 0–1）和放大倍数。
    struct Layout: Codable, Equatable {
        var x: Double
        var y: Double
        var scale = 1.0

        init(x: Double, y: Double, scale: Double = 1.0) {
            self.x = x
            self.y = y
            self.scale = scale
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            x = try c.decode(Double.self, forKey: .x)
            y = try c.decode(Double.self, forKey: .y)
            scale = try c.decodeIfPresent(Double.self, forKey: .scale) ?? 1.0
        }
    }

    var signature = ""
    var position: Position = .topLeading
    /// 台标（连同署名）中心点在画面里的位置，0–1。拖动或选四个角时更新，服务器按这个位置叠台标。
    var x = 0.2
    var y = 0.06
    /// 存成固定模板后，以后每条视频自动套用台标、署名、标题字幕版式、片尾和模板配色。
    var autoApply = true
    /// 台标边长占画面宽度的比例（0.10–0.22）。
    var scale = 0.15
    var opacity = 1.0
    var showsSignature = true
    var endCard = true
    var template = "violet"
    var source: Source = .text
    var logoText = ""
    var shape: Shape = .rounded
    var color = "E8553D"
    var font: Font = .sans
    var removeWhite = true
    var circleCrop = false
    var whiteBorder = false
    /// 标题卡：位置、大小、样式（底色卡片 / 描边字 / 纯字），是否带片型标签。
    var title = Layout(x: 0.5, y: 0.68)
    var titleStyle: TitleStyle = .card
    var showsTag = true
    /// 字幕：位置、大小、样式（黑底 / 描边字）。
    var subtitle = Layout(x: 0.5, y: 0.88)
    var subtitleStyle: SubtitleStyle = .box
    /// 服务器上的台标图片地址；没有时为空。
    var logo: String?

    enum CodingKeys: String, CodingKey {
        case signature, position, x, y, autoApply, scale, opacity, showsSignature, endCard, template, source, logoText
        case shape, color, font, removeWhite, circleCrop, whiteBorder, title, titleStyle, showsTag, subtitle, subtitleStyle, logo
    }
}

extension CreatorBrand {
    /// 服务器或旧版本没给的字段用默认值，不会因为少一项就读不出来。
    init(from decoder: Decoder) throws {
        self.init()
        let c = try decoder.container(keyedBy: CodingKeys.self)
        func read<T: Decodable>(_ key: CodingKeys, _ value: inout T) {
            if let found = try? c.decodeIfPresent(T.self, forKey: key) { value = found }
        }
        read(.signature, &signature); read(.position, &position); read(.x, &x); read(.y, &y)
        read(.autoApply, &autoApply); read(.scale, &scale); read(.opacity, &opacity)
        read(.showsSignature, &showsSignature); read(.endCard, &endCard); read(.template, &template)
        read(.source, &source); read(.logoText, &logoText); read(.shape, &shape); read(.color, &color)
        read(.font, &font); read(.removeWhite, &removeWhite); read(.circleCrop, &circleCrop)
        read(.whiteBorder, &whiteBorder); read(.title, &title); read(.titleStyle, &titleStyle)
        read(.showsTag, &showsTag); read(.subtitle, &subtitle); read(.subtitleStyle, &subtitleStyle)
        logo = try? c.decodeIfPresent(String.self, forKey: .logo)
    }

    /// 标题、字幕放回默认位置。
    mutating func resetLayout() {
        title = Layout(x: 0.5, y: 0.68)
        subtitle = Layout(x: 0.5, y: 0.88)
    }

    mutating func move(_ part: Part, x newX: Double, y newY: Double) {
        switch part {
        case .logo:
            x = newX
            y = newY
            position = .custom
        case .title:
            title.x = newX
            title.y = newY
        case .subtitle:
            subtitle.x = newX
            subtitle.y = newY
        }
    }
}

extension CreatorBrand {
    /// 选四个角时的位置；拖动后位置变成「自定义」。
    mutating func place(_ corner: Position) {
        position = corner
        switch corner {
        case .topLeading: (x, y) = (0.2, 0.06)
        case .topTrailing: (x, y) = (0.8, 0.06)
        case .bottomLeading: (x, y) = (0.2, 0.94)
        case .bottomTrailing: (x, y) = (0.8, 0.94)
        case .custom, .hidden: break
        }
    }
}

struct CreatorTemplate: Identifiable, Equatable {
    let id: String
    let name: String
    let card: UInt32
    let text: UInt32
    let accent: UInt32

    static let all = [
        CreatorTemplate(id: "white", name: "简洁白", card: 0xFFFFFF, text: 0x16171D, accent: 0x16171D),
        CreatorTemplate(id: "violet", name: "活力紫", card: 0x6E4FD0, text: 0xFFFFFF, accent: 0xFFD24D),
        CreatorTemplate(id: "ocean", name: "海蓝", card: 0x1D5FD1, text: 0xFFFFFF, accent: 0x7FD6FF),
        CreatorTemplate(id: "orange", name: "暖橙", card: 0xF0782D, text: 0xFFFFFF, accent: 0xFFF1C2),
        CreatorTemplate(id: "mint", name: "薄荷绿", card: 0x1F8A5F, text: 0xFFFFFF, accent: 0xC8F5DF),
        CreatorTemplate(id: "night", name: "夜黑", card: 0x16171D, text: 0xFFFFFF, accent: 0xF0B429),
        CreatorTemplate(id: "sakura", name: "樱粉", card: 0xF4A3B5, text: 0x3A1020, accent: 0xFFFFFF),
        CreatorTemplate(id: "retro", name: "复古黄", card: 0xF2D16B, text: 0x2B2410, accent: 0x8A3B12),
    ]

    static func find(_ id: String) -> CreatorTemplate { all.first { $0.id == id } ?? all[1] }
}

private struct CreatorBrandUpdate: Encodable {
    let brand: CreatorBrand
    let logoPng: String?
}

extension AppSession {
    func creatorBrand() async throws -> CreatorBrand { try await api.get("/creator/brand") }

    func saveCreatorBrand(_ brand: CreatorBrand, logoPNG: Data?) async throws -> CreatorBrand {
        try await api.put("/creator/brand", CreatorBrandUpdate(brand: brand, logoPng: logoPNG?.base64EncodedString()))
    }
}

private extension Color {
    init(rgb: UInt32) { self.init(light: rgb, dark: rgb) }

    init(hexString: String) {
        self.init(rgb: UInt32(hexString, radix: 16) ?? 0xE8553D)
    }

    var hexString: String {
        var red: CGFloat = 0, green: CGFloat = 0, blue: CGFloat = 0, alpha: CGFloat = 0
        UIColor(self).getRed(&red, green: &green, blue: &blue, alpha: &alpha)
        return String(format: "%02X%02X%02X", Int(red * 255), Int(green * 255), Int(blue * 255))
    }
}

// MARK: - 台标（文字做的或上传的图）

/// 用文字做的台标。也用来生成上传给服务器的 PNG。
struct CreatorTextLogo: View {
    let brand: CreatorBrand
    var size: CGFloat

    var body: some View {
        let text = String(brand.logoText.trimmingCharacters(in: .whitespacesAndNewlines).prefix(4))
        let shown = text.isEmpty ? "我" : text
        let color = Color(hexString: brand.color)
        let design: SwiftUI.Font.Design = brand.font == .rounded ? .rounded : brand.font == .serif ? .serif : .default
        let label = Text(shown)
            .font(.system(size: size * (shown.count > 2 ? 0.3 : shown.count == 2 ? 0.36 : 0.48), weight: .heavy, design: design))
            .lineLimit(1)
            .minimumScaleFactor(0.5)
        switch brand.shape {
        case .textOnly:
            label.foregroundStyle(color)
                .shadow(color: .black.opacity(0.5), radius: 2, y: 1)
                .frame(width: size, height: size)
        case .circle:
            label.foregroundStyle(.white).frame(width: size, height: size).background(color, in: Circle())
        case .square:
            label.foregroundStyle(.white).frame(width: size, height: size).background(color, in: Rectangle())
        case .rounded:
            label.foregroundStyle(.white).frame(width: size, height: size)
                .background(color, in: RoundedRectangle(cornerRadius: size * 0.26))
        }
    }
}

/// 预览和设置页里显示的台标：上传了图就用图，否则用文字台标。
struct CreatorLogoMark: View {
    let brand: CreatorBrand
    var image: UIImage?
    var size: CGFloat

    var body: some View {
        Group {
            if brand.source == .image, let image {
                Image(uiImage: image).resizable().scaledToFit()
                    .frame(width: size, height: size)
                    .clipShape(brand.circleCrop ? AnyShape(Circle()) : AnyShape(Rectangle()))
                    .overlay {
                        if brand.whiteBorder {
                            (brand.circleCrop ? AnyShape(Circle()) : AnyShape(Rectangle())).stroke(.white, lineWidth: max(1, size * 0.05))
                        }
                    }
            } else if brand.source == .image, let path = brand.logo, !path.isEmpty {
                AuthImage(path: path, maxSide: size * 3, fill: false)
                    .frame(width: size, height: size)
            } else {
                CreatorTextLogo(brand: brand, size: size)
            }
        }
        .opacity(brand.opacity)
    }
}

// MARK: - 成片预览（和服务器出片的版式一致）

struct CreatorBrandPreview: View {
    let brand: CreatorBrand
    var image: UIImage?
    var width: CGFloat = 150
    /// 正在调整的那一样，画虚线框。
    var selected: CreatorBrand.Part? = nil
    /// 传了就能在预览上拖动台标、标题、字幕（x、y 为 0–1）。
    var onMove: ((CreatorBrand.Part, Double, Double) -> Void)? = nil

    private var height: CGFloat { width * 16 / 9 }

    var body: some View {
        let template = CreatorTemplate.find(brand.template)
        ZStack {
            LinearGradient(colors: [Color(rgb: 0x5A6270), Color(rgb: 0x2C3038)], startPoint: .top, endPoint: .bottom)
            Image(systemName: "photo").font(.system(size: width * 0.22)).foregroundStyle(.white.opacity(0.18))

            draggable(.title, x: brand.title.x, y: brand.title.y) { titleBlock(template) }
            draggable(.subtitle, x: brand.subtitle.x, y: brand.subtitle.y) { subtitleBlock }
            if brand.position != .hidden {
                draggable(.logo, x: brand.x, y: brand.y) {
                    HStack(spacing: width * 0.025) {
                        if brand.x > 0.5 { signatureLabel }
                        CreatorLogoMark(brand: brand, image: image, size: width * brand.scale)
                        if brand.x <= 0.5 { signatureLabel }
                    }
                }
            }
            Text("AI 生成配音")
                .font(.system(size: width * 0.045))
                .foregroundStyle(.white)
                .padding(.horizontal, 4).padding(.vertical, 1)
                .background(.black.opacity(0.45), in: RoundedRectangle(cornerRadius: 3))
                .padding(width * 0.04)
                .frame(maxWidth: .infinity, maxHeight: .infinity,
                       alignment: brand.x > 0.5 && brand.y < 0.5 ? .topLeading : .topTrailing)
                .allowsHitTesting(false)
        }
        .frame(width: width, height: height)
        .coordinateSpace(name: "creatorPreview")
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .accessibilityElement(children: onMove == nil ? .ignore : .contain)
        .accessibilityLabel("成片预览")
    }

    private func draggable<Content: View>(_ part: CreatorBrand.Part, x: Double, y: Double,
                                          @ViewBuilder content: () -> Content) -> some View {
        content()
            .padding(4)
            .overlay {
                if onMove != nil {
                    RoundedRectangle(cornerRadius: 6)
                        .strokeBorder(.white.opacity(selected == part ? 0.95 : 0.35),
                                      style: StrokeStyle(lineWidth: selected == part ? 1.5 : 1, dash: [3]))
                }
            }
            .position(x: x * width, y: y * height)
            .gesture(DragGesture(coordinateSpace: .named("creatorPreview")).onChanged { value in
                onMove?(part, min(0.95, max(0.05, value.location.x / width)), min(0.96, max(0.04, value.location.y / height)))
            }, including: onMove == nil ? .none : .all)
            .accessibilityLabel(part == .logo ? "台标" : part == .title ? "标题" : "字幕")
            .accessibilityHint(onMove == nil ? "" : "拖动可以调整位置")
    }

    @ViewBuilder private func titleBlock(_ template: CreatorTemplate) -> some View {
        let k = brand.title.scale
        VStack(alignment: .leading, spacing: width * 0.03 * k) {
            if brand.showsTag {
                Text(CreatorWording.kind("1分钟看懂"))
                    .font(.system(size: width * 0.05 * k, weight: .heavy))
                    .foregroundStyle(template.card == 0xFFFFFF ? Color.white : Color(rgb: template.card))
                    .padding(.horizontal, width * 0.03).padding(.vertical, 1)
                    .background(template.card == 0xFFFFFF ? Color(rgb: 0x16171D) : Color(rgb: template.accent),
                                in: RoundedRectangle(cornerRadius: 4))
            }
            let text = Text("这里是视频标题").font(.system(size: width * 0.085 * k, weight: .heavy))
            switch brand.titleStyle {
            case .card:
                text.foregroundStyle(Color(rgb: template.text))
                    .padding(.horizontal, width * 0.04).padding(.vertical, width * 0.03)
                    .background(Color(rgb: template.card), in: RoundedRectangle(cornerRadius: width * 0.03))
            case .outline:
                text.foregroundStyle(template.card == 0xFFFFFF ? Color.white : Color(rgb: template.card))
                    .shadow(color: .white, radius: 0, x: 1, y: 1).shadow(color: .white, radius: 0, x: -1, y: -1)
                    .shadow(color: .black.opacity(0.5), radius: 3, y: 1)
            case .plain:
                text.foregroundStyle(.white).shadow(color: .black.opacity(0.6), radius: 3, y: 1)
            }
        }
        .frame(maxWidth: width * 0.86, alignment: .leading)
    }

    @ViewBuilder private var subtitleBlock: some View {
        let text = Text("字幕在这里")
            .font(.system(size: width * 0.055 * brand.subtitle.scale, weight: .bold))
            .foregroundStyle(.white)
        switch brand.subtitleStyle {
        case .box:
            text.padding(.horizontal, width * 0.03).padding(.vertical, 2)
                .background(.black.opacity(0.6), in: RoundedRectangle(cornerRadius: 4))
        case .outline:
            text.shadow(color: .black, radius: 0, x: 1, y: 1).shadow(color: .black, radius: 0, x: -1, y: -1)
                .shadow(color: .black.opacity(0.7), radius: 2)
        }
    }

    @ViewBuilder private var signatureLabel: some View {
        if brand.showsSignature && !brand.signature.isEmpty {
            Text(brand.signature)
                .font(.system(size: width * 0.055, weight: .bold))
                .foregroundStyle(.white)
                .shadow(color: .black.opacity(0.6), radius: 2, y: 1)
                .lineLimit(1)
        }
    }
}

// MARK: - 我的品牌

struct CreatorBrandView: View {
    @EnvironmentObject private var session: AppSession
    @Environment(\.dismiss) private var dismiss
    @State private var brand = CreatorBrand()
    @State private var saved = CreatorBrand()
    @State private var pickedLogo: UIImage?
    @State private var loading = true
    @State private var saving = false
    @State private var error: String?
    @State private var editingLogo = false
    @State private var part: CreatorBrand.Part = .title

    private var changed: Bool { brand != saved || pickedLogo != nil }

    var body: some View {
        Form {
            Section {
                HStack {
                    Spacer()
                    CreatorBrandPreview(brand: brand, image: pickedLogo, width: 190, selected: part) { moved, x, y in
                        part = moved
                        brand.move(moved, x: x, y: y)
                    }
                    Spacer()
                }
                .listRowBackground(Color.clear)
                Picker("调整哪一样", selection: $part) {
                    Text("标题").tag(CreatorBrand.Part.title)
                    Text("字幕").tag(CreatorBrand.Part.subtitle)
                    Text("台标").tag(CreatorBrand.Part.logo)
                }
                .pickerStyle(.segmented)
                .listRowBackground(Color.clear)
            } footer: {
                Text("台标、标题、字幕都可以按住拖到任意位置 · 改了马上看到").frame(maxWidth: .infinity)
            }

            layoutControls

            Section {
                Button { editingLogo = true } label: {
                    HStack(spacing: 12) {
                        CreatorLogoMark(brand: brand, image: pickedLogo, size: 40)
                        VStack(alignment: .leading, spacing: 2) {
                            Text("台标").foregroundStyle(Theme.ink)
                            Text(brand.source == .image ? "上传的图片" : "用文字做的台标")
                                .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                        }
                        Spacer()
                        Text("编辑").foregroundStyle(Theme.brand)
                    }
                }
                LabeledContent("署名") {
                    TextField("比如 小明看泰国", text: Binding(
                        get: { brand.signature }, set: { brand.signature = String($0.prefix(12)) }))
                        .multilineTextAlignment(.trailing)
                }
                Picker("台标位置", selection: Binding(get: { brand.position }, set: { brand.place($0) })) {
                    Text("左上").tag(CreatorBrand.Position.topLeading)
                    Text("右上").tag(CreatorBrand.Position.topTrailing)
                    Text("左下").tag(CreatorBrand.Position.bottomLeading)
                    Text("右下").tag(CreatorBrand.Position.bottomTrailing)
                    Text("拖动的位置").tag(CreatorBrand.Position.custom)
                    Text("不显示").tag(CreatorBrand.Position.hidden)
                }
                Toggle("片尾落款", isOn: $brand.endCard).tint(Theme.brand)
            } footer: {
                Text("署名最多 12 个字。台标和署名里不能有二维码、电话、微信号等联系方式。")
            }

            Section("模板") {
                LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 10), count: 4), spacing: 12) {
                    ForEach(CreatorTemplate.all) { template in
                        Button { brand.template = template.id } label: {
                            VStack(spacing: 4) {
                                RoundedRectangle(cornerRadius: 10)
                                    .fill(Color(rgb: template.card))
                                    .frame(height: 44)
                                    .overlay(Capsule().fill(Color(rgb: template.accent)).frame(width: 34, height: 6))
                                    .overlay(RoundedRectangle(cornerRadius: 10)
                                        .strokeBorder(brand.template == template.id ? Theme.brand : Theme.line,
                                                      lineWidth: brand.template == template.id ? 2.5 : 1))
                                Text(template.name)
                                    .font(NewsFonts.caption.weight(.bold))
                                    .foregroundStyle(brand.template == template.id ? Theme.brand : Theme.ink)
                            }
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel("模板 \(template.name)")
                        .accessibilityAddTraits(brand.template == template.id ? .isSelected : [])
                    }
                }
                .padding(.vertical, 6)
            }

            Section {
                Toggle("以后做视频自动套用", isOn: $brand.autoApply).tint(Theme.brand)
            } footer: {
                Text(brand.autoApply ? "保存后就是你的固定模板：以后每条视频自动带上这套台标、署名、标题和字幕的位置样式、片尾和配色，不用每次再设。"
                                     : "关掉后，出片不带台标和署名，只用模板配色。")
            }

            if let error { Section { Text(error).foregroundStyle(Theme.rise) } }
        }
        .groupedPage()
        .navigationTitle("我的品牌")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .confirmationAction) {
                Button(saving ? "保存中…" : "保存为固定模板") { Task { await save() } }
                    .disabled(saving || loading || !changed)
            }
        }
        .navigationDestination(isPresented: $editingLogo) {
            CreatorLogoEditor(brand: $brand, pickedLogo: $pickedLogo)
        }
        .overlay { if loading { ProgressView() } }
        .task { await load() }
    }

    /// 选中标题或字幕时显示它的大小和样式；选中台标时显示台标相关设置（在下面一组）。
    @ViewBuilder private var layoutControls: some View {
        switch part {
        case .title:
            Section("标题") {
                VStack(alignment: .leading) {
                    Text("大小 \(Int(brand.title.scale * 100))%").font(NewsFonts.footnote)
                    Slider(value: $brand.title.scale, in: 0.7...1.4)
                }
                Picker("样式", selection: $brand.titleStyle) {
                    Text("底色卡片").tag(CreatorBrand.TitleStyle.card)
                    Text("描边字").tag(CreatorBrand.TitleStyle.outline)
                    Text("纯字").tag(CreatorBrand.TitleStyle.plain)
                }
                .pickerStyle(.segmented)
                Toggle("带片型标签", isOn: $brand.showsTag)
                Button("标题、字幕放回默认位置") { brand.resetLayout() }
            }
            .tint(Theme.brand)
        case .subtitle:
            Section("字幕") {
                VStack(alignment: .leading) {
                    Text("大小 \(Int(brand.subtitle.scale * 100))%").font(NewsFonts.footnote)
                    Slider(value: $brand.subtitle.scale, in: 0.7...1.5)
                }
                Picker("样式", selection: $brand.subtitleStyle) {
                    Text("黑底").tag(CreatorBrand.SubtitleStyle.box)
                    Text("描边字").tag(CreatorBrand.SubtitleStyle.outline)
                }
                .pickerStyle(.segmented)
                Button("标题、字幕放回默认位置") { brand.resetLayout() }
            }
            .tint(Theme.brand)
        case .logo:
            EmptyView()
        }
    }

    @MainActor private func load() async {
        defer { loading = false }
        do {
            let value = try await session.creatorBrand()
            brand = value
            saved = value
        } catch {
            brand.signature = session.user?.name ?? ""
            brand.logoText = String((session.user?.name ?? "").prefix(2))
            saved = brand
            self.error = "品牌设置暂时读不到：\(error.localizedDescription)"
        }
    }

    @MainActor private func save() async {
        saving = true
        error = nil
        defer { saving = false }
        do {
            let png = brand.source == .image ? pickedLogo.flatMap { CreatorLogoImage.prepared($0, brand: brand) }
                                             : CreatorLogoImage.renderText(brand)
            let value = try await session.saveCreatorBrand(brand, logoPNG: png)
            brand = value
            saved = value
            pickedLogo = nil
            dismiss()
        } catch {
            self.error = error.localizedDescription
        }
    }
}

// MARK: - 台标编辑

struct CreatorLogoEditor: View {
    @Binding var brand: CreatorBrand
    @Binding var pickedLogo: UIImage?
    @State private var pick: PhotosPickerItem?
    @State private var customColor = Color.red
    @State private var error: String?

    private static let colors = ["E8553D", "6E4FD0", "1D5FD1", "1F8A5F", "16171D", "F0B429"]

    var body: some View {
        Form {
            Section {
                HStack {
                    Spacer()
                    CreatorBrandPreview(brand: brand, image: pickedLogo, width: 150, selected: .logo) { moved, x, y in
                        // 台标页只拖台标。
                        if moved == .logo { brand.move(.logo, x: x, y: y) }
                    }
                    Spacer()
                }
                .listRowBackground(Color.clear)
                Picker("台标做法", selection: $brand.source) {
                    Text("用文字做").tag(CreatorBrand.Source.text)
                    Text("上传图片").tag(CreatorBrand.Source.image)
                }
                .pickerStyle(.segmented)
                .listRowBackground(Color.clear)
            }

            if brand.source == .text { textSections } else { imageSections }

            Section {
                Picker("位置", selection: Binding(get: { brand.position }, set: { brand.place($0) })) {
                    Text("左上").tag(CreatorBrand.Position.topLeading)
                    Text("右上").tag(CreatorBrand.Position.topTrailing)
                    Text("左下").tag(CreatorBrand.Position.bottomLeading)
                    Text("右下").tag(CreatorBrand.Position.bottomTrailing)
                }
                .pickerStyle(.segmented)
                VStack(alignment: .leading) {
                    Text("大小").font(NewsFonts.footnote)
                    Slider(value: $brand.scale, in: 0.10...0.22)
                }
                VStack(alignment: .leading) {
                    Text("透明度 \(Int(brand.opacity * 100))%").font(NewsFonts.footnote)
                    Slider(value: $brand.opacity, in: 0.4...1.0)
                }
                Toggle("台标旁边显示署名", isOn: $brand.showsSignature)
            } header: {
                Text("位置和大小")
            } footer: {
                Text("也可以直接在上面的预览里按住台标拖动。")
            }
            .tint(Theme.brand)

            Section {
                if let error { Text(error).foregroundStyle(Theme.rise) }
            } footer: {
                Text("台标里不能有二维码、电话、微信号等联系方式（抖音规定不能导流），保存后服务器会自动检查。")
            }
        }
        .groupedPage()
        .navigationTitle("台标")
        .navigationBarTitleDisplayMode(.inline)
        .onChange(of: pick) { _, item in
            guard let item else { return }
            Task { await loadPicked(item) }
        }
        .onChange(of: customColor) { _, value in brand.color = value.hexString }
    }

    @ViewBuilder private var textSections: some View {
        Section("台标上的字（1–4 个字）") {
            TextField("比如 小明", text: Binding(get: { brand.logoText }, set: { brand.logoText = String($0.prefix(4)) }))
        }
        Section("形状") {
            HStack(spacing: 10) {
                ForEach(CreatorBrand.Shape.allCases, id: \.self) { shape in
                    Button { brand.shape = shape } label: {
                        VStack(spacing: 4) {
                            CreatorTextLogo(brand: sample(shape), size: 30)
                            Text(shapeName(shape)).font(NewsFonts.caption.weight(.bold)).foregroundStyle(Theme.ink)
                        }
                        .frame(maxWidth: .infinity, minHeight: 64)
                        .background(Theme.surface, in: RoundedRectangle(cornerRadius: 12))
                        .overlay(RoundedRectangle(cornerRadius: 12)
                            .strokeBorder(brand.shape == shape ? Theme.brand : Theme.line, lineWidth: brand.shape == shape ? 2 : 1))
                    }
                    .buttonStyle(.plain)
                }
            }
            .listRowBackground(Color.clear)
        }
        Section("颜色") {
            HStack(spacing: 12) {
                ForEach(Self.colors, id: \.self) { hex in
                    Button { brand.color = hex } label: {
                        Circle().fill(Color(hexString: hex)).frame(width: 32, height: 32)
                            .overlay(Circle().strokeBorder(.white, lineWidth: brand.color == hex ? 3 : 0))
                            .overlay(Circle().strokeBorder(Theme.brand, lineWidth: brand.color == hex ? 1.5 : 0).padding(-3))
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("颜色 \(hex)")
                }
                ColorPicker("自定义颜色", selection: $customColor, supportsOpacity: false).labelsHidden()
            }
        }
        Section("字体") {
            Picker("字体", selection: $brand.font) {
                Text("黑体").tag(CreatorBrand.Font.sans)
                Text("圆体").tag(CreatorBrand.Font.rounded)
                Text("宋体").tag(CreatorBrand.Font.serif)
            }
            .pickerStyle(.segmented)
        }
    }

    @ViewBuilder private var imageSections: some View {
        Section {
            PhotosPicker(selection: $pick, matching: .images) {
                HStack(spacing: 12) {
                    CreatorLogoMark(brand: brand, image: pickedLogo, size: 52)
                    Text(pickedLogo == nil && brand.logo == nil ? "从相册选 logo" : "重新选").foregroundStyle(Theme.brand)
                }
            }
            Toggle("自动去掉白底", isOn: Binding(get: { brand.removeWhite }, set: { brand.removeWhite = $0; reprocess() }))
            Toggle("裁成圆形", isOn: $brand.circleCrop)
            Toggle("加白边", isOn: $brand.whiteBorder)
        } header: {
            Text("上传图片")
        } footer: {
            Text("PNG 透明底效果最好；会自动裁成正方形。")
        }
        .tint(Theme.brand)
    }

    @State private var original: UIImage?

    private func sample(_ shape: CreatorBrand.Shape) -> CreatorBrand {
        var copy = brand
        copy.shape = shape
        copy.opacity = 1
        return copy
    }

    private func shapeName(_ shape: CreatorBrand.Shape) -> String {
        switch shape {
        case .rounded: return "圆角"
        case .circle: return "圆形"
        case .square: return "方形"
        case .textOnly: return "只要字"
        }
    }

    @MainActor private func loadPicked(_ item: PhotosPickerItem) async {
        guard let data = try? await item.loadTransferable(type: Data.self), let image = UIImage(data: data) else {
            error = "这张图读取不了，请换一张。"
            return
        }
        error = nil
        original = CreatorLogoImage.squared(image)
        reprocess()
    }

    private func reprocess() {
        guard let original else { return }
        pickedLogo = brand.removeWhite ? CreatorLogoImage.removingWhite(original) : original
    }
}

// MARK: - 台标图片处理

enum CreatorLogoImage {
    /// 居中裁成正方形，最长边 512。
    static func squared(_ image: UIImage) -> UIImage {
        let side = min(image.size.width, image.size.height)
        let target = CGSize(width: 512, height: 512)
        let scale = target.width / side
        let format = UIGraphicsImageRendererFormat()
        format.scale = 1
        format.opaque = false
        return UIGraphicsImageRenderer(size: target, format: format).image { _ in
            let drawn = CGSize(width: image.size.width * scale, height: image.size.height * scale)
            image.draw(in: CGRect(x: (target.width - drawn.width) / 2, y: (target.height - drawn.height) / 2,
                                  width: drawn.width, height: drawn.height))
        }
    }

    /// 把接近白色的像素变透明（简单去白底）。
    static func removingWhite(_ image: UIImage) -> UIImage {
        guard let cg = image.cgImage else { return image }
        let width = cg.width, height = cg.height
        var pixels = [UInt8](repeating: 0, count: width * height * 4)
        guard let context = CGContext(data: &pixels, width: width, height: height, bitsPerComponent: 8, bytesPerRow: width * 4,
                                      space: CGColorSpaceCreateDeviceRGB(),
                                      bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return image }
        context.draw(cg, in: CGRect(x: 0, y: 0, width: width, height: height))
        for index in stride(from: 0, to: pixels.count, by: 4) where pixels[index] > 238 && pixels[index + 1] > 238 && pixels[index + 2] > 238 {
            pixels[index] = 0; pixels[index + 1] = 0; pixels[index + 2] = 0; pixels[index + 3] = 0
        }
        guard let output = context.makeImage() else { return image }
        return UIImage(cgImage: output)
    }

    /// 上传图片：按「裁圆、加白边」处理后的 PNG。
    @MainActor
    static func prepared(_ image: UIImage, brand: CreatorBrand) -> Data? {
        let renderer = ImageRenderer(content: CreatorLogoMark(brand: CreatorBrand(
            position: brand.position, scale: brand.scale, opacity: 1, source: .image,
            circleCrop: brand.circleCrop, whiteBorder: brand.whiteBorder), image: image, size: 512))
        renderer.scale = 1
        renderer.isOpaque = false
        return renderer.uiImage?.pngData()
    }

    /// 文字台标渲染成 512×512 透明底 PNG，服务器出片时直接叠上去。
    @MainActor
    static func renderText(_ brand: CreatorBrand) -> Data? {
        var plain = brand
        plain.opacity = 1
        let renderer = ImageRenderer(content: CreatorTextLogo(brand: plain, size: 512))
        renderer.scale = 1
        renderer.isOpaque = false
        return renderer.uiImage?.pngData()
    }
}

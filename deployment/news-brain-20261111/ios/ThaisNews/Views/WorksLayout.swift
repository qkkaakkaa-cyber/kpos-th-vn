import SwiftUI

/// 作品页的两种看法：三列封面墙和紧凑列表。
/// 选择记在本机，下次打开保持不变。
enum WorksLayout: String, CaseIterable {
    case grid
    case list

    static let storageKey = "works.layout"
    static let fallback = WorksLayout.list

    var title: String { self == .grid ? "封面" : "列表" }
    var icon: String { self == .grid ? "square.grid.3x3" : "list.bullet" }
}

/// 标题栏右侧的「封面 / 列表」切换。
struct WorksLayoutToggle: View {
    @Binding var layout: WorksLayout

    var body: some View {
        HStack(spacing: 2) {
            ForEach(WorksLayout.allCases, id: \.self) { option in
                let selected = option == layout
                Button {
                    withAnimation(.easeOut(duration: 0.18)) { layout = option }
                } label: {
                    Image(systemName: option.icon)
                        .font(.system(size: 14, weight: .semibold))
                        .foregroundStyle(selected ? Theme.ink : Theme.inkMuted)
                        .frame(width: 36, height: 30)
                        .background(selected ? Theme.surface : .clear, in: RoundedRectangle(cornerRadius: 8))
                        .shadow(color: selected ? .black.opacity(0.08) : .clear, radius: 1, y: 1)
                        .frame(minWidth: 44, minHeight: 44)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel(option.title)
                .accessibilityIdentifier("works-layout-\(option.rawValue)")
                .accessibilityAddTraits(selected ? .isSelected : [])
            }
        }
        .padding(.horizontal, 2)
        .background(Theme.sunken, in: RoundedRectangle(cornerRadius: 10))
    }
}

/// 一天的作品，按选中的看法排。
struct WorksGroupView: View {
    let works: [Work]
    let layout: WorksLayout
    var linksUploader = false
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    var body: some View {
        switch layout {
        case .grid:
            let count = dynamicTypeSize.isAccessibilitySize ? 2 : 3
            LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 6), count: count), spacing: 6) {
                ForEach(works) { WorkGridTile(work: $0) }
            }
        case .list:
            LazyVStack(spacing: 0) {
                ForEach(Array(works.enumerated()), id: \.element.id) { index, work in
                    if index > 0 { Divider().padding(.leading, 72) }
                    WorkListRow(work: work, linksUploader: linksUploader)
                }
            }
            .background(Theme.card, in: RoundedRectangle(cornerRadius: 14))
            .overlay(RoundedRectangle(cornerRadius: 14).strokeBorder(Theme.cardLine).allowsHitTesting(false))
        }
    }
}

/// 封面角上和列表里用的同一个状态标签。
private struct WorkStatusBadge {
    let text: String
    let ink: Color
    let fill: Color

    init(_ work: Work) {
        let green = Color(light: 0x1F8A5F, dark: 0x2FA877)
        let red = Color(light: 0xD23B3B, dark: 0xE0575B)
        let grey = Color.black.opacity(0.55)
        let value: (String, Color, Color)
        if work.isNotAdopted {
            value = ("未采纳", .white, grey)
        } else if work.countedUpload == false {
            value = ("退回", .white, red)
        } else if work.published != nil {
            // 已经发出去的优先显示已发布，检查结果进详情看。
            value = ("已发布", .white, green)
        } else if work.review.state == "look" || work.review.state == "block" {
            value = ("需处理", .white, red)
        } else if work.review.state != "pass" {
            value = ("检查中", .white, grey)
        } else if work.pushed == true {
            value = ("内部推送", .white, Theme.brand)
        } else {
            value = ("待发布", Theme.ink, Theme.card)
        }
        text = value.0
        ink = value.1
        fill = value.2
    }

    func badge(size: CGFloat = 11) -> some View {
        Text(text)
            .font(NewsFonts.system(size: size, weight: .bold))
            .foregroundStyle(ink)
            .padding(.horizontal, 6).padding(.vertical, 2)
            .background(fill, in: RoundedRectangle(cornerRadius: 5))
            .fixedSize()
    }
}

private struct OnsiteWorkTag: View {
    let work: Work

    var body: some View {
        if work.tag == "自动现场" || work.tag == "自动采集" {
            Text(work.tag)
                .font(NewsFonts.system(size: 10, weight: .semibold))
                .foregroundStyle(Theme.brandDeep)
                .padding(.horizontal, 5)
                .padding(.vertical, 2)
                .background(Theme.brandSoft, in: RoundedRectangle(cornerRadius: 5))
                .fixedSize()
        }
    }
}

/// A：三列封面墙的一格。状态左上、评分右上、标题压在底部。
struct WorkGridTile: View {
    let work: Work

    var body: some View {
        let status = WorkStatusBadge(work)
        NavigationLink(value: work) {
            Color.clear
                .aspectRatio(3.0 / 4.0, contentMode: .fit)
                .overlay { cover }
                .overlay {
                    LinearGradient(colors: [.clear, .black.opacity(0.75)], startPoint: .center, endPoint: .bottom)
                }
                .overlay(alignment: .topLeading) {
                    VStack(alignment: .leading, spacing: 3) {
                        status.badge(size: 10)
                        OnsiteWorkTag(work: work)
                    }
                    .padding(5)
                }
                .overlay(alignment: .topTrailing) {
                    if let score = work.grade.score {
                        Text("\(score)")
                            .font(NewsFonts.system(size: 10, weight: .heavy).monospacedDigit())
                            .foregroundStyle(Theme.ink)
                            .padding(.horizontal, 5).padding(.vertical, 2)
                            .background(Theme.card, in: RoundedRectangle(cornerRadius: 5))
                            .padding(5)
                    }
                }
                .overlay(alignment: .bottomLeading) {
                    Text(work.title)
                        .font(NewsFonts.system(size: 11, weight: .bold))
                        .foregroundStyle(.white)
                        .lineLimit(2)
                        .multilineTextAlignment(.leading)
                        .padding(.horizontal, 6).padding(.bottom, 5)
                }
                .saturation(work.isNotAdopted ? 0 : 1)
                .opacity(work.isNotAdopted ? 0.7 : 1)
                .clipShape(RoundedRectangle(cornerRadius: 10))
                .contentShape(RoundedRectangle(cornerRadius: 10))
        }
        .buttonStyle(.plain)
        .accessibilityLabel(work.title)
        .accessibilityIdentifier("works-item-\(work.id)")
        .accessibilityValue([status.text, work.grade.scoreText].compactMap { $0 }.joined(separator: "，"))
        .accessibilityHint("查看作品详情")
    }

    @ViewBuilder private var cover: some View {
        if work.landscape {
            Theme.brandDeep.overlay {
                Color.clear
                    .aspectRatio(16.0 / 9.0, contentMode: .fit)
                    .overlay { AuthImage(path: work.coverPath, maxSide: 400) }
                    .clipped()
            }
        } else {
            AuthImage(path: work.coverPath, maxSide: 400, fillAlignment: .top)
        }
    }
}

/// B：紧凑列表的一行。小封面 + 标题 + 状态和上传人 + 右侧评分。
struct WorkListRow: View {
    let work: Work
    var linksUploader = false

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            workLink
            if linksUploader {
                NavigationLink(value: WorkProfileRoute(workID: work.id)) {
                    Text(work.uploader)
                        .font(NewsFonts.caption.weight(.semibold))
                        .foregroundStyle(Theme.brand)
                        .lineLimit(1)
                        .frame(minHeight: 32, alignment: .leading)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityHint("打开个人主页")
                .accessibilityIdentifier("works-author-\(work.id)")
                .padding(.leading, 72)
                .padding(.trailing, 12)
            }
        }
    }

    private var workLink: some View {
        let status = WorkStatusBadge(work)
        return NavigationLink(value: work) {
            HStack(spacing: 12) {
                AuthImage(path: work.coverPath, maxSide: 200, fillAlignment: .top)
                    .frame(width: 48, height: 64)
                    .clipShape(RoundedRectangle(cornerRadius: 8))
                    .overlay(alignment: .bottomTrailing) {
                        if work.seconds > 0 {
                            Text(work.length)
                                .font(NewsFonts.system(size: 9, weight: .bold).monospacedDigit())
                                .foregroundStyle(.white)
                                .padding(.horizontal, 3)
                                .background(.black.opacity(0.6), in: RoundedRectangle(cornerRadius: 4))
                                .padding(3)
                        }
                    }
                    .saturation(work.isNotAdopted ? 0 : 1)
                VStack(alignment: .leading, spacing: 5) {
                    Text(work.title)
                        .font(NewsFonts.subheadline.weight(.semibold))
                        .foregroundStyle(work.isNotAdopted ? Theme.inkMuted : Theme.ink)
                        .strikethrough(work.isNotAdopted)
                        .lineLimit(1)
                    HStack(spacing: 6) {
                        status.badge()
                        OnsiteWorkTag(work: work)
                        Text(linksUploader ? work.ago : "\(work.uploader) · \(work.ago)")
                            .font(NewsFonts.caption)
                            .foregroundStyle(Theme.inkMuted)
                            .lineLimit(1)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                if let score = work.grade.score {
                    Text("\(score)")
                        .font(NewsFonts.system(size: 17, weight: .heavy).monospacedDigit())
                        .foregroundStyle(score >= 85 ? Color(light: 0x1F8A5F, dark: 0x2FA877) : Theme.ink)
                } else {
                    Text("—").font(NewsFonts.caption).foregroundStyle(Theme.lineStrong)
                }
            }
            .padding(.horizontal, 12)
            .padding(.top, 10)
            .padding(.bottom, linksUploader ? 0 : 10)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("works-item-\(work.id)")
        .accessibilityElement(children: .combine)
        .accessibilityHint("查看作品详情")
    }
}

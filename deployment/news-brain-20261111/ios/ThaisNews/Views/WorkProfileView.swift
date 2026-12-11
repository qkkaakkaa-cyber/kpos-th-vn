import SwiftUI

// 「作品」里的个人主页：这个人今天做了几个、这一周几个、传了哪些。
// 看别人：从他的一条作品点名字进来；看自己：作品页顶部那张卡。完整工号不经过 App。

struct WorkProfileRoute: Hashable {
    /// 从哪条作品点进来的；nil 是看自己的。
    let workID: String?
}

struct WorkProfile: Decodable {
    struct Day: Decodable, Identifiable {
        let day: String
        let label: String          // 周一…周日，最后一个是「今天」
        let count: Int
        var id: String { day }
    }

    struct GradeCount: Decodable, Identifiable {
        let level: String          // 优 / 中 / 一般
        let count: Int
        var id: String { level }
    }

    let uploader: String           // 名字；账号没起名字时是打码工号
    let mine: Bool
    let today: Int
    let week: Int
    let shared: Int
    var scoreAvg: Int? = nil       // 这一周有分数的作品的平均分
    var todayPoints: Int? = nil
    var periodPoints: Int? = nil
    var pointsSince: String? = nil
    let lastMinutesAgo: Int?
    let days: [Day]
    let grades: [GradeCount]
    let keepDays: Int
    let uploadKeepDays: Int
    let works: [Work]
}

struct WorkProfileView: View {
    let route: WorkProfileRoute

    @EnvironmentObject private var session: AppSession
    @State private var profile: WorkProfile?
    @State private var error: String?
    @State private var source = "all"

    private struct DayGroup: Identifiable {
        let day: String
        let works: [Work]
        var id: String { day }
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                if let profile {
                    header(profile)
                    stats(profile)
                    if session.newsroom == .thailand, let points = profile.todayPoints {
                        VStack(alignment: .leading, spacing: 5) {
                            Text("今日净积分 \(points) · 当前 \(profile.periodPoints ?? points) 积分")
                                .font(NewsFonts.subheadline.weight(.bold)).foregroundStyle(Theme.brandDeep)
                            if let start = profile.pointsSince {
                                Text("自 \(start.prefix(10)) 00:00 起计算 · 泰国时间")
                                    .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                            }
                        }
                    }
                    if profile.mine && session.newsroom == .thailand {
                        NavigationLink {
                            WorkPointsView()
                        } label: {
                            Label("我的积分", systemImage: "list.bullet.clipboard")
                        }
                        .buttonStyle(OutlineButtonStyle(height: 44))
                    }
                    week(profile)
                    ChipBar(items: filters(profile), selection: $source)
                    list(profile)
                    Text(session.newsroom == .thailand
                         ? "未采纳计入上传，退回、撤回和过期作品不计。手工上传保留 \(profile.uploadKeepDays) 天，内部推送保留 \(profile.keepDays) 天。"
                         : "手工上传保留 \(profile.uploadKeepDays) 天，内部推送保留 \(profile.keepDays) 天。未采纳和过期作品不计入统计。")
                        .font(NewsFonts.caption2).foregroundStyle(Theme.inkMuted)
                        .frame(maxWidth: .infinity, alignment: .center)
                } else if let error {
                    Text(error).font(NewsFonts.subheadline).foregroundStyle(Theme.cautionInk)
                    Button("重新加载") { Task { await load() } }
                        .buttonStyle(OutlineButtonStyle(height: 44))
                } else {
                    ProgressView().frame(maxWidth: .infinity).padding(.vertical, 40)
                }
            }
            .padding(16)
            .readableWidth()
        }
        .background(Theme.surface)
        .navigationTitle(route.workID == nil ? "我的主页" : "个人主页")
        .navigationBarTitleDisplayMode(.inline)
        .refreshable { await load() }
        .task { await load() }
    }

    private func header(_ profile: WorkProfile) -> some View {
        HStack(spacing: 14) {
            Text(initial(profile.uploader))
                .font(NewsFonts.system(size: 20, weight: .heavy))
                .foregroundStyle(Theme.onBrand)
                .frame(width: 60, height: 60)
                .background(Theme.brand, in: Circle())
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 5) {
                Text(profile.uploader)
                    .font(NewsFonts.system(size: 20, weight: .heavy))
                    .foregroundStyle(Theme.brand)
                    .fixedSize(horizontal: false, vertical: true)
                Text(profile.lastMinutesAgo.map { "最近上传 " + ago($0) } ?? "这一周还没有作品")
                    .font(NewsFonts.caption.weight(.medium))
                    .foregroundStyle(Theme.inkMuted)
            }
            Spacer(minLength: 0)
        }
    }

    private func stats(_ profile: WorkProfile) -> some View {
        HStack(spacing: 8) {
            stat(profile.today, "今天", highlighted: true)
            stat(profile.week, "这一周", highlighted: false)
            stat(profile.shared, "已分享", highlighted: false)
            if let average = profile.scoreAvg { stat(average, "平均分", highlighted: false) }
        }
    }

    private func stat(_ value: Int, _ label: String, highlighted: Bool) -> some View {
        VStack(spacing: 2) {
            Text("\(value)")
                .font(NewsFonts.system(size: 24, weight: .heavy).monospacedDigit())
                .foregroundStyle(highlighted ? Theme.brandDeep : Theme.ink)
            Text(label).font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 12)
        .background(highlighted ? Theme.brandSoft : Theme.sunken, in: RoundedRectangle(cornerRadius: 12))
        .accessibilityElement(children: .combine)
    }

    private func week(_ profile: WorkProfile) -> some View {
        let top = max(profile.days.map(\.count).max() ?? 0, 1)
        return VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("这一周每天上传").font(NewsFonts.subheadline.weight(.bold)).foregroundStyle(Theme.ink)
                Spacer()
                Text("共 \(profile.week) 个").font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
            }
            HStack(alignment: .bottom, spacing: 0) {
                ForEach(profile.days) { day in
                    let today = day.id == profile.days.last?.id
                    VStack(spacing: 4) {
                        Text("\(day.count)")
                            .font(NewsFonts.caption.weight(.bold).monospacedDigit())
                            .foregroundStyle(today ? Theme.brandDeep : Theme.inkMuted)
                        RoundedRectangle(cornerRadius: 5)
                            .fill(today ? Theme.brand : (day.count > 0 ? Theme.brandLine : Theme.line))
                            .frame(width: 22, height: max(3, CGFloat(day.count) / CGFloat(top) * 52))
                        Text(day.label)
                            .font(NewsFonts.caption2.weight(today ? .bold : .medium))
                            .foregroundStyle(today ? Theme.brandDeep : Theme.inkMuted)
                    }
                    .frame(maxWidth: .infinity)
                    .accessibilityElement(children: .ignore)
                    .accessibilityLabel("\(day.label) \(day.count) 个")
                }
            }
            .frame(height: 96, alignment: .bottom)
            if profile.grades.contains(where: { $0.count > 0 }) {
                Divider()
                HStack(spacing: 8) {
                    Text("审核评级").font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                    ForEach(profile.grades) { grade in
                        Tag(text: "\(grade.level) \(grade.count)", kind: gradeKind(grade.level))
                    }
                }
            }
        }
        .padding(14)
        .background(Theme.card, in: RoundedRectangle(cornerRadius: 14))
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(Theme.cardLine))
    }

    private func gradeKind(_ level: String) -> Tag.Kind {
        switch level {
        case "优": return .accent
        case "中": return .brand
        default: return .caution
        }
    }

    private func filters(_ profile: WorkProfile) -> [ChipBar.Item] {
        let counted = profile.works.filter(\.countsInProfile)
        let pushed = counted.filter { $0.pushed == true }.count
        let notAdopted = profile.works.filter(\.isNotAdopted).count
        return [ChipBar.Item(id: "all", name: "全部 \(counted.count)"),
                ChipBar.Item(id: "upload", name: "手工上传 \(counted.count - pushed)"),
                ChipBar.Item(id: "pushed", name: "内部推送 \(pushed)"),
                ChipBar.Item(id: "not_adopted", name: "未采纳 \(notAdopted)")]
    }

    @ViewBuilder
    private func list(_ profile: WorkProfile) -> some View {
        let shown = profile.works.filter { work in
            if source == "all" { return true }
            if source == "not_adopted" { return work.isNotAdopted }
            return (work.countedUpload != nil || !work.isNotAdopted) && (work.pushed == true) == (source == "pushed")
        }
        if shown.isEmpty {
            Text(profile.works.isEmpty ? "这一周还没有作品。" : "没有符合条件的作品。")
                .font(NewsFonts.subheadline).foregroundStyle(Theme.inkMuted)
                .frame(maxWidth: .infinity).padding(.vertical, 32)
        }
        ForEach(groups(shown, days: profile.days)) { group in
            HStack {
                Text(group.day).font(NewsFonts.caption.weight(.bold)).foregroundStyle(Theme.ink)
                Spacer()
                Text(source == "not_adopted" ? "\(group.works.count) 个未采纳"
                     : "\(group.works.filter(\.countsInProfile).count) 个计入")
                    .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
            }
            .padding(.top, 4)
            ForEach(group.works) { work in
                WorkRow(work: work)
                Divider()
            }
        }
    }

    private func groups(_ works: [Work], days: [WorkProfile.Day]) -> [DayGroup] {
        var order: [String] = []
        var byDay: [String: [Work]] = [:]
        for work in works {
            let day = work.day ?? String(work.uploadedAt.prefix(10))
            if byDay[day] == nil { order.append(day) }
            byDay[day, default: []].append(work)
        }
        var labels: [String: String] = [:]
        for day in days { labels[day.day] = day.label }
        return order.map { day in
            DayGroup(day: labels[day].map { "\($0) · \(day)" } ?? day, works: byDay[day] ?? [])
        }
    }

    /// 名字取第一个字；没起名字时接口给的是打码工号，取最后两位数字。
    private func initial(_ name: String) -> String {
        let tail = name.suffix(2)
        if tail.count == 2, tail.allSatisfy(\.isNumber) { return String(tail) }
        return String(name.prefix(1))
    }

    private func ago(_ minutes: Int) -> String {
        if minutes < 1 { return "刚刚" }
        if minutes < 60 { return "\(minutes) 分钟前" }
        if minutes < 1440 { return "\(minutes / 60) 小时前" }
        return "\(minutes / 1440) 天前"
    }

    @MainActor private func load() async {
        let scope = session.accountScope
        let path = route.workID.map { "/works/\($0)/uploader" } ?? "/works/profile"
        do {
            let fresh: WorkProfile = try await session.api.get(path)
            guard !Task.isCancelled, scope == session.accountScope else { return }
            profile = fresh
            error = nil
        } catch is CancellationError {
        } catch {
            guard !Task.isCancelled, scope == session.accountScope else { return }
            self.error = session.message(for: error)
        }
    }
}

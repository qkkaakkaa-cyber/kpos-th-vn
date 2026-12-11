//
//  OperatorViews.swift
//  KPOS · 审核账户（操作员）
//
//  六个页面：作品库、审核、退回、分享发布、发布记录、个人中心。
//  入口是 OperatorRootView。登录后如果账户角色是审核账户，就显示它，代替编辑的首页。
//  需要 iOS 16 以上（NavigationStack、ShareLink）。
//
//  排版约定（三种语言通用，改页面时请保留）：
//  - 不写死高度，只用最小高度；文字一律允许换行。
//  - 行距跟语言走（AppLanguage.lineSpacing），泰语、缅甸语比中文大。
//  - 用系统字体和动态字号，系统自带泰文和缅甸文字体。
//  - 可点的地方最小 44pt。
//

import SwiftUI
import AVKit

// MARK: - 颜色和小组件

private enum Palette {
    static let brand = Color(red: 0.357, green: 0.165, blue: 0.616)
    static let brandSoft = Color(red: 0.922, green: 0.890, blue: 0.965)
    static let ground = Color(red: 0.961, green: 0.953, blue: 0.973)
    static let line = Color(red: 0.890, green: 0.875, blue: 0.918)
    static let muted = Color(red: 0.384, green: 0.361, blue: 0.451)
    static let danger = Color(red: 0.659, green: 0.149, blue: 0.106)
    static let dangerSoft = Color(red: 0.984, green: 0.894, blue: 0.882)
    static let ok = Color(red: 0.043, green: 0.373, blue: 0.329)
    static let okSoft = Color(red: 0.867, green: 0.953, blue: 0.933)
    static let warn = Color(red: 0.478, green: 0.322, blue: 0.0)
    static let warnSoft = Color(red: 1.0, green: 0.941, blue: 0.761)
    static let preview = Color(red: 0.169, green: 0.102, blue: 0.290)
}

private enum Tone { case ok, warn, bad, role
    var colors: (Color, Color) {
        switch self {
        case .ok: return (Palette.ok, Palette.okSoft)
        case .warn: return (Palette.warn, Palette.warnSoft)
        case .bad: return (Palette.danger, Palette.dangerSoft)
        case .role: return (Palette.brand, Palette.brandSoft)
        }
    }
}

@MainActor
private struct Pill: View {
    let text: String
    let tone: Tone
    var body: some View {
        Text(text)
            .font(.caption.weight(.medium))
            .foregroundStyle(tone.colors.0)
            .padding(.horizontal, 10).padding(.vertical, 4)
            .background(tone.colors.1, in: Capsule())
            .fixedSize(horizontal: false, vertical: true)
    }
}

@MainActor
private struct TypeTag: View {
    @EnvironmentObject private var l10n: OperatorL10n
    let work: OperatorWork
    var body: some View {
        if work.labeled {
            Text(work.type.tagText)
                .font(.caption.weight(.bold))
                .foregroundStyle(work.type.tagForeground)
                .padding(.horizontal, 8).padding(.vertical, 3)
                .background(work.type.tagBackground, in: RoundedRectangle(cornerRadius: 4))
        } else {
            Text("\(l10n.typeName(work.type)) · \(l10n.t("noTag"))")
                .font(.caption)
                .foregroundStyle(Palette.muted)
                .padding(.horizontal, 8).padding(.vertical, 3)
                .overlay(RoundedRectangle(cornerRadius: 4).stroke(Palette.line))
        }
    }
}

@MainActor
private struct Card<Content: View>: View {
    @ViewBuilder var content: Content
    var body: some View {
        VStack(alignment: .leading, spacing: 10) { content }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(14)
            .background(Color.white, in: RoundedRectangle(cornerRadius: 14))
            .overlay(RoundedRectangle(cornerRadius: 14).stroke(Palette.line))
    }
}

private struct PrimaryButton: ButtonStyle {
    var color = Palette.brand
    var filled = true
    @Environment(\.isEnabled) private var isEnabled
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.body.weight(.bold))
            .multilineTextAlignment(.center)
            .foregroundStyle(filled ? Color.white : color)
            .frame(maxWidth: .infinity, minHeight: 48)
            .padding(.horizontal, 12).padding(.vertical, 6)
            .background(filled ? color : Color.white, in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).stroke(color, lineWidth: filled ? 0 : 1.5))
            .opacity(isEnabled ? (configuration.isPressed ? 0.8 : 1) : 0.45)
    }
}

/// 勾选行：整行可点，最小高度 48
@MainActor
private struct CheckRow: View {
    let text: String
    let isOn: Bool
    var radio = false
    var trailing: AnyView? = nil
    let action: () -> Void
    var body: some View {
        Button(action: action) {
            HStack(alignment: .center, spacing: 12) {
                Image(systemName: radio ? (isOn ? "largecircle.fill.circle" : "circle") : (isOn ? "checkmark.square.fill" : "square"))
                    .font(.title3)
                    .foregroundStyle(isOn ? Palette.brand : Palette.muted)
                Text(text).multilineTextAlignment(.leading).frame(maxWidth: .infinity, alignment: .leading)
                if let trailing { trailing }
            }
            .frame(minHeight: 48)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(isOn ? .isSelected : [])
    }
}

private func statusTone(_ status: WorkStatus) -> Tone {
    switch status {
    case .pending: return .warn
    case .approved, .published: return .ok
    case .rejected: return .bad
    }
}

private func clock(_ seconds: Int) -> String { String(format: "%02d:%02d", seconds / 60, seconds % 60) }

// MARK: - 入口

@MainActor
struct OperatorRootView: View {
    @StateObject private var l10n: OperatorL10n
    @StateObject private var store: OperatorStore

    /// api 传 App 现有网络层对 OperatorAPI 的实现
    @MainActor
    init(api: OperatorAPI) {
        let l10n = OperatorL10n()
        _l10n = StateObject(wrappedValue: l10n)
        _store = StateObject(wrappedValue: OperatorStore(api: api, l10n: l10n))
    }

    var body: some View {
        TabView {
            NavigationStack { LibraryView() }
                .tabItem { Label(l10n.t("library"), systemImage: "play.rectangle") }
            NavigationStack { RecordsView() }
                .tabItem { Label(l10n.t("records"), systemImage: "paperplane") }
            NavigationStack { MeView() }
                .tabItem { Label(l10n.t("me"), systemImage: "person") }
        }
        .tint(Palette.brand)
        .environmentObject(l10n)
        .environmentObject(store)
        .environment(\.locale, l10n.language.locale)
        .lineSpacing(l10n.language.lineSpacing)
        .overlay(alignment: .bottom) {
            if let toast = store.toast {
                Text(toast)
                    .font(.subheadline)
                    .foregroundStyle(.white)
                    .padding(.horizontal, 16).padding(.vertical, 10)
                    .background(Color.black.opacity(0.85), in: RoundedRectangle(cornerRadius: 10))
                    .padding(.bottom, 72).padding(.horizontal, 20)
                    .transition(.opacity)
                    .accessibilityAddTraits(.isStaticText)
            }
        }
        .animation(.default, value: store.toast)
        .task { await store.start() }
    }
}

// MARK: - 作品库

@MainActor
private struct LibraryView: View {
    @EnvironmentObject private var l10n: OperatorL10n
    @EnvironmentObject private var store: OperatorStore
    @State private var status: WorkStatus = .pending
    @State private var type: WorkType?
    @State private var query = ""

    private var list: [OperatorWork] {
        store.works.filter { w in
            w.status == status && (type == nil || w.type == type)
                && (query.isEmpty || w.title.localizedCaseInsensitiveContains(query) || w.uploader.localizedCaseInsensitiveContains(query))
        }
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                HStack(alignment: .firstTextBaseline) {
                    Text(l10n.t("library")).font(.title.weight(.bold))
                    Spacer()
                    Pill(text: l10n.t("role"), tone: .role)
                }
                Text(l10n.t("libSub")).font(.footnote).foregroundStyle(Palette.muted)

                // 状态栏：放不下时可以左右滑
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 4) {
                        ForEach(WorkStatus.allCases) { s in
                            Button { status = s } label: {
                                Text("\(l10n.t("st.\(s.rawValue)")) \(store.count(s))")
                                    .font(.subheadline.weight(status == s ? .bold : .regular))
                                    .foregroundStyle(status == s ? Palette.brand : Palette.muted)
                                    .padding(.horizontal, 10)
                                    .frame(minHeight: 44)
                                    .overlay(alignment: .bottom) {
                                        Rectangle().fill(status == s ? Palette.brand : .clear).frame(height: 3)
                                    }
                            }
                            .buttonStyle(.plain)
                            .accessibilityAddTraits(status == s ? .isSelected : [])
                        }
                    }
                }

                // 片型筛选
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 8) {
                        chip(l10n.t("all"), selected: type == nil) { type = nil }
                        ForEach(WorkType.allCases) { t in
                            chip(l10n.typeName(t), selected: type == t) { type = t }
                        }
                    }
                }

                if store.isLoading {
                    ProgressView(l10n.t("loading")).frame(maxWidth: .infinity).padding(.top, 40)
                } else if list.isEmpty {
                    Text(l10n.t("empty")).foregroundStyle(Palette.muted).frame(maxWidth: .infinity).padding(.top, 40)
                } else {
                    ForEach(list) { work in
                        NavigationLink(value: work.id) { row(work) }.buttonStyle(.plain)
                    }
                }
            }
            .padding(20)
        }
        .background(Palette.ground)
        .searchable(text: $query, prompt: l10n.t("searchPh"))
        .refreshable { await store.reload() }
        .navigationBarTitleDisplayMode(.inline)
        .navigationDestination(for: String.self) { ReviewView(workID: $0) }
    }

    private func chip(_ text: String, selected: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(text)
                .font(.subheadline)
                .foregroundStyle(selected ? Color.white : Color.primary)
                .padding(.horizontal, 14)
                .frame(minHeight: 44)
                .background(selected ? Color.black.opacity(0.88) : Color.white, in: Capsule())
                .overlay(Capsule().stroke(Palette.line))
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(selected ? .isSelected : [])
    }

    private func row(_ work: OperatorWork) -> some View {
        Card {
            HStack(alignment: .top, spacing: 12) {
                RoundedRectangle(cornerRadius: 8).fill(Palette.preview)
                    .frame(width: 72, height: 96)
                    .overlay(Image(systemName: "play.fill").foregroundStyle(.white))
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 6) {
                    TypeTag(work: work)
                    Text(work.title).font(.body.weight(.medium)).multilineTextAlignment(.leading)
                    Text("\(work.uploader) · \(l10n.time(work.uploadedAt)) · \(clock(work.seconds))")
                        .font(.caption).foregroundStyle(Palette.muted)
                }
            }
        }
    }
}

// MARK: - 审核 / 详情

@MainActor
private struct ReviewView: View {
    @EnvironmentObject private var l10n: OperatorL10n
    @EnvironmentObject private var store: OperatorStore
    let workID: String
    @State private var checks: [Bool] = []
    @State private var player: AVPlayer?
    @State private var showReject = false
    @State private var showPublish = false

    var body: some View {
        if let work = store.work(workID) {
            content(work)
        } else {
            Text(l10n.t("empty")).foregroundStyle(Palette.muted)
        }
    }

    @ViewBuilder
    private func content(_ work: OperatorWork) -> some View {
        let items = l10n.checks(work.type)
        let pending = work.status == .pending
        let allChecked = checks.count == items.count && checks.allSatisfy { $0 }

        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                // 成片预览
                ZStack {
                    Palette.preview
                    if let player { VideoPlayer(player: player) }
                    else { Text("\(l10n.t("preview")) \(clock(work.seconds))").font(.footnote).foregroundStyle(.white.opacity(0.8)) }
                }
                .aspectRatio(9 / 16, contentMode: .fit)
                .frame(maxWidth: 240)
                .clipShape(RoundedRectangle(cornerRadius: 10))
                .frame(maxWidth: .infinity)
                .padding(.vertical, 16)
                .background(Color.black.opacity(0.9))
                .accessibilityLabel(l10n.t("preview"))

                VStack(alignment: .leading, spacing: 14) {
                    TypeTag(work: work)
                    Text(work.title).font(.title3.weight(.bold))

                    Grid(alignment: .leading, horizontalSpacing: 16, verticalSpacing: 10) {
                        GridRow { fact("uploader", work.uploader); fact("uploadedAt", l10n.time(work.uploadedAt)) }
                        GridRow { fact("type", l10n.typeName(work.type)); fact("duration", l10n.t("sec", ["n": String(work.seconds)])) }
                    }

                    if !work.type.secondsRange.contains(work.seconds) {
                        errorBanner(l10n.t("durBad", ["n": String(work.seconds), "type": l10n.typeName(work.type),
                                                "min": String(work.type.secondsRange.lowerBound), "max": String(work.type.secondsRange.upperBound)]))
                    }

                    if pending {
                        Card {
                            Text(l10n.t("checklist", ["type": l10n.typeName(work.type)])).font(.subheadline.weight(.bold))
                            ForEach(Array(items.enumerated()), id: \.offset) { i, text in
                                if i > 0 { Divider() }
                                CheckRow(text: text, isOn: checks.indices.contains(i) && checks[i]) {
                                    if checks.count != items.count { checks = Array(repeating: false, count: items.count) }
                                    checks[i].toggle()
                                }
                            }
                        }
                        Text(l10n.t("reviewNote")).font(.footnote).foregroundStyle(Palette.muted)
                    }

                    if work.status == .rejected {
                        Card {
                            Text(l10n.t("rejectedWhy")).font(.subheadline.weight(.bold))
                            let all = l10n.list("rejectReasons")
                            let picked = work.rejectReasons.compactMap { all.indices.contains($0) ? all[$0] : nil }
                            Text(picked.isEmpty ? l10n.t("notPicked") : picked.joined(separator: l10n.t("sep")))
                            if !work.rejectNote.isEmpty { Text(work.rejectNote).font(.footnote).foregroundStyle(Palette.muted) }
                        }
                    }

                    if let error = store.errorText { errorBanner(error) }
                }
                .padding(.horizontal, 20)
            }
            .padding(.bottom, 20)
        }
        .background(Palette.ground)
        .navigationTitle(l10n.t(pending ? "review" : "detail"))
        .navigationBarTitleDisplayMode(.inline)
        .toolbar { ToolbarItem(placement: .navigationBarTrailing) { Pill(text: l10n.t("st.\(work.status.rawValue)"), tone: statusTone(work.status)) } }
        .safeAreaInset(edge: .bottom) {
            if pending {
                // 两个按钮放不下时自动上下排
                ViewThatFits {
                    HStack(spacing: 12) { rejectButton; approveButton(work, allChecked) }
                    VStack(spacing: 10) { approveButton(work, allChecked); rejectButton }
                }
                .padding(.horizontal, 20).padding(.vertical, 12).background(.bar)
            } else if work.status != .rejected {
                Button(l10n.t("btnShare")) { showPublish = true }
                    .buttonStyle(PrimaryButton())
                    .padding(.horizontal, 20).padding(.vertical, 12).background(.bar)
            }
        }
        .sheet(isPresented: $showReject) { NavigationStack { RejectView(work: work) } }
        .navigationDestination(isPresented: $showPublish) { PublishView(workID: work.id) }
        .task(id: work.id) {
            store.errorText = nil
            if let url = try? await store.api.videoURL(workID: work.id) { player = AVPlayer(url: url) }
        }
    }

    private var rejectButton: some View {
        Button(l10n.t("btnReject")) { showReject = true }
            .buttonStyle(PrimaryButton(color: Palette.danger, filled: false))
    }

    private func approveButton(_ work: OperatorWork, _ enabled: Bool) -> some View {
        Button(l10n.t("btnApprove")) {
            Task { if await store.approve(work.id, checks: checks) { showPublish = true } }
        }
        .buttonStyle(PrimaryButton())
        .disabled(!enabled)
    }

    private func fact(_ key: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(l10n.t(key)).font(.caption).foregroundStyle(Palette.muted)
            Text(value).font(.subheadline.weight(.medium))
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

@MainActor
private func errorBanner(_ text: String) -> some View {
    Text(text)
        .font(.footnote)
        .foregroundStyle(Palette.danger)
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(12)
        .background(Palette.dangerSoft, in: RoundedRectangle(cornerRadius: 10))
}

// MARK: - 退回

@MainActor
private struct RejectView: View {
    @EnvironmentObject private var l10n: OperatorL10n
    @EnvironmentObject private var store: OperatorStore
    @Environment(\.dismiss) private var dismiss
    let work: OperatorWork
    @State private var reasons: Set<Int> = []
    @State private var note = ""

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                Text(l10n.t("rejectIntro", ["u": work.uploader, "title": work.title]))
                    .font(.subheadline).foregroundStyle(Palette.muted)
                Card {
                    Text(l10n.t("whatWrong")).font(.subheadline.weight(.bold))
                    ForEach(Array(l10n.list("rejectReasons").enumerated()), id: \.offset) { i, text in
                        if i > 0 { Divider() }
                        CheckRow(text: text, isOn: reasons.contains(i)) {
                            if reasons.contains(i) { reasons.remove(i) } else { reasons.insert(i) }
                        }
                    }
                }
                Text(l10n.t("noteLabel")).font(.subheadline.weight(.bold))
                TextField(l10n.t("notePh"), text: $note, axis: .vertical)
                    .lineLimit(4...8)
                    .padding(12)
                    .background(Color.white, in: RoundedRectangle(cornerRadius: 10))
                    .overlay(RoundedRectangle(cornerRadius: 10).stroke(Palette.line))
                if let error = store.errorText { errorBanner(error) }
            }
            .padding(20)
        }
        .background(Palette.ground)
        .navigationTitle(l10n.t("rejectTitle"))
        .navigationBarTitleDisplayMode(.inline)
        .toolbar { ToolbarItem(placement: .cancellationAction) { Button(l10n.t("cancel")) { dismiss() } } }
        .safeAreaInset(edge: .bottom) {
            Button(l10n.t("confirmReject")) {
                Task { if await store.reject(work.id, reasons: reasons.sorted(), note: note) { dismiss() } }
            }
            .buttonStyle(PrimaryButton(color: Palette.danger))
            .padding(.horizontal, 20).padding(.vertical, 12).background(.bar)
        }
        .environment(\.locale, l10n.language.locale)
        .lineSpacing(l10n.language.lineSpacing)
        .onAppear { store.errorText = nil }
    }
}

// MARK: - 分享发布

@MainActor
private struct PublishView: View {
    @EnvironmentObject private var l10n: OperatorL10n
    @EnvironmentObject private var store: OperatorStore
    @Environment(\.dismiss) private var dismiss
    let workID: String
    @State private var picks: Set<String> = []
    @State private var caption = ""
    @State private var scheduled = false
    @State private var scheduleAt = Date().addingTimeInterval(3600)
    @State private var videoURL: URL?

    var body: some View {
        if let work = store.work(workID) { content(work) }
    }

    @ViewBuilder
    private func content(_ work: OperatorWork) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                Card {
                    HStack { TypeTag(work: work); Pill(text: l10n.t("st.approved"), tone: .ok) }
                    Text(work.title).font(.body.weight(.medium))
                    Text("\(l10n.t("uploadedBy", ["u": work.uploader])) · \(clock(work.seconds))").font(.caption).foregroundStyle(Palette.muted)
                }

                Card {
                    Text(l10n.t("publishTo")).font(.subheadline.weight(.bold))
                    ForEach(Array(store.platforms.enumerated()), id: \.element.id) { i, p in
                        let tooLong = p.maxSeconds.map { work.seconds > $0 } ?? false
                        if i > 0 { Divider() }
                        VStack(alignment: .leading, spacing: 2) {
                            CheckRow(text: l10n.platformName(p.id), isOn: picks.contains(p.id),
                                     trailing: AnyView(Pill(text: l10n.t(p.mode == .auto ? "auto" : "manual"), tone: p.mode == .auto ? .ok : .warn))) {
                                if picks.contains(p.id) { picks.remove(p.id) } else { picks.insert(p.id) }
                            }
                            .disabled(tooLong)
                            .opacity(tooLong ? 0.5 : 1)
                            if tooLong, let max = p.maxSeconds {
                                Text(l10n.t("tooLongFor", ["n": String(max)])).font(.caption).foregroundStyle(Palette.muted).padding(.leading, 36)
                            }
                        }
                    }
                }
                Text(l10n.t("modeNote")).font(.footnote).foregroundStyle(Palette.muted)

                Text(l10n.t("caption")).font(.subheadline.weight(.bold))
                TextField("", text: $caption, axis: .vertical)
                    .lineLimit(3...8)
                    .padding(12)
                    .background(Color.white, in: RoundedRectangle(cornerRadius: 10))
                    .overlay(RoundedRectangle(cornerRadius: 10).stroke(Palette.line))
                    .accessibilityLabel(l10n.t("caption"))

                Card {
                    Text(l10n.t("when")).font(.subheadline.weight(.bold))
                    CheckRow(text: l10n.t("now"), isOn: !scheduled, radio: true) { scheduled = false }
                    Divider()
                    CheckRow(text: l10n.t("later"), isOn: scheduled, radio: true) { scheduled = true }
                    if scheduled {
                        DatePicker(l10n.t("timeAria"), selection: $scheduleAt, in: Date()...)
                    }
                }

                // 只分享，不发布
                ViewThatFits {
                    HStack(spacing: 12) { copyButton; downloadButton }
                    VStack(spacing: 10) { copyButton; downloadButton }
                }

                if let error = store.errorText { errorBanner(error) }
            }
            .padding(20)
        }
        .background(Palette.ground)
        .navigationTitle(l10n.t("publishTitle"))
        .navigationBarTitleDisplayMode(.inline)
        .safeAreaInset(edge: .bottom) {
            Button(picks.isEmpty ? l10n.t("pickPlatform") : l10n.t("publishN", ["n": String(picks.count)])) {
                Task {
                    // 按配置里的平台顺序提交
                    let ordered = store.platforms.map(\.id).filter { picks.contains($0) }
                    if await store.publish(work.id, platforms: ordered, caption: caption, scheduleAt: scheduled ? scheduleAt : nil) { dismiss() }
                }
            }
            .buttonStyle(PrimaryButton())
            .disabled(picks.isEmpty)
            .padding(.horizontal, 20).padding(.vertical, 12).background(.bar)
        }
        .task(id: work.id) {
            store.errorText = nil
            if caption.isEmpty { caption = work.caption.isEmpty ? work.title : work.caption }
            videoURL = try? await store.api.videoURL(workID: work.id)
        }
    }

    private var copyButton: some View {
        Button(l10n.t("copyCaption")) {
            UIPasteboard.general.string = caption
            store.show(l10n.t("toast.copied"))
        }
        .buttonStyle(PrimaryButton(filled: false))
    }

    @ViewBuilder
    private var downloadButton: some View {
        if let videoURL {
            // 系统分享面板里可以存到相册或文件
            ShareLink(item: videoURL) { Text(l10n.t("download")) }.buttonStyle(PrimaryButton(filled: false))
        } else {
            Button(l10n.t("download")) {}.buttonStyle(PrimaryButton(filled: false)).disabled(true)
        }
    }
}

// MARK: - 发布记录

@MainActor
private struct RecordsView: View {
    @EnvironmentObject private var l10n: OperatorL10n
    @EnvironmentObject private var store: OperatorStore
    @State private var links: [String: String] = [:]

    private var list: [OperatorWork] { store.works.filter { !$0.publishes.isEmpty } }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                Text(l10n.t("records")).font(.title.weight(.bold))
                Text(l10n.t("recSub")).font(.footnote).foregroundStyle(Palette.muted)
                if list.isEmpty {
                    Text(l10n.t("noRecords")).foregroundStyle(Palette.muted).frame(maxWidth: .infinity).padding(.top, 40)
                }
                ForEach(list) { work in
                    Card {
                        TypeTag(work: work)
                        Text(work.title).font(.body.weight(.medium))
                        ForEach(work.publishes) { record in
                            Divider()
                            row(work, record)
                        }
                    }
                }
                if let error = store.errorText { errorBanner(error) }
            }
            .padding(20)
        }
        .background(Palette.ground)
        .refreshable { await store.reload() }
        .navigationBarTitleDisplayMode(.inline)
    }

    private func stateText(_ r: PublishRecord) -> (String, Tone) {
        let t = l10n.time(r.at)
        switch r.state {
        case .queued: return (l10n.t("ps.queued"), .warn)
        case .scheduled: return (l10n.t("ps.scheduled", ["t": t]), .warn)
        case .done: return (l10n.t("ps.done", ["t": t]), .ok)
        case .failed: return (l10n.t("ps.failed"), .bad)
        case .manual: return (l10n.t("ps.manual"), .warn)
        }
    }

    @ViewBuilder
    private func row(_ work: OperatorWork, _ record: PublishRecord) -> some View {
        let state = stateText(record)
        let name = l10n.platformName(record.platform)
        // 平台名和状态放不下时上下排
        ViewThatFits {
            HStack { Text(name); Spacer(); Pill(text: state.0, tone: state.1) }
            VStack(alignment: .leading, spacing: 6) { Text(name); Pill(text: state.0, tone: state.1) }
        }
        if !record.link.isEmpty, let url = URL(string: record.link) {
            Link(record.link, destination: url).font(.caption).lineLimit(2)
        }
        switch record.state {
        case .scheduled:
            Button(l10n.t("cancelSchedule")) { Task { await store.cancel(work.id, record.id) } }
                .buttonStyle(PrimaryButton(color: Palette.muted, filled: false))
        case .failed:
            Button(l10n.t("retry")) { Task { await store.retry(work.id, record.id) } }
                .buttonStyle(PrimaryButton())
        case .manual:
            TextField(l10n.t("linkPh"), text: Binding(get: { links[record.id] ?? "" }, set: { links[record.id] = $0 }))
                .keyboardType(.URL).textInputAutocapitalization(.never).autocorrectionDisabled()
                .padding(12).frame(minHeight: 48)
                .background(Color.white, in: RoundedRectangle(cornerRadius: 10))
                .overlay(RoundedRectangle(cornerRadius: 10).stroke(Palette.line))
                .accessibilityLabel(l10n.t("linkAria", ["p": name]))
            Button(l10n.t("markDone")) { Task { await store.markDone(work.id, record.id, link: links[record.id] ?? "") } }
                .buttonStyle(PrimaryButton())
        case .queued, .done:
            EmptyView()
        }
    }
}

// MARK: - 个人中心

@MainActor
private struct MeView: View {
    @EnvironmentObject private var l10n: OperatorL10n
    @EnvironmentObject private var store: OperatorStore

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                Text(l10n.t("meTitle")).font(.title.weight(.bold))
                Card {
                    HStack { Text(store.profile.name).font(.body.weight(.medium)); Spacer(); Pill(text: l10n.t("role"), tone: .role) }
                }
                Card {
                    Text(l10n.t("language")).font(.subheadline.weight(.bold))
                    ForEach(Array(AppLanguage.allCases.enumerated()), id: \.element.id) { i, language in
                        if i > 0 { Divider() }
                        // 语言名用它自己的文字和区域显示，不随当前界面语言变
                        CheckRow(text: language.nativeName, isOn: l10n.language == language, radio: true) {
                            Task { await store.setLanguage(language) }
                        }
                        .font(.title3.weight(.medium))
                        .environment(\.locale, language.locale)
                    }
                }
                Text(l10n.t("langNote")).font(.footnote).foregroundStyle(Palette.muted)
                Card {
                    Text(l10n.t("perms")).font(.subheadline.weight(.bold))
                    group("canLabel", l10n.list("can"), "checkmark.circle.fill", Palette.ok)
                    group("cannotLabel", l10n.list("cannot"), "xmark.circle.fill", Palette.danger)
                }
                if let error = store.errorText { errorBanner(error) }
            }
            .padding(20)
        }
        .background(Palette.ground)
        .navigationBarTitleDisplayMode(.inline)
    }

    @ViewBuilder
    private func group(_ labelKey: String, _ items: [String], _ icon: String, _ color: Color) -> some View {
        Text(l10n.t(labelKey)).font(.caption).foregroundStyle(Palette.muted)
        ForEach(items, id: \.self) { item in
            Label { Text(item) } icon: { Image(systemName: icon).foregroundStyle(color) }
        }
    }
}

// MARK: - 预览

#if DEBUG
#Preview("审核账户") {
    OperatorRootView(api: MockOperatorAPI())
}
#endif

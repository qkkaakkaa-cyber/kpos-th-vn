import SwiftUI

/// Every generation: in progress, finished, failed or stopped, grouped by day.
struct JobsView: View {
    /// Set on wide screens: rows select a job for the detail column instead of pushing it.
    var selection: Binding<String?>?

    @EnvironmentObject private var session: AppSession
    @EnvironmentObject private var tuwen: TuwenRecords
    @EnvironmentObject private var downloads: DownloadRecords
    @EnvironmentObject private var oneClick: OneClickRecords
    var isActive: Bool
    private var jobs: [Job] {
        let jobs = session.cachedJobs
        let replaced = Set(jobs.compactMap(\.replacesJobId).filter { !$0.isEmpty })
        return jobs.filter { job in
            !replaced.contains(job.id) && !(job.isAwaitingUpload &&
                session.uploadProgress.map { $0.submissionID.lowercased() == job.uploadSubmissionId?.lowercased() } == true)
        }
    }
    private var loaded: Bool { session.historyLoaded || !jobs.isEmpty }
    private var error: String? { session.historyError }
    @State private var filter: RecordKind = .all
    @State private var dateRange: RecordDateRange = .all
    @State private var status: RecordStatus = .all

    init(selection: Binding<String?>? = nil, isActive: Bool = true) {
        self.selection = selection
        self.isActive = isActive
    }

    private var allItems: [Item] {
        let jobsByID = Dictionary(session.cachedJobs.map { ($0.id, $0) },
                                  uniquingKeysWith: { current, _ in current })
        let replacements = Dictionary(jobsByID.values.compactMap { job in
            job.replacesJobId.flatMap { $0.isEmpty ? nil : ($0, job) }
        }, uniquingKeysWith: { a, b in a.createdAt >= b.createdAt ? a : b })
        let links = oneClick.records.map { record in
            var job = record.renderJobID.flatMap { jobsByID[$0] }
            var seen = Set<String>()
            while let current = job, seen.insert(current.id).inserted,
                  let replacement = replacements[current.id] { job = replacement }
            return (record, job)
        }
        let linked = Set(links.compactMap { $0.1?.id })
        let clips = links.map { Item.oneClick($0.0, $0.1) }
        return jobs.filter { !linked.contains($0.id) }.map(Item.video)
            + tuwen.records.map(Item.article) + downloads.records.map(Item.download)
            + session.editorRecords.map(Item.editor) + clips
    }

    private var filtered: [Item] {
        let calendar = Format.bangkok
        let today = calendar.startOfDay(for: .now)
        let start = dateRange.days.flatMap { calendar.date(byAdding: .day, value: 1 - $0, to: today) }
        let end = calendar.date(byAdding: .day, value: 1, to: today)
        return allItems.filter { item in
            guard filter == .all || item.kind == filter else { return false }
            guard status == .all || item.status == status else { return false }
            guard let start, let end else { return true }
            guard let date = item.date else { return false }
            return date >= start && date < end
        }
    }

    private var visibleUpload: UploadProgress? {
        filter == .all || filter == .upload ? pendingUpload : nil
    }

    private var pendingUpload: UploadProgress? {
        guard let item = session.uploadProgress, !jobs.contains(where: {
            $0.uploadSubmissionId?.lowercased() == item.submissionID.lowercased() && !$0.isAwaitingUpload
        }) else { return nil }
        return item
    }

    private enum Item: Identifiable {
        case video(Job), article(TuwenRecord), download(DownloadRecord), editor(EditorRecord)
        case oneClick(OneClickRecord, Job?)

        var id: String {
            switch self {
            case .video(let job): "video-" + job.id
            case .article(let record): "tuwen-" + record.id.uuidString
            case .download(let record): "download-" + record.id
            case .editor(let record): "editor-" + record.id
            case .oneClick(let record, _): "oneclick-" + record.id
            }
        }

        var date: Date? {
            switch self {
            case .video(let job): Format.parse(job.createdAt)
            case .article(let record): record.createdAt
            case .download(let record): record.createdAt
            case .editor(let record): record.createdAt
            case .oneClick(let record, _): record.createdAt
            }
        }

        /// 员工最关心的是「做好没有」。本机记录（图文、下载、工具）没有后台状态，一律算已完成。
        var status: RecordStatus {
            switch self {
            case .video(let job): return Self.status(of: job)
            case .oneClick(_, let job): return job.map(Self.status(of:)) ?? .done
            case .article, .download, .editor: return .done
            }
        }

        private static func status(of job: Job) -> RecordStatus {
            job.isProcessing ? .running : (job.isComplete ? .done : .failed)
        }

        var kind: RecordKind {
            switch self {
            case .video(let job): job.uploaded ? .upload : (job.isDeep ? .deep : .quick)
            case .article(let record): record.tool == .share ? .article : .discover
            case .download: .download
            case .editor(let record): RecordKind(rawValue: record.tool.rawValue) ?? .all
            case .oneClick: .oneClick
            }
        }
    }

    private struct DayGroup: Identifiable {
        let id: String
        var items: [Item]
    }

    private var groups: [DayGroup] {
        let items = filtered
            .sorted { ($0.date ?? .distantPast) > ($1.date ?? .distantPast) }
        var result: [DayGroup] = []
        for item in items {
            let title = dayTitle(item.date)
            if let last = result.indices.last, result[last].id == title {
                result[last].items.append(item)
            } else {
                result.append(DayGroup(id: title, items: [item]))
            }
        }
        return result
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                HStack(alignment: .firstTextBaseline) {
                    Text("记录")
                        .font(NewsFonts.system(size: 30, weight: .bold))
                        .foregroundStyle(Theme.ink)
                    Spacer()
                    Menu {
                        Picker("记录日期", selection: $dateRange) {
                            ForEach(RecordDateRange.allCases, id: \.self) { range in
                                Text(range.rawValue).tag(range)
                            }
                        }
                    } label: {
                        Label(dateRange.rawValue, systemImage: "calendar")
                            .font(NewsFonts.subheadline.weight(.semibold))
                            .foregroundStyle(Theme.brand)
                            .frame(minHeight: 44)
                    }
                }
                // 主筛选是状态；片型收成一行可横滑的小标签。
                Picker("记录状态", selection: $status) {
                    ForEach(RecordStatus.allCases, id: \.self) { option in
                        Text(option.rawValue).tag(option)
                    }
                }
                .pickerStyle(.segmented)
                ScrollView(.horizontal) {
                HStack(spacing: 8) {
                    ForEach(RecordKind.allCases) { kind in
                        Button { filter = kind } label: {
                            let total = allItems.count + (pendingUpload == nil ? 0 : 1)
                            RecordPill(kind: kind, label: kind == .all ? "全部 \(total)" : nil,
                                       selected: filter == kind, large: true)
                        }
                        .buttonStyle(.plain)
                        .accessibilityIdentifier("record-filter-" + kind.rawValue)
                        .accessibilityAddTraits(filter == kind ? .isSelected : [])
                    }
                }
                }
                .scrollIndicators(.hidden)
                if let visibleUpload { RecordUploadCard(item: visibleUpload) }
                if let error {
                    HStack(spacing: 10) {
                        if session.newsroom == .thailand && !session.cachedJobs.isEmpty {
                            Label("刷新失败，正在显示上次的记录", systemImage: "clock.arrow.circlepath")
                                .foregroundStyle(Theme.inkMuted)
                        } else {
                            Label(error, systemImage: "exclamationmark.triangle")
                                .foregroundStyle(Theme.cautionInk)
                        }
                        if session.newsroom == .thailand {
                            Spacer(minLength: 0)
                            Button("重试") { Task { await session.refreshHistory() } }
                                .buttonStyle(.plain)
                                .foregroundStyle(Theme.brand)
                        }
                    }
                    .font(NewsFonts.subheadline)
                }
                if !loaded && allItems.isEmpty && visibleUpload == nil {
                    HStack { Spacer(); ProgressView(); Spacer() }.padding(.top, 60)
                } else if filtered.isEmpty && visibleUpload == nil && error == nil {
                    ContentUnavailableView(allItems.isEmpty ? "还没有记录" : "当前筛选没有记录", systemImage: "tray",
                                           description: Text("视频、图文、一键剪辑和下载素材都会出现在这里。"))
                        .padding(.top, 40)
                }
                ForEach(groups) { group in
                    let items = group.items
                    Text(group.id)
                        .font(NewsFonts.caption.weight(.medium))
                        .foregroundStyle(Theme.inkMuted)
                        .padding(.top, 4)
                    VStack(spacing: 0) {
                        ForEach(Array(items.enumerated()), id: \.element.id) { index, item in
                            switch item {
                            case .article(let record):
                                NavigationLink(value: TuwenRecordRoute(id: record.id)) {
                                    RecordLine(kind: item.kind, date: record.createdAt, title: record.draft?.title ?? record.title,
                                               status: record.label, failed: record.state == .failed, done: record.state == .done)
                                }
                                    .buttonStyle(.plain)
                            case .download(let record):
                                NavigationLink(value: DownloadRecordRoute(id: record.id)) {
                                    RecordLine(kind: .download, date: record.createdAt, title: record.title,
                                               status: record.job.complete ? "已完成" : record.status,
                                               failed: !record.job.pending && !record.job.complete, done: record.job.complete)
                                }
                                .buttonStyle(.plain)
                            case .oneClick(let record, let job):
                                NavigationLink(value: OneClickRecordRoute(id: record.id)) {
                                    if let job {
                                        JobRow(job: job, kindOverride: .oneClick, dateOverride: record.createdAt)
                                    } else {
                                        RecordLine(kind: .oneClick, date: record.createdAt, title: record.title,
                                                   status: record.renderJobID == nil ? record.job.status : "已提交出片",
                                                   failed: record.job.failed, done: record.job.result != nil,
                                                   progress: record.job.pending ? record.job.progress : nil)
                                    }
                                }.buttonStyle(.plain)
                            case .editor(let record):
                                NavigationLink(value: EditorRecordRoute(id: record.id)) {
                                    RecordLine(kind: item.kind, date: record.createdAt, title: record.title,
                                               status: record.status, failed: record.error != nil,
                                               done: record.isComplete)
                                }.buttonStyle(.plain)
                            case .video(let job):
                                if let selection {
                                    Button { selection.wrappedValue = job.id } label: {
                                        JobRow(job: job)
                                            .background(selection.wrappedValue == job.id ? Theme.brandSoft : Color.clear)
                                    }
                                    .buttonStyle(.plain)
                                } else {
                                    NavigationLink(value: job) { JobRow(job: job) }
                                        .buttonStyle(.plain)
                                }
                            }
                            if index < items.count - 1 {
                                Rectangle().fill(Theme.line).frame(height: 1).padding(.leading, 76)
                            }
                        }
                    }
                    .background(Theme.surface)

                }
            }
            .padding(.horizontal, 20)
            .padding(.top, 8)
            .padding(.bottom, 24)
            .readableWidth()
        }
        .background(Theme.surface)
        .toolbar(selection == nil ? .hidden : .visible, for: .navigationBar)
        .navigationDestination(for: Job.self) { job in
            JobDetailView(jobID: job.id, initial: job)
        }
        .navigationDestination(for: TuwenRecordRoute.self) { route in TuwenRecordDetail(id: route.id) }
        .navigationDestination(for: EditorRecordRoute.self) { route in
            if let record = session.editorRecords.first(where: { $0.id == route.id }) {
                if let search = record.materialSearch {
                    BrainDiscoverView(backTitle: "记录", savedSearch: search, savedError: record.error)
                } else if let sourceDraft = record.sourceDraft {
                    SourceDraftView(topic: record.title, sourceIDs: [], automatic: true, savedDraft: sourceDraft)
                } else {
                    EditorToolsView(tool: record.tool, backTitle: "记录", recordID: route.id)
                }
            }
        }
        .navigationDestination(for: DownloadRecordRoute.self) { route in
            DownloadToolView(recordID: route.id).toolbar(.visible, for: .navigationBar)
        }
        .navigationDestination(for: OneClickRecordRoute.self) { route in
            if let jobID = oneClick.record(route.id)?.renderJobID {
                JobDetailView(jobID: jobID, initial: jobs.first { $0.id == jobID })
            } else {
                OneClickView(backTitle: "记录", recordID: route.id).toolbar(.visible, for: .navigationBar)
            }
        }
        .refreshable { await session.refreshHistory() }
    }

    private func dayTitle(_ value: Date?) -> String {
        guard let date = value else { return "更早" }
        let calendar = Format.bangkok
        if calendar.isDateInToday(date) { return "今天" }
        if calendar.isDateInYesterday(date) { return "昨天" }
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "zh_CN")
        formatter.timeZone = calendar.timeZone
        formatter.dateFormat = "M月d日 EEEE"
        return formatter.string(from: date)
    }


}

private enum RecordStatus: String, CaseIterable {
    case all = "全部"
    case running = "进行中"
    case done = "已完成"
    case failed = "没做成"
}

private enum RecordDateRange: String, CaseIterable {
    case all = "全部日期"
    case today = "今天"
    case threeDays = "近 3 天"
    case sevenDays = "近 7 天"

    var days: Int? {
        switch self {
        case .all: nil
        case .today: 1
        case .threeDays: 3
        case .sevenDays: 7
        }
    }
}

enum RecordKind: String, CaseIterable, Identifiable {
    case all, quick, deep, upload, download, script, restyle, discover, article, oneClick
    var id: Self { self }

    var title: String {
        switch self {
        case .all: "全部"
        case .quick: CreatorWording.kind("快讯")
        case .deep: CreatorWording.kind("深度")
        case .upload: HomeTool.manual.title
        case .download: "下载"
        case .script: "口播"
        case .restyle: "改写"
        case .discover: "找素材"
        case .article: "图文"
        case .oneClick: "一键剪辑"
        }
    }

    var foreground: Color {
        switch self {
        case .all: Theme.ink
        case .quick, .article, .oneClick: Theme.brandDeep
        case .deep: Theme.onBrand
        case .upload: Theme.accentInk
        case .download: Color(light: 0x285384, dark: 0xAED4FA)
        case .script: Theme.cautionInk
        case .restyle: Color(light: 0x9A365C, dark: 0xF5A2BE)
        case .discover: Color(light: 0x596925, dark: 0xC6D990)
        }
    }

    var background: Color {
        switch self {
        case .all: Theme.sunken
        case .quick, .article, .oneClick: Theme.brandSoft
        case .deep: Theme.brand
        case .upload: Theme.accentSoft
        case .download: Color(light: 0xDFEBF8, dark: 0x1E344B)
        case .script: Theme.cautionSoft
        case .restyle: Color(light: 0xF9E6EE, dark: 0x402532)
        case .discover: Color(light: 0xEEF2D9, dark: 0x303720)
        }
    }
}

private struct RecordPill: View {
    let kind: RecordKind
    var label: String? = nil
    var selected = false
    var large = false

    var body: some View {
        Text(label ?? kind.title)
            .font((large ? NewsFonts.footnote : NewsFonts.caption).weight(.bold))
            .foregroundStyle(selected ? Theme.surface : kind.foreground)
            .padding(.horizontal, large ? 10 : 7)
            .frame(minHeight: large ? 38 : 20)
            .background(selected ? Theme.ink : kind.background, in: Capsule())
    }
}

private struct RecordLine: View {
    let kind: RecordKind
    let date: Date?
    let title: String
    let status: String
    let failed: Bool
    let done: Bool
    var cover: String? = nil
    var progress: Double? = nil
    /// 标签上的字；不给就用这一类的名字。
    var label: String? = nil
    var abandoned = false

    var body: some View {
        HStack(spacing: 12) {
            RoundedRectangle(cornerRadius: 7)
                .fill(kind.background)
                .overlay {
                    if let cover { AuthImage(path: cover) }
                }
                .frame(width: 42, height: 55)
                .clipShape(RoundedRectangle(cornerRadius: 7))
                .saturation(abandoned ? 0 : 1)
                .opacity(abandoned ? 0.65 : 1)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 5) {
                HStack(spacing: 6) {
                    RecordPill(kind: kind, label: label)
                        .saturation(abandoned ? 0 : 1)
                    if let date {
                        Text(Format.time(date))
                            .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                    }
                }
                Text(title.isEmpty ? kind.title : title).font(NewsFonts.subheadline.weight(.bold))
                    .foregroundStyle(abandoned ? Theme.inkMuted : Theme.ink)
                    .strikethrough(abandoned)
                    .lineLimit(2)
                if let progress { ProgressView(value: progress).tint(Theme.brand) }
            }.frame(maxWidth: .infinity, alignment: .leading)
            if !status.isEmpty {
                Text(status).font(NewsFonts.caption.weight(.semibold))
                    .foregroundStyle(failed ? Theme.rise : (done ? Theme.accentInk : Theme.inkMuted))
                    .lineLimit(2)
            }
        }
        .padding(.vertical, 10)
        .contentShape(Rectangle())
    }
}

struct JobRow: View {
    @EnvironmentObject private var albums: AlbumDelivery
    @EnvironmentObject private var session: AppSession
    let job: Job
    var kindOverride: RecordKind? = nil
    var dateOverride: Date? = nil

    /// 米卡快剪普通版：在成片页发到抖音成功后，记录里标「已发到抖音」。
    private var douyinPublished: Bool {
        session.isCreator && job.isComplete
            && CreatorShareBar.publishedDate(jobID: job.id, scope: session.accountScope) != nil
    }

    var body: some View {
        RecordLine(kind: kindOverride ?? (job.uploaded ? .upload : (job.isDeep ? .deep : .quick)),
                   date: dateOverride ?? Format.parse(job.createdAt), title: job.displayTitle,
                   status: douyinPublished ? "已发到抖音" : job.serverVideoDeleted == true ? "成片已清除" : albums.statuses[job.id] ?? job.retentionText.map {
                       job.serverVideoDeleted == true ? $0 : "\(job.stateText) · \($0)"
                   } ?? job.stateText,
                   failed: job.state == "failed", done: job.isComplete,
                   cover: job.hasCover ? "/jobs/\(job.id)/cover?v=\(job.coverRevision ?? "")" : nil,
                   progress: job.isProcessing && !job.awaitsSubtitleReview ? Double(job.displayProgress) / 100 : nil,
                   label: job.automationDraft == true ? "自动采集" : job.finishedWork == true ? "已剪作品"
                       : (kindOverride == nil && job.isBrief ? CreatorWording.kind("1分钟看懂") : nil),
                   abandoned: job.authorAbandoned == true)
    }
}

private struct RecordUploadCard: View {
    @EnvironmentObject private var session: AppSession
    let item: UploadProgress

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                RecordPill(kind: .upload)
                Text(item.cancelled ? "已终止" : (item.failure != nil ? "失败" : (item.paused ? "已暂停" : "进行中")))
                    .font(NewsFonts.caption).foregroundStyle(item.failure == nil ? Theme.inkMuted : Theme.rise)
            }
            Text(item.title).font(NewsFonts.headline)
            if let failure = item.failure {
                Text(failure).font(NewsFonts.subheadline).foregroundStyle(Theme.cautionInk)
            }
            if item.active {
                HStack(alignment: .firstTextBaseline) {
                    Text(item.paused ? "上传已暂停" : item.message)
                        .font(NewsFonts.caption.weight(.semibold))
                    Spacer(minLength: 8)
                    Text("\(item.overallPercent)%").font(NewsFonts.caption.weight(.bold).monospacedDigit())
                        .foregroundStyle(Theme.brandDeep)
                }
                ProgressView(value: Double(item.overallPercent), total: 100).tint(Theme.brand)
                    .accessibilityLabel("任务总进度")
                if item.total > 0 {
                    let sent = ByteCountFormatter.string(fromByteCount: item.sent, countStyle: .file)
                    let total = ByteCountFormatter.string(fromByteCount: item.total, countStyle: .file)
                    Text("已传 \(sent) / \(total)")
                        .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                }
                HStack {
                    Button(item.paused ? "继续上传" : "暂停上传") { session.toggleUploadPause() }
                        .frame(maxWidth: .infinity).buttonStyle(SoftButtonStyle())
                    Button("取消任务") { session.cancelUpload() }
                        .frame(maxWidth: .infinity).buttonStyle(SoftButtonStyle())
                }.disabled(item.submitting)
                Text("可离开这页继续操作，任务进度会留在记录里。")
                    .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
            } else {
                HStack {
                    Button("重新上传") { session.retryUpload() }
                        .frame(maxWidth: .infinity).buttonStyle(SoftButtonStyle())
                    if session.canEditStoppedUpload {
                        Button("改一下再传") { session.editStoppedUpload() }
                            .frame(maxWidth: .infinity).buttonStyle(SoftButtonStyle())
                    }
                }
                if session.canEditStoppedUpload {
                    Text("「重新上传」照原样再传。「改一下再传」回到手工剪辑，保留素材和设置。")
                        .font(NewsFonts.caption).foregroundStyle(Theme.inkMuted)
                }
            }
        }
        .padding(14)
        .editorToolBorder()
    }
}

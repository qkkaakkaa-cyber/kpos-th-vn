import SwiftUI

/// Find more images without leaving the current draft.
struct EditableNewsPictures: View {
    let url: String
    let title: String
    let paths: [String]
    let knownPaths: Set<String>
    @ObservedObject var records: TuwenRecords
    var uploadPictures: (() -> Void)? = nil
    var canUploadPictures = true
    let onRemove: (String) -> Void
    let onAppend: ([String]) -> Void
    let onRestore: (String) -> Void

    @EnvironmentObject private var session: AppSession
    @Environment(\.openURL) private var openURL
    @State private var searchID: UUID?
    @State private var notice: ProcessingNotice?
    @State private var starting = false
    @State private var message: String?

    private var search: TuwenRecord? { searchID.flatMap { records.record($0) } }
    private var unselected: [String] { knownPaths.subtracting(paths).sorted() }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("配图 · \(paths.count) 张").sectionTitle()
                Spacer()
                if let uploadPictures {
                    Button(action: uploadPictures) {
                        Label("上传图片", systemImage: "square.and.arrow.up")
                    }
                    .font(NewsFonts.footnote.weight(.semibold))
                    .disabled(!canUploadPictures)
                }
                if session.supports(.tuwen) {
                    Button {
                        Task { await find() }
                    } label: {
                        Label("一键找图", systemImage: "photo.on.rectangle.angled")
                    }
                    .font(NewsFonts.footnote.weight(.semibold))
                    .disabled(starting || search?.pending == true)
                }
            }
            if paths.isEmpty {
                Text("还没有选图。").font(NewsFonts.footnote).foregroundStyle(Theme.inkMuted)
            } else {
                thumbnails(paths, isSelected: true)
            }
            if !unselected.isEmpty {
                DisclosureGroup("未使用的图片 · \(unselected.count) 张") {
                    thumbnails(unselected, isSelected: false).padding(.top, 6)
                }
                .font(NewsFonts.footnote)
            }
            if let search, search.pending {
                HStack(spacing: 8) {
                    ProgressView()
                    Text(search.step.isEmpty ? "正在找图…" : search.step)
                }.font(NewsFonts.footnote).foregroundStyle(Theme.inkMuted)
            } else if let search, search.state == .failed {
                Text(search.error).font(NewsFonts.footnote).foregroundStyle(Theme.cautionInk)
            } else if let message {
                Text(message).font(NewsFonts.footnote).foregroundStyle(Theme.inkMuted)
            }
            if let facebook = search?.images?.searches.first(where: { $0.site == "Facebook" }),
               let link = URL(string: facebook.url) {
                Button("在 Facebook 搜图片") { openURL(link) }
                    .font(NewsFonts.caption)
            }
        }
        .onChange(of: search?.images?.images, initial: true) { _, pictures in
            if let pictures { append(pictures) }
        }
        .sheet(item: $notice) { notice in
            ProcessingConsentView(notice: notice, onAllow: startSearch)
        }
    }

    private func thumbnails(_ items: [String], isSelected: Bool) -> some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                ForEach(Array(items.enumerated()), id: \.element) { index, path in
                    AuthImage(path: path, maxSide: 400)
                        .frame(width: 104, height: 86)
                        .clipShape(RoundedRectangle(cornerRadius: 8))
                        .overlay(alignment: .topTrailing) {
                            Button {
                                if isSelected { onRemove(path) } else { onRestore(path) }
                            } label: {
                                Image(systemName: isSelected ? "xmark.circle.fill" : "plus.circle.fill")
                                    .font(.system(size: 22))
                                    .symbolRenderingMode(.palette)
                                    .foregroundStyle(.white, .black.opacity(0.72))
                                    .frame(width: 44, height: 44, alignment: .topTrailing)
                                    .contentShape(Rectangle())
                                    .padding(2)
                            }
                            .buttonStyle(.plain)
                            .accessibilityLabel("\(isSelected ? "移除" : "选回")第 \(index + 1) 张配图")
                        }
                }
            }
        }
    }

    private func find() async {
        starting = true
        message = nil
        defer { starting = false }
        let scope = session.accountScope
        do {
            let options = try await session.loadOptions()
            guard scope == session.accountScope, session.isLoggedIn else { return }
            guard let processing = options.processing else {
                message = "服务器未提供图文处理说明，请稍后重试。"
                return
            }
            if session.hasProcessingConsent(processing) { startSearch() }
            else { notice = processing }
        } catch is CancellationError {
        } catch {
            message = session.message(for: error)
        }
    }

    private func startSearch() {
        let id = records.add(.images, url: url, title: title)
        if records.record(id)?.state == .failed { records.retry(id) }
        if searchID == id, records.record(id)?.state == .done {
            message = "本次找到的候选图已检查过。"
        }
        searchID = id
    }

    private func append(_ pictures: [FoundImages.Picture]) {
        let originalsAreListed = knownPaths.contains { $0.hasPrefix("/article/images/") }
        let additions = ArticleShareDraft.unique(pictures.filter {
            (!originalsAreListed || $0.source != "原文") && !knownPaths.contains($0.path)
        }.map(\.path))
        if additions.isEmpty {
            message = "没有找到新的候选图。"
        } else {
            onAppend(additions)
            message = "已加入 \(additions.count) 张候选图。"
        }
    }
}

/// 一键找图: 默认勾选推荐图，编辑可手动查看和选择其余候选。
struct FindImagesView: View {
    let record: TuwenRecord
    let onShare: ([String]) -> Void

    @EnvironmentObject private var session: AppSession
    @EnvironmentObject private var records: TuwenRecords
    @Environment(\.openURL) private var openURL
    @State private var saving = false
    @StateObject private var export = ArticleExport()
    @State private var toast: String?
    @State private var facebookURL = ""
    @State private var askingForFacebookURL = false
    @State private var facebookRoute: TuwenRecordRoute?
    @State private var processingNotice: ProcessingNotice?
    private var found: FoundImages? { record.images }
    private var selected: Set<String> { record.selected ?? Set(found?.images.map(\.path) ?? []) }

    private let columns = [GridItem(.adaptive(minimum: 104), spacing: 6)]

    private var chosen: [String] {
        ((found?.images ?? []) + (found?.alternatives ?? [])).map(\.path).filter { selected.contains($0) }
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                Text(record.title).font(NewsFonts.headline).foregroundStyle(Theme.ink).lineLimit(2)
                if let found {
                    summary(found)
                    if !found.images.isEmpty {
                        grid(found.images, title: "推荐配图", canSelectAll: true)
                    }
                    if let alternatives = found.alternatives, !alternatives.isEmpty {
                        grid(alternatives, title: "其他候选", canSelectAll: false)
                    }
                    Button("重新找图") { records.retry(record.id) }
                        .buttonStyle(OutlineButtonStyle(height: 44))
                    searches(found)
                    Button {
                        askingForFacebookURL = true
                    } label: {
                        Label("用 Facebook 帖子找图", systemImage: "link")
                    }
                    .font(NewsFonts.subheadline.weight(.semibold))
                } else {
                    TuwenRecordStatus(record: record, hint: "在本地媒体里找同一事件的报道，再检查配图。")
                }
            }
            .padding(20)
            .readableWidth()
        }
        .background(Theme.surface)
        .navigationTitle("一键找图")
        .navigationBarTitleDisplayMode(.inline)
        .safeAreaInset(edge: .bottom) {
            if let found, !found.images.isEmpty || found.alternatives?.isEmpty == false {
                HStack(spacing: 8) {
                    Button {
                        Task { await save() }
                    } label: {
                        if saving { ProgressView() } else { Text("存到相册（\(chosen.count)）") }
                    }
                    .buttonStyle(OutlineButtonStyle(height: 50))
                    .disabled(chosen.isEmpty || saving)
                    Button("用这些图分享") { onShare(chosen) }
                        .buttonStyle(PrimaryButtonStyle(height: 50))
                        .disabled(chosen.isEmpty)
                }
                .padding(.horizontal, 20)
                .padding(.vertical, 10)
                .readableWidth(560)
                .background(Theme.surface.overlay(alignment: .top) { Rectangle().fill(Theme.line).frame(height: 1) })
            }
        }
        .alert("粘贴 Facebook 帖子链接", isPresented: $askingForFacebookURL) {
            TextField("Facebook 链接", text: $facebookURL)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
            Button("找图") { Task { await prepareFacebookSearch() } }
                .disabled(facebookURL.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            Button("取消", role: .cancel) {}
        }
        .sheet(item: $processingNotice) { notice in
            ProcessingConsentView(notice: notice, onAllow: startFacebookSearch)
        }
        .navigationDestination(item: $facebookRoute) { route in
            TuwenRecordDetail(id: route.id)
        }
        .toast($toast)
    }

    private func prepareFacebookSearch() async {
        let scope = session.accountScope
        let link = facebookURL.trimmingCharacters(in: .whitespacesAndNewlines)
        let facebookHosts: Set<String> = ["facebook.com", "www.facebook.com", "m.facebook.com", "web.facebook.com"]
        guard let url = URL(string: link), url.scheme == "https",
              let host = url.host, facebookHosts.contains(host.lowercased()) else {
            toast = "请粘贴 Facebook 的公开帖子链接。"
            return
        }
        do {
            let options = try await session.loadOptions()
            guard scope == session.accountScope, session.isLoggedIn else { return }
            guard let notice = options.processing else {
                toast = "服务器未提供图文处理说明，请稍后重试。"
                return
            }
            if session.hasProcessingConsent(notice) { startFacebookSearch() }
            else { processingNotice = notice }
        } catch {
            guard scope == session.accountScope else { return }
            toast = session.message(for: error)
        }
    }

    private func startFacebookSearch() {
        let link = facebookURL.trimmingCharacters(in: .whitespacesAndNewlines)
        let id = records.add(.images, url: record.url, title: record.title, facebookURL: link)
        if records.record(id)?.state == .failed { records.retry(id) }
        if id != record.id { facebookRoute = TuwenRecordRoute(id: id) }
    }

    @ViewBuilder
    private func summary(_ found: FoundImages) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(found.alternatives == nil
                 ? "找到 \(found.images.count) 张可用的图"
                 : "\(found.images.count + (found.alternatives?.count ?? 0)) 张候选 · 推荐 \(found.images.count) 张")
                .font(NewsFonts.subheadline.weight(.bold))
                .foregroundStyle(Theme.accentDeep)
            Text(removedText(found))
                .font(NewsFonts.footnote)
                .foregroundStyle(Theme.onPanelMuted)
            if !found.media.isEmpty {
                Text("来源：" + found.media.joined(separator: "、") + "。分享时请注意图片版权。")
                    .font(NewsFonts.footnote)
                    .foregroundStyle(Theme.onPanelMuted)
            }
            if found.masked > 0 {
                Label("涉案新闻：\(found.masked) 张图已给人脸眼部打码", systemImage: "eye.slash")
                    .font(NewsFonts.footnote.weight(.medium))
                    .foregroundStyle(Theme.cautionInk)
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.panel, in: RoundedRectangle(cornerRadius: 12))
    }

    private func removedText(_ found: FoundImages) -> String {
        var parts: [String] = []
        if found.candidates == 0 { return "搜索来源未返回候选图片。" }
        if let candidates = found.candidates, let downloaded = found.downloaded, downloaded < candidates {
            parts.append("\(candidates - downloaded) 张未能下载")
        }
        if found.removed.duplicates > 0 { parts.append("\(found.removed.duplicates) 张重复") }
        if found.removed.unsuitable > 0 {
            let reasons = found.removed.reasons.sorted { $0.value > $1.value }
                .map { "\($0.key)\($0.value)" }.joined(separator: "、")
            parts.append("\(found.removed.unsuitable) 张需复核（\(reasons)）")
        }
        if let unchecked = found.unchecked, unchecked > 0 { parts.append("\(unchecked) 张审核未完成") }
        if parts.isEmpty && !found.checked { return "图片审核暂未完成。" }
        return parts.isEmpty ? "AI 已完成图片审核。" : parts.joined(separator: "，") + "。"
    }

    private func grid(_ images: [FoundImages.Picture], title: String, canSelectAll: Bool) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text(title).font(NewsFonts.subheadline.weight(.semibold))
                Spacer()
                if canSelectAll {
                    let paths = Set(images.map(\.path))
                    let allSelected = paths.isSubset(of: selected)
                    Button(allSelected ? "取消推荐选中" : "全选推荐") {
                        records.select(allSelected ? selected.subtracting(paths) : selected.union(paths), for: record.id)
                    }
                    .font(NewsFonts.caption.weight(.semibold))
                }
            }
            LazyVGrid(columns: columns, spacing: 6) {
                ForEach(images) { picture in
                    let isOn = selected.contains(picture.path)
                    Button {
                        var choice = selected
                            if isOn { choice.remove(picture.path) } else { choice.insert(picture.path) }
                            session.tuwen.select(choice, for: record.id)
                    } label: {
                        Color.clear
                            .aspectRatio(1, contentMode: .fit)
                            .overlay { AuthImage(path: picture.path, maxSide: 400) }
                            .clipShape(RoundedRectangle(cornerRadius: 8))
                            .overlay(alignment: .topTrailing) {
                                Image(systemName: isOn ? "checkmark.circle.fill" : "circle")
                                    .font(NewsFonts.title3)
                                    .foregroundStyle(isOn ? Theme.brand : .white)
                                    .background(Circle().fill(isOn ? .white : .black.opacity(0.25)))
                                    .padding(5)
                            }
                            .overlay(alignment: .bottomLeading) {
                                if !picture.source.isEmpty || picture.reviewNote != nil {
                                    Text([picture.source, picture.reviewNote ?? ""].filter { !$0.isEmpty }.joined(separator: " · "))
                                        .font(.system(size: 10, weight: .semibold))
                                        .lineLimit(2)
                                        .foregroundStyle(.white)
                                        .padding(.horizontal, 5)
                                        .padding(.vertical, 2)
                                        .background(.black.opacity(0.55), in: RoundedRectangle(cornerRadius: 4))
                                        .padding(5)
                                }
                            }
                            .overlay(RoundedRectangle(cornerRadius: 8).stroke(isOn ? Theme.brand : .clear, lineWidth: 2))
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("\(picture.source)图片，\(picture.reviewNote.map { $0 + "，" } ?? "")\(isOn ? "已选" : "未选")")
                }
            }
        }
    }

    @ViewBuilder
    private func searches(_ found: FoundImages) -> some View {
        if !found.searches.isEmpty {
            VStack(alignment: .leading, spacing: 8) {
                Text("还想要更多现场图").font(NewsFonts.subheadline.weight(.bold)).foregroundStyle(Theme.ink)
                Text("也可以打开 Facebook 搜索更多照片。")
                    .font(NewsFonts.caption)
                    .foregroundStyle(Theme.inkMuted)
                ForEach(found.searches) { search in
                    Button {
                        if let link = URL(string: search.url) { openURL(link) }
                    } label: {
                        HStack {
                            Image(systemName: "magnifyingglass")
                            Text("在 \(search.site) 搜「\(search.keyword)」").lineLimit(1)
                            Spacer()
                            Image(systemName: "arrow.up.right")
                        }
                        .font(NewsFonts.subheadline.weight(.medium))
                        .foregroundStyle(Theme.brandDeep)
                        .padding(.horizontal, 14)
                        .frame(minHeight: 44)
                        .background(Theme.brandSoft, in: RoundedRectangle(cornerRadius: 10))
                    }
                    .buttonStyle(.plain)
                }
            }
        }
    }

    private func save() async {
        saving = true
        defer { saving = false }
        do {
            let scope = session.accountScope
            try await export.save(chosen, api: session.api) {
                guard scope == session.accountScope, session.isLoggedIn else { throw CancellationError() }
            }
            toast = "所选配图已保存到相册"
        } catch {
            toast = session.message(for: error)
        }
    }
}

/// Progress for a 图文 task: what the server is doing now.
struct TuwenWorking: View {
    let step: String
    let elapsed: Int
    let hint: String

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 10) {
                ProgressView()
                Text(step).font(NewsFonts.subheadline.weight(.semibold)).foregroundStyle(Theme.ink)
                Spacer()
                if elapsed > 0 {
                    Text("\(elapsed)秒").font(NewsFonts.caption.monospacedDigit()).foregroundStyle(Theme.inkMuted)
                }
            }
            Text(hint).font(NewsFonts.footnote).foregroundStyle(Theme.inkMuted)
        }
        .card()
    }
}

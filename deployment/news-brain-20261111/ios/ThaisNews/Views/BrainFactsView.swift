import SwiftUI
import UIKit

private struct EventFact: Decodable, Identifiable {
    struct Source: Decodable, Identifiable {
        let id: Int
        let url: String
        let outlet: String
    }
    let id: String
    let text: String
    let state: String
    let sourcesCurrent: Bool
    let sources: [Source]
    let isInterview: Bool
    var selectable: Bool { state == "confirmed" && sourcesCurrent }
}

private struct EventFactsPayload: Decodable {
    let items: [EventFact]
    let canCompose: Bool
}

private struct ComposeRequest: Encodable {
    let factIds: [String]
    let style: String
    let form: String
}

private struct EventDraft: Decodable {
    struct Issue: Decodable, Hashable {
        let value: String
        let reason: String
    }
    struct Paragraph: Decodable {
        let text: String
        let factIds: [String]
    }
    let title: String
    let titleFactIds: [String]
    let body: String
    let paragraphs: [Paragraph]
    let check: [Issue]
}

private struct ComposeJob: Decodable {
    let jobId: String
    let state: String
    let result: EventDraft?
    let error: String?
}

struct BrainFactsView: View {
    let eventID: Int
    @EnvironmentObject private var session: AppSession
    @State private var payload: EventFactsPayload?
    @State private var selected = Set<String>()
    @State private var form = "article"
    @State private var style: String? = "standard"
    @State private var loading = false
    @State private var draft: EventDraft?
    @State private var jobId: String?
    @State private var error: String?
    @State private var toast: String?
    @State private var processingNotice: ProcessingNotice?

    private var busy: Bool { loading || jobId != nil }

    var body: some View {
        Form {
            Section("勾选已确认事实") {
                if payload?.items.isEmpty == true {
                    Text("还没有事实。可在网页工作台添加，核对后再成稿。")
                }
                ForEach(payload?.items ?? []) { fact in
                    VStack(alignment: .leading, spacing: 5) {
                        Button {
                            draft = nil
                            if selected.contains(fact.id) { selected.remove(fact.id) }
                            else if selected.count < 30 { selected.insert(fact.id) }
                        } label: {
                            Label(fact.text, systemImage: selected.contains(fact.id) ? "checkmark.circle.fill" : "circle")
                        }.disabled(busy || !fact.selectable)
                        if !fact.selectable {
                            Text(fact.sourcesCurrent ? "待核对" : "来源已变更")
                                .foregroundStyle(Theme.cautionInk).font(NewsFonts.caption)
                        }
                        if fact.isInterview { Text("本社采访").font(NewsFonts.caption) }
                        ForEach(fact.sources) { source in
                            if let url = URL(string: source.url) {
                                Link(source.outlet.isEmpty ? "查看来源" : source.outlet, destination: url)
                                    .font(NewsFonts.caption)
                            }
                        }
                    }
                }
            }
            if payload?.canCompose == true {
                Section {
                    Picker("输出形式", selection: $form) {
                        Text("完整图文稿").tag("article"); Text("口播稿").tag("script")
                    }
                    if let presets = session.options?.scriptStyles {
                        ScriptStylePicker(styles: presets, selection: $style)
                    }
                    Button(busy ? "处理中…" : "从已选事实成稿") { Task { await submit() } }
                        .disabled(busy || selected.isEmpty)
                }
            }
            if let error { Text(error).foregroundStyle(Theme.cautionInk) }
            if let draft {
                Section("稿件 · 请复核") {
                    Text(draft.title).font(NewsFonts.headline).textSelection(.enabled)
                    ForEach(draft.paragraphs.indices, id: \.self) { index in
                        let part = draft.paragraphs[index]
                        Text(part.text).textSelection(.enabled)
                        DisclosureGroup("查看本段依据") {
                            ForEach(payload?.items.filter { part.factIds.contains($0.id) } ?? []) { fact in
                                Text(fact.text).font(NewsFonts.caption)
                            }
                        }
                    }
                    ForEach(draft.check, id: \.self) { issue in
                        Text("\(issue.value)：\(issue.reason)").foregroundStyle(Theme.cautionInk)
                    }
                    Button("复制全文") { copy(draft) }.disabled(!draft.check.isEmpty)
                }
            }
        }
        .navigationTitle("事实卡与成稿")
        .toast($toast)
        .sheet(item: $processingNotice) { notice in
            ProcessingConsentView(notice: notice) { Task { await submit() } }
        }
        .task { await load() }
        .task(id: jobId) { if let jobId { await poll(jobId) } }
        .onChange(of: form) { draft = nil }
        .onChange(of: style) { draft = nil }
    }

    @MainActor private func load() async {
        loading = true
        defer { loading = false }
        do {
            let result: EventFactsPayload = try await session.api.get("/brain/events/\(eventID)/facts")
            payload = result
            selected = Set(result.items.filter(\.selectable).prefix(30).map(\.id))
        } catch { if !Task.isCancelled { self.error = session.message(for: error) } }
    }

    @MainActor private func submit() async {
        guard !busy else { return }
        if let notice = session.options?.processing, !session.hasProcessingConsent(notice) {
            processingNotice = notice
            return
        }
        error = nil
        draft = nil
        loading = true
        defer { loading = false }
        do {
            let job: ComposeJob = try await session.api.post("/brain/events/\(eventID)/compose",
                ComposeRequest(factIds: selected.sorted(), style: style ?? "standard", form: form))
            jobId = job.jobId
        } catch { self.error = session.message(for: error) }
    }

    @MainActor private func poll(_ id: String) async {
        do {
            for _ in 0..<100 {
                let result: ComposeJob = try await session.api.get("/tools/event-compose/\(id)")
                guard !Task.isCancelled, jobId == id else { return }
                if result.state == "done" { draft = result.result; jobId = nil; return }
                if result.state == "failed" { error = result.error; jobId = nil; return }
                try await Task.sleep(for: .seconds(3))
            }
            error = "成稿等待超时，请稍后重试。"
            jobId = nil
        } catch {
            if !Task.isCancelled && jobId == id { self.error = session.message(for: error); jobId = nil }
        }
    }

    @MainActor private func copy(_ value: EventDraft) {
        let used = Set(value.titleFactIds + value.paragraphs.flatMap(\.factIds))
        let references = Set((payload?.items ?? []).filter { used.contains($0.id) }.flatMap { fact in
            fact.isInterview ? ["本社采访"] : fact.sources.map { [$0.outlet, $0.url].filter { !$0.isEmpty }.joined(separator: " · ") }
        }).sorted()
        UIPasteboard.general.string = [value.title, value.body,
                                       references.isEmpty ? "" : "来源：\n" + references.joined(separator: "\n")]
            .filter { !$0.isEmpty }.joined(separator: "\n\n")
        toast = "已复制全文"
    }
}

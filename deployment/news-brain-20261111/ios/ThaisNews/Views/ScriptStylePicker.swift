import SwiftUI

struct ScriptStylePicker: View {
    let styles: [ScriptStyleOption]
    @Binding var selection: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("文案风格").font(NewsFonts.body.weight(.semibold))
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 132), alignment: .leading)], spacing: 8) {
                ForEach(styles) { style in
                    let selected = selection == style.id
                    Button {
                        selection = style.id
                    } label: {
                        VStack(alignment: .leading, spacing: 4) {
                            Label(style.title, systemImage: selected ? "checkmark.circle.fill" : "circle")
                                .font(NewsFonts.subheadline.weight(.semibold))
                            if let reference = style.mediaReference {
                                Text("参考 \(reference)")
                                    .font(NewsFonts.caption)
                                    .foregroundStyle(Theme.inkMuted)
                            }
                        }
                        .multilineTextAlignment(.leading)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(9)
                        .background(selected ? Theme.brandSoft : Theme.well, in: RoundedRectangle(cornerRadius: 8))
                        .overlay {
                            RoundedRectangle(cornerRadius: 8)
                                .strokeBorder(selected ? Theme.brand : Theme.wellLine, lineWidth: selected ? 1.5 : 1)
                        }
                    }
                    .buttonStyle(.plain)
                    .accessibilityAddTraits(selected ? .isSelected : [])
                }
            }
        }
        .foregroundStyle(Theme.ink)
    }
}

/// 口播方式：平稳播报或激情解说。`selection` 为空表示没改过，显示并使用和文案风格相配的默认项。
struct VoiceDeliveryPicker: View {
    let deliveries: [VoiceDeliveryOption]
    let fallback: String?
    @Binding var selection: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("口播风格").font(NewsFonts.body.weight(.semibold))
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 132), alignment: .leading)], spacing: 8) {
                ForEach(deliveries) { delivery in
                    let selected = (selection ?? fallback) == delivery.id
                    Button {
                        selection = delivery.id
                    } label: {
                        VStack(alignment: .leading, spacing: 4) {
                            Label(delivery.label, systemImage: selected ? "checkmark.circle.fill" : "circle")
                                .font(NewsFonts.subheadline.weight(.semibold))
                            if let detail = delivery.description, !detail.isEmpty {
                                Text(detail)
                                    .font(NewsFonts.caption)
                                    .foregroundStyle(Theme.inkMuted)
                            }
                        }
                        .multilineTextAlignment(.leading)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(9)
                        .background(selected ? Theme.brandSoft : Theme.well, in: RoundedRectangle(cornerRadius: 8))
                        .overlay {
                            RoundedRectangle(cornerRadius: 8)
                                .strokeBorder(selected ? Theme.brand : Theme.wellLine, lineWidth: selected ? 1.5 : 1)
                        }
                    }
                    .buttonStyle(.plain)
                    .accessibilityAddTraits(selected ? .isSelected : [])
                }
            }
        }
        .foregroundStyle(Theme.ink)
    }
}

struct DefaultScriptStyleSection: View {
    @EnvironmentObject private var session: AppSession
    @State private var styles: [ScriptStyleOption] = []
    @State private var saved: String?
    @State private var selection: String?
    @State private var saving = false
    @State private var error: String?

    var body: some View {
        Group {
            if !styles.isEmpty {
                Section("默认创作类型") {
                    ScriptStylePicker(styles: styles, selection: $selection).disabled(saving)
                    if let selection, selection != saved {
                        Button(saving ? "正在保存…" : "保存默认风格") {
                            Task { await save(selection) }
                        }
                        .disabled(saving)
                    }
                    if let error { Text(error).foregroundStyle(Theme.cautionInk) }
                }
            }
        }
        .task(id: session.accountScope) { await load() }
    }

    private func load() async {
        do {
            let options = try await session.loadOptions()
            guard let choices = options.scriptStyles, !choices.isEmpty else { return }
            let value = try await session.preferredScriptStyle(in: options)
            styles = choices
            saved = value
            selection = value
        } catch {
            if !(error is CancellationError) { self.error = session.message(for: error) }
        }
    }

    private func save(_ value: String) async {
        saving = true
        error = nil
        let scope = session.accountScope
        defer { saving = false }
        do {
            let result: CreativeStyle = try await session.api.put("/creative-style", CreativeStyle(style: value))
            guard scope == session.accountScope else { return }
            saved = result.style
            selection = result.style
        } catch {
            if scope == session.accountScope { self.error = session.message(for: error) }
        }
    }
}

//
//  OperatorL10n.swift
//  KPOS · 审核账户（操作员）
//
//  三种语言的界面文字。文字都在 operator_i18n.json 里（要加进 App 的资源），
//  不用系统的 Localizable.strings，因为语言由用户在个人中心选，不跟随系统。
//

import Foundation
import SwiftUI

@MainActor
final class OperatorL10n: ObservableObject {
    @Published var language: AppLanguage

    private let table: [String: Any]
    private static let storageKey = "kpos.operator.language"

    init(bundle: Bundle = .main) {
        if let url = bundle.url(forResource: "operator_i18n", withExtension: "json"),
           let data = try? Data(contentsOf: url),
           let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
            table = json
        } else {
            assertionFailure("operator_i18n.json 没有加进 App 资源")
            table = [:]
        }
        // 没拿到用户资料之前，先用本机上次选的；都没有就按系统语言猜一次
        let saved = UserDefaults.standard.string(forKey: Self.storageKey)
        let system = Locale.preferredLanguages.first.map { String($0.prefix(2)) }
        language = AppLanguage(rawValue: saved ?? system ?? "zh") ?? .zh
    }

    func use(_ language: AppLanguage) {
        self.language = language
        UserDefaults.standard.set(language.rawValue, forKey: Self.storageKey)
    }

    private func value(_ key: String) -> Any? {
        var node: Any? = table[language.rawValue]
        for part in key.split(separator: ".") {
            node = (node as? [String: Any])?[String(part)]
        }
        return node
    }

    /// 取一句文字。t("err.platTooLong", ["p": "X", "n": "140"])
    func t(_ key: String, _ vars: [String: String] = [:]) -> String {
        guard var text = value(key) as? String else { return key }
        for (name, replacement) in vars {
            text = text.replacingOccurrences(of: "{\(name)}", with: replacement)
        }
        return text
    }

    /// 取一组文字：自查项、退回原因、权限说明
    func list(_ key: String) -> [String] {
        value(key) as? [String] ?? []
    }

    func typeName(_ type: WorkType) -> String { t("types.\(type.rawValue).name") }
    func checks(_ type: WorkType) -> [String] { list("types.\(type.rawValue).checks") }
    func platformName(_ id: String) -> String { t("platforms.\(id)") }

    func message(for error: Error) -> String {
        guard let e = error as? OperatorError else { return t("err.generic") }
        var vars = e.params
        if let platform = vars["p"] { vars["p"] = platformName(platform) }
        let text = t("err.\(e.code)", vars)
        return text == "err.\(e.code)" ? t("err.generic") : text
    }

    /// 时间按当前界面语言显示
    func time(_ date: Date?) -> String {
        guard let date else { return "" }
        if abs(date.timeIntervalSinceNow) < 60 { return t("justNow") }
        let f = DateFormatter()
        f.locale = language.locale
        f.dateFormat = Calendar.current.isDateInToday(date) ? "HH:mm" : "MM-dd HH:mm"
        return f.string(from: date)
    }
}

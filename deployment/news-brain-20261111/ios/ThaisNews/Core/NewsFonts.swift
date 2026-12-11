import CoreText
import SwiftUI
import UIKit

/// Keep Chinese text available even when the OS has not downloaded its CJK fonts.
enum NewsFonts {
    static func register() {
        guard let url = Bundle.main.url(forResource: "NotoSansSC", withExtension: "ttf", subdirectory: "Fonts")
                ?? Bundle.main.url(forResource: "NotoSansSC", withExtension: "ttf") else { return }
        CTFontManagerRegisterFontsForURL(url as CFURL, .process, nil)
        // SwiftUI's Text uses the explicit fonts below. Native controls (Form,
        // segmented pickers, menus and the iPad tab bar) create UIKit labels.
        UILabel.appearance().font = uiFont(size: 17)
        UITextField.appearance().font = uiFont(size: 17)
        UITextView.appearance().font = uiFont(size: 17)
        for state: UIControl.State in [.normal, .selected, .disabled] {
            UISegmentedControl.appearance().setTitleTextAttributes([.font: uiFont(size: 14)], for: state)
        }
        let navigation = UINavigationBarAppearance()
        navigation.configureWithDefaultBackground()
        navigation.titleTextAttributes = [.font: uiFont(size: 17, weight: .semibold)]
        navigation.largeTitleTextAttributes = [.font: uiFont(size: 34, weight: .bold)]
        UINavigationBar.appearance().standardAppearance = navigation
        UINavigationBar.appearance().scrollEdgeAppearance = navigation
        UIBarButtonItem.appearance().setTitleTextAttributes([.font: uiFont(size: 17)], for: .normal)
        let tabs = UITabBarAppearance()
        tabs.configureWithDefaultBackground()
        for item in [tabs.stackedLayoutAppearance, tabs.inlineLayoutAppearance, tabs.compactInlineLayoutAppearance] {
            item.normal.titleTextAttributes = [.font: uiFont(size: 10)]
            item.selected.titleTextAttributes = [.font: uiFont(size: 10, weight: .semibold)]
        }
        UITabBar.appearance().standardAppearance = tabs
        UITabBar.appearance().scrollEdgeAppearance = tabs
    }

    private static func face(_ weight: Font.Weight) -> String {
        switch weight {
        case .ultraLight: return "NotoSansSC-Thin"
        case .thin: return "NotoSansSC-Thin_ExtraLight"
        case .light: return "NotoSansSC-Thin_Light"
        case .medium: return "NotoSansSC-Thin_Medium"
        case .semibold: return "NotoSansSC-Thin_SemiBold"
        case .bold: return "NotoSansSC-Thin_Bold"
        case .heavy: return "NotoSansSC-Thin_ExtraBold"
        case .black: return "NotoSansSC-Thin_Black"
        default: return "NotoSansSC-Thin_Regular"
        }
    }

    static func uiFont(size: CGFloat, weight: Font.Weight = .regular) -> UIFont {
        UIFont(name: face(weight), size: size) ?? UIFont.systemFont(ofSize: size)
    }

    static func system(size: CGFloat, weight: Font.Weight = .regular, design: Font.Design = .default) -> Font {
        .custom(face(weight), size: size)
    }

    private static func style(_ style: Font.TextStyle, size: CGFloat) -> Font {
        .custom(face(.regular), size: size, relativeTo: style)
    }
    static var largeTitle: Font { style(.largeTitle, size: 34) }
    static var title: Font { style(.title, size: 28) }
    static var title2: Font { style(.title2, size: 22) }
    static var title3: Font { style(.title3, size: 20) }
    static var headline: Font { style(.headline, size: 17).weight(.semibold) }
    static var subheadline: Font { style(.subheadline, size: 15) }
    static var body: Font { style(.body, size: 17) }
    static var callout: Font { style(.callout, size: 16) }
    static var footnote: Font { style(.footnote, size: 13) }
    static var caption: Font { style(.caption, size: 12) }
    static var caption2: Font { style(.caption2, size: 11) }
}

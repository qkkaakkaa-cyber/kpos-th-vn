import SwiftUI

/// 新闻大脑的动态图标：中心和六个节点轮流亮，外圈向外扩散。
struct BrainPulseIcon: View {
    var color: Color = Theme.brand
    @State private var animating = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private let nodes: [(CGFloat, CGFloat, CGFloat)] = [
        (0.5, 0.5, 5.2), (0.21, 0.29, 3.6), (0.79, 0.29, 3.6), (0.21, 0.71, 3.6), (0.79, 0.71, 3.6),
        (0.5, 0.15, 2.8), (0.5, 0.85, 2.8)]

    var body: some View {
        ZStack {
            Circle().strokeBorder(color.opacity(0.5), lineWidth: 1.5)
                .scaleEffect(animating ? 1.3 : 0.85)
                .opacity(animating ? 0 : 0.8)
                .animation(reduceMotion ? nil : .easeOut(duration: 1.8).repeatForever(autoreverses: false), value: animating)
            Canvas { context, size in
                let center = CGPoint(x: size.width / 2, y: size.height / 2)
                for node in nodes.dropFirst() {
                    var line = Path()
                    line.move(to: center)
                    line.addLine(to: CGPoint(x: node.0 * size.width, y: node.1 * size.height))
                    context.stroke(line, with: .color(color.opacity(0.45)), lineWidth: 1.2)
                }
            }
            ForEach(Array(nodes.enumerated()), id: \.offset) { index, node in
                GeometryReader { proxy in
                    Circle().fill(color)
                        .frame(width: node.2, height: node.2)
                        .position(x: node.0 * proxy.size.width, y: node.1 * proxy.size.height)
                        .opacity(animating || reduceMotion ? 1 : 0.4)
                        .animation(reduceMotion ? nil : .easeInOut(duration: 0.9).repeatForever(autoreverses: true)
                            .delay(Double(index) * 0.22), value: animating)
                }
            }
        }
        .frame(width: 24, height: 24)
        .onAppear { animating = true }
        .accessibilityHidden(true)
    }
}

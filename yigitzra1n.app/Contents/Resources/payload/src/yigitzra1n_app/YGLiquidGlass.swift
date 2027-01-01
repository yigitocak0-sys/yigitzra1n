import SwiftUI
import UIKit

/// Native system-grouped surfaces — zero fake glass, gradients, or custom rim overlays.
/// On iOS 26 SDK, NavigationStack and TabView automatically render authentic system Liquid Glass.
struct YGLiquidGlassSurface: UIViewRepresentable {
    var cornerRadius: CGFloat = 16
    var tint: UIColor = .secondarySystemGroupedBackground
    var isInteractive: Bool = false
    var useClearStyle: Bool = false

    func makeUIView(context: Context) -> UIView {
        let view = UIView()
        view.backgroundColor = .secondarySystemGroupedBackground
        view.clipsToBounds = true
        view.layer.cornerRadius = cornerRadius
        view.layer.cornerCurve = .continuous
        view.isUserInteractionEnabled = false
        return view
    }

    func updateUIView(_ uiView: UIView, context: Context) {
        uiView.backgroundColor = .secondarySystemGroupedBackground
        uiView.layer.cornerRadius = cornerRadius
    }
}

struct YGLiquidGlassBackground: View {
    var body: some View {
        Color(uiColor: .systemGroupedBackground)
            .ignoresSafeArea()
    }
}

struct YGGlassRimModifier: ViewModifier {
    var cornerRadius: CGFloat
    var lineWidth: CGFloat = 0.5

    func body(content: Content) -> some View {
        content
    }
}

struct YGGlassPillModifier: ViewModifier {
    var tint: UIColor = .secondarySystemGroupedBackground
    var interactive: Bool = false

    func body(content: Content) -> some View {
        content
            .background(Color(uiColor: .secondarySystemGroupedBackground))
            .clipShape(Capsule())
    }
}

extension View {
    func ygGlassRim(cornerRadius: CGFloat = 16, lineWidth: CGFloat = 0.5) -> some View {
        self
    }

    func ygGlassPill(tint: UIColor = .secondarySystemGroupedBackground, interactive: Bool = false) -> some View {
        modifier(YGGlassPillModifier(tint: tint, interactive: interactive))
    }

    func ygGlassCard(cornerRadius: CGFloat = 16) -> some View {
        self
            .background(Color(uiColor: .secondarySystemGroupedBackground))
            .clipShape(RoundedRectangle(cornerRadius: cornerRadius, style: .continuous))
    }
}

/// Shared subtle footer required at the bottom of primary tabs.
struct YGOwnerFooter: View {
    var body: some View {
        VStack(spacing: 2) {
            Text("yigitzra1n v\(YIGITZRA1N_APP_VERSION)")
                .font(.caption2.monospaced())
                .foregroundColor(.secondary)
            Text("Yiğit Ocak")
                .font(.footnote.weight(.medium))
                .foregroundColor(.secondary)
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 8)
        .listRowBackground(Color.clear)
    }
}

enum YGLayoutMetrics {
    static let floatingTabBarClearance: CGFloat = 10
}

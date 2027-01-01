import SwiftUI
import UIKit

enum YGThemeMode: String, CaseIterable, Identifiable {
    case system, light, dark
    var id: String { rawValue }

    var colorScheme: ColorScheme? {
        switch self {
        case .system: return nil
        case .light: return .light
        case .dark: return .dark
        }
    }

    var label: String {
        switch self {
        case .system: return YGText.t("Sistem", "System")
        case .light: return YGText.t("Açık", "Light")
        case .dark: return YGText.t("Koyu", "Dark")
        }
    }
}

enum YGText {
    static let isTurkish: Bool = {
        let first = Locale.preferredLanguages.first?.lowercased() ?? "en"
        return first.hasPrefix("tr")
    }()

    static func t(_ tr: String, _ en: String) -> String {
        isTurkish ? tr : en
    }
}

/// Adaptive yigitzra1n wordmark header: full on Home, compact on Device.
/// Uses template rendering so the logo stays sharp black in Light mode and crisp white in Dark mode.
struct YGBrandHeader: View {
    let status: DeviceStatus?
    let isLoading: Bool
    let compact: Bool
    let onRefresh: () -> Void

    private static let cachedLogo: UIImage? = {
        if let p = Bundle.main.path(forResource: "yigitzra1n_logo", ofType: "png") {
            return UIImage(contentsOfFile: p)?.withRenderingMode(.alwaysTemplate)
        }
        return nil
    }()

    var body: some View {
        VStack(alignment: compact ? .leading : .center, spacing: compact ? 4 : 8) {
            if compact {
                HStack(spacing: 10) {
                    if let img = Self.cachedLogo {
                        Image(uiImage: img)
                            .resizable()
                            .interpolation(.high)
                            .renderingMode(.template)
                            .foregroundColor(.primary)
                            .aspectRatio(contentMode: .fit)
                            .frame(maxWidth: 112, maxHeight: 24)
                    } else {
                        Text("yigitzra1n")
                            .font(.system(size: 19, weight: .bold, design: .serif))
                            .foregroundColor(.primary)
                    }

                    Spacer()

                    Text("v\(YIGITZRA1N_APP_VERSION)")
                        .font(.caption2.weight(.medium).monospaced())
                        .foregroundColor(.secondary)

                    Button {
                        YGHaptics.impact(.light)
                        onRefresh()
                    } label: {
                        Image(systemName: "arrow.clockwise")
                            .font(.system(size: 14, weight: .semibold))
                            .foregroundColor(.primary)
                            .frame(width: 34, height: 34)
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel(YGText.t("Yenile", "Refresh"))
                }
            } else {
                ZStack {
                    if let img = Self.cachedLogo {
                        Image(uiImage: img)
                            .resizable()
                            .interpolation(.high)
                            .renderingMode(.template)
                            .foregroundColor(.primary)
                            .aspectRatio(contentMode: .fit)
                            .frame(maxWidth: 220, maxHeight: 46)
                    } else {
                        Text("yigitzra1n")
                            .font(.system(size: 32, weight: .bold, design: .serif))
                            .foregroundColor(.primary)
                    }

                    HStack {
                        Text("v\(YIGITZRA1N_APP_VERSION)")
                            .font(.caption.weight(.medium).monospaced())
                            .foregroundColor(.secondary)
                        Spacer()
                        Button {
                            YGHaptics.impact(.light)
                            onRefresh()
                        } label: {
                            Image(systemName: "arrow.clockwise")
                                .font(.system(size: 15, weight: .semibold))
                                .foregroundColor(.primary)
                                .frame(width: 36, height: 36)
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel(YGText.t("Yenile", "Refresh"))
                    }
                }
            }

            if let st = status {
                Text("\(st.deviceDisplayName) · \(st.board) · iOS \(st.iosVersion) (\(st.buildVersion))")
                    .font(.caption.monospaced())
                    .foregroundColor(.secondary)
                    .lineLimit(1)
                    .minimumScaleFactor(0.8)
            } else if isLoading {
                HStack(spacing: 6) {
                    ProgressView().controlSize(.mini)
                    Text(YGText.t("Cihaz bilgileri okunuyor...", "Reading device info..."))
                        .font(.caption.monospaced())
                        .foregroundColor(.secondary)
                }
            } else {
                Button(action: onRefresh) {
                    Label(YGText.t("Cihaz bilgisi alınamadı, tekrar dene", "Device info unavailable, retry"),
                          systemImage: "arrow.clockwise")
                        .font(.caption.monospaced())
                        .foregroundColor(YGTheme.warn)
                }
                .buttonStyle(.plain)
            }
        }
        .padding(.horizontal, compact ? 14 : 4)
        .padding(.vertical, compact ? 10 : 6)
        .frame(maxWidth: .infinity, alignment: compact ? .leading : .center)
        .background(compact ? Color(uiColor: .secondarySystemGroupedBackground) : Color.clear)
        .clipShape(RoundedRectangle(cornerRadius: compact ? 14 : 0, style: .continuous))
    }
}

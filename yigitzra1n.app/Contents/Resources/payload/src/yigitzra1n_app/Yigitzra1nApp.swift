import SwiftUI
import UIKit

@main
struct Yigitzra1nApp: App {
    @StateObject private var state = AppState()
    @Environment(\.scenePhase) private var scenePhase

    init() {
        let bgColor = UIColor(red: 0.03, green: 0.03, blue: 0.038, alpha: 1.0)
        let tabAppearance = UITabBarAppearance()
        tabAppearance.configureWithOpaqueBackground()
        tabAppearance.backgroundColor = bgColor
        tabAppearance.shadowColor = UIColor.white.withAlphaComponent(0.08)
        UITabBar.appearance().standardAppearance = tabAppearance
        UITabBar.appearance().scrollEdgeAppearance = tabAppearance

        let navAppearance = UINavigationBarAppearance()
        navAppearance.configureWithOpaqueBackground()
        navAppearance.backgroundColor = bgColor
        navAppearance.shadowColor = .clear
        navAppearance.titleTextAttributes = [.foregroundColor: UIColor.white]
        navAppearance.largeTitleTextAttributes = [.foregroundColor: UIColor.white]
        UINavigationBar.appearance().standardAppearance = navAppearance
        UINavigationBar.appearance().scrollEdgeAppearance = navAppearance
    }

    var body: some Scene {
        WindowGroup {
            VStack(spacing: 0) {
                topActionBanner

                TabView {
                    FeaturesView()
                        .tabItem {
                            Label("Features", systemImage: "slider.horizontal.3")
                        }

                    WallpapersView()
                        .tabItem {
                            Label("Wallpapers", systemImage: "photo.stack")
                        }

                    DeviceView()
                        .tabItem {
                            Label("Device", systemImage: "cpu")
                        }

                    UpdatesView()
                        .tabItem {
                            Label("Updates", systemImage: "arrow.down.circle")
                        }
                        .badge(state.pendingOtaPatches.count)

                    MessagesView()
                        .tabItem {
                            Label("Messages", systemImage: "bubble.left.and.bubble.right")
                        }
                }
            }
            .background(YGTheme.bg)
            .tint(YGTheme.primary)
            .preferredColorScheme(.dark)
            .environmentObject(state)
            .onAppear {
                state.refreshStatus()
                state.checkForAutoUpdate(force: true)
            }
            .onChange(of: scenePhase) { phase in
                if phase == .active {
                    if !state.isLoading {
                        state.refreshStatus()
                    }
                    state.checkForAutoUpdate(force: false)
                }
            }
            .alert("Update Installed", isPresented: $state.showRestartAlert) {
                Button("Restart Now") {
                    YGHaptics.impact(.medium)
                    state.restartAppNow()
                }
                Button("Later", role: .cancel) {}
            } message: {
                Text("yigitzra1n \(state.pendingRestartVersion ?? "") has been installed. Restart the app now to apply the update?")
            }
        }
    }

    @ViewBuilder
    private var topActionBanner: some View {
        if let pending = state.pendingRestartVersion {
            bannerStrip(
                icon: "arrow.triangle.2.circlepath.circle.fill",
                tint: YGTheme.accent,
                title: "App update ready (\(pending))",
                subtitle: "Restart yigitzra1n before applying OTA patches.",
                buttonTitle: "Restart",
                isBusy: false
            ) {
                YGHaptics.impact(.medium)
                state.restartAppNow()
            }
        } else if state.otaNeedsRespring {
            bannerStrip(
                icon: "checkmark.circle.fill",
                tint: YGTheme.accent,
                title: "Patches applied",
                subtitle: "Respring to finish applying system changes.",
                buttonTitle: "Respring",
                isBusy: false
            ) {
                YGHaptics.impact(.medium)
                state.otaNeedsRespring = false
                state.triggerRespring(withBackboard: false)
            }
        } else if state.status != nil, !state.isLoading, !state.pendingOtaPatches.isEmpty, state.otaZipAsset != nil, !state.hasPendingAppUpdate {
            bannerStrip(
                icon: "arrow.down.circle.fill",
                tint: YGTheme.accent,
                title: "\(state.pendingOtaPatches.count) patch update(s) ready",
                subtitle: state.isApplyingOta ? (state.otaStatusText ?? "Applying patches...") : "Install all latest system patches on-device.",
                buttonTitle: "Install",
                isBusy: state.isApplyingOta
            ) {
                YGHaptics.impact(.medium)
                state.applyOtaPatch(patchId: "all")
            }
        }
    }

    private func bannerStrip(
        icon: String,
        tint: Color,
        title: String,
        subtitle: String,
        buttonTitle: String,
        isBusy: Bool,
        action: @escaping () -> Void
    ) -> some View {
        HStack(spacing: 10) {
            Image(systemName: icon)
                .font(.title3)
                .foregroundColor(tint)
            VStack(alignment: .leading, spacing: 2) {
                Text(title)
                    .font(.caption.weight(.semibold))
                    .foregroundColor(YGTheme.primary)
                Text(subtitle)
                    .font(.caption2)
                    .foregroundColor(YGTheme.secondary)
                    .lineLimit(2)
            }
            Spacer(minLength: 6)
            if isBusy {
                ProgressView()
                    .tint(YGTheme.primary)
            } else {
                Button(buttonTitle, action: action)
                    .font(.caption.weight(.semibold))
                    .foregroundColor(.black)
                    .padding(.horizontal, 12)
                    .padding(.vertical, 6)
                    .background(YGTheme.primary)
                    .cornerRadius(8)
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .background(YGTheme.cardElevated)
        .overlay(Rectangle().frame(height: 0.5).foregroundColor(YGTheme.border), alignment: .bottom)
    }
}

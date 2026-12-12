import SwiftUI
import UIKit

@main
struct Yigitzra1nApp: App {
    @StateObject private var state = AppState()
    @Environment(\.scenePhase) private var scenePhase

    init() {
        let tabAppearance = UITabBarAppearance()
        tabAppearance.configureWithOpaqueBackground()
        tabAppearance.backgroundColor = UIColor.black
        UITabBar.appearance().standardAppearance = tabAppearance
        UITabBar.appearance().scrollEdgeAppearance = tabAppearance

        let navAppearance = UINavigationBarAppearance()
        navAppearance.configureWithOpaqueBackground()
        navAppearance.backgroundColor = UIColor.black
        navAppearance.titleTextAttributes = [.foregroundColor: UIColor.white]
        navAppearance.largeTitleTextAttributes = [.foregroundColor: UIColor.white]
        UINavigationBar.appearance().standardAppearance = navAppearance
        UINavigationBar.appearance().scrollEdgeAppearance = navAppearance
    }

    var body: some Scene {
        WindowGroup {
            VStack(spacing: 0) {
                if state.otaNeedsRespring {
                    HStack(spacing: 10) {
                        Image(systemName: "arrow.triangle.2.circlepath.circle.fill")
                            .font(.title3)
                            .foregroundColor(YGTheme.accent)
                        VStack(alignment: .leading, spacing: 2) {
                            Text("Patches applied")
                                .font(.caption.weight(.semibold))
                                .foregroundColor(YGTheme.primary)
                            Text("Respring to finish applying system changes.")
                                .font(.caption2)
                                .foregroundColor(YGTheme.secondary)
                        }
                        Spacer(minLength: 6)
                        Button("Respring") {
                            state.otaNeedsRespring = false
                            state.triggerRespring(withBackboard: false)
                        }
                        .font(.caption.weight(.semibold))
                        .foregroundColor(.black)
                        .padding(.horizontal, 12)
                        .padding(.vertical, 6)
                        .background(YGTheme.primary)
                        .cornerRadius(8)
                    }
                    .padding(.horizontal, 14)
                    .padding(.vertical, 9)
                    .background(YGTheme.card)
                    .overlay(Rectangle().frame(height: 1).foregroundColor(YGTheme.border), alignment: .bottom)
                } else if !state.pendingOtaPatches.isEmpty, state.otaZipAsset != nil {
                    HStack(spacing: 10) {
                        Image(systemName: "arrow.down.circle.fill")
                            .font(.title3)
                            .foregroundColor(YGTheme.accent)
                        VStack(alignment: .leading, spacing: 2) {
                            Text("New patches available (\(state.pendingOtaPatches.count))")
                                .font(.caption.weight(.semibold))
                                .foregroundColor(YGTheme.primary)
                            Text(state.isApplyingOta ? (state.otaStatusText ?? "Applying patches...") : "Would you like to apply the latest patches now?")
                                .font(.caption2)
                                .foregroundColor(YGTheme.secondary)
                                .lineLimit(2)
                        }
                        Spacer(minLength: 6)
                        if state.isApplyingOta {
                            ProgressView()
                                .tint(YGTheme.primary)
                        } else {
                            Button("Apply") {
                                state.applyOtaPatch(patchId: "all")
                            }
                            .font(.caption.weight(.semibold))
                            .foregroundColor(.black)
                            .padding(.horizontal, 12)
                            .padding(.vertical, 6)
                            .background(YGTheme.primary)
                            .cornerRadius(8)
                        }
                    }
                    .padding(.horizontal, 14)
                    .padding(.vertical, 9)
                    .background(YGTheme.card)
                    .overlay(Rectangle().frame(height: 1).foregroundColor(YGTheme.border), alignment: .bottom)
                }

                TabView {
                    FeaturesView()
                        .tabItem {
                            Label("Features", systemImage: "slider.horizontal.3")
                        }

                    WallpapersView()
                        .tabItem {
                            Label("Wallpapers", systemImage: "photo.stack")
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
                    if state.status == nil && !state.isLoading {
                        state.refreshStatus()
                    }
                    state.checkForAutoUpdate(force: false)
                }
            }
            .alert("Update Installed", isPresented: $state.showRestartAlert) {
                Button("Restart Now") {
                    state.restartAppNow()
                }
                Button("Later", role: .cancel) {}
            } message: {
                Text("yigitzra1n \(state.pendingRestartVersion ?? "") has been installed. Restart the app now to apply the update?")
            }
        }
    }
}

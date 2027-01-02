import SwiftUI
import UIKit

@main
struct Yigitzra1nApp: App {
    @StateObject private var state = AppState()
    @Environment(\.scenePhase) private var scenePhase
    @AppStorage("yg_theme_mode") private var themeRaw: String = YGThemeMode.system.rawValue
    @AppStorage("yg_whats_new_seen_version") private var seenWhatsNewVersion: String = ""
    @State private var selectedTab: Int = 0
    @State private var showWhatsNew: Bool = false

    private var activeThemeMode: YGThemeMode {
        YGThemeMode(rawValue: themeRaw) ?? .system
    }

    var body: some Scene {
        WindowGroup {
            TabView(selection: $selectedTab) {
                tabContent(HomeView())
                    .tabItem {
                        Label(YGText.t("Ana Sayfa", "Home"), systemImage: "house")
                    }
                    .tag(0)

                tabContent(DeviceView())
                    .tabItem {
                        Label(YGText.t("Cihaz", "Device"), systemImage: "iphone")
                    }
                    .tag(1)

                tabContent(UpdatesView())
                    .tabItem {
                        Label(YGText.t("Güncellemeler", "Updates"), systemImage: "arrow.down.circle")
                    }
                    .badge(state.pendingOtaPatches.count + (state.hasPendingAppUpdate ? 1 : 0))
                    .tag(2)

                tabContent(MessagesView())
                    .tabItem {
                        Label(YGText.t("Mesajlar", "Messages"), systemImage: "bubble.left.and.bubble.right")
                    }
                    .tag(3)
            }
            .tint(YGTheme.accent)
            .preferredColorScheme(activeThemeMode.colorScheme)
            .environmentObject(state)
            .onAppear {
                if WhatsNewView.shouldPresent(appVersion: YIGITZRA1N_APP_VERSION, seenVersion: seenWhatsNewVersion) {
                    showWhatsNew = true
                }
                state.refreshStatus(force: true)
                state.checkBroadcastNotifications()
                DispatchQueue.main.asyncAfter(deadline: .now() + 1.2) {
                    state.checkForAutoUpdate(force: true)
                }
            }
            .sheet(isPresented: $showWhatsNew) {
                WhatsNewView {
                    seenWhatsNewVersion = WhatsNewView.targetVersion
                    showWhatsNew = false
                }
                .preferredColorScheme(activeThemeMode.colorScheme)
            }
            .onChange(of: selectedTab) { tab in
                state.isOnMessagesTab = (tab == 3)
                if tab == 3 {
                    state.latestUnreadReply = nil
                }
            }
            .onChange(of: state.shouldOpenMessagesTab) { shouldOpen in
                if shouldOpen {
                    selectedTab = 3
                    state.shouldOpenMessagesTab = false
                }
            }
            .onChange(of: state.status?.deviceClientId) { cid in
                if let cid = cid, !cid.isEmpty {
                    state.checkBroadcastNotifications()
                }
            }
            .onChange(of: scenePhase) { phase in
                if phase == .active {
                    state.refreshStatus(force: false)
                    state.checkForAutoUpdate(force: false)
                    state.checkBroadcastNotifications()
                }
            }
            .task {
                while !Task.isCancelled {
                    try? await Task.sleep(nanoseconds: 30_000_000_000)
                    if Task.isCancelled { break }
                    await MainActor.run {
                        if scenePhase == .active {
                            state.checkBroadcastNotifications()
                        }
                    }
                }
            }
            .alert(YGText.t("Güncelleme Kuruldu", "Update Installed"), isPresented: $state.showRestartAlert) {
                Button(YGText.t("Şimdi Yeniden Başlat", "Restart Now")) {
                    YGHaptics.impact(.medium)
                    state.restartAppNow()
                }
                Button(YGText.t("Sonra", "Later"), role: .cancel) {}
            } message: {
                Text(YGText.t(
                    "yigitzra1n \(state.pendingRestartVersion ?? "") sürümünü kurdum. Uygulamayı şimdi yeniden başlatayım mı?",
                    "I installed yigitzra1n \(state.pendingRestartVersion ?? ""). Restart the app now?"
                ))
            }
        }
    }

    @ViewBuilder
    private func tabContent<Content: View>(_ content: Content) -> some View {
        VStack(spacing: 0) {
            topActionBanner
            content
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    @ViewBuilder
    private var topActionBanner: some View {
        if let note = state.activeBroadcastNotification {
            noticeBanner(note)
        } else if let reply = state.latestUnreadReply, selectedTab != 3 {
            bannerStrip(
                icon: "bubble.left.and.bubble.right.fill",
                tint: YGTheme.accent,
                title: YGText.t("Yiğit'ten yeni mesaj", "New message from Yigit"),
                subtitle: reply.text.trimmingCharacters(in: .whitespacesAndNewlines),
                buttonTitle: YGText.t("Aç", "Open"),
                isBusy: false
            ) {
                YGHaptics.impact(.light)
                state.latestUnreadReply = nil
                selectedTab = 3
            }
        } else if let pending = state.pendingRestartVersion {
            bannerStrip(
                icon: "arrow.triangle.2.circlepath.circle.fill",
                tint: YGTheme.accent,
                title: YGText.t("Güncelleme hazır (\(pending))", "Update ready (\(pending))"),
                subtitle: YGText.t("Yamaları uygulamadan önce uygulamayı yeniden başlat.", "Restart the app before applying patches."),
                buttonTitle: YGText.t("Başlat", "Restart"),
                isBusy: false
            ) {
                YGHaptics.impact(.medium)
                state.restartAppNow()
            }
        } else if state.status?.needsAppStoreReboot == true {
            HStack(alignment: .top, spacing: 10) {
                Image(systemName: "arrow.clockwise.circle.fill")
                    .foregroundColor(YGTheme.warn)
                    .padding(.top, 2)
                VStack(alignment: .leading, spacing: 2) {
                    Text(YGText.t("App Store düzeltmesi için yeniden boot gerekli", "Reboot required for App Store fix"))
                        .font(.caption.weight(.semibold))
                    Text(YGText.t(
                        "Performans profilinin kapattığı App Store servisleri geri açıldı; indirmeler için cihazı bilgisayardan bir kez yeniden boot et.",
                        "Restored the App Store daemons disabled by the performance profile; tethered-boot once from your computer so downloads work."
                    ))
                    .font(.caption2)
                    .foregroundColor(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                }
                Spacer(minLength: 4)
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 8)
            .background(Color(uiColor: .secondarySystemGroupedBackground))
            .overlay(Divider(), alignment: .bottom)
        } else if state.otaNeedsRespring {
            bannerStrip(
                icon: "checkmark.circle.fill",
                tint: YGTheme.accent,
                title: YGText.t("Yamalar uygulandı", "Patches applied"),
                subtitle: YGText.t("Sistem değişiklikleri için respring yap.", "Respring to apply system changes."),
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
                title: YGText.t("\(state.pendingOtaPatches.count) yama hazır", "\(state.pendingOtaPatches.count) patch update(s) ready"),
                subtitle: state.isApplyingOta
                    ? (state.otaStatusText ?? YGText.t("Yamalar uygulanıyor...", "Applying patches..."))
                    : YGText.t("Son sistem yamalarını cihazda kur.", "Install the latest system patches on-device."),
                buttonTitle: YGText.t("Kur", "Install"),
                isBusy: state.isApplyingOta
            ) {
                YGHaptics.impact(.medium)
                state.applyOtaPatch(patchId: "all")
            }
        }
    }

    private func noticeBanner(_ note: BroadcastNotification) -> some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: "info.circle.fill")
                .foregroundColor(.blue)
                .padding(.top, 2)
            VStack(alignment: .leading, spacing: 2) {
                if !note.title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    Text(note.title)
                        .font(.caption.weight(.semibold))
                }
                Text(note.body)
                    .font(.caption)
                    .foregroundColor(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 6)
            Button {
                state.dismissBroadcastNotification(note)
            } label: {
                Image(systemName: "xmark")
                    .font(.caption.weight(.bold))
                    .foregroundColor(.secondary)
                    .frame(width: 32, height: 32)
            }
            .buttonStyle(.plain)
            .accessibilityLabel(YGText.t("Duyuruyu kapat", "Dismiss notice"))
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 8)
        .background(Color(uiColor: .secondarySystemGroupedBackground))
        .overlay(Divider(), alignment: .bottom)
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
                .foregroundColor(tint)
            VStack(alignment: .leading, spacing: 2) {
                Text(title)
                    .font(.caption.weight(.semibold))
                Text(subtitle)
                    .font(.caption2)
                    .foregroundColor(.secondary)
                    .lineLimit(2)
            }
            Spacer(minLength: 6)
            if isBusy {
                ProgressView()
            } else {
                Button(buttonTitle, action: action)
                    .buttonStyle(.borderedProminent)
                    .controlSize(.small)
                    .tint(YGTheme.accent)
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 8)
        .background(Color(uiColor: .secondarySystemGroupedBackground))
        .overlay(Divider(), alignment: .bottom)
    }
}

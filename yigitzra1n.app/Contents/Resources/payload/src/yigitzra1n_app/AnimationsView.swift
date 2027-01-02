import SwiftUI
import UIKit

struct AnimationsView: View {
    @EnvironmentObject var state: AppState

    var body: some View {
        Group {
            List {
                if let status = state.status, status.a10Supported, status.isIos26 {
                    Section {
                        Toggle(isOn: Binding(
                            get: { status.a10ReducedBlur },
                            set: {
                                let target: A10Profile = (status.a10Profile == .stock) ? .balanced : status.a10Profile
                                state.setPerformance(target, reducedBlur: $0)
                            }
                        )) {
                            Label(YGText.t("Liquid Glass Bulanıklığını Azalt", "Reduce Liquid Glass Blur"),
                                  systemImage: "circle.lefthalf.filled")
                        }
                        .tint(YGTheme.accent)
                        .disabled(state.savingPerformance || state.isApplying)
                    } header: {
                        Text(YGText.t("Liquid Glass", "Liquid Glass"))
                    } footer: {
                        Text(YGText.t("iOS 26 üzerinde GPU bulanıklık ölçeğini düşürür.", "Lowers GPU blur scale on iOS 26."))
                    }
                }

                Section {
                    Toggle(isOn: $state.tweaks.hideRespringLogo) {
                        Label(YGText.t("Respring Logosunu Gizle", "Hide Respring Logo"), systemImage: "eye.slash")
                    }
                    Toggle(isOn: $state.tweaks.neverBreadcrumb) {
                        Label(YGText.t("Uygulamaya Dön Çubuğunu Gizle", "Hide Back-to-App Breadcrumb"), systemImage: "arrow.uturn.backward")
                    }
                    Toggle(isOn: $state.tweaks.disableSecondsHand) {
                        Label(YGText.t("Saat Saniye İbresini Gizle", "Hide Clock Seconds Hand"), systemImage: "clock")
                    }
                    Toggle(isOn: $state.tweaks.visualizeTouches) {
                        Label(YGText.t("Dokunuşları Göster", "Visualize Touches"), systemImage: "dot.circle.and.hand.point.up.left.fill")
                    }
                    Toggle(isOn: $state.tweaks.metalHud) {
                        Label(YGText.t("Metal Performans HUD", "Metal Performance HUD"), systemImage: "gauge.medium")
                    }
                } header: {
                    Text(YGText.t("Arayüz ve Hareket", "Interface & Motion"))
                }
                .tint(YGTheme.accent)

                Section(YGText.t("Hareketler ve Ekran", "Gestures & Display")) {
                    Toggle(isOn: $state.tweaks.xGestures) {
                        Label(YGText.t("iPhone X Hareketleri", "iPhone X Gestures"), systemImage: "rectangle.bottomthird.inset.filled")
                    }
                    Toggle(isOn: $state.tweaks.alwaysOnDisplay) {
                        Label("Always-On Display", systemImage: "moon.stars")
                    }
                    Toggle(isOn: $state.tweaks.tapToWake) {
                        Label(YGText.t("Dokunarak Uyandır (Deneysel)", "Tap to Wake (Experimental)"), systemImage: "hand.tap")
                    }
                    Toggle(isOn: $state.tweaks.stageManager) {
                        Label(YGText.t("Stage Manager (Deneysel)", "Stage Manager (Experimental)"), systemImage: "squares.leading.rectangle")
                    }
                }
                .tint(YGTheme.accent)

                Section {
                    YGOwnerFooter()
                }
            }
            .listStyle(.insetGrouped)
            .navigationTitle(YGText.t("Animasyon", "Animations"))
            .safeAreaInset(edge: .bottom, spacing: 0) {
                YGApplyActionBar()
            }
        }
    }
}

/// Shared native bottom action bar shown only when tweaks have unsaved changes or reboot is needed.
struct YGApplyActionBar: View {
    @EnvironmentObject var state: AppState

    var body: some View {
        if state.needsUserspaceReboot || state.isRunningJbAction {
            if state.isA10Hardware && !state.isRunningJbAction {
                HStack(spacing: 10) {
                    Image(systemName: "cable.connector")
                        .foregroundColor(YGTheme.warn)
                    Text(YGText.t("Değişikliklerin uygulanması için bilgisayardan Tethered Boot çalıştır.", "Run Tethered Boot from your computer to apply changes."))
                        .font(.caption)
                    Spacer(minLength: 4)
                    Button(YGText.t("Tamam", "OK")) {
                        state.needsUserspaceReboot = false
                    }
                    .buttonStyle(.borderedProminent)
                    .controlSize(.small)
                }
                .padding(12)
                .background(Color(uiColor: .secondarySystemGroupedBackground))
            } else {
                HStack(spacing: 10) {
                    if !state.isRunningJbAction {
                        Button(YGText.t("Sonra", "Later")) {
                            state.needsUserspaceReboot = false
                        }
                        .buttonStyle(.bordered)
                    }
                    Button {
                        state.triggerUserspaceReboot()
                    } label: {
                        if state.isRunningJbAction {
                            ProgressView().frame(maxWidth: .infinity)
                        } else {
                            Text("Userspace Reboot").frame(maxWidth: .infinity)
                        }
                    }
                    .buttonStyle(.borderedProminent)
                    .disabled(state.isRunningJbAction)
                }
                .padding(12)
                .background(Color(uiColor: .secondarySystemGroupedBackground))
            }
        } else if state.hasUnsavedChanges || state.isApplying {
            HStack(spacing: 10) {
                Button(YGText.t("Vazgeç", "Discard")) {
                    state.tweaks = state.savedTweaks
                }
                .buttonStyle(.bordered)
                .disabled(state.isApplying)

                Button {
                    YGHaptics.impact(.medium)
                    state.applyChanges(respringAfter: true)
                } label: {
                    if state.isApplying {
                        ProgressView().frame(maxWidth: .infinity)
                    } else {
                        Text(state.needsBackboardRestart
                             ? YGText.t("Uygula ve Yeniden Başlat", "Apply & Restart")
                             : YGText.t("Uygula ve Respring", "Apply & Respring"))
                            .frame(maxWidth: .infinity)
                    }
                }
                .buttonStyle(.borderedProminent)
                .tint(YGTheme.accent)
                .disabled(state.isApplying)
            }
            .padding(12)
            .background(Color(uiColor: .secondarySystemGroupedBackground))
        }
    }
}

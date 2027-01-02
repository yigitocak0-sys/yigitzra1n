import SwiftUI
import UIKit

enum YGTheme {
    static let bg = Color(uiColor: .systemGroupedBackground)
    static let card = Color(uiColor: .secondarySystemGroupedBackground)
    static let cardElevated = Color(uiColor: .tertiarySystemGroupedBackground)
    static let border = Color(uiColor: .separator)
    static let primary = Color.primary
    static let onPrimary = Color(uiColor: .systemBackground)
    static let secondary = Color.secondary
    static let accent = Color.primary
    static let blue = Color.primary
    static let indigo = Color.primary
    static let warn = Color.orange
    static let danger = Color.red
}

enum YGHaptics {
    static func impact(_ style: UIImpactFeedbackGenerator.FeedbackStyle = .light) {
        let gen = UIImpactFeedbackGenerator(style: style)
        gen.prepare()
        gen.impactOccurred()
    }

    static func notify(_ type: UINotificationFeedbackGenerator.FeedbackType) {
        let gen = UINotificationFeedbackGenerator()
        gen.prepare()
        gen.notificationOccurred(type)
    }
}

struct YGIconBadge: View {
    let systemName: String
    let color: Color

    var body: some View {
        Image(systemName: systemName)
            .font(.system(size: 16, weight: .medium))
            .foregroundColor(color)
            .frame(width: 24, height: 24, alignment: .center)
    }
}

struct YGRowLabel: View {
    let title: String
    let subtitle: String?
    let icon: String
    let color: Color

    init(_ title: String, subtitle: String? = nil, icon: String, color: Color) {
        self.title = title
        self.subtitle = subtitle
        self.icon = icon
        self.color = color
    }

    var body: some View {
        HStack(spacing: 11) {
            YGIconBadge(systemName: icon, color: color)
            VStack(alignment: .leading, spacing: 2) {
                Text(title)
                    .font(.subheadline.weight(.medium))
                if let sub = subtitle, !sub.isEmpty {
                    Text(sub)
                        .font(.caption2)
                        .foregroundColor(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .padding(.vertical, 2)
    }
}

struct FeaturesView: View {
    @EnvironmentObject var state: AppState
    @State private var showResetAlert = false
    @State private var showRemoveJbAlert = false
    @State private var showUserspaceRebootAlert = false

    private func dismissKeyboard() {
        UIApplication.shared.sendAction(#selector(UIResponder.resignFirstResponder), to: nil, from: nil, for: nil)
    }

    private var isDynamicIslandEnabled: Bool {
        [2556, 2796, 2622, 2868].contains(state.tweaks.dynamicIslandSubtype)
    }

    private var hasDynamicIsland: Binding<Bool> {
        Binding(
            get: { isDynamicIslandEnabled },
            set: { enabled in
                let isA10 = state.isA10Hardware
                withAnimation(.easeInOut(duration: 0.2)) {
                    if enabled {
                        state.tweaks.dynamicIslandSubtype = (isA10 && DevicePlatform.isPlusA10) ? 2796 : 2556
                        state.tweaks.fixDiCorners = true
                        state.tweaks.compactDi = true
                        state.tweaks.homeSafeArea = true
                        state.tweaks.statusBarStyle = "dynamic_split"
                    } else {
                        state.tweaks.dynamicIslandSubtype = 0
                        state.tweaks.fixDiCorners = false
                        state.tweaks.compactDi = false
                        state.tweaks.homeSafeArea = false
                        state.tweaks.statusBarStyle = ""
                    }
                }
            }
        )
    }

    var body: some View {
        Group {
            List {
                if let err = state.errorMessage {
                    Section {
                        Label(err, systemImage: "exclamationmark.triangle.fill")
                            .foregroundColor(.red)
                            .font(.footnote)
                    }
                }

                if let banner = state.infoBanner {
                    Section {
                        Label(banner, systemImage: "checkmark.circle.fill")
                            .foregroundColor(.primary)
                            .font(.footnote)
                    }
                }

                Section {
                    Toggle(isOn: hasDynamicIsland) {
                        Label("Dynamic Island", systemImage: "capsule.inset.filled")
                    }
                    if isDynamicIslandEnabled {
                        Picker(YGText.t("Profil", "Profile"), selection: $state.tweaks.dynamicIslandSubtype) {
                            Text("14 Pro / 15 Pro (2556)").tag(2556)
                            Text("14 Pro Max / 15 Pro Max (2796)").tag(2796)
                            if state.isA10Hardware {
                                Text("16 Pro (2622)").tag(2622)
                                Text("16 Pro Max (2868)").tag(2868)
                            }
                        }
                        Toggle(YGText.t("Köşe Yuvarlatma Düzeltmesi", "Corner Radius Fix"), isOn: $state.tweaks.fixDiCorners)
                        Toggle(YGText.t("Kompakt Ada", "Compact Island"), isOn: $state.tweaks.compactDi)
                        Toggle(YGText.t("Ana Ekran Üst Boşluğu", "Home Screen Top Inset"), isOn: $state.tweaks.homeSafeArea)
                        Toggle(YGText.t("Ekran Görüntüsünde Göster", "Show in Screenshots"), isOn: $state.tweaks.diInScreenshots)
                        Picker(YGText.t("Durum Çubuğu", "Status Bar"), selection: $state.tweaks.statusBarStyle) {
                            Text(YGText.t("Klasik", "Classic")).tag("")
                            Text("Dynamic Split").tag("dynamic_split")
                        }
                    }
                } header: {
                    Text("Dynamic Island")
                } footer: {
                    Text(YGText.t("Kapatıldığında klasik durum çubuğu otomatik geri yüklenir.", "Turning off Dynamic Island restores the classic status bar."))
                }
                .tint(YGTheme.accent)

                Section(YGText.t("Donanım ve Güç", "Hardware & Power")) {
                    if state.isA10Hardware {
                        Toggle(isOn: $state.tweaks.chargeLimit) {
                            Label(YGText.t("Şarj Sınırı (80–95%)", "Charge Limit (80–95%)"), systemImage: "battery.75percent")
                        }
                        Toggle(isOn: $state.tweaks.bootChime) {
                            Label(YGText.t("Açılış / Kapanış Sesi", "Boot / Shutdown Chime"), systemImage: "speaker.wave.2")
                        }
                        Toggle(isOn: $state.tweaks.actionButton) {
                            Label(YGText.t("Eylem Düğmesi Menüsü", "Action Button Menu"), systemImage: "button.vertical.left.press")
                        }
                    }

                    Toggle(isOn: $state.tweaks.ipadApps) {
                        Label(YGText.t("iPad Uygulamaları Desteği", "iPad Apps Support"), systemImage: "ipad")
                    }
                    Toggle(isOn: $state.tweaks.disableShutter) {
                        Label(YGText.t("Kamera Deklanşör Sesini Kapat", "Disable Camera Shutter Sound"), systemImage: "speaker.slash")
                    }
                    Toggle(isOn: $state.tweaks.dontDimOnAc) {
                        Label(YGText.t("Şarjda Ekranı Kısma", "Don't Dim Screen While Charging"), systemImage: "bolt")
                    }
                    Toggle(isOn: $state.tweaks.hideLowPowerAlerts) {
                        Label(YGText.t("Düşük Pil Uyarılarını Gizle", "Hide Low Battery Alerts"), systemImage: "battery.25")
                    }
                    Toggle(isOn: $state.tweaks.disableThermalThrottling) {
                        Label(YGText.t("Termal Kısıtlamayı Kapat", "Disable Thermal Throttling"), systemImage: "flame")
                    }
                    .tint(YGTheme.warn)
                }
                .tint(YGTheme.accent)

                Section(YGText.t("Durum Çubuğu ve Kilit Ekranı", "Status Bar & Lock Screen")) {
                    HStack {
                        Label(YGText.t("Kilit Alt Yazısı", "Lock Screen Footnote"), systemImage: "text.alignleft")
                        TextField(YGText.t("Kapalı", "Off"), text: $state.tweaks.lockscreenFootnote)
                            .multilineTextAlignment(.trailing)
                            .foregroundColor(.secondary)
                    }
                    HStack {
                        Label(YGText.t("Model Adı", "Model Name"), systemImage: "iphone")
                        TextField(state.tweaks.origModelName, text: $state.tweaks.modelName)
                            .multilineTextAlignment(.trailing)
                            .foregroundColor(.secondary)
                    }
                    Toggle(isOn: $state.tweaks.showBuildNumber) {
                        Label(YGText.t("Durum Çubuğunda Derleme No", "Show Build Number in Status Bar"), systemImage: "number")
                    }
                    if state.status?.hasSim == true {
                        Toggle(isOn: $state.tweaks.showRealCarrier) {
                            Label(YGText.t("Gerçek Operatör Adını Göster", "Show Real Carrier Name"), systemImage: "antenna.radiowaves.left.and.right")
                        }
                    }
                }
                .tint(YGTheme.accent)

                Section(YGText.t("Sistem", "System")) {
                    Toggle(isOn: $state.tweaks.disableOta) {
                        Label(YGText.t("Apple OTA Güncellemelerini Engelle", "Block Apple OTA Updates"), systemImage: "shield.lefthalf.filled")
                    }
                    Toggle(isOn: $state.tweaks.dontLockAfterRespring) {
                        Label(YGText.t("Respring Sonrası Kilitleme", "Don't Lock After Respring"), systemImage: "lock.open")
                    }
                }
                .tint(YGTheme.accent)

                Section(YGText.t("İşlemler", "Actions")) {
                    if state.status?.jbRemoved == true {
                        Button {
                            YGHaptics.impact(.medium)
                            state.restoreJailbreak()
                        } label: {
                            Label(YGText.t("Jailbreak Geri Yükle", "Restore Jailbreak"), systemImage: "arrow.uturn.up.circle")
                                .foregroundColor(YGTheme.accent)
                        }
                        .disabled(state.isApplying || state.isRunningJbAction || state.status?.jbStashReady == false)
                    } else {
                        Button(role: .destructive) {
                            YGHaptics.notify(.warning)
                            showRemoveJbAlert = true
                        } label: {
                            Label(YGText.t("Jailbreak Kaldır (Gizle)", "Remove (Hide) Jailbreak"), systemImage: "shield.slash")
                        }
                        .disabled(state.isApplying || state.isRunningJbAction)
                    }

                    if !state.isA10Hardware {
                        Button {
                            YGHaptics.impact(.medium)
                            showUserspaceRebootAlert = true
                        } label: {
                            Label("Userspace Reboot", systemImage: "power.circle")
                        }
                        .disabled(state.isApplying || state.isRunningJbAction)
                    }

                    Button(role: .destructive) {
                        YGHaptics.notify(.warning)
                        showResetAlert = true
                    } label: {
                        Label(YGText.t("Tüm Ayarları Varsayılana Sıfırla", "Reset All Settings to Defaults"), systemImage: "arrow.counterclockwise")
                    }
                }

                Section {
                    YGOwnerFooter()
                }
            }
            .listStyle(.insetGrouped)
            .scrollDismissesKeyboard(.interactively)
            .navigationTitle(YGText.t("Özellikler", "Features"))
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button {
                        YGHaptics.impact(.light)
                        state.refreshStatus(force: true)
                    } label: {
                        Image(systemName: "arrow.clockwise")
                    }
                    .accessibilityLabel(YGText.t("Yenile", "Refresh"))
                }
                ToolbarItemGroup(placement: .keyboard) {
                    Spacer()
                    Button(YGText.t("Bitti", "Done")) { dismissKeyboard() }
                }
            }
            .safeAreaInset(edge: .bottom, spacing: 0) {
                YGApplyActionBar()
            }
            .refreshable {
                state.refreshStatus(force: true)
            }
            .alert(YGText.t("Varsayılana Sıfırla", "Reset to Defaults"), isPresented: $showResetAlert) {
                Button(YGText.t("İptal", "Cancel"), role: .cancel) {}
                Button(YGText.t("Sıfırla ve Respring", "Reset & Respring"), role: .destructive) {
                    YGHaptics.notify(.warning)
                    state.resetAllAndRespring()
                }
            } message: {
                Text(YGText.t(
                    "Orijinal MobileGestalt yedeğini geri yükleyip tüm özel ayarları kaldıracağım.",
                    "I will restore the original MobileGestalt backup and remove all custom tweaks."
                ))
            }
            .alert(YGText.t("Jailbreak Kaldır", "Remove Jailbreak"), isPresented: $showRemoveJbAlert) {
                Button(YGText.t("İptal", "Cancel"), role: .cancel) {}
                Button(YGText.t("Kaldır", "Remove"), role: .destructive) {
                    YGHaptics.notify(.warning)
                    state.removeJailbreak()
                }
            } message: {
                Text(state.isA10Hardware
                     ? YGText.t("Sileo, ElleKit, /var/jb ve SSH gizlenecek; yigitzra1n çalışmaya devam edecek. Ardından bilgisayardan Tethered Boot çalıştır.", "Sileo, ElleKit, /var/jb, and SSH will be hidden while yigitzra1n keeps working. Run Tethered Boot from your computer afterward.")
                     : YGText.t("Sileo, ElleKit, /var/jb ve SSH gizlenecek; yigitzra1n çalışmaya devam edecek. Ardından Userspace Reboot çalıştır.", "Sileo, ElleKit, /var/jb, and SSH will be hidden while yigitzra1n keeps working. Run Userspace Reboot afterward."))
            }
            .alert("Userspace Reboot", isPresented: $showUserspaceRebootAlert) {
                Button(YGText.t("İptal", "Cancel"), role: .cancel) {}
                Button(YGText.t("Yeniden Başlat", "Restart")) {
                    YGHaptics.impact(.medium)
                    state.triggerUserspaceReboot()
                }
            } message: {
                Text(YGText.t("Çekirdeği kapatmadan launchd ve uygulamaları yeniden başlatacağım.", "I will restart launchd and apps without shutting down the kernel."))
            }
        }
    }
}

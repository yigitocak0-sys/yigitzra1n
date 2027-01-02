import SwiftUI
import UIKit

struct PerformanceView: View {
    @EnvironmentObject var state: AppState
    @State private var showUserspaceRebootAlert = false
    @State private var isRunningUICache = false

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
                            .foregroundColor(YGTheme.accent)
                            .font(.footnote)
                    }
                }

                if let status = state.status {
                    Section {
                        LabeledContent("Model", value: "\(status.deviceDisplayName) (\(status.board))")
                        LabeledContent(YGText.t("Sürüm", "Version"), value: "iOS \(status.iosVersion) (\(status.buildVersion))")
                        if let tel = status.telemetry {
                            if let temp = tel.temperatureC {
                                LabeledContent(YGText.t("Sıcaklık", "Temperature"), value: String(format: "%.1f °C", temp))
                            }
                            if let cap = tel.currentCapacity {
                                let charge = (tel.isCharging == true) ? YGText.t(" (Şarjda)", " (Charging)") : ""
                                LabeledContent(YGText.t("Pil", "Battery"), value: YGText.t("%\(cap)\(charge)", "\(cap)%\(charge)"))
                            }
                            if let cyc = tel.cycleCount {
                                LabeledContent(YGText.t("Şarj Döngüsü", "Cycle Count"), value: "\(cyc)")
                            }
                            if let mv = tel.voltageMv {
                                LabeledContent(YGText.t("Voltaj", "Voltage"), value: "\(mv) mV")
                            }
                            if let ma = tel.instantAmperageMa {
                                LabeledContent(YGText.t("Akım", "Current"), value: "\(ma) mA")
                            }
                            if let jt = tel.jetsamTuned {
                                LabeledContent(YGText.t("Jetsam Ayarı", "Jetsam Tuning"), value: jt ? YGText.t("Aktif", "Active") : YGText.t("Varsayılan", "Default"))
                            }
                            if let ek = tel.ellekitLoaded {
                                LabeledContent("ElleKit", value: ek ? YGText.t("Yüklü", "Loaded") : YGText.t("Kapalı", "Inactive"))
                            }
                        }
                    } header: {
                        Text(YGText.t("Canlı Sistem", "Live System"))
                    }

                    if status.a10Supported {
                        let enabled = status.a10Profile != .stock
                        Section {
                            Toggle(isOn: Binding(
                                get: { enabled },
                                set: { state.setPerformance($0 ? .balanced : .stock, reducedBlur: status.isIos26 && $0) }
                            )) {
                                Label(YGText.t("A10 Performans Paketi", "A10 Performance Boost"), systemImage: "speedometer")
                            }
                            .tint(YGTheme.accent)

                            if enabled {
                                Picker(YGText.t("Profil", "Profile"), selection: Binding(
                                    get: { status.a10Profile },
                                    set: { state.setPerformance($0, reducedBlur: status.isIos26 && status.a10ReducedBlur) }
                                )) {
                                    Text(YGText.t("Dengeli", "Balanced")).tag(A10Profile.balanced)
                                    Text("Ultra").tag(A10Profile.ultra)
                                }
                                .pickerStyle(.segmented)

                                if status.isIos26 {
                                    Toggle(isOn: Binding(
                                        get: { status.a10ReducedBlur },
                                        set: { state.setPerformance(status.a10Profile, reducedBlur: $0) }
                                    )) {
                                        Label(YGText.t("Liquid Glass Bulanıklığını Azalt", "Reduce Liquid Glass Blur"),
                                              systemImage: "circle.lefthalf.filled")
                                    }
                                    .tint(YGTheme.accent)
                                }
                            }
                        } header: {
                            HStack {
                                Text(YGText.t("Optimizasyon", "Optimization"))
                                if state.savingPerformance {
                                    ProgressView().controlSize(.small)
                                }
                            }
                        } footer: {
                            Text(profileDescription(status.a10Profile))
                        }
                        .disabled(state.isApplying || state.isLoading || state.savingPerformance || state.isRunningJbAction)
                    } else {
                        Section(YGText.t("Optimizasyon", "Optimization")) {
                            Text(YGText.t(
                                "Bu cihazda A10 LaunchDaemon performans profili desteklenmiyor.",
                                "A10 LaunchDaemon performance profiles are not supported on this device."
                            ))
                            .font(.footnote)
                            .foregroundColor(.secondary)
                        }
                    }
                } else if state.isLoading {
                    Section {
                        HStack(spacing: 10) {
                            ProgressView()
                            Text(YGText.t("Cihaz bilgileri okunuyor...", "Reading device info..."))
                                .foregroundColor(.secondary)
                        }
                    }
                } else {
                    Section {
                        Button(YGText.t("Cihaz Bilgilerini Tekrar Yükle", "Reload Device Info")) {
                            state.refreshStatus(force: true)
                        }
                    }
                }

                Section(YGText.t("Hızlı İşlemler", "Quick Actions")) {
                    Button {
                        YGHaptics.impact(.medium)
                        state.triggerRespring(withBackboard: false)
                    } label: {
                        Label("Respring", systemImage: "arrow.clockwise")
                    }
                    .disabled(state.isApplying || state.isRunningJbAction || isRunningUICache)

                    Button {
                        guard !isRunningUICache else { return }
                        YGHaptics.impact(.medium)
                        isRunningUICache = true
                        state.errorMessage = nil
                        state.infoBanner = nil
                        DispatchQueue.global(qos: .userInitiated).async {
                            let res = HelperBridge.shared.runUICache()
                            DispatchQueue.main.async {
                                isRunningUICache = false
                                if res.ok {
                                    YGHaptics.notify(.success)
                                    state.infoBanner = YGText.t("UICache yenilendi.", "Icon cache refreshed.")
                                } else {
                                    YGHaptics.notify(.error)
                                    state.errorMessage = res.error ?? YGText.t("UICache yenilenemedi.", "Failed to refresh icon cache.")
                                }
                            }
                        }
                    } label: {
                        HStack {
                            Label(YGText.t("UICache Yenile", "Refresh UICache"), systemImage: "square.grid.2x2")
                            Spacer()
                            if isRunningUICache {
                                ProgressView()
                            }
                        }
                    }
                    .disabled(state.isApplying || state.isRunningJbAction || isRunningUICache)

                    if !state.isA10Hardware {
                        Button {
                            YGHaptics.impact(.medium)
                            showUserspaceRebootAlert = true
                        } label: {
                            Label("Userspace Reboot", systemImage: "power.circle")
                        }
                        .disabled(state.isApplying || state.isRunningJbAction || isRunningUICache)
                    }
                }

                Section {
                    YGOwnerFooter()
                }
            }
            .listStyle(.insetGrouped)
            .navigationTitle(YGText.t("Performans", "Performance"))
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
            }
            .refreshable {
                state.refreshStatus(force: true)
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

    private func profileDescription(_ profile: A10Profile) -> String {
        switch profile {
        case .stock:
            return YGText.t(
                "Tüm Apple servisleri varsayılan halinde. Değişikliklerin tam etkili olması için tethered boot gerekir.",
                "All Apple services run at stock defaults. A tethered boot is required for full effect."
            )
        case .balanced:
            return YGText.t(
                "Dengeli: telemetri, reklam, çökme döngüsü yapan servisler ve A10'da gereksiz AI servislerini kapatır. Apple ID, iCloud, App Store, Arama, SMS, Kamera ve Siri korunur. Tam etki için bir kez tethered boot gerekir.",
                "Balanced: disables telemetry, ad tracking, crash-looping services, and unused AI daemons on A10. Calls, SMS, Camera, notifications, Sileo, iCloud, and App Store stay intact. Run Tethered Boot once for full effect."
            )
        case .ultra:
            return YGText.t(
                "Ultra: Dengeli'ye ek olarak fotoğraf/medya analizi, kullanım takibi, bazı Spotlight indeksleme ve öneri servislerini durdurur. Orijinal dosyalar .ygr.orig yedeğiyle korunur. Tam etki için bir kez tethered boot gerekir.",
                "Ultra: adds photo/media analysis, usage tracking, Fitness+ background services, and extra Spotlight/suggestion daemons on top of Balanced. Originals are preserved in .ygr.orig backups. Run Tethered Boot once for full effect."
            )
        }
    }
}

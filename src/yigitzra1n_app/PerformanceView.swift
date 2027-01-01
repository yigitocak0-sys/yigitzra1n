import SwiftUI
import UIKit

struct PerformanceView: View {
    @EnvironmentObject var state: AppState
    @State private var showUserspaceRebootAlert = false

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
                        LabeledContent("Sürüm", value: "iOS \(status.iosVersion) (\(status.buildVersion))")
                        if let tel = status.telemetry {
                            if let temp = tel.temperatureC {
                                LabeledContent("Sıcaklık", value: String(format: "%.1f °C", temp))
                            }
                            if let cap = tel.currentCapacity {
                                let charge = (tel.isCharging == true) ? " (Şarjda)" : ""
                                LabeledContent("Pil", value: "%\(cap)\(charge)")
                            }
                            if let cyc = tel.cycleCount {
                                LabeledContent("Şarj Döngüsü", value: "\(cyc)")
                            }
                            if let mv = tel.voltageMv {
                                LabeledContent("Voltaj", value: "\(mv) mV")
                            }
                            if let ma = tel.instantAmperageMa {
                                LabeledContent("Akım", value: "\(ma) mA")
                            }
                            if let jt = tel.jetsamTuned {
                                LabeledContent("Jetsam Ayarı", value: jt ? "Aktif" : "Varsayılan")
                            }
                            if let ek = tel.ellekitLoaded {
                                LabeledContent("ElleKit", value: ek ? "Yüklü" : "Kapalı")
                            }
                        }
                    } header: {
                        Text("Canlı Sistem")
                    }

                    if status.a10Supported {
                        let enabled = status.a10Profile != .stock
                        Section {
                            Toggle(isOn: Binding(
                                get: { enabled },
                                set: { state.setPerformance($0 ? .balanced : .stock, reducedBlur: $0) }
                            )) {
                                Label("A10 Performans Paketi", systemImage: "speedometer")
                            }
                            .tint(YGTheme.accent)

                            if enabled {
                                Picker("Profil", selection: Binding(
                                    get: { status.a10Profile },
                                    set: { state.setPerformance($0, reducedBlur: status.a10ReducedBlur) }
                                )) {
                                    Text("Balanced").tag(A10Profile.balanced)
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
                                Text("Optimizasyon")
                                if state.savingPerformance {
                                    ProgressView().controlSize(.small)
                                }
                            }
                        } footer: {
                            Text(profileDescription(status.a10Profile))
                        }
                        .disabled(state.isApplying || state.isLoading || state.savingPerformance || state.isRunningJbAction)
                    } else {
                        Section("Optimizasyon") {
                            Text("Bu cihazda A10 LaunchDaemon performans profili desteklenmiyor.")
                                .font(.footnote)
                                .foregroundColor(.secondary)
                        }
                    }
                } else if state.isLoading {
                    Section {
                        HStack(spacing: 10) {
                            ProgressView()
                            Text("Cihaz bilgileri okunuyor...")
                                .foregroundColor(.secondary)
                        }
                    }
                } else {
                    Section {
                        Button("Cihaz Bilgilerini Tekrar Yükle") {
                            state.refreshStatus(force: true)
                        }
                    }
                }

                Section("Hızlı İşlemler") {
                    Button {
                        YGHaptics.impact(.medium)
                        state.triggerRespring(withBackboard: false)
                    } label: {
                        Label("Respring", systemImage: "arrow.clockwise")
                    }
                    .disabled(state.isApplying || state.isRunningJbAction)

                    Button {
                        YGHaptics.impact(.medium)
                        DispatchQueue.global(qos: .userInitiated).async {
                            let res = HelperBridge.shared.runUICache()
                            DispatchQueue.main.async {
                                if res.ok {
                                    state.infoBanner = "UICache yenilendi."
                                } else {
                                    state.errorMessage = res.error ?? "UICache yenilenemedi."
                                }
                            }
                        }
                    } label: {
                        Label("UICache Yenile", systemImage: "square.grid.2x2")
                    }
                    .disabled(state.isApplying || state.isRunningJbAction)

                    if !state.isA10Ios18 {
                        Button {
                            YGHaptics.impact(.medium)
                            showUserspaceRebootAlert = true
                        } label: {
                            Label("Userspace Reboot", systemImage: "power.circle")
                        }
                        .disabled(state.isApplying || state.isRunningJbAction)
                    }
                }

                Section {
                    YGOwnerFooter()
                }
            }
            .listStyle(.insetGrouped)
            .navigationTitle("Performans")
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button {
                        YGHaptics.impact(.light)
                        state.refreshStatus(force: true)
                    } label: {
                        Image(systemName: "arrow.clockwise")
                    }
                    .accessibilityLabel("Yenile")
                }
            }
            .refreshable {
                state.refreshStatus(force: true)
            }
            .alert("Userspace Reboot", isPresented: $showUserspaceRebootAlert) {
                Button("İptal", role: .cancel) {}
                Button("Yeniden Başlat") {
                    YGHaptics.impact(.medium)
                    state.triggerUserspaceReboot()
                }
            } message: {
                Text("Çekirdeği kapatmadan launchd ve uygulamaları yeniden başlatacağım.")
            }
        }
    }

    private func profileDescription(_ profile: A10Profile) -> String {
        switch profile {
        case .stock:
            return "Tüm Apple servisleri varsayılan halinde. Kapatıp açmak için tethered boot gerekir."
        case .balanced:
            return "Balanced: telemetri, reklam, analiz ve A10'da gereksiz AI servislerini kapatır. Apple ID, iCloud, App Store, Arama, Kamera ve Siri korunur. Tam etki için bir kez tethered boot gerekir."
        case .ultra:
            return "Ultra: Balanced'a ek olarak fotoğraf/medya analizi, bazı Spotlight indeksleme ve öneri servislerini durdurur. Orijinal dosyalar .ygr.orig yedeğiyle korunur. Tam etki için bir kez tethered boot gerekir."
        }
    }
}

import SwiftUI
import UIKit

struct MyDataView: View {
    @EnvironmentObject var state: AppState
    @State private var copiedId = false
    @State private var copiedJson = false

    private var payloadSnapshot: String {
        guard let st = state.status else {
            return "{}"
        }
        var dict: [String: Any] = [
            "client_id": st.deviceClientId,
            "product_type": st.productType,
            "board": st.board,
            "ios_version": st.iosVersion,
            "build_version": st.buildVersion,
            "app_version": YIGITZRA1N_APP_VERSION,
            "a10_profile": st.a10Profile.rawValue,
            "a10_reduced_blur": st.a10ReducedBlur,
            "has_sim": st.hasSim ?? false,
            "jb_removed": st.jbRemoved ?? false,
            "installed_patches": st.installedPatches ?? [:]
        ]
        if let tel = st.telemetry {
            var t: [String: Any] = [:]
            if let v = tel.temperatureC { t["temperature_c"] = v }
            if let v = tel.currentCapacity { t["current_capacity"] = v }
            if let v = tel.cycleCount { t["cycle_count"] = v }
            if let v = tel.voltageMv { t["voltage_mv"] = v }
            if let v = tel.instantAmperageMa { t["instant_amperage_ma"] = v }
            if let v = tel.isCharging { t["is_charging"] = v }
            if let v = tel.jetsamTuned { t["jetsam_tuned"] = v }
            if let v = tel.ellekitLoaded { t["ellekit_loaded"] = v }
            dict["telemetry"] = t
        }
        if let data = try? JSONSerialization.data(withJSONObject: dict, options: [.prettyPrinted, .sortedKeys]),
           let text = String(data: data, encoding: .utf8) {
            return text
        }
        return "{}"
    }

    var body: some View {
        Group {
            List {
                Section {
                    if let st = state.status {
                        LabeledContent(YGText.t("İstemci ID", "Client ID")) {
                            HStack(spacing: 6) {
                                Text(st.deviceClientId)
                                    .font(.caption.monospaced())
                                    .lineLimit(1)
                                    .truncationMode(.middle)
                                Button {
                                    UIPasteboard.general.string = st.deviceClientId
                                    YGHaptics.impact(.light)
                                    copiedId = true
                                    DispatchQueue.main.asyncAfter(deadline: .now() + 1.6) {
                                        copiedId = false
                                    }
                                } label: {
                                    Image(systemName: copiedId ? "checkmark" : "doc.on.doc")
                                        .font(.caption)
                                }
                                .buttonStyle(.plain)
                            }
                        }
                        LabeledContent("Model", value: "\(st.productType) · \(st.board)")
                        LabeledContent("iOS", value: "\(st.iosVersion) (\(st.buildVersion))")
                        LabeledContent(YGText.t("Uygulama", "App"), value: "v\(YIGITZRA1N_APP_VERSION)")
                        LabeledContent(YGText.t("Performans Profili", "Performance Profile"), value: st.a10Profile.rawValue.capitalized)
                        LabeledContent(YGText.t("Kurulu Yama Sayısı", "Installed Patches"), value: "\(st.installedPatches?.count ?? 0)")
                        if let temp = st.telemetry?.temperatureC {
                            LabeledContent(YGText.t("Pil Sıcaklığı", "Battery Temp"), value: String(format: "%.1f °C", temp))
                        }
                        if let cyc = st.telemetry?.cycleCount {
                            LabeledContent(YGText.t("Pil Döngüsü", "Cycle Count"), value: "\(cyc)")
                        }
                    } else {
                        Text(YGText.t("Cihaz verisi henüz yüklenmedi.", "Device data has not loaded yet."))
                            .foregroundColor(.secondary)
                    }
                } header: {
                    Text(YGText.t("Bana Ulaşan Teknik Veriler", "Technical Data Sent to Me"))
                } footer: {
                    Text(YGText.t(
                        "Sunucuma yalnızca hata ayıklama, sürüm takibi ve donanım uyumluluğu için yukarıdaki anonim teknik alanlar ulaşır.",
                        "Only the anonymous technical fields above reach my server for debugging, version tracking, and hardware compatibility."
                    ))
                }

                Section {
                    Label(YGText.t("Apple ID ve iCloud hesabı", "Apple ID and iCloud account"), systemImage: "xmark.shield")
                    Label(YGText.t("Parolalar ve Anahtar Zinciri", "Passwords and Keychain"), systemImage: "xmark.shield")
                    Label(YGText.t("Fotoğraflar, videolar ve dosyalar", "Photos, videos, and files"), systemImage: "xmark.shield")
                    Label(YGText.t("Mesajlar, aramalar ve rehber", "Messages, calls, and contacts"), systemImage: "xmark.shield")
                    Label(YGText.t("Konum bilgisi ve Safari geçmişi", "Location data and Safari history"), systemImage: "xmark.shield")
                } header: {
                    Text(YGText.t("Asla Toplamadığım Veriler", "Data I Never Collect"))
                }
                .foregroundColor(.secondary)

                if let patches = state.status?.installedPatches, !patches.isEmpty {
                    Section(YGText.t("Kurulu Yama Sürümleri", "Installed Patch Versions")) {
                        ForEach(patches.keys.sorted(), id: \.self) { key in
                            LabeledContent(state.localizedPatchTitle(for: key), value: patches[key] ?? "")
                                .font(.caption)
                        }
                    }
                }

                Section {
                    Text(payloadSnapshot)
                        .font(.caption2.monospaced())
                        .textSelection(.enabled)
                        .foregroundColor(.secondary)
                        .padding(.vertical, 4)

                    Button {
                        UIPasteboard.general.string = payloadSnapshot
                        YGHaptics.impact(.light)
                        copiedJson = true
                        DispatchQueue.main.asyncAfter(deadline: .now() + 1.6) {
                            copiedJson = false
                        }
                    } label: {
                        Label(copiedJson ? YGText.t("Kopyalandı", "Copied") : YGText.t("JSON Özetini Kopyala", "Copy JSON Snapshot"),
                              systemImage: copiedJson ? "checkmark" : "doc.on.doc")
                    }
                } header: {
                    Text(YGText.t("Ham Teknik Özet (JSON)", "Raw Technical Snapshot (JSON)"))
                }

                Section {
                    YGOwnerFooter()
                }
            }
            .listStyle(.insetGrouped)
            .navigationTitle(YGText.t("Verilerim", "My Data"))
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
        }
    }
}

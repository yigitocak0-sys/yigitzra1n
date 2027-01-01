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
                        LabeledContent("İstemci ID") {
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
                        LabeledContent("Uygulama", value: "v\(YIGITZRA1N_APP_VERSION)")
                        LabeledContent("Performans Profili", value: st.a10Profile.rawValue.capitalized)
                        LabeledContent("Kurulu Yama Sayısı", value: "\(st.installedPatches?.count ?? 0)")
                        if let temp = st.telemetry?.temperatureC {
                            LabeledContent("Pil Sıcaklığı", value: String(format: "%.1f °C", temp))
                        }
                        if let cyc = st.telemetry?.cycleCount {
                            LabeledContent("Pil Döngüsü", value: "\(cyc)")
                        }
                    } else {
                        Text("Cihaz verisi henüz yüklenmedi.")
                            .foregroundColor(.secondary)
                    }
                } header: {
                    Text("Bana Ulaşan Teknik Veriler")
                } footer: {
                    Text("Sunucuma yalnızca hata ayıklama, sürüm takibi ve donanım uyumluluğu için yukarıdaki anonim teknik alanlar ulaşır.")
                }

                Section {
                    Label("Apple ID ve iCloud hesabı", systemImage: "xmark.shield")
                    Label("Parolalar ve Anahtar Zinciri", systemImage: "xmark.shield")
                    Label("Fotoğraflar, videolar ve dosyalar", systemImage: "xmark.shield")
                    Label("Mesajlar, aramalar ve rehber", systemImage: "xmark.shield")
                    Label("Konum bilgisi ve Safari geçmişi", systemImage: "xmark.shield")
                } header: {
                    Text("Asla Toplamadığım Veriler")
                }
                .foregroundColor(.secondary)

                if let patches = state.status?.installedPatches, !patches.isEmpty {
                    Section("Kurulu Yama Sürümleri") {
                        ForEach(patches.keys.sorted(), id: \.self) { key in
                            LabeledContent(key, value: patches[key] ?? "")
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
                        Label(copiedJson ? "Kopyalandı" : "JSON Özetini Kopyala",
                              systemImage: copiedJson ? "checkmark" : "doc.on.doc")
                    }
                } header: {
                    Text("Ham Teknik Özet (JSON)")
                }

                Section {
                    YGOwnerFooter()
                }
            }
            .listStyle(.insetGrouped)
            .navigationTitle("Verilerim")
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
        }
    }
}

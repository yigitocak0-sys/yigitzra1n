import SwiftUI
import UIKit

struct DeviceView: View {
    @EnvironmentObject var state: AppState
    @State private var wifiSSHBusy: Bool = false
    @State private var showPasswordSheet: Bool = false
    @State private var newPassword: String = ""
    @State private var confirmPassword: String = ""
    @State private var passwordBusy: Bool = false
    @State private var passwordError: String? = nil
    @State private var securityBanner: String? = nil
    @State private var securityError: String? = nil
    @State private var actionBusy: String? = nil
    @State private var actionStatus: String? = nil
    @State private var actionError: String? = nil
    @State private var showRebootAlert: Bool = false

    private func chargePercent(_ tel: HardwareTelemetry) -> Int? {
        guard let current = tel.currentCapacity, current >= 0 else { return nil }
        if current <= 100 { return current }
        guard let nominal = tel.nominalCapacity, nominal > 100, current <= nominal else { return nil }
        return Int((Double(current) / Double(nominal) * 100).rounded())
    }

    private func powerWatts(tel: HardwareTelemetry) -> String? {
        guard let mv = tel.voltageMv, let ma = tel.instantAmperageMa else { return nil }
        let w = (Double(mv) * Double(ma)) / 1_000_000.0
        return String(format: "%+.1f W", w)
    }

    private func chargeBarColor(level: Int, charging: Bool) -> Color {
        if charging { return YGTheme.accent }
        if level <= 20 { return YGTheme.danger }
        if level <= 35 { return YGTheme.warn }
        return YGTheme.primary
    }

    private func subsystemBadge(_ active: Bool?, activeText: String? = nil, missingText: String? = nil) -> (String, Color) {
        let act = activeText ?? YGText.t("Aktif", "Active")
        let mis = missingText ?? YGText.t("Eksik", "Missing")
        guard let ok = active else { return (YGText.t("Bilinmiyor", "Unknown"), YGTheme.secondary) }
        return ok ? (act, YGTheme.accent) : (mis, YGTheme.warn)
    }

    private func openSileo() {
        YGHaptics.impact(.light)
        actionError = nil
        actionStatus = nil
        guard let url = URL(string: "sileo://") else {
            actionError = YGText.t("Geçersiz Sileo bağlantısı.", "Invalid Sileo URL scheme.")
            return
        }
        UIApplication.shared.open(url, options: [:]) { opened in
            DispatchQueue.main.async {
                if !opened {
                    self.actionError = YGText.t("Sileo açılamadı. Simgesi görünmüyorsa UICache çalıştır.", "Sileo could not be opened. Run UICache if its icon is missing.")
                }
            }
        }
    }

    private func runUICacheAction() {
        guard actionBusy == nil else { return }
        YGHaptics.impact(.medium)
        actionBusy = "uicache"
        actionError = nil
        actionStatus = nil
        DispatchQueue.global(qos: .userInitiated).async {
            let res = HelperBridge.shared.runUICache()
            DispatchQueue.main.async {
                actionBusy = nil
                if res.ok {
                    YGHaptics.notify(.success)
                    actionStatus = YGText.t("Simge önbelleği yenilendi.", "Icon cache rebuilt.")
                } else {
                    YGHaptics.notify(.error)
                    actionError = res.error ?? YGText.t("UICache başarısız.", "UICache failed.")
                }
            }
        }
    }

    private func triggerReboot() {
        guard actionBusy == nil else { return }
        YGHaptics.notify(.warning)
        actionBusy = "reboot"
        actionError = nil
        actionStatus = YGText.t("Cihaz yeniden başlatılıyor...", "Rebooting device...")
        DispatchQueue.global(qos: .userInitiated).async {
            let res = HelperBridge.shared.rebootDevice()
            DispatchQueue.main.async {
                if !res.ok {
                    actionBusy = nil
                    actionStatus = nil
                    actionError = res.error ?? YGText.t("Yeniden başlatma komutu başarısız.", "Reboot command failed.")
                }
            }
        }
    }

    var body: some View {
        NavigationStack {
            List {
                Section {
                    YGBrandHeader(
                        status: state.status,
                        isLoading: state.isLoading,
                        compact: true
                    ) {
                        state.refreshStatus(force: true)
                    }
                    .listRowInsets(EdgeInsets(top: 4, leading: 0, bottom: 4, trailing: 0))
                    .listRowBackground(Color.clear)
                }

                if let st = state.status {
                    if let tel = st.telemetry {
                        let percent = chargePercent(tel)
                        Section {
                            VStack(alignment: .leading, spacing: 14) {
                                HStack(alignment: .firstTextBaseline) {
                                    if let cur = percent {
                                        Text("\(cur)%")
                                            .font(.system(size: 38, weight: .semibold, design: .monospaced))
                                            .foregroundColor(YGTheme.primary)
                                    } else {
                                        Text("--%")
                                            .font(.system(size: 38, weight: .semibold, design: .monospaced))
                                            .foregroundColor(YGTheme.secondary)
                                    }

                                    Spacer()

                                    if let charging = tel.isCharging, let ext = tel.externalConnected {
                                        let label = charging
                                            ? YGText.t("Şarj Oluyor", "Charging")
                                            : (ext ? YGText.t("Güce Bağlı", "Plugged In") : YGText.t("Pilde", "On Battery"))
                                        let icon = charging ? "bolt.fill" : (ext ? "powerplug.fill" : "battery.100")
                                        Label(label, systemImage: icon)
                                            .font(.caption.weight(.semibold))
                                            .foregroundColor(charging ? YGTheme.accent : YGTheme.secondary)
                                            .padding(.horizontal, 10)
                                            .padding(.vertical, 5)
                                            .background(Color(uiColor: .tertiarySystemFill))
                                            .clipShape(Capsule())
                                    }
                                }

                                if let level = percent {
                                    GeometryReader { geo in
                                        ZStack(alignment: .leading) {
                                            Capsule()
                                                .fill(Color(uiColor: .tertiarySystemFill))
                                            Capsule()
                                                .fill(chargeBarColor(level: level, charging: tel.isCharging == true))
                                                .frame(width: geo.size.width * CGFloat(level) / 100.0)
                                        }
                                    }
                                    .frame(height: 6)
                                }

                                Divider()
                                    .background(YGTheme.border)

                                HStack(spacing: 0) {
                                    metricTile(
                                        title: YGText.t("Sağlık", "Health"),
                                        value: tel.batteryHealthPercent.map { "\($0)%" } ?? "N/A",
                                        valueColor: (tel.batteryHealthPercent ?? 100) < 80 ? YGTheme.warn : YGTheme.primary
                                    )
                                    metricDivider
                                    metricTile(
                                        title: YGText.t("Sıcaklık", "Temp"),
                                        value: tel.temperatureC.map { String(format: "%.1f °C", $0) } ?? "N/A",
                                        valueColor: (tel.temperatureC ?? 0) >= 40.0 ? YGTheme.warn : YGTheme.primary
                                    )
                                    metricDivider
                                    metricTile(
                                        title: YGText.t("Güç", "Power"),
                                        value: powerWatts(tel: tel) ?? "N/A",
                                        valueColor: (tel.instantAmperageMa ?? 0) > 0 ? YGTheme.accent : YGTheme.primary
                                    )
                                }
                            }
                            .padding(.vertical, 6)
                            .listRowBackground(YGTheme.card)
                        } header: {
                            Text(YGText.t("Pil Özeti", "Battery Overview"))
                        }

                        Section(YGText.t("Pil Telemetrisi", "Battery Telemetry")) {
                            if let nom = tel.nominalCapacity, let des = tel.designCapacity {
                                rowItem(YGText.t("Kapasite", "Capacity"), "\(nom) / \(des) mAh", icon: "battery.100.bolt", color: YGTheme.accent)
                            } else {
                                rowItem(YGText.t("Kapasite", "Capacity"), YGText.t("Okunamadı", "Unavailable"), icon: "battery.100.bolt", color: YGTheme.secondary)
                            }

                            rowItem(
                                YGText.t("Şarj Döngüsü", "Cycle Count"),
                                tel.cycleCount.map { "\($0)" } ?? YGText.t("Okunamadı", "Unavailable"),
                                icon: "arrow.triangle.2.circlepath",
                                color: YGTheme.blue
                            )

                            if let mv = tel.voltageMv {
                                rowItem(YGText.t("Voltaj", "Voltage"), "\(mv) mV", icon: "bolt.circle", color: YGTheme.warn)
                            } else {
                                rowItem(YGText.t("Voltaj", "Voltage"), YGText.t("Okunamadı", "Unavailable"), icon: "bolt.circle", color: YGTheme.secondary)
                            }

                            if let ma = tel.instantAmperageMa {
                                rowItem(YGText.t("Akım", "Current"), "\(ma > 0 ? "+" : "")\(ma) mA", icon: "waveform.path.ecg", color: YGTheme.indigo)
                            } else {
                                rowItem(YGText.t("Akım", "Current"), YGText.t("Okunamadı", "Unavailable"), icon: "waveform.path.ecg", color: YGTheme.secondary)
                            }
                        }
                    }

                    Section(YGText.t("Donanım ve Sistem", "Hardware & OS")) {
                        rowItem("Model", st.deviceDisplayName, icon: "iphone", color: YGTheme.primary)
                        rowItem(YGText.t("İşlemci", "SoC"), st.isA10Hardware ? "Apple A10 Fusion (arm64)" : "Apple A9 (arm64)", icon: "cpu", color: YGTheme.indigo)
                        rowItem(YGText.t("Kart", "Board"), "\(st.productType) · \(st.board)", icon: "memorychip", color: YGTheme.blue)
                        rowItem(YGText.t("Sistem", "System"), "iOS \(st.iosVersion) (\(st.buildVersion))", icon: "gearshape.2", color: YGTheme.secondary)
                        rowItem("PMU / Boot", st.pmuActive ? YGText.t("Tethered Aktif", "Tethered Active") : YGText.t("Stok", "Stock"), icon: "bolt.shield", color: st.pmuActive ? YGTheme.accent : YGTheme.warn)
                        rowItem("yigitzra1n", st.isIos26 ? "v\(YIGITZRA1N_APP_VERSION) Beta" : "v\(YIGITZRA1N_APP_VERSION)", icon: "checkmark.seal", color: YGTheme.accent)
                    }

                    Section(YGText.t("Ortam ve Alt Sistemler", "Environment & Subsystems")) {
                        let jbState = st.jbPresent ?? false
                        let binpackState = st.binpackPresent ?? false
                        let sileoState = st.sileoPresent ?? false
                        let ekState = st.telemetry?.ellekitLoaded ?? false
                        let bbPair = subsystemBadge(st.telemetry?.bbvoiceActive, activeText: YGText.t("Kurulu", "Installed"), missingText: YGText.t("Eksik", "Missing"))
                        let sbPair = subsystemBadge(st.telemetry?.sbTweakActive, activeText: YGText.t("Kurulu", "Installed"), missingText: YGText.t("Eksik", "Missing"))
                        let simLabel = (st.hasSim == true) ? YGText.t("SIM Algılandı", "SIM Detected") : YGText.t("SIM Yok", "No SIM")

                        statusRow("/var/jb Rootless", jbState ? YGText.t("Mevcut", "Present") : YGText.t("Bağlı Değil", "Not Mounted"), icon: "folder.fill", iconColor: jbState ? YGTheme.accent : YGTheme.secondary, valueColor: jbState ? YGTheme.accent : YGTheme.secondary)
                        statusRow(YGText.t("Binpack / Araçlar", "Binpack / Tools"), binpackState ? YGText.t("Hazır", "Ready") : YGText.t("Yok", "Unavailable"), icon: "terminal.fill", iconColor: binpackState ? YGTheme.blue : YGTheme.secondary, valueColor: binpackState ? YGTheme.primary : YGTheme.secondary)
                        statusRow("ElleKit", ekState ? YGText.t("Yüklü", "Loaded") : YGText.t("Pasif", "Inactive"), icon: "puzzlepiece.extension.fill", iconColor: ekState ? YGTheme.accent : YGTheme.secondary, valueColor: ekState ? YGTheme.accent : YGTheme.secondary)
                        statusRow("Sileo", sileoState ? YGText.t("Kurulu", "Installed") : YGText.t("Yok", "Absent"), icon: "shippingbox.fill", iconColor: sileoState ? YGTheme.indigo : YGTheme.secondary, valueColor: sileoState ? YGTheme.primary : YGTheme.secondary)
                        statusRow(YGText.t("Hücresel / Baseband", "Cellular / Baseband"), "\(bbPair.0) · \(simLabel)", icon: "antenna.radiowaves.left.and.right", iconColor: bbPair.1, valueColor: bbPair.1)
                        if st.isA10Hardware {
                            let camPair = subsystemBadge(st.telemetry?.vpfixActive)
                            let audPair = subsystemBadge(st.telemetry?.audiofixActive)
                            statusRow(YGText.t("Kamera ve Sensörler", "Camera & Sensors"), camPair.0, icon: "camera.aperture", iconColor: camPair.1, valueColor: camPair.1)
                            statusRow(YGText.t("Ses Düzeltmesi", "Audio Fix"), audPair.0, icon: "waveform", iconColor: audPair.1, valueColor: audPair.1)
                        } else {
                            let micPair = subsystemBadge(st.telemetry?.vpfixActive)
                            let siriPair = subsystemBadge(st.telemetry?.siriMicActive)
                            statusRow(YGText.t("Arama Mikrofonu (VP)", "Call Microphone (VP)"), micPair.0, icon: "mic.fill", iconColor: micPair.1, valueColor: micPair.1)
                            statusRow(YGText.t("Siri ve Ses Yönlendirme", "Siri & Audio Routing"), siriPair.0, icon: "waveform", iconColor: siriPair.1, valueColor: siriPair.1)
                        }
                        statusRow("SpringBoard Tweak", sbPair.0, icon: "sparkles", iconColor: sbPair.1, valueColor: sbPair.1)
                        statusRow(YGText.t("Jetsam Limitleri", "Jetsam Limits"), (st.telemetry?.jetsamTuned == true) ? YGText.t("Optimize", "Tuned") : YGText.t("Stok", "Stock"), icon: "speedometer", iconColor: (st.telemetry?.jetsamTuned == true) ? YGTheme.accent : YGTheme.warn, valueColor: (st.telemetry?.jetsamTuned == true) ? YGTheme.primary : YGTheme.warn)
                    }

                    Section {
                        if let statusMsg = actionStatus {
                            HStack(spacing: 8) {
                                Image(systemName: "checkmark.circle.fill")
                                    .foregroundColor(YGTheme.accent)
                                Text(statusMsg)
                                    .font(.footnote)
                                    .foregroundColor(YGTheme.primary)
                            }
                            .listRowBackground(YGTheme.card)
                        }
                        if let errMsg = actionError {
                            HStack(spacing: 8) {
                                Image(systemName: "exclamationmark.triangle.fill")
                                    .foregroundColor(YGTheme.danger)
                                Text(errMsg)
                                    .font(.footnote)
                                    .foregroundColor(YGTheme.danger)
                            }
                            .listRowBackground(YGTheme.card)
                        }

                        Button {
                            YGHaptics.impact(.medium)
                            state.triggerRespring(withBackboard: false)
                        } label: {
                            YGRowLabel("Respring", subtitle: YGText.t("SpringBoard'u temizce yeniden başlatır", "Restarts SpringBoard cleanly"), icon: "arrow.clockwise", color: YGTheme.primary)
                        }
                        .disabled(actionBusy != nil)
                        .listRowBackground(YGTheme.card)

                        Button {
                            runUICacheAction()
                        } label: {
                            HStack {
                                YGRowLabel(
                                    YGText.t("Simge Önbelleğini Yenile (UICache)", "Rebuild Icon Cache (UICache)"),
                                    subtitle: YGText.t("Sistem ve yan uygulama simgelerini yeniler", "Refreshes system and sideloaded app icons"),
                                    icon: "square.grid.2x2.fill",
                                    color: YGTheme.blue
                                )
                                Spacer()
                                if actionBusy == "uicache" {
                                    ProgressView()
                                }
                            }
                        }
                        .disabled(actionBusy != nil)
                        .listRowBackground(YGTheme.card)

                        if st.sileoPresent == true {
                            Button {
                                openSileo()
                            } label: {
                                YGRowLabel(YGText.t("Sileo'yu Aç", "Open Sileo"), subtitle: YGText.t("Paket yöneticisini açar", "Launches package manager via sileo://"), icon: "shippingbox.fill", color: YGTheme.indigo)
                            }
                            .listRowBackground(YGTheme.card)
                        }

                        Button(role: .destructive) {
                            YGHaptics.notify(.warning)
                            showRebootAlert = true
                        } label: {
                            YGRowLabel(
                                YGText.t("Cihazı Yeniden Başlat", "Reboot Device"),
                                subtitle: YGText.t("Açılış için bilgisayardan tethered boot gerekir", "Requires tethered boot from computer to start again"),
                                icon: "power",
                                color: YGTheme.danger
                            )
                        }
                        .disabled(actionBusy != nil)
                        .listRowBackground(YGTheme.card)
                    } header: {
                        Text(YGText.t("Sistem İşlemleri", "System Actions"))
                    }

                    Section {
                        if let secErr = securityError {
                            Text(secErr)
                                .font(.footnote)
                                .foregroundColor(YGTheme.danger)
                                .listRowBackground(YGTheme.card)
                        }
                        if let secMsg = securityBanner {
                            Text(secMsg)
                                .font(.footnote)
                                .foregroundColor(YGTheme.accent)
                                .listRowBackground(YGTheme.card)
                        }

                        let sshPort = st.ssh?.port ?? (st.isIos26 ? 4444 : (st.isA10Hardware ? 2222 : 22))
                        if st.isIos26 {
                            rowItem(YGText.t("SSH Erişimi", "SSH Access"), "Dropbear (Port \(sshPort))", icon: "lock.shield", color: YGTheme.accent)
                        } else if st.isA10Hardware || st.ssh?.isKeyOnly == true {
                            rowItem(YGText.t("SSH Erişimi", "SSH Access"), YGText.t("Yalnız Anahtar (Port \(sshPort))", "Key-only (Port \(sshPort))"), icon: "lock.shield", color: YGTheme.accent)
                        } else {
                            Toggle(isOn: Binding(
                                get: { st.ssh?.wifiEnabled ?? false },
                                set: { nextVal in
                                    toggleWifiSSH(nextVal)
                                }
                            )) {
                                HStack(spacing: 11) {
                                    YGIconBadge(systemName: "wifi", color: YGTheme.blue)
                                    VStack(alignment: .leading, spacing: 2) {
                                        Text("Wi-Fi SSH")
                                            .font(.subheadline)
                                            .foregroundColor(YGTheme.primary)
                                        Text((st.ssh?.wifiEnabled ?? false)
                                             ? YGText.t("0.0.0.0:\(sshPort) üzerinde dinliyor", "Listening on 0.0.0.0:\(sshPort)")
                                             : YGText.t("Yalnız USB tüneli (127.0.0.1:\(sshPort))", "USB tunnel only (127.0.0.1:\(sshPort))"))
                                            .font(.caption)
                                            .foregroundColor(YGTheme.secondary)
                                    }
                                }
                            }
                            .disabled(wifiSSHBusy)
                            .listRowBackground(YGTheme.card)
                        }

                        if let ssh = st.ssh {
                            rowItem(
                                YGText.t("Root Parolası", "Root Password"),
                                ssh.defaultRootPassword ? YGText.t("Varsayılan (alpine)", "Default (alpine)") : YGText.t("Özel", "Custom"),
                                icon: "key.fill",
                                color: ssh.defaultRootPassword ? YGTheme.warn : YGTheme.accent
                            )
                        }

                        Button {
                            YGHaptics.impact(.light)
                            newPassword = ""
                            confirmPassword = ""
                            passwordError = nil
                            showPasswordSheet = true
                        } label: {
                            HStack(spacing: 11) {
                                YGIconBadge(systemName: "key.horizontal", color: YGTheme.primary)
                                Text(YGText.t("Root Parolasını Değiştir", "Change Root Password"))
                                    .font(.subheadline)
                                    .foregroundColor(YGTheme.primary)
                                Spacer()
                                Image(systemName: "chevron.right")
                                    .font(.caption.weight(.semibold))
                                    .foregroundColor(YGTheme.secondary)
                            }
                        }
                        .listRowBackground(YGTheme.card)
                    } header: {
                        Text(YGText.t("SSH ve Güvenlik", "SSH & Security"))
                    } footer: {
                        Text(st.isIos26
                             ? YGText.t(
                                "Tethered tanılama için Dropbear'ı port \(st.ssh?.port ?? 4444) üzerinde açık tutuyorum. Güvenilmeyen Wi-Fi ağlarında varsayılan root parolasını değiştir.",
                                "I keep Dropbear available on port \(st.ssh?.port ?? 4444) for tethered diagnostics. Change the default root password if you connect over untrusted Wi-Fi."
                             )
                             : (st.isA10Hardware
                                ? YGText.t("Root parolasını değiştirmek bu cihazdaki sudo doğrulamasını günceller.", "Changing the root password updates sudo authentication on this device.")
                                : YGText.t("Güvenilmeyen ağlarda Wi-Fi SSH'ı kapalı tut; USB tüneli her zaman çalışır. Root parolası hem SSH hem sudo için geçerlidir.", "Keep Wi-Fi SSH off on untrusted networks; USB tunneling always works. Changing the root password updates both SSH and sudo.")))
                            .foregroundColor(YGTheme.secondary)
                    }

                    Section(YGText.t("Hakkında", "About")) {
                        VStack(alignment: .leading, spacing: 6) {
                            Text(st.isIos26 ? "yigitzra1n v\(YIGITZRA1N_APP_VERSION) Beta" : "yigitzra1n v\(YIGITZRA1N_APP_VERSION)")
                                .font(.subheadline.weight(.semibold))
                                .foregroundColor(YGTheme.primary)
                            Text(YGText.t(
                                "Bu yardımcı uygulamayı Apple A9/A10 araştırma cihazlarım için canlı donanım tanılaması, OTA yama yönetimi ve güvenli SpringBoard ayarlarıyla geliştirdim.",
                                "I built this tethered hybrid OS companion for my Apple A9/A10 research devices with live hardware diagnostics, OTA patch management, and safe SpringBoard tweak guards."
                            ))
                            .font(.caption)
                            .foregroundColor(YGTheme.secondary)
                            .fixedSize(horizontal: false, vertical: true)
                        }
                        .padding(.vertical, 4)
                        .listRowBackground(YGTheme.card)
                    }
                } else if state.isLoading {
                    Section {
                        HStack(spacing: 10) {
                            ProgressView()
                            Text(YGText.t("Donanım sensörleri okunuyor...", "Reading hardware sensors..."))
                                .font(.footnote)
                                .foregroundColor(YGTheme.secondary)
                        }
                        .listRowBackground(YGTheme.card)
                    }
                } else {
                    Section {
                        Button {
                            YGHaptics.impact(.light)
                            state.refreshStatus()
                        } label: {
                            Label(YGText.t("Donanım Bilgisini Yenile", "Reload Hardware Info"), systemImage: "arrow.clockwise")
                                .foregroundColor(YGTheme.primary)
                        }
                        .listRowBackground(YGTheme.card)
                    }
                }
            }
            .scrollContentBackground(.hidden)
            .background(Color.clear)
            .safeAreaInset(edge: .bottom, spacing: 0) {
                Color.clear.frame(height: YGLayoutMetrics.floatingTabBarClearance)
            }
            .navigationTitle(YGText.t("Cihaz", "Device"))
            .navigationBarTitleDisplayMode(.inline)
            .refreshable {
                state.refreshStatus()
            }
            .toolbar {
                ToolbarItem(placement: .navigationBarTrailing) {
                    Button {
                        YGHaptics.impact(.light)
                        state.refreshStatus()
                    } label: {
                        Image(systemName: "arrow.clockwise")
                            .foregroundColor(YGTheme.primary.opacity(0.85))
                    }
                    .disabled(state.isLoading)
                    .accessibilityLabel(YGText.t("Yenile", "Refresh"))
                }
            }
            .onAppear {
                state.refreshStatus()
            }
            .alert(YGText.t("Cihazı Yeniden Başlat?", "Reboot Device?"), isPresented: $showRebootAlert) {
                Button(YGText.t("İptal", "Cancel"), role: .cancel) {}
                Button(YGText.t("Şimdi Yeniden Başlat", "Reboot Now"), role: .destructive) {
                    triggerReboot()
                }
            } message: {
                let dev = state.deviceDisplayName
                let osLabel = state.status?.iosMajorLabel ?? "iOS \(DevicePlatform.iosMajor)"
                Text(YGText.t(
                    "Bilgisayarının yanında değilsen cihazı açık bırakmanı öneririm. \(dev) yeniden başlatıldığında \(osLabel) açılışı için tekrar tethered boot gerekir.",
                    "I recommend staying booted unless you are next to your computer. Rebooting \(dev) requires tethered boot again to start \(osLabel)."
                ))
            }
            .sheet(isPresented: $showPasswordSheet) {
                NavigationStack {
                    Form {
                        Section {
                            SecureField(YGText.t("Yeni Parola", "New Password"), text: $newPassword)
                                .textContentType(.newPassword)
                                .autocorrectionDisabled(true)
                                .textInputAutocapitalization(.never)
                            SecureField(YGText.t("Parolayı Onayla", "Confirm Password"), text: $confirmPassword)
                                .textContentType(.newPassword)
                                .autocorrectionDisabled(true)
                                .textInputAutocapitalization(.never)
                        } header: {
                            Text(YGText.t("Root Parolası", "Root Password"))
                        } footer: {
                            Text(YGText.t("En az 4 karakter. Bu cihazdaki SSH ve sudo için geçerlidir.", "Minimum 4 characters. Applies to SSH and sudo on this device."))
                        }

                        if let perr = passwordError {
                            Section {
                                Text(perr)
                                    .font(.footnote)
                                    .foregroundColor(YGTheme.danger)
                            }
                        }
                    }
                    .navigationTitle(YGText.t("Root Parolasını Değiştir", "Change Root Password"))
                    .navigationBarTitleDisplayMode(.inline)
                    .toolbar {
                        ToolbarItem(placement: .cancellationAction) {
                            Button(YGText.t("İptal", "Cancel")) {
                                showPasswordSheet = false
                            }
                            .disabled(passwordBusy)
                        }
                        ToolbarItem(placement: .confirmationAction) {
                            Button(passwordBusy ? YGText.t("Kaydediliyor...", "Saving...") : YGText.t("Kaydet", "Save")) {
                                saveRootPassword()
                            }
                            .disabled(passwordBusy || newPassword.isEmpty || confirmPassword.isEmpty)
                        }
                    }
                }
            }
        }
    }

    private func toggleWifiSSH(_ enable: Bool) {
        wifiSSHBusy = true
        securityError = nil
        securityBanner = nil
        DispatchQueue.global(qos: .userInitiated).async {
            let res = HelperBridge.shared.setWifiSSH(enabled: enable)
            DispatchQueue.main.async {
                wifiSSHBusy = false
                if res.ok {
                    YGHaptics.notify(.success)
                    securityBanner = enable
                        ? YGText.t("Wi-Fi SSH etkinleştirildi.", "Wi-Fi SSH enabled.")
                        : YGText.t("Wi-Fi SSH kapatıldı (yalnız USB).", "Wi-Fi SSH disabled (USB only).")
                    state.refreshStatus(force: true)
                } else {
                    YGHaptics.notify(.error)
                    securityError = res.error ?? YGText.t("SSH ayarları güncellenemedi.", "Failed updating SSH settings.")
                }
            }
        }
    }

    private func saveRootPassword() {
        passwordError = nil
        if newPassword.count < 4 {
            passwordError = YGText.t("Parola en az 4 karakter olmalı.", "Password must be at least 4 characters.")
            return
        }
        if newPassword != confirmPassword {
            passwordError = YGText.t("Parolalar eşleşmiyor.", "Passwords do not match.")
            return
        }
        let pwToSave = newPassword
        passwordBusy = true
        DispatchQueue.global(qos: .userInitiated).async {
            let res = HelperBridge.shared.setRootPassword(pwToSave)
            DispatchQueue.main.async {
                passwordBusy = false
                if res.ok {
                    YGHaptics.notify(.success)
                    newPassword = ""
                    confirmPassword = ""
                    showPasswordSheet = false
                    securityError = nil
                    securityBanner = YGText.t("Root parolası güncellendi.", "Root password updated.")
                    state.refreshStatus(force: true)
                } else {
                    YGHaptics.notify(.error)
                    passwordError = res.error ?? YGText.t("Root parolası güncellenemedi.", "Failed updating root password.")
                }
            }
        }
    }

    private var metricDivider: some View {
        Rectangle()
            .fill(YGTheme.border)
            .frame(width: 0.5, height: 28)
    }

    private func metricTile(title: String, value: String, valueColor: Color) -> some View {
        VStack(spacing: 3) {
            Text(title)
                .font(.caption2)
                .foregroundColor(YGTheme.secondary)
            Text(value)
                .font(.system(.subheadline, design: .monospaced).weight(.semibold))
                .foregroundColor(valueColor)
                .lineLimit(1)
                .minimumScaleFactor(0.8)
        }
        .frame(maxWidth: .infinity)
    }

    private func rowItem(_ k: String, _ v: String, icon: String, color: Color) -> some View {
        statusRow(k, v, icon: icon, iconColor: color, valueColor: YGTheme.primary)
    }

    private func statusRow(_ k: String, _ v: String, icon: String, iconColor: Color, valueColor: Color) -> some View {
        HStack(spacing: 11) {
            YGIconBadge(systemName: icon, color: iconColor)
            Text(k)
                .font(.subheadline)
                .foregroundColor(YGTheme.secondary)
            Spacer()
            Text(v)
                .font(.system(.subheadline, design: .monospaced))
                .foregroundColor(valueColor)
                .lineLimit(1)
                .minimumScaleFactor(0.75)
        }
        .listRowBackground(YGTheme.card)
    }
}

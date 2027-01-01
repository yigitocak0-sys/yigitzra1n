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

    private func subsystemBadge(_ active: Bool?, activeText: String = "Active", missingText: String = "Missing") -> (String, Color) {
        guard let ok = active else { return ("Unknown", YGTheme.secondary) }
        return ok ? (activeText, YGTheme.accent) : (missingText, YGTheme.warn)
    }

    private func openSileo() {
        YGHaptics.impact(.light)
        actionError = nil
        actionStatus = nil
        guard let url = URL(string: "sileo://") else {
            actionError = "Invalid Sileo URL scheme."
            return
        }
        UIApplication.shared.open(url, options: [:]) { opened in
            DispatchQueue.main.async {
                if !opened {
                    self.actionError = "Sileo could not be opened. Run UICache if its icon is missing."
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
                    actionStatus = "Icon cache rebuilt."
                } else {
                    YGHaptics.notify(.error)
                    actionError = res.error ?? "UICache failed."
                }
            }
        }
    }

    private func triggerReboot() {
        guard actionBusy == nil else { return }
        YGHaptics.notify(.warning)
        actionBusy = "reboot"
        actionError = nil
        actionStatus = "Rebooting device..."
        DispatchQueue.global(qos: .userInitiated).async {
            let res = HelperBridge.shared.rebootDevice()
            DispatchQueue.main.async {
                if !res.ok {
                    actionBusy = nil
                    actionStatus = nil
                    actionError = res.error ?? "Reboot command failed."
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
                                        let label = charging ? "Charging" : (ext ? "Plugged In" : "On Battery")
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
                                        title: "Health",
                                        value: tel.batteryHealthPercent.map { "\($0)%" } ?? "N/A",
                                        valueColor: (tel.batteryHealthPercent ?? 100) < 80 ? YGTheme.warn : YGTheme.primary
                                    )
                                    metricDivider
                                    metricTile(
                                        title: "Temp",
                                        value: tel.temperatureC.map { String(format: "%.1f °C", $0) } ?? "N/A",
                                        valueColor: (tel.temperatureC ?? 0) >= 40.0 ? YGTheme.warn : YGTheme.primary
                                    )
                                    metricDivider
                                    metricTile(
                                        title: "Power",
                                        value: powerWatts(tel: tel) ?? "N/A",
                                        valueColor: (tel.instantAmperageMa ?? 0) > 0 ? YGTheme.accent : YGTheme.primary
                                    )
                                }
                            }
                            .padding(.vertical, 6)
                            .listRowBackground(YGTheme.card)
                        } header: {
                            Text("Battery Overview")
                        }

                        Section("Battery Telemetry") {
                            if let nom = tel.nominalCapacity, let des = tel.designCapacity {
                                rowItem("Capacity", "\(nom) / \(des) mAh", icon: "battery.100.bolt", color: YGTheme.accent)
                            } else {
                                rowItem("Capacity", "Unavailable", icon: "battery.100.bolt", color: YGTheme.secondary)
                            }

                            rowItem(
                                "Cycle Count",
                                tel.cycleCount.map { "\($0)" } ?? "Unavailable",
                                icon: "arrow.triangle.2.circlepath",
                                color: YGTheme.blue
                            )

                            if let mv = tel.voltageMv {
                                rowItem("Voltage", "\(mv) mV", icon: "bolt.circle", color: YGTheme.warn)
                            } else {
                                rowItem("Voltage", "Unavailable", icon: "bolt.circle", color: YGTheme.secondary)
                            }

                            if let ma = tel.instantAmperageMa {
                                rowItem("Current", "\(ma > 0 ? "+" : "")\(ma) mA", icon: "waveform.path.ecg", color: YGTheme.indigo)
                            } else {
                                rowItem("Current", "Unavailable", icon: "waveform.path.ecg", color: YGTheme.secondary)
                            }
                        }
                    }

                    Section("Hardware & OS") {
                        rowItem("Model", st.deviceDisplayName, icon: "iphone", color: YGTheme.primary)
                        rowItem("SoC", st.isA10Ios18 ? "Apple A10 Fusion (arm64)" : "Apple A9 (arm64)", icon: "cpu", color: YGTheme.indigo)
                        rowItem("Board", "\(st.productType) · \(st.board)", icon: "memorychip", color: YGTheme.blue)
                        rowItem("System", "iOS \(st.iosVersion) (\(st.buildVersion))", icon: "gearshape.2", color: YGTheme.secondary)
                        rowItem("PMU / Boot", st.pmuActive ? "Tethered Active" : "Stock", icon: "bolt.shield", color: st.pmuActive ? YGTheme.accent : YGTheme.warn)
                        rowItem("yigitzra1n", "v\(YIGITZRA1N_APP_VERSION) Beta", icon: "checkmark.seal", color: YGTheme.accent)
                    }

                    Section("Environment & Subsystems") {
                        let jbState = st.jbPresent ?? false
                        let binpackState = st.binpackPresent ?? false
                        let sileoState = st.sileoPresent ?? false
                        let ekState = st.telemetry?.ellekitLoaded ?? false
                        let bbPair = subsystemBadge(st.telemetry?.bbvoiceActive, activeText: "Installed", missingText: "Missing")
                        let camPair = subsystemBadge(st.telemetry?.vpfixActive, activeText: "Active", missingText: "Missing")
                        let audPair = subsystemBadge(st.telemetry?.audiofixActive, activeText: "Active", missingText: "Missing")
                        let sbPair = subsystemBadge(st.telemetry?.sbTweakActive, activeText: "Installed", missingText: "Missing")
                        let simLabel = (st.hasSim == true) ? "SIM Detected" : "No SIM"

                        statusRow("/var/jb Rootless", jbState ? "Present" : "Not Mounted", icon: "folder.fill", iconColor: jbState ? YGTheme.accent : YGTheme.secondary, valueColor: jbState ? YGTheme.accent : YGTheme.secondary)
                        statusRow("Binpack / Tools", binpackState ? "Ready" : "Unavailable", icon: "terminal.fill", iconColor: binpackState ? YGTheme.blue : YGTheme.secondary, valueColor: binpackState ? YGTheme.primary : YGTheme.secondary)
                        statusRow("ElleKit", ekState ? "Loaded" : "Inactive", icon: "puzzlepiece.extension.fill", iconColor: ekState ? YGTheme.accent : YGTheme.secondary, valueColor: ekState ? YGTheme.accent : YGTheme.secondary)
                        statusRow("Sileo", sileoState ? "Installed" : "Absent", icon: "shippingbox.fill", iconColor: sileoState ? YGTheme.indigo : YGTheme.secondary, valueColor: sileoState ? YGTheme.primary : YGTheme.secondary)
                        statusRow("Cellular / Baseband", "\(bbPair.0) · \(simLabel)", icon: "antenna.radiowaves.left.and.right", iconColor: bbPair.1, valueColor: bbPair.1)
                        statusRow("Camera & Sensors", camPair.0, icon: "camera.aperture", iconColor: camPair.1, valueColor: camPair.1)
                        statusRow("Audio Fix", audPair.0, icon: "waveform", iconColor: audPair.1, valueColor: audPair.1)
                        statusRow("SpringBoard Tweak", sbPair.0, icon: "sparkles", iconColor: sbPair.1, valueColor: sbPair.1)
                        statusRow("Jetsam Limits", (st.telemetry?.jetsamTuned == true) ? "Tuned" : "Stock", icon: "speedometer", iconColor: YGTheme.blue, valueColor: YGTheme.primary)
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
                            YGRowLabel("Respring", subtitle: "Restarts SpringBoard cleanly", icon: "arrow.clockwise", color: YGTheme.primary)
                        }
                        .disabled(actionBusy != nil)
                        .listRowBackground(YGTheme.card)

                        Button {
                            runUICacheAction()
                        } label: {
                            HStack {
                                YGRowLabel("Rebuild Icon Cache (UICache)", subtitle: "Refreshes system and sideloaded app icons", icon: "square.grid.2x2.fill", color: YGTheme.blue)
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
                                YGRowLabel("Open Sileo", subtitle: "Launches package manager via sileo://", icon: "shippingbox.fill", color: YGTheme.indigo)
                            }
                            .listRowBackground(YGTheme.card)
                        }

                        Button(role: .destructive) {
                            YGHaptics.notify(.warning)
                            showRebootAlert = true
                        } label: {
                            YGRowLabel("Reboot Device", subtitle: "Requires tethered boot from computer on A10", icon: "power", color: YGTheme.danger)
                        }
                        .disabled(actionBusy != nil)
                        .listRowBackground(YGTheme.card)
                    } header: {
                        Text("System Actions")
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

                        let sshPort = st.ssh?.port ?? (st.isIos26 ? 4444 : (st.isA10Ios18 ? 2222 : 22))
                        if st.isIos26 {
                            rowItem("SSH Access", "Dropbear (Port \(sshPort))", icon: "lock.shield", color: YGTheme.accent)
                        } else if st.isA10Ios18 || st.ssh?.isKeyOnly == true {
                            rowItem("SSH Access", "Key-only (Port \(sshPort))", icon: "lock.shield", color: YGTheme.accent)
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
                                        Text((st.ssh?.wifiEnabled ?? false) ? "Listening on 0.0.0.0:\(sshPort)" : "USB tunnel only (127.0.0.1:\(sshPort))")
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
                                "Root Password",
                                ssh.defaultRootPassword ? "Default (alpine)" : "Custom",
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
                                Text("Change Root Password")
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
                        Text("SSH & Security")
                    } footer: {
                        Text(st.isIos26
                             ? "I keep Dropbear available on port \(st.ssh?.port ?? 4444) for tethered diagnostics. Change the default root password if you connect over untrusted Wi-Fi."
                             : (st.isA10Ios18
                                ? "Changing the root password updates sudo authentication on this device."
                                : "Keep Wi-Fi SSH off on untrusted networks; USB tunneling always works. Changing the root password updates both SSH and sudo."))
                            .foregroundColor(YGTheme.secondary)
                    }

                    Section("About") {
                        VStack(alignment: .leading, spacing: 6) {
                            Text("yigitzra1n v\(YIGITZRA1N_APP_VERSION) Beta")
                                .font(.subheadline.weight(.semibold))
                                .foregroundColor(YGTheme.primary)
                            Text("I built this tethered hybrid OS companion for my Apple A9/A10 research devices with native iOS 26 Liquid Glass controls, live hardware diagnostics, and safe SpringBoard tweak guards.")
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
                            Text("Reading hardware sensors...")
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
                            Label("Reload Hardware Info", systemImage: "arrow.clockwise")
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
                }
            }
            .onAppear {
                state.refreshStatus()
            }
            .alert("Reboot Device?", isPresented: $showRebootAlert) {
                Button("Cancel", role: .cancel) {}
                Button("Reboot Now", role: .destructive) {
                    triggerReboot()
                }
            } message: {
                Text("I recommend staying booted unless you are next to your computer. Rebooting this A10 device requires tethered boot again to start iOS 26.")
            }
            .sheet(isPresented: $showPasswordSheet) {
                NavigationStack {
                    Form {
                        Section {
                            SecureField("New Password", text: $newPassword)
                                .textContentType(.newPassword)
                                .autocorrectionDisabled(true)
                                .textInputAutocapitalization(.never)
                            SecureField("Confirm Password", text: $confirmPassword)
                                .textContentType(.newPassword)
                                .autocorrectionDisabled(true)
                                .textInputAutocapitalization(.never)
                        } header: {
                            Text("Root Password")
                        } footer: {
                            Text("Minimum 4 characters. Applies to SSH and sudo on this device.")
                        }

                        if let perr = passwordError {
                            Section {
                                Text(perr)
                                    .font(.footnote)
                                    .foregroundColor(YGTheme.danger)
                            }
                        }
                    }
                    .navigationTitle("Change Root Password")
                    .navigationBarTitleDisplayMode(.inline)
                    .toolbar {
                        ToolbarItem(placement: .cancellationAction) {
                            Button("Cancel") {
                                showPasswordSheet = false
                            }
                            .disabled(passwordBusy)
                        }
                        ToolbarItem(placement: .confirmationAction) {
                            Button(passwordBusy ? "Saving..." : "Save") {
                                saveRootPassword()
                            }
                            .disabled(passwordBusy || newPassword.isEmpty || confirmPassword.isEmpty)
                        }
                    }
                }
                .preferredColorScheme(.dark)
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
                    securityBanner = enable ? "Wi-Fi SSH enabled." : "Wi-Fi SSH disabled (USB only)."
                    state.refreshStatus(force: true)
                } else {
                    YGHaptics.notify(.error)
                    securityError = res.error ?? "Failed updating SSH settings."
                }
            }
        }
    }

    private func saveRootPassword() {
        passwordError = nil
        if newPassword.count < 4 {
            passwordError = "Password must be at least 4 characters."
            return
        }
        if newPassword != confirmPassword {
            passwordError = "Passwords do not match."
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
                    securityBanner = "Root password updated."
                    state.refreshStatus(force: true)
                } else {
                    YGHaptics.notify(.error)
                    passwordError = res.error ?? "Failed updating root password."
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

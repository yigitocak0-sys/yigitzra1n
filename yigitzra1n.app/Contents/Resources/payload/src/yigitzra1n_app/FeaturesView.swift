import SwiftUI
import UIKit

enum YGTheme {
    static let bg = Color(red: 0.03, green: 0.03, blue: 0.038)
    static let card = Color(red: 0.105, green: 0.105, blue: 0.12)
    static let cardElevated = Color(red: 0.135, green: 0.135, blue: 0.155)
    static let border = Color.white.opacity(0.09)
    static let primary = Color(red: 0.96, green: 0.96, blue: 0.97)
    static let secondary = Color(red: 0.60, green: 0.60, blue: 0.65)
    static let accent = Color(red: 0.24, green: 0.84, blue: 0.54)
    static let blue = Color(red: 0.34, green: 0.62, blue: 0.98)
    static let indigo = Color(red: 0.52, green: 0.48, blue: 0.96)
    static let warn = Color(red: 0.96, green: 0.68, blue: 0.22)
    static let danger = Color(red: 0.95, green: 0.32, blue: 0.32)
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
                    .foregroundColor(YGTheme.primary)
                if let sub = subtitle, !sub.isEmpty {
                    Text(sub)
                        .font(.caption2)
                        .foregroundColor(YGTheme.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .padding(.vertical, 2)
    }
}

struct BrandHeaderView: View {
    let status: DeviceStatus?
    let isLoading: Bool
    let updateText: String?
    let onRefresh: () -> Void

    private static let cachedLogo: UIImage? = {
        if let p = Bundle.main.path(forResource: "yigitzra1n_logo", ofType: "png") {
            return UIImage(contentsOfFile: p)
        }
        return nil
    }()

    var body: some View {
        VStack(spacing: 6) {
            ZStack {
                if let img = Self.cachedLogo {
                    Image(uiImage: img)
                        .resizable()
                        .interpolation(.high)
                        .aspectRatio(contentMode: .fit)
                        .frame(maxWidth: 196, maxHeight: 42)
                } else {
                    Text("yigitzra1n")
                        .font(.system(size: 26, weight: .bold, design: .serif))
                        .foregroundColor(YGTheme.primary)
                }

                HStack {
                    Spacer()
                    Button {
                        YGHaptics.impact(.light)
                        onRefresh()
                    } label: {
                        Image(systemName: "arrow.clockwise")
                            .font(.system(size: 15, weight: .medium))
                            .foregroundColor(YGTheme.secondary)
                            .frame(width: 34, height: 34)
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("Refresh")
                }
            }

            if let upd = updateText {
                HStack(spacing: 6) {
                    ProgressView()
                        .scaleEffect(0.75)
                    Text(upd)
                }
                .font(.system(size: 11, weight: .medium, design: .monospaced))
                .foregroundColor(YGTheme.accent)
            } else if let st = status {
                Text("\(st.deviceDisplayName) · \(st.board) · iOS \(st.iosVersion) · v\(YIGITZRA1N_APP_VERSION)")
                    .font(.system(size: 11, weight: .medium, design: .monospaced))
                    .foregroundColor(YGTheme.secondary)
                    .lineLimit(1)
                    .minimumScaleFactor(0.85)
            } else if isLoading {
                HStack(spacing: 6) {
                    ProgressView()
                        .scaleEffect(0.75)
                    Text("Loading device info...")
                }
                .font(.system(size: 11, design: .monospaced))
                .foregroundColor(YGTheme.secondary)
            } else {
                Button(action: onRefresh) {
                    Label("Failed to load device info — Retry", systemImage: "arrow.clockwise")
                        .font(.system(size: 11, weight: .medium, design: .monospaced))
                        .foregroundColor(YGTheme.warn)
                }
                .buttonStyle(.plain)
            }
        }
        .frame(maxWidth: .infinity)
        .padding(.horizontal, 16)
        .padding(.top, 8)
        .padding(.bottom, 10)
        .background(YGTheme.bg)
        .overlay(alignment: .bottom) {
            Rectangle()
                .fill(YGTheme.border)
                .frame(height: 0.5)
        }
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
                let isIos18 = state.isA10Ios18
                withAnimation(.easeInOut(duration: 0.2)) {
                    if enabled {
                        state.tweaks.dynamicIslandSubtype = (isIos18 && DevicePlatform.isPlusA10) ? 2796 : 2556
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
        NavigationStack {
            VStack(spacing: 0) {
                BrandHeaderView(status: state.status, isLoading: state.isLoading, updateText: state.updateStatusText) {
                    state.refreshStatus()
                }

                if let err = state.errorMessage {
                    HStack(spacing: 10) {
                        Image(systemName: "exclamationmark.triangle.fill")
                            .foregroundColor(YGTheme.danger)
                        Text(err)
                            .font(.footnote)
                            .foregroundColor(YGTheme.primary)
                        Spacer(minLength: 0)
                    }
                    .padding(.horizontal, 14)
                    .padding(.vertical, 10)
                    .background(YGTheme.card)
                    .overlay(Rectangle().frame(height: 0.5).foregroundColor(YGTheme.border), alignment: .bottom)
                }

                if let banner = state.infoBanner {
                    HStack(spacing: 10) {
                        Image(systemName: "checkmark.circle.fill")
                            .foregroundColor(YGTheme.accent)
                        Text(banner)
                            .font(.footnote)
                            .foregroundColor(YGTheme.primary)
                        Spacer(minLength: 0)
                    }
                    .padding(.horizontal, 14)
                    .padding(.vertical, 10)
                    .background(YGTheme.card)
                    .overlay(Rectangle().frame(height: 0.5).foregroundColor(YGTheme.border), alignment: .bottom)
                }

                List {

                    Section {
                        Toggle(isOn: hasDynamicIsland) {
                            YGRowLabel(
                                "Dynamic Island",
                                subtitle: "Adapted island & status bar on \(state.deviceDisplayName)",
                                icon: "capsule.inset.filled",
                                color: YGTheme.indigo
                            )
                        }
                        .tint(YGTheme.accent)
                        .listRowBackground(YGTheme.card)

                        if isDynamicIslandEnabled {
                            Picker(selection: $state.tweaks.dynamicIslandSubtype) {
                                Text("14 Pro / 15 Pro (2556)").tag(2556)
                                Text("14 Pro Max / 15 Pro Max (2796)").tag(2796)
                                if state.isA10Ios18 {
                                    Text("16 Pro (2622)").tag(2622)
                                    Text("16 Pro Max (2868)").tag(2868)
                                }
                            } label: {
                                YGRowLabel("Island Profile", icon: "rectangle.compress.vertical", color: YGTheme.indigo)
                            }
                            .listRowBackground(YGTheme.card)

                            Toggle(isOn: $state.tweaks.fixDiCorners) {
                                YGRowLabel(
                                    "Corner Radius Fix",
                                    subtitle: "Smooths idle & expanded island corners into a clean capsule",
                                    icon: "square.on.circle",
                                    color: YGTheme.indigo
                                )
                            }
                            .tint(YGTheme.accent)
                            .listRowBackground(YGTheme.card)

                            Toggle(isOn: $state.tweaks.compactDi) {
                                YGRowLabel(
                                    "Compact Island",
                                    subtitle: "Slimmer and narrower Dynamic Island (96x32 pt)",
                                    icon: "capsule.portrait.inset.filled",
                                    color: YGTheme.indigo
                                )
                            }
                            .tint(YGTheme.accent)
                            .listRowBackground(YGTheme.card)

                            Toggle(isOn: $state.tweaks.homeSafeArea) {
                                YGRowLabel(
                                    "Home Screen Top Inset",
                                    subtitle: "Shifts icons and widgets cleanly below the island",
                                    icon: "rectangle.inset.topthird.filled",
                                    color: YGTheme.indigo
                                )
                            }
                            .tint(YGTheme.accent)
                            .listRowBackground(YGTheme.card)

                            Toggle(isOn: $state.tweaks.diInScreenshots) {
                                YGRowLabel("Show in Screenshots", icon: "camera.viewfinder", color: YGTheme.indigo)
                            }
                            .tint(YGTheme.accent)
                            .listRowBackground(YGTheme.card)

                            Picker(selection: $state.tweaks.statusBarStyle) {
                                Text("Classic (\(state.deviceDisplayName))").tag("")
                                Text("Dynamic Split (14 Pro)").tag("dynamic_split")
                            } label: {
                                YGRowLabel("Status Bar Style", icon: "menubar.rectangle", color: YGTheme.indigo)
                            }
                            .listRowBackground(YGTheme.card)
                        }
                    } header: {
                        Text("Dynamic Island")
                    } footer: {
                        Text("Turning off Dynamic Island automatically restores the classic iPhone status bar.")
                    }

                    Section {
                        Toggle(isOn: $state.tweaks.alwaysOnDisplay) {
                            YGRowLabel(
                                "Always-On Display",
                                subtitle: "Unlocks Settings > Display & Brightness toggle (higher LCD battery use)",
                                icon: "moon.stars.fill",
                                color: YGTheme.blue
                            )
                        }
                        .tint(YGTheme.accent)
                        .listRowBackground(YGTheme.card)

                        if state.isA10Ios18 {
                            Toggle(isOn: $state.tweaks.chargeLimit) {
                                YGRowLabel(
                                    "Charge Limit (80–95%)",
                                    subtitle: "Unlocks Settings > Battery > Charging limit slider on iOS 18",
                                    icon: "battery.75percent",
                                    color: YGTheme.accent
                                )
                            }
                            .tint(YGTheme.accent)
                            .listRowBackground(YGTheme.card)

                            Toggle(isOn: $state.tweaks.bootChime) {
                                YGRowLabel(
                                    "Power On / Off Chime",
                                    subtitle: "Unlocks Settings > Accessibility > Audio & Visual boot chime",
                                    icon: "speaker.wave.2.fill",
                                    color: YGTheme.blue
                                )
                            }
                            .tint(YGTheme.accent)
                            .listRowBackground(YGTheme.card)

                            Toggle(isOn: $state.tweaks.actionButton) {
                                YGRowLabel(
                                    "Action Button Settings",
                                    subtitle: "Unlocks Action Button menu in Settings on iOS 18",
                                    icon: "button.vertical.left.press.fill",
                                    color: YGTheme.indigo
                                )
                            }
                            .tint(YGTheme.accent)
                            .listRowBackground(YGTheme.card)
                        }

                        Toggle(isOn: $state.tweaks.tapToWake) {
                            YGRowLabel(
                                "Tap to Wake",
                                subtitle: "Experimental — \(state.deviceDisplayName) LCD panel may not keep touch active asleep",
                                icon: "hand.tap.fill",
                                color: YGTheme.blue
                            )
                        }
                        .tint(YGTheme.accent)
                        .listRowBackground(YGTheme.card)

                        Toggle(isOn: $state.tweaks.stageManager) {
                            YGRowLabel("Stage Manager", subtitle: "Experimental multitasking layout", icon: "squares.leading.rectangle", color: YGTheme.blue)
                        }
                        .tint(YGTheme.accent)
                        .listRowBackground(YGTheme.card)

                        Toggle(isOn: $state.tweaks.ipadApps) {
                            YGRowLabel("iPad Apps Support", icon: "ipad", color: YGTheme.blue)
                        }
                        .tint(YGTheme.accent)
                        .listRowBackground(YGTheme.card)

                        Toggle(isOn: $state.tweaks.disableShutter) {
                            YGRowLabel("Mute Camera Shutter", icon: "speaker.slash.fill", color: YGTheme.blue)
                        }
                        .tint(YGTheme.accent)
                        .listRowBackground(YGTheme.card)
                    } header: {
                        Text("Hardware & MobileGestalt")
                    }

                    Section {
                        HStack(spacing: 11) {
                            YGIconBadge(systemName: "text.alignleft", color: YGTheme.secondary)
                            Text("Lock Footnote")
                                .font(.subheadline.weight(.medium))
                                .foregroundColor(YGTheme.primary)
                            TextField("Off", text: $state.tweaks.lockscreenFootnote)
                                .font(.subheadline)
                                .multilineTextAlignment(.trailing)
                                .foregroundColor(YGTheme.secondary)
                        }
                        .listRowBackground(YGTheme.card)

                        HStack(spacing: 11) {
                            YGIconBadge(systemName: "iphone", color: YGTheme.secondary)
                            Text("Model Name")
                                .font(.subheadline.weight(.medium))
                                .foregroundColor(YGTheme.primary)
                            TextField(state.tweaks.origModelName, text: $state.tweaks.modelName)
                                .font(.subheadline)
                                .multilineTextAlignment(.trailing)
                                .foregroundColor(YGTheme.secondary)
                        }
                        .listRowBackground(YGTheme.card)

                        Toggle(isOn: $state.tweaks.showBuildNumber) {
                            YGRowLabel("Build Number in Status Bar", icon: "number", color: YGTheme.secondary)
                        }
                        .tint(YGTheme.accent)
                        .listRowBackground(YGTheme.card)

                        Toggle(isOn: $state.tweaks.disableSecondsHand) {
                            YGRowLabel("Hide Clock Seconds Hand", icon: "clock", color: YGTheme.secondary)
                        }
                        .tint(YGTheme.accent)
                        .listRowBackground(YGTheme.card)

                        if state.status?.hasSim == true {
                            Toggle(isOn: $state.tweaks.showRealCarrier) {
                                YGRowLabel(
                                    "Show real carrier name in status bar",
                                    subtitle: "Off by default; available when a SIM card is inserted",
                                    icon: "antenna.radiowaves.left.and.right",
                                    color: YGTheme.accent
                                )
                            }
                            .tint(YGTheme.accent)
                            .listRowBackground(YGTheme.card)
                        }
                    } header: {
                        Text("Status Bar & Lock Screen")
                    }

                    Section {
                        Toggle(isOn: $state.tweaks.disableOta) {
                            YGRowLabel("Block Apple OTA Updates", icon: "shield.lefthalf.filled", color: YGTheme.accent)
                        }
                        .tint(YGTheme.accent)
                        .listRowBackground(YGTheme.card)

                        Toggle(isOn: $state.tweaks.dontLockAfterRespring) {
                            YGRowLabel("Don't Lock After Respring", icon: "lock.open.fill", color: YGTheme.secondary)
                        }
                        .tint(YGTheme.accent)
                        .listRowBackground(YGTheme.card)

                        Toggle(isOn: $state.tweaks.dontDimOnAc) {
                            YGRowLabel("Keep Bright While Charging", icon: "bolt.fill", color: YGTheme.warn)
                        }
                        .tint(YGTheme.accent)
                        .listRowBackground(YGTheme.card)

                        Toggle(isOn: $state.tweaks.hideLowPowerAlerts) {
                            YGRowLabel("Hide Low Battery Alerts", icon: "battery.25", color: YGTheme.secondary)
                        }
                        .tint(YGTheme.accent)
                        .listRowBackground(YGTheme.card)

                        Toggle(isOn: $state.tweaks.neverBreadcrumb) {
                            YGRowLabel("Hide Back-to-App Breadcrumb", icon: "arrow.uturn.backward", color: YGTheme.secondary)
                        }
                        .tint(YGTheme.accent)
                        .listRowBackground(YGTheme.card)

                        Toggle(isOn: $state.tweaks.hideRespringLogo) {
                            YGRowLabel("Hide Respring Logo", icon: "eye.slash.fill", color: YGTheme.secondary)
                        }
                        .tint(YGTheme.accent)
                        .listRowBackground(YGTheme.card)

                        Toggle(isOn: $state.tweaks.disableThermalThrottling) {
                            YGRowLabel(
                                "Disable Thermal Throttling",
                                subtitle: "Raises CPU, GPU and brightness thermal mitigation limits",
                                icon: "flame.fill",
                                color: YGTheme.warn
                            )
                        }
                        .tint(YGTheme.warn)
                        .listRowBackground(YGTheme.card)

                        Toggle(isOn: $state.tweaks.metalHud) {
                            YGRowLabel("Metal Performance HUD", icon: "gauge.medium", color: YGTheme.blue)
                        }
                        .tint(YGTheme.accent)
                        .listRowBackground(YGTheme.card)

                        Toggle(isOn: $state.tweaks.visualizeTouches) {
                            YGRowLabel("Visualize Touches", icon: "dot.circle.and.hand.point.up.left.fill", color: YGTheme.blue)
                        }
                        .tint(YGTheme.accent)
                        .listRowBackground(YGTheme.card)
                    } header: {
                        Text("SpringBoard & System")
                    }

                    Section("Actions") {
                        Button {
                            YGHaptics.impact(.medium)
                            state.triggerRespring(withBackboard: false)
                        } label: {
                            YGRowLabel("Respring Now", icon: "arrow.clockwise", color: YGTheme.primary)
                        }
                        .listRowBackground(YGTheme.card)

                        if state.status?.jbRemoved == true {
                            Button {
                                YGHaptics.impact(.medium)
                                state.restoreJailbreak()
                            } label: {
                                YGRowLabel(
                                    "Restore Jailbreak",
                                    subtitle: "Restores Sileo, ElleKit, /var/jb and SSH",
                                    icon: "arrow.uturn.up.circle",
                                    color: YGTheme.accent
                                )
                            }
                            .disabled(state.isApplying || state.isRunningJbAction || state.status?.jbStashReady == false)
                            .listRowBackground(YGTheme.card)
                        } else {
                            Button(role: .destructive) {
                                YGHaptics.notify(.warning)
                                showRemoveJbAlert = true
                            } label: {
                                YGRowLabel(
                                    "Remove Jailbreak",
                                    subtitle: "Hides Sileo, ElleKit, /var/jb and SSH; keeps yigitzra1n",
                                    icon: "shield.slash",
                                    color: YGTheme.warn
                                )
                            }
                            .disabled(state.isApplying || state.isRunningJbAction)
                            .listRowBackground(YGTheme.card)
                        }

                        if !state.isA10Ios18 {
                            Button {
                                YGHaptics.impact(.medium)
                                showUserspaceRebootAlert = true
                            } label: {
                                YGRowLabel(
                                    "Userspace Reboot",
                                    subtitle: "Unloads or reloads ElleKit without losing tethered boot",
                                    icon: "power.circle",
                                    color: YGTheme.blue
                                )
                            }
                            .disabled(state.isApplying || state.isRunningJbAction)
                            .listRowBackground(YGTheme.card)
                        }

                        Button(role: .destructive) {
                            YGHaptics.notify(.warning)
                            showResetAlert = true
                        } label: {
                            YGRowLabel("Reset All Tweaks to Default", icon: "arrow.counterclockwise", color: YGTheme.danger)
                        }
                        .listRowBackground(YGTheme.card)
                    }
                }
                .scrollContentBackground(.hidden)
                .scrollDismissesKeyboard(.interactively)
                .background(YGTheme.bg)
                .refreshable {
                    state.refreshStatus()
                }
                .safeAreaInset(edge: .bottom, spacing: 0) {
                    if state.needsUserspaceReboot || state.isRunningJbAction {
                        if state.isA10Ios18 && !state.isRunningJbAction {
                            HStack(spacing: 10) {
                                Image(systemName: "cable.connector")
                                    .font(.subheadline.weight(.semibold))
                                    .foregroundColor(YGTheme.warn)
                                Text("Run Tethered Boot from your computer to apply changes. Avoid Userspace Reboot on A10 (disables Wi-Fi).")
                                    .font(.caption)
                                    .foregroundColor(YGTheme.primary)
                                    .fixedSize(horizontal: false, vertical: true)
                                Spacer(minLength: 4)
                                Button {
                                    YGHaptics.impact(.light)
                                    withAnimation(.easeInOut(duration: 0.2)) {
                                        state.needsUserspaceReboot = false
                                    }
                                } label: {
                                    Text("Got It")
                                        .font(.caption.weight(.semibold))
                                        .foregroundColor(.black)
                                        .padding(.horizontal, 12)
                                        .padding(.vertical, 8)
                                        .background(YGTheme.primary)
                                        .cornerRadius(8)
                                }
                            }
                            .padding(.horizontal, 14)
                            .padding(.vertical, 10)
                            .background(YGTheme.bg.opacity(0.96))
                            .overlay(Rectangle().frame(height: 0.5).foregroundColor(YGTheme.border), alignment: .top)
                            .transition(.move(edge: .bottom).combined(with: .opacity))
                        } else {
                            HStack(spacing: 10) {
                                if !state.isRunningJbAction {
                                    Button {
                                        YGHaptics.impact(.light)
                                        withAnimation(.easeInOut(duration: 0.2)) {
                                            state.needsUserspaceReboot = false
                                        }
                                    } label: {
                                        Text("Later")
                                            .font(.subheadline.weight(.medium))
                                            .foregroundColor(YGTheme.primary)
                                            .padding(.horizontal, 14)
                                            .padding(.vertical, 10)
                                            .background(YGTheme.cardElevated)
                                            .overlay(
                                                RoundedRectangle(cornerRadius: 10, style: .continuous)
                                                    .stroke(YGTheme.border, lineWidth: 1)
                                            )
                                            .cornerRadius(10)
                                    }
                                }

                                Button {
                                    YGHaptics.impact(.medium)
                                    state.triggerUserspaceReboot()
                                } label: {
                                    HStack(spacing: 6) {
                                        Spacer(minLength: 0)
                                        if state.isRunningJbAction {
                                            ProgressView()
                                                .tint(.black)
                                        } else {
                                            Image(systemName: "power.circle.fill")
                                                .font(.subheadline.weight(.semibold))
                                            Text("Reboot Userspace")
                                                .font(.subheadline.weight(.semibold))
                                        }
                                        Spacer(minLength: 0)
                                    }
                                    .foregroundColor(.black)
                                    .padding(.vertical, 10)
                                    .background(YGTheme.primary)
                                    .cornerRadius(10)
                                }
                                .disabled(state.isRunningJbAction)
                            }
                            .padding(.horizontal, 14)
                            .padding(.vertical, 10)
                            .background(YGTheme.bg.opacity(0.96))
                            .overlay(Rectangle().frame(height: 0.5).foregroundColor(YGTheme.border), alignment: .top)
                            .transition(.move(edge: .bottom).combined(with: .opacity))
                        }
                    } else if state.hasUnsavedChanges || state.isApplying {
                        HStack(spacing: 10) {
                            Button {
                                YGHaptics.impact(.light)
                                withAnimation(.easeInOut(duration: 0.2)) {
                                    state.tweaks = state.savedTweaks
                                }
                            } label: {
                                Text("Discard")
                                    .font(.subheadline.weight(.medium))
                                    .foregroundColor(YGTheme.primary)
                                    .padding(.horizontal, 14)
                                    .padding(.vertical, 10)
                                    .background(YGTheme.cardElevated)
                                    .overlay(
                                        RoundedRectangle(cornerRadius: 10, style: .continuous)
                                            .stroke(YGTheme.border, lineWidth: 1)
                                    )
                                    .cornerRadius(10)
                            }
                            .disabled(state.isApplying)

                            Button {
                                YGHaptics.impact(.medium)
                                state.applyChanges(respringAfter: true)
                            } label: {
                                HStack(spacing: 6) {
                                    Spacer(minLength: 0)
                                    if state.isApplying {
                                        ProgressView()
                                            .tint(.black)
                                    } else {
                                        Image(systemName: "checkmark.seal.fill")
                                            .font(.subheadline.weight(.semibold))
                                        Text(state.needsBackboardRestart ? "Apply & Restart Display" : "Apply & Respring")
                                            .font(.subheadline.weight(.semibold))
                                    }
                                    Spacer(minLength: 0)
                                }
                                .foregroundColor(.black)
                                .padding(.vertical, 10)
                                .background(YGTheme.primary)
                                .cornerRadius(10)
                            }
                            .disabled(state.isApplying)
                        }
                        .padding(.horizontal, 14)
                        .padding(.vertical, 10)
                        .background(YGTheme.bg.opacity(0.96))
                        .overlay(Rectangle().frame(height: 0.5).foregroundColor(YGTheme.border), alignment: .top)
                        .transition(.move(edge: .bottom).combined(with: .opacity))
                    }
                }
                .animation(.easeInOut(duration: 0.2), value: state.hasUnsavedChanges)
                .animation(.easeInOut(duration: 0.2), value: state.needsUserspaceReboot)
                .animation(.easeInOut(duration: 0.2), value: state.isRunningJbAction)
            }
            .background(YGTheme.bg)
            .toolbar(.hidden, for: .navigationBar)
            .toolbar {
                ToolbarItemGroup(placement: .keyboard) {
                    Spacer()
                    Button("Done") {
                        dismissKeyboard()
                    }
                    .foregroundColor(YGTheme.primary)
                }
            }
            .alert("Reset to Defaults", isPresented: $showResetAlert) {
                Button("Cancel", role: .cancel) {}
                Button("Reset & Respring", role: .destructive) {
                    YGHaptics.notify(.warning)
                    state.resetAllAndRespring()
                }
            } message: {
                Text("This restores the original MobileGestalt backup and removes all custom SpringBoard and display tweaks.")
            }
            .alert("Remove Jailbreak", isPresented: $showRemoveJbAlert) {
                Button("Cancel", role: .cancel) {}
                Button("Remove Jailbreak", role: .destructive) {
                    YGHaptics.notify(.warning)
                    state.removeJailbreak()
                }
            } message: {
                Text(state.isA10Ios18
                     ? "Sileo, ElleKit, /var/jb, procursus, shell symlinks and SSH will be stashed away so banking apps and games stop detecting jailbreak. yigitzra1n stays working and you can restore jailbreak anytime here. Run Tethered Boot from your computer afterward (Userspace Reboot disables Wi-Fi on A10)."
                     : "Sileo, ElleKit, /var/jb, procursus, shell symlinks and SSH will be stashed away so banking apps and games stop detecting jailbreak. yigitzra1n stays working and you can restore jailbreak anytime here. Run Userspace Reboot afterward.")
            }
            .alert("Userspace Reboot", isPresented: $showUserspaceRebootAlert) {
                Button("Cancel", role: .cancel) {}
                Button("Restart Userspace") {
                    YGHaptics.impact(.medium)
                    state.triggerUserspaceReboot()
                }
            } message: {
                Text("Restarts launchd and all apps to unload or reload ElleKit without rebooting the kernel.")
            }
        }
    }
}

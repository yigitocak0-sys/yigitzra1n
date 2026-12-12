import SwiftUI
import UIKit

enum YGTheme {
    static let bg = Color.black
    static let card = Color(red: 0.08, green: 0.08, blue: 0.095)
    static let border = Color.white.opacity(0.09)
    static let primary = Color(red: 0.96, green: 0.96, blue: 0.97)
    static let secondary = Color(red: 0.56, green: 0.56, blue: 0.60)
    static let accent = Color(red: 0.25, green: 0.82, blue: 0.52)
    static let warn = Color(red: 0.95, green: 0.68, blue: 0.22)
    static let danger = Color(red: 0.94, green: 0.30, blue: 0.30)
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
                        .frame(maxWidth: 210, maxHeight: 46)
                } else {
                    Text("yigitzra1n")
                        .font(.system(size: 28, weight: .bold, design: .serif))
                        .foregroundColor(YGTheme.primary)
                }

                HStack {
                    Spacer()
                    Button(action: onRefresh) {
                        Image(systemName: "arrow.clockwise")
                            .font(.system(size: 16, weight: .medium))
                            .foregroundColor(YGTheme.secondary)
                            .frame(width: 36, height: 36)
                    }
                    .buttonStyle(.plain)
                }
            }

            if let upd = updateText {
                HStack(spacing: 6) {
                    ProgressView()
                        .scaleEffect(0.75)
                    Text(upd)
                }
                .font(.system(size: 12, weight: .medium, design: .monospaced))
                .foregroundColor(YGTheme.accent)
            } else if let st = status {
                HStack(spacing: 8) {
                    Text("iPhone 6s")
                    Text("·")
                    Text(st.board)
                    Text("·")
                    Text("iOS \(st.iosVersion)")
                }
                .font(.system(size: 12, weight: .medium, design: .monospaced))
                .foregroundColor(YGTheme.secondary)
            } else if isLoading {
                HStack(spacing: 6) {
                    ProgressView()
                        .scaleEffect(0.75)
                    Text("Loading device info...")
                }
                .font(.system(size: 12, design: .monospaced))
                .foregroundColor(YGTheme.secondary)
            } else {
                Button(action: onRefresh) {
                    Label("Failed to load device info — Retry", systemImage: "arrow.clockwise")
                        .font(.system(size: 12, weight: .medium, design: .monospaced))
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

    private func dismissKeyboard() {
        UIApplication.shared.sendAction(#selector(UIResponder.resignFirstResponder), to: nil, from: nil, for: nil)
    }

    private var hasDynamicIsland: Binding<Bool> {
        Binding(
            get: { state.tweaks.dynamicIslandSubtype == 2556 || state.tweaks.dynamicIslandSubtype == 2796 },
            set: { enabled in
                if enabled {
                    state.tweaks.dynamicIslandSubtype = 2556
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
        )
    }

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                BrandHeaderView(status: state.status, isLoading: state.isLoading, updateText: state.updateStatusText) {
                    state.refreshStatus()
                }

                List {
                    if let err = state.errorMessage {
                        Section {
                            HStack(spacing: 10) {
                                Image(systemName: "exclamationmark.triangle.fill")
                                    .foregroundColor(YGTheme.danger)
                                Text(err)
                                    .font(.footnote)
                                    .foregroundColor(YGTheme.primary)
                            }
                            .listRowBackground(YGTheme.card)
                        }
                    }

                    if let banner = state.infoBanner {
                        Section {
                            HStack(spacing: 10) {
                                Image(systemName: "checkmark.circle.fill")
                                    .foregroundColor(YGTheme.accent)
                                Text(banner)
                                    .font(.footnote)
                                    .foregroundColor(YGTheme.primary)
                            }
                            .listRowBackground(YGTheme.card)
                        }
                    }

                    Section {
                        Toggle(isOn: hasDynamicIsland) {
                            VStack(alignment: .leading, spacing: 2) {
                                Label("Dynamic Island", systemImage: "capsule.inset.filled")
                                Text("Dynamic Island and adapted status bar on iPhone 6s")
                                    .font(.caption2)
                                    .foregroundColor(YGTheme.secondary)
                            }
                        }
                        .listRowBackground(YGTheme.card)

                        if state.tweaks.dynamicIslandSubtype == 2556 || state.tweaks.dynamicIslandSubtype == 2796 {
                            Picker(selection: $state.tweaks.dynamicIslandSubtype) {
                                Text("iPhone 14 Pro (2556)").tag(2556)
                                Text("iPhone 14 Pro Max (2796)").tag(2796)
                            } label: {
                                Label("Island Profile", systemImage: "rectangle.compress.vertical")
                            }
                            .listRowBackground(YGTheme.card)

                            Toggle(isOn: $state.tweaks.fixDiCorners) {
                                VStack(alignment: .leading, spacing: 2) {
                                    Label("Corner Radius Fix", systemImage: "square.on.circle")
                                    Text("Smooths the idle pill corners into a clean capsule")
                                        .font(.caption2)
                                        .foregroundColor(YGTheme.secondary)
                                }
                            }
                            .listRowBackground(YGTheme.card)

                            Toggle(isOn: $state.tweaks.compactDi) {
                                VStack(alignment: .leading, spacing: 2) {
                                    Label("Compact Island (iPhone 18 Pro)", systemImage: "capsule.portrait.inset.filled")
                                    Text("Slimmer and narrower Dynamic Island (96x32 pt)")
                                        .font(.caption2)
                                        .foregroundColor(YGTheme.secondary)
                                }
                            }
                            .listRowBackground(YGTheme.card)

                            Toggle(isOn: $state.tweaks.homeSafeArea) {
                                VStack(alignment: .leading, spacing: 2) {
                                    Label("Home Screen Top Inset", systemImage: "rectangle.inset.topthird.filled")
                                    Text("Shifts home screen icons and widgets below the island")
                                        .font(.caption2)
                                        .foregroundColor(YGTheme.secondary)
                                }
                            }
                            .listRowBackground(YGTheme.card)

                            Toggle(isOn: $state.tweaks.diInScreenshots) {
                                Label("Show in Screenshots", systemImage: "camera.viewfinder")
                            }
                            .listRowBackground(YGTheme.card)

                            Picker(selection: $state.tweaks.statusBarStyle) {
                                Text("Classic (iPhone 6s)").tag("")
                                Text("Dynamic Island (Split)").tag("dynamic_split")
                            } label: {
                                Label("Status Bar Style", systemImage: "menubar.rectangle")
                            }
                            .listRowBackground(YGTheme.card)
                        }
                    } header: {
                        Text("Dynamic Island")
                    } footer: {
                        Text("Turning off Dynamic Island automatically restores the classic iPhone status bar.")
                    }

                    Section {
                        Toggle(isOn: $state.tweaks.tapToWake) {
                            VStack(alignment: .leading, spacing: 2) {
                                Label("Tap to Wake", systemImage: "hand.tap")
                                Text("Experimental — iPhone 6s display may not support touch while asleep")
                                    .font(.caption2)
                                    .foregroundColor(YGTheme.secondary)
                            }
                        }
                        .listRowBackground(YGTheme.card)

                        Toggle(isOn: $state.tweaks.alwaysOnDisplay) {
                            VStack(alignment: .leading, spacing: 2) {
                                Label("Always-On Display (AOD)", systemImage: "moon.stars")
                                Text("Enables the toggle in Settings > Display & Brightness (higher battery use on LCD)")
                                    .font(.caption2)
                                    .foregroundColor(YGTheme.secondary)
                            }
                        }
                        .listRowBackground(YGTheme.card)

                        Toggle(isOn: $state.tweaks.stageManager) {
                            Label("Stage Manager (Experimental)", systemImage: "squares.leading.rectangle")
                        }
                        .listRowBackground(YGTheme.card)

                        Toggle(isOn: $state.tweaks.ipadApps) {
                            Label("iPad Apps Support", systemImage: "ipad")
                        }
                        .listRowBackground(YGTheme.card)

                        Toggle(isOn: $state.tweaks.disableShutter) {
                            Label("Disable Camera Shutter Sound", systemImage: "speaker.slash")
                        }
                        .listRowBackground(YGTheme.card)
                    } header: {
                        Text("Hardware & MobileGestalt")
                    }

                    Section {
                        HStack {
                            Text("Lock Screen Footnote")
                                .foregroundColor(YGTheme.secondary)
                            TextField("Empty (off)", text: $state.tweaks.lockscreenFootnote)
                                .multilineTextAlignment(.trailing)
                        }
                        .listRowBackground(YGTheme.card)

                        HStack {
                            Text("Model Name")
                                .foregroundColor(YGTheme.secondary)
                            TextField(state.tweaks.origModelName, text: $state.tweaks.modelName)
                                .multilineTextAlignment(.trailing)
                        }
                        .listRowBackground(YGTheme.card)

                        Toggle(isOn: $state.tweaks.showBuildNumber) {
                            Label("Show Build Number in Status Bar", systemImage: "number")
                        }
                        .listRowBackground(YGTheme.card)

                        Toggle(isOn: $state.tweaks.disableSecondsHand) {
                            Label("Disable Clock Seconds Hand", systemImage: "clock")
                        }
                        .listRowBackground(YGTheme.card)
                    } header: {
                        Text("Status Bar & Lock Screen")
                    }

                    Section {
                        Toggle(isOn: $state.tweaks.dontLockAfterRespring) {
                            Label("Don't Lock After Respring", systemImage: "lock.open")
                        }
                        .listRowBackground(YGTheme.card)

                        Toggle(isOn: $state.tweaks.dontDimOnAc) {
                            Label("Don't Dim While Charging", systemImage: "bolt.fill")
                        }
                        .listRowBackground(YGTheme.card)

                        Toggle(isOn: $state.tweaks.hideLowPowerAlerts) {
                            Label("Hide Low Battery Alerts", systemImage: "battery.25")
                        }
                        .listRowBackground(YGTheme.card)

                        Toggle(isOn: $state.tweaks.neverBreadcrumb) {
                            Label("Hide Back-to-App Breadcrumb", systemImage: "arrow.uturn.backward")
                        }
                        .listRowBackground(YGTheme.card)

                        Toggle(isOn: $state.tweaks.hideRespringLogo) {
                            Label("Hide Respring Logo", systemImage: "eye.slash")
                        }
                        .listRowBackground(YGTheme.card)

                        Toggle(isOn: $state.tweaks.metalHud) {
                            Label("Metal Performance HUD", systemImage: "gauge.medium")
                        }
                        .listRowBackground(YGTheme.card)

                        Toggle(isOn: $state.tweaks.visualizeTouches) {
                            Label("Visualize Touches", systemImage: "dot.circle.and.hand.point.up.left.fill")
                        }
                        .listRowBackground(YGTheme.card)

                        Toggle(isOn: $state.tweaks.disableThermalThrottling) {
                            VStack(alignment: .leading, spacing: 2) {
                                Label("Disable Thermal Throttling", systemImage: "flame.slash")
                                Text("Prevents CPU and brightness throttling under load (95°C safety limit kept)")
                                    .font(.caption2)
                                    .foregroundColor(YGTheme.secondary)
                            }
                        }
                        .listRowBackground(YGTheme.card)

                        Toggle(isOn: $state.tweaks.disableOta) {
                            Label("Block OTA Updates", systemImage: "shield.lefthalf.filled")
                        }
                        .listRowBackground(YGTheme.card)
                    } header: {
                        Text("SpringBoard & System")
                    }

                    Section {
                        Button {
                            state.applyChanges(respringAfter: true)
                        } label: {
                            HStack {
                                Spacer()
                                if state.isApplying {
                                    ProgressView()
                                        .tint(.black)
                                } else {
                                    Label(
                                        state.needsBackboardRestart ? "Apply & Restart Display" : "Apply & Respring",
                                        systemImage: "checkmark.seal.fill"
                                    )
                                    .font(.headline)
                                }
                                Spacer()
                            }
                            .padding(.vertical, 6)
                        }
                        .disabled(state.isApplying)
                        .foregroundColor(.black)
                        .listRowBackground(YGTheme.primary)

                        Button {
                            state.triggerRespring(withBackboard: false)
                        } label: {
                            Label("Respring Only", systemImage: "arrow.clockwise")
                                .foregroundColor(YGTheme.primary)
                        }
                        .listRowBackground(YGTheme.card)

                        Button(role: .destructive) {
                            showResetAlert = true
                        } label: {
                            Label("Reset All Tweaks to Default", systemImage: "arrow.counterclockwise")
                                .foregroundColor(YGTheme.danger)
                        }
                        .listRowBackground(YGTheme.card)
                    }
                }
                .scrollContentBackground(.hidden)
                .scrollDismissesKeyboard(.interactively)
                .background(YGTheme.bg)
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
                    state.resetAllAndRespring()
                }
            } message: {
                Text("This restores the original MobileGestalt backup and removes all custom SpringBoard and display tweaks.")
            }
        }
    }
}

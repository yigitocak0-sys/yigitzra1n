import SwiftUI

struct UpdatesView: View {
    @EnvironmentObject var state: AppState
    @State private var showInstalledPatches = false
    @State private var showOlderReleases = false

    private var latestAppAsset: (release: GitHubRelease, asset: GitHubAsset)? {
        for rel in state.releases {
            if let asset = rel.assets.first(where: { $0.name == "yigitzra1n-app.zip" }) {
                return (rel, asset)
            }
        }
        return nil
    }

    private var installedOtaPatches: [OtaPatchItem] {
        guard let m = state.otaManifest else { return [] }
        return m.patches.filter { !state.isPatchOutdated(id: $0.id, remoteVersion: $0.version) }
    }

    var body: some View {
        NavigationStack {
            List {
                Section {
                    HStack(spacing: 12) {
                        YGIconBadge(systemName: "sparkles", color: YGTheme.accent)
                        VStack(alignment: .leading, spacing: 2) {
                            Text("yigitzra1n v\(YIGITZRA1N_APP_VERSION)")
                                .font(.headline)
                                .foregroundColor(YGTheme.primary)
                            if let st = state.status {
                                Text("\(st.deviceDisplayName) · \(st.board) · iOS \(st.iosVersion)")
                                    .font(.caption.monospaced())
                                    .foregroundColor(YGTheme.secondary)
                            }
                        }
                        Spacer()
                    }
                    .padding(.vertical, 3)
                    .listRowBackground(YGTheme.card)

                    if let pending = state.pendingRestartVersion {
                        Button {
                            YGHaptics.impact(.medium)
                            state.restartAppNow()
                        } label: {
                            HStack {
                                Spacer()
                                Label("Restart to Apply (\(pending))", systemImage: "arrow.triangle.2.circlepath.circle.fill")
                                    .font(.headline)
                                Spacer()
                            }
                            .padding(.vertical, 6)
                        }
                        .foregroundColor(.black)
                        .listRowBackground(YGTheme.primary)
                    } else if let pair = latestAppAsset, state.isUpdateAvailable(release: pair.release, asset: pair.asset) {
                        Button {
                            YGHaptics.impact(.medium)
                            state.performSelfUpdate(release: pair.release, asset: pair.asset, auto: false)
                        } label: {
                            HStack {
                                Spacer()
                                if state.isUpdatingApp {
                                    ProgressView()
                                        .tint(.black)
                                } else {
                                    Label("Update App (\(pair.release.tagName))", systemImage: "arrow.down.circle.fill")
                                        .font(.headline)
                                }
                                Spacer()
                            }
                            .padding(.vertical, 6)
                        }
                        .disabled(state.isUpdatingApp)
                        .foregroundColor(.black)
                        .listRowBackground(YGTheme.primary)
                    } else if !state.releases.isEmpty && !state.isLoadingReleases {
                        HStack(spacing: 10) {
                            Image(systemName: "checkmark.circle.fill")
                                .foregroundColor(YGTheme.accent)
                            Text("App is up to date (v\(YIGITZRA1N_APP_VERSION))")
                                .font(.subheadline)
                                .foregroundColor(YGTheme.primary)
                        }
                        .listRowBackground(YGTheme.card)
                    }
                } header: {
                    Text("yigitzra1n App")
                }

                Section {
                    if state.isA10Ios18 && state.otaManifest == nil && !state.isLoadingOta {
                        let osLabel = state.status?.iosMajorLabel ?? (DevicePlatform.isIos26 ? "iOS 26" : "iOS 18")
                        HStack(spacing: 10) {
                            Image(systemName: "checkmark.circle.fill")
                                .foregroundColor(YGTheme.accent)
                            Text("\(state.deviceDisplayName) (\(osLabel)) — system patches are up to date (v\(YIGITZRA1N_APP_VERSION))")
                                .font(.subheadline)
                                .foregroundColor(YGTheme.primary)
                        }
                        .listRowBackground(YGTheme.card)
                    } else if state.hasPendingAppUpdate {
                        HStack(spacing: 10) {
                            Image(systemName: "exclamationmark.triangle.fill")
                                .foregroundColor(YGTheme.warn)
                            Text(state.pendingRestartVersion != nil
                                 ? "Restart yigitzra1n.app above before applying the latest OTA patches."
                                 : "Update and restart yigitzra1n.app first so the helper supports all latest OTA patches.")
                                .font(.footnote)
                                .foregroundColor(YGTheme.primary)
                        }
                        .listRowBackground(YGTheme.card)
                    } else if state.otaNeedsRespring {
                        Button {
                            YGHaptics.impact(.medium)
                            state.otaNeedsRespring = false
                            state.triggerRespring(withBackboard: false)
                        } label: {
                            HStack {
                                Spacer()
                                Label("Respring to Apply Changes", systemImage: "arrow.triangle.2.circlepath.circle.fill")
                                    .font(.headline)
                                Spacer()
                            }
                            .padding(.vertical, 6)
                        }
                        .foregroundColor(.black)
                        .listRowBackground(YGTheme.primary)
                    } else if !state.pendingOtaPatches.isEmpty, state.otaZipAsset != nil {
                        Button {
                            YGHaptics.impact(.medium)
                            state.applyOtaPatch(patchId: "all")
                        } label: {
                            HStack {
                                Spacer()
                                if state.isApplyingOta {
                                    ProgressView()
                                        .tint(.black)
                                } else {
                                    Label("Install All OTA Patches (\(state.pendingOtaPatches.count))", systemImage: "arrow.down.circle.fill")
                                        .font(.headline)
                                }
                                Spacer()
                            }
                            .padding(.vertical, 6)
                        }
                        .disabled(state.isApplyingOta)
                        .foregroundColor(.black)
                        .listRowBackground(YGTheme.primary)
                    } else if state.otaManifest != nil && !state.isLoadingOta {
                        HStack(spacing: 10) {
                            Image(systemName: "checkmark.circle.fill")
                                .foregroundColor(YGTheme.accent)
                            Text("All on-device OTA patches are up to date")
                                .font(.subheadline)
                                .foregroundColor(YGTheme.primary)
                        }
                        .listRowBackground(YGTheme.card)
                    }

                    if state.otaNeedsReboot {
                        HStack(spacing: 8) {
                            Image(systemName: "power.circle.fill")
                                .foregroundColor(YGTheme.warn)
                            Text("Full reboot (Power off -> DFU -> Boot) is recommended so Jetsam/system limits take full effect.")
                                .font(.footnote)
                                .foregroundColor(YGTheme.primary)
                        }
                        .listRowBackground(YGTheme.card)
                    }

                    if let otaMsg = state.otaStatusText {
                        HStack(spacing: 8) {
                            if state.isApplyingOta {
                                ProgressView()
                            } else {
                                Image(systemName: "checkmark.circle.fill")
                                    .foregroundColor(YGTheme.accent)
                            }
                            Text(otaMsg)
                                .font(.footnote)
                                .foregroundColor(YGTheme.primary)
                        }
                        .listRowBackground(YGTheme.card)
                    }

                    if let otaErr = state.otaError {
                        HStack(spacing: 8) {
                            Image(systemName: "exclamationmark.triangle.fill")
                                .foregroundColor(YGTheme.danger)
                            Text(otaErr)
                                .font(.footnote)
                                .foregroundColor(YGTheme.primary)
                        }
                        .listRowBackground(YGTheme.card)
                    }

                    ForEach(state.otaWarnings, id: \.self) { warn in
                        HStack(spacing: 8) {
                            Image(systemName: "exclamationmark.triangle.fill")
                                .foregroundColor(YGTheme.warn)
                            Text(warn)
                                .font(.footnote)
                                .foregroundColor(YGTheme.primary)
                        }
                        .listRowBackground(YGTheme.card)
                    }

                    if !state.pendingOtaPatches.isEmpty {
                        ForEach(state.pendingOtaPatches) { p in
                            otaPatchRow(p, isOutdated: true)
                        }
                    }

                    if !installedOtaPatches.isEmpty {
                        DisclosureGroup(isExpanded: $showInstalledPatches) {
                            ForEach(installedOtaPatches) { p in
                                otaPatchRow(p, isOutdated: false)
                            }

                            if state.otaZipAsset != nil {
                                Button {
                                    YGHaptics.impact(.medium)
                                    state.applyOtaPatch(patchId: "force-all")
                                } label: {
                                    HStack {
                                        Label("Force Re-Patch All OTA Patches", systemImage: "arrow.clockwise.circle")
                                            .font(.subheadline)
                                            .foregroundColor(YGTheme.primary)
                                        Spacer()
                                        if state.isApplyingOta {
                                            ProgressView()
                                        }
                                    }
                                }
                                .disabled(state.isApplyingOta || state.hasPendingAppUpdate)
                            }
                        } label: {
                            HStack(spacing: 10) {
                                YGIconBadge(systemName: "checkmark.shield.fill", color: YGTheme.accent)
                                Text("Installed OTA Patches (\(installedOtaPatches.count))")
                                    .font(.subheadline.weight(.medium))
                                    .foregroundColor(YGTheme.primary)
                            }
                        }
                        .listRowBackground(YGTheme.card)
                    }

                    if !state.isA10Ios18, let desktopList = state.otaManifest?.desktopOnly, !desktopList.isEmpty {
                        ForEach(desktopList) { dp in
                            let cur = state.installedPatchVersion(for: dp.id)
                            let outdated = state.isPatchOutdated(id: dp.id, remoteVersion: dp.version)
                            HStack(spacing: 10) {
                                YGIconBadge(systemName: "desktopcomputer", color: outdated ? YGTheme.warn : YGTheme.secondary)
                                VStack(alignment: .leading, spacing: 2) {
                                    Text(dp.title)
                                        .font(.subheadline.weight(.medium))
                                        .foregroundColor(YGTheme.primary)
                                    Text(dp.note)
                                        .font(.caption2)
                                        .foregroundColor(YGTheme.secondary)
                                    Text(cur.isEmpty ? "Not installed (target v\(dp.version))" : (outdated ? "v\(cur) -> v\(dp.version)" : "v\(cur)"))
                                        .font(.caption2.monospaced())
                                        .foregroundColor(outdated ? YGTheme.warn : YGTheme.secondary)
                                }
                                Spacer(minLength: 6)
                                if !outdated {
                                    Image(systemName: "checkmark.circle.fill")
                                        .foregroundColor(YGTheme.accent)
                                }
                            }
                            .padding(.vertical, 2)
                            .listRowBackground(YGTheme.card)
                        }
                    } else if state.otaManifest == nil && state.isLoadingOta {
                        HStack(spacing: 10) {
                            ProgressView()
                            Text("Loading OTA patch catalog...")
                                .font(.footnote)
                                .foregroundColor(YGTheme.secondary)
                        }
                        .listRowBackground(YGTheme.card)
                    } else if state.otaManifest == nil && !state.isA10Ios18 {
                        if let localPatches = state.status?.installedPatches, !localPatches.isEmpty {
                            DisclosureGroup(isExpanded: $showInstalledPatches) {
                                ForEach(localPatches.keys.sorted(), id: \.self) { k in
                                    HStack {
                                        Text(k)
                                            .font(.caption.monospaced())
                                            .foregroundColor(YGTheme.primary)
                                        Spacer()
                                        Text("v\(localPatches[k] ?? "?")")
                                            .font(.caption2.monospaced())
                                            .foregroundColor(YGTheme.secondary)
                                    }
                                    .listRowBackground(YGTheme.card)
                                }
                            } label: {
                                HStack(spacing: 10) {
                                    YGIconBadge(systemName: "checkmark.shield.fill", color: YGTheme.accent)
                                    Text("Installed Patches (\(localPatches.count))")
                                        .font(.subheadline.weight(.medium))
                                        .foregroundColor(YGTheme.primary)
                                }
                            }
                            .listRowBackground(YGTheme.card)
                        }
                        Text("Pull down to check GitHub Releases for OTA updates.")
                            .font(.footnote)
                            .foregroundColor(YGTheme.secondary)
                            .listRowBackground(YGTheme.card)
                    }
                } header: {
                    Text(state.isA10Ios18 ? "System Patches (\(state.deviceDisplayName))" : "System Patches (OTA)")
                } footer: {
                    let osLabel = state.status?.iosMajorLabel ?? (DevicePlatform.isIos26 ? "iOS 26" : "iOS 18")
                    Text(state.isA10Ios18
                         ? "\(state.deviceDisplayName) (A10 · \(osLabel)) uses its own dedicated patch channel separate from iPhone 6s."
                         : "Daemon, baseband, audio, Siri and tweak patches install directly on-device. Kernel and IPSW patches require yigitzra1n patch on Mac or Linux followed by DFU + Boot.")
                }

                if let err = state.releasesError {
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

                if !state.releases.isEmpty {
                    Section("Release Notes") {
                        if let latest = state.releases.first {
                            releaseBlock(latest)
                        }
                        if state.releases.count > 1 {
                            DisclosureGroup(isExpanded: $showOlderReleases) {
                                ForEach(Array(state.releases.dropFirst())) { rel in
                                    releaseBlock(rel)
                                }
                            } label: {
                                Text("Previous Releases (\(state.releases.count - 1))")
                                    .font(.subheadline.weight(.medium))
                                    .foregroundColor(YGTheme.secondary)
                            }
                            .listRowBackground(YGTheme.card)
                        }
                    }
                }
            }
            .scrollContentBackground(.hidden)
            .background(Color.clear)
            .safeAreaInset(edge: .bottom, spacing: 0) {
                Color.clear.frame(height: YGLayoutMetrics.floatingTabBarClearance)
            }
            .navigationTitle("Updates")
            .navigationBarTitleDisplayMode(.inline)
            .refreshable {
                state.refreshStatus()
                state.loadReleases()
            }
            .toolbar {
                ToolbarItem(placement: .navigationBarTrailing) {
                    Button {
                        YGHaptics.impact(.light)
                        state.refreshStatus()
                        state.loadReleases()
                    } label: {
                        if state.isLoadingReleases || state.isLoadingOta {
                            ProgressView()
                        } else {
                            Image(systemName: "arrow.clockwise")
                                .foregroundColor(YGTheme.secondary)
                        }
                    }
                    .disabled(state.isLoadingReleases || state.isLoadingOta)
                }
            }
            .onAppear {
                if state.releases.isEmpty {
                    state.loadReleases()
                }
            }
        }
    }

    private func otaPatchRow(_ p: OtaPatchItem, isOutdated: Bool) -> some View {
        let cur = state.installedPatchVersion(for: p.id)
        return HStack(spacing: 10) {
            VStack(alignment: .leading, spacing: 3) {
                Text(p.title)
                    .font(.subheadline.weight(.medium))
                    .foregroundColor(YGTheme.primary)
                Text(p.summary)
                    .font(.caption2)
                    .foregroundColor(YGTheme.secondary)
                Text(cur.isEmpty ? "New -> v\(p.version)" : (isOutdated ? "v\(cur) -> v\(p.version)" : "v\(cur)"))
                    .font(.caption2.monospaced())
                    .foregroundColor(isOutdated ? YGTheme.accent : YGTheme.secondary)
            }
            Spacer(minLength: 8)
            if state.otaZipAsset != nil {
                if isOutdated {
                    Button("Install") {
                        YGHaptics.impact(.medium)
                        state.applyOtaPatch(patchId: p.id)
                    }
                    .font(.caption.weight(.semibold))
                    .foregroundColor(.black)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 6)
                    .background(YGTheme.primary)
                    .cornerRadius(8)
                    .buttonStyle(.plain)
                    .disabled(state.isApplyingOta || state.hasPendingAppUpdate)
                } else {
                    Button("Re-apply") {
                        YGHaptics.impact(.light)
                        state.applyOtaPatch(patchId: p.id)
                    }
                    .font(.caption2.weight(.medium))
                    .foregroundColor(YGTheme.primary)
                    .padding(.horizontal, 8)
                    .padding(.vertical, 5)
                    .overlay(
                        RoundedRectangle(cornerRadius: 7)
                            .stroke(YGTheme.border, lineWidth: 1)
                    )
                    .buttonStyle(.plain)
                    .disabled(state.isApplyingOta || state.hasPendingAppUpdate)
                }
            } else if !isOutdated {
                Image(systemName: "checkmark.circle.fill")
                    .foregroundColor(YGTheme.accent)
            }
        }
        .padding(.vertical, 3)
        .listRowBackground(YGTheme.card)
    }

    private func releaseBlock(_ rel: GitHubRelease) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(rel.tagName)
                    .font(.headline.monospaced())
                    .foregroundColor(YGTheme.primary)
                Spacer()
                if let dt = rel.publishedAt {
                    Text(String(dt.prefix(10)))
                        .font(.caption.monospaced())
                        .foregroundColor(YGTheme.secondary)
                }
            }
            if let body = rel.body, !body.isEmpty {
                Text(cleanReleaseBody(body))
                    .font(.caption)
                    .foregroundColor(YGTheme.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(.vertical, 4)
        .listRowBackground(YGTheme.card)
    }

    private func cleanReleaseBody(_ raw: String) -> String {
        raw.replacingOccurrences(of: "## ", with: "")
            .replacingOccurrences(of: "### ", with: "")
            .replacingOccurrences(of: "**", with: "")
            .replacingOccurrences(of: "`", with: "")
            .trimmingCharacters(in: .whitespacesAndNewlines)
    }
}

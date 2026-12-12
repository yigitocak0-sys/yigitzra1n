import SwiftUI

struct UpdatesView: View {
    @EnvironmentObject var state: AppState

    private var latestAppAsset: (release: GitHubRelease, asset: GitHubAsset)? {
        for rel in state.releases {
            if let asset = rel.assets.first(where: { $0.name == "yigitzra1n-app.zip" }) {
                return (rel, asset)
            }
        }
        return nil
    }

    var body: some View {
        NavigationStack {
            List {
                Section("Installed Version") {
                    rowItem("yigitzra1n App", "v\(YIGITZRA1N_APP_VERSION)")
                    if let st = state.status {
                        rowItem("System", "iOS \(st.iosVersion) (\(st.buildVersion))")
                        rowItem("Hardware", "\(st.productType) · \(st.board)")
                    }
                }

                Section {
                    if let pending = state.pendingRestartVersion {
                        Button {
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
                            Text("Up to date (v\(YIGITZRA1N_APP_VERSION))")
                                .font(.subheadline)
                                .foregroundColor(YGTheme.primary)
                        }
                        .listRowBackground(YGTheme.card)
                    }

                    Button {
                        state.loadReleases()
                    } label: {
                        HStack {
                            Label("Check GitHub Releases", systemImage: "arrow.clockwise")
                                .foregroundColor(YGTheme.primary)
                            Spacer()
                            if state.isLoadingReleases {
                                ProgressView()
                            }
                        }
                    }
                    .disabled(state.isLoadingReleases)
                    .listRowBackground(YGTheme.card)
                } header: {
                    Text("Auto-Update")
                } footer: {
                    Text("yigitzra1n checks for new app updates on launch and asks before restarting after an update is installed.")
                }

                Section {
                    if state.otaNeedsRespring {
                        Button {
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

                    if let manifest = state.otaManifest {
                        ForEach(manifest.patches) { p in
                            let cur = state.installedPatchVersion(for: p.id)
                            let outdated = state.isPatchOutdated(id: p.id, remoteVersion: p.version)
                            HStack(spacing: 10) {
                                VStack(alignment: .leading, spacing: 3) {
                                    Text(p.title)
                                        .font(.subheadline.weight(.medium))
                                        .foregroundColor(YGTheme.primary)
                                    Text(p.summary)
                                        .font(.caption)
                                        .foregroundColor(YGTheme.secondary)
                                    Text(cur.isEmpty ? "Not recorded -> v\(p.version)" : (outdated ? "v\(cur) -> v\(p.version)" : "v\(cur)"))
                                        .font(.caption2.monospaced())
                                        .foregroundColor(outdated ? YGTheme.primary : YGTheme.secondary)
                                }
                                Spacer(minLength: 8)
                                if state.otaZipAsset != nil {
                                    if outdated {
                                        Button("Install") {
                                            state.applyOtaPatch(patchId: p.id)
                                        }
                                        .font(.caption.weight(.semibold))
                                        .foregroundColor(.black)
                                        .padding(.horizontal, 10)
                                        .padding(.vertical, 6)
                                        .background(YGTheme.primary)
                                        .cornerRadius(8)
                                        .buttonStyle(.plain)
                                        .disabled(state.isApplyingOta)
                                    } else {
                                        Button("Re-apply") {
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
                                        .disabled(state.isApplyingOta)
                                    }
                                } else if !outdated {
                                    Image(systemName: "checkmark.circle.fill")
                                        .foregroundColor(YGTheme.accent)
                                }
                            }
                            .padding(.vertical, 3)
                            .listRowBackground(YGTheme.card)
                        }

                        if state.otaZipAsset != nil {
                            Button {
                                state.applyOtaPatch(patchId: "force-all")
                            } label: {
                                HStack {
                                    Label("Force Re-Patch All OTA Patches", systemImage: "arrow.clockwise.circle")
                                        .foregroundColor(YGTheme.primary)
                                    Spacer()
                                    if state.isApplyingOta {
                                        ProgressView()
                                    }
                                }
                            }
                            .disabled(state.isApplyingOta)
                            .listRowBackground(YGTheme.card)
                        }

                        Button {
                            state.refreshStatus()
                            state.loadReleases()
                        } label: {
                            HStack {
                                Label("Check for Patches", systemImage: "arrow.clockwise")
                                    .foregroundColor(YGTheme.primary)
                                Spacer()
                                if state.isLoadingOta || state.isLoadingReleases {
                                    ProgressView()
                                }
                            }
                        }
                        .disabled(state.isLoadingOta || state.isLoadingReleases)
                        .listRowBackground(YGTheme.card)

                        if let desktopList = manifest.desktopOnly, !desktopList.isEmpty {
                            ForEach(desktopList) { dp in
                                let cur = state.installedPatchVersion(for: dp.id)
                                let outdated = state.isPatchOutdated(id: dp.id, remoteVersion: dp.version)
                                HStack(spacing: 10) {
                                    VStack(alignment: .leading, spacing: 3) {
                                        Text(dp.title)
                                            .font(.subheadline.weight(.medium))
                                            .foregroundColor(YGTheme.primary)
                                        Text(dp.note)
                                            .font(.caption)
                                            .foregroundColor(YGTheme.secondary)
                                        Text(cur.isEmpty ? "Not installed (target v\(dp.version))" : (outdated ? "v\(cur) -> v\(dp.version)" : "v\(cur)"))
                                            .font(.caption2.monospaced())
                                            .foregroundColor(YGTheme.secondary)
                                    }
                                    Spacer(minLength: 8)
                                    if outdated {
                                        Label("Mac/Linux", systemImage: "desktopcomputer")
                                            .font(.caption2.monospaced())
                                            .foregroundColor(YGTheme.secondary)
                                    } else {
                                        Image(systemName: "checkmark.circle.fill")
                                            .foregroundColor(YGTheme.accent)
                                    }
                                }
                                .padding(.vertical, 3)
                                .listRowBackground(YGTheme.card)
                            }
                        }
                    } else if state.isLoadingOta {
                        HStack(spacing: 10) {
                            ProgressView()
                            Text("Loading OTA patch catalog...")
                                .font(.footnote)
                                .foregroundColor(YGTheme.secondary)
                        }
                        .listRowBackground(YGTheme.card)
                    } else {
                        Text("No OTA patch catalog published on GitHub Releases yet. Tap Check GitHub Releases above to refresh.")
                            .font(.footnote)
                            .foregroundColor(YGTheme.secondary)
                            .listRowBackground(YGTheme.card)
                    }
                } header: {
                    Text("System Patches (OTA)")
                } footer: {
                    Text("Install daemon, tweak, and system patches directly on-device without a computer. Kernel and IPSW-derived patches (such as the 3.5mm audio & PMU fix) require running yigitzra1n patch on Mac or Linux, followed by a full reboot (Power off -> DFU -> Boot) to take effect.")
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

                Section("Release Notes") {
                    if state.releases.isEmpty && !state.isLoadingReleases {
                        Text("Release notes not loaded yet.")
                            .font(.footnote)
                            .foregroundColor(YGTheme.secondary)
                            .listRowBackground(YGTheme.card)
                    } else {
                        ForEach(state.releases) { rel in
                            VStack(alignment: .leading, spacing: 8) {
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
                            .padding(.vertical, 6)
                            .listRowBackground(YGTheme.card)
                        }
                    }
                }
            }
            .scrollContentBackground(.hidden)
            .background(YGTheme.bg)
            .navigationTitle("Updates")
            .onAppear {
                if state.releases.isEmpty {
                    state.loadReleases()
                }
            }
        }
    }

    private func rowItem(_ k: String, _ v: String) -> some View {
        HStack {
            Text(k)
                .foregroundColor(YGTheme.secondary)
            Spacer()
            Text(v)
                .font(.system(.subheadline, design: .monospaced))
                .foregroundColor(YGTheme.primary)
        }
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

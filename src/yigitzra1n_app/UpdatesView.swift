import SwiftUI

struct UpdatesView: View {
    @EnvironmentObject var state: AppState
    @State private var showInstalledPatches = false
    @State private var showOlderReleases = false
    @State private var expandedTechnicalIds: Set<String> = []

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
                                Label(
                                    YGText.t("Uygulamak İçin Yeniden Başlat (\(pending))", "Restart to Apply (\(pending))"),
                                    systemImage: "arrow.triangle.2.circlepath.circle.fill"
                                )
                                .font(.headline)
                                Spacer()
                            }
                            .padding(.vertical, 6)
                        }
                        .foregroundColor(YGTheme.onPrimary)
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
                                        .tint(YGTheme.onPrimary)
                                } else {
                                    Label(
                                        YGText.t("Uygulamayı Güncelle (\(pair.release.tagName))", "Update App (\(pair.release.tagName))"),
                                        systemImage: "arrow.down.circle.fill"
                                    )
                                    .font(.headline)
                                }
                                Spacer()
                            }
                            .padding(.vertical, 6)
                        }
                        .disabled(state.isUpdatingApp)
                        .foregroundColor(YGTheme.onPrimary)
                        .listRowBackground(YGTheme.primary)
                    } else if !state.releases.isEmpty && !state.isLoadingReleases {
                        HStack(spacing: 10) {
                            Image(systemName: "checkmark.circle.fill")
                                .foregroundColor(YGTheme.accent)
                            Text(YGText.t("Uygulama güncel (v\(YIGITZRA1N_APP_VERSION))", "App is up to date (v\(YIGITZRA1N_APP_VERSION))"))
                                .font(.subheadline)
                                .foregroundColor(YGTheme.primary)
                        }
                        .listRowBackground(YGTheme.card)
                    }
                } header: {
                    Text(YGText.t("yigitzra1n Uygulaması", "yigitzra1n App"))
                }

                Section {
                    if state.isA10Hardware && state.otaManifest == nil && !state.isLoadingOta {
                        let osLabel = state.status?.iosMajorLabel ?? (DevicePlatform.isIos26 ? "iOS 26" : "iOS 18")
                        HStack(spacing: 10) {
                            Image(systemName: "checkmark.circle.fill")
                                .foregroundColor(YGTheme.accent)
                            Text(YGText.t(
                                "\(state.deviceDisplayName) (\(osLabel)) — sistem yamaları güncel (v\(YIGITZRA1N_APP_VERSION))",
                                "\(state.deviceDisplayName) (\(osLabel)) — system patches are up to date (v\(YIGITZRA1N_APP_VERSION))"
                            ))
                            .font(.subheadline)
                            .foregroundColor(YGTheme.primary)
                        }
                        .listRowBackground(YGTheme.card)
                    } else if state.hasPendingAppUpdate {
                        HStack(spacing: 10) {
                            Image(systemName: "exclamationmark.triangle.fill")
                                .foregroundColor(YGTheme.warn)
                            Text(state.pendingRestartVersion != nil
                                 ? YGText.t("Son OTA yamalarını uygulamadan önce yukarıdan uygulamayı yeniden başlat.", "Restart yigitzra1n.app above before applying the latest OTA patches.")
                                 : YGText.t("Yardımcının yeni yamaları desteklemesi için önce yigitzra1n uygulamasını güncelleyip yeniden başlat.", "Update and restart yigitzra1n.app first so the helper supports all latest OTA patches."))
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
                                Label(
                                    YGText.t("Değişiklikleri Uygulamak İçin Respring Yap", "Respring to Apply Changes"),
                                    systemImage: "arrow.triangle.2.circlepath.circle.fill"
                                )
                                .font(.headline)
                                Spacer()
                            }
                            .padding(.vertical, 6)
                        }
                        .foregroundColor(YGTheme.onPrimary)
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
                                        .tint(YGTheme.onPrimary)
                                } else {
                                    Label(
                                        YGText.t("Tüm Güncellemeleri Kur (\(state.pendingOtaPatches.count))", "Install All Updates (\(state.pendingOtaPatches.count))"),
                                        systemImage: "arrow.down.circle.fill"
                                    )
                                    .font(.headline)
                                }
                                Spacer()
                            }
                            .padding(.vertical, 6)
                        }
                        .disabled(state.isApplyingOta)
                        .foregroundColor(YGTheme.onPrimary)
                        .listRowBackground(YGTheme.primary)
                    } else if state.otaManifest != nil && !state.isLoadingOta {
                        HStack(spacing: 10) {
                            Image(systemName: "checkmark.circle.fill")
                                .foregroundColor(YGTheme.accent)
                            Text(YGText.t("Cihazdaki tüm sistem yamaları güncel", "All on-device system patches are up to date"))
                                .font(.subheadline)
                                .foregroundColor(YGTheme.primary)
                        }
                        .listRowBackground(YGTheme.card)
                    }

                    if state.otaNeedsReboot {
                        HStack(spacing: 8) {
                            Image(systemName: "power.circle.fill")
                                .foregroundColor(YGTheme.warn)
                            Text(state.isA10Hardware
                                 ? YGText.t("Tüm değişikliklerin tam etkili olması için bilgisayardan bir kez Tethered Boot yapmanı öneririm.", "I recommend running Tethered Boot once from your computer so all system changes take full effect.")
                                 : YGText.t("Bellek ve sistem limitlerinin tam etkili olması için tam yeniden başlatma (Kapat -> DFU -> Boot) öneririm.", "I recommend a full reboot (Power off -> DFU -> Boot) so memory and system limits take full effect."))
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
                                        Label(
                                            YGText.t("Tüm Yamaları Zorla Yeniden Uygula", "Force Re-Patch All Updates"),
                                            systemImage: "arrow.clockwise.circle"
                                        )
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
                                Text(YGText.t("Kurulu Güncellemeler (\(installedOtaPatches.count))", "Installed Updates (\(installedOtaPatches.count))"))
                                    .font(.subheadline.weight(.medium))
                                    .foregroundColor(YGTheme.primary)
                            }
                        }
                        .listRowBackground(YGTheme.card)
                    }

                    if !state.isA10Hardware, let desktopList = state.otaManifest?.desktopOnly, !desktopList.isEmpty {
                        ForEach(desktopList) { dp in
                            let cur = state.installedPatchVersion(for: dp.id)
                            let outdated = state.isPatchOutdated(id: dp.id, remoteVersion: dp.version)
                            HStack(spacing: 10) {
                                YGIconBadge(systemName: "desktopcomputer", color: outdated ? YGTheme.warn : YGTheme.secondary)
                                VStack(alignment: .leading, spacing: 2) {
                                    Text(dp.localizedTitle)
                                        .font(.subheadline.weight(.medium))
                                        .foregroundColor(YGTheme.primary)
                                    Text(dp.localizedNote)
                                        .font(.caption2)
                                        .foregroundColor(YGTheme.secondary)
                                    Text(cur.isEmpty
                                         ? YGText.t("Kurulu değil (hedef v\(dp.version))", "Not installed (target v\(dp.version))")
                                         : (outdated ? "v\(cur) -> v\(dp.version)" : "v\(cur)"))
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
                            Text(YGText.t("Güncelleme kataloğu yükleniyor...", "Loading update catalog..."))
                                .font(.footnote)
                                .foregroundColor(YGTheme.secondary)
                        }
                        .listRowBackground(YGTheme.card)
                    } else if state.otaManifest == nil && !state.isA10Hardware {
                        if let localPatches = state.status?.installedPatches, !localPatches.isEmpty {
                            DisclosureGroup(isExpanded: $showInstalledPatches) {
                                ForEach(localPatches.keys.sorted(), id: \.self) { k in
                                    HStack {
                                        Text(OtaPatchCatalog.fallbackTitle(for: k))
                                            .font(.caption)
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
                                    Text(YGText.t("Kurulu Yamalar (\(localPatches.count))", "Installed Patches (\(localPatches.count))"))
                                        .font(.subheadline.weight(.medium))
                                        .foregroundColor(YGTheme.primary)
                                }
                            }
                            .listRowBackground(YGTheme.card)
                        }
                        Text(YGText.t("Güncellemeleri kontrol etmek için ekranı aşağı çek.", "Pull down to check GitHub Releases for updates."))
                            .font(.footnote)
                            .foregroundColor(YGTheme.secondary)
                            .listRowBackground(YGTheme.card)
                    }
                } header: {
                    Text(state.isA10Hardware
                         ? YGText.t("Sistem Güncellemeleri (\(state.deviceDisplayName))", "System Updates (\(state.deviceDisplayName))")
                         : YGText.t("Sistem Güncellemeleri (OTA)", "System Updates (OTA)"))
                } footer: {
                    let osLabel = state.status?.iosMajorLabel ?? (DevicePlatform.isIos26 ? "iOS 26" : "iOS 18")
                    Text(state.isA10Hardware
                         ? YGText.t(
                            "\(state.deviceDisplayName) (A10 · \(osLabel)) iPhone 6s'ten bağımsız kendi yama kanalını kullanır.",
                            "\(state.deviceDisplayName) (A10 · \(osLabel)) uses its own dedicated patch channel separate from iPhone 6s."
                         )
                         : YGText.t(
                            "Sistem, ses, şebeke ve tweak düzeltmeleri doğrudan cihazda kurulur. Çekirdek yamaları bilgisayardan yigitzra1n patch + DFU Boot gerektirir.",
                            "System, audio, cellular, and tweak fixes install directly on-device. Kernel patches require yigitzra1n patch on Mac or Linux followed by DFU + Boot."
                         ))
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
                    Section(YGText.t("Sürüm Notları", "Release Notes")) {
                        if let latest = state.releases.first {
                            releaseBlock(latest)
                        }
                        if state.releases.count > 1 {
                            DisclosureGroup(isExpanded: $showOlderReleases) {
                                ForEach(Array(state.releases.dropFirst())) { rel in
                                    releaseBlock(rel)
                                }
                            } label: {
                                Text(YGText.t("Önceki Sürümler (\(state.releases.count - 1))", "Previous Releases (\(state.releases.count - 1))"))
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
            .navigationTitle(YGText.t("Güncellemeler", "Updates"))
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
                    .accessibilityLabel(YGText.t("Yenile", "Refresh"))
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
        let isExpanded = expandedTechnicalIds.contains(p.id)
        return VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 10) {
                VStack(alignment: .leading, spacing: 3) {
                    Text(p.localizedTitle)
                        .font(.subheadline.weight(.medium))
                        .foregroundColor(YGTheme.primary)
                    Text(p.localizedSummary)
                        .font(.caption2)
                        .foregroundColor(YGTheme.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                    HStack(spacing: 6) {
                        Text(cur.isEmpty
                             ? YGText.t("Yeni -> v\(p.version)", "New -> v\(p.version)")
                             : (isOutdated ? "v\(cur) -> v\(p.version)" : "v\(cur)"))
                            .font(.caption2.monospaced())
                            .foregroundColor(isOutdated ? YGTheme.accent : YGTheme.secondary)

                        if p.requiresReboot == true {
                            Text(state.isA10Hardware
                                 ? YGText.t("· Tethered Boot gerekir", "· Tethered Boot required")
                                 : YGText.t("· DFU Boot gerekir", "· DFU Boot required"))
                                .font(.caption2)
                                .foregroundColor(YGTheme.warn)
                        } else if p.requiresRespring == true {
                            Text(YGText.t("· Respring gerekir", "· Respring required"))
                                .font(.caption2)
                                .foregroundColor(YGTheme.secondary)
                        }
                    }
                }
                Spacer(minLength: 8)
                if state.otaZipAsset != nil {
                    if isOutdated {
                        Button(YGText.t("Kur", "Install")) {
                            YGHaptics.impact(.medium)
                            state.applyOtaPatch(patchId: p.id)
                        }
                        .font(.caption.weight(.semibold))
                        .foregroundColor(YGTheme.onPrimary)
                        .padding(.horizontal, 10)
                        .padding(.vertical, 6)
                        .background(YGTheme.primary)
                        .cornerRadius(8)
                        .buttonStyle(.plain)
                        .disabled(state.isApplyingOta || state.hasPendingAppUpdate)
                    } else {
                        Button(YGText.t("Tekrar Kur", "Re-apply")) {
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

            if let detail = p.technicalDetail, !detail.isEmpty {
                Button {
                    withAnimation(.easeInOut(duration: 0.15)) {
                        if isExpanded {
                            expandedTechnicalIds.remove(p.id)
                        } else {
                            expandedTechnicalIds.insert(p.id)
                        }
                    }
                } label: {
                    HStack(spacing: 4) {
                        Image(systemName: isExpanded ? "chevron.down" : "chevron.right")
                            .font(.system(size: 9, weight: .semibold))
                        Text(YGText.t("Teknik ayrıntı", "Technical detail"))
                            .font(.caption2)
                    }
                    .foregroundColor(YGTheme.secondary)
                }
                .buttonStyle(.plain)

                if isExpanded {
                    Text("\(p.id): \(detail)")
                        .font(.system(size: 10, design: .monospaced))
                        .foregroundColor(YGTheme.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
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

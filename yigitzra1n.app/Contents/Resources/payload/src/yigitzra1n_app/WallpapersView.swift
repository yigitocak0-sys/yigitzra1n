import SwiftUI
import UniformTypeIdentifiers

struct WallpapersView: View {
    @EnvironmentObject var state: AppState
    @State private var showPicker = false
    @State private var isWorking = false
    @State private var feedback: String?
    @State private var isError = false
    @State private var pendingUnsafePath: String?
    @State private var showUnsafeAlert = false
    @State private var showResetConfirm = false
    @State private var pendingResetMode = "collections"

    var body: some View {
        Group {
            List {
                Section {
                    Button {
                        YGHaptics.impact(.light)
                        showPicker = true
                    } label: {
                        HStack {
                            Spacer()
                            if isWorking {
                                ProgressView()
                                    .tint(YGTheme.onPrimary)
                            } else {
                                Label(
                                    YGText.t(".tendies Duvar Kâğıdı Kur", "Install .tendies Wallpaper"),
                                    systemImage: "square.and.arrow.down.fill"
                                )
                                .font(.headline)
                            }
                            Spacer()
                        }
                        .padding(.vertical, 6)
                    }
                    .disabled(isWorking)
                    .foregroundColor(YGTheme.onPrimary)
                    .listRowBackground(YGTheme.primary)
                } header: {
                    let osLabel = state.status?.iosMajorLabel ?? "iOS \(DevicePlatform.iosMajor)"
                    let storeVer = state.status?.posterboard.storeVersionLabel ?? ""
                    Text(storeVer.isEmpty ? "PosterBoard (\(osLabel))" : "PosterBoard (\(osLabel) · \(storeVer))")
                } footer: {
                    Text(YGText.t(
                        "Dosyalar'dan bir .tendies veya .zip duvar kâğıdı paketi seç. Kurulan duvar kâğıtları Kilit Ekranı özelleştirmede Koleksiyonlar veya Öne Çıkan Fotoğraflar altında görünür.",
                        "Select a .tendies or .zip wallpaper pack from Files. Installed wallpapers appear under Collections or Featured Photos in Lock Screen customization."
                    ))
                }

                if let fb = feedback {
                    Section {
                        HStack(spacing: 10) {
                            Image(systemName: isError ? "exclamationmark.triangle.fill" : "checkmark.circle.fill")
                                .foregroundColor(isError ? YGTheme.danger : YGTheme.accent)
                            Text(fb)
                                .font(.footnote)
                                .foregroundColor(YGTheme.primary)
                        }
                        .listRowBackground(YGTheme.card)
                    }
                }

                if let pb = state.status?.posterboard {
                    Section(YGText.t("Genel Bakış", "Overview")) {
                        HStack(spacing: 0) {
                            statTile(YGText.t("Koleksiyon", "Collections"), "\(pb.collectionsCount)")
                            tileDivider
                            statTile(YGText.t("Fotoğraf", "Photos"), "\(pb.photosCount)")
                            tileDivider
                            statTile("Mercury", "\(pb.mercuryCount)")
                            tileDivider
                            statTile(YGText.t("Önbellek", "Cache"), "\(pb.galleryCacheFiles)")
                        }
                        .padding(.vertical, 4)
                        .listRowBackground(YGTheme.card)

                        HStack(spacing: 11) {
                            YGIconBadge(systemName: "folder.fill", color: pb.found ? YGTheme.accent : YGTheme.warn)
                            Text(YGText.t("PosterBoard Deposu", "PosterBoard Store"))
                                .font(.subheadline)
                                .foregroundColor(YGTheme.secondary)
                            Spacer()
                            Text(pb.found
                                 ? YGText.t("Hazır (\(pb.storeVersionLabel))", "Ready (\(pb.storeVersionLabel))")
                                 : YGText.t("Bulunamadı", "Not Found"))
                                .font(.system(.subheadline, design: .monospaced))
                                .foregroundColor(pb.found ? YGTheme.primary : YGTheme.warn)
                        }
                        .listRowBackground(YGTheme.card)
                    }

                    if !pb.installedDescriptors.isEmpty {
                        Section {
                            ForEach(pb.installedDescriptors) { item in
                                HStack(spacing: 10) {
                                    YGIconBadge(systemName: "photo.fill", color: YGTheme.indigo)
                                    VStack(alignment: .leading, spacing: 2) {
                                        Text(item.shortExt)
                                            .font(.subheadline.weight(.medium))
                                            .foregroundColor(YGTheme.primary)
                                        Text(item.uuid)
                                            .font(.system(size: 11, design: .monospaced))
                                            .foregroundColor(YGTheme.secondary)
                                            .lineLimit(1)
                                            .truncationMode(.middle)
                                    }
                                    Spacer()
                                    Text("\(item.sizeKb) KB")
                                        .font(.caption.monospacedDigit())
                                        .foregroundColor(YGTheme.secondary)
                                }
                                .padding(.vertical, 2)
                                .listRowBackground(YGTheme.card)
                                .swipeActions(edge: .trailing, allowsFullSwipe: true) {
                                    Button(role: .destructive) {
                                        YGHaptics.notify(.warning)
                                        deleteDescriptor(item)
                                    } label: {
                                        Label(YGText.t("Sil", "Delete"), systemImage: "trash")
                                    }
                                    .disabled(isWorking)
                                }
                            }
                        } header: {
                            Text(YGText.t("Kurulu Paketler (\(pb.installedDescriptors.count))", "Installed Descriptors (\(pb.installedDescriptors.count))"))
                        } footer: {
                            Text(YGText.t("Silmek için satırı sola kaydır.", "Swipe left on a descriptor to delete it."))
                        }
                    }
                }

                Section(YGText.t("Bakım ve Sıfırlama", "Maintenance & Reset")) {
                    Button {
                        YGHaptics.impact(.light)
                        runReset(mode: "gallery")
                    } label: {
                        YGRowLabel(YGText.t("Galeri Önbelleğini Yenile", "Refresh Gallery Cache"), icon: "arrow.triangle.2.circlepath", color: YGTheme.blue)
                    }
                    .disabled(isWorking)
                    .listRowBackground(YGTheme.card)

                    Button(role: .destructive) {
                        YGHaptics.notify(.warning)
                        pendingResetMode = "collections"
                        showResetConfirm = true
                    } label: {
                        YGRowLabel(YGText.t("Koleksiyon Paketlerini Temizle", "Clear Collection Descriptors"), icon: "trash.fill", color: YGTheme.danger)
                    }
                    .disabled(isWorking)
                    .listRowBackground(YGTheme.card)

                    Button(role: .destructive) {
                        YGHaptics.notify(.warning)
                        pendingResetMode = "all"
                        showResetConfirm = true
                    } label: {
                        YGRowLabel(YGText.t("Tüm Özel Duvar Kâğıtlarını Temizle", "Clear All Custom Wallpapers"), icon: "xmark.bin.fill", color: YGTheme.danger)
                    }
                    .disabled(isWorking)
                    .listRowBackground(YGTheme.card)
                }
            }
            .scrollContentBackground(.hidden)
            .background(Color.clear)
            .safeAreaInset(edge: .bottom, spacing: 0) {
                Color.clear.frame(height: YGLayoutMetrics.floatingTabBarClearance)
            }
            .navigationTitle(YGText.t("Duvar Kâğıtları", "Wallpapers"))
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
                            .foregroundColor(YGTheme.secondary)
                    }
                    .accessibilityLabel(YGText.t("Yenile", "Refresh"))
                }
            }
            .fileImporter(
                isPresented: $showPicker,
                allowedContentTypes: [.item, .data, .zip],
                allowsMultipleSelection: false
            ) { result in
                handleFileSelection(result)
            }
            .alert(YGText.t("Veritabanı İçeren .tendies", "Database-Backed .tendies"), isPresented: $showUnsafeAlert) {
                Button(YGText.t("İptal", "Cancel"), role: .cancel) {
                    if let p = pendingUnsafePath { try? FileManager.default.removeItem(atPath: p) }
                    pendingUnsafePath = nil
                }
                Button(YGText.t("Yine de Uygula", "Apply Anyway"), role: .destructive) {
                    if let p = pendingUnsafePath {
                        installStagedTendies(path: p, allowUnsafe: true)
                    }
                    pendingUnsafePath = nil
                }
            } message: {
                Text(YGText.t(
                    "Bu paket tam PosterBoard SQLite veritabanı içeriyor. Şeması bu iOS sürümüyle uyumsuz olabilir. Yine de devam edeyim mi?",
                    "This package includes a full PosterBoard SQLite database. Its schema may be incompatible with this iOS version. Continue anyway?"
                ))
            }
            .alert(YGText.t("PosterBoard'u Temizle", "Clear PosterBoard"), isPresented: $showResetConfirm) {
                Button(YGText.t("İptal", "Cancel"), role: .cancel) {}
                Button(YGText.t("Temizle", "Clear"), role: .destructive) {
                    runReset(mode: pendingResetMode)
                }
            } message: {
                Text(YGText.t(
                    "Seçilen özel duvar kâğıdı paketleri silinip PosterBoard yeniden başlatılacak.",
                    "Selected custom wallpaper descriptors will be removed and PosterBoard will be restarted."
                ))
            }
        }
    }

    private var tileDivider: some View {
        Rectangle()
            .fill(YGTheme.border)
            .frame(width: 0.5, height: 26)
    }

    private func statTile(_ label: String, _ value: String) -> some View {
        VStack(spacing: 2) {
            Text(value)
                .font(.system(.headline, design: .monospaced))
                .foregroundColor(YGTheme.primary)
            Text(label)
                .font(.caption2)
                .foregroundColor(YGTheme.secondary)
        }
        .frame(maxWidth: .infinity)
    }

    private func handleFileSelection(_ result: Result<[URL], Error>) {
        switch result {
        case .failure(let err):
            feedback = err.localizedDescription
            isError = true
        case .success(let urls):
            guard let srcUrl = urls.first else { return }
            isWorking = true
            feedback = nil
            isError = false
            let rawStem = srcUrl.deletingPathExtension().lastPathComponent
            let cleanStem = rawStem.replacingOccurrences(of: "/", with: "_").replacingOccurrences(of: "..", with: "_")
            let fileStem = cleanStem.isEmpty ? "yg_import_\(UUID().uuidString)" : cleanStem
            let staged = "/tmp/\(fileStem)_\(UUID().uuidString.prefix(8)).tendies"
            let dstUrl = URL(fileURLWithPath: staged)

            DispatchQueue.global(qos: .userInitiated).async {
                let accessed = srcUrl.startAccessingSecurityScopedResource()
                defer { if accessed { srcUrl.stopAccessingSecurityScopedResource() } }
                do {
                    let fm = FileManager.default
                    if fm.fileExists(atPath: staged) {
                        try? fm.removeItem(atPath: staged)
                    }
                    try fm.copyItem(at: srcUrl, to: dstUrl)
                    DispatchQueue.main.async {
                        self.installStagedTendies(path: staged, allowUnsafe: false)
                    }
                } catch {
                    DispatchQueue.main.async {
                        self.isWorking = false
                        self.feedback = YGText.t("Dosya okunamadı: \(error.localizedDescription)", "Could not read file: \(error.localizedDescription)")
                        self.isError = true
                    }
                }
            }
        }
    }

    private func installStagedTendies(path: String, allowUnsafe: Bool) {
        isWorking = true
        feedback = nil
        isError = false
        DispatchQueue.global(qos: .userInitiated).async {
            let res = HelperBridge.shared.installTendies(at: path, allowUnsafe: allowUnsafe)
            DispatchQueue.main.async {
                self.isWorking = false
                if res.unsafeContainer == true && !allowUnsafe {
                    self.pendingUnsafePath = path
                    self.showUnsafeAlert = true
                    return
                }
                try? FileManager.default.removeItem(atPath: path)
                if res.ok {
                    YGHaptics.notify(.success)
                    let cnt = res.installedCount ?? 0
                    self.feedback = cnt > 0
                        ? YGText.t("\(cnt) duvar kâğıdı kuruldu ve PosterBoard yenilendi.", "Installed \(cnt) wallpaper(s) and refreshed PosterBoard.")
                        : YGText.t("Paket uygulandı ve PosterBoard yenilendi.", "Container applied and PosterBoard refreshed.")
                    self.isError = false
                    self.state.refreshStatus()
                } else {
                    YGHaptics.notify(.error)
                    self.feedback = res.error ?? YGText.t("Kurulum başarısız", "Installation failed")
                    self.isError = true
                }
            }
        }
    }

    private func deleteDescriptor(_ item: InstalledDescriptor) {
        guard !isWorking else { return }
        isWorking = true
        DispatchQueue.global(qos: .userInitiated).async {
            let res = HelperBridge.shared.deleteDescriptor(ext: item.ext, uuid: item.uuid)
            DispatchQueue.main.async {
                self.isWorking = false
                if res.ok {
                    YGHaptics.notify(.success)
                    self.feedback = YGText.t("Duvar kâğıdı silindi.", "Descriptor deleted.")
                    self.isError = false
                    self.state.refreshStatus()
                } else {
                    YGHaptics.notify(.error)
                    self.feedback = res.error ?? YGText.t("Silinemedi", "Failed to delete")
                    self.isError = true
                }
            }
        }
    }

    private func runReset(mode: String) {
        guard !isWorking else { return }
        isWorking = true
        DispatchQueue.global(qos: .userInitiated).async {
            let res = HelperBridge.shared.resetPosterBoard(mode: mode)
            DispatchQueue.main.async {
                self.isWorking = false
                if res.ok {
                    YGHaptics.notify(.success)
                    self.feedback = YGText.t("PosterBoard yenilendi.", "PosterBoard refreshed.")
                    self.isError = false
                    self.state.refreshStatus()
                } else {
                    YGHaptics.notify(.error)
                    self.feedback = res.error ?? YGText.t("İşlem başarısız", "Operation failed")
                    self.isError = true
                }
            }
        }
    }
}

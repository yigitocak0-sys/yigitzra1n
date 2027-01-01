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
                                    .tint(.black)
                            } else {
                                Label("Install .tendies Wallpaper", systemImage: "square.and.arrow.down.fill")
                                    .font(.headline)
                            }
                            Spacer()
                        }
                        .padding(.vertical, 6)
                    }
                    .disabled(isWorking)
                    .foregroundColor(.black)
                    .listRowBackground(YGTheme.primary)
                } header: {
                    let osLabel = state.status?.iosMajorLabel ?? "iOS \(DevicePlatform.iosMajor)"
                    let storeVer = state.status?.posterboard.storeVersionLabel ?? ""
                    Text(storeVer.isEmpty ? "PosterBoard (\(osLabel))" : "PosterBoard (\(osLabel) · \(storeVer))")
                } footer: {
                    Text("Select a .tendies or .zip wallpaper pack from Files. Installed wallpapers appear under Collections or Featured Photos in Lock Screen customization.")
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
                    Section("Overview") {
                        HStack(spacing: 0) {
                            statTile("Collections", "\(pb.collectionsCount)")
                            tileDivider
                            statTile("Photos", "\(pb.photosCount)")
                            tileDivider
                            statTile("Mercury", "\(pb.mercuryCount)")
                            tileDivider
                            statTile("Cache", "\(pb.galleryCacheFiles)")
                        }
                        .padding(.vertical, 4)
                        .listRowBackground(YGTheme.card)

                        HStack(spacing: 11) {
                            YGIconBadge(systemName: "folder.fill", color: pb.found ? YGTheme.accent : YGTheme.warn)
                            Text("PosterBoard Store")
                                .font(.subheadline)
                                .foregroundColor(YGTheme.secondary)
                            Spacer()
                            Text(pb.found ? "Ready (\(pb.storeVersionLabel))" : "Not Found")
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
                                        Label("Delete", systemImage: "trash")
                                    }
                                }
                            }
                        } header: {
                            Text("Installed Descriptors (\(pb.installedDescriptors.count))")
                        } footer: {
                            Text("Swipe left on a descriptor to delete it.")
                        }
                    }
                }

                Section("Maintenance & Reset") {
                    Button {
                        YGHaptics.impact(.light)
                        runReset(mode: "gallery")
                    } label: {
                        YGRowLabel("Refresh Gallery Cache", icon: "arrow.triangle.2.circlepath", color: YGTheme.blue)
                    }
                    .listRowBackground(YGTheme.card)

                    Button(role: .destructive) {
                        YGHaptics.notify(.warning)
                        pendingResetMode = "collections"
                        showResetConfirm = true
                    } label: {
                        YGRowLabel("Clear Collection Descriptors", icon: "trash.fill", color: YGTheme.danger)
                    }
                    .listRowBackground(YGTheme.card)

                    Button(role: .destructive) {
                        YGHaptics.notify(.warning)
                        pendingResetMode = "all"
                        showResetConfirm = true
                    } label: {
                        YGRowLabel("Clear All Custom Wallpapers", icon: "xmark.bin.fill", color: YGTheme.danger)
                    }
                    .listRowBackground(YGTheme.card)
                }
            }
            .scrollContentBackground(.hidden)
            .background(Color.clear)
            .safeAreaInset(edge: .bottom, spacing: 0) {
                Color.clear.frame(height: YGLayoutMetrics.floatingTabBarClearance)
            }
            .navigationTitle("Wallpapers")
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
                }
            }
            .fileImporter(
                isPresented: $showPicker,
                allowedContentTypes: [.item, .data, .zip],
                allowsMultipleSelection: false
            ) { result in
                handleFileSelection(result)
            }
            .alert("Database-Backed .tendies", isPresented: $showUnsafeAlert) {
                Button("Cancel", role: .cancel) {
                    if let p = pendingUnsafePath { try? FileManager.default.removeItem(atPath: p) }
                    pendingUnsafePath = nil
                }
                Button("Apply Anyway", role: .destructive) {
                    if let p = pendingUnsafePath {
                        installStagedTendies(path: p, allowUnsafe: true)
                    }
                    pendingUnsafePath = nil
                }
            } message: {
                Text("This package includes a full PosterBoard SQLite database. Its schema may be incompatible with this iOS version. Continue anyway?")
            }
            .alert("Clear PosterBoard", isPresented: $showResetConfirm) {
                Button("Cancel", role: .cancel) {}
                Button("Clear", role: .destructive) {
                    runReset(mode: pendingResetMode)
                }
            } message: {
                Text("Selected custom wallpaper descriptors will be removed and PosterBoard will be restarted.")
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
            let accessed = srcUrl.startAccessingSecurityScopedResource()
            defer { if accessed { srcUrl.stopAccessingSecurityScopedResource() } }
            let rawStem = srcUrl.deletingPathExtension().lastPathComponent
            let cleanStem = rawStem.replacingOccurrences(of: "/", with: "_").replacingOccurrences(of: "..", with: "_")
            let fileStem = cleanStem.isEmpty ? "yg_import_\(UUID().uuidString)" : cleanStem
            let staged = "/tmp/\(fileStem).tendies"
            do {
                let data = try Data(contentsOf: srcUrl)
                try data.write(to: URL(fileURLWithPath: staged))
                installStagedTendies(path: staged, allowUnsafe: false)
            } catch {
                feedback = "Could not read file: \(error.localizedDescription)"
                isError = true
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
                        ? "Installed \(cnt) wallpaper(s) and refreshed PosterBoard."
                        : "Container applied and PosterBoard refreshed."
                    self.isError = false
                    self.state.refreshStatus()
                } else {
                    YGHaptics.notify(.error)
                    self.feedback = res.error ?? "Installation failed"
                    self.isError = true
                }
            }
        }
    }

    private func deleteDescriptor(_ item: InstalledDescriptor) {
        isWorking = true
        DispatchQueue.global(qos: .userInitiated).async {
            let res = HelperBridge.shared.deleteDescriptor(ext: item.ext, uuid: item.uuid)
            DispatchQueue.main.async {
                self.isWorking = false
                if res.ok {
                    YGHaptics.notify(.success)
                    self.feedback = "Descriptor deleted."
                    self.isError = false
                    self.state.refreshStatus()
                } else {
                    YGHaptics.notify(.error)
                    self.feedback = res.error ?? "Failed to delete"
                    self.isError = true
                }
            }
        }
    }

    private func runReset(mode: String) {
        isWorking = true
        DispatchQueue.global(qos: .userInitiated).async {
            let res = HelperBridge.shared.resetPosterBoard(mode: mode)
            DispatchQueue.main.async {
                self.isWorking = false
                if res.ok {
                    YGHaptics.notify(.success)
                    self.feedback = "PosterBoard refreshed."
                    self.isError = false
                    self.state.refreshStatus()
                } else {
                    YGHaptics.notify(.error)
                    self.feedback = res.error ?? "Operation failed"
                    self.isError = true
                }
            }
        }
    }
}

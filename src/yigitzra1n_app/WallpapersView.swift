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
        NavigationStack {
            List {
                Section {
                    Button {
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
                    Text("PosterBoard (iOS 16 · v59)")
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
                    Section("Status") {
                        rowMetric("PosterBoard Container", pb.found ? "Found (v59)" : "Not Found")
                        rowMetric("Collections", "\(pb.collectionsCount)")
                        rowMetric("Photos", "\(pb.photosCount)")
                        rowMetric("Mercury", "\(pb.mercuryCount)")
                        rowMetric("Gallery Cache", "\(pb.galleryCacheFiles) files")
                    }

                    if !pb.installedDescriptors.isEmpty {
                        Section("Installed Descriptors (\(pb.installedDescriptors.count))") {
                            ForEach(pb.installedDescriptors) { item in
                                HStack {
                                    VStack(alignment: .leading, spacing: 3) {
                                        Text(item.shortExt)
                                            .font(.subheadline.weight(.semibold))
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
                                    Button(role: .destructive) {
                                        deleteDescriptor(item)
                                    } label: {
                                        Image(systemName: "trash")
                                            .foregroundColor(YGTheme.danger)
                                    }
                                    .buttonStyle(.borderless)
                                }
                                .listRowBackground(YGTheme.card)
                            }
                        }
                    }
                }

                Section("Maintenance & Reset") {
                    Button {
                        runReset(mode: "gallery")
                    } label: {
                        Label("Refresh Gallery Cache", systemImage: "arrow.triangle.2.circlepath")
                            .foregroundColor(YGTheme.primary)
                    }
                    .listRowBackground(YGTheme.card)

                    Button(role: .destructive) {
                        pendingResetMode = "collections"
                        showResetConfirm = true
                    } label: {
                        Label("Clear Collection Descriptors", systemImage: "trash")
                            .foregroundColor(YGTheme.danger)
                    }
                    .listRowBackground(YGTheme.card)

                    Button(role: .destructive) {
                        pendingResetMode = "all"
                        showResetConfirm = true
                    } label: {
                        Label("Clear All Custom Wallpapers", systemImage: "xmark.bin")
                            .foregroundColor(YGTheme.danger)
                    }
                    .listRowBackground(YGTheme.card)
                }
            }
            .scrollContentBackground(.hidden)
            .background(YGTheme.bg)
            .navigationTitle("Wallpapers")
            .toolbar {
                ToolbarItem(placement: .navigationBarTrailing) {
                    Button {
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
                Text("This package includes a full PosterBoard SQLite database. Its schema may be incompatible with iOS 16.7.16. Continue anyway?")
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

    private func rowMetric(_ title: String, _ value: String) -> some View {
        HStack {
            Text(title)
                .foregroundColor(YGTheme.secondary)
            Spacer()
            Text(value)
                .font(.system(.subheadline, design: .monospaced))
                .foregroundColor(YGTheme.primary)
        }
        .listRowBackground(YGTheme.card)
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
                    let cnt = res.installedCount ?? 0
                    self.feedback = cnt > 0
                        ? "Installed \(cnt) wallpaper(s) and refreshed PosterBoard."
                        : "Container applied and PosterBoard refreshed."
                    self.isError = false
                    self.state.refreshStatus()
                } else {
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
                    self.feedback = "Descriptor deleted."
                    self.isError = false
                    self.state.refreshStatus()
                } else {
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
                    self.feedback = "PosterBoard refreshed."
                    self.isError = false
                    self.state.refreshStatus()
                } else {
                    self.feedback = res.error ?? "Operation failed"
                    self.isError = true
                }
            }
        }
    }
}

import SwiftUI
import UIKit
import PhotosUI

struct MessagesView: View {
    @EnvironmentObject var state: AppState
    @State private var draft = ""
    @State private var isEditingName = false
    @State private var nameDraft = ""
    @State private var copiedId = false
    @State private var revealClientId = false
    @State private var showCrashSheet = false
    @State private var showForumSheet = false
    @State private var forumUsername = ""
    @State private var forumPassword1 = ""
    @State private var forumPassword2 = ""
    @State private var selectedPhotoItem: PhotosPickerItem? = nil
    @State private var pendingPhotoData: Data? = nil
    @State private var pendingLogAttach: Bool = false

    private static let tsFormatter: DateFormatter = {
        let fmt = DateFormatter()
        fmt.dateFormat = "dd.MM HH:mm"
        return fmt
    }()

    private func dismissKeyboard() {
        UIApplication.shared.sendAction(#selector(UIResponder.resignFirstResponder), to: nil, from: nil, for: nil)
    }

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                if let cid = state.status?.deviceClientId, !cid.isEmpty {
                    VStack(spacing: 6) {
                        HStack(spacing: 8) {
                            Image(systemName: "person.badge.shield.checkmark")
                                .foregroundColor(YGTheme.secondary)
                            Button {
                                UIPasteboard.general.string = cid
                                YGHaptics.notify(.success)
                                copiedId = true
                                DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) {
                                    copiedId = false
                                }
                            } label: {
                                let shownId = revealClientId ? cid : "••••••••"
                                Text(copiedId ? "Copied" : (state.senderName.isEmpty ? "ID: \(shownId)" : "\(state.senderName) · \(shownId)"))
                                    .font(.system(size: 11, design: .monospaced))
                                    .foregroundColor(copiedId ? YGTheme.accent : YGTheme.secondary)
                                    .lineLimit(1)
                                    .truncationMode(.middle)
                            }
                            .buttonStyle(.plain)
                            Button {
                                revealClientId.toggle()
                            } label: {
                                Image(systemName: revealClientId ? "eye.slash" : "eye")
                                    .font(.caption)
                                    .foregroundColor(YGTheme.secondary)
                            }
                            .buttonStyle(.plain)
                            .accessibilityLabel(revealClientId ? "Hide support ID" : "Show support ID")
                            Spacer()
                            Button(isEditingName ? "Close" : (state.senderName.isEmpty ? "Set Name" : "Edit Name")) {
                                if !isEditingName {
                                    nameDraft = state.senderName
                                }
                                isEditingName.toggle()
                            }
                            .font(.caption.weight(.medium))
                            .foregroundColor(YGTheme.primary)
                        }

                        HStack(spacing: 8) {
                            Button {
                                YGHaptics.impact(.light)
                                showForumSheet = true
                                state.loadForumStatus()
                            } label: {
                                HStack(spacing: 6) {
                                    Image(systemName: "person.2")
                                        .font(.caption.weight(.semibold))
                                    Text(YGText.t("Forum ve Verilerim", "Forum & My Data"))
                                        .font(.caption.weight(.semibold))
                                    Spacer()
                                    Image(systemName: "chevron.right")
                                        .font(.caption2.weight(.semibold))
                                        .foregroundColor(.secondary)
                                }
                                .foregroundColor(.primary)
                                .padding(.horizontal, 12)
                                .padding(.vertical, 9)
                                .background(Color(uiColor: .tertiarySystemFill))
                                .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                            }
                            .buttonStyle(.plain)

                            Button {
                                YGHaptics.impact(.light)
                                state.openInstallGuide()
                            } label: {
                                HStack(spacing: 4) {
                                    Image(systemName: "book")
                                        .font(.caption.weight(.semibold))
                                    Text(YGText.t("Rehber", "Guide"))
                                        .font(.caption.weight(.semibold))
                                }
                                .foregroundColor(.primary)
                                .padding(.horizontal, 12)
                                .padding(.vertical, 9)
                                .background(Color(uiColor: .tertiarySystemFill))
                                .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                            }
                            .buttonStyle(.plain)
                        }

                        if isEditingName {
                            HStack(spacing: 8) {
                                TextField(YGText.t("İsteğe bağlı takma ad", "Optional handle (e.g. GitHub name)"), text: $nameDraft)
                                    .font(.caption)
                                    .padding(.horizontal, 10)
                                    .padding(.vertical, 8)
                                    .background(Color(uiColor: .tertiarySystemFill))
                                    .cornerRadius(10)
                                    .foregroundColor(.primary)
                                    .textInputAutocapitalization(.never)
                                    .disableAutocorrection(true)
                                Button(YGText.t("Kaydet", "Save")) {
                                    state.updateSenderName(nameDraft)
                                    isEditingName = false
                                    dismissKeyboard()
                                }
                                .buttonStyle(.borderedProminent)
                                .controlSize(.small)
                                .tint(YGTheme.accent)
                            }
                        }
                    }
                    .padding(.horizontal, 16)
                    .padding(.vertical, 8)
                    .background(YGTheme.card)
                }

                if let err = state.messagesError {
                    HStack(spacing: 8) {
                        Image(systemName: "exclamationmark.triangle.fill")
                            .foregroundColor(YGTheme.danger)
                        Text(err)
                            .font(.caption)
                            .foregroundColor(YGTheme.primary)
                        Spacer()
                    }
                    .padding(.horizontal, 16)
                    .padding(.vertical, 8)
                    .background(YGTheme.danger.opacity(0.14))
                }

                ScrollViewReader { proxy in
                    ScrollView {
                        LazyVStack(spacing: 10) {
                            if state.chatItems.isEmpty && !state.isLoadingMessages {
                                VStack(spacing: 8) {
                                    Image(systemName: "bubble.left.and.bubble.right")
                                        .font(.system(size: 32))
                                        .foregroundColor(YGTheme.secondary)
                                    Text("No messages yet")
                                        .font(.subheadline.weight(.medium))
                                        .foregroundColor(YGTheme.primary)
                                    Text("Send a bug report, feedback, or question directly to Yigit. Replies appear here in order.")
                                        .font(.caption)
                                        .foregroundColor(YGTheme.secondary)
                                        .multilineTextAlignment(.center)
                                }
                                .padding(.top, 60)
                                .padding(.horizontal, 32)
                            } else {
                                ForEach(state.chatItems) { item in
                                    if item.isDev {
                                        HStack {
                                            VStack(alignment: .leading, spacing: 4) {
                                                Text("Yigit")
                                                    .font(.caption2.weight(.semibold))
                                                    .foregroundColor(YGTheme.accent)
                                                Text(item.text)
                                                    .font(.subheadline)
                                                    .foregroundColor(YGTheme.primary)
                                                    .textSelection(.enabled)
                                                    .padding(.horizontal, 12)
                                                    .padding(.vertical, 9)
                                                    .background(YGTheme.card)
                                                    .overlay(
                                                        RoundedRectangle(cornerRadius: 14)
                                                            .stroke(YGTheme.border, lineWidth: 1)
                                                    )
                                                    .cornerRadius(14)
                                                Text(formatTs(item.ts))
                                                    .font(.caption2.monospaced())
                                                    .foregroundColor(YGTheme.secondary)
                                            }
                                            Spacer(minLength: 44)
                                        }
                                        .id(item.uid)
                                    } else {
                                        HStack {
                                            Spacer(minLength: 44)
                                            VStack(alignment: .trailing, spacing: 4) {
                                                VStack(alignment: .trailing, spacing: 6) {
                                                    Text(item.text)
                                                        .font(.subheadline)
                                                        .foregroundColor(Color(uiColor: .systemBackground))
                                                        .textSelection(.enabled)
                                                    if let att = item.attachment {
                                                        HStack(spacing: 6) {
                                                            Image(systemName: "doc.text")
                                                                .font(.caption)
                                                            Text("\(att.name) (\(formatByteCount(att.size)))")
                                                                .font(.caption2.monospaced())
                                                                .lineLimit(1)
                                                                .truncationMode(.middle)
                                                        }
                                                        .foregroundColor(Color(uiColor: .systemBackground).opacity(0.9))
                                                        .padding(.horizontal, 8)
                                                        .padding(.vertical, 4)
                                                        .background(Color(uiColor: .systemBackground).opacity(0.16))
                                                        .cornerRadius(8)
                                                    }
                                                }
                                                .padding(.horizontal, 12)
                                                .padding(.vertical, 9)
                                                .background(Color(uiColor: .label))
                                                .cornerRadius(16)
                                                Text(formatTs(item.ts))
                                                    .font(.caption2.monospaced())
                                                    .foregroundColor(YGTheme.secondary)
                                            }
                                        }
                                        .id(item.uid)
                                    }
                                }
                            }
                        }
                        .padding(16)
                    }
                    .scrollDismissesKeyboard(.interactively)
                    .onTapGesture {
                        dismissKeyboard()
                    }
                    .onChange(of: state.chatItems.count) { _ in
                        if let last = state.chatItems.last {
                            withAnimation(.easeOut(duration: 0.2)) {
                                proxy.scrollTo(last.uid, anchor: .bottom)
                            }
                        }
                    }
                }

                Divider()
                    .background(YGTheme.border)

                if pendingPhotoData != nil || pendingLogAttach {
                    HStack(spacing: 10) {
                        if let pdata = pendingPhotoData, let uiImg = UIImage(data: pdata) {
                            Image(uiImage: uiImg)
                                .resizable()
                                .scaledToFill()
                                .frame(width: 36, height: 36)
                                .clipped()
                                .cornerRadius(6)
                            VStack(alignment: .leading, spacing: 2) {
                                Text("Photo attached")
                                    .font(.caption.weight(.medium))
                                    .foregroundColor(YGTheme.primary)
                                Text(formatByteCount(pdata.count))
                                    .font(.caption2.monospaced())
                                    .foregroundColor(YGTheme.secondary)
                            }
                        } else if pendingLogAttach {
                            Image(systemName: "doc.plaintext")
                                .font(.system(size: 18))
                                .foregroundColor(YGTheme.accent)
                                .frame(width: 36, height: 36)
                                .background(YGTheme.card)
                                .cornerRadius(6)
                            VStack(alignment: .leading, spacing: 2) {
                                Text("yigitzra1n iOS log")
                                    .font(.caption.weight(.medium))
                                    .foregroundColor(YGTheme.primary)
                                Text("Status, tweaks & tweak log")
                                    .font(.caption2)
                                    .foregroundColor(YGTheme.secondary)
                            }
                        }
                        Spacer()
                        Button("Remove") {
                            pendingPhotoData = nil
                            selectedPhotoItem = nil
                            pendingLogAttach = false
                        }
                        .font(.caption.weight(.medium))
                        .foregroundColor(YGTheme.secondary)
                    }
                    .padding(.horizontal, 14)
                    .padding(.vertical, 8)
                    .background(YGTheme.card)
                }

                HStack(spacing: 8) {
                    PhotosPicker(selection: $selectedPhotoItem, matching: .images, photoLibrary: .shared()) {
                        Image(systemName: "photo.circle.fill")
                            .font(.system(size: 26))
                            .foregroundColor(pendingPhotoData != nil ? YGTheme.accent : YGTheme.secondary)
                    }
                    .accessibilityLabel("Attach Photo")

                    Button {
                        dismissKeyboard()
                        pendingPhotoData = nil
                        selectedPhotoItem = nil
                        pendingLogAttach.toggle()
                    } label: {
                        Image(systemName: "doc.text.fill")
                            .font(.system(size: 20))
                            .foregroundColor(pendingLogAttach ? YGTheme.accent : YGTheme.secondary)
                            .frame(width: 28, height: 28)
                    }
                    .accessibilityLabel("Attach yigitzra1n Log")

                    TextField(YGText.t("Mesaj yaz...", "Write a message..."), text: $draft, axis: .vertical)
                        .lineLimit(1...5)
                        .padding(.horizontal, 12)
                        .padding(.vertical, 9)
                        .background(Color(uiColor: .secondarySystemGroupedBackground))
                        .overlay(
                            RoundedRectangle(cornerRadius: 12, style: .continuous)
                                .stroke(Color(uiColor: .separator), lineWidth: 0.5)
                        )
                        .cornerRadius(12)
                        .foregroundColor(.primary)

                    let isBusy = state.isSendingMessage || state.isSendingAttachment
                    let canSend = pendingPhotoData != nil || pendingLogAttach || draft.trimmingCharacters(in: .whitespacesAndNewlines).count >= 2
                    Button {
                        let textToSend = draft
                        if let pdata = pendingPhotoData {
                            state.sendPhotoAttachment(rawData: pdata, note: textToSend) { ok in
                                if ok {
                                    draft = ""
                                    pendingPhotoData = nil
                                    selectedPhotoItem = nil
                                }
                            }
                        } else if pendingLogAttach {
                            state.sendYigitzra1nLog(note: textToSend) { ok in
                                if ok {
                                    draft = ""
                                    pendingLogAttach = false
                                }
                            }
                        } else {
                            state.sendMessage(text: textToSend) { ok in
                                if ok { draft = "" }
                            }
                        }
                    } label: {
                        if isBusy {
                            ProgressView()
                                .frame(width: 36, height: 36)
                        } else {
                            Image(systemName: "arrow.up.circle.fill")
                                .font(.system(size: 32))
                                .foregroundColor(canSend ? YGTheme.accent : Color(uiColor: .tertiaryLabel))
                        }
                    }
                    .disabled(isBusy || !canSend)
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 10)
                .background(Color.clear)
                .padding(.bottom, YGLayoutMetrics.floatingTabBarClearance)
            }
            .onChange(of: selectedPhotoItem) { newItem in
                guard let item = newItem else { return }
                Task {
                    if let data = try? await item.loadTransferable(type: Data.self) {
                        await MainActor.run {
                            pendingLogAttach = false
                            pendingPhotoData = data
                        }
                    }
                }
            }
            .background(YGTheme.bg)
            .navigationTitle(YGText.t("Mesajlar", "Messages"))
            .navigationBarTitleDisplayMode(.inline)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItemGroup(placement: .navigationBarTrailing) {
                    Button {
                        dismissKeyboard()
                        showCrashSheet = true
                    } label: {
                        Image(systemName: "doc.text.magnifyingglass")
                            .foregroundColor(YGTheme.secondary)
                    }
                    .accessibilityLabel("Device Crash Logs")

                    Button {
                        state.loadMessages()
                    } label: {
                        if state.isLoadingMessages {
                            ProgressView()
                        } else {
                            Image(systemName: "arrow.clockwise")
                                .foregroundColor(YGTheme.secondary)
                        }
                    }
                }
            }
            .onAppear {
                state.isOnMessagesTab = true
                state.latestUnreadReply = nil
                state.loadMessages()
            }
            .onDisappear {
                state.isOnMessagesTab = false
            }
            .task {
                while !Task.isCancelled {
                    try? await Task.sleep(nanoseconds: 10_000_000_000)
                    if Task.isCancelled { break }
                    await MainActor.run {
                        state.loadMessages(silent: true)
                    }
                }
            }
            .onChange(of: state.status?.deviceClientId) { cid in
                if let cid = cid, !cid.isEmpty {
                    state.loadMessages()
                }
            }
            .sheet(isPresented: $showCrashSheet) {
                CrashLogsSheet()
                    .environmentObject(state)
            }
            .sheet(isPresented: $showForumSheet) {
                NavigationStack {
                    List {
                        Section {
                            VStack(alignment: .leading, spacing: 8) {
                                Text("yigitzra1n Forum & My Data")
                                    .font(.headline)
                                    .foregroundColor(YGTheme.primary)
                                Text("Join the yigitzra1n community forum for device-specific help and guides, and view your support messages, crash logs, and notices on the web using your yigitzra1n ID. No email required.")
                                    .font(.caption)
                                    .foregroundColor(YGTheme.secondary)
                                if let cid = state.status?.deviceClientId, !cid.isEmpty {
                                    HStack(spacing: 8) {
                                        Text("Support ID")
                                            .font(.caption)
                                            .foregroundColor(YGTheme.secondary)
                                        Spacer()
                                        Text(revealClientId ? cid : "••••••••")
                                            .font(.system(.caption, design: .monospaced))
                                            .foregroundColor(YGTheme.primary)
                                        Button {
                                            revealClientId.toggle()
                                        } label: {
                                            Image(systemName: revealClientId ? "eye.slash" : "eye")
                                                .font(.caption)
                                                .foregroundColor(YGTheme.secondary)
                                        }
                                        .buttonStyle(.plain)
                                    }
                                    .padding(.top, 2)
                                }
                            }
                            .padding(.vertical, 4)
                            .listRowBackground(YGTheme.card)
                        }

                        if let err = state.forumError {
                            Section {
                                Text(err)
                                    .font(.caption)
                                    .foregroundColor(YGTheme.danger)
                                    .listRowBackground(YGTheme.danger.opacity(0.14))
                            }
                        }

                        if let ok = state.forumSuccess {
                            Section {
                                Text(ok)
                                    .font(.caption)
                                    .foregroundColor(YGTheme.accent)
                                    .listRowBackground(YGTheme.accent.opacity(0.14))
                            }
                        }

                        if state.isLoadingForumStatus {
                            Section {
                                HStack(spacing: 10) {
                                    ProgressView()
                                    Text("Checking account status...")
                                        .font(.caption)
                                        .foregroundColor(YGTheme.secondary)
                                }
                                .listRowBackground(YGTheme.card)
                            }
                        } else if state.forumMode == "claim" {
                            Section("Create Forum Account") {
                                TextField("Username (3-24, A-Z, 0-9, _)", text: $forumUsername)
                                    .textInputAutocapitalization(.never)
                                    .disableAutocorrection(true)
                                    .listRowBackground(YGTheme.card)
                                SecureField("Password (min 12 chars)", text: $forumPassword1)
                                    .listRowBackground(YGTheme.card)
                                SecureField("Repeat password", text: $forumPassword2)
                                    .listRowBackground(YGTheme.card)
                                Button {
                                    YGHaptics.impact(.medium)
                                    state.createForumAccount(
                                        username: forumUsername,
                                        password1: forumPassword1,
                                        password2: forumPassword2
                                    ) { ok in
                                        if ok {
                                            forumPassword1 = ""
                                            forumPassword2 = ""
                                        }
                                    }
                                } label: {
                                    HStack {
                                        if state.isCreatingForumAccount {
                                            ProgressView()
                                                .padding(.trailing, 4)
                                        }
                                        Text(state.isCreatingForumAccount ? "Creating..." : "Create Forum Account")
                                            .fontWeight(.semibold)
                                    }
                                    .frame(maxWidth: .infinity)
                                }
                                .disabled(state.isCreatingForumAccount || forumUsername.trimmingCharacters(in: .whitespaces).count < 3 || forumPassword1.count < 12)
                                .listRowBackground(YGTheme.card)
                            }
                        } else if state.forumMode == "login" {
                            Section("Account Linked") {
                                Text("This yigitzra1n ID is already linked to a forum account. Open the forum portal in Safari to sign in and view your messages and logs.")
                                    .font(.caption)
                                    .foregroundColor(YGTheme.secondary)
                                    .listRowBackground(YGTheme.card)
                            }
                        }

                        Section("Quick Links") {
                            Button {
                                YGHaptics.impact(.light)
                                state.openInForum()
                            } label: {
                                Label(state.isOpeningForum ? "Opening..." : "Open Forum & My Data in Safari", systemImage: "safari")
                            }
                            .disabled(state.isOpeningForum)
                            .listRowBackground(YGTheme.card)

                            Button {
                                YGHaptics.impact(.light)
                                state.openForumHome()
                            } label: {
                                Label("Browse Community Forum", systemImage: "bubble.left.and.bubble.right")
                            }
                            .listRowBackground(YGTheme.card)

                            Button {
                                YGHaptics.impact(.light)
                                state.openInstallGuide()
                            } label: {
                                Label("Open Install Guide", systemImage: "book")
                            }
                            .listRowBackground(YGTheme.card)
                        }
                    }
                    .scrollContentBackground(.hidden)
                    .background(YGTheme.bg)
                    .navigationTitle("Forum")
                    .navigationBarTitleDisplayMode(.inline)
                    .toolbar {
                        ToolbarItem(placement: .navigationBarLeading) {
                            Button("Refresh") {
                                state.loadForumStatus()
                            }
                            .disabled(state.isLoadingForumStatus)
                        }
                        ToolbarItem(placement: .navigationBarTrailing) {
                            Button("Done") {
                                showForumSheet = false
                            }
                        }
                    }
                }
            }
        }
    }

    private func formatByteCount(_ bytes: Int) -> String {
        if bytes >= 1_048_576 {
            return String(format: "%.1f MB", Double(bytes) / 1_048_576.0)
        }
        if bytes >= 1024 {
            return String(format: "%.1f KB", Double(bytes) / 1024.0)
        }
        return "\(bytes) B"
    }

    private func formatTs(_ ts: Int) -> String {
        let dt = Date(timeIntervalSince1970: TimeInterval(ts))
        return Self.tsFormatter.string(from: dt)
    }
}

private struct CrashLogsSheet: View {
    @EnvironmentObject var state: AppState
    @Environment(\.dismiss) private var dismiss
    @State private var filter = "all"
    @State private var query = ""

    private var filteredLogs: [CrashLogEntry] {
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return state.crashLogs.filter { item in
            if filter == "panic" && item.category != "panic" { return false }
            if filter == "crash" && item.category != "crash" { return false }
            if !q.isEmpty && !item.name.lowercased().contains(q) { return false }
            return true
        }
    }

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                Picker("Filter", selection: $filter) {
                    Text("All").tag("all")
                    Text("Panics").tag("panic")
                    Text("Crashes").tag("crash")
                }
                .pickerStyle(.segmented)
                .padding(.horizontal, 16)
                .padding(.vertical, 10)

                if let err = state.crashLogsError {
                    HStack(spacing: 8) {
                        Image(systemName: "exclamationmark.triangle.fill")
                            .foregroundColor(YGTheme.danger)
                        Text(err)
                            .font(.caption)
                            .foregroundColor(YGTheme.primary)
                        Spacer()
                    }
                    .padding(.horizontal, 16)
                    .padding(.vertical, 8)
                    .background(YGTheme.danger.opacity(0.14))
                }

                List {
                    if state.isLoadingCrashLogs && state.crashLogs.isEmpty {
                        HStack(spacing: 10) {
                            ProgressView()
                            Text("Reading device crash logs...")
                                .font(.subheadline)
                                .foregroundColor(YGTheme.secondary)
                        }
                        .listRowBackground(YGTheme.card)
                    } else if filteredLogs.isEmpty {
                        Text(state.crashLogs.isEmpty ? "No analytics or crash logs found on this device." : "No matching logs.")
                            .font(.footnote)
                            .foregroundColor(YGTheme.secondary)
                            .listRowBackground(YGTheme.card)
                    } else {
                        ForEach(filteredLogs) { item in
                            HStack(spacing: 10) {
                                VStack(alignment: .leading, spacing: 4) {
                                    Text(item.name)
                                        .font(.system(size: 12, weight: .medium, design: .monospaced))
                                        .foregroundColor(YGTheme.primary)
                                        .lineLimit(1)
                                        .truncationMode(.middle)
                                    HStack(spacing: 6) {
                                        Text(item.category.uppercased())
                                            .font(.system(size: 9, weight: .semibold, design: .monospaced))
                                            .foregroundColor(item.category == "panic" ? YGTheme.danger : YGTheme.secondary)
                                            .padding(.horizontal, 5)
                                            .padding(.vertical, 1)
                                            .overlay(
                                                RoundedRectangle(cornerRadius: 4)
                                                    .stroke(item.category == "panic" ? YGTheme.danger : YGTheme.border, lineWidth: 1)
                                            )
                                        Text("\(fmtSize(item.size)) · \(fmtDate(item.mtime))")
                                            .font(.caption2.monospaced())
                                            .foregroundColor(YGTheme.secondary)
                                    }
                                }
                                Spacer(minLength: 6)
                                if state.sendingCrashPath == item.path {
                                    ProgressView()
                                } else if state.sentCrashPaths.contains(item.path) {
                                    Label("Sent", systemImage: "checkmark.circle.fill")
                                        .font(.caption.weight(.semibold))
                                        .foregroundColor(YGTheme.accent)
                                } else {
                                    Button("Send") {
                                        state.sendCrashLog(item)
                                    }
                                    .font(.caption.weight(.semibold))
                                    .foregroundColor(.black)
                                    .padding(.horizontal, 10)
                                    .padding(.vertical, 6)
                                    .background(YGTheme.primary)
                                    .cornerRadius(8)
                                    .buttonStyle(.plain)
                                    .disabled(state.sendingCrashPath != nil)
                                }
                            }
                            .padding(.vertical, 2)
                            .listRowBackground(YGTheme.card)
                        }
                    }
                }
                .scrollContentBackground(.hidden)
                .searchable(text: $query, prompt: "Filter crash reports")
            }
            .background(YGLiquidGlassBackground())
            .navigationTitle("Device Crash Logs")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .navigationBarLeading) {
                    Button("Done") { dismiss() }
                        .foregroundColor(YGTheme.primary)
                }
                ToolbarItem(placement: .navigationBarTrailing) {
                    Button {
                        state.loadCrashLogs()
                    } label: {
                        Image(systemName: "arrow.clockwise")
                            .foregroundColor(YGTheme.secondary)
                    }
                    .disabled(state.isLoadingCrashLogs)
                }
            }
            .onAppear {
                state.loadCrashLogs()
            }
        }
    }

    private func fmtSize(_ bytes: Int) -> String {
        if bytes >= 1_048_576 { return String(format: "%.1f MB", Double(bytes) / 1_048_576.0) }
        if bytes >= 1024 { return String(format: "%.1f KB", Double(bytes) / 1024.0) }
        return "\(bytes) B"
    }

    private static let dateFormatter: DateFormatter = {
        let fmt = DateFormatter()
        fmt.dateFormat = "dd.MM HH:mm"
        return fmt
    }()

    private func fmtDate(_ ts: Int) -> String {
        let dt = Date(timeIntervalSince1970: TimeInterval(ts))
        return Self.dateFormatter.string(from: dt)
    }
}

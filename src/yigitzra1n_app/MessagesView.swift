import SwiftUI
import UIKit

struct MessagesView: View {
    @EnvironmentObject var state: AppState
    @State private var draft = ""
    @State private var isEditingName = false
    @State private var nameDraft = ""
    @State private var copiedId = false
    @State private var showCrashSheet = false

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
                                Text(copiedId ? "Copied" : (state.senderName.isEmpty ? "ID: \(cid)" : "\(state.senderName) · \(cid)"))
                                    .font(.system(size: 11, design: .monospaced))
                                    .foregroundColor(copiedId ? YGTheme.accent : YGTheme.secondary)
                                    .lineLimit(1)
                                    .truncationMode(.middle)
                            }
                            .buttonStyle(.plain)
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

                        if isEditingName {
                            HStack(spacing: 8) {
                                TextField("Optional handle (e.g. GitHub name)", text: $nameDraft)
                                    .font(.caption)
                                    .padding(.horizontal, 10)
                                    .padding(.vertical, 6)
                                    .background(YGTheme.bg)
                                    .cornerRadius(8)
                                    .foregroundColor(YGTheme.primary)
                                    .textInputAutocapitalization(.never)
                                    .disableAutocorrection(true)
                                Button("Save") {
                                    state.updateSenderName(nameDraft)
                                    isEditingName = false
                                    dismissKeyboard()
                                }
                                .font(.caption.weight(.semibold))
                                .foregroundColor(.black)
                                .padding(.horizontal, 10)
                                .padding(.vertical, 6)
                                .background(YGTheme.primary)
                                .cornerRadius(8)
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
                                                        .foregroundColor(.black)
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
                                                        .foregroundColor(.black.opacity(0.8))
                                                        .padding(.horizontal, 8)
                                                        .padding(.vertical, 4)
                                                        .background(Color.black.opacity(0.1))
                                                        .cornerRadius(8)
                                                    }
                                                }
                                                .padding(.horizontal, 12)
                                                .padding(.vertical, 9)
                                                .background(YGTheme.primary)
                                                .cornerRadius(14)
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

                HStack(spacing: 10) {
                    Button {
                        dismissKeyboard()
                        showCrashSheet = true
                    } label: {
                        Image(systemName: "paperclip.circle.fill")
                            .font(.system(size: 28))
                            .foregroundColor(YGTheme.secondary)
                    }
                    .accessibilityLabel("Send Crash Log")

                    TextField("Write a message...", text: $draft, axis: .vertical)
                        .lineLimit(1...5)
                        .padding(.horizontal, 12)
                        .padding(.vertical, 8)
                        .background(YGTheme.card)
                        .cornerRadius(12)
                        .foregroundColor(YGTheme.primary)

                    Button {
                        let textToSend = draft
                        state.sendMessage(text: textToSend) { ok in
                            if ok { draft = "" }
                        }
                    } label: {
                        if state.isSendingMessage {
                            ProgressView()
                                .frame(width: 36, height: 36)
                        } else {
                            Image(systemName: "arrow.up.circle.fill")
                                .font(.system(size: 30))
                                .foregroundColor(draft.trimmingCharacters(in: .whitespacesAndNewlines).count >= 2 ? YGTheme.primary : YGTheme.secondary)
                        }
                    }
                    .disabled(state.isSendingMessage || draft.trimmingCharacters(in: .whitespacesAndNewlines).count < 2)
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 10)
                .background(YGTheme.bg)
            }
            .background(YGTheme.bg)
            .navigationTitle("Messages")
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
                state.loadMessages()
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
            .background(YGTheme.bg)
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

import SwiftUI
import UIKit
import PhotosUI

struct MessagesView: View {
    @EnvironmentObject var state: AppState
    @State private var titleText = ""
    @State private var bodyText = ""
    @State private var category = "bug"
    @State private var isPrivate = false
    @State private var attachments: [ForumTopicUploadFile] = []
    @State private var selectedPhotoItem: PhotosPickerItem? = nil

    @State private var topics: [ForumTopicItem] = []
    @State private var isLoadingTopics = false
    @State private var isPosting = false
    @State private var errorMsg: String? = nil
    @State private var postedTopic: ForumTopicItem? = nil

    @State private var showCrashSheet = false
    @State private var showForumSheet = false
    @State private var forumUsername = ""
    @State private var forumPassword1 = ""
    @State private var forumPassword2 = ""
    @State private var revealClientId = false
    @State private var copiedId = false

    private var detectedDevice: String {
        let name = DevicePlatform.defaultDisplayName
        let allowed = ["iPhone 6s", "iPhone 6s Plus", "iPhone 7", "iPhone 7 Plus"]
        return allowed.contains(name) ? name : ""
    }

    private func loadTopics(silent: Bool = false) {
        guard let cid = state.status?.deviceClientId, !cid.isEmpty else { return }
        if !silent { isLoadingTopics = true }
        NetworkService.shared.fetchForumTopics(clientId: cid, visibility: "all", limit: 50) { res in
            DispatchQueue.main.async {
                isLoadingTopics = false
                switch res {
                case .success(let list):
                    topics = list
                    if !silent { errorMsg = nil }
                case .failure(let err):
                    if !silent { errorMsg = err.localizedDescription }
                }
            }
        }
    }

    private func postTopic() {
        guard let cid = state.status?.deviceClientId, !cid.isEmpty else {
            errorMsg = YGText.t("Destek ID henüz hazır değil.", "Support ID is not ready yet.")
            return
        }
        UIApplication.shared.sendAction(#selector(UIResponder.resignFirstResponder), to: nil, from: nil, for: nil)
        isPosting = true
        errorMsg = nil
        postedTopic = nil
        NetworkService.shared.createForumTopic(
            clientId: cid,
            title: titleText,
            body: bodyText,
            category: category,
            device: detectedDevice,
            isPrivate: isPrivate,
            attachments: attachments
        ) { res in
            DispatchQueue.main.async {
                isPosting = false
                switch res {
                case .success(let item):
                    YGHaptics.notify(.success)
                    postedTopic = item
                    titleText = ""
                    bodyText = ""
                    attachments = []
                    loadTopics(silent: true)
                case .failure(let err):
                    YGHaptics.notify(.error)
                    errorMsg = err.localizedDescription
                }
            }
        }
    }

    var body: some View {
        NavigationStack {
            Form {
                if let err = errorMsg {
                    Section {
                        Text(err)
                            .font(.footnote)
                            .foregroundColor(YGTheme.danger)
                    }
                }

                if let created = postedTopic {
                    Section {
                        VStack(alignment: .leading, spacing: 6) {
                            Text(YGText.t(
                                "Konu #\(created.topicId) açıldı\(created.isPrivate ? " (Private)" : "").",
                                "Topic #\(created.topicId) posted\(created.isPrivate ? " (Private)" : "")."
                            ))
                            .font(.subheadline.weight(.semibold))
                            if let url = URL(string: created.url) {
                                Button(YGText.t("Safari'de Aç", "Open in Safari")) {
                                    UIApplication.shared.open(url)
                                }
                                .font(.footnote.weight(.medium))
                            }
                        }
                    }
                }

                Section {
                    TextField(YGText.t("Başlık (en az 6 karakter)", "Title (min 6 characters)"), text: $titleText)
                        .textInputAutocapitalization(.sentences)

                    Picker(YGText.t("Kategori", "Category"), selection: $category) {
                        Text(YGText.t("Hata bildirimi", "Bug report")).tag("bug")
                        Text(YGText.t("Yardım", "Help")).tag("help")
                        Text(YGText.t("Rehber", "Guide")).tag("guide")
                        Text(YGText.t("Genel", "General")).tag("chat")
                    }

                    ZStack(alignment: .topLeading) {
                        if bodyText.isEmpty {
                            Text(YGText.t("Sorunu kısaca anlat...", "Describe what happened..."))
                                .foregroundColor(YGTheme.secondary.opacity(0.65))
                                .padding(.top, 8)
                                .padding(.leading, 4)
                                .allowsHitTesting(false)
                        }
                        TextEditor(text: $bodyText)
                            .frame(minHeight: 110)
                    }

                    Toggle(YGText.t("Private (sadece Yiğit ve sen)", "Private (only Yiğit and you)"), isOn: $isPrivate)

                    HStack(spacing: 12) {
                        PhotosPicker(selection: $selectedPhotoItem, matching: .images) {
                            Label(YGText.t("Fotoğraf", "Photo"), systemImage: "photo")
                        }
                        .buttonStyle(.borderless)
                        .disabled(attachments.count >= 5)

                        Spacer()

                        Button {
                            showCrashSheet = true
                        } label: {
                            Label(YGText.t("Crash Log", "Crash Log"), systemImage: "doc.text")
                        }
                        .buttonStyle(.borderless)
                        .disabled(attachments.count >= 5)
                    }

                    ForEach(attachments) { file in
                        HStack {
                            Text(file.name)
                                .font(.caption.monospaced())
                                .lineLimit(1)
                            Spacer()
                            Text(fmtSize(file.data.count))
                                .font(.caption2.monospaced())
                                .foregroundColor(YGTheme.secondary)
                            Button {
                                attachments.removeAll { $0.id == file.id }
                            } label: {
                                Image(systemName: "xmark.circle.fill")
                                    .foregroundColor(YGTheme.secondary)
                            }
                            .buttonStyle(.plain)
                        }
                    }

                    Button {
                        postTopic()
                    } label: {
                        HStack {
                            Spacer()
                            if isPosting {
                                ProgressView()
                            } else {
                                Text(YGText.t("Konu Aç", "Post Topic"))
                                    .fontWeight(.semibold)
                            }
                            Spacer()
                        }
                    }
                    .disabled(isPosting || titleText.trimmingCharacters(in: .whitespacesAndNewlines).count < 6 || bodyText.trimmingCharacters(in: .whitespacesAndNewlines).count < 10)
                } header: {
                    Text(YGText.t("Foruma konu aç", "Open a forum topic"))
                } footer: {
                    Text(YGText.t(
                        "Özel mesajlar kapatıldı. Log veya kişisel bilgi ekliyorsan Private aç.",
                        "Direct messages are closed. Turn on Private if you attach logs or personal info."
                    ))
                }

                Section(YGText.t("Konularım", "Your topics")) {
                    if isLoadingTopics && topics.isEmpty {
                        HStack(spacing: 8) {
                            ProgressView()
                            Text(YGText.t("Yükleniyor...", "Loading..."))
                                .foregroundColor(YGTheme.secondary)
                        }
                    } else if topics.isEmpty {
                        Text(YGText.t("Henüz konu yok.", "No topics yet."))
                            .foregroundColor(YGTheme.secondary)
                    } else {
                        ForEach(topics) { t in
                            Button {
                                if let url = URL(string: t.url) {
                                    UIApplication.shared.open(url)
                                }
                            } label: {
                                VStack(alignment: .leading, spacing: 3) {
                                    HStack {
                                        Text(t.title)
                                            .font(.subheadline.weight(.medium))
                                            .foregroundColor(YGTheme.primary)
                                            .lineLimit(2)
                                        Spacer()
                                        if t.isPrivate {
                                            Text("Private")
                                                .font(.caption2.weight(.semibold))
                                                .foregroundColor(YGTheme.danger)
                                        }
                                    }
                                    Text("\(t.category) · \(t.replyCount) \(YGText.t("yanıt", "replies"))")
                                        .font(.caption2.monospaced())
                                        .foregroundColor(YGTheme.secondary)
                                }
                                .padding(.vertical, 2)
                            }
                        }
                    }
                }

                Section(YGText.t("Bağlantılar", "Links")) {
                    if let cid = state.status?.deviceClientId, !cid.isEmpty {
                        HStack {
                            Text(copiedId ? YGText.t("Kopyalandı", "Copied") : (revealClientId ? cid : "ID: ••••••••"))
                                .font(.caption.monospaced())
                                .foregroundColor(YGTheme.secondary)
                                .lineLimit(1)
                                .truncationMode(.middle)
                            Spacer()
                            Button {
                                revealClientId.toggle()
                            } label: {
                                Image(systemName: revealClientId ? "eye.slash" : "eye")
                                    .foregroundColor(YGTheme.secondary)
                            }
                            .buttonStyle(.plain)
                            Button {
                                UIPasteboard.general.string = cid
                                copiedId = true
                                DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { copiedId = false }
                            } label: {
                                Image(systemName: "doc.on.doc")
                                    .foregroundColor(YGTheme.secondary)
                            }
                            .buttonStyle(.plain)
                        }
                    }

                    Button {
                        showForumSheet = true
                        state.loadForumStatus()
                    } label: {
                        Label(YGText.t("Forum ve Verilerim", "Forum & My Data"), systemImage: "person.2")
                    }

                    Button {
                        if let url = URL(string: "https://t.me/ygtxzra1n") {
                            UIApplication.shared.open(url)
                        }
                    } label: {
                        Label("Telegram @ygtxzra1n", systemImage: "paperplane")
                    }
                }
            }
            .navigationTitle(YGText.t("Destek", "Support"))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .navigationBarTrailing) {
                    Button {
                        loadTopics(silent: false)
                    } label: {
                        Image(systemName: "arrow.clockwise")
                    }
                    .disabled(isLoadingTopics)
                }
            }
            .refreshable {
                loadTopics(silent: false)
            }
            .onAppear {
                loadTopics(silent: true)
            }
            .onChange(of: state.status?.deviceClientId) { cid in
                if let cid = cid, !cid.isEmpty, topics.isEmpty {
                    loadTopics(silent: true)
                }
            }
            .onChange(of: selectedPhotoItem) { item in
                guard let item = item else { return }
                Task {
                    let loaded = try? await item.loadTransferable(type: Data.self)
                    await MainActor.run {
                        selectedPhotoItem = nil
                        guard let raw = loaded, let img = UIImage(data: raw), let jpg = img.jpegData(compressionQuality: 0.8) else {
                            errorMsg = YGText.t("Seçilen fotoğraf okunamadı.", "Could not process selected photo.")
                            return
                        }
                        if jpg.count > 5 * 1024 * 1024 {
                            errorMsg = YGText.t("Fotoğraf 5 MB sınırını aşıyor.", "Photo exceeds the 5 MB limit.")
                            return
                        }
                        if attachments.count < 5 {
                            attachments.append(ForumTopicUploadFile(
                                name: "photo-\(attachments.count + 1).jpg",
                                contentType: "image/jpeg",
                                data: jpg
                            ))
                        }
                    }
                }
            }
            .sheet(isPresented: $showCrashSheet) {
                CrashLogsAttachSheet(onPick: { entry in
                    DispatchQueue.global(qos: .userInitiated).async {
                        do {
                            let raw = try HelperBridge.shared.readCrashLog(path: entry.path)
                            DispatchQueue.main.async {
                                if raw.count > 5 * 1024 * 1024 {
                                    errorMsg = YGText.t("Log dosyası 5 MB sınırını aşıyor.", "Log file exceeds 5 MB limit.")
                                } else if attachments.count < 5 && !attachments.contains(where: { $0.sourcePath == entry.path }) {
                                    attachments.append(ForumTopicUploadFile(
                                        name: entry.name,
                                        contentType: "text/plain",
                                        data: raw,
                                        sourcePath: entry.path
                                    ))
                                    isPrivate = true
                                }
                                showCrashSheet = false
                            }
                        } catch {
                            DispatchQueue.main.async {
                                errorMsg = error.localizedDescription
                                showCrashSheet = false
                            }
                        }
                    }
                })
                .environmentObject(state)
            }
            .sheet(isPresented: $showForumSheet) {
                forumPortalSheet
            }
        }
    }

    private var forumPortalSheet: some View {
        NavigationStack {
            Form {
                if let err = state.forumError {
                    Section { Text(err).font(.footnote).foregroundColor(YGTheme.danger) }
                }
                if let ok = state.forumSuccess {
                    Section { Text(ok).font(.footnote).foregroundColor(YGTheme.primary) }
                }
                Section {
                    if state.isLoadingForumStatus {
                        HStack { ProgressView(); Text(YGText.t("Kontrol ediliyor...", "Checking...")) }
                    } else if state.forumMode == "claim" {
                        TextField(YGText.t("Kullanıcı adı (3–24)", "Username (3–24)"), text: $forumUsername)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                        SecureField(YGText.t("Şifre (en az 12 karakter)", "Password (min 12 chars)"), text: $forumPassword1)
                        SecureField(YGText.t("Şifreyi tekrarla", "Repeat password"), text: $forumPassword2)
                        Button(state.isCreatingForumAccount ? YGText.t("Oluşturuluyor...", "Creating...") : YGText.t("Hesap Oluştur", "Create Account")) {
                            state.createForumAccount(username: forumUsername, password1: forumPassword1, password2: forumPassword2) { ok in
                                if ok { forumPassword1 = ""; forumPassword2 = "" }
                            }
                        }
                        .disabled(state.isCreatingForumAccount)
                    } else {
                        Button(state.isOpeningForum
                               ? YGText.t("Açılıyor...", "Opening...")
                               : YGText.t("Forum ve Verilerim'i Aç", "Open Forum & My Data")) {
                            state.openInForum()
                        }
                        .disabled(state.isOpeningForum)
                    }
                }
            }
            .navigationTitle(YGText.t("Forum & Verilerim", "Forum & My Data"))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .navigationBarLeading) {
                    Button(YGText.t("Kapat", "Done")) { showForumSheet = false }
                }
            }
        }
    }

    private func fmtSize(_ bytes: Int) -> String {
        if bytes >= 1_048_576 { return String(format: "%.1f MB", Double(bytes) / 1_048_576.0) }
        if bytes >= 1024 { return String(format: "%.1f KB", Double(bytes) / 1024.0) }
        return "\(bytes) B"
    }
}

private struct CrashLogsAttachSheet: View {
    @EnvironmentObject var state: AppState
    @Environment(\.dismiss) private var dismiss
    let onPick: (CrashLogEntry) -> Void
    @State private var query = ""

    private var filtered: [CrashLogEntry] {
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return state.crashLogs.filter { q.isEmpty || $0.name.lowercased().contains(q) }
    }

    var body: some View {
        NavigationStack {
            List {
                if state.isLoadingCrashLogs && state.crashLogs.isEmpty {
                    ProgressView()
                } else if filtered.isEmpty {
                    Text(YGText.t("Log bulunamadı.", "No crash logs found."))
                        .foregroundColor(YGTheme.secondary)
                } else {
                    ForEach(filtered) { item in
                        Button {
                            onPick(item)
                        } label: {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(item.name)
                                    .font(.caption.monospaced())
                                    .foregroundColor(YGTheme.primary)
                                Text("\(item.category) · \(item.size) B")
                                    .font(.caption2.monospaced())
                                    .foregroundColor(YGTheme.secondary)
                            }
                        }
                    }
                }
            }
            .searchable(text: $query)
            .navigationTitle(YGText.t("Crash Log Ekle", "Attach Crash Log"))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .navigationBarLeading) {
                    Button(YGText.t("Kapat", "Done")) { dismiss() }
                }
            }
            .onAppear { state.loadCrashLogs() }
        }
    }
}

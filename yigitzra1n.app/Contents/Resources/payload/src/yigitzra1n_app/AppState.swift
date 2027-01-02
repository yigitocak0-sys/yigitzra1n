import Foundation
import SwiftUI
import UIKit

final class AppState: ObservableObject {
    private static let appliedAssetKey = "yg_applied_app_asset_stamp"
    private static let appOpenPingKey = "yg_app_open_ping_stamp"
    private static let cachedStatusKey = "yg_cached_device_status_v1"
    private static let dismissedBroadcastIdsKey = "yg_dismissed_broadcast_ids"

    @Published var status: DeviceStatus?
    @Published var tweaks: TweaksConfig = TweaksConfig()
    @Published var savedTweaks: TweaksConfig = TweaksConfig()
    @Published var isLoading: Bool = false
    @Published var isApplying: Bool = false
    @Published private(set) var savingPerformance = false
    @Published var isRunningJbAction: Bool = false
    @Published var needsUserspaceReboot: Bool = false
    @Published var errorMessage: String?
    @Published var infoBanner: String?

    @Published var releases: [GitHubRelease] = []
    @Published var isLoadingReleases: Bool = false
    @Published var releasesError: String?
    @Published var isUpdatingApp: Bool = false
    @Published var updateStatusText: String?
    @Published var pendingRestartVersion: String?
    @Published var showRestartAlert: Bool = false

    private static let senderNameKey = "yg_chat_sender_name"
    private static let lastNotifiedDevKey = "yg_last_notified_dev_msg"

    @Published var chatItems: [ChatItem] = []
    @Published var senderName: String = UserDefaults.standard.string(forKey: "yg_chat_sender_name") ?? ""
    @Published var isLoadingMessages: Bool = false
    @Published var isSendingMessage: Bool = false
    @Published var isSendingAttachment: Bool = false
    @Published var messagesError: String?
    @Published var isOpeningForum: Bool = false
    @Published var isLoadingForumStatus: Bool = false
    @Published var isCreatingForumAccount: Bool = false
    @Published var forumMode: String = ""
    @Published var forumHomeURL: URL = NetworkService.shared.defaultForumURL
    @Published var forumError: String?
    @Published var forumSuccess: String?
    @Published var unreadMessagesCount: Int = 0
    @Published var latestUnreadReply: ChatItem? = nil
    @Published var isOnMessagesTab: Bool = false
    @Published var shouldOpenMessagesTab: Bool = false
    @Published var broadcastNotifications: [BroadcastNotification] = []
    @Published var activeBroadcastNotification: BroadcastNotification? = nil

    @Published var crashLogs: [CrashLogEntry] = []
    @Published var isLoadingCrashLogs: Bool = false
    @Published var crashLogsError: String?
    @Published var sendingCrashPath: String?
    @Published var sentCrashPaths: Set<String> = []

    @Published var otaManifest: OtaManifest?
    @Published var otaZipAsset: GitHubAsset?
    @Published var isLoadingOta: Bool = false
    @Published var isApplyingOta: Bool = false
    @Published var otaStatusText: String?
    @Published var otaError: String?
    @Published var otaWarnings: [String] = []
    @Published var otaNeedsRespring: Bool = false
    @Published var otaNeedsReboot: Bool = false

    private var lastAutoCheckDate: Date = .distantPast
    private var lastStatusRefreshDate: Date = .distantPast
    private var isFetchingNotifications: Bool = false

    init() {
        if let cached = UserDefaults.standard.data(forKey: Self.cachedStatusKey),
           let st = try? JSONDecoder().decode(DeviceStatus.self, from: cached) {
            self.status = st
            self.tweaks = st.tweaks
            self.savedTweaks = st.tweaks
        }
    }

    var isIos26: Bool {
        status?.isIos26 ?? DevicePlatform.isIos26
    }

    var isA10Hardware: Bool {
        status?.isA10Hardware ?? DevicePlatform.isA10Hardware
    }

    var isA10Ios18: Bool {
        status?.isA10Ios18 ?? DevicePlatform.isA10Ios18
    }

    var deviceDisplayName: String {
        status?.deviceDisplayName ?? DevicePlatform.defaultDisplayName
    }

    var hasUnsavedChanges: Bool {
        tweaks != savedTweaks
    }

    var needsBackboardRestart: Bool {
        tweaks.dynamicIslandSubtype != savedTweaks.dynamicIslandSubtype ||
        tweaks.visualizeTouches != savedTweaks.visualizeTouches ||
        tweaks.hideRespringLogo != savedTweaks.hideRespringLogo ||
        tweaks.alwaysOnDisplay != savedTweaks.alwaysOnDisplay ||
        tweaks.chargeLimit != savedTweaks.chargeLimit ||
        tweaks.actionButton != savedTweaks.actionButton
    }

    private func assetStamp(release: GitHubRelease, asset: GitHubAsset) -> String {
        "\(release.tagName)|\(asset.id ?? 0)|\(asset.updatedAt ?? "")|\(asset.size)"
    }

    private func compareVersions(_ a: String, _ b: String) -> Int {
        let pa = a.trimmingCharacters(in: CharacterSet(charactersIn: "vV ")).split(separator: ".").map { Int($0) ?? 0 }
        let pb = b.trimmingCharacters(in: CharacterSet(charactersIn: "vV ")).split(separator: ".").map { Int($0) ?? 0 }
        let n = max(pa.count, pb.count)
        for i in 0..<n {
            let va = i < pa.count ? pa[i] : 0
            let vb = i < pb.count ? pb[i] : 0
            if va != vb { return va > vb ? 1 : -1 }
        }
        return 0
    }

    private func parseISO8601(_ s: String?) -> Date? {
        guard let s = s, !s.isEmpty else { return nil }
        let f1 = ISO8601DateFormatter()
        f1.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let d = f1.date(from: s) { return d }
        let f2 = ISO8601DateFormatter()
        f2.formatOptions = [.withInternetDateTime]
        return f2.date(from: s)
    }

    func isUpdateAvailable(release: GitHubRelease, asset: GitHubAsset) -> Bool {
        if pendingRestartVersion != nil {
            return false
        }
        let stamp = assetStamp(release: release, asset: asset)
        let applied = UserDefaults.standard.string(forKey: Self.appliedAssetKey) ?? ""
        if applied == stamp {
            return false
        }
        let verCmp = compareVersions(release.tagName, YIGITZRA1N_APP_VERSION)
        if verCmp > 0 {
            return true
        }
        if verCmp < 0 {
            return false
        }
        if let remoteDate = parseISO8601(asset.updatedAt), YIGITZRA1N_BUILD_EPOCH > 0 {
            return remoteDate.timeIntervalSince1970 > YIGITZRA1N_BUILD_EPOCH + 21600
        }
        return false
    }

    private func shouldAutoInstall(release: GitHubRelease, asset: GitHubAsset, stamp: String) -> Bool {
        let verCmp = compareVersions(release.tagName, YIGITZRA1N_APP_VERSION)
        if verCmp > 0 && isUpdateAvailable(release: release, asset: asset) {
            return true
        }
        if verCmp <= 0 && !isUpdateAvailable(release: release, asset: asset) {
            UserDefaults.standard.set(stamp, forKey: Self.appliedAssetKey)
        }
        return false
    }

    func restartAppNow() {
        showRestartAlert = false
        DispatchQueue.global(qos: .userInitiated).async {
            HelperBridge.shared.relaunchApp()
            usleep(150000)
            exit(0)
        }
    }

    func checkForAutoUpdate(force: Bool = false) {
        if isUpdatingApp || isLoadingReleases { return }
        if !force && Date().timeIntervalSince(lastAutoCheckDate) < 30 { return }
        lastAutoCheckDate = Date()
        isLoadingReleases = true
        NetworkService.shared.fetchReleases { result in
            DispatchQueue.main.async {
                self.isLoadingReleases = false
                guard case .success(let list) = result else { return }
                self.releases = list
                self.loadOtaManifestFromReleases(list)
                for rel in list {
                    if let asset = rel.assets.first(where: { $0.name == "yigitzra1n-app.zip" }) {
                        let stamp = self.assetStamp(release: rel, asset: asset)
                        if self.shouldAutoInstall(release: rel, asset: asset, stamp: stamp) {
                            self.performSelfUpdate(release: rel, asset: asset, auto: true)
                        }
                        break
                    }
                }
            }
        }
    }

    func refreshStatus(attempt: Int = 0, force: Bool = true) {
        if savingPerformance || (isLoading && attempt == 0) { return }
        if !force && attempt == 0 && status != nil && Date().timeIntervalSince(lastStatusRefreshDate) < 8.0 {
            return
        }
        isLoading = true
        if attempt == 0 { errorMessage = nil }
        DispatchQueue.global(qos: .userInitiated).async {
            do {
                let st = try HelperBridge.shared.fetchStatus()
                ForumTokenStore.syncWithHelper(clientId: st.deviceClientId, helperToken: st.forumDeviceToken)
                var cachedSt = st
                cachedSt.forumDeviceToken = nil
                if let enc = try? JSONEncoder().encode(cachedSt) {
                    UserDefaults.standard.set(enc, forKey: Self.cachedStatusKey)
                }
                DispatchQueue.main.async {
                    self.lastStatusRefreshDate = Date()
                    self.status = st
                    self.tweaks = st.tweaks
                    self.savedTweaks = st.tweaks
                    self.errorMessage = nil
                    self.isLoading = false
                    self.reportAppOpenIfNeeded(st)
                }
            } catch {
                if attempt < 2 {
                    let delay = attempt == 0 ? 0.5 : 1.2
                    DispatchQueue.main.asyncAfter(deadline: .now() + delay) {
                        self.refreshStatus(attempt: attempt + 1, force: true)
                    }
                    return
                }
                DispatchQueue.main.async {
                    if self.status == nil {
                        self.errorMessage = error.localizedDescription
                    }
                    self.isLoading = false
                }
            }
        }
    }

    private func reportAppOpenIfNeeded(_ st: DeviceStatus) {
        let cid = st.deviceClientId.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cid.isEmpty else { return }
        let df = DateFormatter()
        df.calendar = Calendar(identifier: .gregorian)
        df.dateFormat = "yyyy-MM-dd"
        let stamp = "\(YIGITZRA1N_APP_VERSION)|\(df.string(from: Date()))"
        if UserDefaults.standard.string(forKey: Self.appOpenPingKey) == stamp {
            return
        }
        UserDefaults.standard.set(stamp, forKey: Self.appOpenPingKey)
        let patchList = (st.installedPatches ?? [:]).keys.sorted().joined(separator: ",")
        let meta = patchList.isEmpty ? "ios=\(st.iosVersion)" : "patches=\(patchList)"
        NetworkService.shared.sendTelemetryEvent(
            clientId: cid,
            event: "app_open",
            command: "ios_app",
            step: "APP_OPEN",
            reason: "active",
            iosVersion: st.iosVersion,
            board: st.board,
            meta: meta
        )
    }

    func setPerformance(_ profile: A10Profile, reducedBlur: Bool) {
        guard status?.a10Supported == true, !savingPerformance, !isApplying, !isLoading else { return }
        let blur = profile != .stock && reducedBlur
        savingPerformance = true
        errorMessage = nil
        infoBanner = nil
        DispatchQueue.global(qos: .userInitiated).async {
            let result = HelperBridge.shared.run(["performance", profile.rawValue, blur ? "1" : "0"],
                                                 timeoutSeconds: 45)
            let response = try? JSONDecoder().decode(HelperResult.self, from: result.stdout)
            DispatchQueue.main.async {
                self.savingPerformance = false
                guard result.code == 0, response?.ok == true else {
                    self.errorMessage = response?.error ?? (result.stderr.isEmpty
                        ? "I couldn't save the performance settings." : result.stderr)
                    return
                }
                self.status?.a10Profile = profile
                self.status?.a10ReducedBlur = blur
                if let status = self.status, let data = try? JSONEncoder().encode(status) {
                    UserDefaults.standard.set(data, forKey: Self.cachedStatusKey)
                }
                self.infoBanner = "Performance settings saved. Restart the phone to apply all changes."
            }
        }
    }

    func applyChanges(respringAfter: Bool) {
        guard !savingPerformance, !isApplying else { return }
        let cfg = tweaks
        let a10 = isA10Hardware
        let needsFullBoot = a10 && needsBackboardRestart
        let needBB = !a10 && needsBackboardRestart
        isApplying = true
        errorMessage = nil
        infoBanner = nil
        DispatchQueue.global(qos: .userInitiated).async {
            do {
                let res = try HelperBridge.shared.applyTweaks(cfg)
                DispatchQueue.main.async {
                    self.isApplying = false
                    if res.ok {
                        self.savedTweaks = cfg
                        if respringAfter {
                            self.infoBanner = needsFullBoot
                                ? "Tweaks saved & SpringBoard restarted. Full boot may be needed for some display changes."
                                : "Tweaks applied, restarting SpringBoard..."
                            DispatchQueue.global(qos: .userInitiated).async {
                                HelperBridge.shared.respring(withBackboard: needBB)
                            }
                        } else {
                            self.infoBanner = "Tweaks saved."
                            self.refreshStatus()
                        }
                    } else {
                        self.errorMessage = res.error ?? "Failed to apply tweaks"
                    }
                }
            } catch {
                DispatchQueue.main.async {
                    self.isApplying = false
                    self.errorMessage = error.localizedDescription
                }
            }
        }
    }

    func resetAllAndRespring() {
        guard !savingPerformance, !isApplying else { return }
        isApplying = true
        errorMessage = nil
        infoBanner = nil
        DispatchQueue.global(qos: .userInitiated).async {
            let res = HelperBridge.shared.resetAll()
            DispatchQueue.main.async {
                self.isApplying = false
                if res.ok {
                    self.infoBanner = "Restored defaults, restarting SpringBoard..."
                    DispatchQueue.global(qos: .userInitiated).async {
                        HelperBridge.shared.respring(withBackboard: true)
                    }
                } else {
                    self.errorMessage = res.error ?? "Reset failed"
                }
            }
        }
    }

    func triggerRespring(withBackboard: Bool) {
        guard !isApplying else { return }
        isApplying = true
        DispatchQueue.global(qos: .userInitiated).async {
            HelperBridge.shared.respring(withBackboard: withBackboard)
            DispatchQueue.main.asyncAfter(deadline: .now() + 5.0) {
                self.isApplying = false
            }
        }
    }

    func loadReleases() {
        isLoadingReleases = true
        releasesError = nil
        NetworkService.shared.fetchReleases { result in
            DispatchQueue.main.async {
                self.isLoadingReleases = false
                switch result {
                case .success(let list):
                    self.releases = list
                    self.loadOtaManifestFromReleases(list)
                case .failure(let err):
                    self.releasesError = err.localizedDescription
                }
            }
        }
    }

    func performSelfUpdate(release: GitHubRelease, asset: GitHubAsset, auto: Bool = false) {
        guard !isUpdatingApp else { return }
        let cleanTag = release.tagName.trimmingCharacters(in: CharacterSet(charactersIn: "vV "))
        let manifestSha = (otaManifest?.yigitzra1nVersion == cleanTag) ? (otaManifest?.appZipSha256 ?? "") : ""
        let expectedSha = asset.sha256Hex ?? manifestSha
        guard expectedSha.count == 64 else {
            if !auto {
                releasesError = YGText.t("Uygulama paketi için SHA-256 doğrulama özeti bulunamadı.", "Missing SHA-256 checksum for app update archive.")
            }
            return
        }
        let stamp = assetStamp(release: release, asset: asset)
        isUpdatingApp = true
        releasesError = nil
        updateStatusText = auto
            ? YGText.t("yigitzra1n (\(release.tagName)) güncelleniyor...", "Updating yigitzra1n (\(release.tagName))...")
            : YGText.t("Güncelleme indiriliyor...", "Downloading update...")
        infoBanner = updateStatusText
        NetworkService.shared.downloadFile(from: asset.browserDownloadUrl) { result in
            switch result {
            case .failure(let err):
                DispatchQueue.main.async {
                    self.isUpdatingApp = false
                    self.updateStatusText = nil
                    if !auto {
                        self.infoBanner = nil
                        self.releasesError = err.localizedDescription
                    } else {
                        self.infoBanner = nil
                    }
                }
            case .success(let localUrl):
                DispatchQueue.main.async {
                    self.updateStatusText = YGText.t("Güncelleme kuruluyor...", "Installing update...")
                    self.infoBanner = self.updateStatusText
                }
                DispatchQueue.global(qos: .userInitiated).async {
                    UserDefaults.standard.set(stamp, forKey: Self.appliedAssetKey)
                    UserDefaults.standard.synchronize()
                    let res = HelperBridge.shared.selfUpdate(zipPath: localUrl.path, expectedSha: expectedSha, autoRelaunch: true)
                    try? FileManager.default.removeItem(at: localUrl)
                    DispatchQueue.main.async {
                        if res.ok {
                            self.isUpdatingApp = false
                            self.pendingRestartVersion = release.tagName
                            self.updateStatusText = YGText.t("Güncelleme \(release.tagName) kuruldu. Yeniden açılıyor...", "Update \(release.tagName) installed. Reopening...")
                            self.infoBanner = self.updateStatusText
                            DispatchQueue.main.asyncAfter(deadline: .now() + 0.2) {
                                exit(0)
                            }
                        } else {
                            UserDefaults.standard.removeObject(forKey: Self.appliedAssetKey)
                            self.isUpdatingApp = false
                            self.updateStatusText = nil
                            self.infoBanner = nil
                            if !auto {
                                self.releasesError = res.error ?? YGText.t("Güncelleme kurulamadı", "Failed to install update")
                            }
                        }
                    }
                }
            }
        }
    }

    func updateSenderName(_ name: String) {
        let clean = String(name.trimmingCharacters(in: .whitespacesAndNewlines).prefix(40))
        senderName = clean
        UserDefaults.standard.set(clean, forKey: Self.senderNameKey)
    }

    func dismissBroadcastNotification(_ n: BroadcastNotification) {
        var dismissed = Set(UserDefaults.standard.array(forKey: Self.dismissedBroadcastIdsKey) as? [Int] ?? [])
        dismissed.insert(n.id)
        let trimmed = Array(dismissed).sorted().suffix(100)
        UserDefaults.standard.set(Array(trimmed), forKey: Self.dismissedBroadcastIdsKey)
        if activeBroadcastNotification?.id == n.id {
            activeBroadcastNotification = broadcastNotifications.first { !dismissed.contains($0.id) }
        }
    }

    func checkBroadcastNotifications() {
        guard !isFetchingNotifications, let st = status, !st.deviceClientId.isEmpty else { return }
        isFetchingNotifications = true
        NetworkService.shared.fetchNotifications(
            clientId: st.deviceClientId,
            board: st.board,
            productType: st.productType,
            iosVersion: st.iosVersion
        ) { result in
            DispatchQueue.main.async {
                self.isFetchingNotifications = false
                guard case .success(let list) = result else { return }
                self.broadcastNotifications = list
                let dismissed = Set(UserDefaults.standard.array(forKey: Self.dismissedBroadcastIdsKey) as? [Int] ?? [])
                self.activeBroadcastNotification = list.first { !dismissed.contains($0.id) }
            }
        }
    }

    private func handleDevReplyNotifications(items: [ChatItem], unreadCount: Int, peekOnly: Bool) {
        if peekOnly {
            self.unreadMessagesCount = unreadCount
        } else {
            self.unreadMessagesCount = 0
            self.latestUnreadReply = nil
        }
        let devItems = items.filter { $0.isDev && $0.msgId > 0 && !$0.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
        guard let latest = devItems.last else { return }
        let key = "\(latest.uid):\(latest.ts)"
        let stored = UserDefaults.standard.string(forKey: Self.lastNotifiedDevKey) ?? ""
        if stored.isEmpty && unreadCount == 0 {
            UserDefaults.standard.set(key, forKey: Self.lastNotifiedDevKey)
            return
        }
        guard key != stored else { return }
        UserDefaults.standard.set(key, forKey: Self.lastNotifiedDevKey)
        if (unreadCount > 0 || !self.isOnMessagesTab) && !self.isOnMessagesTab {
            self.latestUnreadReply = latest
        }
    }

    func checkUnreadMessages() {
        guard let cid = status?.deviceClientId, !cid.isEmpty else { return }
        NetworkService.shared.fetchMessages(clientId: cid, peek: true) { result in
            DispatchQueue.main.async {
                if case .success(let (list, remoteName, unread)) = result {
                    if self.senderName.isEmpty && !remoteName.isEmpty {
                        self.updateSenderName(remoteName)
                    }
                    self.handleDevReplyNotifications(items: list, unreadCount: unread, peekOnly: true)
                }
            }
        }
    }

    func loadMessages(silent: Bool = false) {
        guard let cid = status?.deviceClientId, !cid.isEmpty else { return }
        if !silent {
            isLoadingMessages = true
            messagesError = nil
        }
        NetworkService.shared.fetchMessages(clientId: cid, peek: false) { result in
            DispatchQueue.main.async {
                if !silent {
                    self.isLoadingMessages = false
                }
                switch result {
                case .success(let (list, remoteName, unread)):
                    if self.chatItems.count != list.count || self.chatItems.last?.uid != list.last?.uid || self.chatItems.last?.text != list.last?.text {
                        self.chatItems = list
                    }
                    self.messagesError = nil
                    if self.senderName.isEmpty && !remoteName.isEmpty {
                        self.updateSenderName(remoteName)
                    }
                    self.handleDevReplyNotifications(items: list, unreadCount: unread, peekOnly: false)
                case .failure(let err):
                    if !silent {
                        self.messagesError = err.localizedDescription
                    }
                }
            }
        }
    }

    func openInstallGuide() {
        UIApplication.shared.open(NetworkService.shared.guideURL, options: [:], completionHandler: nil)
    }

    func openForumHome() {
        UIApplication.shared.open(forumHomeURL, options: [:], completionHandler: nil)
    }

    func loadForumStatus() {
        guard !isLoadingForumStatus else { return }
        guard let cid = status?.deviceClientId, !cid.isEmpty else {
            forumError = "Support ID is not available yet."
            return
        }
        isLoadingForumStatus = true
        forumError = nil
        NetworkService.shared.fetchForumPortalState(clientId: cid) { result in
            DispatchQueue.main.async {
                self.isLoadingForumStatus = false
                switch result {
                case .success(let st):
                    self.forumMode = st.mode
                    self.forumHomeURL = st.forumURL
                    self.forumError = nil
                case .failure(let err):
                    self.forumError = err.localizedDescription
                }
            }
        }
    }

    func createForumAccount(username: String, password1: String, password2: String, onDone: @escaping (Bool) -> Void) {
        guard !isCreatingForumAccount else {
            onDone(false)
            return
        }
        guard let cid = status?.deviceClientId, !cid.isEmpty else {
            forumError = "Support ID is not available yet."
            onDone(false)
            return
        }
        isCreatingForumAccount = true
        forumError = nil
        forumSuccess = nil
        NetworkService.shared.createForumAccount(clientId: cid, username: username, password1: password1, password2: password2) { result in
            DispatchQueue.main.async {
                self.isCreatingForumAccount = false
                switch result {
                case .success(let res):
                    self.forumMode = "login"
                    self.forumHomeURL = res.forumURL
                    self.forumSuccess = "Account \"\(res.username)\" created and linked to your yigitzra1n ID."
                    self.forumError = nil
                    onDone(true)
                case .failure(let err):
                    self.forumError = err.localizedDescription
                    if (err as NSError).code == 409 {
                        self.forumMode = "login"
                    }
                    onDone(false)
                }
            }
        }
    }

    func openInForum() {
        guard !isOpeningForum else { return }
        guard let cid = status?.deviceClientId, !cid.isEmpty else {
            forumError = "Support ID is not available yet."
            return
        }
        isOpeningForum = true
        forumError = nil
        NetworkService.shared.requestForumClaimLink(clientId: cid) { result in
            DispatchQueue.main.async {
                self.isOpeningForum = false
                switch result {
                case .success(let res):
                    self.forumError = nil
                    UIApplication.shared.open(res.url, options: [:], completionHandler: nil)
                case .failure(let err):
                    self.forumError = err.localizedDescription
                }
            }
        }
    }

    func sendPhotoAttachment(rawData: Data, note: String = "", onDone: @escaping (Bool) -> Void) {
        guard !isSendingAttachment else {
            onDone(false)
            return
        }
        guard let image = UIImage(data: rawData),
              let jpegData = image.jpegData(compressionQuality: 0.82),
              !jpegData.isEmpty else {
            messagesError = "Could not process selected photo."
            onDone(false)
            return
        }
        if jpegData.count > 5 * 1024 * 1024 {
            messagesError = "Photo exceeds 5 MB limit."
            onDone(false)
            return
        }
        let fmt = DateFormatter()
        fmt.dateFormat = "yyyyMMdd-HHmmss"
        let fname = "photo-\(fmt.string(from: Date())).jpg"
        uploadAttachmentData(data: jpegData, fileName: fname, contentType: "image/jpeg", note: note, onDone: onDone)
    }

    func sendYigitzra1nLog(note: String = "", onDone: @escaping (Bool) -> Void) {
        guard !isSendingAttachment else {
            onDone(false)
            return
        }
        let curStatus = status
        let curTweaks = tweaks
        DispatchQueue.global(qos: .userInitiated).async {
            var lines: [String] = []
            lines.append("yigitzra1n iOS Diagnostic Log")
            lines.append("App Version: \(YIGITZRA1N_APP_VERSION)")
            lines.append("Timestamp: \(ISO8601DateFormatter().string(from: Date()))")
            if let st = curStatus {
                lines.append("Board: \(st.board)")
                lines.append("iOS: \(st.iosVersion)")
                lines.append("Client ID: \(st.deviceClientId)")
                lines.append("Root OK: \(st.rootOk)")
                if let patches = st.installedPatches, !patches.isEmpty {
                    let pstr = patches.sorted { $0.key < $1.key }.map { "\($0.key)=\($0.value)" }.joined(separator: ", ")
                    lines.append("Installed OTA Patches: \(pstr)")
                }
            }
            if let enc = try? JSONEncoder().encode(curTweaks), let tstr = String(data: enc, encoding: .utf8) {
                lines.append("Tweaks: \(tstr)")
            }
            for logPath in ["/var/mobile/Library/Logs/yigitzra1n_sb.log", "/tmp/yigitzra1n_sb_tweak.log", "/var/log/yigitzra1n.log"] {
                if let content = try? String(contentsOfFile: logPath, encoding: .utf8), !content.isEmpty {
                    let tail = String(content.suffix(48_000))
                    lines.append("\n--- \(logPath) ---")
                    lines.append(tail)
                }
            }
            let bodyText = lines.joined(separator: "\n") + "\n"
            let rawData = Data(bodyText.utf8)
            let fmt = DateFormatter()
            fmt.dateFormat = "yyyyMMdd-HHmmss"
            let fname = "yigitzra1n-ios-log-\(fmt.string(from: Date())).log"
            let cleanNote = note.trimmingCharacters(in: .whitespacesAndNewlines)
            let finalNote = cleanNote.isEmpty ? "yigitzra1n iOS diagnostic log" : cleanNote
            DispatchQueue.main.async {
                self.uploadAttachmentData(
                    data: rawData,
                    fileName: fname,
                    contentType: "text/plain; charset=utf-8",
                    note: finalNote,
                    onDone: onDone
                )
            }
        }
    }

    private func uploadAttachmentData(data: Data, fileName: String, contentType: String, note: String, onDone: @escaping (Bool) -> Void) {
        isSendingAttachment = true
        messagesError = nil
        let nameToSend = senderName
        let dispatchUpload: (DeviceStatus) -> Void = { st in
            NetworkService.shared.sendAttachment(
                clientId: st.deviceClientId,
                fileName: fileName,
                data: data,
                contentType: contentType,
                iosVersion: st.iosVersion,
                board: st.board,
                senderName: nameToSend,
                note: note
            ) { result in
                DispatchQueue.main.async {
                    self.isSendingAttachment = false
                    switch result {
                    case .success:
                        self.loadMessages(silent: false)
                        onDone(true)
                    case .failure(let err):
                        self.messagesError = err.localizedDescription
                        onDone(false)
                    }
                }
            }
        }
        if let st = status, !st.deviceClientId.isEmpty {
            dispatchUpload(st)
            return
        }
        DispatchQueue.global(qos: .userInitiated).async {
            do {
                let st = try HelperBridge.shared.fetchStatus()
                DispatchQueue.main.async {
                    self.status = st
                    self.tweaks = st.tweaks
                    self.savedTweaks = st.tweaks
                    dispatchUpload(st)
                }
            } catch {
                DispatchQueue.main.async {
                    self.isSendingAttachment = false
                    self.messagesError = "Could not read device ID: \(error.localizedDescription)"
                    onDone(false)
                }
            }
        }
    }

    func sendMessage(text: String, onDone: @escaping (Bool) -> Void) {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard trimmed.count >= 2 else {
            messagesError = "Message must be at least 2 characters."
            onDone(false)
            return
        }
        isSendingMessage = true
        messagesError = nil
        let nameToSend = senderName
        let dispatchSend: (DeviceStatus) -> Void = { st in
            NetworkService.shared.sendMessage(
                clientId: st.deviceClientId,
                text: trimmed,
                iosVersion: st.iosVersion,
                board: st.board,
                senderName: nameToSend
            ) { result in
                DispatchQueue.main.async {
                    self.isSendingMessage = false
                    switch result {
                    case .success:
                        self.loadMessages()
                        onDone(true)
                    case .failure(let err):
                        self.messagesError = err.localizedDescription
                        onDone(false)
                    }
                }
            }
        }
        if let st = status, !st.deviceClientId.isEmpty {
            dispatchSend(st)
            return
        }
        DispatchQueue.global(qos: .userInitiated).async {
            do {
                let st = try HelperBridge.shared.fetchStatus()
                DispatchQueue.main.async {
                    self.status = st
                    self.tweaks = st.tweaks
                    self.savedTweaks = st.tweaks
                    dispatchSend(st)
                }
            } catch {
                DispatchQueue.main.async {
                    self.isSendingMessage = false
                    self.messagesError = "Could not read device ID: \(error.localizedDescription)"
                    onDone(false)
                }
            }
        }
    }

    func loadCrashLogs() {
        guard !isLoadingCrashLogs else { return }
        isLoadingCrashLogs = true
        crashLogsError = nil
        DispatchQueue.global(qos: .userInitiated).async {
            do {
                let logs = try HelperBridge.shared.fetchCrashLogs()
                DispatchQueue.main.async {
                    self.crashLogs = logs
                    self.isLoadingCrashLogs = false
                }
            } catch {
                DispatchQueue.main.async {
                    self.crashLogsError = error.localizedDescription
                    self.isLoadingCrashLogs = false
                }
            }
        }
    }

    func sendCrashLog(_ entry: CrashLogEntry) {
        guard sendingCrashPath == nil else { return }
        sendingCrashPath = entry.path
        crashLogsError = nil
        let nameToSend = senderName
        let curStatus = status
        DispatchQueue.global(qos: .userInitiated).async {
            do {
                let st: DeviceStatus
                if let existing = curStatus, !existing.deviceClientId.isEmpty {
                    st = existing
                } else {
                    st = try HelperBridge.shared.fetchStatus()
                }
                let raw = try HelperBridge.shared.readCrashLog(path: entry.path)
                NetworkService.shared.sendCrashLog(
                    clientId: st.deviceClientId,
                    fileName: entry.name,
                    data: raw,
                    iosVersion: st.iosVersion,
                    board: st.board,
                    senderName: nameToSend
                ) { result in
                    DispatchQueue.main.async {
                        self.sendingCrashPath = nil
                        switch result {
                        case .success:
                            self.sentCrashPaths.insert(entry.path)
                            self.loadMessages(silent: false)
                        case .failure(let err):
                            self.crashLogsError = err.localizedDescription
                        }
                    }
                }
            } catch {
                DispatchQueue.main.async {
                    self.sendingCrashPath = nil
                    self.crashLogsError = error.localizedDescription
                }
            }
        }
    }

    func installedPatchVersion(for id: String) -> String {
        status?.installedPatches?[id] ?? ""
    }

    func isPatchOutdated(id: String, remoteVersion: String) -> Bool {
        let cur = installedPatchVersion(for: id)
        if cur.isEmpty { return true }
        return compareVersions(remoteVersion, cur) > 0
    }

    var hasPendingAppUpdate: Bool {
        if pendingRestartVersion != nil { return true }
        for rel in releases {
            if let asset = rel.assets.first(where: { $0.name == "yigitzra1n-app.zip" }) {
                return isUpdateAvailable(release: rel, asset: asset)
            }
        }
        return false
    }

    var pendingOtaPatches: [OtaPatchItem] {
        // Never show OTA patch banners while device status is still loading or unavailable.
        guard status != nil, !isLoading, let m = otaManifest else { return [] }
        return m.patches.filter { isPatchOutdated(id: $0.id, remoteVersion: $0.version) }
    }

    func loadOtaManifestFromReleases(_ list: [GitHubRelease]) {
        let wantManifest: String
        let wantZip: String
        if isIos26 {
            wantManifest = "yigitzra1n-ota-manifest-d111-ios26.json"
            wantZip = "yigitzra1n-ota-patches-d111-ios26.zip"
        } else if isA10Ios18 {
            wantManifest = "yigitzra1n-ota-manifest-d111.json"
            wantZip = "yigitzra1n-ota-patches-d111.zip"
        } else {
            wantManifest = "yigitzra1n-ota-manifest.json"
            wantZip = "yigitzra1n-ota-patches.zip"
        }
        var foundManifest: GitHubAsset?
        var foundZip: GitHubAsset?
        for rel in list {
            if let ma = rel.assets.first(where: { $0.name == wantManifest }),
               let za = rel.assets.first(where: { $0.name == wantZip }) {
                foundManifest = ma
                foundZip = za
                break
            }
        }
        otaZipAsset = foundZip
        guard let ma = foundManifest else {
            otaManifest = nil
            return
        }
        isLoadingOta = true
        otaError = nil
        NetworkService.shared.fetchOtaManifest(from: ma.browserDownloadUrl) { result in
            DispatchQueue.main.async {
                self.isLoadingOta = false
                switch result {
                case .success(let manifest):
                    self.otaManifest = manifest
                case .failure(let err):
                    self.otaError = err.localizedDescription
                }
            }
        }
    }

    func removeJailbreak() {
        guard !isApplying && !isRunningJbAction else { return }
        isRunningJbAction = true
        errorMessage = nil
        infoBanner = nil
        DispatchQueue.global(qos: .userInitiated).async {
            let res = HelperBridge.shared.removeJailbreak()
            DispatchQueue.main.async {
                self.isRunningJbAction = false
                if res.ok {
                    self.needsUserspaceReboot = true
                    self.infoBanner = self.isA10Hardware
                        ? YGText.t("Jailbreak gizlendi. ElleKit'i kapatmak için bilgisayardan Tethered Boot çalıştır.", "Jailbreak removed. Run Tethered Boot from your computer to finish unloading ElleKit (do not use Userspace Reboot on A10).")
                        : YGText.t("Jailbreak gizlendi. ElleKit'i kapatmak için aşağıdan Userspace Reboot çalıştır.", "Jailbreak removed. Tap Reboot Userspace below to finish unloading ElleKit.")
                    self.refreshStatus()
                } else {
                    self.errorMessage = res.error ?? YGText.t("Jailbreak kaldırılamadı", "Failed to remove jailbreak")
                }
            }
        }
    }

    func restoreJailbreak() {
        guard !isApplying && !isRunningJbAction else { return }
        isRunningJbAction = true
        errorMessage = nil
        infoBanner = nil
        DispatchQueue.global(qos: .userInitiated).async {
            let res = HelperBridge.shared.restoreJailbreak()
            DispatchQueue.main.async {
                self.isRunningJbAction = false
                if res.ok {
                    self.needsUserspaceReboot = true
                    self.infoBanner = self.isA10Hardware
                        ? YGText.t("Jailbreak geri yüklendi. ElleKit ve SSH için bilgisayardan Tethered Boot çalıştır.", "Jailbreak restored. Run Tethered Boot from your computer to re-enable ElleKit and SSH (do not use Userspace Reboot on A10).")
                        : YGText.t("Jailbreak geri yüklendi. ElleKit ve SSH için aşağıdan Userspace Reboot çalıştır.", "Jailbreak restored. Tap Reboot Userspace below to re-enable ElleKit and SSH.")
                    self.refreshStatus()
                } else {
                    self.errorMessage = res.error ?? YGText.t("Jailbreak geri yüklenemedi", "Failed to restore jailbreak")
                }
            }
        }
    }

    func triggerUserspaceReboot() {
        guard !isApplying && !isRunningJbAction else { return }
        if isA10Hardware {
            errorMessage = YGText.t("BCM4355 Wi-Fi çekirdek sıfırlaması gerektirdiği için iPhone 7/7 Plus'ta Userspace Reboot kapalı. Bilgisayardan Tethered Boot çalıştır.", "Userspace reboot is disabled on iPhone 7/7 Plus because BCM4355 Wi-Fi cannot restart without a kernel reset. Run Tethered Boot from your computer instead.")
            return
        }
        isRunningJbAction = true
        errorMessage = nil
        infoBanner = YGText.t("Userspace yeniden başlatılıyor...", "Restarting userspace...")
        DispatchQueue.global(qos: .userInitiated).async {
            let res = HelperBridge.shared.userspaceReboot()
            if !res.ok {
                DispatchQueue.main.async {
                    self.isRunningJbAction = false
                    self.infoBanner = nil
                    self.errorMessage = res.error ?? YGText.t("Userspace reboot başarısız", "Userspace reboot failed")
                }
            }
        }
    }

    func localizedPatchTitle(for id: String) -> String {
        if let found = otaManifest?.patches.first(where: { $0.id == id }) {
            return found.localizedTitle
        }
        return OtaPatchCatalog.fallbackTitle(for: id)
    }

    func applyOtaPatch(patchId: String = "all") {
        if hasPendingAppUpdate {
            otaError = pendingRestartVersion != nil
                ? YGText.t("OTA yamalarını uygulamadan önce yukarıdan yigitzra1n uygulamasını yeniden başlat.", "Restart yigitzra1n.app to finish the app update before applying OTA patches.")
                : YGText.t("Son OTA yamaları için önce yigitzra1n uygulamasını güncelleyip yeniden başlat.", "Update & restart yigitzra1n.app first before applying the latest OTA patches.")
            return
        }
        guard !isApplyingOta, let zipAsset = otaZipAsset else { return }
        let expectedSha = otaManifest?.archiveSha256 ?? ""
        isApplyingOta = true
        otaError = nil
        otaWarnings = []
        otaStatusText = YGText.t("OTA yamaları indiriliyor...", "Downloading OTA patches...")
        NetworkService.shared.downloadFile(from: zipAsset.browserDownloadUrl) { result in
            switch result {
            case .failure(let err):
                DispatchQueue.main.async {
                    self.isApplyingOta = false
                    self.otaStatusText = nil
                    self.otaError = err.localizedDescription
                    if let st = self.status {
                        NetworkService.shared.sendTelemetryEvent(
                            clientId: st.deviceClientId,
                            event: "install_fail",
                            command: "ota",
                            step: "OTA_DOWNLOAD",
                            reason: patchId,
                            errorMsg: err.localizedDescription,
                            exitCode: 1,
                            iosVersion: st.iosVersion,
                            board: st.board
                        )
                    }
                }
            case .success(let localUrl):
                DispatchQueue.main.async {
                    if patchId == "force-all" {
                        self.otaStatusText = YGText.t("Tüm OTA yamaları yeniden uygulanıyor...", "Force re-applying all OTA patches...")
                    } else if patchId == "all" {
                        self.otaStatusText = YGText.t("OTA yamaları uygulanıyor...", "Applying OTA patches...")
                    } else {
                        let label = self.localizedPatchTitle(for: patchId)
                        self.otaStatusText = YGText.t("\(label) uygulanıyor...", "Applying \(label)...")
                    }
                }
                DispatchQueue.global(qos: .userInitiated).async {
                    let res = HelperBridge.shared.applyOtaPatch(zipPath: localUrl.path, expectedSha: expectedSha, patchId: patchId)
                    try? FileManager.default.removeItem(at: localUrl)
                    DispatchQueue.main.async {
                        self.isApplyingOta = false
                        if let updatedMap = res.installedPatches, var curSt = self.status {
                            curSt.installedPatches = updatedMap
                            self.status = curSt
                        }
                        if res.ok {
                            let appliedList = res.applied ?? []
                            if res.needsRespring == true {
                                self.otaNeedsRespring = true
                            }
                            if res.needsReboot == true {
                                self.otaNeedsReboot = true
                            }
                            self.otaWarnings = res.warnings ?? []
                            if appliedList.isEmpty {
                                self.otaStatusText = YGText.t("Tüm OTA yamaları zaten güncel.", "All OTA patches are already up to date.")
                            } else {
                                let names = appliedList.map { self.localizedPatchTitle(for: $0) }
                                self.otaStatusText = YGText.t(
                                    "\(appliedList.count) yama uygulandı: \(names.joined(separator: ", "))",
                                    "Applied \(appliedList.count) patch(es): \(names.joined(separator: ", "))"
                                )
                            }
                            if let st = self.status {
                                NetworkService.shared.sendTelemetryEvent(
                                    clientId: st.deviceClientId,
                                    event: "install_success",
                                    command: "ota",
                                    step: "OTA_APPLY",
                                    reason: patchId,
                                    iosVersion: st.iosVersion,
                                    board: st.board,
                                    meta: appliedList.isEmpty ? "up_to_date=1" : "applied=\(appliedList.joined(separator: ","))"
                                )
                            }
                            self.refreshStatus()
                        } else {
                            self.otaStatusText = nil
                            let errStr = res.error ?? YGText.t("OTA yaması uygulanamadı", "Failed to apply OTA patch")
                            self.otaError = errStr
                            if let st = self.status {
                                NetworkService.shared.sendTelemetryEvent(
                                    clientId: st.deviceClientId,
                                    event: "install_fail",
                                    command: "ota",
                                    step: "OTA_APPLY",
                                    reason: patchId,
                                    errorMsg: errStr,
                                    exitCode: 1,
                                    iosVersion: st.iosVersion,
                                    board: st.board
                                )
                            }
                        }
                    }
                }
            }
        }
    }
}

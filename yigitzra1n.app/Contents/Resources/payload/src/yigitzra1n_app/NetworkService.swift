import Foundation
import Security

enum ForumTokenStore {
    private static let service = "com.yigitzra1n.forum_device_token"
    private static let cacheLock = NSLock()
    private static var memCache: [String: String] = [:]
    private static let helperQueue = DispatchQueue(label: "com.yigitzra1n.forum_token_helper", qos: .utility)

    private static var fallbackFileURL: URL? {
        guard let dir = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first else {
            return nil
        }
        return dir.appendingPathComponent("yigitzra1n", isDirectory: true)
            .appendingPathComponent("forum_device_tokens.json")
    }

    private static func writeFallbackFile(clientId: String, token: String) {
        guard let url = fallbackFileURL else { return }
        let dir = url.deletingLastPathComponent()
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        var dict: [String: String] = [:]
        if let oldData = try? Data(contentsOf: url),
           let oldObj = try? JSONSerialization.jsonObject(with: oldData) as? [String: String] {
            dict = oldObj
        }
        if dict[clientId] == token { return }
        dict[clientId] = token
        if let out = try? JSONSerialization.data(withJSONObject: dict, options: [.sortedKeys]) {
            try? out.write(to: url, options: [.atomic])
            try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
        }
    }

    private static func readFallbackFile(clientId: String) -> String? {
        guard let url = fallbackFileURL,
              let data = try? Data(contentsOf: url),
              let dict = try? JSONSerialization.jsonObject(with: data) as? [String: String],
              let tok = dict[clientId]?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased(),
              isValidHex64(tok) else {
            return nil
        }
        return tok
    }

    private static func readKeychain(clientId: String) -> String? {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: clientId,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne,
        ]
        var item: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &item)
        if status == errSecSuccess, let data = item as? Data,
           let tok = String(data: data, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased(),
           isValidHex64(tok) {
            return tok
        }
        return nil
    }

    static func syncWithHelper(clientId: String, helperToken: String?) {
        let cid = clientId.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !cid.isEmpty else { return }
        let hTok = (helperToken ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if isValidHex64(hTok) {
            cacheLock.lock()
            memCache[cid] = hTok
            cacheLock.unlock()
            writeFallbackFile(clientId: cid, token: hTok)
            return
        }
        if let local = readFallbackFile(clientId: cid) ?? readKeychain(clientId: cid) {
            cacheLock.lock()
            memCache[cid] = local
            cacheLock.unlock()
            writeFallbackFile(clientId: cid, token: local)
            helperQueue.async {
                HelperBridge.shared.saveForumToken(clientId: cid, token: local)
            }
        }
    }

    static func load(clientId: String) -> String? {
        let cid = clientId.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !cid.isEmpty else { return nil }
        cacheLock.lock()
        let cached = memCache[cid]
        cacheLock.unlock()
        if let tok = cached, isValidHex64(tok) {
            return tok
        }
        if let tok = readFallbackFile(clientId: cid) {
            cacheLock.lock()
            memCache[cid] = tok
            cacheLock.unlock()
            return tok
        }
        if let tok = readKeychain(clientId: cid) {
            cacheLock.lock()
            memCache[cid] = tok
            cacheLock.unlock()
            writeFallbackFile(clientId: cid, token: tok)
            helperQueue.async {
                HelperBridge.shared.saveForumToken(clientId: cid, token: tok)
            }
            return tok
        }
        if let hTok = HelperBridge.shared.getForumToken(clientId: cid), isValidHex64(hTok) {
            cacheLock.lock()
            memCache[cid] = hTok
            cacheLock.unlock()
            writeFallbackFile(clientId: cid, token: hTok)
            return hTok
        }
        return nil
    }

    static func save(clientId: String, token: String) {
        let cid = clientId.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let tok = token.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !cid.isEmpty, isValidHex64(tok), let data = tok.data(using: .utf8) else { return }
        cacheLock.lock()
        memCache[cid] = tok
        cacheLock.unlock()
        let baseQuery: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: cid,
        ]
        let attrs: [String: Any] = [
            kSecValueData as String: data,
            kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
        ]
        let upd = SecItemUpdate(baseQuery as CFDictionary, attrs as CFDictionary)
        if upd == errSecItemNotFound {
            var addQuery = baseQuery
            addQuery[kSecValueData as String] = data
            addQuery[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
            _ = SecItemAdd(addQuery as CFDictionary, nil)
        }
        writeFallbackFile(clientId: cid, token: tok)
        helperQueue.async {
            HelperBridge.shared.saveForumToken(clientId: cid, token: tok)
        }
    }

    static func delete(clientId: String) {
        let cid = clientId.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !cid.isEmpty else { return }
        cacheLock.lock()
        memCache.removeValue(forKey: cid)
        cacheLock.unlock()
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: cid,
        ]
        SecItemDelete(query as CFDictionary)
        if let url = fallbackFileURL,
           let oldData = try? Data(contentsOf: url),
           var dict = try? JSONSerialization.jsonObject(with: oldData) as? [String: String],
           dict.removeValue(forKey: cid) != nil,
           let out = try? JSONSerialization.data(withJSONObject: dict, options: [.sortedKeys]) {
            try? out.write(to: url, options: [.atomic])
            try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
        }
        helperQueue.async {
            HelperBridge.shared.deleteForumToken(clientId: cid)
        }
    }

    static func isValidHex64(_ s: String) -> Bool {
        guard s.count == 64 else { return false }
        for b in s.utf8 {
            let ok = (b >= 48 && b <= 57) || (b >= 97 && b <= 102)
            if !ok { return false }
        }
        return true
    }
}

struct ForumClaimLinkResult {
    let url: URL
    let registered: Bool
    let expiresIn: Int
}

struct ForumPortalState {
    let mode: String
    let url: URL
    let forumURL: URL
}

struct ForumAccountCreated {
    let username: String
    let url: URL
    let forumURL: URL
}

final class NetworkService {
    static let shared = NetworkService()

    private let releasesURL = URL(string: "https://api.github.com/repos/yigitocak0-sys/yigitzra1n/releases?per_page=10")!
    private let eventURL = URL(string: "https://telemetry.yigitz.com/v1/event")!
    private let messageURL = URL(string: "https://telemetry.yigitz.com/v1/message")!
    private let messagesURL = URL(string: "https://telemetry.yigitz.com/v1/messages")!
    private let messageFileURL = URL(string: "https://telemetry.yigitz.com/v1/message_file")!
    private let notificationsURL = URL(string: "https://telemetry.yigitz.com/v1/notifications")!
    private let claimLinkURL = URL(string: "https://telemetry.yigitz.com/v1/claim_link")!
    private let forumTopicsURL = URL(string: "https://yigitzra1n.com/api/forum/topics/")!
    let guideURL = URL(string: "https://yigitzra1n.com/guide.html")!
    let defaultForumURL = URL(string: "https://yigitzra1n.com/forum/")!

    func fetchReleases(completion: @escaping (Result<[GitHubRelease], Error>) -> Void) {
        var req = URLRequest(url: releasesURL)
        req.cachePolicy = .reloadIgnoringLocalCacheData
        req.timeoutInterval = 12
        req.setValue("yigitzra1n-ios-app/\(YIGITZRA1N_APP_VERSION)", forHTTPHeaderField: "User-Agent")
        req.setValue("application/vnd.github+json", forHTTPHeaderField: "Accept")

        URLSession.shared.dataTask(with: req) { data, resp, err in
            if let err = err {
                completion(.failure(err))
                return
            }
            let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
            if code != 200 {
                let msg: String
                if code == 403 {
                    msg = YGText.t("GitHub hız sınırına takıldın (HTTP 403). Birkaç dakika sonra tekrar dene.", "GitHub rate limit reached (HTTP 403). Try again in a few minutes.")
                } else {
                    msg = YGText.t("Sürüm listesi alınamadı (HTTP \(code)).", "Failed to fetch releases (HTTP \(code)).")
                }
                completion(.failure(NSError(domain: "net", code: code, userInfo: [NSLocalizedDescriptionKey: msg])))
                return
            }
            guard let data = data else {
                completion(.failure(NSError(domain: "net", code: -1, userInfo: [NSLocalizedDescriptionKey: "Empty response"])))
                return
            }
            do {
                let list = try JSONDecoder().decode([GitHubRelease].self, from: data)
                completion(.success(list))
            } catch {
                completion(.failure(error))
            }
        }.resume()
    }

    func downloadFile(from urlString: String, completion: @escaping (Result<URL, Error>) -> Void) {
        guard let url = URL(string: urlString) else {
            completion(.failure(NSError(domain: "net", code: -2, userInfo: [NSLocalizedDescriptionKey: "Invalid download URL"])))
            return
        }
        var req = URLRequest(url: url)
        req.cachePolicy = .reloadIgnoringLocalCacheData
        req.timeoutInterval = 60
        req.setValue("yigitzra1n-ios-app/\(YIGITZRA1N_APP_VERSION)", forHTTPHeaderField: "User-Agent")

        URLSession.shared.downloadTask(with: req) { tmpUrl, resp, err in
            if let err = err {
                completion(.failure(err))
                return
            }
            let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
            guard (200...299).contains(code) else {
                completion(.failure(NSError(domain: "net", code: code, userInfo: [NSLocalizedDescriptionKey: YGText.t("İndirme başarısız (HTTP \(code)).", "Download failed (HTTP \(code)).")])))
                return
            }
            guard let tmpUrl = tmpUrl else {
                completion(.failure(NSError(domain: "net", code: -3, userInfo: [NSLocalizedDescriptionKey: "Download incomplete"])))
                return
            }
            let dst = URL(fileURLWithPath: "/tmp/yg_app_update_\(UUID().uuidString).zip")
            do {
                try FileManager.default.moveItem(at: tmpUrl, to: dst)
                completion(.success(dst))
            } catch {
                completion(.failure(error))
            }
        }.resume()
    }

    func fetchMessages(clientId: String, peek: Bool = false, completion: @escaping (Result<([ChatItem], String, Int), Error>) -> Void) {
        var req = URLRequest(url: messagesURL)
        req.httpMethod = "POST"
        req.timeoutInterval = 12
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        var body: [String: Any] = ["client_id": clientId, "limit": 80]
        if peek {
            body["peek"] = true
        }
        req.httpBody = try? JSONSerialization.data(withJSONObject: body)

        URLSession.shared.dataTask(with: req) { data, resp, err in
            if let err = err {
                completion(.failure(err))
                return
            }
            let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
            guard code == 200, let data = data else {
                completion(.failure(NSError(domain: "net", code: code, userInfo: [NSLocalizedDescriptionKey: "Server error (HTTP \(code))"])))
                return
            }
            do {
                let parsed = try JSONDecoder().decode(TelemetryMessagesResponse.self, from: data)
                let dname = (parsed.displayName ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                let unread = parsed.unreadCount ?? 0
                if let items = parsed.items {
                    completion(.success((items, dname, unread)))
                    return
                }
                var fallback: [ChatItem] = []
                for m in (parsed.messages ?? []) {
                    if let b = m.body?.trimmingCharacters(in: .whitespacesAndNewlines), !b.isEmpty {
                        fallback.append(ChatItem(uid: "u-\(m.id)", msgId: m.id, sender: "user", text: b, ts: m.ts, readTs: 0, context: m.context, senderName: m.senderName))
                    }
                    if let r = m.reply?.trimmingCharacters(in: .whitespacesAndNewlines), !r.isEmpty {
                        let rts = (m.replyTs ?? 0) > 0 ? (m.replyTs ?? m.ts) : m.ts
                        fallback.append(ChatItem(uid: "d-\(m.id)", msgId: m.id, sender: "dev", text: r, ts: rts, readTs: m.replyReadTs, context: "dev_chat", senderName: "Yigit"))
                    }
                }
                fallback.sort { a, b in
                    if a.ts != b.ts { return a.ts < b.ts }
                    if a.msgId != b.msgId { return a.msgId < b.msgId }
                    return !a.isDev && b.isDev
                }
                completion(.success((fallback, dname, unread)))
            } catch {
                completion(.failure(error))
            }
        }.resume()
    }

    func sendMessage(clientId: String, text: String, iosVersion: String, board: String, senderName: String = "", completion: @escaping (Result<Void, Error>) -> Void) {
        var req = URLRequest(url: messageURL)
        req.httpMethod = "POST"
        req.timeoutInterval = 12
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        var payload: [String: Any] = [
            "client_id": clientId,
            "message": String(text.prefix(1500)),
            "context": "ios_app",
            "host_arch": board,
            "host_os": "iOS \(iosVersion)",
            "tool_version": "app-\(YIGITZRA1N_APP_VERSION)"
        ]
        let cleanName = senderName.trimmingCharacters(in: .whitespacesAndNewlines)
        if !cleanName.isEmpty {
            payload["sender_name"] = String(cleanName.prefix(40))
        }
        req.httpBody = try? JSONSerialization.data(withJSONObject: payload)

        URLSession.shared.dataTask(with: req) { data, resp, err in
            if let err = err {
                completion(.failure(err))
                return
            }
            let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
            if code == 200 || code == 201 {
                completion(.success(()))
            } else if code == 429 {
                completion(.failure(NSError(domain: "net", code: 429, userInfo: [NSLocalizedDescriptionKey: "Too many messages sent. Please wait a moment."])))
            } else if code == 409 {
                completion(.failure(NSError(domain: "net", code: 409, userInfo: [NSLocalizedDescriptionKey: "You just sent the same message."])))
            } else {
                let detail = data.flatMap { String(data: $0, encoding: .utf8) } ?? "HTTP \(code)"
                completion(.failure(NSError(domain: "net", code: code, userInfo: [NSLocalizedDescriptionKey: "Failed to send: \(detail)"])))
            }
        }.resume()
    }

    func sendAttachment(clientId: String, fileName: String, data: Data, contentType: String = "application/octet-stream", iosVersion: String, board: String, senderName: String = "", note: String = "", completion: @escaping (Result<Void, Error>) -> Void) {
        var req = URLRequest(url: messageFileURL)
        req.httpMethod = "POST"
        req.timeoutInterval = 25
        req.setValue(contentType, forHTTPHeaderField: "Content-Type")
        req.setValue("yigitzra1n-ios-app/\(YIGITZRA1N_APP_VERSION)", forHTTPHeaderField: "User-Agent")
        req.setValue(clientId, forHTTPHeaderField: "X-Client-Id")
        req.setValue(fileName.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? fileName, forHTTPHeaderField: "X-Filename")
        req.setValue(board, forHTTPHeaderField: "X-Host-Arch")
        req.setValue("iOS \(iosVersion)", forHTTPHeaderField: "X-Host-OS")
        req.setValue("app-\(YIGITZRA1N_APP_VERSION)", forHTTPHeaderField: "X-Tool-Version")
        let cleanName = senderName.trimmingCharacters(in: .whitespacesAndNewlines)
        if !cleanName.isEmpty {
            let enc = String(cleanName.prefix(40)).addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? ""
            req.setValue(enc, forHTTPHeaderField: "X-Sender-Name")
        }
        let cleanNote = note.trimmingCharacters(in: .whitespacesAndNewlines)
        if !cleanNote.isEmpty {
            let enc = String(cleanNote.prefix(300)).addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? ""
            req.setValue(enc, forHTTPHeaderField: "X-Message")
        }
        req.httpBody = data

        URLSession.shared.dataTask(with: req) { respData, resp, err in
            if let err = err {
                completion(.failure(err))
                return
            }
            let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
            if code == 200 || code == 201 {
                completion(.success(()))
            } else if code == 429 {
                completion(.failure(NSError(domain: "net", code: 429, userInfo: [NSLocalizedDescriptionKey: "Too many files uploaded. Please wait a minute."])))
            } else {
                let detail = respData.flatMap { String(data: $0, encoding: .utf8) } ?? "HTTP \(code)"
                completion(.failure(NSError(domain: "net", code: code, userInfo: [NSLocalizedDescriptionKey: "Upload failed: \(detail)"])))
            }
        }.resume()
    }

    func sendCrashLog(clientId: String, fileName: String, data: Data, iosVersion: String, board: String, senderName: String = "", note: String = "", completion: @escaping (Result<Void, Error>) -> Void) {
        sendAttachment(
            clientId: clientId,
            fileName: fileName,
            data: data,
            contentType: "application/octet-stream",
            iosVersion: iosVersion,
            board: board,
            senderName: senderName,
            note: note,
            completion: completion
        )
    }

    func sendTelemetryEvent(
        clientId: String,
        event: String,
        command: String,
        step: String,
        reason: String = "",
        errorMsg: String = "",
        exitCode: Int = 0,
        iosVersion: String = "",
        board: String = "",
        meta: String = ""
    ) {
        guard !clientId.isEmpty else { return }
        var req = URLRequest(url: eventURL)
        req.httpMethod = "POST"
        req.timeoutInterval = 3
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.setValue("yigitzra1n-ios-app/\(YIGITZRA1N_APP_VERSION)", forHTTPHeaderField: "User-Agent")
        let payload: [String: Any] = [
            "client_id": clientId,
            "event": String(event.prefix(32)),
            "command": String(command.prefix(24)),
            "step": String(step.prefix(48)),
            "source_file": "yigitzra1n.app",
            "line": 0,
            "exit_code": exitCode,
            "reason": String(reason.prefix(64)),
            "error_msg": String(errorMsg.prefix(1200)),
            "host_arch": String(board.prefix(24)),
            "host_os": iosVersion.isEmpty ? "iOS" : String("iOS \(iosVersion)".prefix(48)),
            "tool_version": "app-\(YIGITZRA1N_APP_VERSION)",
            "meta": String(meta.prefix(240))
        ]
        req.httpBody = try? JSONSerialization.data(withJSONObject: payload)
        URLSession.shared.dataTask(with: req) { _, _, _ in }.resume()
    }

    func fetchNotifications(
        clientId: String,
        board: String,
        productType: String,
        iosVersion: String,
        completion: @escaping (Result<[BroadcastNotification], Error>) -> Void
    ) {
        var req = URLRequest(url: notificationsURL)
        req.httpMethod = "POST"
        req.timeoutInterval = 10
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.setValue("yigitzra1n-ios-app/\(YIGITZRA1N_APP_VERSION)", forHTTPHeaderField: "User-Agent")
        let payload: [String: Any] = [
            "client_id": clientId,
            "board": board,
            "product_type": productType,
            "ios_version": iosVersion,
            "tool_version": "app-\(YIGITZRA1N_APP_VERSION)"
        ]
        req.httpBody = try? JSONSerialization.data(withJSONObject: payload)
        URLSession.shared.dataTask(with: req) { data, resp, err in
            if let err = err {
                completion(.failure(err))
                return
            }
            let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
            guard code == 200, let data = data else {
                completion(.failure(NSError(domain: "net", code: code, userInfo: [NSLocalizedDescriptionKey: "HTTP \(code)"])))
                return
            }
            do {
                let parsed = try JSONDecoder().decode(BroadcastNotificationsResponse.self, from: data)
                completion(.success(parsed.notifications ?? []))
            } catch {
                completion(.failure(error))
            }
        }.resume()
    }

    func requestForumClaimLink(clientId: String, completion: @escaping (Result<ForumClaimLinkResult, Error>) -> Void) {
        let cid = clientId.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !cid.isEmpty else {
            completion(.failure(NSError(domain: "forum", code: 400, userInfo: [NSLocalizedDescriptionKey: "Support ID is not available yet."])))
            return
        }
        var req = URLRequest(url: claimLinkURL)
        req.httpMethod = "POST"
        req.cachePolicy = .reloadIgnoringLocalCacheData
        req.timeoutInterval = 12
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        var body: [String: Any] = ["client_id": cid]
        if let tok = ForumTokenStore.load(clientId: cid) {
            body["device_token"] = tok
        }
        req.httpBody = try? JSONSerialization.data(withJSONObject: body)

        URLSession.shared.dataTask(with: req) { data, resp, err in
            if let err = err {
                completion(.failure(NSError(domain: "forum", code: -1, userInfo: [NSLocalizedDescriptionKey: "Could not reach the forum server (\(err.localizedDescription)). Please try again."])))
                return
            }
            let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
            let json = (data.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }) ?? [:]
            if code != 200 {
                let errCode = (json["error"] as? String) ?? ""
                let srvMsg = ((json["message"] as? String) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                let msg: String
                if code == 403 && errCode == "client_update_required" {
                    msg = srvMsg.isEmpty ? "Please update yigitzra1n.app to the latest version to access the forum." : srvMsg
                } else if code == 403 && (errCode == "device_token_required" || errCode == "invalid_device_token") {
                    msg = "Local forum token is missing or reset. Sign in at yigitzra1n.com/forum/profile/ and tap Reset Device Token, or re-sync via yigitzra1n patch."
                } else if code == 429 || errCode == "rate_limited" {
                    let retryAfter = (json["retry_after"] as? Int) ?? 30
                    msg = "Too many requests. Try again in \(retryAfter) seconds."
                } else {
                    msg = srvMsg.isEmpty ? "Forum server error (HTTP \(code)). Please try again." : srvMsg
                }
                completion(.failure(NSError(domain: "forum", code: code, userInfo: [NSLocalizedDescriptionKey: msg])))
                return
            }
            guard (json["ok"] as? Bool) == true,
                  let urlStr = (json["url"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines),
                  (urlStr.hasPrefix("https://") || urlStr.hasPrefix("http://")),
                  let openURL = URL(string: urlStr) else {
                completion(.failure(NSError(domain: "forum", code: 502, userInfo: [NSLocalizedDescriptionKey: "Forum server returned an invalid link."])))
                return
            }
            let registered = (json["registered"] as? Bool) ?? false
            if registered, let tok = json["device_token"] as? String, ForumTokenStore.isValidHex64(tok.lowercased()) {
                ForumTokenStore.save(clientId: cid, token: tok)
            }
            let expires = (json["expires_in"] as? Int) ?? 900
            completion(.success(ForumClaimLinkResult(url: openURL, registered: registered, expiresIn: expires)))
        }.resume()
    }

    private func extractInputValue(html: String, name: String) -> String? {
        let escaped = NSRegularExpression.escapedPattern(for: name)
        let patterns = [
            "<input[^>]*\\bname=[\"']\(escaped)[\"'][^>]*\\bvalue=[\"']([^\"']*)[\"']",
            "<input[^>]*\\bvalue=[\"']([^\"']*)[\"'][^>]*\\bname=[\"']\(escaped)[\"']",
        ]
        for pat in patterns {
            if let rx = try? NSRegularExpression(pattern: pat, options: [.caseInsensitive]),
               let m = rx.firstMatch(in: html, range: NSRange(html.startIndex..., in: html)),
               let r = Range(m.range(at: 1), in: html) {
                return String(html[r])
            }
        }
        return nil
    }

    private func extractHTMLErrors(html: String) -> String {
        var out: [String] = []
        let patterns = [
            "<p[^>]*class=[\"'][^\"']*error[^\"']*[\"'][^>]*>(.*?)</p>",
            "<li[^>]*>(.*?)</li>",
        ]
        let stripRx = try? NSRegularExpression(pattern: "<[^>]+>", options: [])
        for (idx, pat) in patterns.enumerated() {
            if idx == 1 && !html.contains("errorlist") { continue }
            guard let rx = try? NSRegularExpression(pattern: pat, options: [.caseInsensitive, .dotMatchesLineSeparators]) else { continue }
            for m in rx.matches(in: html, range: NSRange(html.startIndex..., in: html)) {
                guard let r = Range(m.range(at: 1), in: html) else { continue }
                let raw = String(html[r])
                let plain = stripRx?.stringByReplacingMatches(in: raw, range: NSRange(raw.startIndex..., in: raw), withTemplate: " ") ?? raw
                let cleaned = plain.replacingOccurrences(of: "&quot;", with: "\"")
                    .replacingOccurrences(of: "&#x27;", with: "'")
                    .replacingOccurrences(of: "&amp;", with: "&")
                    .components(separatedBy: .whitespacesAndNewlines)
                    .filter { !$0.isEmpty }
                    .joined(separator: " ")
                if !cleaned.isEmpty && !out.contains(cleaned) && out.count < 3 {
                    out.append(cleaned)
                }
            }
        }
        return out.joined(separator: " ")
    }

    private func formURLEncode(_ pairs: [(String, String)]) -> Data {
        var allowed = CharacterSet.alphanumerics
        allowed.insert(charactersIn: "-._~")
        let str = pairs.map { k, v in
            let ek = k.addingPercentEncoding(withAllowedCharacters: allowed) ?? k
            let ev = v.addingPercentEncoding(withAllowedCharacters: allowed) ?? v
            return "\(ek)=\(ev)"
        }.joined(separator: "&")
        return Data(str.utf8)
    }

    func fetchForumPortalState(clientId: String, completion: @escaping (Result<ForumPortalState, Error>) -> Void) {
        requestForumClaimLink(clientId: clientId) { [weak self] res in
            guard let self = self else { return }
            switch res {
            case .failure(let err):
                completion(.failure(err))
            case .success(let claim):
                let origin: String
                if let scheme = claim.url.scheme, let host = claim.url.host {
                    let portPart = claim.url.port.map { ":\($0)" } ?? ""
                    origin = "\(scheme)://\(host)\(portPart)"
                } else {
                    origin = "https://yigitzra1n.com"
                }
                let forumURL = URL(string: "\(origin)/forum/") ?? self.defaultForumURL
                var req = URLRequest(url: claim.url)
                req.cachePolicy = .reloadIgnoringLocalCacheData
                req.timeoutInterval = 10
                req.setValue("en", forHTTPHeaderField: "Accept-Language")
                URLSession.shared.dataTask(with: req) { data, resp, err in
                    if let err = err {
                        completion(.failure(err))
                        return
                    }
                    let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
                    guard (200...399).contains(code) else {
                        completion(.failure(NSError(domain: "forum", code: code, userInfo: [NSLocalizedDescriptionKey: YGText.t("Forum portalı yanıt vermedi (HTTP \(code)).", "Forum portal error (HTTP \(code)).")])))
                        return
                    }
                    let html = data.flatMap { String(data: $0, encoding: .utf8) } ?? ""
                    let mode: String
                    if html.contains("name=\"action\" value=\"login\"") || html.contains("value=\"login\" name=\"action\"") {
                        mode = "login"
                    } else if html.contains("name=\"action\" value=\"claim\"") || html.contains("value=\"claim\" name=\"action\"") {
                        mode = "claim"
                    } else {
                        mode = "unknown"
                    }
                    completion(.success(ForumPortalState(mode: mode, url: claim.url, forumURL: forumURL)))
                }.resume()
            }
        }
    }

    func createForumAccount(clientId: String, username: String, password1: String, password2: String, completion: @escaping (Result<ForumAccountCreated, Error>) -> Void) {
        let cid = clientId.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let uname = username.trimmingCharacters(in: .whitespacesAndNewlines)
        guard uname.range(of: "^[a-zA-Z0-9_]{3,24}$", options: .regularExpression) != nil else {
            completion(.failure(NSError(domain: "forum", code: 400, userInfo: [NSLocalizedDescriptionKey: "Username must be 3-24 characters (A-Z, 0-9, or _)."])))
            return
        }
        guard password1.count >= 12 && password1.count <= 512 else {
            completion(.failure(NSError(domain: "forum", code: 400, userInfo: [NSLocalizedDescriptionKey: "Password must be at least 12 characters long."])))
            return
        }
        guard password1 == password2 else {
            completion(.failure(NSError(domain: "forum", code: 400, userInfo: [NSLocalizedDescriptionKey: "Passwords do not match."])))
            return
        }

        requestForumClaimLink(clientId: cid) { [weak self] res in
            guard let self = self else { return }
            switch res {
            case .failure(let err):
                completion(.failure(err))
            case .success(let claim):
                guard let scheme = claim.url.scheme, let host = claim.url.host else {
                    completion(.failure(NSError(domain: "forum", code: 502, userInfo: [NSLocalizedDescriptionKey: "Invalid forum URL."])))
                    return
                }
                let portPart = claim.url.port.map { ":\($0)" } ?? ""
                let origin = "\(scheme)://\(host)\(portPart)"
                guard let postURL = URL(string: "\(origin)/forum/id/\(cid)/") else {
                    completion(.failure(NSError(domain: "forum", code: 502, userInfo: [NSLocalizedDescriptionKey: "Invalid forum portal URL."])))
                    return
                }
                let forumURL = URL(string: "\(origin)/forum/") ?? self.defaultForumURL
                let cfg = URLSessionConfiguration.ephemeral
                cfg.httpCookieAcceptPolicy = .always
                cfg.httpShouldSetCookies = true
                let sess = URLSession(configuration: cfg)

                var getReq = URLRequest(url: claim.url)
                getReq.timeoutInterval = 12
                getReq.setValue("en", forHTTPHeaderField: "Accept-Language")
                sess.dataTask(with: getReq) { gData, _, gErr in
                    if let gErr = gErr {
                        sess.finishTasksAndInvalidate()
                        completion(.failure(NSError(domain: "forum", code: -1, userInfo: [NSLocalizedDescriptionKey: "Could not reach the forum portal (\(gErr.localizedDescription))."])))
                        return
                    }
                    let gHtml = gData.flatMap { String(data: $0, encoding: .utf8) } ?? ""
                    if gHtml.contains("name=\"action\" value=\"login\"") {
                        sess.finishTasksAndInvalidate()
                        completion(.failure(NSError(domain: "forum", code: 409, userInfo: [NSLocalizedDescriptionKey: "This yigitzra1n ID already has a forum account. Tap Open in Safari to sign in."])))
                        return
                    }
                    guard let csrf = self.extractInputValue(html: gHtml, name: "csrfmiddlewaretoken"),
                          let sigTs = self.extractInputValue(html: gHtml, name: "ts"),
                          let sigVal = self.extractInputValue(html: gHtml, name: "sig"),
                          !csrf.isEmpty, !sigTs.isEmpty, !sigVal.isEmpty else {
                        sess.finishTasksAndInvalidate()
                        let emsg = self.extractHTMLErrors(html: gHtml)
                        completion(.failure(NSError(domain: "forum", code: 502, userInfo: [NSLocalizedDescriptionKey: emsg.isEmpty ? "Could not load signup form. Use Open in Safari instead." : emsg])))
                        return
                    }

                    var postReq = URLRequest(url: postURL)
                    postReq.httpMethod = "POST"
                    postReq.timeoutInterval = 12
                    postReq.setValue("application/x-www-form-urlencoded", forHTTPHeaderField: "Content-Type")
                    postReq.setValue("en", forHTTPHeaderField: "Accept-Language")
                    postReq.setValue(claim.url.absoluteString, forHTTPHeaderField: "Referer")
                    postReq.setValue(origin, forHTTPHeaderField: "Origin")
                    postReq.httpBody = self.formURLEncode([
                        ("csrfmiddlewaretoken", csrf),
                        ("action", "claim"),
                        ("ts", sigTs),
                        ("sig", sigVal),
                        ("username", uname),
                        ("password1", password1),
                        ("password2", password2),
                    ])

                    sess.dataTask(with: postReq) { pData, pResp, pErr in
                        defer { sess.finishTasksAndInvalidate() }
                        if let pErr = pErr {
                            completion(.failure(NSError(domain: "forum", code: -1, userInfo: [NSLocalizedDescriptionKey: "Could not reach the forum portal (\(pErr.localizedDescription))."])))
                            return
                        }
                        let pCode = (pResp as? HTTPURLResponse)?.statusCode ?? 0
                        let finalStr = pResp?.url?.absoluteString ?? ""
                        let pHtml = pData.flatMap { String(data: $0, encoding: .utf8) } ?? ""
                        if finalStr.contains("/forum/my-data") || pHtml.contains("Account created") || pHtml.contains("Hesabın oluşturuldu") {
                            completion(.success(ForumAccountCreated(username: uname, url: postURL, forumURL: forumURL)))
                            return
                        }
                        if pCode == 429 {
                            completion(.failure(NSError(domain: "forum", code: 429, userInfo: [NSLocalizedDescriptionKey: "Too many account creation attempts. Please try again later."])))
                            return
                        }
                        let emsg = self.extractHTMLErrors(html: pHtml)
                        completion(.failure(NSError(domain: "forum", code: pCode == 200 ? 400 : pCode, userInfo: [NSLocalizedDescriptionKey: emsg.isEmpty ? "Could not create account. Check username and password." : emsg])))
                    }.resume()
                }.resume()
            }
        }
    }

    func ensureForumDeviceToken(clientId: String, completion: @escaping (Result<String, Error>) -> Void) {
        let cid = clientId.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if let tok = ForumTokenStore.load(clientId: cid), !tok.isEmpty {
            completion(.success(tok))
            return
        }
        requestForumClaimLink(clientId: cid) { res in
            switch res {
            case .success:
                if let tok = ForumTokenStore.load(clientId: cid), !tok.isEmpty {
                    completion(.success(tok))
                } else {
                    completion(.failure(NSError(domain: "forum", code: 403, userInfo: [NSLocalizedDescriptionKey: "Forum device token is missing. Open Forum & My Data first."])))
                }
            case .failure(let err):
                completion(.failure(err))
            }
        }
    }

    func fetchForumTopics(clientId: String, visibility: String = "all", limit: Int = 50, retryOnAuth: Bool = true, completion: @escaping (Result<[ForumTopicItem], Error>) -> Void) {
        let cid = clientId.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        ensureForumDeviceToken(clientId: cid) { tokRes in
            switch tokRes {
            case .failure(let err):
                completion(.failure(err))
            case .success(let tok):
                var comps = URLComponents(url: self.forumTopicsURL, resolvingAgainstBaseURL: false)!
                comps.queryItems = [
                    URLQueryItem(name: "visibility", value: visibility),
                    URLQueryItem(name: "limit", value: String(max(1, min(100, limit))))
                ]
                var req = URLRequest(url: comps.url!)
                req.httpMethod = "GET"
                req.cachePolicy = .reloadIgnoringLocalCacheData
                req.timeoutInterval = 15
                req.setValue(cid, forHTTPHeaderField: "X-Client-Id")
                req.setValue(tok, forHTTPHeaderField: "X-Device-Token")
                req.setValue("application/json", forHTTPHeaderField: "Accept")
                req.setValue("yigitzra1n-ios-app/\(YIGITZRA1N_APP_VERSION)", forHTTPHeaderField: "User-Agent")
                URLSession.shared.dataTask(with: req) { data, resp, err in
                    if let err = err {
                        completion(.failure(err))
                        return
                    }
                    let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
                    if code == 404 {
                        completion(.failure(NSError(domain: "forum", code: 404, userInfo: [NSLocalizedDescriptionKey: YGText.t("Forum konu API'si henüz canlı değil. Tarayıcıdan yigitzra1n.com/forum kullanabilirsin.", "Forum topic API is not live yet. You can open yigitzra1n.com/forum in Safari.")])))
                        return
                    }
                    guard code == 200, let data = data else {
                        let json = (data.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }) ?? [:]
                        let errCode = (json["error"] as? String) ?? ""
                        let isTokenAuthError = (code == 401) || (code == 403 && (errCode == "invalid_device_token" || errCode == "device_token_required"))
                        if retryOnAuth && isTokenAuthError {
                            ForumTokenStore.delete(clientId: cid)
                            self.fetchForumTopics(clientId: cid, visibility: visibility, limit: limit, retryOnAuth: false, completion: completion)
                            return
                        }
                        let msg = (json["detail"] as? String) ?? (json["message"] as? String) ?? (json["error"] as? String) ?? "HTTP \(code)"
                        completion(.failure(NSError(domain: "forum", code: code, userInfo: [NSLocalizedDescriptionKey: msg])))
                        return
                    }
                    do {
                        let decoded = try JSONDecoder().decode(ForumTopicsResponse.self, from: data)
                        completion(.success(decoded.topics ?? []))
                    } catch {
                        completion(.failure(error))
                    }
                }.resume()
            }
        }
    }

    func createForumTopic(
        clientId: String,
        title: String,
        body: String,
        category: String,
        device: String,
        isPrivate: Bool,
        attachments: [ForumTopicUploadFile],
        retryOnAuth: Bool = true,
        completion: @escaping (Result<ForumTopicItem, Error>) -> Void
    ) {
        let cid = clientId.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let cleanTitle = title.trimmingCharacters(in: .whitespacesAndNewlines)
        let cleanBody = body.trimmingCharacters(in: .whitespacesAndNewlines)
        guard cleanTitle.count >= 6 && cleanTitle.count <= 130 else {
            completion(.failure(NSError(domain: "forum", code: 400, userInfo: [NSLocalizedDescriptionKey: YGText.t("Başlık 6–130 karakter olmalı.", "Title must be 6–130 characters.")])))
            return
        }
        guard cleanBody.count >= 10 && cleanBody.count <= 12000 else {
            completion(.failure(NSError(domain: "forum", code: 400, userInfo: [NSLocalizedDescriptionKey: YGText.t("Açıklama en az 10 karakter olmalı.", "Description must be at least 10 characters.")])))
            return
        }
        ensureForumDeviceToken(clientId: cid) { tokRes in
            switch tokRes {
            case .failure(let err):
                completion(.failure(err))
            case .success(let tok):
                var req = URLRequest(url: self.forumTopicsURL)
                req.httpMethod = "POST"
                req.cachePolicy = .reloadIgnoringLocalCacheData
                req.timeoutInterval = 30
                req.setValue(cid, forHTTPHeaderField: "X-Client-Id")
                req.setValue(tok, forHTTPHeaderField: "X-Device-Token")
                req.setValue("application/json", forHTTPHeaderField: "Accept")
                req.setValue("yigitzra1n-ios-app/\(YIGITZRA1N_APP_VERSION)", forHTTPHeaderField: "User-Agent")

                if attachments.isEmpty {
                    let payload: [String: Any] = [
                        "title": cleanTitle,
                        "body": cleanBody,
                        "category": category,
                        "device": device,
                        "version": YIGITZRA1N_APP_VERSION,
                        "private": isPrivate,
                    ]
                    req.setValue("application/json", forHTTPHeaderField: "Content-Type")
                    req.httpBody = try? JSONSerialization.data(withJSONObject: payload)
                } else {
                    let boundary = "----yigitzra1n\(UUID().uuidString.replacingOccurrences(of: "-", with: ""))"
                    var data = Data()
                    func appendField(_ name: String, _ value: String) {
                        data.append("--\(boundary)\r\n".data(using: .utf8)!)
                        data.append("Content-Disposition: form-data; name=\"\(name)\"\r\n\r\n".data(using: .utf8)!)
                        data.append("\(value)\r\n".data(using: .utf8)!)
                    }
                    appendField("title", cleanTitle)
                    appendField("body", cleanBody)
                    appendField("category", category)
                    appendField("device", device)
                    appendField("version", YIGITZRA1N_APP_VERSION)
                    appendField("private", isPrivate ? "1" : "0")
                    for file in attachments.prefix(5) {
                        let safeName = file.name.replacingOccurrences(of: "\"", with: "_")
                        data.append("--\(boundary)\r\n".data(using: .utf8)!)
                        data.append("Content-Disposition: form-data; name=\"attachments\"; filename=\"\(safeName)\"\r\n".data(using: .utf8)!)
                        data.append("Content-Type: \(file.contentType)\r\n\r\n".data(using: .utf8)!)
                        data.append(file.data)
                        data.append("\r\n".data(using: .utf8)!)
                    }
                    data.append("--\(boundary)--\r\n".data(using: .utf8)!)
                    req.setValue("multipart/form-data; boundary=\(boundary)", forHTTPHeaderField: "Content-Type")
                    req.httpBody = data
                }

                URLSession.shared.dataTask(with: req) { data, resp, err in
                    if let err = err {
                        completion(.failure(err))
                        return
                    }
                    let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
                    if code == 404 {
                        completion(.failure(NSError(domain: "forum", code: 404, userInfo: [NSLocalizedDescriptionKey: YGText.t("Forum konu API'si henüz canlı değil. Tarayıcıdan yigitzra1n.com/forum kullanabilirsin.", "Forum topic API is not live yet. You can open yigitzra1n.com/forum in Safari.")])))
                        return
                    }
                    guard (code == 200 || code == 201), let data = data else {
                        let json = (data.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }) ?? [:]
                        let errCode = (json["error"] as? String) ?? ""
                        let isTokenAuthError = (code == 401) || (code == 403 && (errCode == "invalid_device_token" || errCode == "device_token_required"))
                        if retryOnAuth && isTokenAuthError {
                            ForumTokenStore.delete(clientId: cid)
                            self.createForumTopic(
                                clientId: cid,
                                title: title,
                                body: body,
                                category: category,
                                device: device,
                                isPrivate: isPrivate,
                                attachments: attachments,
                                retryOnAuth: false,
                                completion: completion
                            )
                            return
                        }
                        let msg = (json["detail"] as? String) ?? (json["message"] as? String) ?? (json["error"] as? String) ?? "HTTP \(code)"
                        completion(.failure(NSError(domain: "forum", code: code, userInfo: [NSLocalizedDescriptionKey: msg])))
                        return
                    }
                    do {
                        let item = try JSONDecoder().decode(ForumTopicItem.self, from: data)
                        completion(.success(item))
                    } catch {
                        completion(.failure(error))
                    }
                }.resume()
            }
        }
    }

    func fetchOtaManifest(from urlString: String, completion: @escaping (Result<OtaManifest, Error>) -> Void) {
        guard let url = URL(string: urlString) else {
            completion(.failure(NSError(domain: "net", code: -2, userInfo: [NSLocalizedDescriptionKey: "Invalid manifest URL"])))
            return
        }
        var req = URLRequest(url: url)
        req.cachePolicy = .reloadIgnoringLocalCacheData
        req.timeoutInterval = 15
        req.setValue("yigitzra1n-ios-app/\(YIGITZRA1N_APP_VERSION)", forHTTPHeaderField: "User-Agent")
        URLSession.shared.dataTask(with: req) { data, resp, err in
            if let err = err {
                completion(.failure(err))
                return
            }
            let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
            guard code == 200, let data = data else {
                completion(.failure(NSError(domain: "net", code: code, userInfo: [NSLocalizedDescriptionKey: "Failed to load OTA manifest (HTTP \(code))"])))
                return
            }
            do {
                let manifest = try JSONDecoder().decode(OtaManifest.self, from: data)
                completion(.success(manifest))
            } catch {
                completion(.failure(error))
            }
        }.resume()
    }
}

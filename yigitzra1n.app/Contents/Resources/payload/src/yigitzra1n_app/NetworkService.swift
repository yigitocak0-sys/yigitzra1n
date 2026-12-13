import Foundation

final class NetworkService {
    static let shared = NetworkService()

    private let releasesURL = URL(string: "https://api.github.com/repos/yigitocak0-sys/yigitzra1n/releases?per_page=10")!
    private let eventURL = URL(string: "https://telemetry.yigitz.com/v1/event")!
    private let messageURL = URL(string: "https://telemetry.yigitz.com/v1/message")!
    private let messagesURL = URL(string: "https://telemetry.yigitz.com/v1/messages")!
    private let messageFileURL = URL(string: "https://telemetry.yigitz.com/v1/message_file")!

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

    func fetchMessages(clientId: String, completion: @escaping (Result<([ChatItem], String), Error>) -> Void) {
        var req = URLRequest(url: messagesURL)
        req.httpMethod = "POST"
        req.timeoutInterval = 12
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        let body: [String: Any] = ["client_id": clientId, "limit": 80]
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
                if let items = parsed.items {
                    completion(.success((items, dname)))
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
                completion(.success((fallback, dname)))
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

    func sendCrashLog(clientId: String, fileName: String, data: Data, iosVersion: String, board: String, senderName: String = "", note: String = "", completion: @escaping (Result<Void, Error>) -> Void) {
        var req = URLRequest(url: messageFileURL)
        req.httpMethod = "POST"
        req.timeoutInterval = 25
        req.setValue("application/octet-stream", forHTTPHeaderField: "Content-Type")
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

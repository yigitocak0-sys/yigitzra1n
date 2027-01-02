import Foundation
import Darwin

final class HelperBridge {
    static let shared = HelperBridge()
    private let helperPath = "/Applications/yigitzra1n.app/yigitzra1n-helper"
    private let execLock = NSLock()

    struct RawExecResult {
        let code: Int32
        let stdout: Data
        let stderr: String
    }

    func run(_ args: [String], timeoutSeconds: Double = 20.0) -> RawExecResult {
        execLock.lock()
        defer { execLock.unlock() }
        var outPipe: [Int32] = [0, 0]
        var errPipe: [Int32] = [0, 0]
        guard pipe(&outPipe) == 0 else {
            return RawExecResult(code: -1, stdout: Data(), stderr: "pipe failed")
        }
        guard pipe(&errPipe) == 0 else {
            close(outPipe[0]); close(outPipe[1])
            return RawExecResult(code: -1, stdout: Data(), stderr: "pipe failed")
        }

        var actions: posix_spawn_file_actions_t?
        posix_spawn_file_actions_init(&actions)
        posix_spawn_file_actions_addclose(&actions, outPipe[0])
        posix_spawn_file_actions_addclose(&actions, errPipe[0])
        posix_spawn_file_actions_adddup2(&actions, outPipe[1], STDOUT_FILENO)
        posix_spawn_file_actions_adddup2(&actions, errPipe[1], STDERR_FILENO)
        posix_spawn_file_actions_addclose(&actions, outPipe[1])
        posix_spawn_file_actions_addclose(&actions, errPipe[1])

        let allArgs = [helperPath] + args
        var cArgs: [UnsafeMutablePointer<CChar>?] = allArgs.map { strdup($0) }
        cArgs.append(nil)

        var pid: pid_t = 0
        let spawnRc = posix_spawn(&pid, helperPath, &actions, nil, &cArgs, nil)
        posix_spawn_file_actions_destroy(&actions)
        for p in cArgs { if let p = p { free(p) } }

        close(outPipe[1])
        close(errPipe[1])

        if spawnRc != 0 {
            close(outPipe[0])
            close(errPipe[0])
            return RawExecResult(code: spawnRc, stdout: Data(), stderr: String(cString: strerror(spawnRc)))
        }

        let stateLock = NSLock()
        var timedOut = false
        var outReadFd: Int32 = outPipe[0]
        var errReadFd: Int32 = errPipe[0]
        var outData = Data()
        var errData = Data()
        let group = DispatchGroup()

        let setNonBlock: (Int32) -> Void = { fd in
            let flags = fcntl(fd, F_GETFL)
            if flags >= 0 {
                _ = fcntl(fd, F_SETFL, flags | O_NONBLOCK)
            }
        }
        setNonBlock(outReadFd)
        setNonBlock(errReadFd)

        let closeFdSafely: (Bool) -> Void = { isStdout in
            stateLock.lock()
            if isStdout {
                if outReadFd >= 0 { close(outReadFd); outReadFd = -1 }
            } else {
                if errReadFd >= 0 { close(errReadFd); errReadFd = -1 }
            }
            stateLock.unlock()
        }

        let startReader: (Bool, Int) -> Void = { isStdout, bufSize in
            group.enter()
            DispatchQueue.global(qos: .userInitiated).async {
                var localData = Data()
                var buf = [UInt8](repeating: 0, count: bufSize)
                while true {
                    stateLock.lock()
                    let fd = isStdout ? outReadFd : errReadFd
                    let stop = timedOut
                    stateLock.unlock()
                    if stop || fd < 0 { break }

                    var pfd = pollfd(fd: fd, events: Int16(POLLIN), revents: 0)
                    let pr = poll(&pfd, 1, 50)
                    if pr == 0 { continue }
                    if pr < 0 {
                        if Darwin.errno == EINTR { continue }
                        break
                    }
                    if (pfd.revents & Int16(POLLNVAL)) != 0 { break }

                    stateLock.lock()
                    let curFd = isStdout ? outReadFd : errReadFd
                    let stillOpen = !timedOut && curFd == fd
                    let n = stillOpen ? read(fd, &buf, buf.count) : 0
                    let readErr = Darwin.errno
                    stateLock.unlock()

                    if !stillOpen { break }
                    if n > 0 {
                        localData.append(buf, count: n)
                    } else if n == 0 {
                        break
                    } else if readErr == EAGAIN || readErr == EWOULDBLOCK || readErr == EINTR {
                        continue
                    } else {
                        break
                    }
                }
                stateLock.lock()
                if !timedOut {
                    if isStdout { outData = localData }
                    else { errData = localData }
                }
                if isStdout {
                    if outReadFd >= 0 { close(outReadFd); outReadFd = -1 }
                } else {
                    if errReadFd >= 0 { close(errReadFd); errReadFd = -1 }
                }
                stateLock.unlock()
                group.leave()
            }
        }

        startReader(true, 8192)
        startReader(false, 4096)

        let waitResult = group.wait(timeout: .now() + timeoutSeconds)
        if waitResult == .timedOut {
            kill(pid, SIGKILL)
            var st: Int32 = 0
            for _ in 0..<20 {
                let w = waitpid(pid, &st, WNOHANG)
                if w == pid || (w < 0 && Darwin.errno != EINTR) { break }
                usleep(10_000)
            }
            stateLock.lock()
            timedOut = true
            stateLock.unlock()
            _ = group.wait(timeout: .now() + 0.25)
            closeFdSafely(true)
            closeFdSafely(false)
            return RawExecResult(code: 124, stdout: Data(), stderr: "Helper timed out after \(Int(timeoutSeconds))s")
        }

        var st: Int32 = 0
        while waitpid(pid, &st, 0) < 0 && Darwin.errno == EINTR {}
        let exitCode: Int32 = (st & 0x7f) == 0 ? ((st >> 8) & 0xff) : 128
        stateLock.lock()
        let finalOut = outData
        let finalErr = errData
        stateLock.unlock()
        let errStr = String(data: finalErr, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        return RawExecResult(code: exitCode, stdout: finalOut, stderr: errStr)
    }

    func fetchStatus() throws -> DeviceStatus {
        let r = run(["status"], timeoutSeconds: 25.0)
        guard r.code == 0 else {
            throw NSError(domain: "yigitzra1n", code: Int(r.code), userInfo: [NSLocalizedDescriptionKey: r.stderr.isEmpty ? "Helper exit \(r.code)" : r.stderr])
        }
        return try JSONDecoder().decode(DeviceStatus.self, from: r.stdout)
    }

    func applyTweaks(_ cfg: TweaksConfig) throws -> HelperResult {
        let tmpUrl = URL(fileURLWithPath: "/tmp/yg_apply_\(UUID().uuidString).json")
        let data = try JSONEncoder().encode(cfg)
        try data.write(to: tmpUrl)
        let r = run(["apply", tmpUrl.path], timeoutSeconds: 45.0)
        if r.code != 124 {
            try? FileManager.default.removeItem(at: tmpUrl)
        }
        if let hr = try? JSONDecoder().decode(HelperResult.self, from: r.stdout) {
            return hr
        }
        return HelperResult(ok: r.code == 0, error: r.stderr.isEmpty ? "Helper error (\(r.code))" : r.stderr)
    }

    func resetAll() -> HelperResult {
        let r = run(["reset-all"])
        if let hr = try? JSONDecoder().decode(HelperResult.self, from: r.stdout) {
            return hr
        }
        return HelperResult(ok: r.code == 0, error: r.stderr)
    }

    func installTendies(at path: String, allowUnsafe: Bool) -> HelperResult {
        let r = run(["install-tendies", path, allowUnsafe ? "1" : "0"])
        if let hr = try? JSONDecoder().decode(HelperResult.self, from: r.stdout) {
            return hr
        }
        return HelperResult(ok: false, error: r.stderr.isEmpty ? "Helper error (\(r.code))" : r.stderr)
    }

    func deleteDescriptor(ext: String, uuid: String) -> HelperResult {
        let r = run(["delete-descriptor", ext, uuid])
        if let hr = try? JSONDecoder().decode(HelperResult.self, from: r.stdout) {
            return hr
        }
        return HelperResult(ok: r.code == 0, error: r.stderr)
    }

    func resetPosterBoard(mode: String) -> HelperResult {
        let r = run(["reset-posterboard", mode])
        if let hr = try? JSONDecoder().decode(HelperResult.self, from: r.stdout) {
            return hr
        }
        return HelperResult(ok: r.code == 0, error: r.stderr)
    }

    func respring(withBackboard: Bool) {
        _ = run(withBackboard ? ["respring", "backboard"] : ["respring"], timeoutSeconds: 30.0)
    }

    func runUICache() -> HelperResult {
        let r = run(["uicache"], timeoutSeconds: 45.0)
        if let hr = try? JSONDecoder().decode(HelperResult.self, from: r.stdout) {
            return hr
        }
        return HelperResult(ok: r.code == 0, error: r.stderr.isEmpty ? "Helper error (\(r.code))" : r.stderr)
    }

    func rebootDevice() -> HelperResult {
        let r = run(["reboot"], timeoutSeconds: 10.0)
        if let hr = try? JSONDecoder().decode(HelperResult.self, from: r.stdout) {
            return hr
        }
        return HelperResult(ok: r.code == 0, error: r.stderr.isEmpty ? "Helper error (\(r.code))" : r.stderr)
    }

    func selfUpdate(zipPath: String, expectedSha: String = "", autoRelaunch: Bool = false) -> HelperResult {
        var args = ["self-update", zipPath]
        if !expectedSha.isEmpty { args.append(expectedSha) }
        if autoRelaunch { args.append("relaunch") }
        let r = run(args, timeoutSeconds: 45.0)
        if let hr = try? JSONDecoder().decode(HelperResult.self, from: r.stdout) {
            return hr
        }
        return HelperResult(ok: r.code == 0, error: r.stderr)
    }

    func relaunchApp() {
        _ = run(["relaunch"])
    }

    func removeJailbreak() -> HelperResult {
        let r = run(["remove-jb"], timeoutSeconds: 90.0)
        if let hr = try? JSONDecoder().decode(HelperResult.self, from: r.stdout) {
            return hr
        }
        return HelperResult(ok: r.code == 0, error: r.stderr.isEmpty ? "Helper error (\(r.code))" : r.stderr)
    }

    func restoreJailbreak() -> HelperResult {
        let r = run(["restore-jb"], timeoutSeconds: 90.0)
        if let hr = try? JSONDecoder().decode(HelperResult.self, from: r.stdout) {
            return hr
        }
        return HelperResult(ok: r.code == 0, error: r.stderr.isEmpty ? "Helper error (\(r.code))" : r.stderr)
    }

    func userspaceReboot() -> HelperResult {
        if DevicePlatform.isA10Hardware {
            return HelperResult(
                ok: false,
                error: "Userspace reboot is disabled on iPhone 7/7 Plus because BCM4355 Wi-Fi cannot restart without a kernel reset. Run Tethered Boot from your computer instead."
            )
        }
        let r = run(["userspace-reboot"], timeoutSeconds: 15.0)
        if let hr = try? JSONDecoder().decode(HelperResult.self, from: r.stdout) {
            return hr
        }
        return HelperResult(ok: r.code == 0, error: r.stderr.isEmpty ? "Helper error (\(r.code))" : r.stderr)
    }

    func fetchCrashLogs() throws -> [CrashLogEntry] {
        let r = run(["crash-logs"])
        guard r.code == 0 else {
            throw NSError(domain: "yigitzra1n", code: Int(r.code), userInfo: [NSLocalizedDescriptionKey: r.stderr.isEmpty ? "Failed to read crash logs" : r.stderr])
        }
        let parsed = try JSONDecoder().decode(CrashLogsResponse.self, from: r.stdout)
        if !parsed.ok {
            throw NSError(domain: "yigitzra1n", code: 1, userInfo: [NSLocalizedDescriptionKey: parsed.error ?? "Helper error"])
        }
        return parsed.logs ?? []
    }

    func readCrashLog(path: String) throws -> Data {
        let r = run(["read-crash-log", path])
        guard r.code == 0, !r.stdout.isEmpty else {
            throw NSError(domain: "yigitzra1n", code: Int(r.code), userInfo: [NSLocalizedDescriptionKey: r.stderr.isEmpty ? "Could not read log file" : r.stderr])
        }
        return r.stdout
    }

    func applyOtaPatch(zipPath: String, expectedSha: String = "", patchId: String = "all") -> OtaApplyResult {
        let r = run(["apply-ota-patch", zipPath, expectedSha, patchId], timeoutSeconds: 180.0)
        if let res = try? JSONDecoder().decode(OtaApplyResult.self, from: r.stdout) {
            return res
        }
        return OtaApplyResult(ok: false, error: r.stderr.isEmpty ? "Helper error (\(r.code))" : r.stderr, applied: nil, needsRespring: nil, needsReboot: nil, installedPatches: nil, warnings: nil)
    }

    func setWifiSSH(enabled: Bool) -> HelperResult {
        let r = run(["set-wifi-ssh", enabled ? "1" : "0"], timeoutSeconds: 15.0)
        if let hr = try? JSONDecoder().decode(HelperResult.self, from: r.stdout) {
            return hr
        }
        return HelperResult(ok: r.code == 0, error: r.stderr.isEmpty ? "Helper error (\(r.code))" : r.stderr)
    }

    func setRootPassword(_ newPassword: String) -> HelperResult {
        let tmpPath = (NSTemporaryDirectory() as NSString).appendingPathComponent("ygr_pw_\(UUID().uuidString)")
        let fm = FileManager.default
        let data = Data(newPassword.utf8)
        guard fm.createFile(atPath: tmpPath, contents: data, attributes: [.posixPermissions: 0o600]) else {
            return HelperResult(ok: false, error: "Could not stage password input")
        }
        defer { try? fm.removeItem(atPath: tmpPath) }
        let r = run(["set-root-password", tmpPath], timeoutSeconds: 20.0)
        if let hr = try? JSONDecoder().decode(HelperResult.self, from: r.stdout) {
            return hr
        }
        return HelperResult(ok: r.code == 0, error: r.stderr.isEmpty ? "Helper error (\(r.code))" : r.stderr)
    }

    func getForumToken(clientId: String) -> String? {
        let r = run(["get-forum-token", clientId], timeoutSeconds: 8.0)
        guard r.code == 0,
              let obj = try? JSONSerialization.jsonObject(with: r.stdout) as? [String: Any],
              let tok = obj["token"] as? String else {
            return nil
        }
        let clean = tok.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return clean.isEmpty ? nil : clean
    }

    func saveForumToken(clientId: String, token: String) {
        let tmpPath = (NSTemporaryDirectory() as NSString).appendingPathComponent("ygr_ft_\(UUID().uuidString)")
        let fm = FileManager.default
        guard fm.createFile(atPath: tmpPath, contents: Data(token.utf8), attributes: [.posixPermissions: 0o600]) else {
            return
        }
        defer { try? fm.removeItem(atPath: tmpPath) }
        _ = run(["save-forum-token", clientId, tmpPath], timeoutSeconds: 8.0)
    }

    func deleteForumToken(clientId: String) {
        _ = run(["delete-forum-token", clientId], timeoutSeconds: 8.0)
    }
}

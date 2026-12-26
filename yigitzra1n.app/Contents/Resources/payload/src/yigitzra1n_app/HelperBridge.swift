import Foundation
import Darwin

final class HelperBridge {
    static let shared = HelperBridge()
    private let helperPath = "/Applications/yigitzra1n.app/yigitzra1n-helper"

    struct RawExecResult {
        let code: Int32
        let stdout: Data
        let stderr: String
    }

    func run(_ args: [String], timeoutSeconds: Double = 20.0) -> RawExecResult {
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

        var outData = Data()
        var errData = Data()
        let group = DispatchGroup()

        group.enter()
        DispatchQueue.global(qos: .userInitiated).async {
            var buf = [UInt8](repeating: 0, count: 8192)
            while true {
                let n = read(outPipe[0], &buf, buf.count)
                if n > 0 { outData.append(buf, count: n) }
                else { break }
            }
            close(outPipe[0])
            group.leave()
        }

        group.enter()
        DispatchQueue.global(qos: .userInitiated).async {
            var buf = [UInt8](repeating: 0, count: 4096)
            while true {
                let n = read(errPipe[0], &buf, buf.count)
                if n > 0 { errData.append(buf, count: n) }
                else { break }
            }
            close(errPipe[0])
            group.leave()
        }

        let waitResult = group.wait(timeout: .now() + timeoutSeconds)
        if waitResult == .timedOut {
            kill(pid, SIGKILL)
            var st: Int32 = 0
            _ = waitpid(pid, &st, WNOHANG)
            return RawExecResult(code: 124, stdout: Data(), stderr: "Helper timed out after \(Int(timeoutSeconds))s")
        }

        var st: Int32 = 0
        waitpid(pid, &st, 0)
        let exitCode: Int32 = (st & 0x7f) == 0 ? ((st >> 8) & 0xff) : 128
        let errStr = String(data: errData, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        return RawExecResult(code: exitCode, stdout: outData, stderr: errStr)
    }

    func fetchStatus() throws -> DeviceStatus {
        let r = run(["status"])
        guard r.code == 0 else {
            throw NSError(domain: "yigitzra1n", code: Int(r.code), userInfo: [NSLocalizedDescriptionKey: r.stderr.isEmpty ? "Helper exit \(r.code)" : r.stderr])
        }
        return try JSONDecoder().decode(DeviceStatus.self, from: r.stdout)
    }

    func applyTweaks(_ cfg: TweaksConfig) throws -> HelperResult {
        let tmpUrl = URL(fileURLWithPath: "/tmp/yg_apply_\(UUID().uuidString).json")
        let data = try JSONEncoder().encode(cfg)
        try data.write(to: tmpUrl)
        defer { try? FileManager.default.removeItem(at: tmpUrl) }
        let r = run(["apply", tmpUrl.path])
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
        _ = run(withBackboard ? ["respring", "backboard"] : ["respring"])
    }

    func selfUpdate(zipPath: String, expectedSha: String = "") -> HelperResult {
        var args = ["self-update", zipPath]
        if !expectedSha.isEmpty { args.append(expectedSha) }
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
        return OtaApplyResult(ok: false, error: r.stderr.isEmpty ? "Helper error (\(r.code))" : r.stderr, applied: nil, needsRespring: nil, needsReboot: nil, installedPatches: nil)
    }
}

#!/usr/bin/env python3
from __future__ import annotations
import argparse
import ctypes
import errno
import hashlib
import os
import platform
import pty
import re
import select
import shutil
import signal
import socket
import struct
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
BUILD_DIR = ROOT_DIR / "build"
ENGINE_DIR = BUILD_DIR / "engine"
MOD_DIR = ENGINE_DIR / "modules"
LOCAL_API_DIR = BUILD_DIR / "local_api"

HWINIT_MOD = BUILD_DIR / "bin/hw_init_probe.bin"
FAST_DNS = BUILD_DIR / "bin/fast_dns.dylib"
ORIG_SEP = MOD_DIR / "mod_9.bin"
ORIG_KPF = MOD_DIR / "mod_5.bin"

DEFAULT_BOOTARGS_QUIET = "rd=disk0s1s1 wdt=-1 wlan.dk=0 v3.internal=1 wlan.factory=1 skipFWValidation=1"
DEFAULT_BOOTARGS_VERBOSE = "rd=disk0s1s1 wdt=-1 -v wlan.dk=0 v3.internal=1 wlan.factory=1 skipFWValidation=1"
SSH_RAMDISK_BOOTARGS = "rd=md0 -v wdt=-1"

def load_libusb():
    cands = (
        (
            str(ROOT_DIR / "tools/host_bin/macos-universal/libusb-1.0.dylib"),
            "/opt/homebrew/lib/libusb-1.0.dylib",
            "/usr/local/lib/libusb-1.0.dylib",
            "/opt/local/lib/libusb-1.0.dylib",
        )
        if platform.system() == "Darwin"
        else (
            "/usr/lib/x86_64-linux-gnu/libusb-1.0.so.0",
            "/usr/lib/x86_64-linux-gnu/libusb-1.0.so",
            "/lib/x86_64-linux-gnu/libusb-1.0.so.0",
            "/usr/lib/libusb-1.0.so.0",
            "/usr/local/lib/libusb-1.0.so.0",
            "libusb-1.0.so.0",
        )
    )
    for cand in cands:
        if "/" in cand and not os.path.exists(cand):
            continue
        try:
            lib = ctypes.CDLL(cand)
            break
        except OSError:
            continue
    else:
        raise RuntimeError("libusb-1.0 library not found (install libusb)")
    lib.libusb_init.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
    lib.libusb_init.restype = ctypes.c_int
    lib.libusb_exit.argtypes = [ctypes.c_void_p]
    lib.libusb_exit.restype = None
    lib.libusb_open_device_with_vid_pid.argtypes = [ctypes.c_void_p, ctypes.c_uint16, ctypes.c_uint16]
    lib.libusb_open_device_with_vid_pid.restype = ctypes.c_void_p
    lib.libusb_get_device_list.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))]
    lib.libusb_get_device_list.restype = ctypes.c_ssize_t
    lib.libusb_free_device_list.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_int]
    lib.libusb_get_device_descriptor.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    lib.libusb_get_device_descriptor.restype = ctypes.c_int
    lib.libusb_open.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    lib.libusb_open.restype = ctypes.c_int
    try:
        lib.libusb_set_auto_detach_kernel_driver.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.libusb_set_auto_detach_kernel_driver.restype = ctypes.c_int
    except AttributeError:
        pass
    lib.libusb_claim_interface.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.libusb_claim_interface.restype = ctypes.c_int
    lib.libusb_release_interface.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.libusb_release_interface.restype = ctypes.c_int
    lib.libusb_close.argtypes = [ctypes.c_void_p]
    lib.libusb_close.restype = None
    lib.libusb_control_transfer.argtypes = [
        ctypes.c_void_p, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint16,
        ctypes.c_uint16, ctypes.c_char_p, ctypes.c_uint16, ctypes.c_uint,
    ]
    lib.libusb_control_transfer.restype = ctypes.c_int
    lib.libusb_bulk_transfer.argtypes = [
        ctypes.c_void_p, ctypes.c_uint8, ctypes.c_char_p, ctypes.c_int,
        ctypes.POINTER(ctypes.c_int), ctypes.c_uint,
    ]
    lib.libusb_bulk_transfer.restype = ctypes.c_int
    return lib

def find_irecovery() -> str:
    sys_name = platform.system()
    if sys_name == "Darwin":
        bundled = str(ROOT_DIR / "tools/host_bin/macos-universal/irecovery")
    elif sys_name == "Linux":
        arch_cand = ROOT_DIR / f"tools/host_bin/linux-{platform.machine()}/irecovery"
        fallback_cand = ROOT_DIR / "tools/host_bin/linux-x86_64/irecovery"
        bundled = str(arch_cand if arch_cand.is_file() else fallback_cand)
    else:
        bundled = ""
    cands = (
        bundled,
        shutil.which("irecovery") or "",
        "/opt/homebrew/bin/irecovery",
        "/usr/local/bin/irecovery",
        "/opt/local/bin/irecovery",
        "/usr/bin/irecovery",
    )
    for cand in cands:
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    raise RuntimeError("irecovery not found")

def _local_api_ipsw_spec() -> tuple[str, str]:
    target_model = os.environ.get("YIGITZRA1N_TARGET_MODEL", "n71").strip().lower()
    if target_model == "n66":
        return ("local_6sp_1588.ipsw", "iPhone_5.5_15.8.8_*_Restore.ipsw")
    return ("local_1588.ipsw", "iPhone_4.7_15.8.8_*_Restore.ipsw")

def repair_local_api_if_needed() -> int:
    LOCAL_API_DIR.mkdir(parents=True, exist_ok=True)
    link_name, ipsw_glob = _local_api_ipsw_spec()
    link_path = LOCAL_API_DIR / link_name
    if not link_path.is_file():
        ipsw_dir = Path(os.environ.get("YIGITZRA1N_IPSW_DIR") or (ROOT_DIR / "ipsw"))
        matches = sorted(
            [p for p in ipsw_dir.glob(ipsw_glob) if p.is_file()],
            key=lambda x: x.stat().st_mtime,
            reverse=True,
        )
        if not matches:
            raise FileNotFoundError(
                f"Missing {link_path} and no stock iOS 15.8.8 IPSW ({ipsw_glob}) in {ipsw_dir}. Run './yigitzra1n.sh prepare' first."
            )
        if link_path.exists() or link_path.is_symlink():
            link_path.unlink()
        link_path.symlink_to(matches[0].resolve())
    return link_path.stat().st_size

def probe_local_server(expected_size: int) -> bool:
    link_name, _ = _local_api_ipsw_spec()
    req = urllib.request.Request(
        f"http://127.0.0.1:8765/{link_name}",
        headers={"Range": "bytes=0-3"},
    )
    try:
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            if resp.status not in (200, 206):
                return False
            data = resp.read(4)
            if data[:2] != b"PK":
                return False
            cr = resp.headers.get("Content-Range", "")
            if "/" in cr:
                try:
                    return int(cr.rsplit("/", 1)[1]) == expected_size
                except ValueError:
                    return False
            cl = resp.headers.get("Content-Length", "")
            if cl.isdigit():
                return int(cl) == expected_size
            return True
    except Exception:
        return False

def ensure_local_server() -> None:
    expected_size = repair_local_api_if_needed()
    if probe_local_server(expected_size):
        return

    if shutil.which("lsof"):
        r = subprocess.run(["lsof", "-ti", ":8765"], capture_output=True, text=True)
        for pid_s in r.stdout.split():
            if not pid_s.isdigit():
                continue
            ps = subprocess.run(["ps", "-p", pid_s, "-o", "command="], capture_output=True, text=True)
            if "local_server.py" in ps.stdout:
                try:
                    os.kill(int(pid_s), signal.SIGTERM)
                except OSError:
                    pass
    else:
        pid_file = BUILD_DIR / ".tmp/local_server.pid"
        killed_pid = False
        if pid_file.is_file():
            try:
                old_pid = int(pid_file.read_text(encoding="utf-8").strip())
                if old_pid > 1:
                    os.kill(old_pid, 15)
                    killed_pid = True
            except (ValueError, OSError):
                pass
        if not killed_pid:
            subprocess.run(["pkill", "-f", str(ROOT_DIR / "src/local_server.py")], capture_output=True)
    time.sleep(0.3)

    print("[*] Starting local firmware metadata server (127.0.0.1:8765)...", flush=True)
    log_path = BUILD_DIR / "local_server.log"
    pid_file = BUILD_DIR / ".tmp/local_server.pid"
    pid_file.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("ab") as logf:
        srv_proc = subprocess.Popen(
            [sys.executable, str(ROOT_DIR / "src/local_server.py"), "--root", str(LOCAL_API_DIR)],
            stdout=logf, stderr=logf, start_new_session=True,
        )
    try:
        pid_file.write_text(f"{srv_proc.pid}\n", encoding="utf-8")
    except OSError:
        pass
    for _ in range(15):
        if probe_local_server(expected_size):
            return
        time.sleep(0.2)
    raise RuntimeError("Local firmware server on 127.0.0.1:8765 failed health check for local_1588.ipsw.")

def find_block_file(explicit: str = "") -> Path:
    if explicit:
        p = Path(explicit).resolve()
        if not p.is_file():
            raise FileNotFoundError(f"Block file not found: {p}")
        return p
    block_dir = ENGINE_DIR / "block"
    for pattern in ("*pteblock*.bin", "*shcblock*.bin", "*.bin"):
        matches = sorted(block_dir.glob(pattern), key=lambda x: x.stat().st_mtime, reverse=True)
        if matches:
            return matches[0]
    archive_dir = block_dir / "archive"
    if archive_dir.is_dir():
        for pattern in ("*pteblock*.prerestore", "*shcblock*.prerestore", "*.prerestore", "*.bin"):
            matches = sorted(archive_dir.glob(pattern), key=lambda x: x.stat().st_mtime, reverse=True)
            if matches:
                return matches[0]
    raise FileNotFoundError(
        f"No device boot block found in {block_dir}. Run `./yigitzra1n.sh install` (or `./yigitzra1n.sh uninstall` to auto-capture a fresh block in DFU)."
    )

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_STALL_WATCH_TARGETS = ("Checkmate?", "Sending pongo image")

class _EngineStallWatcher:

    def __init__(self, timeout_sec: float = 5.0) -> None:
        self.timeout_sec = timeout_sec
        self.active_stage = None
        self.active_since = 0.0
        self.warned = False

    def feed_line(self, line: str) -> None:
        clean = _ANSI_RE.sub("", line).strip()
        if not clean:
            return
        matched = next((t for t in _STALL_WATCH_TARGETS if t in clean), None)
        if matched:
            if matched != self.active_stage:
                self.active_stage = matched
                self.active_since = time.monotonic()
                self.warned = False
        elif self.active_stage is not None:
            self.active_stage = None
            self.warned = False

    def tick(self) -> None:
        if self.active_stage and not self.warned and (time.monotonic() - self.active_since) >= self.timeout_sec:
            self.warned = True
            print(
                f"\n[!] Stuck at '{self.active_stage}' for 5s — briefly unplug the Lightning cable for ~1s and plug it back in! (bu aşamada takıldıysan kabloyu çıkar tak yap)",
                flush=True,
            )

_DETECTED_CPID = ""
_DETECTED_ECID_DEC = ""
_DEBUG_PONGO = os.environ.get("YIGITZRA1N_DEBUG_PONGO", "") == "1"
_SHOW_HWINIT_OUTPUT = False
_PONGO_LOG_PATH = BUILD_DIR / "pongo_session.log"

def _log_pongo(text: str) -> None:
    try:
        _PONGO_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with _PONGO_LOG_PATH.open("a", encoding="utf-8", errors="replace") as f:
            f.write(text)
    except Exception:
        pass

def _is_important_pongo_line(ln: str) -> bool:
    if _DEBUG_PONGO:
        return True
    if _SHOW_HWINIT_OUTPUT and ln.startswith("[HWINIT]"):
        return True
    low = ln.lower()
    if any(k in low for k in ("error:", "[boothash] error", "[ssv] warning", "panic", "fatal", "failed", "missing patch")):
        return True
    return False

def _parse_ecid_dec(val: str) -> str:
    s = (val or "").strip()
    if not s:
        return ""
    try:
        return str(int(s, 16) if s.lower().startswith("0x") else int(s))
    except ValueError:
        return ""

def _normalize_boot_hash(val: str) -> str:
    s = (val or "").strip().upper()
    if len(s) == 40 and all(c in "0123456789ABCDEF" for c in s):
        return s
    return ""

def _pick_device_file(directory: Path, patterns: list[str], ecid_dec: str = "") -> Path:
    if ecid_dec:
        for pat in patterns:
            cands = sorted(directory.glob(f"{ecid_dec}-{pat}"), key=lambda p: p.stat().st_mtime, reverse=True)
            if cands:
                return cands[0]
    for pat in patterns:
        cands = sorted(directory.glob(pat), key=lambda p: p.stat().st_mtime, reverse=True)
        if cands:
            return cands[0]
    return Path("")

def check_and_pwn_dfu(force: bool = False) -> None:
    global _DETECTED_CPID, _DETECTED_ECID_DEC
    irec = find_irecovery()
    r = subprocess.run([irec, "-q"], capture_output=True, text=True)
    out = r.stdout + r.stderr
    if "MODE: DFU" not in out:
        raise RuntimeError(f"{out.strip()}\nDevice is not in DFU mode.")

    low = out.lower()
    bdid = ""
    cpid = ""
    ecid_raw = ""
    srtg = ""
    for line in low.splitlines():
        if line.startswith("bdid:"):
            bdid = line.split(":", 1)[1].strip()
        elif line.startswith("cpid:"):
            cpid = line.split(":", 1)[1].strip()
        elif line.startswith("ecid:"):
            ecid_raw = line.split(":", 1)[1].strip()
        elif line.startswith("srtg:"):
            srtg = line.split(":", 1)[1].strip()
    if cpid:
        _DETECTED_CPID = cpid
    ecid_dec = _parse_ecid_dec(ecid_raw)
    if ecid_dec:
        _DETECTED_ECID_DEC = ecid_dec
    target_model = os.environ.get("YIGITZRA1N_TARGET_MODEL", "n71").strip().lower()
    expect_bdid = "0x06" if target_model == "n66" else "0x04"
    if ("cpid: 0x8003" in low or "cpid: 0x8000" in low) and bdid and bdid != expect_bdid:
        if bdid == "0x06":
            raise RuntimeError(
                "iPhone 6s Plus (BDID 0x06 / N66AP-N66mAP) detected while target is iPhone 6s; re-run with '--target n66_ios16' (or '--target auto')."
            )
        if bdid == "0x04":
            raise RuntimeError(
                "iPhone 6s (BDID 0x04 / N71AP-N71mAP) detected while target is iPhone 6s Plus; re-run with '--target n71_ios16' (or '--target auto')."
            )
        if bdid == "0x02":
            raise RuntimeError(
                "iPhone SE (1st gen / BDID 0x02) is NOT supported; supported A9 targets are iPhone 6s (0x04) and iPhone 6s Plus (0x06)."
            )
        raise RuntimeError(
            f"Unsupported A9 board BDID {bdid}; expected {expect_bdid}."
        )
    if cpid == "0x8010" or srtg.lower().startswith("iboot-2696"):
        raise RuntimeError(
            f"{out.strip()}\n"
            "A10 device detected (CPID 0x8010 / iPhone 7 or 7 Plus).\n"
            "This A9 helper only supports iPhone 6s / 6s Plus (CPID 0x8000 / 0x8003). "
            "Pass --target d111_ios18 (or d101_ios18 / d11_ios18 / d10_ios18) for supported A10 commands."
        )
    if "cpid: 0x8000" in low:
        board_label = "N66AP" if target_model == "n66" else "N71AP"
        print(
            f"[+] Samsung A9 (CPID 0x8000 / {board_label}) detected.",
            flush=True,
        )
    if "pwnd: yolo" in low:
        print("[*] Device is already in pwnDFU mode.", flush=True)
        return
    if "iboot-2234" not in low:
        if srtg in ("", "n/a"):
            raise RuntimeError(
                f"{out.strip()}\n"
                "Soft-DFU / stage-2 DFU detected (SRTG: N/A) — this is not a clean SecureROM DFU state.\n"
                "Expected clean SecureROM DFU (iBoot-2234...).\n"
                "To re-enter clean DFU:\n"
                "  1) Connect directly to a USB-A port (no USB hub, adapter, or VM).\n"
                "  2) Hold Power + Home for ~10s to force-reboot out of soft-DFU.\n"
                "  3) As soon as the screen goes black, release Power after 3s while keeping Home held for ~10s.\n"
                "  4) Re-run once the device reports SRTG: [iBoot-2234...]."
            )
        raise RuntimeError(
            f"{out.strip()}\n"
            f"Unexpected SecureROM version (SRTG: {srtg}). Expected clean SecureROM DFU (iBoot-2234...)."
        )

    print("[*] Putting device into pwnDFU mode...", flush=True)
    last_rc = 0
    for attempt in range(1, 3):
        time.sleep(0.4 if attempt == 1 else 1.0)
        master_fd, slave_fd = pty.openpty()
        p = subprocess.Popen(
            [str(ENGINE_DIR / "bin/engine_helper"), "-D"],
            cwd=str(ENGINE_DIR),
            stdin=subprocess.DEVNULL, stdout=slave_fd, stderr=slave_fd, close_fds=True,
        )
        os.close(slave_fd)
        watcher = _EngineStallWatcher()
        line_buf = ""
        aborted_recovery = False
        try:
            while True:
                r_fd, _, _ = select.select([master_fd], [], [], 0.25)
                watcher.tick()
                if not r_fd:
                    if p.poll() is not None:
                        break
                    continue
                try:
                    chunk = os.read(master_fd, 4096)
                except OSError as e:
                    if e.errno == errno.EIO:
                        break
                    raise
                if not chunk:
                    break
                txt = chunk.decode("utf-8", errors="replace")
                _log_pongo(txt)
                if _DEBUG_PONGO:
                    sys.stdout.write(txt)
                    sys.stdout.flush()
                line_buf = (line_buf + _ANSI_RE.sub("", txt))[-4096:]
                if any(m in line_buf for m in ("# DFU helper", "Ready? Process will start", "Found recovery mode device")):
                    aborted_recovery = True
                    try:
                        p.terminate()
                    except Exception:
                        pass
                    break
                parts = [pt.strip() for pt in re.split(r"[\r\n]+", line_buf) if pt.strip()]
                if parts:
                    watcher.feed_line(parts[-1])
        finally:
            os.close(master_fd)
            if aborted_recovery and p.poll() is None:
                try:
                    p.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    p.kill()
            p.wait()
        last_rc = 42 if aborted_recovery else p.returncode
        if last_rc == 0:
            print("[+] pwnDFU ready.", flush=True)
            time.sleep(0.6)
            return
        if attempt == 1:
            print(f"[!] pwnDFU attempt 1 failed (rc={last_rc}); retrying...", flush=True)
    raise RuntimeError(f"pwnDFU helper failed (rc={last_rc}). See {_PONGO_LOG_PATH} for details.")

def enter_pongo(ipsw_dir: Path, block_path: Path, ssh_ramdisk: bool = False) -> None:
    env = os.environ.copy()
    if platform.system() == "Darwin" and FAST_DNS.is_file():
        env["DYLD_INSERT_LIBRARIES"] = str(FAST_DNS)
    blk_flag = "--load-shcblock" if "shcblock" in block_path.name.lower() else "--load-pteblock"
    if ssh_ramdisk:
        ramdisk_bin = ENGINE_DIR / "bin/engine_ramdisk"
        engine_bin = ramdisk_bin if ramdisk_bin.is_file() else (ENGINE_DIR / "bin/engine_restore")
    else:
        engine_bin = ENGINE_DIR / "bin/engine_boot"
    cmd = [
        str(engine_bin),
        "-y", "-z", "-o", "--allow-unsupport",
        blk_flag, str(block_path),
        str(ipsw_dir),
    ]

    print("[*] Uploading bootchain and waiting for PongoOS...", flush=True)
    master_fd, slave_fd = pty.openpty()
    proc = subprocess.Popen(
        cmd, cwd=str(ENGINE_DIR), env=env,
        stdin=slave_fd, stdout=slave_fd, stderr=slave_fd,
        close_fds=True,
    )
    os.close(slave_fd)

    stopped_cleanly = False
    buf = ""
    recent_lines = []
    watcher = _EngineStallWatcher()
    try:
        while True:
            r, _, _ = select.select([master_fd], [], [], 0.25)
            watcher.tick()
            if not r:
                if proc.poll() is not None:
                    break
                continue
            try:
                chunk = os.read(master_fd, 4096)
            except OSError as e:
                if e.errno == errno.EIO:
                    break
                raise
            if not chunk:
                break
            text = _ANSI_RE.sub("", chunk.decode("utf-8", errors="replace")).replace("\r\n", "\n").replace("\r", "\n")
            _log_pongo(text)
            buf += text
            while "\n" in buf:
                line, buf = buf.split("\n", 1)
                stripped = line.strip()
                if stripped:
                    recent_lines.append(stripped)
                    if len(recent_lines) > 25:
                        recent_lines.pop(0)
                    watcher.feed_line(stripped)
                if "Found PongoOS device" in line:
                    print("[+] Bootchain loaded — PongoOS ready.", flush=True)
                    proc.send_signal(signal.SIGKILL)
                    stopped_cleanly = True
                    break
                if any(t in line for t in _STALL_WATCH_TARGETS):
                    msg = re.sub(r"^\[[^\]]+\]\s*<Log>\s*", "", stripped)
                    print(f"  [*] {msg} (bu aşamada takıldıysan kabloyu çıkar tak yap)", flush=True)
                elif _DEBUG_PONGO and any(k in line for k in ("Sending", "Entering", "Error", "ERROR", "Failed", "Unable", "FATAL")):
                    print("  [stage] " + stripped, flush=True)
                elif any(k in line for k in ("Error", "ERROR", "Failed", "Unable", "FATAL")):
                    print("  [!] " + stripped, flush=True)
            if not stopped_cleanly and buf.strip():
                watcher.feed_line(buf.strip())
            if stopped_cleanly:
                break
    finally:
        os.close(master_fd)
        if proc.poll() is None:
            proc.kill()
        proc.wait()

    if not stopped_cleanly:
        tail = "\n".join("  " + ln for ln in recent_lines[-20:])
        raise RuntimeError(
            "Bootchain did not reach PongoOS. Re-enter DFU mode (if stuck on Checkmate? or Sending pongo image, replug USB for 1s / bu aşamada takıldıysan kabloyu çıkar tak yap) and retry.\n"
            f"Last engine output:\n{tail}"
        )
    time.sleep(0.8)

def _open_pongo_vid_pid(libusb, ctx) -> tuple[ctypes.c_void_p | None, int]:
    devs = ctypes.POINTER(ctypes.c_void_p)()
    cnt = libusb.libusb_get_device_list(ctx, ctypes.byref(devs))
    if cnt < 0:
        return None, int(cnt)
    last_err = 0
    handle = ctypes.c_void_p()
    desc = ctypes.create_string_buffer(18)
    try:
        for i in range(cnt):
            dev = devs[i]
            if not dev:
                continue
            if libusb.libusb_get_device_descriptor(dev, desc) != 0:
                continue
            d_vid, d_pid = struct.unpack_from("<HH", desc.raw, 8)
            if d_vid == 0x05AC and d_pid == 0x4141:
                rc = libusb.libusb_open(dev, ctypes.byref(handle))
                if rc == 0 and handle.value:
                    return handle, 0
                last_err = rc
    finally:
        libusb.libusb_free_device_list(devs, 1)
    return None, last_err

def open_pongo(libusb, timeout_sec: float = 20.0):
    ctx = ctypes.c_void_p()
    rc = libusb.libusb_init(ctypes.byref(ctx))
    if rc != 0:
        raise RuntimeError(f"libusb_init failed: {rc}")
    last_err = 0
    last_claim_err = 0
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        dev, err = _open_pongo_vid_pid(libusb, ctx)
        if err != 0:
            last_err = err
        if err == -3:
            libusb.libusb_exit(ctx)
            raise RuntimeError("Permission denied opening PongoOS USB (0x05ac:0x4141). Install /etc/udev/rules.d/70-yigitzra1n.rules or run with sudo.")
        if dev:
            try:
                libusb.libusb_set_auto_detach_kernel_driver(dev, 1)
            except Exception:
                pass
            crc = libusb.libusb_claim_interface(dev, 0)
            if crc == 0:
                return ctx, dev
            last_claim_err = crc
            libusb.libusb_close(dev)
        time.sleep(0.3)
    libusb.libusb_exit(ctx)
    detail = ""
    if last_claim_err == -6:
        detail = " (interface busy: another process/GUI holds USB interface 0)"
    elif last_claim_err:
        detail = f" (claim_interface rc={last_claim_err})"
    elif last_err:
        detail = f" (libusb_open rc={last_err})"
    raise RuntimeError(f"Could not open PongoOS USB device (0x05ac:0x4141){detail}.")

def close_pongo(libusb, ctx, dev) -> None:
    try:
        libusb.libusb_release_interface(dev, 0)
    except Exception:
        pass
    libusb.libusb_close(dev)
    libusb.libusb_exit(ctx)

def pongo_drain(libusb, dev, timeout_sec: float = 30.0) -> None:
    in_prog = ctypes.create_string_buffer(1)
    stdout_buf = ctypes.create_string_buffer(4096)
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        rc = -1
        for _try in range(3):
            rc = libusb.libusb_control_transfer(dev, 0xA1, 2, 0, 0, in_prog, 1, 5000)
            if rc >= 0 or rc not in (-7, -1):
                break
            time.sleep(0.15)
        if rc < 0:
            raise RuntimeError(f"Pongo status transfer failed: {rc}")
        r2 = libusb.libusb_control_transfer(dev, 0xA1, 1, 0, 0, stdout_buf, 4096, 5000)
        if r2 > 0:
            txt = stdout_buf.raw[:r2].decode("utf-8", errors="replace")
            _log_pongo(txt)
            for ln in txt.splitlines():
                s = ln.strip()
                if s and _is_important_pongo_line(s):
                    print(f"  [pongo] {s}", flush=True)
        if in_prog.raw[0] == 0:
            libusb.libusb_control_transfer(dev, 0x21, 4, 0xFFFF, 0, None, 0, 5000)
            return
        time.sleep(0.05)
    raise RuntimeError(f"Pongo status drain timed out after {int(timeout_sec)}s")

def pongo_upload(libusb, dev, name: str, data: bytes) -> None:
    pongo_drain(libusb, dev)
    if _DEBUG_PONGO:
        print(f"[*] Uploading {name} ({len(data)} B)...", flush=True)
    sz_buf = ctypes.create_string_buffer(struct.pack("<I", len(data)), 4)
    rc = -1
    for _try in range(3):
        rc = libusb.libusb_control_transfer(dev, 0x21, 1, 0, 0, sz_buf, 4, 5000)
        if rc >= 0 or rc not in (-7, -1):
            break
        time.sleep(0.15)
    if rc < 0:
        raise RuntimeError(f"Pongo bulk setup failed ({name}): {rc}")
    buf = ctypes.create_string_buffer(data, len(data))
    xfer = ctypes.c_int(0)
    rc = libusb.libusb_bulk_transfer(dev, 0x02, buf, len(data), ctypes.byref(xfer), 30000)
    if rc in (-7, -1) and xfer.value == 0:
        time.sleep(0.15)
        rc = libusb.libusb_bulk_transfer(dev, 0x02, buf, len(data), ctypes.byref(xfer), 30000)
    if rc != 0 or xfer.value != len(data):
        raise RuntimeError(f"Pongo bulk transfer failed ({name}): rc={rc} xfer={xfer.value}")

def pongo_cmd(libusb, dev, cmd_str: str, wait_after: bool = True) -> None:
    pongo_drain(libusb, dev)
    raw = (cmd_str + "\n").encode("ascii")
    buf = ctypes.create_string_buffer(raw, len(raw))
    rc = libusb.libusb_control_transfer(dev, 0x21, 3, 0, 0, buf, len(raw), 5000)
    if rc < 0 and not cmd_str.startswith("boot"):
        raise RuntimeError(f"Pongo command failed ({cmd_str}): {rc}")
    if wait_after:
        time.sleep(0.15)
        pongo_drain(libusb, dev)

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ssh-ramdisk", action="store_true", help="Boot the maintenance SSH RamDisk (rd=md0) instead of NAND.")
    ap.add_argument("--ipsw-dir", default="", help="Override hybrid IPSW or SSH RamDisk staging directory.")
    ap.add_argument("--block", default="", help="Path to device boot block (.bin).")
    ap.add_argument("--boot-args", default="", help="Override kernel boot-args.")
    ap.add_argument("--quiet", action="store_true", help="Disable verbose kernel console (-v, default).")
    ap.add_argument("--verbose", action="store_true", help="Enable verbose kernel console (-v).")
    ap.add_argument("--read-only", action="store_true", help="Read hardware registers only (hwinit read).")
    ap.add_argument("--no-boot", action="store_true", help="Stop inside PongoOS after hwinit.")
    ap.add_argument("--already-pongo", action="store_true", help="Device is already in PongoOS (0x4141).")
    ap.add_argument("--post-sep", action="store_true", help="SEP already loaded via engine_helper -T -X; use built-in xargs without reloading mod_9.")
    ap.add_argument("--ibec-sep", action="store_true", help="Enter PongoOS via iBSS/iBEC (no NAND iBoot dependency) and initialize SEP in PongoOS.")
    ap.add_argument("--sep-img4", default="", help="Path to signed-SEP.img4 for --ibec-sep.")
    ap.add_argument("--sep-im4p", default="", help="Path to target SEP .im4p payload for --ibec-sep.")
    ap.add_argument("--boot-manifest-hash", default="", help="Override /chosen/boot-manifest-hash (40-char hex Preboot UUID) in PongoOS.")
    ap.add_argument("--ecid", default="", help="Target device decimal ECID for selecting per-device artifacts.")
    ap.add_argument("--skip-load", action="store_true", help="Skip uploading hw_init_probe.bin.")
    ap.add_argument("--skip-ssv", action="store_true", help="Disable APFS SSV in RAM and mount livefs R/W instead of sealed snapshot.")
    ap.add_argument("--force", action="store_true", help="Allow unexpected/unsupported CPID.")
    ap.add_argument("--debug-pongo", action="store_true", help="Print raw PongoOS and pwnDFU console output.")
    argv = ["--skip-ssv" if a == "-skip-ssv" else a for a in sys.argv[1:]]
    args = ap.parse_args(argv)

    global _DEBUG_PONGO, _SHOW_HWINIT_OUTPUT
    if args.debug_pongo:
        _DEBUG_PONGO = True
    _SHOW_HWINIT_OUTPUT = bool(args.read_only)

    libusb = load_libusb()
    if args.ipsw_dir:
        ipsw_dir = Path(args.ipsw_dir)
    else:
        target_model = os.environ.get("YIGITZRA1N_TARGET_MODEL", "n71").strip().lower()
        base_build = (BUILD_DIR / "n66_ios16") if target_model == "n66" else BUILD_DIR
        ipsw_dir = base_build / ("ssh_ramdisk_ipsw" if args.ssh_ramdisk else "hybrid_ipsw")

    is_verbose = args.verbose and not args.quiet
    default_args = DEFAULT_BOOTARGS_VERBOSE if is_verbose else DEFAULT_BOOTARGS_QUIET
    boot_args = args.boot_args or (SSH_RAMDISK_BOOTARGS if args.ssh_ramdisk else default_args)

    ecid_dec = _parse_ecid_dec(args.ecid) or _parse_ecid_dec(os.environ.get("YIGITZRA1N_DEVICE_ECID_DEC", ""))

    if not args.already_pongo:
        ensure_local_server()
        check_and_pwn_dfu(force=args.force)
        if _DETECTED_ECID_DEC:
            ecid_dec = _DETECTED_ECID_DEC
        if args.block:
            block_path = Path(args.block)
        else:
            block_path = _pick_device_file(ENGINE_DIR / "block", ["*pteblock*.bin", "*shcblock*.bin", "*.bin"], ecid_dec)
            if not block_path.is_file():
                block_path = _pick_device_file(
                    ENGINE_DIR / "block" / "archive",
                    ["*pteblock*.prerestore", "*shcblock*.prerestore", "*.prerestore"],
                    ecid_dec,
                )
            if not block_path.is_file():
                block_path = find_block_file("")
        if args.ibec_sep and "pteblock" in block_path.name.lower():
            shc_cand = _pick_device_file(ENGINE_DIR / "block", ["*current-shcblock*.bin", "*shcblock*.bin"], ecid_dec)
            if not shc_cand.is_file():
                shc_cand = _pick_device_file(ENGINE_DIR / "block" / "archive", ["*shcblock*.prerestore"], ecid_dec)
            if shc_cand.is_file():
                block_path = shc_cand
        enter_pongo(ipsw_dir, block_path, ssh_ramdisk=args.ssh_ramdisk)

    ctx, dev = open_pongo(libusb, 20.0)
    try:
        print("[*] Connected to PongoOS (0x05ac:0x4141).", flush=True)
        pongo_drain(libusb, dev)

        is_samsung = (_DETECTED_CPID == "0x8000") or (os.environ.get("YIGITZRA1N_DEVICE_SOC") == "samsung_0x8000")
        explicit_boot_hash = _normalize_boot_hash(args.boot_manifest_hash or os.environ.get("YIGITZRA1N_BOOT_MANIFEST_HASH", ""))
        boot_manifest_hash = explicit_boot_hash
        if not boot_manifest_hash and args.ibec_sep:
            hash_file = _pick_device_file(ENGINE_DIR / "image4", ["*boot-manifest-hash.hex"], ecid_dec)
            if hash_file.is_file():
                boot_manifest_hash = _normalize_boot_hash(hash_file.read_text(errors="ignore"))

        ibec_sep_loaded = False
        if args.ibec_sep and not args.ssh_ramdisk:
            img4_dir = ENGINE_DIR / "image4"
            sep_img4_path = Path(args.sep_img4) if args.sep_img4 else _pick_device_file(img4_dir, ["*-signed-SEP.img4"], ecid_dec)
            sep_im4p_path = Path(args.sep_im4p) if args.sep_im4p else _pick_device_file(img4_dir, ["*-SEP.im4p"], ecid_dec)
            if not sep_im4p_path.is_file():
                is_n66_target = os.environ.get("YIGITZRA1N_TARGET_MODEL", "n71").strip().lower() == "n66"
                s_sam = "n66" if is_n66_target else "n71"
                s_tsmc = "n66m" if is_n66_target else "n71m"
                sep_order = (
                    (
                        ipsw_dir / f"Firmware/all_flash/sep-firmware.{s_sam}.RELEASE.im4p",
                        ipsw_dir / f"Firmware/all_flash/sep-firmware.{s_tsmc}.RELEASE.im4p",
                    )
                    if is_samsung
                    else (
                        ipsw_dir / f"Firmware/all_flash/sep-firmware.{s_tsmc}.RELEASE.im4p",
                        ipsw_dir / f"Firmware/all_flash/sep-firmware.{s_sam}.RELEASE.im4p",
                    )
                )
                for cand in sep_order:
                    if cand.is_file():
                        sep_im4p_path = cand
                        break
            blk_for_sep = Path(args.block) if args.block else _pick_device_file(
                ENGINE_DIR / "block", ["*current-shcblock*.bin", "*shcblock*.bin"], ecid_dec
            )
            if not blk_for_sep.is_file() or "pteblock" in blk_for_sep.name.lower():
                shc_cand = _pick_device_file(ENGINE_DIR / "block", ["*current-shcblock*.bin", "*shcblock*.bin"], ecid_dec)
                if not shc_cand.is_file():
                    shc_cand = _pick_device_file(ENGINE_DIR / "block" / "archive", ["*shcblock*.prerestore"], ecid_dec)
                if shc_cand.is_file():
                    blk_for_sep = shc_cand
            if not (sep_img4_path.is_file() and sep_im4p_path.is_file() and blk_for_sep.is_file()):
                raise FileNotFoundError(
                    f"Missing --ibec-sep artifacts: blk={blk_for_sep}, img4={sep_img4_path}, im4p={sep_im4p_path}"
                )
            if "pteblock" in blk_for_sep.name.lower():
                raise RuntimeError(
                    f"--ibec-sep requires an shcblock2.bin (got pteblock '{blk_for_sep.name}'); re-run install STEP 1 or restore shcblock from build/engine/block/archive."
                )
            import pyimg4

            sep_img = pyimg4.IMG4(sep_img4_path.read_bytes())
            manifest_bytes = sep_img.im4m.output()
            manifest_hash = hashlib.sha1(manifest_bytes).digest()
            if boot_manifest_hash and not explicit_boot_hash and boot_manifest_hash == manifest_hash.hex().upper():
                print(
                    "[WARN] Cached boot-manifest-hash matches signed-SEP IM4M (not Preboot active UUID); ignoring stale hash.",
                    flush=True,
                )
                boot_manifest_hash = ""
            sep_img.im4p.fourcc = "rsep"
            rsep_bytes = sep_img.output()

            print(f"[*] Initializing SEP in PongoOS via iBSS/iBEC ({blk_for_sep.name})...", flush=True)
            pongo_upload(libusb, dev, "sep_racer (mod_9.bin)", ORIG_SEP.read_bytes())
            pongo_cmd(libusb, dev, "modload")
            pongo_upload(libusb, dev, "ApImg4Ticket (IM4M)", manifest_bytes)
            pongo_cmd(libusb, dev, "sep manifest")
            pongo_upload(libusb, dev, "ApImg4TicketHash (SHA-1)", manifest_hash)
            pongo_cmd(libusb, dev, "sep hash")
            pongo_upload(libusb, dev, f"sepfw ({sep_img4_path.name}, rsep)", rsep_bytes)
            pongo_cmd(libusb, dev, "sep sepfw")
            pongo_upload(libusb, dev, f"payload ({sep_im4p_path.name})", sep_im4p_path.read_bytes())
            pongo_cmd(libusb, dev, "sep payload")
            pongo_upload(libusb, dev, f"shcblock ({blk_for_sep.name})", blk_for_sep.read_bytes())
            pongo_cmd(libusb, dev, "sep shcload")
            pongo_cmd(libusb, dev, "sep sep_flag 7")
            pongo_cmd(libusb, dev, "sep pwn")
            ibec_sep_loaded = True

        if not args.skip_load:
            pongo_upload(libusb, dev, "hw_init_probe.bin", HWINIT_MOD.read_bytes())
            pongo_cmd(libusb, dev, "modload")

        if not args.ssh_ramdisk and not args.skip_load:
            if boot_manifest_hash:
                print(f"[*] Overriding /chosen/boot-manifest-hash -> {boot_manifest_hash} (Preboot match)...", flush=True)
                pongo_cmd(libusb, dev, f"boothash {boot_manifest_hash}")
            elif args.ibec_sep:
                print(
                    "[WARN] No saved Preboot boot-manifest-hash found for --ibec-sep! "
                    "seputil/mount-phase-1 may fail with missing /private/preboot/<hash>. "
                    "Run './yigitzra1n.sh fetch-preboot' once or pass --boot-manifest-hash <40hex>.",
                    flush=True,
                )
                pongo_cmd(libusb, dev, "boothash")

        pongo_cmd(libusb, dev, "bootlogo")
        if not args.ssh_ramdisk:
            pongo_cmd(libusb, dev, "hwinit read" if args.read_only else "hwinit enable")

        if args.no_boot:
            print("[+] --no-boot active; leaving device in PongoOS.", flush=True)
            return

        print("[*] Loading kernel patchfinder & framebuffer...", flush=True)
        if args.post_sep:
            pongo_cmd(libusb, dev, f"xargs {boot_args}")
        elif ibec_sep_loaded:
            pongo_cmd(libusb, dev, f"sep xargsadd {boot_args}")
        else:
            pongo_upload(libusb, dev, "boot_args_mod", ORIG_SEP.read_bytes())
            pongo_cmd(libusb, dev, "modload")
            pongo_cmd(libusb, dev, f"sep xargsadd {boot_args}")

        pongo_upload(libusb, dev, "kpf_mod", ORIG_KPF.read_bytes())
        pongo_cmd(libusb, dev, "modload")
        pongo_cmd(libusb, dev, "tethered_flags 1")
        pongo_cmd(libusb, dev, "kpf-tethered")
        if not args.ssh_ramdisk and not args.skip_load:
            if args.skip_ssv:
                print("[*] SSV mode: DISABLED (default livefs R/W enabled).", flush=True)
                pongo_cmd(libusb, dev, "ssv skip")
            else:
                print("[*] SSV mode: ENABLED (--sealed-ssv -> sealed snapshot).", flush=True)
                pongo_cmd(libusb, dev, "ssv enable")
        pongo_cmd(libusb, dev, "xfb")
        pongo_cmd(libusb, dev, "bootux", wait_after=False)
        if args.ssh_ramdisk:
            print("[+] SSH RamDisk boot started! Connect via USB: iproxy 2222 22 && ssh root@127.0.0.1 -p 2222", flush=True)
        else:
            print("[+] Boot command sent! iPhone 6s is booting into iOS 16.7.16.", flush=True)
    finally:
        close_pongo(libusb, ctx, dev)

if __name__ == "__main__":
    main()

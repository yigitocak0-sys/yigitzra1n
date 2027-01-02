#!/usr/bin/env python3
from __future__ import annotations
import argparse
import atexit
import ctypes
import ctypes.util
import hashlib
import os
import re
import select
import shutil
import signal
import struct
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import a10_host

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
V5_ROOT = os.path.dirname(os.path.dirname(BASE))
V5_BUILD = os.path.join(V5_ROOT, "build", "d111_ios18")
DEPS_ROOT = os.environ.get("YIGITZRA1N_A10_DEPS") or os.path.join(V5_BUILD, "deps")
TOOLS = os.path.join(DEPS_ROOT, "boot_tools")
BIN = os.path.join(TOOLS, "bin")

IRECOVERY = a10_host.find_host_bin("irecovery") or os.path.join(BIN, "irecovery")
OPENRA1N = a10_host.find_host_bin("openra1n") or os.path.join(BIN, "openra1n")
TURDUSRA1N = a10_host.find_host_bin("turdusra1n") or os.path.join(BIN, "turdusra1n")
GASTER = os.path.join(BIN, "gaster")
PALERA1N = os.path.join(TOOLS, "palera1n")
PONGO_BIN = os.path.join(TOOLS, "Pongo.bin")
SEP_RACER = os.path.join(TOOLS, "sep_racer")
KPF_PONGO = os.path.join(TOOLS, "checkra1n-kpf-pongo")
PALERA1N_RD = os.path.join(TOOLS, "ramdisk.dmg")
BINPACK_DMG = os.environ.get("YGR_BINPACK_DMG") or os.path.join(V5_BUILD, "ygr_binpack.dmg")
A10_BOOTLOGO_MOD = os.environ.get("YGR_A10_BOOTLOGO_MOD") or os.path.join(V5_BUILD, "compiled", "ygr_a10_bootlogo.bin")
if not os.path.isfile(A10_BOOTLOGO_MOD):
    _ios26_bl = os.path.join(V5_ROOT, "build", "d111_ios26", "compiled", "ygr_a10_bootlogo.bin")
    if os.path.isfile(_ios26_bl):
        A10_BOOTLOGO_MOD = _ios26_bl
MAC_BIN = os.path.join(V5_ROOT, "tools", "host_bin", "macos-universal")
LIBUSB_PATH = os.path.join(MAC_BIN, "libusb-1.0.dylib") if a10_host.IS_MACOS else ""
if a10_host.IS_MACOS and not os.path.isfile(LIBUSB_PATH):
    LIBUSB_PATH = os.path.join(BIN, "libusb-1.0.dylib")

P1_FLAGS = os.environ.get("YGR_P1_FLAGS") or "0x4000001"
P1_RAMDISK_FLAGS = os.environ.get("YGR_P1_RAMDISK_FLAGS") or "0x4000000"
DEFAULT_BOOT_ARGS = "wdt=-1 wlan.factory=1"
VERBOSE_BOOT_ARGS = "-v wdt=-1 wlan.factory=1"
SPLIT_BOOT_ARGS = "rd=md0 wdt=-1"

BOOT_LOG_PATH = os.path.join(V5_ROOT, "build", ".tmp", "a10_boot.log")
_ACTIVE_SUBPROCS: set[subprocess.Popen] = set()
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_STOPPED_LINUX_SERVICES: list[str] = []
_ORIG_USB_AUTOSUSPEND: str | None = None
_LINUX_USB_GUARD_ACTIVE = False

def _strip_ansi(s: str) -> str:
    return _ANSI_RE.sub("", s or "")

def _prepare_linux_usb_env() -> None:
    global _ORIG_USB_AUTOSUSPEND, _LINUX_USB_GUARD_ACTIVE
    if not a10_host.IS_LINUX or _LINUX_USB_GUARD_ACTIVE:
        return
    _LINUX_USB_GUARD_ACTIVE = True
    is_root = hasattr(os, "geteuid") and os.geteuid() == 0
    cand_services = ("fwupd", "fwupd-refresh.timer", "ModemManager", "usbmuxd")
    active = []
    if shutil.which("systemctl"):
        for svc in cand_services:
            try:
                r = subprocess.run(["systemctl", "is-active", "--quiet", svc], timeout=3.0)
                if r.returncode == 0:
                    active.append(svc)
            except Exception:
                pass
    if active:
        if is_root:
            stopped = []
            for svc in active:
                try:
                    r = subprocess.run(["systemctl", "stop", svc], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8.0)
                    if r.returncode == 0:
                        stopped.append(svc)
                except Exception:
                    pass
            if stopped:
                _STOPPED_LINUX_SERVICES.extend(stopped)
                print(f"[*] Linux USB guard: paused conflicting service(s) ({', '.join(stopped)}) — will restore on exit.", flush=True)
        else:
            print(f"[!] Linux USB warning: active service(s) may interfere with DFU/checkm8 ({', '.join(active)}).", flush=True)
            print(f"    Run: sudo systemctl stop {' '.join(active)}", flush=True)
    as_path = "/sys/module/usbcore/parameters/autosuspend"
    if os.path.isfile(as_path):
        try:
            cur = open(as_path, "r", encoding="ascii", errors="ignore").read().strip()
            if cur != "-1":
                if is_root:
                    _ORIG_USB_AUTOSUSPEND = cur
                    with open(as_path, "w", encoding="ascii") as af:
                        af.write("-1\n")
                    print(f"[*] Linux USB guard: set usbcore.autosuspend=-1 (was {cur}).", flush=True)
                else:
                    print(f"[!] Linux USB warning: usbcore.autosuspend={cur} (recommended: -1).", flush=True)
        except Exception:
            pass

def _restore_linux_usb_env() -> None:
    global _ORIG_USB_AUTOSUSPEND, _LINUX_USB_GUARD_ACTIVE
    if not _LINUX_USB_GUARD_ACTIVE:
        return
    _LINUX_USB_GUARD_ACTIVE = False
    if _ORIG_USB_AUTOSUSPEND is not None:
        as_path = "/sys/module/usbcore/parameters/autosuspend"
        try:
            with open(as_path, "w", encoding="ascii") as af:
                af.write(_ORIG_USB_AUTOSUSPEND + "\n")
        except Exception:
            pass
        _ORIG_USB_AUTOSUSPEND = None
    if _STOPPED_LINUX_SERVICES and shutil.which("systemctl"):
        svcs = list(_STOPPED_LINUX_SERVICES)
        _STOPPED_LINUX_SERVICES.clear()
        restarted_mux = False
        for svc in reversed(svcs):
            try:
                subprocess.run(["systemctl", "start", svc], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8.0)
                if svc == "usbmuxd":
                    restarted_mux = True
            except Exception:
                pass
        if restarted_mux:
            deadline = time.monotonic() + 4.0
            while time.monotonic() < deadline:
                if os.path.exists("/var/run/usbmuxd"):
                    import socket as _sock
                    try:
                        with _sock.socket(_sock.AF_UNIX, _sock.SOCK_STREAM) as _s:
                            _s.settimeout(0.5)
                            _s.connect("/var/run/usbmuxd")
                        break
                    except OSError:
                        pass
                time.sleep(0.1)

def _script_sha8() -> str:
    try:
        with open(__file__, "rb") as _sf:
            return hashlib.sha256(_sf.read()).hexdigest()[:8]
    except Exception:
        return "unknown"

def _log_raw(text: str) -> None:
    try:
        os.makedirs(os.path.dirname(BOOT_LOG_PATH), exist_ok=True)
        with open(BOOT_LOG_PATH, "a", encoding="utf-8", errors="replace") as lf:
            lf.write(text)
            if not text.endswith("\n"):
                lf.write("\n")
    except Exception:
        pass

def _kill_proc_tree(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass

def _cleanup_active_subprocs() -> None:
    for proc in list(_ACTIVE_SUBPROCS):
        _kill_proc_tree(proc)
        _ACTIVE_SUBPROCS.discard(proc)

def _on_signal(signum, _frame) -> None:
    _cleanup_active_subprocs()
    _cleanup_stale_checkra1n()
    _restore_linux_usb_env()
    raise SystemExit(128 + signum)

atexit.register(_cleanup_active_subprocs)
atexit.register(_restore_linux_usb_env)
for _sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
    try:
        signal.signal(_sig, _on_signal)
    except Exception:
        pass

def _cleanup_stale_checkra1n() -> None:
    try:
        subprocess.run(["pkill", "-9", "-f", "/build/\\.tmp/checkra1n\\."], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2.0)
    except Exception:
        pass

def _cleanup_stale_boot_procs() -> None:
    _cleanup_stale_checkra1n()
    for pat in (
        re.escape(OPENRA1N) + r"[[:space:]]+" + re.escape(PONGO_BIN),
        re.escape(PALERA1N) + r"[[:space:]]+-",
    ):
        if not pat.strip():
            continue
        try:
            subprocess.run(["pkill", "-9", "-f", pat], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2.0)
        except Exception:
            pass

def _run_quiet(cmd: list[str], timeout: float | None = None, check: bool = False) -> subprocess.CompletedProcess:
    _log_raw(f"$ {' '.join(cmd)}")
    proc = subprocess.Popen(
        cmd,
        env=_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        start_new_session=True,
    )
    _ACTIVE_SUBPROCS.add(proc)
    try:
        raw_out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_proc_tree(proc)
        try:
            raw_out, _ = proc.communicate(timeout=2.0)
        except Exception:
            raw_out = ""
        if raw_out:
            _log_raw(raw_out)
        _log_raw(f"[timeout after {timeout}s]")
        if check:
            tail = "\n".join(raw_out.splitlines()[-12:]) if raw_out else ""
            raise RuntimeError(
                f"Step timed out after {int(timeout or 0)}s (replug USB-A cable, check udev permissions, or re-enter DFU). Log: {BOOT_LOG_PATH}\n{tail}"
            )
        return subprocess.CompletedProcess(cmd, 124, stdout=raw_out, stderr="")
    finally:
        _ACTIVE_SUBPROCS.discard(proc)
    if raw_out:
        _log_raw(raw_out)
    if check and proc.returncode != 0:
        tail = "\n".join(raw_out.splitlines()[-12:]) if raw_out else ""
        raise RuntimeError(f"Step failed (rc={proc.returncode}). Log: {BOOT_LOG_PATH}\n{tail}")
    return subprocess.CompletedProcess(cmd, proc.returncode, stdout=raw_out, stderr="")

def _run_palera1n(cmd: list[str], timeout: float = 90.0, check: bool = False) -> tuple[subprocess.CompletedProcess, bool]:
    _cleanup_stale_checkra1n()
    _log_raw(f"$ {' '.join(cmd)}")
    proc = subprocess.Popen(
        cmd,
        env=_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        bufsize=0,
        start_new_session=True,
    )
    _ACTIVE_SUBPROCS.add(proc)
    fd = proc.stdout.fileno() if proc.stdout else -1
    chunks: list[str] = []
    pending = ""
    start_t = time.monotonic()
    checkmate_t: float | None = None
    reminded = False
    early_reason = ""
    busy_count = 0

    def _inspect_line(ln: str) -> None:
        nonlocal checkmate_t, early_reason, busy_count
        _log_raw(ln)
        if "Checkmate!" in ln and checkmate_t is None:
            checkmate_t = time.monotonic()
        if "status_exploit_timeout_error" in ln or "Timed out waiting for download mode" in ln or "Timed out waiting for exploit trigger stage" in ln:
            early_reason = "timeout"
        elif "status_exploit_sanity_check_transfer_error" in ln or "Unable to perform checkm8:" in ln:
            early_reason = "crashed"
        elif "status_usb_claim_interface_error" in ln:
            busy_count += 1
            if busy_count >= 2:
                early_reason = "busy"

    try:
        while True:
            elapsed = time.monotonic() - start_t
            if elapsed >= timeout:
                _kill_proc_tree(proc)
                _log_raw(f"[timeout after {timeout}s]")
                raw_out = "".join(chunks)
                if check:
                    tail = "\n".join(raw_out.splitlines()[-12:]) if raw_out else ""
                    raise RuntimeError(
                        f"Step timed out after {int(timeout)}s (unplug & replug USB-A Lightning cable, check udev permissions, or re-enter DFU). Log: {BOOT_LOG_PATH}\n{tail}"
                    )
                return subprocess.CompletedProcess(cmd, 124, stdout=raw_out, stderr=""), False

            if checkmate_t is not None and not reminded and (time.monotonic() - checkmate_t) >= 6.0 and not _is_pongo_visible_passive():
                print("        [*] Still waiting for PongoOS — briefly unplug & replug Lightning cable now (use USB-A if on USB-C).", flush=True)
                reminded = True

            ready, _, _ = select.select([fd], [], [], 0.25) if fd >= 0 else ([], [], [])
            if ready:
                data = os.read(fd, 4096)
                if data:
                    text = data.decode("utf-8", errors="replace")
                    chunks.append(text)
                    pending += text
                    while "\n" in pending:
                        ln, pending = pending.split("\n", 1)
                        _inspect_line(ln)
                    if early_reason:
                        _kill_proc_tree(proc)
                        break
                elif proc.poll() is not None:
                    break
            elif proc.poll() is not None:
                if fd >= 0:
                    while True:
                        r2, _, _ = select.select([fd], [], [], 0)
                        if not r2:
                            break
                        data = os.read(fd, 4096)
                        if not data:
                            break
                        text = data.decode("utf-8", errors="replace")
                        chunks.append(text)
                        pending += text
                break
        if pending.strip():
            _inspect_line(pending)
    finally:
        _ACTIVE_SUBPROCS.discard(proc)
        _kill_proc_tree(proc)
        _cleanup_stale_checkra1n()
        try:
            proc.wait(timeout=3.0)
        except Exception:
            pass
        if proc.stdout:
            try:
                proc.stdout.close()
            except Exception:
                pass
    raw_out = "".join(chunks)
    rc = proc.returncode if proc.returncode is not None else 1
    if early_reason:
        if early_reason == "crashed":
            print("  [!] DFU exploit state crashed or busy — unplug & replug Lightning cable and re-enter DFU cleanly (force-restart with POWER + VOLUME DOWN).", flush=True)
        elif early_reason == "busy":
            print("  [!] USB interface busy — close other iOS tools/windows, unplug & replug Lightning cable (use USB-A) and re-enter DFU.", flush=True)
        else:
            print("  [!] Exploit timed out waiting for download mode — unplug & replug Lightning cable (use a USB-A cable/port) and re-enter DFU.", flush=True)
        return subprocess.CompletedProcess(cmd, 125, stdout=raw_out, stderr=""), True
    if check and rc != 0:
        tail = "\n".join(raw_out.splitlines()[-12:]) if raw_out else ""
        raise RuntimeError(f"Step failed (rc={rc}). Log: {BOOT_LOG_PATH}\n{tail}")
    return subprocess.CompletedProcess(cmd, rc, stdout=raw_out, stderr=""), False

def _use_turdusra1n() -> bool:
    if os.environ.get("YIGITZRA1N_NO_TURDUSRA1N", "0") == "1":
        return False
    return (
        a10_host.IS_LINUX
        and bool(TURDUSRA1N)
        and os.path.isfile(TURDUSRA1N)
        and os.access(TURDUSRA1N, os.X_OK)
    )

def _run_turdusra1n(cmd: list[str], timeout: float = 90.0) -> tuple[subprocess.CompletedProcess, str]:
    _cleanup_stale_checkra1n()
    _log_raw(f"$ {' '.join(cmd)}")
    proc = subprocess.Popen(
        cmd,
        env=_env(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        bufsize=0,
        start_new_session=True,
    )
    _ACTIVE_SUBPROCS.add(proc)
    fd = proc.stdout.fileno() if proc.stdout else -1
    chunks: list[str] = []
    pending = ""
    start_t = time.monotonic()
    early_reason = ""
    saw_boot_image_sent = False
    watch_stage = ""
    watch_t: float | None = None
    reminded_stages: set[str] = set()

    _PROGRESS_KEYS = (
        "Found DFU",
        "Found soft-DFU",
        "Found download",
        "Found pongo",
        "Found recovery",
        "Detected pwned DFU",
        "Checkmate",
        "Sending boot image",
        "boot image sent",
        "Sending pongo image",
        "Sent ",
        "ERROR_CODE",
        "failed",
    )

    def _inspect_line(ln: str) -> None:
        nonlocal early_reason, saw_boot_image_sent, watch_stage, watch_t
        clean = _strip_ansi(ln).strip()
        if not clean:
            return
        _log_raw(f"[turdusra1n] {clean}")
        if any(k in clean for k in _PROGRESS_KEYS):
            print(f"        [turdusra1n] {clean}", flush=True)
        if "boot image sent" in clean:
            saw_boot_image_sent = True
            watch_stage = "post_llb"
            watch_t = time.monotonic()
        elif "Checkmate?" in clean:
            watch_stage = "checkmate"
            watch_t = time.monotonic()
        elif "Sending pongo image" in clean:
            watch_stage = "pongo_send"
            watch_t = time.monotonic()
        elif "Sent " in clean and "bytes" in clean:
            watch_stage = "pongo_wait"
            watch_t = time.monotonic()
        elif "Found soft-DFU" in clean or "Found download" in clean or "Found pongo" in clean:
            watch_stage = ""
            watch_t = None

        if "# DFU helper" in clean or "Press the <enter> key" in clean or "Found recovery mode device" in clean:
            early_reason = "post_llb_recovery" if saw_boot_image_sent else "recovery"
        elif "Detected pwned DFU mode device, please enter normal DFU mode" in clean:
            early_reason = "dirty_pwndfu"
        elif any(
            err_k in clean
            for err_k in (
                "checkm8 failed",
                "exploit failed",
                "STAGE_RESET failed",
                "STAGE_SETUP failed",
                "STAGE_TRIGGER failed",
                "Failed to send boot image",
                "Failed to send pongo image",
                "ERROR_CODE:",
            )
        ):
            early_reason = "failed"

    try:
        while True:
            elapsed = time.monotonic() - start_t
            if elapsed >= timeout:
                _kill_proc_tree(proc)
                _log_raw(f"[turdusra1n timeout after {timeout}s]")
                early_reason = early_reason or "timeout"
                break

            if watch_stage and watch_t is not None and watch_stage not in reminded_stages and (time.monotonic() - watch_t) >= 6.0:
                if not _is_pongo_visible_passive():
                    print(
                        "        [*] Still waiting for USB re-enumeration — briefly unplug & replug Lightning cable for 1s (do NOT hold buttons).",
                        flush=True,
                    )
                reminded_stages.add(watch_stage)

            ready, _, _ = select.select([fd], [], [], 0.25) if fd >= 0 else ([], [], [])
            if ready:
                data = os.read(fd, 4096)
                if data:
                    text = data.decode("utf-8", errors="replace")
                    chunks.append(text)
                    pending += text
                    while "\n" in pending:
                        ln, pending = pending.split("\n", 1)
                        _inspect_line(ln)
                    if early_reason:
                        _kill_proc_tree(proc)
                        break
                elif proc.poll() is not None:
                    break
            elif proc.poll() is not None:
                if fd >= 0:
                    while True:
                        r2, _, _ = select.select([fd], [], [], 0)
                        if not r2:
                            break
                        data = os.read(fd, 4096)
                        if not data:
                            break
                        text = data.decode("utf-8", errors="replace")
                        chunks.append(text)
                        pending += text
                break
        if pending.strip():
            _inspect_line(pending)
    finally:
        _ACTIVE_SUBPROCS.discard(proc)
        _kill_proc_tree(proc)
        try:
            proc.wait(timeout=3.0)
        except Exception:
            pass
        if proc.stdout:
            try:
                proc.stdout.close()
            except Exception:
                pass
    raw_out = "".join(chunks)
    rc = proc.returncode if proc.returncode is not None else 1
    return subprocess.CompletedProcess(cmd, rc, stdout=raw_out, stderr=""), early_reason

def _target_id_for_board(board: str) -> str:
    ios_ver = (os.environ.get("YGR_IOS_VER") or "").strip()
    suffix = "ios26" if ios_ver.startswith("26") else "ios18"
    short_map = {
        "d101ap": "d101",
        "d111ap": "d111",
        "d10ap":  "d10",
        "d11ap":  "d11",
    }
    return f"{short_map.get(board, 'd111')}_{suffix}"

def _handle_post_llb_recovery(llb_img4: str | None, board: str, recovery_hits: int, first_rec_nonc: str) -> tuple[str, int, str]:
    info = query_irecovery()
    if info.get("MODE") != "Recovery":
        return "", recovery_hits, first_rec_nonc
    recovery_hits += 1
    llb_bnch = _extract_img4_bnch(llb_img4)
    rec_nonc = info.get("NONC", "").strip().lower()
    bnch_mismatch = bool(llb_bnch and rec_nonc and not (llb_bnch.startswith(rec_nonc) or rec_nonc.startswith(llb_bnch)))
    if recovery_hits == 1 and rec_nonc:
        first_rec_nonc = rec_nonc
    random_nonc = bool(first_rec_nonc and rec_nonc and first_rec_nonc != rec_nonc)
    if bnch_mismatch and recovery_hits >= 2 and random_nonc:
        print(f"  [!] Device is generating a new random APNonce on every boot ({first_rec_nonc[:12]}... -> {rec_nonc[:12]}...); NVRAM boot-nonce generator is not locked.", flush=True)
        print("  [!] Re-signing LLB to a one-time Recovery nonce cannot succeed; boot into stock iOS 15.8.8 once or re-run Step 1 to lock the generator.", flush=True)
        fix_recovery_autoboot()
        time.sleep(1.5)
        return "post_llb_recovery_random_nonc", recovery_hits, first_rec_nonc
    if bnch_mismatch and recovery_hits >= 2:
        print(f"  [!] Stale boot bundle detected: llb.img4 BNCH ({llb_bnch[:12]}...) != device Recovery NONC ({rec_nonc[:12]}...).", flush=True)
        bdir = os.path.dirname(os.path.abspath(llb_img4))
        if len(rec_nonc) in (40, 64) and all(c in "0123456789abcdef" for c in rec_nonc):
            try:
                with open(os.path.join(bdir, ".last_device_nonc"), "w", encoding="utf-8") as nf:
                    nf.write(rec_nonc + "\n")
            except OSError:
                pass
        meta_p = os.path.join(bdir, ".bundle_meta.json")
        im4m_p = os.path.join(bdir, "im4m")
        try:
            if os.path.isfile(meta_p) and os.path.isfile(im4m_p):
                if '"device_apticket"' in open(meta_p, "r", encoding="utf-8").read():
                    bak_p = os.path.join(bdir, "im4m.device_apticket.bak")
                    if not os.path.isfile(bak_p):
                        shutil.copy2(im4m_p, bak_p)
        except OSError:
            pass
        for fn in ("llb.img4", "im4m", ".bundle_meta.json"):
            sp = os.path.join(bdir, fn)
            if os.path.isfile(sp):
                try:
                    os.replace(sp, sp + ".stale")
                except OSError:
                    pass
        print(f"  [!] Quarantined stale bundle in {bdir} (*.stale) — re-run 'install' (if restored/installed elsewhere) or 'boot' to re-sign.", flush=True)
        fix_recovery_autoboot()
        time.sleep(1.5)
        tgt_id = _target_id_for_board(board)
        sys.stderr.write(
            f"[!] Stale A10 LLB bundle detected (nonce mismatch; quarantined as *.stale). "
            f"Re-run 'yigitzra1n prepare --target {tgt_id}' or retry boot to regenerate LLB.\n"
        )
        raise SystemExit(STALE_LLB_EXIT_CODE)
    if bnch_mismatch:
        print(f"  [!] Device entered Recovery after LLB (BNCH {llb_bnch[:12]}... != NONC {rec_nonc[:12]}...) — saving auto-boot=true and retrying before quarantining...", flush=True)
    else:
        print("  [!] Device entered Recovery after LLB — saving auto-boot=true without rebooting...", flush=True)
    if recovery_hits >= 2 and not bnch_mismatch:
        print("  [!] Repeated post-LLB Recovery indicates stale device NVRAM (e.g. keybagd/auto-boot-once) or Preboot file mismatch.", flush=True)
    fix_recovery_autoboot()
    time.sleep(1.5)
    return "post_llb_recovery", recovery_hits, first_rec_nonc

def _env():
    e = a10_host.tool_env()
    if a10_host.IS_MACOS:
        e["DYLD_LIBRARY_PATH"] = BIN
    return e

def _query_irecovery_ex() -> tuple[dict[str, str], str]:
    try:
        r = subprocess.run([IRECOVERY, "-q"], capture_output=True, text=True, env=_env(), timeout=5.0)
    except subprocess.TimeoutExpired:
        return {}, "timeout"
    except OSError as exc:
        return {}, f"oserror:{exc.errno}"
    info = {}
    for line in ((r.stdout or "") + "\n" + (r.stderr or "")).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            info[k.strip().upper()] = v.strip()
    if info:
        return info, ""
    return {}, f"rc={r.returncode}"

def query_irecovery() -> dict[str, str]:
    info, _ = _query_irecovery_ex()
    return info

def fix_recovery_autoboot(do_reboot: bool = False) -> None:
    if do_reboot:
        print("[*] Device in Recovery mode — setting auto-boot=true and rebooting...", flush=True)
        cmds = ("setenv auto-boot true", "saveenv", "reboot")
    else:
        print("[*] Device in Recovery mode — saving auto-boot=true in NVRAM (do NOT reboot; enter DFU directly from Recovery)...", flush=True)
        cmds = ("setenv auto-boot true", "saveenv")
    for cmd in cmds:
        subprocess.run([IRECOVERY, "-c", cmd], env=_env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

BOARD_BDIDS = {
    "d111ap": ({"0x0e"}, "iPhone 7 Plus (D111)"),
    "d101ap": ({"0x0c"}, "iPhone 7 (D101 · Experimental)"),
    "d11ap":  ({"0x0a"}, "iPhone 7 Plus Qualcomm (D11 · Experimental)"),
    "d10ap":  ({"0x08"}, "iPhone 7 Qualcomm (D10 · Experimental)"),
}
STALE_LLB_EXIT_CODE = 44

def wait_for_dfu(expected_ecid: str | None = None, board: str = "d111ap", avoid_nonc: str = "") -> dict[str, str]:
    allowed_bdids, dev_label = BOARD_BDIDS.get(board, BOARD_BDIDS["d111ap"])
    print(f"[*] Waiting for {dev_label} in DFU mode...", flush=True)
    want_ecid = expected_ecid.lower().removeprefix("0x").lstrip("0") if expected_ecid else ""
    cleaned_recovery_ecid = ""
    warned_dirty_nonc = ""
    while True:
        info = query_irecovery()
        mode = info.get("MODE", "")
        if mode == "Recovery" and info.get("CPID", "").lower() == "0x8010":
            rec_ecid = info.get("ECID", "").lower() or "rec"
            if rec_ecid != cleaned_recovery_ecid:
                fix_recovery_autoboot(do_reboot=False)
                print("    -> Hold POWER + VOLUME DOWN (4s), then release POWER and hold VOLUME DOWN (10s) directly from this Recovery screen.", flush=True)
                cleaned_recovery_ecid = rec_ecid
        if mode == "DFU":
            cpid = info.get("CPID", "").lower()
            bdid = info.get("BDID", "").lower()
            ecid = info.get("ECID", "").lower()
            if cpid != "0x8010":
                raise RuntimeError(f"Unsupported CPID {cpid} (expected 0x8010 A10)")
            if bdid not in allowed_bdids:
                raise RuntimeError(f"Unsupported A10 BDID {bdid} (expected {dev_label}: {sorted(allowed_bdids)})")
            got_ecid = ecid.removeprefix("0x").lstrip("0")
            if want_ecid and got_ecid != want_ecid:
                raise RuntimeError(f"Connected ECID {ecid} does not match expected boot bundle ECID {expected_ecid}")
            cur_nonc = info.get("NONC", "")
            if avoid_nonc and info.get("SRTG", "N/A") != "N/A" and cur_nonc == avoid_nonc:
                if warned_dirty_nonc != cur_nonc:
                    print(
                        "[!] Same dirty SecureROM DFU session still active — force-reenter fresh DFU now "
                        "(hold POWER + VOLUME DOWN ~8s until screen resets, release POWER, hold VOLUME DOWN 10s; use a direct USB-A port if possible)...",
                        flush=True,
                    )
                    warned_dirty_nonc = cur_nonc
                time.sleep(1.0)
                continue
            print(f"[+] DFU detected: CPID={cpid} BDID={bdid} ECID={ecid}", flush=True)
            return info
        time.sleep(1.0)

def load_libusb():
    if a10_host.IS_MACOS:
        cands = (LIBUSB_PATH, "/opt/homebrew/lib/libusb-1.0.dylib", "/usr/local/lib/libusb-1.0.dylib")
    else:
        found = ctypes.util.find_library("usb-1.0") or ""
        cands = (
            found,
            "libusb-1.0.so.0",
            "/usr/lib/x86_64-linux-gnu/libusb-1.0.so.0",
            "/usr/lib/aarch64-linux-gnu/libusb-1.0.so.0",
            "/usr/lib64/libusb-1.0.so.0",
        )
    for cand in cands:
        if not cand:
            continue
        try:
            lib = ctypes.CDLL(cand)
            break
        except OSError:
            continue
    else:
        raise RuntimeError("libusb-1.0 shared library not found (install libusb-1.0)")
    lib.libusb_init.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
    lib.libusb_init.restype = ctypes.c_int
    lib.libusb_exit.argtypes = [ctypes.c_void_p]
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
    lib.libusb_close.argtypes = [ctypes.c_void_p]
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

def _open_usb_vid_pid(lib, ctx, vid: int, pid: int) -> tuple[ctypes.c_void_p | None, int]:
    devs = ctypes.POINTER(ctypes.c_void_p)()
    cnt = lib.libusb_get_device_list(ctx, ctypes.byref(devs))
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
            if lib.libusb_get_device_descriptor(dev, desc) != 0:
                continue
            d_vid, d_pid = struct.unpack_from("<HH", desc.raw, 8)
            if d_vid == vid and d_pid == pid:
                rc = lib.libusb_open(dev, ctypes.byref(handle))
                if rc == 0 and handle.value:
                    return handle, 0
                last_err = rc
    finally:
        lib.libusb_free_device_list(devs, 1)
    return None, last_err

def _safe_libusb_exit(lib, ctx, timeout: float = 0.5) -> None:
    if not ctx:
        return
    t = threading.Thread(target=lib.libusb_exit, args=(ctx,), daemon=True)
    t.start()
    t.join(timeout=timeout)

class PongoSession:
    def __init__(self, timeout_sec: float = 25.0):
        self.lib = load_libusb()
        self.ctx = ctypes.c_void_p()
        if self.lib.libusb_init(ctypes.byref(self.ctx)) != 0:
            raise RuntimeError("libusb_init failed")
        self.dev = None
        last_err = 0
        last_claim_err = 0
        deadline = time.time() + timeout_sec
        while time.time() < deadline:
            d, err = _open_usb_vid_pid(self.lib, self.ctx, 0x05AC, 0x4141)
            if err != 0:
                last_err = err
            if err == -3:
                _safe_libusb_exit(self.lib, self.ctx)
                self.ctx = None
                raise RuntimeError("Permission denied opening PongoOS USB (0x05ac:0x4141). Install /etc/udev/rules.d/70-yigitzra1n.rules or run with sudo.")
            if d:
                try:
                    self.lib.libusb_set_auto_detach_kernel_driver(d, 1)
                except Exception:
                    pass
                crc = self.lib.libusb_claim_interface(d, 0)
                if crc == 0:
                    self.dev = d
                    return
                last_claim_err = crc
                self.lib.libusb_close(d)
            time.sleep(0.25)
        _safe_libusb_exit(self.lib, self.ctx)
        self.ctx = None
        detail = ""
        if last_claim_err == -6:
            detail = " (interface busy: another process/GUI holds USB interface 0)"
        elif last_claim_err:
            detail = f" (claim_interface rc={last_claim_err})"
        elif last_err:
            detail = f" (libusb_open rc={last_err})"
        raise RuntimeError(f"Timed out waiting for PongoOS USB (0x05ac:0x4141){detail}")

    def close(self, after_bootx: bool = False):
        dev = self.dev
        ctx = self.ctx
        self.dev = None
        self.ctx = None
        if after_bootx:
            def _bg_close() -> None:
                if dev:
                    try:
                        self.lib.libusb_close(dev)
                    except Exception:
                        pass
                if ctx:
                    try:
                        self.lib.libusb_exit(ctx)
                    except Exception:
                        pass
            t = threading.Thread(target=_bg_close, daemon=True)
            t.start()
            t.join(timeout=0.25)
            return
        if dev:
            try:
                self.lib.libusb_release_interface(dev, 0)
            except Exception:
                pass
            try:
                self.lib.libusb_close(dev)
            except Exception:
                pass
        if ctx:
            _safe_libusb_exit(self.lib, ctx)

    def drain(self, verbose: bool = False, timeout_sec: float = 30.0):
        in_prog = ctypes.create_string_buffer(1)
        out_buf = ctypes.create_string_buffer(4096)
        deadline = time.monotonic() + timeout_sec
        while time.monotonic() < deadline:
            rc = -1
            for _try in range(3):
                rc = self.lib.libusb_control_transfer(self.dev, 0xA1, 2, 0, 0, in_prog, 1, 5000)
                if rc >= 0 or rc not in (-7, -1):
                    break
                time.sleep(0.15)
            if rc < 0:
                raise RuntimeError(f"Pongo status read failed: {rc}")
            r2 = self.lib.libusb_control_transfer(self.dev, 0xA1, 1, 0, 0, out_buf, 4096, 5000)
            if r2 > 0:
                txt = out_buf.raw[:r2].decode("utf-8", errors="replace")
                _log_raw(txt)
                if verbose:
                    for ln in txt.splitlines():
                        if ln.strip():
                            print(f"  [boot] {ln.strip()}", flush=True)
            if in_prog.raw[0] == 0:
                self.lib.libusb_control_transfer(self.dev, 0x21, 4, 0xFFFF, 0, None, 0, 5000)
                return
            time.sleep(0.05)
        raise RuntimeError(f"Pongo status drain timed out after {int(timeout_sec)}s")

    def upload_file(self, path: str, label: str = ""):
        with open(path, "rb") as _uf:
            data = _uf.read()
        self.drain()
        _log_raw(f"[upload] {label or os.path.basename(path)} ({len(data)} B)")
        sz_buf = ctypes.create_string_buffer(struct.pack("<I", len(data)), 4)
        rc = -1
        for _try in range(3):
            rc = self.lib.libusb_control_transfer(self.dev, 0x21, 1, 0, 0, sz_buf, 4, 5000)
            if rc >= 0 or rc not in (-7, -1):
                break
            time.sleep(0.15)
        if rc < 0:
            raise RuntimeError(f"Boot stage upload setup failed: {rc}")
        xfer = ctypes.c_int(0)
        pos = 0
        chunk_sz = 1024 * 1024
        while pos < len(data):
            n = min(chunk_sz, len(data) - pos)
            sub = ctypes.create_string_buffer(data[pos : pos + n], n)
            rc = self.lib.libusb_bulk_transfer(self.dev, 0x02, sub, n, ctypes.byref(xfer), 30000)
            if rc in (-7, -1) and xfer.value == 0:
                time.sleep(0.15)
                rc = self.lib.libusb_bulk_transfer(self.dev, 0x02, sub, n, ctypes.byref(xfer), 30000)
            if rc != 0 or xfer.value != n:
                raise RuntimeError(f"USB transfer failed @ {pos}: rc={rc} xfer={xfer.value}")
            pos += n

    def cmd(self, line: str, wait: bool = True):
        self.drain()
        _log_raw(f"[cmd] {line}")
        raw = (line + "\n").encode("ascii")
        buf = ctypes.create_string_buffer(raw, len(raw))
        rc = self.lib.libusb_control_transfer(self.dev, 0x21, 3, 0, 0, buf, len(raw), 5000)
        if rc < 0 and not line.startswith("boot"):
            raise RuntimeError(f"Boot stage command failed ({line}): {rc}")
        if wait:
            time.sleep(0.15)
            self.drain()

_LIBUSB_CACHE = None

def _cached_libusb():
    global _LIBUSB_CACHE
    if _LIBUSB_CACHE is None:
        _LIBUSB_CACHE = load_libusb()
    return _LIBUSB_CACHE

def _is_pongo_visible_sysfs() -> bool:
    if not a10_host.IS_LINUX:
        return False
    base = "/sys/bus/usb/devices"
    try:
        for entry in os.listdir(base):
            vpath = os.path.join(base, entry, "idVendor")
            ppath = os.path.join(base, entry, "idProduct")
            if not (os.path.isfile(vpath) and os.path.isfile(ppath)):
                continue
            with open(vpath, "r", encoding="ascii", errors="ignore") as vf:
                vid = vf.read().strip().lower()
            with open(ppath, "r", encoding="ascii", errors="ignore") as pf:
                pid = pf.read().strip().lower()
            if vid == "05ac" and pid == "4141":
                return True
    except Exception:
        return False
    return False

def _is_pongo_visible_macos() -> bool:
    if not a10_host.IS_MACOS:
        return False
    try:
        r = subprocess.run(
            ["ioreg", "-p", "IOUSB", "-l", "-w", "0"],
            capture_output=True, text=True, timeout=2.0,
        )
        txt = r.stdout or ""
        return ("Pongo" in txt) or ('"idProduct" = 16705' in txt)
    except Exception:
        return False

def _is_pongo_visible_passive() -> bool:
    if a10_host.IS_LINUX:
        return _is_pongo_visible_sysfs()
    if a10_host.IS_MACOS:
        return _is_pongo_visible_macos()
    return False

def probe_pongo_usb() -> tuple[bool, int, bool]:
    sysfs_seen = _is_pongo_visible_sysfs()
    try:
        lib = _cached_libusb()
        ctx = ctypes.c_void_p()
        rc = lib.libusb_init(ctypes.byref(ctx))
        if rc != 0:
            _log_raw(f"[pongo_probe] libusb_init rc={rc} sysfs={sysfs_seen}")
            return False, int(rc), sysfs_seen
        try:
            d, err = _open_usb_vid_pid(lib, ctx, 0x05AC, 0x4141)
            if d:
                lib.libusb_close(d)
                return True, 0, True
            if err != 0 or sysfs_seen:
                _log_raw(f"[pongo_probe] open_err={err} sysfs={sysfs_seen}")
            return False, int(err), sysfs_seen
        finally:
            _safe_libusb_exit(lib, ctx)
    except Exception as exc:
        _log_raw(f"[pongo_probe] exception={exc!r} sysfs={sysfs_seen}")
        return False, -99, sysfs_seen

def is_pongo_connected() -> bool:
    ok, _, _ = probe_pongo_usb()
    return ok

def _extract_img4_bnch(path: str | None) -> str:
    if not path or not os.path.isfile(path):
        return ""
    try:
        raw = open(path, "rb").read()
    except OSError:
        return ""
    idx = raw.find(b"BNCH\x04")
    if idx < 0 or idx + 6 > len(raw):
        return ""
    ln = raw[idx + 5]
    if ln < 16 or ln > 64 or idx + 6 + ln > len(raw):
        return ""
    return raw[idx + 6:idx + 6 + ln].hex().lower()


def boot_a10(llb_img4: str | None, sep_im4p: str | None, rd_dmg: str | None = None, boot_args: str | None = None, with_overlay: bool = True, expected_ecid: str | None = None, direct_pongo: bool = False, board: str = "d111ap"):
    if not direct_pongo:
        if not llb_img4 or not os.path.isfile(llb_img4):
            raise FileNotFoundError(f"Missing LLB img4: {llb_img4}")
        if not sep_im4p or not os.path.isfile(sep_im4p):
            raise FileNotFoundError(f"Missing SEP im4p: {sep_im4p}")

    _cleanup_stale_boot_procs()
    _prepare_linux_usb_env()
    try:
        return _boot_a10_impl(llb_img4, sep_im4p, rd_dmg=rd_dmg, boot_args=boot_args, with_overlay=with_overlay, expected_ecid=expected_ecid, direct_pongo=direct_pongo, board=board)
    finally:
        _restore_linux_usb_env()

def _boot_a10_impl(llb_img4: str | None, sep_im4p: str | None, rd_dmg: str | None = None, boot_args: str | None = None, with_overlay: bool = True, expected_ecid: str | None = None, direct_pongo: bool = False, board: str = "d111ap"):
    try:
        os.makedirs(os.path.dirname(BOOT_LOG_PATH), exist_ok=True)
        with open(BOOT_LOG_PATH, "w", encoding="utf-8") as lf:
            lf.write(f"[run pid={os.getpid()} ts={int(time.time())} sha={_script_sha8()} board={board}]\n")
    except Exception:
        pass

    pongo_present = False
    pongo_preloaded_stage1 = False
    p1_rc = None
    p1_tail = ""
    can_linux_llb_fallback = (
        a10_host.IS_LINUX
        and os.path.isfile(OPENRA1N)
        and os.path.isfile(PONGO_BIN)
        and bool(llb_img4 and os.path.isfile(llb_img4))
    )
    run_llb_chain = not direct_pongo
    if is_pongo_connected():
        print("  [1/5] Boot stage USB already active — continuing...", flush=True)
        pongo_present = True
        run_llb_chain = False
    elif direct_pongo:
        last_res = None
        use_tr = _use_turdusra1n()
        dirty_nonc_s1 = ""
        for s1_try in range(1, 4):
            ok_p, err_p, seen_p = probe_pongo_usb()
            if ok_p or seen_p:
                if err_p == -3:
                    raise RuntimeError("Permission denied opening PongoOS USB (0x05ac:0x4141). Install /etc/udev/rules.d/70-yigitzra1n.rules or run with sudo.")
                pongo_present = True
                break
            dfu_s1 = wait_for_dfu(expected_ecid=expected_ecid, board=board, avoid_nonc=dirty_nonc_s1)
            if use_tr:
                print(f"  [1/3] Starting stock-15.8.8 clean PongoOS via turdusra1n (liteusb-linux){'' if s1_try == 1 else f' (attempt {s1_try}/3)'}...", flush=True)
                print("        (If stuck >5s on Apple logo or black screen, briefly unplug & replug Lightning cable; use USB-A)", flush=True)
                tr_cmd = [TURDUSRA1N, "-T", "-E"]
                if os.path.isfile(PONGO_BIN):
                    tr_cmd = [TURDUSRA1N, "-T", "-k", PONGO_BIN, "-E"]
                last_res, tr_reason = _run_turdusra1n(tr_cmd, timeout=90)
                exp_to = tr_reason in ("timeout", "failed", "dirty_pwndfu", "recovery", "post_llb_recovery")
                if tr_reason == "dirty_pwndfu":
                    dirty_nonc_s1 = (dfu_s1 or {}).get("NONC", "") if isinstance(dfu_s1, dict) else ""
                    print("  [!] Dirty pwnDFU state detected — re-enter normal DFU mode to retry...", flush=True)
            else:
                print(f"  [1/3] Starting stock-15.8.8 clean PongoOS directly from DFU{'' if s1_try == 1 else f' (attempt {s1_try}/3)'}...", flush=True)
                print("        (If stuck >5s on Apple logo or black screen, briefly unplug & replug Lightning cable; use USB-A)", flush=True)
                last_res, exp_to = _run_palera1n([PALERA1N, "-l", "-p"], timeout=90, check=False)
            p_deadline = time.time() + 15.0
            last_probe_err = 0
            last_sysfs = False
            while time.time() < p_deadline:
                ok_p, err_p, seen_p = probe_pongo_usb()
                last_probe_err = err_p
                last_sysfs = seen_p
                if ok_p:
                    pongo_present = True
                    break
                if err_p == -3:
                    raise RuntimeError("Permission denied opening PongoOS USB (0x05ac:0x4141). Install /etc/udev/rules.d/70-yigitzra1n.rules or run with sudo.")
                time.sleep(0.25)
            if pongo_present:
                break
            if last_sysfs:
                _log_raw(f"[stage1] 05ac:4141 visible in sysfs (open_err={last_probe_err}), handing off to PongoSession")
                pongo_present = True
                break
            p1_rc = last_res.returncode if last_res is not None else None
            p1_lines = [ln.strip() for ln in (last_res.stdout or "").splitlines() if ln.strip()] if last_res else []
            p1_tail = " | ".join(p1_lines[-4:])[-200:]
            if exp_to:
                p1_tail = f"{p1_tail} [timeout]" if p1_tail else "[timeout]"
            if s1_try < 3 and not exp_to:
                print(f"  [!] PongoOS USB did not enumerate (err={last_probe_err}) — retrying...", flush=True)
            time.sleep(1.5)
        if pongo_present:
            time.sleep(1.0)
        elif can_linux_llb_fallback and not _is_pongo_visible_sysfs():
            print("  [!] Direct Stage 1 did not enter PongoOS — falling back to LLB boot chain...", flush=True)
            run_llb_chain = True
        else:
            tail = "\n".join((last_res.stdout or "").splitlines()[-10:]) if last_res else ""
            raise RuntimeError(f"Stage 1 PongoOS boot failed after 3 attempts (try another USB port/cable and re-enter DFU). Log: {BOOT_LOG_PATH}\n{tail}")
    if run_llb_chain and not is_pongo_connected() and _use_turdusra1n() and llb_img4 and os.path.isfile(llb_img4):
        tr_dirty_nonc = ""
        tr_recovery_hits = 0
        tr_first_rec_nonc = ""
        tr_ok = False
        for tr_try in range(1, 4):
            ok_p, err_p, seen_p = probe_pongo_usb()
            if ok_p or seen_p:
                if err_p == -3:
                    raise RuntimeError("Permission denied opening PongoOS USB (0x05ac:0x4141). Install /etc/udev/rules.d/70-yigitzra1n.rules or run with sudo.")
                tr_ok = True
                break
            dfu_info = wait_for_dfu(expected_ecid=expected_ecid, board=board, avoid_nonc=tr_dirty_nonc)
            print(f"  [1/5] Booting A10 LLB + PongoOS via turdusra1n (liteusb-linux){'' if tr_try == 1 else f' (attempt {tr_try}/3)'}...", flush=True)
            print("        (Wait ~5s after LLB upload; if stuck >6s, briefly unplug & replug Lightning cable for 1s — do NOT hold buttons)", flush=True)
            tr_cmd = [TURDUSRA1N, "-t", llb_img4, "-E"]
            if os.path.isfile(PONGO_BIN):
                tr_cmd = [TURDUSRA1N, "-t", llb_img4, "-k", PONGO_BIN, "-E"]
            tr_res, tr_reason = _run_turdusra1n(tr_cmd, timeout=90)
            p_deadline = time.time() + 15.0
            last_pe = 0
            last_ps = False
            while time.time() < p_deadline:
                ok_p, err_p, seen_p = probe_pongo_usb()
                last_pe, last_ps = err_p, seen_p
                if ok_p:
                    tr_ok = True
                    break
                if err_p == -3:
                    raise RuntimeError("Permission denied opening PongoOS USB (0x05ac:0x4141). Install /etc/udev/rules.d/70-yigitzra1n.rules or run with sudo.")
                if tr_reason in ("post_llb_recovery", "recovery", "dirty_pwndfu"):
                    break
                time.sleep(0.25)
            if tr_ok or last_ps:
                print("  [3/5] PongoOS USB active via turdusra1n — continuing...", flush=True)
                time.sleep(0.8)
                tr_ok = True
                break
            if tr_reason == "dirty_pwndfu":
                tr_dirty_nonc = (dfu_info or {}).get("NONC", "") if isinstance(dfu_info, dict) else ""
                print("  [!] Device already in dirty pwnDFU — re-enter fresh normal DFU to retry...", flush=True)
                continue
            rec_reason, tr_recovery_hits, tr_first_rec_nonc = _handle_post_llb_recovery(
                llb_img4, board, tr_recovery_hits, tr_first_rec_nonc
            )
            if rec_reason:
                continue
            if tr_try < 3:
                print(f"  [!] turdusra1n did not enter PongoOS (reason={tr_reason or f'rc={tr_res.returncode}'}, usb_err={last_pe}) — retrying...", flush=True)
                time.sleep(1.5)
        if not tr_ok and not (is_pongo_connected() or _is_pongo_visible_sysfs()):
            print("  [!] turdusra1n did not enter PongoOS after 3 attempts — falling back to legacy openra1n/palera1n chain...", flush=True)

    if run_llb_chain and not (is_pongo_connected() or _is_pongo_visible_sysfs()):
        pre_info = query_irecovery()
        if (
            pre_info.get("MODE") == "DFU"
            and pre_info.get("CPID", "").lower() == "0x8010"
            and pre_info.get("SRTG", "N/A") == "N/A"
            and pre_info.get("IBFL", "").lower() != "0x3c"
        ):
            print("  [1/5] Stage-2 DFU detected — skipping LLB upload.", flush=True)
        else:
            last_reason = "unknown"
            attempt_reasons = []
            last_s1_rc = None
            last_s1 = {}
            last_llb = {}
            last_llb_rc = None
            last_llb_out = ""
            def _short_info(d: dict) -> dict:
                out = {}
                for k in ("MODE", "CPID", "BDID", "SRTG", "IBFL", "PWND"):
                    if d.get(k):
                        out[k] = d[k]
                if d.get("NONC"):
                    out["NONC"] = d["NONC"][:12]
                return out
            dirty_nonc = ""
            recovery_hits = 0
            first_rec_nonc = ""
            for attempt in range(1, 4):
                attempt_reason = ""
                if is_pongo_connected() or _is_pongo_visible_sysfs():
                    print("  [1/5] Boot stage USB already active.", flush=True)
                    break
                dfu_info = wait_for_dfu(expected_ecid=expected_ecid, board=board, avoid_nonc=dirty_nonc)
                if (
                    dfu_info.get("CPID", "").lower() == "0x8010"
                    and dfu_info.get("SRTG", "N/A") == "N/A"
                    and dfu_info.get("IBFL", "").lower() != "0x3c"
                ):
                    print("  [1/5] Stage-2 DFU ready.", flush=True)
                    break
                print(f"  [1/5] Preparing A10 DFU boot chain (attempt {attempt}/3)...", flush=True)
                r_s1 = _run_quiet([OPENRA1N, PONGO_BIN], timeout=45)
                last_s1_rc = r_s1.returncode
                s1_clean = _strip_ansi(r_s1.stdout or "")
                s1_tail = " ".join(s1_clean.split())[-160:]
                s1_failed_msg = any(m in s1_clean for m in ("failed to leak data", "Stage 1 failed", "Stage 2 failed", "Stage 3 failed"))
                if (last_s1_rc != 0 or s1_failed_msg) and not (is_pongo_connected() or _is_pongo_visible_sysfs()):
                    attempt_reason = f"openra1n_stage1_failed:rc={last_s1_rc}"
                    last_reason = attempt_reason
                    attempt_reasons.append(attempt_reason)
                    dirty_nonc = dfu_info.get("NONC", "")
                    print(f"  [!] Stage-1 checkm8 (openra1n) failed (rc={last_s1_rc}) — skipping LLB upload; re-enter fresh DFU...", flush=True)
                    if s1_tail:
                        print(f"        [openra1n] {s1_tail}", flush=True)
                    continue
                time.sleep(4.5)
                info = {}
                last_qerr = ""
                s1_deadline = time.time() + (15.0 if a10_host.IS_LINUX else 12.0)
                while time.time() < s1_deadline:
                    if is_pongo_connected() or _is_pongo_visible_sysfs():
                        break
                    cur, qerr = _query_irecovery_ex()
                    if qerr:
                        last_qerr = qerr
                    cur_mode = cur.get("MODE", "")
                    cur_cpid = cur.get("CPID", "").lower()
                    if cur_mode == "Recovery":
                        info = cur
                        break
                    if cur_mode == "DFU" and cur_cpid == "0x8010":
                        if cur.get("SRTG", "N/A") == "N/A" or cur.get("NONC", "N/A") != "N/A":
                            info = cur
                            break
                        info = cur
                    time.sleep(0.3)
                if is_pongo_connected() or _is_pongo_visible_sysfs():
                    print("  [2/5] Boot stage USB active.", flush=True)
                    break
                last_s1 = _short_info(info)
                _log_raw(f"post-stage1: info={info} qerr={last_qerr!r} s1_rc={last_s1_rc} s1_tail={s1_tail!r}")
                if info.get("MODE") == "Recovery":
                    attempt_reason = "post_stage1_recovery"
                    last_reason = attempt_reason
                    attempt_reasons.append(attempt_reason)
                    print("  [!] Device dropped to Recovery Mode — resetting auto-boot and waiting for DFU...", flush=True)
                    fix_recovery_autoboot()
                    time.sleep(1.5)
                    continue
                if not info:
                    attempt_reason = f"post_stage1_no_usb:{last_qerr or 'empty'}"
                    last_reason = attempt_reason
                    attempt_reasons.append(attempt_reason)
                    print(f"  [!] No DFU/PongoOS USB response after boot chain prep ({last_qerr or 'no device'}) — unplug/replug USB-A cable & re-enter DFU...", flush=True)
                    continue
                if info.get("MODE") != "DFU" or info.get("CPID", "").lower() != "0x8010":
                    attempt_reason = f"post_stage1_bad_mode:{info.get('MODE', '?')}:{info.get('CPID', '?')}"
                    last_reason = attempt_reason
                    attempt_reasons.append(attempt_reason)
                    print(f"  [!] Device did not re-enumerate as A10 DFU ({info.get('MODE', '?')}, {info.get('CPID', '?')}) — retrying...", flush=True)
                    continue
                if info.get("SRTG", "N/A") != "N/A" and info.get("NONC", "N/A") == "N/A":
                    attempt_reason = "post_stage1_nonce_lost"
                    last_reason = attempt_reason
                    attempt_reasons.append(attempt_reason)
                    print("  [!] DFU handle lost nonce after boot chain prep — retrying...", flush=True)
                    continue
                s1_has_pwnd = info.get("PWND", "N/A") not in ("", "N/A", "none")
                s1_nonc = info.get("NONC", "")
                if info.get("SRTG", "N/A") != "N/A" and not s1_has_pwnd:
                    _log_raw(f"[stage1] warning: SecureROM DFU without PWND tag (rc={last_s1_rc}, nonc={s1_nonc[:12]}, tail={s1_tail!r})")
                    print(f"        [stage1] note: openra1n rc={last_s1_rc}, PWND tag absent ({s1_tail or 'no output'})", flush=True)
                print("  [2/5] Uploading patched LLB & waiting for stage-2 DFU...", flush=True)
                r_llb = None
                llb_sent = False
                for llb_try in range(1, 7):
                    r_llb = _run_quiet([IRECOVERY, "-f", llb_img4], timeout=25)
                    out_txt = r_llb.stdout or ""
                    last_llb_rc = r_llb.returncode
                    last_llb_out = " ".join(out_txt.split())[-140:]
                    if r_llb.returncode == 0 and ("100.0%" in out_txt or "100%" in out_txt):
                        llb_sent = True
                        break
                    _log_raw(f"irecovery -f attempt {llb_try} incomplete (rc={r_llb.returncode}, has100={('100' in out_txt)}), retrying...")
                    time.sleep(0.8)
                if not llb_sent:
                    attempt_reason = "llb_upload_incomplete"
                    last_reason = attempt_reason
                    attempt_reasons.append(attempt_reason)
                    rc_disp = r_llb.returncode if r_llb is not None else -1
                    print(f"  [!] Patched LLB upload incomplete (rc={rc_disp}) — retrying...", flush=True)
                    continue
                print("        (Wait ~5s; if black screen or Apple logo stays >6s, unplug & replug Lightning cable for 1s — do NOT button-reset)", flush=True)
                time.sleep(5.0)
                llb_done_t = time.time()
                info = {}
                got_ready = False
                need_reset = False
                saw_normal = False
                replug_prompted = False
                id_bin = a10_host.find_host_bin("idevice_id")
                deadline = time.time() + 30.0
                while time.time() < deadline:
                    if is_pongo_connected() or _is_pongo_visible_sysfs():
                        got_ready = True
                        break
                    info = query_irecovery()
                    if info.get("MODE") == "DFU" and info.get("CPID", "").lower() == "0x8010":
                        if info.get("SRTG", "N/A") == "N/A":
                            got_ready = True
                            break
                        if time.time() - llb_done_t < 7.0:
                            time.sleep(0.5)
                            continue
                        same_nonc = bool(s1_nonc and info.get("NONC", "") == s1_nonc)
                        attempt_reason = "post_llb_stayed_securerom_no_pwnd" if (not s1_has_pwnd and same_nonc) else "post_llb_stayed_securerom"
                        dirty_nonc = info.get("NONC", "") or s1_nonc
                        print("  [!] Device stayed in SecureROM DFU after LLB — re-enter fresh DFU to retry...", flush=True)
                        break
                    if info.get("MODE") == "Recovery":
                        attempt_reason = "post_llb_recovery"
                        recovery_hits += 1
                        llb_bnch = _extract_img4_bnch(llb_img4)
                        rec_nonc = info.get("NONC", "").strip().lower()
                        bnch_mismatch = bool(llb_bnch and rec_nonc and not (llb_bnch.startswith(rec_nonc) or rec_nonc.startswith(llb_bnch)))
                        if recovery_hits == 1 and rec_nonc:
                            first_rec_nonc = rec_nonc
                        random_nonc = bool(first_rec_nonc and rec_nonc and first_rec_nonc != rec_nonc)
                        if bnch_mismatch and recovery_hits >= 2 and random_nonc:
                            attempt_reason = "post_llb_recovery_random_nonc"
                            print(f"  [!] Device is generating a new random APNonce on every boot ({first_rec_nonc[:12]}... -> {rec_nonc[:12]}...); NVRAM boot-nonce generator is not locked.", flush=True)
                            print("  [!] Re-signing LLB to a one-time Recovery nonce cannot succeed; boot into stock iOS 15.8.8 once or re-run Step 1 to lock the generator.", flush=True)
                            need_reset = True
                            break
                        if bnch_mismatch and recovery_hits >= 2:
                            attempt_reason = "post_llb_recovery_bnch_mismatch"
                            print(f"  [!] Stale boot bundle detected: llb.img4 BNCH ({llb_bnch[:12]}...) != device Recovery NONC ({rec_nonc[:12]}...).", flush=True)
                            bdir = os.path.dirname(os.path.abspath(llb_img4))
                            if len(rec_nonc) in (40, 64) and all(c in "0123456789abcdef" for c in rec_nonc):
                                try:
                                    with open(os.path.join(bdir, ".last_device_nonc"), "w", encoding="utf-8") as nf:
                                        nf.write(rec_nonc + "\n")
                                except OSError:
                                    pass
                            meta_p = os.path.join(bdir, ".bundle_meta.json")
                            im4m_p = os.path.join(bdir, "im4m")
                            try:
                                if os.path.isfile(meta_p) and os.path.isfile(im4m_p):
                                    if '"device_apticket"' in open(meta_p, "r", encoding="utf-8").read():
                                        bak_p = os.path.join(bdir, "im4m.device_apticket.bak")
                                        if not os.path.isfile(bak_p):
                                            shutil.copy2(im4m_p, bak_p)
                            except OSError:
                                pass
                            for fn in ("llb.img4", "im4m", ".bundle_meta.json"):
                                sp = os.path.join(bdir, fn)
                                if os.path.isfile(sp):
                                    try:
                                        os.replace(sp, sp + ".stale")
                                    except OSError:
                                        pass
                            print(f"  [!] Quarantined stale bundle in {bdir} (*.stale) — re-run 'install' (if restored/installed elsewhere) or 'boot' to re-sign.", flush=True)
                            need_reset = True
                            break
                        if bnch_mismatch:
                            print(f"  [!] Device entered Recovery after LLB (BNCH {llb_bnch[:12]}... != NONC {rec_nonc[:12]}...) — saving auto-boot=true and retrying before quarantining...", flush=True)
                        else:
                            print("  [!] Device entered Recovery after LLB — saving auto-boot=true without rebooting...", flush=True)
                        if recovery_hits >= 2 and not bnch_mismatch:
                            print("  [!] Repeated post-LLB Recovery indicates stale device NVRAM (e.g. keybagd/auto-boot-once) or Preboot file mismatch.", flush=True)
                        need_reset = True
                        break
                    if not info and not replug_prompted and (time.time() - llb_done_t) >= 4.0:
                        replug_prompted = True
                        print("        [!] Stage-2 DFU waiting for USB re-enumeration — unplug & replug Lightning cable for 1s NOW (do NOT hold buttons)...", flush=True)
                    if id_bin and (time.time() - llb_done_t) >= 10.0:
                        try:
                            r_id = subprocess.run([id_bin, "-l"], capture_output=True, text=True, timeout=1.0)
                            if r_id.returncode == 0 and r_id.stdout.strip():
                                attempt_reason = "post_llb_normal_ios"
                                saw_normal = True
                                print("  [!] Device booted to normal iOS after LLB — re-enter DFU to retry.", flush=True)
                                break
                        except Exception:
                            pass
                    time.sleep(0.5)
                last_llb = _short_info(info)
                _log_raw(f"post-llb: {info}")
                if got_ready:
                    break
                if not attempt_reason:
                    attempt_reason = "post_llb_timeout"
                last_reason = attempt_reason
                attempt_reasons.append(attempt_reason)
                if need_reset:
                    fix_recovery_autoboot()
                    time.sleep(1.5)
                if attempt_reason == "post_llb_recovery_bnch_mismatch":
                    tgt_id = _target_id_for_board(board)
                    sys.stderr.write(
                        f"[!] Stale A10 LLB bundle detected (nonce mismatch; quarantined as *.stale). "
                        f"Re-run 'yigitzra1n prepare --target {tgt_id}' or retry boot to regenerate LLB.\n"
                    )
                    raise SystemExit(STALE_LLB_EXIT_CODE)
            else:
                p1_ctx = f", p1_rc={p1_rc}, p1_tail={p1_tail!r}" if (p1_rc is not None or p1_tail) else ""
                hist_ctx = f", history={attempt_reasons}" if attempt_reasons else ""
                raise RuntimeError(
                    f"Failed to upload patched LLB after 3 attempts "
                    f"(reason={last_reason}{hist_ctx}, s1_rc={last_s1_rc}, stage1={last_s1}, llb_rc={last_llb_rc}, "
                    f"llb_out={last_llb_out!r}, post_llb={last_llb}{p1_ctx}, log: {BOOT_LOG_PATH})"
                )

        if not is_pongo_connected():
            time.sleep(1.0)
            if a10_host.IS_LINUX and os.path.isfile(OPENRA1N) and os.path.isfile(PONGO_BIN):
                for o_try in range(1, 3):
                    print(f"  [3/5] Starting yigitzra1n A10 PongoOS stage{'' if o_try == 1 else f' (retry {o_try}/2)'}...", flush=True)
                    print("        (If stuck >5s on Apple logo or black screen, briefly unplug & replug Lightning cable)", flush=True)
                    _run_quiet([OPENRA1N, PONGO_BIN, "boot"], timeout=35, check=False)
                    o_deadline = time.time() + 8.0
                    while time.time() < o_deadline:
                        if is_pongo_connected():
                            break
                        time.sleep(0.25)
                    if is_pongo_connected():
                        break
                    time.sleep(1.0)
            if not (is_pongo_connected() or _is_pongo_visible_sysfs()):
                for p_try in range(1, 3):
                    print(f"  [3/5] Starting yigitzra1n A10 boot stage{'' if p_try == 1 else f' (retry {p_try}/2)'}...", flush=True)
                    print("        (If stuck >5s on Apple logo or black screen, briefly unplug & replug Lightning cable; use USB-A)", flush=True)
                    res, exp_to = _run_palera1n([PALERA1N, "-f", "-p", "-k", PONGO_BIN], timeout=90, check=False)
                    p_deadline = time.time() + 15.0
                    p_found = False
                    last_pe = 0
                    last_ps = False
                    while time.time() < p_deadline:
                        ok_p, err_p, seen_p = probe_pongo_usb()
                        last_pe, last_ps = err_p, seen_p
                        if ok_p:
                            p_found = True
                            break
                        if err_p == -3:
                            raise RuntimeError("Permission denied opening PongoOS USB (0x05ac:0x4141). Install /etc/udev/rules.d/70-yigitzra1n.rules or run with sudo.")
                        time.sleep(0.25)
                    if p_found or last_ps:
                        break
                    if p_try < 2:
                        if not exp_to:
                            print(f"  [!] Boot stage USB did not enumerate (err={last_pe}) — retrying...", flush=True)
                        time.sleep(1.5)
                    else:
                        tail = "\n".join((res.stdout or "").splitlines()[-8:])
                        raise RuntimeError(f"Boot stage failed to enter PongoOS USB (err={last_pe}, log: {BOOT_LOG_PATH})\n{tail}")

    pongo = PongoSession(timeout_sec=30.0)
    bootx_sent = False
    try:
        has_bootlogo = False
        if os.path.isfile(A10_BOOTLOGO_MOD):
            pongo.upload_file(A10_BOOTLOGO_MOD, "ygr_a10_bootlogo.bin")
            pongo.cmd("modload")
            has_bootlogo = True

        if direct_pongo:
            print("  [2/3] Booting native 15.8.8 Preboot bootstrap ramdisk...", flush=True)
            if not pongo_preloaded_stage1:
                use_rd = rd_dmg or PALERA1N_RD
                if not os.path.isfile(KPF_PONGO):
                    raise FileNotFoundError(f"Missing checkra1n-kpf-pongo ({KPF_PONGO}); run 'yigitzra1n prepare' first.")
                if not os.path.isfile(use_rd):
                    raise FileNotFoundError(f"Missing Stage 1 ramdisk ({use_rd}); run 'yigitzra1n prepare' first.")
                pongo.upload_file(KPF_PONGO, "checkra1n-kpf-pongo")
                pongo.cmd("modload")
                pongo.cmd(f"palera1n_flags {P1_RAMDISK_FLAGS}")
                pongo.upload_file(use_rd, os.path.basename(use_rd))
                pongo.cmd("ramdisk")
            args = boot_args or SPLIT_BOOT_ARGS
            print(f"  [3/3] Handing off to 15.8.8 kernel ({args})...", flush=True)
            pongo.cmd(f"xargs {args}")
            if "-v" in args.split() or not has_bootlogo:
                pongo.cmd("xfb")
            elif has_bootlogo:
                pongo.cmd("bootlogo")
            pongo.cmd("bootx", wait=False)
            bootx_sent = True
            print("[*] Stage 1 bootstrap ramdisk handoff sent. Waiting for USB stream...", flush=True)
            return

        print("  [4/5] Loading yigitzra1n boot logo, SEP firmware, kernel patches & overlay...", flush=True)

        if not direct_pongo and sep_im4p:
            pongo.upload_file(SEP_RACER, "sep_racer")
            pongo.cmd("modload")
            pongo.upload_file(sep_im4p, os.path.basename(sep_im4p))
            pongo.cmd("sep payload")
            pongo.cmd("sep sep_flag 0x12")
            pongo.cmd("sep pwn")

        pongo.upload_file(KPF_PONGO, "checkra1n-kpf-pongo")
        pongo.cmd("modload")
        pongo.cmd(f"palera1n_flags {P1_FLAGS if with_overlay else P1_RAMDISK_FLAGS}")

        use_rd = rd_dmg or PALERA1N_RD
        pongo.upload_file(use_rd, os.path.basename(use_rd))
        pongo.cmd("ramdisk")

        if with_overlay:
            if not os.path.isfile(BINPACK_DMG):
                raise FileNotFoundError(f"Missing ygr_binpack.dmg ({BINPACK_DMG}); run 'yigitzra1n prepare --target d111_ios18' first.")
            pongo.upload_file(BINPACK_DMG, "ygr_binpack.dmg")
            pongo.cmd("overlay")

        args = boot_args or (DEFAULT_BOOT_ARGS if with_overlay else SPLIT_BOOT_ARGS)
        print(f"  [5/5] Handing off to kernel ({args})...", flush=True)
        pongo.cmd(f"xargs {args}")
        if "-v" in args.split() or not has_bootlogo:
            pongo.cmd("xfb")
        elif has_bootlogo:
            pongo.cmd("bootlogo")
        pongo.cmd("bootx", wait=False)
        bootx_sent = True
        if with_overlay:
            dev_short = "iPhone 7" if board in ("d101ap", "d10ap") else "iPhone 7 Plus"
            ios_ver = os.environ.get("YGR_IOS_VER") or "18.7.12"
            print(f"[+] Boot handoff complete! {dev_short} is starting iOS {ios_ver}.", flush=True)
        else:
            print("[+] Installer ramdisk booted. Waiting for USB...", flush=True)
    finally:
        pongo.close(after_bootx=bootx_sent)

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--llb", default=None)
    ap.add_argument("--sep", default=None)
    ap.add_argument("--ramdisk", default=None)
    ap.add_argument("--boot-args", default=None)
    ap.add_argument("--ecid", default=None)
    ap.add_argument("--no-overlay", action="store_true")
    ap.add_argument("--direct-pongo", action="store_true")
    ap.add_argument("--board", default="d111ap", choices=["d111ap", "d101ap", "d11ap", "d10ap"])
    args = ap.parse_args()
    boot_a10(args.llb, args.sep, args.ramdisk, args.boot_args, with_overlay=not args.no_overlay, expected_ecid=args.ecid, direct_pongo=args.direct_pongo, board=args.board)

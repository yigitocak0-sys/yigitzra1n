#!/usr/bin/env python3

from __future__ import annotations

import hashlib
import os
import shutil
import socket
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

_BUNDLED_MAC_BIN = Path(__file__).resolve().parent.parent / "tools/host_bin/macos-universal"
if os.uname().sysname == "Darwin" and _BUNDLED_MAC_BIN.is_dir():
    _cur_path = os.environ.get("PATH", "")
    if str(_BUNDLED_MAC_BIN) not in _cur_path.split(":"):
        os.environ["PATH"] = f"{_BUNDLED_MAC_BIN}:{_cur_path}" if _cur_path else str(_BUNDLED_MAC_BIN)

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()

def find_free_port(start: int = 2230) -> int:
    for port in range(start, start + 100):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    return start

def detect_target_device() -> tuple[str, str]:
    if not shutil.which("idevice_id") or not shutil.which("ideviceinfo"):
        return "", ""
    try:
        out = subprocess.check_output(["idevice_id", "-l"], text=True, stderr=subprocess.DEVNULL, timeout=3.0)
    except Exception:
        return "", ""
    for line in out.splitlines():
        uid = line.strip()
        if not uid or uid.startswith(("SSHRD", "ffffffff")):
            continue
        for extra in (["-s"], []):
            try:
                ptype = subprocess.check_output(
                    ["ideviceinfo", "-u", uid, *extra, "-k", "ProductType"],
                    text=True,
                    stderr=subprocess.DEVNULL,
                    timeout=3.0,
                ).strip()
                if ptype in ("iPhone8,1", "iPhone8,2", "iPhone9,1", "iPhone9,2", "iPhone9,3", "iPhone9,4"):
                    return uid, ptype
            except Exception:
                continue
    return "", ""

def detect_target_udid() -> str:
    uid, _ = detect_target_device()
    return uid

class UsbSshConnectionError(RuntimeError):
    """Raised when iOS SSH over USB is unreachable (device unplugged, not booted, or key missing)."""


def _find_a10_ssh_key() -> str:
    root = Path(__file__).resolve().parent.parent
    cands = [
        root / "build/d111_ios18/deps/ssh/ygr_a10_ed25519",
        root / "build/d111_ios26/deps/ssh/ygr_a10_ed25519",
        Path.home() / ".local/share/yigitzra1n/build/d111_ios18/deps/ssh/ygr_a10_ed25519",
        Path.home() / ".local/share/yigitzra1n/build/d111_ios26/deps/ssh/ygr_a10_ed25519",
        Path.home() / "Library/Application Support/yigitzra1n/build/d111_ios18/deps/ssh/ygr_a10_ed25519",
        Path.home() / "Library/Application Support/yigitzra1n/build/d111_ios26/deps/ssh/ygr_a10_ed25519",
    ]
    for c in cands:
        if c.is_file():
            try:
                os.chmod(c, 0o600)
            except OSError:
                pass
            return str(c)
    return ""

@contextmanager
def open_usb_ssh(host: str = "127.0.0.1", explicit_port: int = 0, password: str = "alpine", wait_tries: int = 12):
    if not shutil.which("ssh"):
        raise RuntimeError("Missing required tool: ssh")

    is_local = host in ("127.0.0.1", "localhost")
    udid, ptype = detect_target_device() if is_local else ("", "")
    is_a10 = ptype in ("iPhone9,1", "iPhone9,2", "iPhone9,3", "iPhone9,4")
    ssh_key = _find_a10_ssh_key() if is_a10 else ""
    remote_port = 2222 if is_a10 else 22
    if not ssh_key and not shutil.which("sshpass"):
        raise RuntimeError("Missing required tool: sshpass")

    port = explicit_port if explicit_port > 0 else (find_free_port() if is_local else remote_port)
    iproxy_proc = None
    master_proc = None
    cm_dir = tempfile.mkdtemp(prefix="ygssh_", dir="/tmp")
    cm_sock = os.path.join(cm_dir, "s")

    def auth_opts() -> list[str]:
        if ssh_key:
            return ["-i", ssh_key, "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes"]
        return ["-o", "PubkeyAuthentication=no", "-o", "PreferredAuthentications=password"]

    def base_opts(p: int) -> list[str]:
        return [
            "-o", "StrictHostKeyChecking=no",
            "-o", "UserKnownHostsFile=/dev/null",
            "-o", "LogLevel=ERROR",
            *auth_opts(),
            "-o", "ConnectTimeout=4",
            "-p", str(p),
        ]

    def ssh_opts(p: int) -> list[str]:
        return [
            "-o", "StrictHostKeyChecking=no",
            "-o", "UserKnownHostsFile=/dev/null",
            "-o", "LogLevel=ERROR",
            *auth_opts(),
            "-o", "ControlMaster=no",
            "-o", f"ControlPath={cm_sock}",
            "-o", "ConnectTimeout=4",
            "-p", str(p),
        ]

    try:
        if is_local and explicit_port == 0 and shutil.which("iproxy"):
            cmd = ["iproxy"]
            if udid:
                cmd += ["-u", udid]
            help_txt = subprocess.run(["iproxy", "--help"], capture_output=True, text=True).stdout
            if "LOCAL_PORT:DEVICE_PORT" in help_txt:
                cmd.append(f"{port}:{remote_port}")
            else:
                cmd += [str(port), str(remote_port)]
            iproxy_proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(0.5)

        ready = False
        for _ in range(wait_tries):
            if os.path.exists(cm_sock):
                try:
                    os.unlink(cm_sock)
                except OSError:
                    pass
            master_cmd = (["ssh"] if ssh_key else ["sshpass", "-p", password, "ssh"]) + [
                "-M", "-N",
                "-o", "ControlPersist=no",
                "-o", f"ControlPath={cm_sock}",
                *base_opts(port),
                f"root@{host}",
            ]
            master_proc = subprocess.Popen(
                master_cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            deadline = time.time() + 6.0
            while time.time() < deadline:
                if os.path.exists(cm_sock):
                    try:
                        chk = subprocess.run(
                            ["ssh", "-O", "check", "-o", f"ControlPath={cm_sock}", "-p", str(port), f"root@{host}"],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            timeout=3.0,
                        )
                    except subprocess.TimeoutExpired:
                        chk = None
                    if chk is not None and chk.returncode == 0:
                        ready = True
                        break
                if master_proc.poll() is not None:
                    break
                time.sleep(0.1)
            if ready:
                break
            if master_proc.poll() is None:
                master_proc.terminate()
                try:
                    master_proc.wait(timeout=2.0)
                except Exception:
                    master_proc.kill()
            master_proc = None
            time.sleep(1.5)

        if not ready:
            if is_local and not udid:
                raise UsbSshConnectionError(
                    "No booted supported iPhone detected over USB. Boot into iOS 16/18/26, unlock & Trust this computer, and keep USB connected."
                )
            if is_a10 and not ssh_key:
                raise UsbSshConnectionError(
                    f"Could not connect to iOS SSH on {ptype} (missing A10 SSH key ygr_a10_ed25519 and password SSH failed). Re-run from the machine that prepared/installed this device."
                )
            raise UsbSshConnectionError(
                "Could not connect to iOS SSH over USB. Boot into iOS 16/18/26, keep USB connected, and verify Dropbear/OpenSSH is running."
            )

        yield host, port, password, ssh_opts(port)
    finally:
        try:
            if os.path.exists(cm_sock):
                subprocess.run(
                    ["ssh", "-O", "exit", "-o", f"ControlPath={cm_sock}", "-p", str(port), f"root@{host}"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=2.0,
                )
        except Exception:
            pass
        if master_proc is not None and master_proc.poll() is None:
            master_proc.terminate()
            try:
                master_proc.wait(timeout=2.0)
            except Exception:
                master_proc.kill()
        shutil.rmtree(cm_dir, ignore_errors=True)
        if iproxy_proc is not None:
            iproxy_proc.terminate()
            try:
                iproxy_proc.wait(timeout=2.0)
            except Exception:
                iproxy_proc.kill()

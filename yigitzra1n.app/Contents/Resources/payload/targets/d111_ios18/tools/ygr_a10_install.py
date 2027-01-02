#!/usr/bin/env python3
from __future__ import annotations
import argparse
import errno
import os
import plistlib
import re
import select
import socket
import struct
import subprocess
import sys
import tempfile
import time

USBMUXD_SOCK = "/var/run/usbmuxd"
YGR_MAGIC = 0x31524759
YGR_PORT = 41818
(
    OP_PING,
    OP_LISTDIR,
    OP_PUT,
    OP_EXEC,
    OP_UNTAR,
    OP_SPLIT,
    OP_RM,
    OP_SYMLINK,
    OP_RENAME,
    OP_READFILE,
    OP_MKDIR,
    OP_REBOOT,
    OP_APFS_DELETE,
) = range(1, 14)

def _sock_recv_exact(sock: socket.socket, n: int, timeout: float | None = None, closed_msg: str = "socket closed") -> bytes:
    to = timeout if timeout is not None else sock.gettimeout()
    deadline = (time.monotonic() + to) if (to is not None and to > 0) else None
    buf = bytearray()
    while len(buf) < n:
        try:
            chunk = sock.recv(n - len(buf))
        except (BlockingIOError, InterruptedError) as exc:
            if isinstance(exc, BlockingIOError) or getattr(exc, "errno", None) in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EINTR):
                rem = (deadline - time.monotonic()) if deadline is not None else 5.0
                if rem <= 0:
                    raise TimeoutError("Timed out reading from USB stream") from exc
                r, _, _ = select.select([sock], [], [], min(1.0, rem))
                if not r and deadline is not None and time.monotonic() >= deadline:
                    raise TimeoutError("Timed out reading from USB stream") from exc
                continue
            raise
        if not chunk:
            raise ConnectionError(closed_msg)
        buf.extend(chunk)
    return bytes(buf)

def _sock_send_all(sock: socket.socket, data: bytes | memoryview, timeout: float | None = None) -> None:
    view = memoryview(data)
    total = len(view)
    sent = 0
    to = timeout if timeout is not None else sock.gettimeout()
    deadline = (time.monotonic() + to) if (to is not None and to > 0) else None
    while sent < total:
        try:
            n = sock.send(view[sent:])
        except (BlockingIOError, InterruptedError) as exc:
            if isinstance(exc, BlockingIOError) or getattr(exc, "errno", None) in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EINTR):
                rem = (deadline - time.monotonic()) if deadline is not None else 5.0
                if rem <= 0:
                    raise TimeoutError("Timed out writing to USB stream") from exc
                _, w, _ = select.select([], [sock], [], min(1.0, rem))
                if not w and deadline is not None and time.monotonic() >= deadline:
                    raise TimeoutError("Timed out writing to USB stream") from exc
                continue
            raise
        if n <= 0:
            raise ConnectionError("YGR1 stream closed during send")
        sent += n

def _usbmux_recv_exact(sock: socket.socket, n: int) -> bytes:
    return _sock_recv_exact(sock, n, closed_msg="usbmuxd closed socket")

def _usbmux_rpc(sock: socket.socket, payload: dict, tag: int = 1) -> dict:
    body = plistlib.dumps(payload)
    _sock_send_all(sock, struct.pack("<IIII", 16 + len(body), 1, 8, tag) + body)
    rlen, rver, rmsg, rtag = struct.unpack("<IIII", _usbmux_recv_exact(sock, 16))
    if rver != 1 or rmsg != 8 or rtag != tag:
        raise RuntimeError(f"bad usbmuxd reply header ver={rver} msg={rmsg} tag={rtag} want_tag={tag}")
    if rlen < 16 or rlen > 1048576:
        raise RuntimeError(f"bad usbmuxd reply len {rlen}")
    obj = plistlib.loads(_usbmux_recv_exact(sock, rlen - 16))
    if not isinstance(obj, dict):
        raise RuntimeError("usbmuxd reply is not a plist dict")
    return obj

def _usbmux_list_usb_devices(timeout: float = 3.0) -> list[tuple[int, str]]:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(USBMUXD_SOCK)
        resp = _usbmux_rpc(s, {
            "MessageType": "ListDevices",
            "ClientVersionString": "yigitzra1n-v5",
            "ProgName": "yigitzra1n",
        }, tag=1)
        devs: list[tuple[int, str]] = []
        for entry in resp.get("DeviceList", []):
            props = entry.get("Properties", {})
            if props.get("ConnectionType", "USB") != "USB":
                continue
            did = int(props.get("DeviceID", entry.get("DeviceID", 0)))
            serial = str(props.get("SerialNumber", ""))
            if did > 0:
                devs.append((did, serial))
        devs.sort(key=lambda item: (0 if ("yigitzra" in item[1].lower() or "a10_installer" in item[1].lower()) else 1, -item[0]))
        return devs
    finally:
        try:
            s.close()
        except Exception:
            pass

def _usbmux_connect_port(device_id: int, port: int, timeout: float = 5.0) -> tuple[socket.socket | None, int]:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(USBMUXD_SOCK)
        resp = _usbmux_rpc(s, {
            "MessageType": "Connect",
            "ClientVersionString": "yigitzra1n-v5",
            "ProgName": "yigitzra1n",
            "DeviceID": int(device_id),
            "PortNumber": socket.htons(int(port)),
        }, tag=2)
        num = int(resp.get("Number", -1))
        if num == 0:
            return s, 0
        s.close()
        return None, num
    except Exception:
        try:
            s.close()
        except Exception:
            pass
        raise

def _pick_free_local_port(preferred: int = YGR_PORT) -> int:
    for port in (preferred, 0):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", port))
            return int(s.getsockname()[1])
        except OSError:
            pass
        finally:
            try:
                s.close()
            except Exception:
                pass
    return preferred

def _is_ygr_serial(serial: str) -> bool:
    sl = (serial or "").lower()
    return ("yigitzra" in sl) or ("a10_installer" in sl)

def _probe_lockdownd_type(device_id: int, timeout: float = 2.0) -> str:
    s = None
    try:
        s, rc = _usbmux_connect_port(device_id, 62078, timeout=timeout)
        if rc != 0 or s is None:
            return ""
        s.settimeout(timeout)
        req = plistlib.dumps({"Request": "QueryType"}, fmt=plistlib.FMT_XML)
        s.sendall(struct.pack(">I", len(req)) + req)
        hdr = _usbmux_recv_exact(s, 4)
        (rlen,) = struct.unpack(">I", hdr)
        if rlen <= 0 or rlen > 65536:
            return ""
        resp = plistlib.loads(_usbmux_recv_exact(s, rlen))
        if isinstance(resp, dict):
            return str(resp.get("Type", "") or "")
        return ""
    except Exception:
        return ""
    finally:
        if s is not None:
            try:
                s.close()
            except Exception:
                pass

class YgrStreamClient:
    def __init__(self, iproxy_bin: str, local_port: int = 0):
        self.iproxy_bin = iproxy_bin
        self.local_port = local_port or _pick_free_local_port(YGR_PORT)
        self.proxy: subprocess.Popen | None = None
        self.proxy_log = None
        self.sock: socket.socket | None = None
        self._last_probe: dict = {}

    def _close_proxy(self) -> None:
        if self.proxy:
            try:
                self.proxy.terminate()
                self.proxy.wait(timeout=3.0)
            except Exception:
                try:
                    self.proxy.kill()
                    self.proxy.wait(timeout=2.0)
                except Exception:
                    pass
            self.proxy = None
        if self.proxy_log:
            try:
                self.proxy_log.close()
            except Exception:
                pass
            self.proxy_log = None

    def _read_proxy_log(self) -> str:
        if not self.proxy_log:
            return ""
        try:
            self.proxy_log.flush()
            self.proxy_log.seek(0)
            return self.proxy_log.read().decode("utf-8", errors="replace").strip()
        except Exception:
            return ""

    def _iproxy_cmd(self, legacy: bool = False) -> list[str]:
        if legacy:
            return [self.iproxy_bin, str(self.local_port), str(YGR_PORT)]
        try:
            r = subprocess.run([self.iproxy_bin, "--help"], capture_output=True, text=True, timeout=3.0)
            help_txt = (r.stdout or "") + "\n" + (r.stderr or "")
            if "LOCAL_PORT:DEVICE_PORT" in help_txt or "LOCAL_PORT:REMOTE_PORT" in help_txt or "-l," in help_txt:
                return [self.iproxy_bin, f"{self.local_port}:{YGR_PORT}"]
            if "LOCAL_TCP_PORT" in help_txt and "DEVICE_TCP_PORT" in help_txt:
                return [self.iproxy_bin, str(self.local_port), str(YGR_PORT)]
        except Exception:
            pass
        return [self.iproxy_bin, f"{self.local_port}:{YGR_PORT}"]

    def _try_direct_usbmux(self, deadline: float) -> tuple[bool, str]:
        self._last_probe = {
            "has_matched": False,
            "normal_ios": [],
            "ambiguous": [],
            "normal_ios_only": False,
            "saw_refused": False,
            "saw_conn_refused": False,
            "dev_count": 0,
        }
        if not os.path.exists(USBMUXD_SOCK):
            return False, "usbmuxd socket missing"
        rem = deadline - time.monotonic()
        if rem <= 0:
            return False, "deadline expired"
        devs = _usbmux_list_usb_devices(timeout=min(2.0, rem))
        self._last_probe["dev_count"] = len(devs)
        matched: list[tuple[int, str]] = [(did, ser) for did, ser in devs if _is_ygr_serial(ser)]
        unmatched: list[tuple[int, str]] = [(did, ser) for did, ser in devs if not _is_ygr_serial(ser)]
        self._last_probe["has_matched"] = bool(matched)
        candidates: list[tuple[int, str]] = matched if matched else unmatched
        if not candidates:
            return False, "usbmuxd sees no USB devices yet"
        last_detail = "usbmuxd sees no matching installer device yet"
        normal_ios: list[str] = []
        ambiguous: list[str] = []
        for did, serial in candidates:
            is_ygr = 1 if _is_ygr_serial(serial) else 0
            rem = deadline - time.monotonic()
            if rem <= 0:
                break
            op_to = min(2.0, rem)
            try:
                sock, rc = _usbmux_connect_port(did, YGR_PORT, timeout=op_to)
            except (BlockingIOError, socket.timeout, TimeoutError):
                raise
            except (ConnectionRefusedError, FileNotFoundError) as exc:
                self._last_probe["saw_conn_refused"] = True
                last_detail = f"usbmuxd Connect(dev={did}, is_ygr_serial={is_ygr}) Connection refused: {exc}"
                continue
            except Exception as exc:
                if "Connection refused" in str(exc) or getattr(exc, "errno", None) == 111:
                    self._last_probe["saw_conn_refused"] = True
                last_detail = f"usbmuxd Connect(dev={did}, is_ygr_serial={is_ygr}) error: {type(exc).__name__}: {exc}"
                continue
            if rc != 0 or sock is None:
                if rc == 3:
                    self._last_probe["saw_refused"] = True
                if not is_ygr:
                    ld_to = min(1.5, max(0.3, deadline - time.monotonic()))
                    ld_type = _probe_lockdownd_type(did, timeout=ld_to)
                    if ld_type == "com.apple.mobile.lockdown":
                        desc = f"dev={did}, serial={serial!r}, is_ygr_serial=0, lockdownd={ld_type}"
                        normal_ios.append(desc)
                        last_detail = (
                            f"normal iOS detected ({desc}, port {YGR_PORT} returned {rc})"
                        )
                        continue
                    desc = f"dev={did}, serial={serial!r}, is_ygr_serial=0, lockdownd={ld_type or 'none'}, port_{YGR_PORT}_rc={rc}"
                    ambiguous.append(desc)
                    last_detail = f"ambiguous USB device ({desc})"
                    continue
                last_detail = (
                    f"usbmuxd Connect(dev={did}, serial={serial!r}, is_ygr_serial={is_ygr}, port={YGR_PORT}) returned {rc}"
                )
                continue
            try:
                ping_to = min(8.0, max(1.0, deadline - time.monotonic()))
                sock.settimeout(ping_to)
                self.sock = sock
                prc, body = self._rpc(OP_PING, b"", timeout=ping_to)
                if prc == 0 and body.strip() == "yigitzra1n-v5-a10-installer-native":
                    print(
                        f"[+] Connected to installer over direct usbmuxd ({serial or f'dev#{did}'}, is_ygr_serial={is_ygr}): {body}",
                        flush=True,
                    )
                    return True, ""
                last_detail = f"unexpected ping rc={prc} is_ygr_serial={is_ygr} body={body[:80]!r}"
            except Exception as exc:
                last_detail = f"ping failed on dev={did} ({serial!r}, is_ygr_serial={is_ygr}): {type(exc).__name__}: {exc}"
            if self.sock:
                try:
                    self.sock.close()
                except Exception:
                    pass
                self.sock = None
        self._last_probe["normal_ios"] = normal_ios
        self._last_probe["ambiguous"] = ambiguous
        self._last_probe["normal_ios_only"] = (
            (not matched) and bool(normal_ios) and (len(normal_ios) == len(unmatched))
        )
        return False, last_detail

    @staticmethod
    def _linux_apple_usb_pids() -> list[str]:
        if not sys.platform.startswith("linux"):
            return []
        pids: list[str] = []
        base = "/sys/bus/usb/devices"
        try:
            for d in os.listdir(base):
                vp = os.path.join(base, d, "idVendor")
                pp = os.path.join(base, d, "idProduct")
                if os.path.isfile(vp) and os.path.isfile(pp):
                    vid = open(vp, errors="ignore").read().strip().lower()
                    if vid == "05ac":
                        pid = open(pp, errors="ignore").read().strip().lower()
                        pids.append(f"05ac:{pid}")
        except OSError:
            pass
        return sorted(set(pids))

    @classmethod
    def _linux_has_mux_usb_device(cls) -> bool:
        for vp in cls._linux_apple_usb_pids():
            pid = vp.split(":", 1)[1] if ":" in vp else ""
            if pid == "8600" or (len(pid) == 4 and pid[:3] in ("129", "12a")):
                return True
        return False

    @staticmethod
    def _recover_linux_usbmuxd(mode: str) -> bool:
        if not sys.platform.startswith("linux"):
            return False
        pfx = [] if os.geteuid() == 0 else ["sudo", "-n"]
        if mode == "wedged":
            try:
                r_k = subprocess.run(
                    [*pfx, "systemctl", "stop", "usbmuxd"],
                    capture_output=True, text=True, timeout=10.0, check=False,
                )
            except (subprocess.TimeoutExpired, OSError):
                return False
            if r_k.returncode != 0:
                return False
            time.sleep(0.25)
        try:
            r_s = subprocess.run(
                [*pfx, "systemctl", "start", "usbmuxd"],
                capture_output=True, text=True, timeout=10.0, check=False,
            )
        except (subprocess.TimeoutExpired, OSError):
            return False
        return r_s.returncode == 0

    @staticmethod
    def _probe_linux_usbmuxd() -> str:
        if not os.path.exists(USBMUXD_SOCK):
            return "stopped"
        try:
            _usbmux_list_usb_devices(timeout=1.5)
            return "ok"
        except (BlockingIOError, socket.timeout, TimeoutError):
            return "wedged"
        except (ConnectionRefusedError, FileNotFoundError):
            return "stopped"
        except PermissionError:
            return "perm"
        except OSError as exc:
            if exc.errno in (11, 110):
                return "wedged"
            if exc.errno in (2, 111):
                return "stopped"
            return "error"

    def connect(self, timeout_sec: float = 150.0) -> None:
        use_direct = True if sys.platform.startswith("linux") else os.path.exists(USBMUXD_SOCK)
        direct_disabled = False
        direct_failures = 0
        last_nudge = 0.0
        mux_usb_seen_at = 0.0
        normal_ios_seen_at = 0.0
        refused_seen_at = 0.0
        refused_nudges = 0
        warned_normal_ios = False
        warned_ambiguous = False
        warned_sudo = False
        warned_replug = False
        legacy_syntax = False
        port_retries = 0
        cmd: list[str] = []
        last_err = ""
        first_err = ""
        last_ambiguous: list[str] = []
        last_normal_ios: list[str] = []
        connect_start = time.monotonic()
        deadline = connect_start + timeout_sec
        if sys.platform.startswith("linux"):
            st0 = self._probe_linux_usbmuxd()
            has_mux_usb0 = self._linux_has_mux_usb_device()
            if has_mux_usb0:
                mux_usb_seen_at = time.monotonic()
            if st0 == "wedged" or (st0 == "stopped" and has_mux_usb0):
                if self._recover_linux_usbmuxd(st0):
                    time.sleep(0.6)
                elif not warned_sudo and st0 == "wedged":
                    warned_sudo = True
                    print(
                        "  [!] Linux usbmuxd socket is unresponsive; if USB fails to connect, restart usbmuxd (`sudo systemctl restart usbmuxd`).",
                        flush=True,
                    )
                last_nudge = time.monotonic()
        try:
            while time.monotonic() < deadline:
                if sys.platform.startswith("linux"):
                    if self._linux_has_mux_usb_device():
                        if mux_usb_seen_at == 0.0:
                            mux_usb_seen_at = time.monotonic()
                    else:
                        mux_usb_seen_at = 0.0
                if not use_direct and not direct_disabled and os.path.exists(USBMUXD_SOCK) and self.proxy is None:
                    use_direct = True
                if use_direct:
                    self._close_proxy()
                    mux_state = "ok"
                    detail = ""
                    try:
                        ok, detail = self._try_direct_usbmux(deadline)
                        if ok:
                            return
                        probe = self._last_probe or {}
                        if probe.get("ambiguous"):
                            last_ambiguous = list(probe["ambiguous"])
                        if probe.get("normal_ios"):
                            last_normal_ios = list(probe["normal_ios"])
                        if detail == "usbmuxd socket missing" or probe.get("saw_conn_refused") or ("Connection refused" in detail):
                            mux_state = "stopped"
                        last_err = detail
                        if not first_err and "sees no USB" not in detail and detail != "usbmuxd socket missing":
                            first_err = detail
                        direct_failures += 1
                    except (BlockingIOError, socket.timeout, TimeoutError) as exc:
                        last_err = f"direct usbmuxd hung: {type(exc).__name__}: {exc}"
                        if not first_err:
                            first_err = last_err
                        mux_state = "wedged"
                        direct_failures += 1
                    except (ConnectionRefusedError, FileNotFoundError) as exc:
                        last_err = f"direct usbmuxd idle/stopped: {exc}"
                        mux_state = "stopped"
                        direct_failures += 1
                    except OSError as exc:
                        last_err = f"direct usbmuxd error: {exc}"
                        if not first_err:
                            first_err = last_err
                        if exc.errno == 111 or "Connection refused" in str(exc):
                            mux_state = "stopped"
                            direct_failures += 1
                        else:
                            direct_disabled = True
                            use_direct = False
                    except Exception as exc:
                        last_err = f"direct usbmuxd error: {type(exc).__name__}: {exc}"
                        direct_failures += 1
                    now_m = time.monotonic()
                    probe = self._last_probe or {}
                    if probe.get("normal_ios_only"):
                        if normal_ios_seen_at == 0.0:
                            normal_ios_seen_at = now_m
                        if not warned_normal_ios:
                            warned_normal_ios = True
                            print(
                                f"  [!] Detected normal iOS device on USB instead of installer ramdisk ({'; '.join(last_normal_ios)}).",
                                flush=True,
                            )
                        if (now_m - normal_ios_seen_at) >= 6.0:
                            raise RuntimeError(
                                f"Device appears to be booted into normal iOS, not the A10 installer ramdisk "
                                f"({'; '.join(last_normal_ios)}; port {YGR_PORT} closed). "
                                "Unplug briefly, re-enter clean DFU (Power + Volume Down), and re-run install."
                            )
                    else:
                        normal_ios_seen_at = 0.0
                    if probe.get("ambiguous") and not warned_ambiguous:
                        warned_ambiguous = True
                        print(
                            f"  [!] Ambiguous USB device(s) without installer serial ({'; '.join(last_ambiguous)}).",
                            flush=True,
                        )
                    if probe.get("saw_refused") and not probe.get("normal_ios_only"):
                        if refused_seen_at == 0.0:
                            refused_seen_at = now_m
                    else:
                        refused_seen_at = 0.0
                    if not warned_replug and (now_m - connect_start) >= 18.0 and (
                        "sees no USB" in last_err or "socket missing" in last_err
                    ):
                        warned_replug = True
                        print(
                            "  [*] Still waiting for installer USB — if stuck >15s on Apple logo or black screen, "
                            "unplug & replug the Lightning cable once (use USB-A to Lightning).",
                            flush=True,
                        )
                    stale_empty = (
                        mux_state == "ok"
                        and detail == "usbmuxd sees no USB devices yet"
                        and mux_usb_seen_at > 0.0
                        and (now_m - mux_usb_seen_at) >= 8.0
                    )
                    stale_refused = (
                        mux_state == "ok"
                        and refused_seen_at > 0.0
                        and (now_m - refused_seen_at) >= 12.0
                        and refused_nudges < 3
                    )
                    need_recover = mux_state == "wedged" or stale_empty or stale_refused or (
                        mux_state == "stopped" and mux_usb_seen_at > 0.0 and (now_m - mux_usb_seen_at) >= 4.0
                    )
                    nudge_gap = 12.0 if stale_refused else 5.0
                    if sys.platform.startswith("linux") and need_recover and (now_m - last_nudge) >= nudge_gap:
                        last_nudge = now_m
                        if stale_refused:
                            refused_nudges += 1
                            refused_seen_at = now_m
                        rec_mode = "wedged" if (stale_empty or stale_refused) else mux_state
                        if self._recover_linux_usbmuxd(rec_mode):
                            time.sleep(0.6)
                            use_direct = True
                            continue
                        if not warned_sudo:
                            warned_sudo = True
                            print(
                                f"  [!] Linux usbmuxd is {mux_state} while iPhone USB is attached; run: sudo systemctl restart usbmuxd",
                                flush=True,
                            )
                    if use_direct and (not self.iproxy_bin or direct_failures < (12 if sys.platform.startswith("linux") else 90)):
                        sleep_s = min(0.8, max(0.0, deadline - time.monotonic()))
                        if sleep_s > 0:
                            time.sleep(sleep_s)
                        continue
                    use_direct = False
                    direct_failures = 0

                if self.proxy is None and self.iproxy_bin:
                    cmd = self._iproxy_cmd(legacy=legacy_syntax)
                    self.proxy_log = tempfile.TemporaryFile()
                    self.proxy = subprocess.Popen(
                        cmd,
                        stdout=self.proxy_log, stderr=subprocess.STDOUT,
                    )
                if self.proxy is not None and self.proxy.poll() is not None:
                    rc_p = self.proxy.returncode
                    out = self._read_proxy_log()
                    self._close_proxy()
                    if "Address already in use" in out and port_retries < 5:
                        port_retries += 1
                        self.local_port = _pick_free_local_port(0)
                        time.sleep(0.3)
                        continue
                    if not legacy_syntax and cmd and ":" in cmd[-1]:
                        legacy_syntax = True
                        time.sleep(0.5)
                        continue
                    raise RuntimeError(f"iproxy exited unexpectedly (rc={rc_p}): {out[-400:]}")
                rem = deadline - time.monotonic()
                if rem <= 0:
                    break
                if self.proxy is not None:
                    try:
                        s = socket.create_connection(("127.0.0.1", self.local_port), timeout=min(5.0, rem))
                        ping_to = min(10.0, max(1.0, deadline - time.monotonic()))
                        s.settimeout(ping_to)
                        self.sock = s
                        rc, body = self._rpc(OP_PING, b"", timeout=ping_to)
                        if rc == 0 and body.strip() == "yigitzra1n-v5-a10-installer-native":
                            print(f"[+] Connected to installer: {body}", flush=True)
                            return
                        last_err = f"unexpected ping rc={rc} body={body[:80]!r}"
                        s.close()
                        self.sock = None
                    except Exception as exc:
                        last_err = f"{type(exc).__name__}: {exc}"
                        if self.sock:
                            try:
                                self.sock.close()
                            except Exception:
                                pass
                            self.sock = None
                sleep_s = min(1.0, max(0.0, deadline - time.monotonic()))
                if sleep_s > 0:
                    time.sleep(sleep_s)
            pids = self._linux_apple_usb_pids()
            pid_hint = f"; visible Apple USB PIDs={pids}" if pids else ""
            first_hint = f"; first error: {first_err}" if (first_err and first_err != last_err) else ""
            amb_hint = f"; ambiguous devices={last_ambiguous}" if last_ambiguous else ""
            norm_hint = f"; normal iOS devices={last_normal_ios}" if last_normal_ios else ""
            raise TimeoutError(
                f"Timed out waiting for ygr_a10_installer USB stream (port {YGR_PORT}; last error: {last_err or 'no response'}{first_hint}{amb_hint}{norm_hint}{pid_hint})"
            )
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        if self.sock:
            try:
                self.sock.close()
            except Exception:
                pass
            self.sock = None
        self._close_proxy()

    def _recv_exact(self, n: int, timeout: float | None = None) -> bytes:
        assert self.sock is not None
        return _sock_recv_exact(self.sock, n, timeout=timeout, closed_msg="YGR1 stream closed unexpectedly")

    def _rpc_raw(self, op: int, arg: bytes, file_path: str | None = None, timeout: float = 120.0) -> tuple[int, bytes]:
        assert self.sock is not None
        self.sock.settimeout(timeout)
        flen = os.path.getsize(file_path) if file_path else 0
        _sock_send_all(self.sock, struct.pack("<IIQQ", YGR_MAGIC, op, len(arg), flen), timeout=timeout)
        if arg:
            _sock_send_all(self.sock, arg, timeout=timeout)
        if file_path:
            sent = 0
            last_pct = -5
            with open(file_path, "rb") as f:
                while True:
                    buf = f.read(262144)
                    if not buf:
                        break
                    _sock_send_all(self.sock, buf, timeout=timeout)
                    sent += len(buf)
                    if flen > 0:
                        pct = int(sent * 100 / flen)
                        if pct >= last_pct + 5 or sent == flen:
                            last_pct = pct
                            print(f"  [YGR1] {os.path.basename(file_path)}: {pct}% ({sent/1048576:.1f}/{flen/1048576:.1f} MB)", flush=True)
        hdr = self._recv_exact(16, timeout=timeout)
        magic, status, rlen = struct.unpack("<IiQ", hdr)
        if magic != YGR_MAGIC:
            raise RuntimeError(f"Bad YGR1 reply magic: {hex(magic)}")
        raw = self._recv_exact(rlen, timeout=timeout) if rlen else b""
        return status, raw

    def _rpc_raw_retry(self, op: int, arg: bytes, timeout: float = 120.0, max_retries: int = 2) -> tuple[int, bytes]:
        last_exc: Exception | None = None
        for attempt in range(max_retries + 1):
            try:
                return self._rpc_raw(op, arg, timeout=timeout)
            except (BrokenPipeError, ConnectionError, TimeoutError, BlockingIOError, OSError) as exc:
                last_exc = exc
                if attempt >= max_retries:
                    raise
                self.close()
                time.sleep(min(2.0, 0.8 * (attempt + 1)))
                self.connect(timeout_sec=45.0)
        assert last_exc is not None
        raise last_exc

    def _rpc(self, op: int, arg: bytes, file_path: str | None = None, timeout: float = 120.0) -> tuple[int, str]:
        status, raw = self._rpc_raw(op, arg, file_path=file_path, timeout=timeout)
        return status, raw.decode("utf-8", errors="replace")

    def listdir(self, path: str, check: bool = True) -> list[str]:
        rc, raw = self._rpc_raw_retry(OP_LISTDIR, path.encode("utf-8"), timeout=30.0)
        body = raw.decode("utf-8", errors="replace")
        if rc != 0:
            if check:
                raise RuntimeError(f"LISTDIR {path} failed ({rc}): {body}")
            return []
        return [ln.strip() for ln in body.splitlines() if ln.strip()]

    def put(self, local_path: str, remote_path: str, max_retries: int = 3) -> None:
        base = os.path.basename(local_path)
        arg = remote_path.encode("utf-8")
        last_exc: Exception | None = None
        for attempt in range(max_retries + 1):
            try:
                rc, body = self._rpc(OP_PUT, arg, file_path=local_path, timeout=900.0)
            except (BrokenPipeError, ConnectionError, TimeoutError, OSError) as exc:
                last_exc = exc
                if attempt >= max_retries:
                    raise ConnectionError(
                        f"Lost USB connection while transferring {base} -> {remote_path} "
                        f"after {max_retries + 1} attempts (last error: {type(exc).__name__}: {exc}). "
                        "Check your USB cable (avoid hubs/damaged Lightning cables) and retry Install."
                    ) from exc
                wait_s = min(3.0, 1.0 * (attempt + 1))
                print(
                    f"  [!] USB stream dropped during {base} ({type(exc).__name__}: {exc}) — "
                    f"reconnecting and retrying ({attempt + 1}/{max_retries}) in {wait_s:.0f}s...",
                    flush=True,
                )
                self.close()
                time.sleep(wait_s)
                try:
                    self.connect(timeout_sec=60.0)
                except Exception as recon_exc:
                    last_exc = recon_exc
                    if attempt + 1 >= max_retries:
                        raise ConnectionError(
                            f"Lost USB connection while transferring {base} -> {remote_path} "
                            f"and failed to reconnect ({type(recon_exc).__name__}: {recon_exc}). "
                            "Check that the device is still plugged in over USB and retry Install."
                        ) from recon_exc
                    continue
                continue
            if rc != 0:
                raise RuntimeError(f"PUT {remote_path} failed ({rc}): {body}")
            return
        if last_exc is not None:
            raise ConnectionError(f"PUT {remote_path} failed: {last_exc}") from last_exc

    def exec(self, argv: list[str], check: bool = True, timeout: float = 900.0) -> tuple[int, str]:
        payload = b"\x00".join(a.encode("utf-8") for a in argv) + b"\x00"
        rc, body = self._rpc(OP_EXEC, payload, timeout=timeout)
        if check and rc != 0:
            raise RuntimeError(f"EXEC {' '.join(argv)} failed ({rc}):\n{body}")
        return rc, body

    def untar(self, tar_path: str, dest_dir: str) -> str:
        payload = tar_path.encode("utf-8") + b"\x00" + dest_dir.encode("utf-8") + b"\x00"
        rc, body = self._rpc(OP_UNTAR, payload, timeout=900.0)
        if rc != 0:
            raise RuntimeError(f"UNTAR {tar_path} -> {dest_dir} failed ({rc}): {body}")
        return body

    def split_apfs(self) -> tuple[int, str]:
        return self._rpc(OP_SPLIT, b"", timeout=3800.0)

    def rm(self, path: str, check: bool = False) -> None:
        rc, body = self._rpc(OP_RM, path.encode("utf-8"), timeout=120.0)
        if check and rc != 0:
            raise RuntimeError(f"RM {path} failed ({rc}): {body}")

    def symlink(self, target: str, linkpath: str, check: bool = True) -> None:
        payload = target.encode("utf-8") + b"\x00" + linkpath.encode("utf-8") + b"\x00"
        rc, body = self._rpc(OP_SYMLINK, payload, timeout=30.0)
        if check and rc != 0:
            raise RuntimeError(f"SYMLINK {linkpath} -> {target} failed ({rc}): {body}")

    def rename(self, oldp: str, newp: str) -> int:
        payload = oldp.encode("utf-8") + b"\x00" + newp.encode("utf-8") + b"\x00"
        rc, _ = self._rpc(OP_RENAME, payload, timeout=30.0)
        return rc

    def readfile(self, path: str) -> str:
        rc, raw = self._rpc_raw_retry(OP_READFILE, path.encode("utf-8"), timeout=30.0)
        body = raw.decode("utf-8", errors="replace")
        if rc != 0:
            raise RuntimeError(f"READFILE {path} failed ({rc}): {body}")
        return body

    def readfile_bytes(self, path: str) -> bytes:
        rc, raw = self._rpc_raw_retry(OP_READFILE, path.encode("utf-8"), timeout=30.0)
        if rc != 0:
            raise RuntimeError(f"READFILE {path} failed ({rc}): {raw.decode('utf-8', 'replace')}")
        return raw

    def mkdir(self, path: str) -> None:
        rc, raw = self._rpc_raw_retry(OP_MKDIR, path.encode("utf-8"), timeout=30.0)
        body = raw.decode("utf-8", errors="replace")
        if rc != 0:
            raise RuntimeError(f"MKDIR {path} failed ({rc}): {body}")

    def apfs_delete(self, dev_path: str) -> tuple[int, str]:
        rc, raw = self._rpc_raw(OP_APFS_DELETE, dev_path.encode("utf-8"), timeout=120.0)
        return rc, raw.decode("utf-8", errors="replace")

    def reboot(self) -> None:
        try:
            self._rpc(OP_REBOOT, b"", timeout=15.0)
        except Exception:
            pass

def discover_apfs_volumes(cli: YgrStreamClient) -> tuple[str, str, dict[str, list[str]]]:
    devs = cli.listdir("/dev")
    best: tuple[str, str, dict[str, list[str]]] | None = None
    for cand_prefix in ("disk1s", "disk0s1s"):
        vol_re = re.compile(rf"^{re.escape(cand_prefix)}(\d+)$")
        slices = sorted((d for d in devs if vol_re.match(d)), key=lambda s: int(vol_re.match(s).group(1)))
        if not slices:
            continue
        c_dev = f"/dev/{cand_prefix[:-1]}"
        by_name: dict[str, list[str]] = {}
        for sl in slices:
            rc, out = cli.exec(["/System/Library/Filesystems/apfs.fs/apfs.util", "-p", f"/dev/{sl}"], check=False, timeout=30.0)
            name = out.strip().splitlines()[0].strip() if (rc in (0, 255) and out.strip()) else ""
            if name.startswith("Usage") or name.startswith("apfs.util") or len(name) > 40:
                name = ""
            by_name.setdefault(name, []).append(sl)
            print(f"  [apfs] /dev/{sl} -> {name or '(unnamed)'} (rc={rc})", flush=True)
        if "Preboot" in by_name:
            return cand_prefix, c_dev, by_name
        if best is None:
            best = (cand_prefix, c_dev, by_name)
    if best is not None:
        return best
    raise RuntimeError(f"No APFS slices found in /dev (devs={devs[:20]})")

def install_stage1_preboot(build_dir: str, boot_dir: str, ecid: str, iproxy_bin: str, board: str = "d111ap") -> None:
    import sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import a10_pipeline

    cli = YgrStreamClient(iproxy_bin)
    cli.connect()
    try:
        print("[1/4] Discovering APFS Preboot volume (stock iOS 15.8.8)...", flush=True)
        _, _, vols = discover_apfs_volumes(cli)
        preboot_vols = vols.get("Preboot", [])
        if len(preboot_vols) != 1:
            raise RuntimeError(f"Ambiguous Preboot layout: {preboot_vols}")
        preboot_dev = f"/dev/{preboot_vols[0]}"
        cli.exec(["/sbin/mount_apfs", preboot_dev, "/mnt6"])
        try:
            preboot_folder = cli.readfile("/mnt6/active").strip()
            if not preboot_folder or "/" in preboot_folder:
                raise RuntimeError(f"Unexpected /mnt6/active value: {preboot_folder!r}")

            print("[2/4] Capturing device's real 15.8.8 apticket.der (matching NVRAM boot-nonce)...", flush=True)
            ticket = b""
            for cand in (
                f"/mnt6/{preboot_folder}/System/Library/Caches/apticket.der",
                f"/mnt6/{preboot_folder}/usr/standalone/firmware/apticket.der",
            ):
                try:
                    data = cli.readfile_bytes(cand)
                    if len(data) > 1000 and b"IM4M" in data[:64]:
                        ticket = data
                        print(f"  [+] Captured live apticket.der ({len(data)} B) from {cand}", flush=True)
                        break
                except Exception:
                    pass
            if not ticket:
                raise RuntimeError(f"Could not read device apticket.der under /mnt6/{preboot_folder}")

            os.makedirs(boot_dir, exist_ok=True)
            im4m_path = os.path.join(boot_dir, "im4m")
            with open(im4m_path, "wb") as f:
                f.write(ticket)
            a10_pipeline.ensure_a10_boot_bundle(build_dir, boot_dir, ecid, board=board, force_rebuild=True, preserve_im4m=True)

            pb_tar = os.path.join(boot_dir, "preboot.tar")
            print(f"[3/4] Staging real-IM4M iOS 18 kernelcachd & DeviceTree into {preboot_dev}...", flush=True)
            tmp_pb = f"/mnt6/{preboot_folder}/.ygr_preboot.tar"
            cli.put(pb_tar, tmp_pb)
            print("  [tar] preboot:", cli.untar(tmp_pb, f"/mnt6/{preboot_folder}"), flush=True)
            cli.rm(tmp_pb, check=False)
        finally:
            cli.exec(["/sbin/umount", "/mnt6"], check=False)
        cli.exec(["/usr/sbin/nvram", "auto-boot=true"], check=False)
        try:
            with open(os.path.join(boot_dir, ".stage1_done"), "w", encoding="utf-8") as mf:
                mf.write(f"ecid={ecid}\nts={int(time.time())}\n")
        except Exception:
            pass
        print("[4/4] Stage 1 Preboot bootstrap complete! Rebooting for Stage 2...", flush=True)
        cli.reboot()
    finally:
        cli.close()

def install_a10(build_dir: str, boot_dir: str, overlay_tar: str, iproxy_bin: str, board: str = "d111ap") -> None:
    is_qc = board.lower() in ("d11ap", "d10ap")
    req_files = [
        overlay_tar,
        os.path.join(build_dir, "18images", "root.dmg"),
        os.path.join(build_dir, "18images", "os.dmg"),
        os.path.join(build_dir, "18images", "app.dmg"),
        os.path.join(boot_dir, "preboot.tar"),
        os.path.join(boot_dir, "cryptex.tar"),
    ]
    for rf in req_files:
        if not os.path.isfile(rf):
            raise FileNotFoundError(f"Missing required install artifact: {rf}")

    cli = YgrStreamClient(iproxy_bin)
    cli.connect()
    try:
        print("[1/7] Discovering APFS container layout...", flush=True)
        dev_prefix, c_dev, vols = discover_apfs_volumes(cli)
        preboot_vols = vols.get("Preboot", [])
        hw_vols = vols.get("Hardware", [])
        data_vols = vols.get("Data", [])
        existing_yg = vols.get("YGRoot18", [])
        if len(preboot_vols) != 1 or len(data_vols) != 1:
            raise RuntimeError(f"Ambiguous APFS layout: Preboot={preboot_vols}, Data={data_vols}")
        if len(hw_vols) != 1:
            raise RuntimeError(f"APFS Hardware volume missing or ambiguous ({hw_vols}); cannot wire FactoryData calibration links")
        preboot_dev = f"/dev/{preboot_vols[0]}"
        hw_dev = f"/dev/{hw_vols[0]}"

        if existing_yg:
            user_vols = vols.get("User", [])
            if not user_vols:
                print(f"[!] Leftover incomplete YGRoot18 volume(s) detected ({existing_yg}) with no User split — cleaning via APFSVolumeDelete...", flush=True)
                for yg_sl in existing_yg:
                    drc, dout = cli.apfs_delete(f"/dev/{yg_sl}")
                    if drc != 0:
                        raise RuntimeError(
                            f"Failed deleting leftover YGRoot18 (/dev/{yg_sl}, rc={drc}: {dout}). "
                            "Restore clean stock iOS 15.8.8 before running a fresh install."
                        )
                    print(f"  [+] Deleted leftover /dev/{yg_sl}: {dout}", flush=True)
                time.sleep(2.0)
                dev_prefix, c_dev, vols = discover_apfs_volumes(cli)
                existing_yg = vols.get("YGRoot18", [])
            if existing_yg:
                raise RuntimeError(
                    f"Existing YGRoot18 volume(s) detected ({existing_yg}). "
                    "Restore clean stock iOS 15.8.8 before running a fresh install."
                )

        vol_re = re.compile(rf"^{re.escape(dev_prefix)}(\d+)$")
        before = sorted(d for d in cli.listdir("/dev") if vol_re.match(d))
        print(f"[2/7] Creating fresh YGRoot18 APFS volume on {c_dev}...", flush=True)
        rc_mk, out_mk = cli.exec(["/sbin/newfs_apfs", "-A", "-D", "-o", "role=r", "-v", "YGRoot18", c_dev], timeout=120.0, check=False)
        if rc_mk != 0:
            if rc_mk == 73 or "File exists" in out_mk:
                raise SystemExit(
                    f"[!] An existing APFS system/recovery volume already exists on {c_dev} (slices={before}). "
                    "Restore clean stock iOS 15.8.8 in Finder/iTunes before running Install."
                )
            raise RuntimeError(f"EXEC /sbin/newfs_apfs -A -D -o role=r -v YGRoot18 {c_dev} failed ({rc_mk}):\n{out_mk}")
        time.sleep(2.0)
        after = sorted(d for d in cli.listdir("/dev") if vol_re.match(d))
        created = [d for d in after if d not in before]
        if len(created) != 1:
            raise RuntimeError(f"newfs_apfs created unexpected volume set: {created} (before={before}, after={after})")
        new_vol = created[0]
        vol_num = int(vol_re.match(new_vol).group(1))
        print(f"[+] Created YGRoot18 at /dev/{new_vol}", flush=True)

        print("[3/7] Streaming iPadOS 18.7.12 root.dmg & running apfs_invert...", flush=True)
        cli.exec(["/sbin/mount_apfs", f"/dev/{new_vol}", "/mnt8"])
        try:
            cli.put(os.path.join(build_dir, "18images", "root.dmg"), "/mnt8/root.dmg")
        finally:
            cli.exec(["/sbin/umount", "/mnt8"], check=False)
        cli.exec(["/System/Library/Filesystems/apfs.fs/apfs_invert", "-d", c_dev, "-s", str(vol_num), "-n", "root.dmg"], timeout=900.0)

        print("[4/7] Streaming SystemOS & AppOS cryptexes + v5 overlay + preboot...", flush=True)
        cli.exec(["/sbin/mount_apfs", preboot_dev, "/mnt6"])
        try:
            cli.exec(["/sbin/mount_apfs", f"/dev/{new_vol}", "/mnt8"])
            try:
                preboot_folder = cli.readfile("/mnt6/active").strip()
                if not preboot_folder or "/" in preboot_folder:
                    raise RuntimeError(f"Unexpected /mnt6/active value: {preboot_folder!r}")

                for p in ("/mnt6/cryptex1/current", "/mnt6/Cryptexes/OS", "/mnt6/Cryptexes/App"):
                    cli.mkdir(p)
                cli.put(os.path.join(build_dir, "18images", "os.dmg"), "/mnt6/cryptex1/current/os.dmg")
                cli.put(os.path.join(build_dir, "18images", "app.dmg"), "/mnt6/cryptex1/current/app.dmg")
                cli.put(overlay_tar, "/mnt8/ygr_overlay.tar")
                cli.put(os.path.join(boot_dir, "preboot.tar"), "/mnt8/preboot.tar")
                cli.put(os.path.join(boot_dir, "cryptex.tar"), "/mnt8/cryptex.tar")

                bb_label = "Qualcomm Mav16" if is_qc else "Intel ICE16"
                print(f"[5/7] Extracting overlay, preboot, cryptex & verifying {bb_label} Baseband/FDR...", flush=True)
                for d in (
                    "/mnt8/Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin",
                    "/mnt8/Library/Audio/Tunings/J171",
                    "/mnt8/Library/Audio/Tunings/J172",
                    "/mnt8/System/Library/Carrier Bundles/iPhone",
                ):
                    cli.rm(d)

                print("  [tar] overlay:", cli.untar("/mnt8/ygr_overlay.tar", "/mnt8"), flush=True)
                print("  [tar] preboot:", cli.untar("/mnt8/preboot.tar", f"/mnt6/{preboot_folder}"), flush=True)
                print("  [tar] cryptex:", cli.untar("/mnt8/cryptex.tar", "/mnt6/cryptex1/current"), flush=True)
                for tmp in ("/mnt8/ygr_overlay.tar", "/mnt8/preboot.tar", "/mnt8/cryptex.tar"):
                    cli.rm(tmp, check=True)

                cli.rename("/mnt8/private/var/staged_system_apps", "/mnt8/staged_system_apps")

                bb_wired = 0
                src_sub = "Mav16" if is_qc else "ICE16"
                dst_sub = "Mav17" if is_qc else "ICE17"
                for rel_bb in ("usr/local/standalone/firmware/Baseband", "usr/standalone/firmware/Baseband"):
                    bb_dir = f"/mnt6/{preboot_folder}/{rel_bb}"
                    bb_files = cli.listdir(f"{bb_dir}/{src_sub}", check=False)
                    if not bb_files:
                        continue
                    cli.symlink(src_sub, f"{bb_dir}/{dst_sub}", check=True)
                    for fn in bb_files:
                        cli.symlink(f"{src_sub}/{fn}", f"{bb_dir}/{fn}", check=True)
                        bb_wired += 1
                    print(f"  [+] Verified & wired {len(bb_files)} {bb_label} links in {rel_bb}", flush=True)
                if bb_wired == 0:
                    raise RuntimeError(f"No {src_sub} baseband firmware found under /mnt6/{preboot_folder}; cellular would fail!")

                if not hw_dev:
                    raise RuntimeError("APFS Hardware volume not found; cannot wire FactoryData calibration links")
                cli.exec(["/sbin/mount_apfs", hw_dev, "/mnt5"])
                try:
                    fd_dir = "/mnt5/FactoryData/System/Library/Caches/com.apple.factorydata"
                    fd_entries = cli.listdir(fd_dir, check=True)
                    linked = 0
                    src_chip = "0003B0E1" if is_qc else "00000060"
                    dst_chip = "009540E1" if is_qc else "00000065"
                    existing_dst = sum(
                        1 for fn in fd_entries
                        if fn.startswith((f"bbcl-{dst_chip}-", f"bbpc-{dst_chip}-", f"bbpv-{dst_chip}-"))
                    )
                    for fn in fd_entries:
                        for pref in (f"bbcl-{src_chip}-", f"bbpc-{src_chip}-", f"bbpv-{src_chip}-"):
                            if fn.startswith(pref):
                                dst_name = pref.replace(src_chip, dst_chip) + fn[len(pref):]
                                cli.symlink(fn, f"{fd_dir}/{dst_name}", check=True)
                                linked += 1
                    if linked == 0 and existing_dst == 0:
                        raise RuntimeError(f"No {src_chip} or {dst_chip} baseband calibration files found in {fd_dir}!")
                    print(f"  [+] Verified & wired {linked} FactoryData calibration links ({src_chip}->{dst_chip}, existing={existing_dst})", flush=True)
                finally:
                    cli.exec(["/sbin/umount", "/mnt5"], check=False)
            finally:
                cli.exec(["/sbin/umount", "/mnt8"], check=False)
        finally:
            cli.exec(["/sbin/umount", "/mnt6"], check=False)

        print("[6/7] Running built-in APFS Data + User split (--no-reboot, zero second DFU)...", flush=True)
        rc, split_out = cli.split_apfs()
        print(split_out[-1600:], flush=True)
        if rc != 0:
            raise RuntimeError(f"Built-in APFS split failed (rc={rc}); stock iOS 15 boot config was NOT modified!")

        print("[7/7] APFS split verified — committing iOS 18 boot config & rebooting...", flush=True)
        cli.exec(["/usr/sbin/nvram", f"p1-fakefs-rootdev={dev_prefix}{vol_num}"])
        cli.exec(["/usr/sbin/nvram", "auto-boot=true"])
        cli.exec(["/sbin/mount_apfs", preboot_dev, "/mnt6"])
        try:
            kc_base = f"/mnt6/{preboot_folder}/System/Library/Caches/com.apple.kernelcaches"
            cli.rename(f"{kc_base}/kernelcache", f"{kc_base}/kernelcache.ios15.bak")
        finally:
            cli.exec(["/sbin/umount", "/mnt6"], check=True)
        try:
            s1_mark = os.path.join(boot_dir, ".stage1_done")
            if os.path.exists(s1_mark):
                os.remove(s1_mark)
            with open(os.path.join(boot_dir, ".install_done"), "w", encoding="utf-8") as df:
                import json as _json
                _json.dump({"board": board, "ts": int(time.time())}, df)
        except Exception:
            pass
        print("[+] Install & APFS split complete! Rebooting device...", flush=True)
        cli.reboot()
    finally:
        cli.close()

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--build-dir", default="")
    ap.add_argument("--boot-dir", required=True)
    ap.add_argument("--overlay", default="")
    ap.add_argument("--iproxy", required=True)
    ap.add_argument("--stage1-preboot-only", action="store_true")
    ap.add_argument("--ecid", default="")
    ap.add_argument("--board", default="d111ap", choices=["d111ap", "d101ap", "d11ap", "d10ap"])
    args = ap.parse_args()
    if args.stage1_preboot_only:
        install_stage1_preboot(args.build_dir, args.boot_dir, args.ecid, args.iproxy, board=args.board)
    else:
        install_a10(args.build_dir, args.boot_dir, args.overlay, args.iproxy, board=args.board)

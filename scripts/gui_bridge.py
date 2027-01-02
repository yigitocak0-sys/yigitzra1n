#!/usr/bin/env python3
from __future__ import annotations

import argparse
import base64
import codecs
import errno
import fcntl
import hashlib
import html
import http.cookiejar
import json
import mimetypes
import os
import pty
import queue
import re
import secrets
import select
import shutil
import signal
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07|\x1b[()][A-Za-z0-9]")


def _consume_ansi(text: str, pending_esc: str) -> tuple[str, str]:
    """Strip ANSI CSI/OSC/charset sequences cleanly even when split across read chunks."""
    s = pending_esc + text
    out: list[str] = []
    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if ch != "\x1b":
            out.append(ch)
            i += 1
            continue
        if i + 1 >= n:
            return "".join(out), s[i:]
        nxt = s[i + 1]
        if nxt == "[":
            j = i + 2
            while j < n and (0x20 <= ord(s[j]) <= 0x3F):
                j += 1
            if j >= n:
                if n - i < 32:
                    return "".join(out), s[i:]
                i += 2
                continue
            i = j + 1
            continue
        if nxt == "]":
            j = i + 2
            found = False
            while j < n:
                if s[j] == "\x07":
                    i = j + 1
                    found = True
                    break
                if s[j] == "\x1b" and j + 1 < n and s[j + 1] == "\\":
                    i = j + 2
                    found = True
                    break
                j += 1
            if not found:
                if n - i < 256:
                    return "".join(out), s[i:]
                i += 2
            continue
        if nxt in "()":
            if i + 2 >= n:
                return "".join(out), s[i:]
            i += 3
            continue
        i += 2
    return "".join(out), ""
TELEMETRY_EVENT_URL = os.environ.get("YIGITZRA1N_TELEMETRY_URL", "https://telemetry.yigitz.com/v1/event")
TELEMETRY_MSG_URL = os.environ.get("YIGITZRA1N_MESSAGE_URL", "https://telemetry.yigitz.com/v1/message")
TELEMETRY_MSGS_URL = os.environ.get("YIGITZRA1N_MESSAGES_URL", "https://telemetry.yigitz.com/v1/messages")
TELEMETRY_MSG_FILE_URL = os.environ.get("YIGITZRA1N_MESSAGE_FILE_URL", "https://telemetry.yigitz.com/v1/message_file")
TELEMETRY_MSG_ATTACH_URL = os.environ.get("YIGITZRA1N_MESSAGE_ATTACH_URL", "https://telemetry.yigitz.com/v1/message_attachment")
TELEMETRY_NOTIFS_URL = os.environ.get("YIGITZRA1N_NOTIFICATIONS_URL", "https://telemetry.yigitz.com/v1/notifications")
TELEMETRY_CLAIM_LINK_URL = os.environ.get("YIGITZRA1N_CLAIM_LINK_URL", "https://telemetry.yigitz.com/v1/claim_link")
YIGITZRA1N_SITE_URL = os.environ.get("YIGITZRA1N_SITE_URL", "https://yigitzra1n.com/")
YIGITZRA1N_GUIDE_URL = os.environ.get("YIGITZRA1N_GUIDE_URL", "https://yigitzra1n.com/guide.html")
YIGITZRA1N_FORUM_HOME_URL = os.environ.get("YIGITZRA1N_FORUM_URL", "https://yigitzra1n.com/forum/")
YIGITZRA1N_FORUM_TOPICS_URL = os.environ.get("YIGITZRA1N_FORUM_TOPICS_URL", "https://yigitzra1n.com/api/forum/topics/")
YIGITZRA1N_TELEGRAM_URL = "https://t.me/ygtxzra1n"

FORUM_ALLOWED_CATEGORIES = {"bug", "help", "guide", "chat"}
FORUM_ALLOWED_DEVICES = {"", "iPhone 6s", "iPhone 6s Plus", "iPhone 7", "iPhone 7 Plus"}
FORUM_ATTACH_EXTS = {
    ".jpg", ".jpeg", ".png", ".webp",
    ".ips", ".synced", ".crash", ".log", ".txt", ".json",
    ".panic", ".zip", ".gz", ".plist", ".diag", ".analytics",
}
FORUM_MAX_ATTACHMENTS = 5
FORUM_MAX_ATTACH_BYTES = 5 * 1024 * 1024

IMAGE_ATTACH_EXTS = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}


def _validate_image_magic(ext: str, raw: bytes) -> bool:
    if len(raw) < 12:
        return False
    if ext == ".png":
        return raw.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in (".jpg", ".jpeg"):
        return raw.startswith(b"\xff\xd8\xff")
    if ext == ".gif":
        return raw.startswith(b"GIF87a") or raw.startswith(b"GIF89a")
    if ext == ".webp":
        return raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"
    return False

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
import usb_ssh

CRASH_ALLOWED_PREFIXES = (
    "/private/var/mobile/Library/Logs/CrashReporter/",
    "/var/mobile/Library/Logs/CrashReporter/",
    "/Library/Logs/CrashReporter/",
)
CRASH_ALLOWED_EXTS = (".ips", ".ips.synced", ".crash", ".panic", ".log", ".diag", ".analytics")
MAX_CRASH_UPLOAD_BYTES = 5 * 1024 * 1024

ALLOWED_CMDS = {
    "doctor",
    "prepare",
    "install",
    "upgrade",
    "boot",
    "patch",
    "install-app",
    "sideload",
    "panic-check",
    "panic-send",
    "export-block",
    "import-block",
    "ssh-ramdisk",
    "uninstall",
    "update",
    "clean",
}

def host_os_label() -> str:
    if sys.platform == "darwin":
        try:
            v = subprocess.check_output(["sw_vers", "-productVersion"], text=True, stderr=subprocess.DEVNULL, timeout=1.5).strip()
            return v or "macOS"
        except Exception:
            return "macOS"
    os_rel = Path("/etc/os-release")
    if os_rel.is_file():
        for ln in os_rel.read_text(encoding="utf-8", errors="ignore").splitlines():
            if ln.startswith("PRETTY_NAME="):
                return ln.split("=", 1)[1].strip().strip('"')[:44]
    return os.uname().sysname

def derive_client_id() -> str:
    raw_hw = ""
    if sys.platform == "darwin":
        try:
            out = subprocess.check_output(
                ["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=1.5,
            )
            m = re.search(r'"IOPlatformSerialNumber"\s*=\s*"([^"]+)"', out) or re.search(
                r'"IOPlatformUUID"\s*=\s*"([^"]+)"', out
            )
            if m:
                raw_hw = m.group(1).strip()
        except Exception:
            pass
    if not raw_hw:
        for p in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
            try:
                val = Path(p).read_text(encoding="utf-8", errors="ignore").strip()
                if val:
                    raw_hw = val
                    break
            except Exception:
                pass
    if not raw_hw:
        return ""
    return hashlib.pbkdf2_hmac(
        "sha256",
        raw_hw.encode("utf-8"),
        b"yigitzra1n:one-way-anon-client:v1",
        200_000,
    ).hex()[:16]

def sender_name_path() -> Path:
    cfg = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    return cfg / "yigitzra1n" / "sender_name"

def load_sender_name() -> str:
    p = sender_name_path()
    if p.is_file():
        return p.read_text(encoding="utf-8", errors="ignore").strip()[:40]
    return ""

def save_sender_name(name: str) -> None:
    p = sender_name_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(name.strip()[:40] + "\n", encoding="utf-8")


def gui_prefs_path() -> Path:
    cfg = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    return cfg / "yigitzra1n" / "gui_prefs.json"


def load_gui_prefs() -> dict:
    p = gui_prefs_path()
    if not p.is_file():
        return {}
    try:
        obj = json.loads(p.read_text(encoding="utf-8", errors="ignore"))
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def save_gui_prefs(updates: dict) -> dict:
    cur = load_gui_prefs()
    if isinstance(updates, dict):
        if "whats_new_seen" in updates:
            cur["whats_new_seen"] = str(updates.get("whats_new_seen") or "").strip()[:64]
        if "theme" in updates:
            th = str(updates.get("theme") or "").strip().lower()
            if th in ("light", "dark"):
                cur["theme"] = th
        if "dismissed_broadcast_ids" in updates and isinstance(updates.get("dismissed_broadcast_ids"), list):
            clean_ids = []
            for item in updates["dismissed_broadcast_ids"]:
                try:
                    n = int(item)
                    if n > 0 and n not in clean_ids:
                        clean_ids.append(n)
                except Exception:
                    continue
            cur["dismissed_broadcast_ids"] = clean_ids[-100:]
    p = gui_prefs_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cur, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, p)
    return cur


def forum_tokens_path() -> Path:
    cfg = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    return cfg / "yigitzra1n" / "forum_device_tokens.json"


def load_forum_device_token(cid: str) -> str:
    p = forum_tokens_path()
    if not p.is_file():
        return ""
    try:
        obj = json.loads(p.read_text(encoding="utf-8", errors="ignore"))
        if isinstance(obj, dict):
            tok = str(obj.get(cid) or "").strip().lower()
            if re.fullmatch(r"[0-9a-f]{64}", tok):
                return tok
    except Exception:
        pass
    return ""


def save_forum_device_token(cid: str, token: str) -> None:
    tok = token.strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", tok):
        return
    p = forum_tokens_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(p.parent, 0o700)
    except OSError:
        pass
    data_map: dict[str, str] = {}
    if p.is_file():
        try:
            old = json.loads(p.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(old, dict):
                data_map = {str(k): str(v) for k, v in old.items()}
        except Exception:
            pass
    data_map[cid] = tok
    tmp = p.with_suffix(".json.tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, (json.dumps(data_map, sort_keys=True) + "\n").encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, p)
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass


def _open_external_url(url: str) -> bool:
    clean = (url or "").strip()
    if not re.match(r"^https?://[^\s\x00-\x1f\x7f]+$", clean):
        return False
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", clean], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        if shutil.which("xdg-open"):
            subprocess.Popen(["xdg-open", clean], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
    except Exception:
        pass
    return False


def _extract_html_errors(page_html: str) -> str:
    errs: list[str] = []
    for m in re.finditer(r'<p[^>]*class="[^"]*error[^"]*"[^>]*>(.*?)</p>', page_html, re.S | re.I):
        t = html.unescape(re.sub(r"<[^>]+>", " ", m.group(1)))
        t = re.sub(r"\s+", " ", t).strip()
        if t and t not in errs:
            errs.append(t)
    for ul in re.finditer(r'<ul[^>]*class="[^"]*errorlist[^"]*"[^>]*>(.*?)</ul>', page_html, re.S | re.I):
        for li in re.finditer(r"<li[^>]*>(.*?)</li>", ul.group(1), re.S | re.I):
            t = html.unescape(re.sub(r"<[^>]+>", " ", li.group(1)))
            t = re.sub(r"\s+", " ", t).strip()
            if t and t not in errs:
                errs.append(t)
    return " ".join(errs[:3])


def _extract_input_value(page_html: str, name: str) -> str:
    m = re.search(
        rf'<input[^>]*\bname=["\']{re.escape(name)}["\'][^>]*\bvalue=["\']([^"\']*)["\']',
        page_html,
        re.I,
    )
    if not m:
        m = re.search(
            rf'<input[^>]*\bvalue=["\']([^"\']*)["\'][^>]*\bname=["\']{re.escape(name)}["\']',
            page_html,
            re.I,
        )
    return html.unescape(m.group(1)) if m else ""


def fetch_forum_portal_state(cid: str) -> tuple[int, dict]:
    code, res = request_forum_claim_link(cid, open_browser=False)
    if code != 200 or not res.get("ok"):
        return code, res
    url = str(res["url"])
    parsed = urllib.parse.urlsplit(url)
    origin = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else ""
    forum_url = f"{origin}/forum/" if origin else YIGITZRA1N_FORUM_HOME_URL
    mode = "unknown"
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "yigitzra1n-gui/1.0", "Accept-Language": "en"},
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            page = resp.read().decode("utf-8", errors="replace")
        if re.search(r'name=["\']action["\'][^>]*value=["\']login["\']', page, re.I):
            mode = "login"
        elif re.search(r'name=["\']action["\'][^>]*value=["\']claim["\']', page, re.I):
            mode = "claim"
        elif re.search(r'name=["\']action["\'][^>]*value=["\']lookup["\']', page, re.I):
            mode = "lookup"
    except Exception:
        mode = "unknown"
    return 200, {
        "ok": True,
        "client_id": cid.strip().lower(),
        "mode": mode,
        "url": url,
        "forum_url": forum_url,
        "registered": bool(res.get("registered")),
    }


def create_forum_account(cid: str, username: str, password1: str, password2: str) -> tuple[int, dict]:
    cid_clean = (cid or "").strip().lower()
    uname = (username or "").strip()
    if not re.fullmatch(r"[a-zA-Z0-9_]{3,24}", uname):
        return 400, {"ok": False, "error": "invalid_username", "message": "Username must be 3–24 characters (letters A–Z, digits, or underscore)."}
    if len(password1 or "") < 12 or len(password1 or "") > 512:
        return 400, {"ok": False, "error": "invalid_password", "message": "Password must be at least 12 characters long."}
    if password1 != password2:
        return 400, {"ok": False, "error": "password_mismatch", "message": "Passwords do not match."}

    code, res = request_forum_claim_link(cid_clean, open_browser=False)
    if code != 200 or not res.get("ok"):
        return code, res

    signed_url = str(res["url"])
    parsed = urllib.parse.urlsplit(signed_url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    post_url = f"{origin}/forum/id/{cid_clean}/"
    forum_url = f"{origin}/forum/"

    cj = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    try:
        greq = urllib.request.Request(
            signed_url,
            headers={"User-Agent": "yigitzra1n-gui/1.0", "Accept-Language": "en"},
            method="GET",
        )
        with opener.open(greq, timeout=12) as gresp:
            ghtml = gresp.read().decode("utf-8", errors="replace")
    except Exception:
        return 503, {"ok": False, "error": "forum_unreachable", "message": "Could not reach the forum portal. Please try again."}

    if re.search(r'name=["\']action["\'][^>]*value=["\']login["\']', ghtml, re.I):
        return 409, {
            "ok": False,
            "error": "already_claimed",
            "mode": "login",
            "message": "This yigitzra1n ID already has a forum account. Click Open Forum & My Data to sign in.",
        }

    csrf = _extract_input_value(ghtml, "csrfmiddlewaretoken")
    sig_ts = _extract_input_value(ghtml, "ts")
    sig_val = _extract_input_value(ghtml, "sig")
    if not csrf or not sig_ts or not sig_val:
        err_msg = _extract_html_errors(ghtml) or "Could not initialize the forum signup form. Please open in browser instead."
        return 502, {"ok": False, "error": "claim_form_missing", "message": err_msg}

    form_body = urllib.parse.urlencode(
        {
            "csrfmiddlewaretoken": csrf,
            "action": "claim",
            "ts": sig_ts,
            "sig": sig_val,
            "username": uname,
            "password1": password1,
            "password2": password2,
        }
    ).encode("utf-8")
    preq = urllib.request.Request(
        post_url,
        data=form_body,
        headers={
            "User-Agent": "yigitzra1n-gui/1.0",
            "Accept-Language": "en",
            "Content-Type": "application/x-www-form-urlencoded",
            "Referer": signed_url,
            "Origin": origin,
        },
        method="POST",
    )
    try:
        with opener.open(preq, timeout=12) as presp:
            final_url = presp.geturl() or ""
            phtml = presp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as he:
        err_html = ""
        try:
            err_html = he.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        if he.code == 429:
            return 429, {"ok": False, "error": "rate_limited", "message": "Too many account creation attempts. Please try again later."}
        err_msg = _extract_html_errors(err_html) or f"Account creation failed (HTTP {he.code})."
        return (he.code if 400 <= he.code < 600 else 502), {"ok": False, "error": "signup_failed", "message": err_msg}
    except Exception:
        return 503, {"ok": False, "error": "network_error", "message": "Could not reach the forum portal. Please try again."}

    if "/forum/my-data" in final_url or "Account created" in phtml or "Hesabın oluşturuldu" in phtml:
        return 200, {
            "ok": True,
            "created": True,
            "mode": "login",
            "username": uname,
            "url": post_url,
            "forum_url": forum_url,
        }
    err_msg = _extract_html_errors(phtml) or "Could not create account. Check username and password requirements."
    return 400, {"ok": False, "error": "validation_error", "message": err_msg}


def request_forum_claim_link(cid: str, open_browser: bool = True) -> tuple[int, dict]:
    cid_clean = (cid or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{16,32}", cid_clean):
        return 400, {"ok": False, "error": "invalid_client_id", "message": "Could not derive a valid support ID."}
    payload: dict[str, str] = {"client_id": cid_clean}
    saved_tok = load_forum_device_token(cid_clean)
    if saved_tok:
        payload["device_token"] = saved_tok
    req = urllib.request.Request(
        TELEMETRY_CLAIM_LINK_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "User-Agent": "yigitzra1n-gui/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        body = json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as he:
        err_raw = ""
        try:
            err_raw = he.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        try:
            err_obj = json.loads(err_raw) if err_raw.strip() else {}
        except Exception:
            err_obj = {}
        err_code = str(err_obj.get("error") or f"http_{he.code}")
        srv_msg = str(err_obj.get("message") or "").strip()
        if he.code == 403 and err_code == "client_update_required":
            msg = srv_msg or "Please update yigitzra1n to the latest version to access the forum."
            return 403, {"ok": False, "error": err_code, "message": msg}
        if he.code == 403 and err_code in ("device_token_required", "invalid_device_token"):
            msg = (
                f"Local device token is missing or reset. Sign in at yigitzra1n.com/forum/profile/ "
                f"and click Reset device token, or sign in at /forum/id/{cid_clean}/."
            )
            return 403, {"ok": False, "error": err_code, "message": msg, "client_id": cid_clean}
        if he.code == 429 or err_code == "rate_limited":
            retry_s = int(err_obj.get("retry_after") or 30)
            msg = f"Too many requests. Try again in {retry_s} seconds."
            return 429, {"ok": False, "error": "rate_limited", "retry_after": retry_s, "message": msg}
        msg = srv_msg or f"Forum server returned HTTP {he.code}. Please try again."
        return (he.code if 400 <= he.code < 600 else 502), {"ok": False, "error": err_code, "message": msg}
    except Exception:
        return 503, {"ok": False, "error": "network_error", "message": "Could not reach the forum server. Please try again."}

    url = str(body.get("url") or "").strip()
    if not body.get("ok") or not re.match(r"^https?://[^\s\x00-\x1f\x7f]+$", url):
        return 502, {"ok": False, "error": "invalid_url", "message": "Forum server returned an invalid link."}

    registered = bool(body.get("registered"))
    new_tok = str(body.get("device_token") or "").strip().lower()
    if registered and re.fullmatch(r"[0-9a-f]{64}", new_tok):
        save_forum_device_token(cid_clean, new_tok)

    if open_browser:
        try:
            if sys.platform == "darwin":
                subprocess.Popen(["open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            elif shutil.which("xdg-open"):
                subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass

    return 200, {
        "ok": True,
        "url": url,
        "registered": registered,
        "expires_in": int(body.get("expires_in") or 900),
    }


def _read_app_version_str(root_dir: Path) -> str:
    try:
        v = (root_dir / "VERSION").read_text(encoding="utf-8").strip().lstrip("vV")
        return v or "7.0.0"
    except Exception:
        return "7.0.0"


def ensure_forum_device_token(cid: str) -> tuple[str, int, dict]:
    cid_clean = (cid or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{16,32}", cid_clean):
        return "", 400, {"ok": False, "error": "invalid_client_id", "message": "Could not derive a valid support ID."}
    tok = load_forum_device_token(cid_clean)
    if tok:
        return tok, 200, {"ok": True}
    code, res = request_forum_claim_link(cid_clean, open_browser=False)
    if code != 200 or not res.get("ok"):
        return "", code, res
    tok = load_forum_device_token(cid_clean)
    if not tok:
        return "", 403, {
            "ok": False,
            "error": "device_token_required",
            "message": "Local device token is missing. Open the Forum tab to link this device.",
        }
    return tok, 200, {"ok": True}


def _build_multipart_form(fields: list[tuple[str, str]], file_parts: list[tuple[str, str, str, bytes]]) -> tuple[bytes, str]:
    boundary = f"----yigitzra1n{secrets.token_hex(12)}"
    chunks: list[bytes] = []
    for k, v in fields:
        chunks.append(f"--{boundary}\r\n".encode("ascii"))
        chunks.append(f'Content-Disposition: form-data; name="{k}"\r\n\r\n'.encode("utf-8"))
        chunks.append(f"{v}\r\n".encode("utf-8"))
    for field_name, fname, ctype, raw in file_parts:
        safe_name = re.sub(r'["\\\r\n]', "_", fname)[:120] or "attachment.txt"
        chunks.append(f"--{boundary}\r\n".encode("ascii"))
        chunks.append(
            f'Content-Disposition: form-data; name="{field_name}"; filename="{safe_name}"\r\n'
            f"Content-Type: {ctype}\r\n\r\n".encode("utf-8")
        )
        chunks.append(raw)
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("ascii"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _parse_forum_http_error(he: urllib.error.HTTPError) -> tuple[int, dict]:
    err_raw = ""
    try:
        err_raw = he.read().decode("utf-8", errors="replace")
    except Exception:
        pass
    try:
        err_obj = json.loads(err_raw) if err_raw.strip() else {}
    except Exception:
        err_obj = {}
    code_str = str(err_obj.get("error") or f"http_{he.code}")
    srv_msg = str(err_obj.get("message") or "").strip()
    if not srv_msg:
        if he.code == 401:
            srv_msg = "Device authentication failed. Open the Forum tab and refresh your account link."
        elif he.code == 404:
            srv_msg = "Forum topic API is not live on yigitzra1n.com yet. Use Open Forum or deploy the web update."
        elif he.code == 429:
            srv_msg = "Too many requests. Please wait a moment and try again."
        else:
            srv_msg = f"Forum server returned HTTP {he.code} ({code_str})."
    out = {"ok": False, "error": code_str, "message": srv_msg}
    if "retry_after" in err_obj:
        out["retry_after"] = err_obj["retry_after"]
    return (he.code if 400 <= he.code < 600 else 502), out


def fetch_forum_topics(cid: str, visibility: str = "all", limit: int = 50) -> tuple[int, dict]:
    cid_clean = (cid or "").strip().lower()
    tok, tcode, tres = ensure_forum_device_token(cid_clean)
    if not tok:
        return tcode, tres
    vis = visibility if visibility in ("all", "public", "private") else "all"
    lim = max(1, min(100, int(limit or 50)))
    qs = urllib.parse.urlencode({"visibility": vis, "limit": lim})
    url = f"{YIGITZRA1N_FORUM_TOPICS_URL}?{qs}"
    req = urllib.request.Request(
        url,
        headers={
            "X-Client-Id": cid_clean,
            "X-Device-Token": tok,
            "Accept": "application/json",
            "User-Agent": "yigitzra1n-gui/7.0",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        obj = json.loads(raw) if raw.strip() else {}
        if not obj.get("ok"):
            return 502, {"ok": False, "error": obj.get("error") or "bad_response", "message": obj.get("message") or "Invalid forum response."}
        return 200, obj
    except urllib.error.HTTPError as he:
        return _parse_forum_http_error(he)
    except Exception:
        return 503, {"ok": False, "error": "network_error", "message": "Could not reach yigitzra1n.com/forum. Please try again."}


def create_forum_topic(cid: str, data: dict, root_dir: Path, cache_dir: Path) -> tuple[int, dict]:
    cid_clean = (cid or "").strip().lower()
    title = str(data.get("title") or "").strip()
    body = str(data.get("body") or "").strip()
    if len(title) < 6 or len(title) > 130:
        return 400, {"ok": False, "error": "invalid_title", "message": "Title must be between 6 and 130 characters."}
    if len(body) < 10 or len(body) > 12000:
        return 400, {"ok": False, "error": "invalid_body", "message": "Description must be between 10 and 12000 characters."}
    category = str(data.get("category") or "bug").strip().lower()
    if category not in FORUM_ALLOWED_CATEGORIES:
        category = "bug"
    device = str(data.get("device") or "").strip()
    if device not in FORUM_ALLOWED_DEVICES:
        device = ""
    version = str(data.get("version") or _read_app_version_str(root_dir)).strip().lstrip("vV")[:32]
    is_private = bool(data.get("private", False))

    file_parts: list[tuple[str, str, str, bytes]] = []
    for item in (data.get("files") or []):
        if len(file_parts) >= FORUM_MAX_ATTACHMENTS:
            break
        if not isinstance(item, dict):
            continue
        fname = os.path.basename(str(item.get("name") or "file.txt")).strip()
        ext = os.path.splitext(fname)[1].lower()
        if ext not in FORUM_ATTACH_EXTS:
            return 400, {"ok": False, "error": "invalid_attachment", "message": f"Unsupported file type: {fname}"}
        b64 = str(item.get("data_b64") or "").strip()
        if b64.startswith("data:") and "," in b64:
            b64 = b64.split(",", 1)[1]
        try:
            raw = base64.b64decode(b64, validate=True)
        except Exception:
            return 400, {"ok": False, "error": "invalid_attachment", "message": f"Could not decode {fname}."}
        if not raw or len(raw) > FORUM_MAX_ATTACH_BYTES:
            return 400, {"ok": False, "error": "invalid_attachment", "message": f"{fname} must be between 1 B and 5 MiB."}
        ctype = mimetypes.guess_type(fname)[0] or "application/octet-stream"
        file_parts.append(("attachments", fname, ctype, raw))

    log_text = str(data.get("log_text") or "")
    if log_text.strip() and len(file_parts) < FORUM_MAX_ATTACHMENTS:
        raw_log = log_text.encode("utf-8", errors="replace")
        if len(raw_log) > FORUM_MAX_ATTACH_BYTES:
            raw_log = raw_log[-FORUM_MAX_ATTACH_BYTES:]
        file_parts.append(("attachments", "yigitzra1n-log.txt", "text/plain; charset=utf-8", raw_log))

    for cl in (data.get("crash_logs") or []):
        if len(file_parts) >= FORUM_MAX_ATTACHMENTS:
            break
        if not isinstance(cl, dict):
            continue
        try:
            raw_cl, fname_cl = read_device_crash_log(str(cl.get("source") or ""), str(cl.get("path") or ""), cache_dir)
        except Exception as exc:
            return 400, {"ok": False, "error": "invalid_attachment", "message": f"Could not read crash log: {exc}"}
        if not raw_cl or len(raw_cl) > FORUM_MAX_ATTACH_BYTES:
            return 400, {"ok": False, "error": "invalid_attachment", "message": f"{fname_cl} exceeds the 5 MiB limit."}
        ext_cl = os.path.splitext(fname_cl)[1].lower()
        if ext_cl not in FORUM_ATTACH_EXTS:
            fname_cl = f"{fname_cl}.txt"
        file_parts.append(("attachments", fname_cl, "text/plain; charset=utf-8", raw_cl))

    tok, tcode, tres = ensure_forum_device_token(cid_clean)
    if not tok:
        return tcode, tres

    if file_parts:
        fields = [
            ("title", title),
            ("body", body),
            ("category", category),
            ("device", device),
            ("version", version),
            ("private", "1" if is_private else "0"),
        ]
        payload_bytes, content_type = _build_multipart_form(fields, file_parts)
    else:
        payload_bytes = json.dumps({
            "title": title,
            "body": body,
            "category": category,
            "device": device,
            "version": version,
            "private": is_private,
        }).encode("utf-8")
        content_type = "application/json"

    req = urllib.request.Request(
        YIGITZRA1N_FORUM_TOPICS_URL,
        data=payload_bytes,
        headers={
            "X-Client-Id": cid_clean,
            "X-Device-Token": tok,
            "Content-Type": content_type,
            "Accept": "application/json",
            "User-Agent": "yigitzra1n-gui/7.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        obj = json.loads(raw) if raw.strip() else {}
        if not obj.get("ok"):
            return 502, {"ok": False, "error": obj.get("error") or "bad_response", "message": obj.get("message") or "Could not create topic."}
        return 201, obj
    except urllib.error.HTTPError as he:
        return _parse_forum_http_error(he)
    except Exception:
        return 503, {"ok": False, "error": "network_error", "message": "Could not reach yigitzra1n.com/forum. Please try again."}

def find_tool(root_dir: Path, name: str) -> str:
    extra_dirs: list[Path] = []
    if sys.platform == "darwin":
        if name.startswith("idevice"):
            extra_dirs = [
                Path("/opt/homebrew/bin"),
                Path("/usr/local/bin"),
                Path("/opt/local/bin"),
                root_dir / "tools/host_bin/macos-universal",
                Path("/usr/bin"),
            ]
        else:
            extra_dirs = [
                root_dir / "tools/host_bin/macos-universal",
                Path("/opt/homebrew/bin"),
                Path("/usr/local/bin"),
                Path("/opt/local/bin"),
                Path("/usr/bin"),
            ]
    else:
        arch = os.uname().machine
        extra_dirs = [
            root_dir / f"tools/host_bin/linux-{arch}",
            root_dir / "tools/host_bin/linux-x86_64",
            Path("/usr/local/bin"),
            Path("/usr/bin"),
        ]
    for d in extra_dirs:
        c = d / name
        if c.is_file() and os.access(c, os.X_OK):
            return str(c)
    return shutil.which(name) or ""

def _probe_passive_usb_bus() -> dict:
    """Inspect host USB bus without opening or claiming any USB interface.
    Returns {'ok': bool, 'pids': set[int]} for Apple VID 0x05ac."""
    pids: set[int] = set()
    if sys.platform == "darwin":
        try:
            r = subprocess.run(
                ["ioreg", "-p", "IOUSB", "-l", "-w", "0"],
                capture_output=True,
                text=True,
                timeout=0.9,
            )
            if r.returncode != 0:
                return {"ok": False, "pids": pids}
            cur_vid = None
            for ln in r.stdout.splitlines():
                if '"idVendor" =' in ln:
                    try:
                        cur_vid = int(ln.rsplit("=", 1)[1].strip())
                    except ValueError:
                        cur_vid = None
                elif '"idProduct" =' in ln and cur_vid == 0x05AC:
                    try:
                        pids.add(int(ln.rsplit("=", 1)[1].strip()))
                    except ValueError:
                        pass
                elif "+-o " in ln:
                    cur_vid = None
            return {"ok": True, "pids": pids}
        except Exception:
            return {"ok": False, "pids": pids}
    usb_root = Path("/sys/bus/usb/devices")
    if usb_root.is_dir():
        try:
            for d in usb_root.iterdir():
                vf = d / "idVendor"
                pf = d / "idProduct"
                if not (vf.is_file() and pf.is_file()):
                    continue
                vid = vf.read_text(encoding="utf-8", errors="ignore").strip().lower()
                if vid == "05ac":
                    pid_s = pf.read_text(encoding="utf-8", errors="ignore").strip().lower()
                    try:
                        pids.add(int(pid_s, 16))
                    except ValueError:
                        pass
            return {"ok": True, "pids": pids}
        except Exception:
            return {"ok": False, "pids": pids}
    return {"ok": False, "pids": pids}


_APPLE_DFU_PIDS = {0x1227}
_APPLE_RECOVERY_PIDS = {0x1281}
_APPLE_PONGO_PIDS = {0x4141}
_APPLE_NORMAL_PIDS = {0x12A8, 0x12AA, 0x12AB}


def _classify_passive_mode(pids: set[int]) -> str | None:
    if pids & _APPLE_PONGO_PIDS:
        return "PongoOS"
    if pids & _APPLE_DFU_PIDS:
        return "DFU"
    if pids & _APPLE_RECOVERY_PIDS:
        return "Recovery"
    if pids & _APPLE_NORMAL_PIDS:
        return "Normal"
    return None


def _norm_ecid_hex(raw: str) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    if s.lower().startswith("0x"):
        return s[2:].upper().lstrip("0")
    if s.isdigit() and len(s) > 10:
        try:
            return format(int(s, 10), "X").lstrip("0")
        except Exception:
            pass
    return s.upper().lstrip("0")


def _resolve_a10_ios_variant(root_dir: Path, board: str, ecid: str = "", ios_version: str = "") -> str:
    """Pick 'ios26' or 'ios18' for an A10 board under Auto (USB) using live OS, .install_done, .stage1_done, and build presence."""
    ver = str(ios_version or "").strip()
    if ver.startswith("26."):
        return "ios26"
    if ver.startswith("18."):
        return "ios18"
    want_ecid = _norm_ecid_hex(ecid)
    want_board = board.strip().lower()

    def _marker_mtime(build_name: str, marker_name: str) -> float:
        broot = root_dir / "build" / build_name / "boot"
        if not broot.is_dir():
            return -1.0
        best = -1.0
        for sub in broot.iterdir():
            if not sub.is_dir() or sub.name.startswith((".", "_")):
                continue
            if want_ecid and _norm_ecid_hex(sub.name) != want_ecid:
                continue
            mk = sub / marker_name
            if not mk.is_file():
                continue
            bf = sub / ".board"
            bval = bf.read_text(encoding="utf-8", errors="ignore").strip().lower() if bf.is_file() else ""
            if bval and bval != want_board:
                continue
            if not bval and build_name == "d111_ios26":
                continue
            try:
                best = max(best, mk.stat().st_mtime)
            except OSError:
                pass
        return best

    for mk in (".install_done", ".stage1_done"):
        t26 = _marker_mtime("d111_ios26", mk)
        t18 = _marker_mtime("d111_ios18", mk)
        if t26 >= 0 and t18 < 0:
            return "ios26"
        if t18 >= 0 and t26 < 0:
            return "ios18"
        if t26 >= 0 and t18 >= 0:
            return "ios26" if t26 >= t18 else "ios18"

    if (root_dir / "build" / "d111_ios26").is_dir() and not (root_dir / "build" / "d111_ios18").is_dir():
        return "ios26"
    return "ios18"


def probe_usb_device(root_dir: Path, passive_only: bool = False, prev: dict | None = None) -> dict:
    bus = _probe_passive_usb_bus()
    pids = bus["pids"] if bus["ok"] else set()
    passive_mode = _classify_passive_mode(pids) if bus["ok"] else None

    if passive_mode == "PongoOS":
        base = dict(prev or {})
        return {
            "connected": True,
            "mode": "PongoOS",
            "pwnd": "checkm8",
            "cpid": base.get("cpid", ""),
            "bdid": base.get("bdid", ""),
            "ecid": base.get("ecid", ""),
            "product": base.get("product", "PongoOS Device"),
            "board": base.get("board", ""),
            "ios_version": "",
            "target_id": base.get("target_id", ""),
            "target_label": base.get("target_label", "PongoOS"),
            "supported": base.get("supported", True),
        }

    if passive_only:
        if bus["ok"]:
            if passive_mode is None:
                return {
                    "connected": False,
                    "mode": "Disconnected",
                    "pwnd": "",
                    "cpid": "",
                    "bdid": "",
                    "ecid": "",
                    "product": "",
                    "board": "",
                    "ios_version": "",
                    "supported": True,
                    "busy": True,
                }
            base = dict(prev or {})
            base["connected"] = True
            base["mode"] = passive_mode
            base["busy"] = True
            if passive_mode != "Normal":
                base["ios_version"] = ""
            return base
        out = dict(prev or {"connected": False, "mode": "Disconnected", "supported": True})
        out["busy"] = True
        return out

    # Fast path: if passive bus scan succeeded and no Apple iOS/DFU/Recovery/Pongo PID is present,
    # skip spawning irecovery / idevice_id completely.
    if bus["ok"] and passive_mode is None:
        return {
            "connected": False,
            "mode": "Disconnected",
            "pwnd": "",
            "cpid": "",
            "bdid": "",
            "ecid": "",
            "product": "",
            "board": "",
            "ios_version": "",
            "supported": True,
        }

    irec = find_tool(root_dir, "irecovery")
    if irec and (not bus["ok"] or passive_mode in ("DFU", "Recovery")):
        try:
            r = subprocess.run([irec, "-q"], capture_output=True, text=True, timeout=1.2)
            if r.returncode == 0 and r.stdout.strip():
                kv: dict[str, str] = {}
                for ln in r.stdout.splitlines():
                    if ":" in ln:
                        k, v = ln.split(":", 1)
                        kv[k.strip().upper()] = v.strip()
                mode = kv.get("MODE", "")
                if mode:
                    cpid = kv.get("CPID", "")
                    bdid = kv.get("BDID", "")
                    ecid = kv.get("ECID", "")
                    prod = kv.get("PRODUCT", "") or kv.get("NAME", "")
                    board = kv.get("MODEL", "")
                    pwnd = kv.get("PWND", "")
                    cpid_l = cpid.lower()
                    bdid_l = bdid.lower()
                    if cpid_l == "0x8010" and bdid_l == "0x0e":
                        if _resolve_a10_ios_variant(root_dir, "d111ap", ecid=ecid) == "ios26":
                            target_id = "d111_ios26"
                            target_label = "iPhone 7 Plus (Intel) · iOS 26.7.5 (Beta)"
                        else:
                            target_id = "d111_ios18"
                            target_label = "iPhone 7 Plus (Intel) · iOS 18.7.12"
                        supported = True
                    elif cpid_l == "0x8010" and bdid_l == "0x0c":
                        if _resolve_a10_ios_variant(root_dir, "d101ap", ecid=ecid) == "ios26":
                            target_id = "d101_ios26"
                            target_label = "iPhone 7 (Intel · Experimental) · iOS 26.7.5 (Beta)"
                        else:
                            target_id = "d101_ios18"
                            target_label = "iPhone 7 (Intel · Experimental) · iOS 18.7.12"
                        supported = True
                    elif cpid_l == "0x8010" and bdid_l == "0x0a":
                        if _resolve_a10_ios_variant(root_dir, "d11ap", ecid=ecid) == "ios26":
                            target_id = "d11_ios26"
                            target_label = "iPhone 7 Plus (Qualcomm · Experimental) · iOS 26.7.5 (Beta)"
                        else:
                            target_id = "d11_ios18"
                            target_label = "iPhone 7 Plus (Qualcomm · Experimental) · iOS 18.7.12"
                        supported = True
                    elif cpid_l == "0x8010" and bdid_l == "0x08":
                        if _resolve_a10_ios_variant(root_dir, "d10ap", ecid=ecid) == "ios26":
                            target_id = "d10_ios26"
                            target_label = "iPhone 7 (Qualcomm · Experimental) · iOS 26.7.5 (Beta)"
                        else:
                            target_id = "d10_ios18"
                            target_label = "iPhone 7 (Qualcomm · Experimental) · iOS 18.7.12"
                        supported = True
                    elif cpid_l in ("0x8003", "0x8000") and bdid_l == "0x06":
                        target_id = "n66_ios16"
                        target_label = "iPhone 6s Plus · iOS 16.7.16"
                        supported = True
                    elif cpid_l in ("0x8003", "0x8000") and bdid_l in ("0x04", ""):
                        target_id = "n71_ios16"
                        target_label = "iPhone 6s · iOS 16.7.16"
                        supported = True
                    else:
                        target_id = "unsupported"
                        target_label = f"Unsupported ({cpid or '?'} / {bdid or '?'})"
                        supported = False
                    return {
                        "connected": True,
                        "mode": mode,
                        "pwnd": pwnd,
                        "cpid": cpid,
                        "bdid": bdid,
                        "ecid": ecid,
                        "product": prod,
                        "board": board,
                        "ios_version": "",
                        "target_id": target_id,
                        "target_label": target_label,
                        "supported": supported,
                    }
        except Exception:
            pass

    idev_id = find_tool(root_dir, "idevice_id")
    idev_info = find_tool(root_dir, "ideviceinfo")
    if idev_id and (not bus["ok"] or passive_mode == "Normal"):
        try:
            r = subprocess.run([idev_id, "-l"], capture_output=True, text=True, timeout=1.2)
            udids = [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]
            if udids:
                udid = udids[0]
                if "SSHRD" in udid or udid.startswith("ffffffff"):
                    return {
                        "connected": True,
                        "mode": "SSH RamDisk",
                        "pwnd": "",
                        "cpid": "",
                        "ecid": "",
                        "product": "iPhone",
                        "board": "",
                        "ios_version": "RamDisk",
                        "supported": True,
                    }
                info: dict[str, str] = {}
                if idev_info:
                    for extra in ([], ["-s"]):
                        ri = subprocess.run([idev_info, *extra, "-u", udid], capture_output=True, text=True, timeout=1.8)
                        if ri.returncode == 0 and ri.stdout.strip():
                            for ln in ri.stdout.splitlines():
                                if ":" in ln:
                                    k, v = ln.split(":", 1)
                                    info[k.strip()] = v.strip()
                            if info.get("ProductType") or info.get("HardwareModel"):
                                break
                prod = info.get("ProductType", "")
                ios_v = info.get("ProductVersion", "")
                board = info.get("HardwareModel", "")
                ecid = info.get("UniqueChipID", "")
                name = info.get("DeviceName", "")
                if prod == "iPhone9,4" or board.lower() == "d111ap":
                    if _resolve_a10_ios_variant(root_dir, "d111ap", ecid=ecid, ios_version=ios_v) == "ios26":
                        target_id = "d111_ios26"
                        target_label = "iPhone 7 Plus (Intel) · iOS 26.7.5 (Beta)"
                    else:
                        target_id = "d111_ios18"
                        target_label = "iPhone 7 Plus (Intel) · iOS 18.7.12"
                    supported = True
                elif prod == "iPhone9,3" or board.lower() == "d101ap":
                    if _resolve_a10_ios_variant(root_dir, "d101ap", ecid=ecid, ios_version=ios_v) == "ios26":
                        target_id = "d101_ios26"
                        target_label = "iPhone 7 (Intel · Experimental) · iOS 26.7.5 (Beta)"
                    else:
                        target_id = "d101_ios18"
                        target_label = "iPhone 7 (Intel · Experimental) · iOS 18.7.12"
                    supported = True
                elif prod == "iPhone9,2" or board.lower() == "d11ap":
                    if _resolve_a10_ios_variant(root_dir, "d11ap", ecid=ecid, ios_version=ios_v) == "ios26":
                        target_id = "d11_ios26"
                        target_label = "iPhone 7 Plus (Qualcomm · Experimental) · iOS 26.7.5 (Beta)"
                    else:
                        target_id = "d11_ios18"
                        target_label = "iPhone 7 Plus (Qualcomm · Experimental) · iOS 18.7.12"
                    supported = True
                elif prod == "iPhone9,1" or board.lower() == "d10ap":
                    if _resolve_a10_ios_variant(root_dir, "d10ap", ecid=ecid, ios_version=ios_v) == "ios26":
                        target_id = "d10_ios26"
                        target_label = "iPhone 7 (Qualcomm · Experimental) · iOS 26.7.5 (Beta)"
                    else:
                        target_id = "d10_ios18"
                        target_label = "iPhone 7 (Qualcomm · Experimental) · iOS 18.7.12"
                    supported = True
                elif prod == "iPhone8,2" or board.lower().startswith("n66"):
                    target_id = "n66_ios16"
                    target_label = "iPhone 6s Plus · iOS 16.7.16"
                    supported = True
                elif prod == "iPhone8,1" or board.lower().startswith("n71"):
                    target_id = "n71_ios16"
                    target_label = "iPhone 6s · iOS 16.7.16"
                    supported = True
                else:
                    target_id = "unsupported"
                    target_label = f"Unsupported ({prod or board or 'Unknown'})"
                    supported = False
                return {
                    "connected": True,
                    "mode": "Normal",
                    "pwnd": "",
                    "cpid": "0x8010" if target_id in ("d111_ios18", "d101_ios18", "d11_ios18", "d10_ios18", "d111_ios26", "d101_ios26", "d11_ios26", "d10_ios26") else "",
                    "ecid": ecid,
                    "product": prod or name or "iOS Device",
                    "board": board,
                    "ios_version": ios_v,
                    "device_name": name,
                    "target_id": target_id,
                    "target_label": target_label,
                    "supported": supported,
                }
        except Exception:
            pass

    if bus["ok"] and passive_mode is not None:
        base = dict(prev or {})
        base["connected"] = True
        base["mode"] = passive_mode
        base.setdefault("supported", True)
        return base

    return {
        "connected": False,
        "mode": "Disconnected",
        "pwnd": "",
        "cpid": "",
        "bdid": "",
        "ecid": "",
        "product": "",
        "board": "",
        "ios_version": "",
        "supported": True,
    }

def _classify_crash_name(name: str) -> str:
    low = name.lower()
    if low.startswith("panic-full") or low.startswith("panic-base") or "panic" in low:
        return "panic"
    if low.endswith((".ips", ".ips.synced", ".crash")):
        return "crash"
    return "log"


def _is_allowed_crash_name(name: str) -> bool:
    low = name.lower()
    if not low or low.startswith("."):
        return False
    return any(low.endswith(ext) for ext in CRASH_ALLOWED_EXTS)


def list_device_crash_logs(root_dir: Path, cache_dir: Path) -> dict:
    # 1. Primary path: USB SSH (works without pairing on yigitzra1n iOS 16 and sees daemon/panic logs too)
    ssh_err = ""
    try:
        with usb_ssh.open_usb_ssh(host="127.0.0.1", explicit_port=0, wait_tries=3) as (host, _port, pw, opts):
            remote_script = (
                "for d in /private/var/mobile/Library/Logs/CrashReporter "
                "/private/var/mobile/Library/Logs/CrashReporter/Panics "
                "/private/var/mobile/Library/Logs/CrashReporter/Retired "
                "/Library/Logs/CrashReporter; do "
                "[ -d \"$d\" ] || continue; "
                "find \"$d\" -maxdepth 1 -type f 2>/dev/null; "
                "done | sort -u | while IFS= read -r f; do "
                "st=$(stat -f '%m|%z' \"$f\" 2>/dev/null || stat -c '%Y|%s' \"$f\" 2>/dev/null || echo '0|0'); "
                "printf '%s|%s\\n' \"$st\" \"$f\"; "
                "done"
            )
            r = subprocess.run(
                ["sshpass", "-p", pw, "ssh", *opts, f"root@{host}", remote_script],
                capture_output=True,
                text=True,
                timeout=12.0,
            )
            if r.returncode == 0:
                items = []
                for ln in r.stdout.splitlines():
                    parts = ln.split("|", 2)
                    if len(parts) != 3:
                        continue
                    try:
                        mtime = int(parts[0] or "0")
                        size = int(parts[1] or "0")
                    except ValueError:
                        continue
                    fpath = parts[2].strip()
                    fname = os.path.basename(fpath)
                    if not _is_allowed_crash_name(fname) or size <= 0:
                        continue
                    items.append(
                        {
                            "name": fname,
                            "path": fpath,
                            "size": size,
                            "mtime": mtime,
                            "category": _classify_crash_name(fname),
                            "source": "ssh",
                        }
                    )
                items.sort(key=lambda x: (x["mtime"], x["name"]), reverse=True)
                return {"ok": True, "source": "ssh", "logs": items[:150], "error": ""}
            ssh_err = r.stderr.strip()
    except Exception as exc:
        ssh_err = str(exc)

    # 2. Fallback path: libimobiledevice idevicecrashreport -k (keeps files on device)
    icr = find_tool(root_dir, "idevicecrashreport")
    idev_id = find_tool(root_dir, "idevice_id")
    if icr and idev_id:
        try:
            r_id = subprocess.run([idev_id, "-l"], capture_output=True, text=True, timeout=2.0)
            udids = [ln.strip() for ln in r_id.stdout.splitlines() if ln.strip()]
            if udids:
                afc_dir = cache_dir / "afc"
                if afc_dir.exists():
                    shutil.rmtree(afc_dir, ignore_errors=True)
                afc_dir.mkdir(parents=True, exist_ok=True)
                r_pull = subprocess.run(
                    [icr, "-u", udids[0], "-k", str(afc_dir)],
                    capture_output=True,
                    text=True,
                    timeout=18.0,
                )
                if r_pull.returncode == 0:
                    items = []
                    for fp in afc_dir.rglob("*"):
                        if not fp.is_file() or fp.is_symlink():
                            continue
                        if not _is_allowed_crash_name(fp.name):
                            continue
                        try:
                            st = fp.stat()
                        except OSError:
                            continue
                        if st.st_size <= 0:
                            continue
                        rel = str(fp.relative_to(afc_dir))
                        items.append(
                            {
                                "name": fp.name,
                                "path": rel,
                                "size": int(st.st_size),
                                "mtime": int(st.st_mtime),
                                "category": _classify_crash_name(fp.name),
                                "source": "afc",
                            }
                        )
                    items.sort(key=lambda x: (x["mtime"], x["name"]), reverse=True)
                    return {"ok": True, "source": "afc", "logs": items[:150], "error": ""}
        except Exception:
            pass

    return {
        "ok": False,
        "source": "none",
        "logs": [],
        "error": ssh_err or "Could not read device logs over USB SSH or AFC (unlock & trust device or boot iOS 16).",
    }


def read_device_crash_log(source: str, path: str, cache_dir: Path) -> tuple[bytes, str]:
    if source == "ssh":
        if not path or "\n" in path or "\r" in path or "'" in path or ".." in Path(path).parts:
            raise ValueError("Invalid remote crash log path")
        if not any(path.startswith(pref) for pref in CRASH_ALLOWED_PREFIXES):
            raise ValueError("Path is outside CrashReporter directories")
        fname = os.path.basename(path)
        if not _is_allowed_crash_name(fname):
            raise ValueError("Unsupported crash log file type")
        with usb_ssh.open_usb_ssh(host="127.0.0.1", explicit_port=0, wait_tries=4) as (host, _port, pw, opts):
            try:
                r = subprocess.run(
                    ["sshpass", "-p", pw, "ssh", *opts, f"root@{host}", f"head -c {MAX_CRASH_UPLOAD_BYTES + 1} '{path}'"],
                    capture_output=True,
                    timeout=20.0,
                )
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError(f"Timed out reading {fname} over USB SSH") from exc
            if r.returncode != 0:
                raise RuntimeError(f"Failed reading {fname} over USB SSH: {r.stderr.decode('utf-8', 'replace').strip()}")
            raw = r.stdout
            if not raw:
                raise RuntimeError(f"Empty file: {fname}")
            if len(raw) > MAX_CRASH_UPLOAD_BYTES:
                raise RuntimeError(f"File exceeds 5 MB limit: {fname}")
            return raw, fname

    if source == "afc":
        afc_dir = (cache_dir / "afc").resolve()
        fp = (afc_dir / path).resolve()
        if not fp.is_file() or not str(fp).startswith(str(afc_dir) + os.sep):
            raise ValueError("Cached AFC crash log not found (refresh list and retry)")
        if not _is_allowed_crash_name(fp.name):
            raise ValueError("Unsupported crash log file type")
        raw = fp.read_bytes()
        if not raw or len(raw) > MAX_CRASH_UPLOAD_BYTES:
            raise RuntimeError("Invalid or oversized crash log")
        return raw, fp.name

    raise ValueError("Unsupported crash log source")


def read_version(root_dir: Path) -> str:
    vf = root_dir / "VERSION"
    if vf.is_file():
        return vf.read_text(encoding="utf-8", errors="ignore").strip() or "7.0.0"
    return "7.0.0"

def _file_min_size(p: Path, min_bytes: int) -> bool:
    try:
        return p.is_file() and p.stat().st_size >= min_bytes
    except OSError:
        return False

def compute_workspace_status(root_dir: Path, dev_override: dict | None = None) -> dict:
    build_dir = root_dir / "build"
    ipsw_dir = root_dir / "ipsw"
    ipsws = [p.name for p in ipsw_dir.glob("*.ipsw") if not p.name.endswith(".part") and _file_min_size(p, 100 * 1024 * 1024)] if ipsw_dir.is_dir() else []
    has_a9_install = (
        _file_min_size(build_dir / "hybrid_ipsw/098-68805-067.dmg", 100 * 1024 * 1024)
        and _file_min_size(build_dir / "kernelcache.release.n71.im4p", 5 * 1024 * 1024)
    )
    has_a9 = (
        (build_dir / "hybrid_ipsw/Firmware/all_flash").is_dir()
        and _file_min_size(build_dir / "kernelcache.release.n71.im4p", 5 * 1024 * 1024)
        and _file_min_size(build_dir / "DeviceTree.n71map.im4p", 4 * 1024)
        and _file_min_size(build_dir / "bin/hw_init_probe.bin", 10 * 1024)
        and _file_min_size(build_dir / "engine/bin/engine_helper", 100 * 1024)
    )
    has_a9_n66_install = (
        _file_min_size(build_dir / "n66_ios16/hybrid_ipsw/098-68819-067.dmg", 100 * 1024 * 1024)
        and _file_min_size(build_dir / "n66_ios16/kernelcache.release.n66.im4p", 5 * 1024 * 1024)
    )
    has_a9_n66 = (
        (build_dir / "n66_ios16/hybrid_ipsw/Firmware/all_flash").is_dir()
        and _file_min_size(build_dir / "n66_ios16/kernelcache.release.n66.im4p", 5 * 1024 * 1024)
        and _file_min_size(build_dir / "n66_ios16/DeviceTree.n66map.im4p", 4 * 1024)
        and _file_min_size(build_dir / "bin/hw_init_probe.bin", 10 * 1024)
        and _file_min_size(build_dir / "engine/bin/engine_helper", 100 * 1024)
    )
    a10_dir = build_dir / "d111_ios18"
    has_a10_common = (
        _file_min_size(a10_dir / "ygr_binpack.dmg", 1024 * 1024)
        and _file_min_size(a10_dir / "ygr_a10_stage1_rd.dmg", 20 * 1024 * 1024)
        and _file_min_size(a10_dir / "ygr_a10_installer_rd.dmg", 20 * 1024 * 1024)
    )
    has_a10_d111 = has_a10_common and _file_min_size(a10_dir / "ygr_overlay_d111.tar", 50 * 1024 * 1024)
    has_a10_d101 = has_a10_common and _file_min_size(a10_dir / "ygr_overlay_d101.tar", 50 * 1024 * 1024)
    has_a10_d11 = has_a10_common and _file_min_size(a10_dir / "ygr_overlay_d11.tar", 50 * 1024 * 1024)
    has_a10_d10 = has_a10_common and _file_min_size(a10_dir / "ygr_overlay_d10.tar", 50 * 1024 * 1024)
    has_a10 = has_a10_d111 or has_a10_d101 or has_a10_d11 or has_a10_d10
    a10_26_dir = build_dir / "d111_ios26"
    a10_26_built = a10_26_dir / "deps/built"
    has_a10_26_base = (
        _file_min_size(a10_26_dir / "ygr_binpack.dmg", 1024 * 1024)
        and _file_min_size(a10_26_dir / "ygr_ramdisk_26.dmg", 1024 * 1024)
        and (
            _file_min_size(a10_26_dir / "ygr_a10_installer_rd.dmg", 20 * 1024 * 1024)
            or _file_min_size(a10_26_dir / "rd_stage2_17.dmg", 20 * 1024 * 1024)
        )
        and _file_min_size(a10_26_built / "AVE26.im4p", 1024)
        and _file_min_size(a10_26_built / "sep_d111_ios26.im4p", 1024)
        and _file_min_size(a10_26_dir / "26images/root.dmg", 1024 * 1024 * 1024)
        and (a10_26_dir / "26images/.root.dmg.retargeted").is_file()
        and _file_min_size(a10_26_dir / "26images/os.dmg", 1024 * 1024 * 1024)
        and (a10_26_dir / "26images/.os.dmg.retargeted").is_file()
        and _file_min_size(a10_26_dir / "26images/app.dmg", 10 * 1024 * 1024)
        and (a10_26_dir / "26images/.app.dmg.retargeted").is_file()
        and all(
            _file_min_size(a10_26_dir / "26images" / fn, 1) or _file_min_size(root_dir / "deps_ios26/26images" / fn, 1)
            for fn in ("app.dmg.root_hash", "app.dmg.trustcache", "os.dmg.root_hash", "os.dmg.trustcache")
        )
    )
    has_a10_26_rd1_d111 = (
        _file_min_size(a10_26_dir / "ygr_a10_stage1_rd.dmg", 20 * 1024 * 1024)
        or _file_min_size(a10_26_dir / "rd_stage1_15.dmg", 20 * 1024 * 1024)
    )
    has_a10_26_rd1_d101 = _file_min_size(a10_26_dir / "rd_stage1_15_d101.dmg", 20 * 1024 * 1024)
    has_a10_26_intel_kc = _file_min_size(a10_26_built / "kernelcache_d111_26.7.5.im4p", 5 * 1024 * 1024)
    has_a10_26_qc_kc = (
        _file_min_size(a10_26_built / "kernelcache_d11_qc_26.7.5.im4p", 5 * 1024 * 1024)
        and (a10_26_built / ".qc_relink_v3").is_file()
    )
    has_a10_d111_ios26 = (
        has_a10_26_base and has_a10_26_rd1_d111 and has_a10_26_intel_kc
        and _file_min_size(a10_26_built / "devicetree.d111ap.im4p", 1024)
        and _file_min_size(a10_26_built / "llb_d11.bin", 1024)
        and (
            _file_min_size(a10_26_dir / "ygr_overlay_d111.tar", 50 * 1024 * 1024)
            or _file_min_size(a10_26_dir / "ygr_overlay_d111ap.tar", 50 * 1024 * 1024)
        )
    )
    has_a10_d101_ios26 = (
        has_a10_26_base and has_a10_26_rd1_d101 and has_a10_26_intel_kc
        and _file_min_size(a10_26_built / "devicetree.d101ap.im4p", 1024)
        and _file_min_size(a10_26_built / "llb_d10.bin", 1024)
        and (
            _file_min_size(a10_26_dir / "ygr_overlay_d101.tar", 50 * 1024 * 1024)
            or _file_min_size(a10_26_dir / "ygr_overlay_d101ap.tar", 50 * 1024 * 1024)
        )
    )
    has_a10_d11_ios26 = (
        has_a10_26_base and has_a10_26_rd1_d111 and has_a10_26_qc_kc
        and _file_min_size(a10_26_built / "devicetree.d11ap.im4p", 1024)
        and _file_min_size(a10_26_built / "llb_d11.bin", 1024)
        and (
            _file_min_size(a10_26_dir / "ygr_overlay_d11.tar", 50 * 1024 * 1024)
            or _file_min_size(a10_26_dir / "ygr_overlay_d11ap.tar", 50 * 1024 * 1024)
        )
    )
    has_a10_d10_ios26 = (
        has_a10_26_base and has_a10_26_rd1_d101 and has_a10_26_qc_kc
        and _file_min_size(a10_26_built / "devicetree.d10ap.im4p", 1024)
        and _file_min_size(a10_26_built / "llb_d10.bin", 1024)
        and (
            _file_min_size(a10_26_dir / "ygr_overlay_d10.tar", 50 * 1024 * 1024)
            or _file_min_size(a10_26_dir / "ygr_overlay_d10ap.tar", 50 * 1024 * 1024)
        )
    )
    has_a10_26 = has_a10_d111_ios26 or has_a10_d101_ios26 or has_a10_d11_ios26 or has_a10_d10_ios26
    block_dir = build_dir / "engine/block"
    blocks = sorted([p.name for p in block_dir.glob("*.bin")]) if block_dir.is_dir() else []
    state_file = build_dir / ".install_state"
    install_state = state_file.read_text(encoding="utf-8", errors="ignore").strip() if state_file.is_file() else ""
    dev = dev_override if dev_override is not None else probe_usb_device(root_dir)
    a10_boot_dir = a10_dir / "boot"
    install_state_a10 = ""
    has_a10_bundle_d111 = False
    has_a10_bundle_d101 = False
    has_a10_bundle_d11 = False
    has_a10_bundle_d10 = False
    if a10_boot_dir.is_dir():
        dev_ecid = str(dev.get("ecid") or "").upper().removeprefix("0X").lstrip("0")
        for bsub in a10_boot_dir.iterdir():
            if not bsub.is_dir() or bsub.name.startswith((".", "_")):
                continue
            if dev_ecid and bsub.name.upper().lstrip("0") != dev_ecid:
                continue
            if _file_min_size(bsub / "llb.img4", 100 * 1024) and (bsub / ".install_done").is_file():
                bf = bsub / ".board"
                bval = bf.read_text(encoding="utf-8", errors="ignore").strip().lower() if bf.is_file() else "d111ap"
                if bval == "d101ap":
                    has_a10_bundle_d101 = True
                elif bval == "d11ap":
                    has_a10_bundle_d11 = True
                elif bval == "d10ap":
                    has_a10_bundle_d10 = True
                else:
                    has_a10_bundle_d111 = True
        marks = (
            [a10_boot_dir / dev_ecid / ".stage1_done"]
            if dev_ecid and (a10_boot_dir / dev_ecid).is_dir()
            else list(a10_boot_dir.glob("*/.stage1_done"))
        )
        for mark in marks:
            if mark.is_file():
                install_state_a10 = "STEP 1/2 done (Next: STEP 2/2)"
                break
    a10_26_boot_dir = a10_26_dir / "boot"
    install_state_a10_ios26 = ""
    has_a10_bundle_d111_ios26 = False
    has_a10_bundle_d101_ios26 = False
    has_a10_bundle_d11_ios26 = False
    has_a10_bundle_d10_ios26 = False
    if a10_26_boot_dir.is_dir():
        dev_ecid = str(dev.get("ecid") or "").upper().removeprefix("0X").lstrip("0")
        for bsub in a10_26_boot_dir.iterdir():
            if not bsub.is_dir() or bsub.name.startswith((".", "_")):
                continue
            if dev_ecid and bsub.name.upper().lstrip("0") != dev_ecid:
                continue
            if _file_min_size(bsub / "llb.img4", 100 * 1024) and (bsub / ".install_done").is_file():
                bf = bsub / ".board"
                bval = bf.read_text(encoding="utf-8", errors="ignore").strip().lower() if bf.is_file() else ""
                if bval == "d101ap":
                    has_a10_bundle_d101_ios26 = True
                elif bval == "d11ap":
                    has_a10_bundle_d11_ios26 = True
                elif bval == "d10ap":
                    has_a10_bundle_d10_ios26 = True
                elif bval == "d111ap":
                    has_a10_bundle_d111_ios26 = True
        marks_26 = (
            [a10_26_boot_dir / dev_ecid / ".stage1_done"]
            if dev_ecid and (a10_26_boot_dir / dev_ecid).is_dir()
            else list(a10_26_boot_dir.glob("*/.stage1_done"))
        )
        for mark in marks_26:
            if mark.is_file():
                install_state_a10_ios26 = "STEP 1/2 done (Next: STEP 2/2)"
                break
    if dev.get("target_id") == "d111_ios18":
        prep_ready = has_a10_d111
    elif dev.get("target_id") == "d101_ios18":
        prep_ready = has_a10_d101
    elif dev.get("target_id") == "d11_ios18":
        prep_ready = has_a10_d11
    elif dev.get("target_id") == "d10_ios18":
        prep_ready = has_a10_d10
    elif dev.get("target_id") == "d111_ios26":
        prep_ready = has_a10_d111_ios26
    elif dev.get("target_id") == "d101_ios26":
        prep_ready = has_a10_d101_ios26
    elif dev.get("target_id") == "d11_ios26":
        prep_ready = has_a10_d11_ios26
    elif dev.get("target_id") == "d10_ios26":
        prep_ready = has_a10_d10_ios26
    elif dev.get("target_id") == "n66_ios16":
        prep_ready = has_a9_n66
    elif dev.get("target_id") == "n71_ios16":
        prep_ready = has_a9
    else:
        prep_ready = has_a9 or has_a9_n66 or has_a10 or has_a10_26
    return {
        "version": read_version(root_dir),
        "platform": "macOS" if sys.platform == "darwin" else "Linux",
        "arch": os.uname().machine,
        "host_os": host_os_label(),
        "root_dir": str(root_dir),
        "client_id": derive_client_id(),
        "sender_name": load_sender_name(),
        "ipsw_count": len(ipsws),
        "ipsw_ready": len(ipsws) >= 3,
        "prepare_ready": prep_ready,
        "prepare_ready_a9": has_a9,
        "prepare_ready_a9_install": has_a9_install,
        "prepare_ready_a9_n66": has_a9_n66,
        "prepare_ready_a9_n66_install": has_a9_n66_install,
        "prepare_ready_a10": has_a10_d111,
        "prepare_ready_a10_d101": has_a10_d101,
        "prepare_ready_a10_d11": has_a10_d11,
        "prepare_ready_a10_d10": has_a10_d10,
        "prepare_ready_a10_d111_ios26": has_a10_d111_ios26,
        "prepare_ready_a10_d101_ios26": has_a10_d101_ios26,
        "prepare_ready_a10_d11_ios26": has_a10_d11_ios26,
        "prepare_ready_a10_d10_ios26": has_a10_d10_ios26,
        "has_a10_bundle_d111": has_a10_bundle_d111,
        "has_a10_bundle_d101": has_a10_bundle_d101,
        "has_a10_bundle_d11": has_a10_bundle_d11,
        "has_a10_bundle_d10": has_a10_bundle_d10,
        "has_a10_bundle_d111_ios26": has_a10_bundle_d111_ios26,
        "has_a10_bundle_d101_ios26": has_a10_bundle_d101_ios26,
        "has_a10_bundle_d11_ios26": has_a10_bundle_d11_ios26,
        "has_a10_bundle_d10_ios26": has_a10_bundle_d10_ios26,
        "active_target": dev.get("target_id", ""),
        "boot_blocks": blocks,
        "has_boot_block": len(blocks) > 0,
        "install_state": install_state,
        "install_state_a10": install_state_a10,
        "install_state_a10_ios26": install_state_a10_ios26,
    }

USB_EXCLUSIVE_CMDS = {
    "install", "upgrade", "boot", "ssh-ramdisk", "uninstall", "fetch-preboot",
    "patch", "install-app", "sideload", "panic-check", "panic-send",
}

class BridgeState:
    def __init__(self, root_dir: Path, token: str, port: int, defer_shim: bool = False) -> None:
        self.root_dir = root_dir
        self.token = token
        self.port = port
        self.lock = threading.Lock()
        self.proc: subprocess.Popen | None = None
        self.master_fd: int | None = None
        self.running_cmd: str = ""
        self.starting_cmd: bool = False
        self.run_id: int = 0
        self.stopped_by_user: bool = False
        self.allowed_picked_paths: set[str] = set()
        self.last_dev_cache: dict = {"connected": False, "mode": "Disconnected", "supported": True, "poll_seq": 0}
        self._dev_poll_seq: int = 0
        self._dev_stop = threading.Event()
        self._dev_wake = threading.Event()
        self.log_lines: list[dict] = []
        self.dl_progress: dict | None = None
        self.live_line: dict | None = None
        self.sse_clients: list[queue.Queue] = []
        self.askpass_event = threading.Event()
        self.askpass_lock = threading.Lock()
        self.askpass_result: str | None = None
        self.askpass_pending: bool = False
        self.askpass_prompt: str = ""
        self.shim_dir = Path(tempfile.mkdtemp(prefix="yigitz_gui_shim_"))
        self.crash_cache_dir = Path(tempfile.mkdtemp(prefix="yigitz_gui_crash_"))
        self.askpass_path = self.shim_dir / "askpass.sh"
        if not defer_shim:
            self._setup_sudo_shim()
        self._dev_thread = threading.Thread(target=self._device_monitor_loop, name="ygr-device-monitor", daemon=True)
        self._dev_thread.start()

    def _is_usb_busy(self) -> bool:
        return (
            (self.starting_cmd and self.running_cmd in USB_EXCLUSIVE_CMDS)
            or (
                self.proc is not None
                and self.proc.poll() is None
                and self.running_cmd in USB_EXCLUSIVE_CMDS
            )
        )

    def wake_device_monitor(self) -> None:
        self._dev_wake.set()

    def _device_monitor_loop(self) -> None:
        prev_sig = None
        while not self._dev_stop.is_set():
            with self.lock:
                is_busy = self._is_usb_busy()
                prev_snap = dict(self.last_dev_cache)
            try:
                dev = probe_usb_device(self.root_dir, passive_only=is_busy, prev=prev_snap)
            except Exception:
                dev = dict(prev_snap)
            if is_busy:
                dev["busy"] = True
            else:
                dev.pop("busy", None)
            with self.lock:
                self._dev_poll_seq += 1
                dev["poll_seq"] = self._dev_poll_seq
                self.last_dev_cache = dict(dev)
            sig = (
                bool(dev.get("connected")),
                dev.get("mode", ""),
                dev.get("target_id", ""),
                dev.get("ecid", ""),
                dev.get("board", ""),
                dev.get("ios_version", ""),
                dev.get("pwnd", ""),
                bool(dev.get("busy", False)),
            )
            if sig != prev_sig:
                prev_sig = sig
                self.broadcast("device", {"device": dict(dev)})
            interval = 0.75 if (is_busy or dev.get("mode") in ("Recovery", "DFU", "PongoOS")) else 1.5
            self._dev_wake.wait(timeout=interval)
            self._dev_wake.clear()

    def probe_device_safe(self) -> dict:
        with self.lock:
            snap = dict(self.last_dev_cache)
            if self._is_usb_busy():
                snap["busy"] = True
        return snap

    def _setup_sudo_shim(self) -> None:
        askpass = self.shim_dir / "askpass.sh"
        if sys.platform == "darwin":
            askpass.write_text(
                "#!/usr/bin/env bash\n"
                'osascript -e \'Tell application "System Events" to display dialog "yigitzra1n requires administrator privileges to continue." default answer "" with hidden answer with title "yigitzra1n"\' '
                '-e \'text returned of result\' 2>/dev/null\n',
                encoding="utf-8",
            )
        else:
            askpass.write_text(
                "#!/usr/bin/env bash\n"
                "if command -v zenity >/dev/null 2>&1 && [[ -n \"${DISPLAY:-${WAYLAND_DISPLAY:-}}\" ]]; then\n"
                '  zenity --password --title="yigitzra1n Administrator Password" 2>/dev/null && exit 0\n'
                "fi\n"
                "if command -v kdialog >/dev/null 2>&1 && [[ -n \"${DISPLAY:-${WAYLAND_DISPLAY:-}}\" ]]; then\n"
                '  kdialog --password "yigitzra1n requires administrator privileges:" --title "yigitzra1n" 2>/dev/null && exit 0\n'
                "fi\n"
                f'curl -fsS -H "X-Gui-Token: {self.token}" "http://127.0.0.1:{self.port}/api/askpass_wait"\n',
                encoding="utf-8",
            )
        askpass.chmod(0o700)

        real_sudo = shutil.which("sudo") or "/usr/bin/sudo"
        sudo_shim = self.shim_dir / "sudo"
        sudo_shim.write_text(
            "#!/usr/bin/env bash\n"
            f'export SUDO_ASKPASS="{askpass}"\n'
            'for _a in "$@"; do\n'
            '  case "$_a" in\n'
            '    --) break ;;\n'
            f'    -n|--non-interactive) exec "{real_sudo}" "$@" ;;\n'
            '    -*) ;;\n'
            '    *) break ;;\n'
            '  esac\n'
            'done\n'
            f'exec "{real_sudo}" -A "$@"\n',
            encoding="utf-8",
        )
        sudo_shim.chmod(0o755)
        self.askpass_path = askpass

    def cleanup(self) -> None:
        self._dev_stop.set()
        self._dev_wake.set()
        self.stop_command(synchronous=True)
        shutil.rmtree(self.shim_dir, ignore_errors=True)
        shutil.rmtree(self.crash_cache_dir, ignore_errors=True)

    def broadcast(self, event_type: str, data: dict) -> None:
        payload = {"type": event_type, "ts": int(time.time()), **data}
        with self.lock:
            if event_type == "log":
                if payload.get("partial"):
                    self.live_line = payload
                else:
                    self.live_line = None
                    self.log_lines.append(payload)
                    if len(self.log_lines) > 1500:
                        self.log_lines = self.log_lines[-1000:]
            elif event_type in ("started", "finished"):
                self.live_line = None
                self.dl_progress = None
            elif event_type == "progress":
                self.dl_progress = dict(payload) if payload.get("active") else None
            dead = []
            for q in self.sse_clients:
                try:
                    q.put_nowait(payload)
                except queue.Full:
                    dead.append(q)
            for q in dead:
                if q in self.sse_clients:
                    self.sse_clients.remove(q)

    def start_command(self, cmd: str, extra_args: list[str]) -> tuple[bool, str]:
        if cmd not in ALLOWED_CMDS:
            return False, f"Command not allowed: {cmd}"
        cmd_banner = f"$ yigitzra1n {cmd} {' '.join(extra_args)}".strip()
        with self.lock:
            if self.starting_cmd or (self.proc is not None and self.proc.poll() is None):
                return False, f"Already running: {self.running_cmd}"
            self.run_id += 1
            cur_id = self.run_id
            self.running_cmd = cmd
            self.starting_cmd = True
            self.stopped_by_user = False
            self.log_lines = [{
                "type": "log",
                "ts": int(time.time()),
                "run_id": cur_id,
                "line": cmd_banner,
                "partial": False,
                "is_err": False,
            }]
            self.live_line = None

        script = self.root_dir / "yigitzra1n.sh"
        argv = ["bash", str(script), cmd, *extra_args]
        env = os.environ.copy()
        mac_bin = self.root_dir / "tools/host_bin/macos-universal"
        extra_path = f"{self.shim_dir}:{mac_bin}" if (sys.platform == "darwin" and mac_bin.is_dir()) else str(self.shim_dir)
        env["PATH"] = f"{extra_path}:{env.get('PATH', '/usr/local/bin:/usr/bin:/bin')}"
        env["SUDO_ASKPASS"] = str(self.askpass_path)
        env["YIGITZRA1N_FROM_GUI"] = "1"
        env["YIGITZRA1N_MSG_CHECKED"] = "1"
        if cmd != "update":
            env["YIGITZRA1N_NO_UPDATE"] = "1"
        else:
            env.pop("YIGITZRA1N_NO_UPDATE", None)
        env["TERM"] = "xterm-256color"

        master_fd = -1
        slave_fd = -1
        try:
            master_fd, slave_fd = pty.openpty()
            try:
                fcntl.ioctl(slave_fd, termios.TIOCSWINSZ, struct.pack("HHHH", 32, 120, 0, 0))
            except OSError:
                pass
            proc = subprocess.Popen(
                argv,
                cwd=str(self.root_dir),
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                env=env,
                start_new_session=True,
                close_fds=True,
            )
            os.close(slave_fd)
            slave_fd = -1
        except Exception as exc:
            if slave_fd >= 0:
                try:
                    os.close(slave_fd)
                except OSError:
                    pass
            if master_fd >= 0:
                try:
                    os.close(master_fd)
                except OSError:
                    pass
            with self.lock:
                self.starting_cmd = False
                self.running_cmd = ""
            return False, f"Failed to start {cmd}: {exc}"

        aborted_during_start = False
        with self.lock:
            if self.stopped_by_user:
                aborted_during_start = True
                self.starting_cmd = False
                self.running_cmd = ""
            else:
                self.proc = proc
                self.master_fd = master_fd
                self.starting_cmd = False

        if aborted_during_start:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                try:
                    proc.kill()
                except OSError:
                    pass
            try:
                os.close(master_fd)
            except OSError:
                pass
            try:
                proc.wait(timeout=2.0)
            except Exception:
                pass
            self.broadcast("log", {"run_id": cur_id, "line": "[*] Stopped by user.", "partial": False, "is_err": False})
            self.broadcast("finished", {"run_id": cur_id, "command": cmd, "exit_code": 130, "stopped": True})
            self.wake_device_monitor()
            return False, "Stopped by user"

        self.broadcast("started", {"run_id": cur_id, "command": cmd, "args": extra_args, "banner": cmd_banner})
        t = threading.Thread(target=self._pump_pty, args=(cur_id, proc, master_fd, cmd), daemon=True)
        t.start()
        return True, "ok"

    def _pump_pty(self, run_id: int, proc: subprocess.Popen, master_fd: int, cmd: str) -> None:
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        pending_esc = ""
        cur_line = ""
        pending_cr = False
        last_live: str | None = None
        in_err_marker = False
        in_raw_tb = False
        skip_hdiutil_cont = False
        dl_label_hint = "Downloading..."
        last_prog_ts = 0.0
        dl_re = re.compile(r"^\[DL\]\s+(.+?)\s*\|\s*([0-9]+(?:\.[0-9]+)?)%\s*\|\s*(.+?)\s*\|\s*(.+?)\s*$")
        curl_bar_re = re.compile(r"^[#O=\-\s]*([0-9]{1,3}(?:\.[0-9]+)?)%\s*$")
        hint_re = re.compile(r"^(?:\[\*\]\s*Downloading\s+|GET\s+|\[GET\]\s+)(.+?)(?:\.\.\.|$)")
        step_re = re.compile(r"^\[(\d+)/(\d+)\]\s+(.+?)(?:\.\.\.|$)")
        ygr_re = re.compile(r"^\[YGR\d*\]\s+([^:]+):\s+([0-9]+(?:\.[0-9]+)?)%\s*(?:\(([^)]+)\))?")
        cur_step_tag = ""
        cur_step_label = ""

        def maybe_emit_progress(line_txt: str) -> None:
            nonlocal dl_label_hint, last_prog_ts, cur_step_tag, cur_step_label
            s = line_txt.strip()
            if not s:
                return
            ms = step_re.match(s)
            if ms:
                cur_n, tot_n = int(ms.group(1)), int(ms.group(2))
                if tot_n > 0 and 1 <= cur_n <= tot_n:
                    cur_step_tag = f"{cur_n}/{tot_n}"
                    cur_step_label = ms.group(3).strip().rstrip(".")
                    step_pct = max(0.0, min(99.0, round(((cur_n - 1) / tot_n) * 100.0, 1)))
                    last_prog_ts = time.monotonic()
                    self.broadcast("progress", {
                        "run_id": run_id,
                        "active": True,
                        "step": cur_step_tag,
                        "label": cur_step_label,
                        "percent": step_pct,
                        "detail": "",
                        "speed": "",
                    })
                return
            my = ygr_re.match(s)
            if my:
                fname = my.group(1).strip()
                pct = max(0.0, min(100.0, float(my.group(2))))
                detail = (my.group(3) or "").strip()
                now = time.monotonic()
                if pct < 100.0 and (now - last_prog_ts) < 0.2:
                    return
                last_prog_ts = now
                lbl = f"{cur_step_label} · {fname}" if cur_step_label else fname
                self.broadcast("progress", {
                    "run_id": run_id,
                    "active": True,
                    "step": cur_step_tag,
                    "label": lbl,
                    "percent": round(pct, 1),
                    "detail": detail,
                    "speed": "",
                })
                return
            mh = hint_re.match(s)
            if mh:
                dl_label_hint = mh.group(1).strip().rstrip(".")
                return
            m = dl_re.match(s)
            if m:
                lbl, pct_s, detail, speed = m.group(1).strip(), m.group(2), m.group(3).strip(), m.group(4).strip()
                pct = max(0.0, min(100.0, float(pct_s)))
                is_done = speed.lower() == "done" or pct >= 100.0
                now = time.monotonic()
                if not is_done and (now - last_prog_ts) < 0.25:
                    return
                last_prog_ts = now
                self.broadcast("progress", {
                    "run_id": run_id,
                    "active": not is_done,
                    "step": cur_step_tag,
                    "label": lbl,
                    "percent": round(pct, 1),
                    "detail": detail,
                    "speed": "" if is_done else speed,
                })
                return
            mc = curl_bar_re.match(s)
            if mc:
                pct = max(0.0, min(100.0, float(mc.group(1))))
                is_done = pct >= 100.0
                now = time.monotonic()
                if not is_done and (now - last_prog_ts) < 0.25:
                    return
                last_prog_ts = now
                self.broadcast("progress", {
                    "run_id": run_id,
                    "active": not is_done,
                    "step": cur_step_tag,
                    "label": dl_label_hint,
                    "percent": round(pct, 1),
                    "detail": "",
                    "speed": "",
                })

        def emit_committed_line(line_txt: str) -> None:
            nonlocal in_err_marker, in_raw_tb, skip_hdiutil_cont
            s = line_txt.strip()
            if s.startswith("hdiutil: WARNING:") and "is deprecated" in s:
                skip_hdiutil_cont = not s.endswith("instead.")
                return
            if skip_hdiutil_cont:
                if s.endswith("instead.") or not s or s.startswith(("[", "OK ", "===")):
                    skip_hdiutil_cont = False
                if "instead." in s or "--mountOptions" in s or "mountPoint" in s or "diskutil" in s:
                    return
            if s == "__YGR_ERR_BEGIN__":
                in_err_marker = True
                return
            if s == "__YGR_ERR_END__":
                in_err_marker = False
                return
            is_err = in_err_marker
            if not is_err:
                if s.startswith("Traceback (most recent call last):") or s.startswith("During handling of the above exception"):
                    in_raw_tb = True
                    is_err = True
                elif in_raw_tb:
                    is_err = True
                    if s and not line_txt.startswith((" ", "\t")) and not s.startswith(("File \"", "~", "^", "...")):
                        in_raw_tb = False
                elif s == "KeyboardInterrupt" or s.endswith(": KeyboardInterrupt"):
                    is_err = True
            if self.stopped_by_user and is_err:
                return
            if not is_err:
                maybe_emit_progress(line_txt)
            self.broadcast("log", {"run_id": run_id, "line": line_txt, "partial": False, "is_err": is_err})

        def emit_live() -> None:
            nonlocal last_live
            if in_err_marker or in_raw_tb or self.stopped_by_user:
                return
            if cur_line.strip() and cur_line != last_live:
                last_live = cur_line
                maybe_emit_progress(cur_line)
                self.broadcast("log", {"run_id": run_id, "line": cur_line, "partial": True, "is_err": False})

        def process_text(raw_txt: str) -> None:
            nonlocal pending_esc, cur_line, pending_cr, last_live
            txt, pending_esc = _consume_ansi(raw_txt, pending_esc)
            for ch in txt:
                if ch == "\n":
                    emit_committed_line(cur_line)
                    cur_line = ""
                    pending_cr = False
                    last_live = None
                elif ch == "\r":
                    pending_cr = True
                elif ch == "\x08":
                    if pending_cr:
                        cur_line = ""
                        pending_cr = False
                    elif cur_line:
                        cur_line = cur_line[:-1]
                elif ch == "\t" or ord(ch) >= 32:
                    if pending_cr:
                        cur_line = ""
                        pending_cr = False
                    cur_line += ch
            emit_live()

        try:
            while True:
                r, _, _ = select.select([master_fd], [], [], 0.1)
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
                process_text(decoder.decode(chunk, final=False))
            tail = decoder.decode(b"", final=True)
            if tail:
                process_text(tail)
            if cur_line:
                emit_committed_line(cur_line)
                cur_line = ""
                last_live = None
        finally:
            try:
                os.close(master_fd)
            except OSError:
                pass
            rc = proc.wait()
            stopped = bool(self.stopped_by_user or rc in (-2, -15, 130))
            with self.lock:
                if self.proc is proc:
                    self.proc = None
                    self.master_fd = None
                    self.running_cmd = ""
            if stopped and (not self.log_lines or "Stopped by user" not in str(self.log_lines[-1].get("line", ""))):
                self.broadcast("log", {"run_id": run_id, "line": "[*] Stopped by user.", "partial": False, "is_err": False})
            self.broadcast("finished", {"run_id": run_id, "command": cmd, "exit_code": 130 if stopped else rc, "stopped": stopped})
            self.wake_device_monitor()

    def send_stdin(self, text: str) -> bool:
        with self.lock:
            fd = self.master_fd
            if fd is None or self.proc is None or self.proc.poll() is not None:
                return False
        try:
            os.write(fd, text.encode("utf-8"))
            return True
        except OSError:
            return False

    def stop_command(self, synchronous: bool = False) -> bool:
        with self.lock:
            proc = self.proc
            starting = self.starting_cmd
            if starting or (proc is not None and proc.poll() is None):
                self.stopped_by_user = True
        if proc is None or proc.poll() is not None:
            return bool(starting)
        def _send_group(sig: int) -> None:
            try:
                os.killpg(proc.pid, sig)
            except OSError:
                try:
                    proc.send_signal(sig)
                except OSError:
                    pass
        _send_group(signal.SIGINT)
        def _escalate() -> None:
            for sig, wait_s in ((signal.SIGTERM, 0.8), (signal.SIGKILL, 0.8)):
                t_end = time.monotonic() + wait_s
                while time.monotonic() < t_end:
                    if proc.poll() is not None:
                        return
                    time.sleep(0.05)
                if proc.poll() is None:
                    _send_group(sig)
        if synchronous:
            _escalate()
        else:
            threading.Thread(target=_escalate, daemon=True).start()
        return True

    def request_askpass(self, prompt: str) -> str | None:
        with self.askpass_lock:
            self.askpass_event.clear()
            self.askpass_result = None
            self.askpass_pending = True
            self.askpass_prompt = prompt
            self.broadcast("askpass", {"prompt": prompt})
            self.askpass_event.wait(timeout=120.0)
            res = self.askpass_result
            self.askpass_result = None
            self.askpass_pending = False
            return res

    def resolve_askpass(self, password: str | None) -> None:
        self.askpass_result = password
        self.askpass_event.set()

def make_handler(state: BridgeState, ui_dir: Path):
    class GuiHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def _check_token(self, qs: dict[str, list[str]]) -> bool:
            hdr = self.headers.get("X-Gui-Token", "")
            qtok = (qs.get("token") or [""])[0]
            return secrets.compare_digest(hdr, state.token) or secrets.compare_digest(qtok, state.token)

        def _send_json(self, code: int, obj: dict) -> None:
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self, max_len: int = 16384) -> dict | None:
            try:
                n = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._send_json(400, {"error": "invalid_length"})
                return None
            if n < 0 or n > max_len:
                self._send_json(400, {"error": "payload_size"})
                return None
            raw = self.rfile.read(n) if n > 0 else b"{}"
            try:
                val = json.loads(raw.decode("utf-8"))
                return val if isinstance(val, dict) else {}
            except Exception:
                self._send_json(400, {"error": "invalid_json"})
                return None

        def do_GET(self):
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if path == "/" or path == "/index.html":
                if not self._check_token(qs):
                    self._send_json(403, {"error": "forbidden"})
                    return
                html = (ui_dir / "index.html").read_text(encoding="utf-8")
                html = html.replace("__GUI_TOKEN__", state.token)
                raw = html.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(raw)
                return

            if path.startswith("/assets/"):
                rel = path[len("/assets/"):]
                if ".." in rel or "/" in rel:
                    self._send_json(404, {"error": "not_found"})
                    return
                fp = ui_dir / rel
                if not fp.is_file():
                    self._send_json(404, {"error": "not_found"})
                    return
                ctype = mimetypes.guess_type(str(fp))[0] or "application/octet-stream"
                raw = fp.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(raw)
                return

            if not self._check_token(qs):
                self._send_json(403, {"error": "forbidden"})
                return

            if path == "/api/status":
                st = compute_workspace_status(state.root_dir, dev_override=state.probe_device_safe())
                with state.lock:
                    st["running_cmd"] = state.running_cmd
                    st["run_id"] = state.run_id
                    st["askpass_pending"] = state.askpass_pending
                st["gui_prefs"] = load_gui_prefs()
                self._send_json(200, st)
                return

            if path == "/api/device":
                self._send_json(200, state.probe_device_safe())
                return

            if path == "/api/forum_topics":
                cid = derive_client_id()
                vis = str((qs.get("visibility") or ["all"])[0] or "all")
                try:
                    lim = int((qs.get("limit") or ["50"])[0] or 50)
                except ValueError:
                    lim = 50
                code, resp_obj = fetch_forum_topics(cid, visibility=vis, limit=lim)
                self._send_json(code, resp_obj)
                return

            if path == "/api/crash_logs":
                res = list_device_crash_logs(state.root_dir, state.crash_cache_dir)
                self._send_json(200, res)
                return

            if path == "/api/my_attachment":
                cid = derive_client_id()
                raw_id = (qs.get("id") or [""])[0].strip()
                mid = int(raw_id) if raw_id.isdigit() else 0
                if not cid or mid <= 0:
                    self._send_json(400, {"error": "invalid_request"})
                    return
                try:
                    req = urllib.request.Request(
                        TELEMETRY_MSG_ATTACH_URL,
                        data=json.dumps({"client_id": cid, "id": mid}).encode("utf-8"),
                        headers={
                            "Content-Type": "application/json",
                            "User-Agent": f"yigitzra1n-gui/{read_version(state.root_dir)}",
                        },
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=15) as resp:
                        ctype = resp.headers.get("Content-Type", "application/octet-stream")
                        blob = resp.read(MAX_CRASH_UPLOAD_BYTES + 1)
                    if len(blob) > MAX_CRASH_UPLOAD_BYTES or not ctype.startswith("image/"):
                        self._send_json(404, {"error": "not_image"})
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", ctype.split(";", 1)[0])
                    self.send_header("Content-Length", str(len(blob)))
                    self.send_header("Cache-Control", "private, max-age=300")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("Content-Security-Policy", "default-src 'none'; sandbox")
                    self.end_headers()
                    self.wfile.write(blob)
                except urllib.error.HTTPError as e:
                    self._send_json(e.code, {"error": f"HTTP {e.code}"})
                except Exception as exc:
                    self._send_json(502, {"error": str(exc)})
                return

            if path == "/api/askpass_wait":
                pw = state.request_askpass("yigitzra1n requires administrator privileges:")
                if pw is None:
                    self.send_response(204)
                    self.end_headers()
                    return
                raw = (pw + "\n").encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            if path == "/api/stream":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                q: queue.Queue = queue.Queue(maxsize=400)
                with state.lock:
                    hist = list(state.log_lines[-200:])
                    live = dict(state.live_line) if state.live_line else None
                    cur_run_id = state.run_id
                    cur_prog = dict(state.dl_progress) if state.dl_progress else None
                    state.sse_clients.append(q)
                try:
                    sync_payload = {
                        "type": "sync",
                        "run_id": cur_run_id,
                        "device": state.probe_device_safe(),
                        "lines": [str(h.get("line", "")) for h in hist],
                        "entries": [{"line": str(h.get("line", "")), "is_err": bool(h.get("is_err", False))} for h in hist],
                        "live": str(live.get("line", "")) if live is not None else None,
                        "progress": cur_prog,
                    }
                    self.wfile.write(f"data: {json.dumps(sync_payload)}\n\n".encode("utf-8"))
                    self.wfile.flush()
                    while True:
                        try:
                            item = q.get(timeout=15.0)
                            self.wfile.write(f"data: {json.dumps(item)}\n\n".encode("utf-8"))
                            self.wfile.flush()
                        except queue.Empty:
                            self.wfile.write(b": ping\n\n")
                            self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    with state.lock:
                        if q in state.sse_clients:
                            state.sse_clients.remove(q)
                return

            self._send_json(404, {"error": "not_found"})

        def do_POST(self):
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)
            if not self._check_token(qs):
                self._send_json(403, {"error": "forbidden"})
                return

            if path == "/api/forum_topic_create":
                max_body = 40 * 1024 * 1024
            elif path == "/api/send_image":
                max_body = 8_000_000
            else:
                max_body = 16384
            data = self._read_json(max_len=max_body)
            if data is None:
                return

            if path == "/api/run":
                cmd = str(data.get("command") or "").strip()
                raw_args = data.get("args") or []
                args = [str(a) for a in raw_args if isinstance(a, (str, int, float))]
                ok, msg = state.start_command(cmd, args)
                self._send_json(200 if ok else 409, {"ok": ok, "error": "" if ok else msg})
                return

            if path == "/api/stdin":
                text = str(data.get("text") or "")
                ok = state.send_stdin(text)
                self._send_json(200 if ok else 409, {"ok": ok})
                return

            if path == "/api/dfu_reboot":
                irec = find_tool(state.root_dir, "irecovery")
                if not irec:
                    self._send_json(400, {"ok": False, "error": "irecovery not found"})
                    return
                try:
                    r = subprocess.run(
                        [irec, "-c", "reboot"],
                        capture_output=True,
                        text=True,
                        timeout=4.0,
                    )
                    state.wake_device_monitor()
                    if r.returncode == 0:
                        self._send_json(200, {"ok": True})
                    else:
                        err = (r.stderr or r.stdout or f"irecovery exited {r.returncode}").strip()
                        self._send_json(502, {"ok": False, "error": err})
                except subprocess.TimeoutExpired:
                    state.wake_device_monitor()
                    self._send_json(504, {"ok": False, "error": "irecovery reboot timed out"})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/stop":
                ok = state.stop_command()
                self._send_json(200, {"ok": ok})
                return

            if path == "/api/askpass_submit":
                if data.get("cancelled"):
                    state.resolve_askpass(None)
                else:
                    state.resolve_askpass(str(data.get("password") or ""))
                self._send_json(200, {"ok": True})
                return

            if path == "/api/pick_file":
                ext = str(data.get("ext") or "ipa").strip().lstrip(".").lower()
                if ext not in {"ipa", "bin", "image", "ipsw", "log", "txt"}:
                    self._send_json(400, {"ok": False, "error": "Unsupported file extension"})
                    return
                picked = ""
                if sys.platform == "darwin":
                    try:
                        if ext == "image":
                            script = 'POSIX path of (choose file of type {"public.png", "public.jpeg", "public.gif", "org.webmproject.webp"} with prompt "Select image")'
                            osa_cmd = ["osascript", "-e", script]
                        else:
                            script = (
                                "on run argv\n"
                                "set e to item 1 of argv\n"
                                'POSIX path of (choose file of type {e} with prompt ("Select ." & e & " file"))\n'
                                "end run"
                            )
                            osa_cmd = ["osascript", "-e", script, ext]
                        r = subprocess.run(
                            osa_cmd,
                            capture_output=True,
                            text=True,
                            timeout=60,
                        )
                        if r.returncode == 0:
                            picked = r.stdout.strip()
                    except Exception:
                        pass
                else:
                    if shutil.which("zenity"):
                        try:
                            filt = "--file-filter=Images | *.png *.jpg *.jpeg *.webp *.gif" if ext == "image" else f"--file-filter=*.{ext}"
                            r = subprocess.run(
                                ["zenity", "--file-selection", filt],
                                capture_output=True,
                                text=True,
                                timeout=60,
                            )
                            if r.returncode == 0:
                                picked = r.stdout.strip()
                        except Exception:
                            pass
                if picked:
                    try:
                        with state.lock:
                            state.allowed_picked_paths.add(str(Path(picked).expanduser().resolve()))
                    except OSError:
                        pass
                out = {"ok": True, "path": picked}
                if picked and ext == "image":
                    import base64
                    pp = Path(picked)
                    if pp.is_file() and pp.stat().st_size <= MAX_CRASH_UPLOAD_BYTES:
                        pext = pp.suffix.lower()
                        raw_p = pp.read_bytes()
                        if pext in IMAGE_ATTACH_EXTS and _validate_image_magic(pext, raw_p):
                            out["name"] = pp.name
                            out["size"] = len(raw_p)
                            out["data_url"] = f"data:{IMAGE_ATTACH_EXTS[pext]};base64,{base64.b64encode(raw_p).decode('ascii')}"
                self._send_json(200, out)
                return

            if path == "/api/open_folder":
                target = str(state.root_dir)
                if sys.platform == "darwin":
                    subprocess.Popen(["open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                elif shutil.which("xdg-open"):
                    subprocess.Popen(["xdg-open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self._send_json(200, {"ok": True})
                return

            if path == "/api/forum_claim_link":
                cid = derive_client_id()
                open_browser = bool(data.get("open_browser", True))
                code, resp_obj = request_forum_claim_link(cid, open_browser=open_browser)
                self._send_json(code, resp_obj)
                return

            if path == "/api/forum_status":
                cid = derive_client_id()
                code, resp_obj = fetch_forum_portal_state(cid)
                self._send_json(code, resp_obj)
                return

            if path == "/api/forum_create_account":
                cid = derive_client_id()
                code, resp_obj = create_forum_account(
                    cid,
                    str(data.get("username") or ""),
                    str(data.get("password1") or ""),
                    str(data.get("password2") or ""),
                )
                self._send_json(code, resp_obj)
                return

            if path == "/api/forum_topic_create":
                cid = derive_client_id()
                code, resp_obj = create_forum_topic(cid, data, state.root_dir, state.crash_cache_dir)
                self._send_json(code, resp_obj)
                return

            if path == "/api/open_site":
                ok = _open_external_url(YIGITZRA1N_SITE_URL)
                self._send_json(200 if ok else 500, {"ok": ok, "url": YIGITZRA1N_SITE_URL})
                return

            if path == "/api/open_guide":
                ok = _open_external_url(YIGITZRA1N_GUIDE_URL)
                self._send_json(200 if ok else 500, {"ok": ok, "url": YIGITZRA1N_GUIDE_URL})
                return

            if path == "/api/open_forum_home":
                target_url = str(data.get("url") or "").strip() or YIGITZRA1N_FORUM_HOME_URL
                ok = _open_external_url(target_url)
                self._send_json(200 if ok else 400, {"ok": ok, "url": target_url})
                return

            if path == "/api/notify":
                title = re.sub(r"[\x00-\x1f\x7f]+", " ", str(data.get("title") or "yigitzra1n")).strip()[:80] or "yigitzra1n"
                subtitle = re.sub(r"[\x00-\x1f\x7f]+", " ", str(data.get("subtitle") or "")).strip()[:100]
                body_txt = re.sub(r"[\x00-\x1f\x7f]+", " ", str(data.get("body") or "")).strip()[:240]
                if not body_txt:
                    self._send_json(400, {"ok": False, "error": "Empty notification body"})
                    return
                try:
                    if sys.platform == "darwin":
                        script = (
                            "on run argv\n"
                            "display notification (item 1 of argv) with title (item 2 of argv) subtitle (item 3 of argv)\n"
                            "end run"
                        )
                        subprocess.Popen(
                            ["osascript", "-e", script, body_txt, title, subtitle],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                        )
                    elif shutil.which("notify-send"):
                        hdr = f"{title} — {subtitle}" if subtitle else title
                        subprocess.Popen(
                            ["notify-send", "--app-name=yigitzra1n", hdr, body_txt],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                        )
                    self._send_json(200, {"ok": True})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/send_log":
                cid = derive_client_id()
                if not cid:
                    self._send_json(400, {"ok": False, "error": "Could not derive client_id"})
                    return
                raw_log = str(data.get("text") or "").replace("\x00", "")
                if not raw_log.strip():
                    self._send_json(400, {"ok": False, "error": "Console log is empty"})
                    return
                sanitized = re.sub(r"(/Users/|/home/)[^/\s]+", r"\1<user>", raw_log)
                raw_bytes = sanitized.encode("utf-8", errors="replace")
                max_log_bytes = 512 * 1024
                if len(raw_bytes) > max_log_bytes:
                    raw_bytes = b"... (earlier log truncated) ...\n" + raw_bytes[-max_log_bytes:]
                line_count = sanitized.count("\n") + 1
                note = str(data.get("message") or "").strip()[:1500]
                if not note:
                    note = f"yigitzra1n console log ({line_count} lines)"
                sname = str(data.get("sender_name") or "").strip()[:40]
                if sname:
                    save_sender_name(sname)
                else:
                    sname = load_sender_name()
                req_fname = str(data.get("filename") or "").strip()
                if not req_fname:
                    req_fname = f"yigitzra1n-log-{time.strftime('%Y%m%d-%H%M%S')}.log"
                safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(req_fname).name).strip("._") or "yigitzra1n-console.log"
                if Path(safe_name).suffix.lower() not in (".log", ".txt"):
                    safe_name = f"{Path(safe_name).stem}.log"
                headers = {
                    "Content-Type": "text/plain; charset=utf-8",
                    "User-Agent": f"yigitzra1n-gui/{read_version(state.root_dir)}",
                    "X-Client-Id": cid,
                    "X-Filename": urllib.parse.quote(safe_name[:120], safe=""),
                    "X-Host-Arch": os.uname().machine[:24],
                    "X-Host-OS": host_os_label()[:48],
                    "X-Tool-Version": f"gui-{read_version(state.root_dir)}"[:32],
                }
                if sname:
                    headers["X-Sender-Name"] = urllib.parse.quote(sname, safe="")
                if note:
                    headers["X-Message"] = urllib.parse.quote(note, safe="")
                try:
                    req = urllib.request.Request(
                        TELEMETRY_MSG_FILE_URL,
                        data=raw_bytes,
                        headers=headers,
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=25) as resp:
                        body = json.loads(resp.read().decode("utf-8"))
                    self._send_json(201, body)
                except urllib.error.HTTPError as e:
                    detail = ""
                    try:
                        detail = e.read().decode("utf-8", errors="ignore")
                    except Exception:
                        pass
                    self._send_json(e.code, {"ok": False, "error": detail or f"HTTP {e.code}"})
                except Exception as exc:
                    self._send_json(502, {"ok": False, "error": str(exc)})
                return

            if path == "/api/sender_name":
                nm = str(data.get("name") or "").strip()[:40]
                save_sender_name(nm)
                self._send_json(200, {"ok": True, "sender_name": nm})
                return

            if path == "/api/ui_prefs":
                prefs = save_gui_prefs(data if isinstance(data, dict) else {})
                self._send_json(200, {"ok": True, "gui_prefs": prefs})
                return

            if path == "/api/notifications":
                cid = derive_client_id()
                if not cid:
                    self._send_json(400, {"ok": False, "error": "Could not derive client_id"})
                    return
                req_obj = {
                    "client_id": cid,
                    "board": str(data.get("board") or "").strip()[:32],
                    "product_type": str(data.get("product_type") or "").strip()[:32],
                    "ios_version": str(data.get("ios_version") or "").strip()[:32],
                    "platform": "desktop",
                    "tool_version": f"gui-{read_version(state.root_dir)}",
                }
                try:
                    req = urllib.request.Request(
                        TELEMETRY_NOTIFS_URL,
                        data=json.dumps(req_obj).encode("utf-8"),
                        headers={
                            "Content-Type": "application/json",
                            "User-Agent": f"yigitzra1n-gui/{read_version(state.root_dir)}",
                        },
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=10) as resp:
                        body = json.loads(resp.read().decode("utf-8"))
                    self._send_json(200, body)
                except urllib.error.HTTPError as e:
                    self._send_json(e.code, {"ok": False, "error": f"HTTP {e.code}"})
                except Exception as exc:
                    self._send_json(502, {"ok": False, "error": str(exc)})
                return

            if path == "/api/messages":
                cid = derive_client_id()
                if not cid:
                    self._send_json(400, {"ok": False, "error": "Could not derive client_id"})
                    return
                req_obj = {"client_id": cid, "limit": 80}
                if data.get("peek"):
                    req_obj["peek"] = True
                try:
                    req = urllib.request.Request(
                        TELEMETRY_MSGS_URL,
                        data=json.dumps(req_obj).encode("utf-8"),
                        headers={
                            "Content-Type": "application/json",
                            "User-Agent": f"yigitzra1n-gui/{read_version(state.root_dir)}",
                        },
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=10) as resp:
                        body = json.loads(resp.read().decode("utf-8"))
                    dname = (body.get("display_name") or "").strip()
                    saved = load_sender_name()
                    if not saved and dname:
                        save_sender_name(dname)
                        saved = dname
                    body["client_id"] = cid
                    body["sender_name"] = saved
                    self._send_json(200, body)
                except urllib.error.HTTPError as e:
                    self._send_json(e.code, {"ok": False, "error": f"HTTP {e.code}"})
                except Exception as exc:
                    self._send_json(502, {"ok": False, "error": str(exc)})
                return

            if path == "/api/message":
                cid = derive_client_id()
                if not cid:
                    self._send_json(400, {"ok": False, "error": "Could not derive client_id"})
                    return
                txt = str(data.get("message") or "").strip()
                if len(txt) < 2:
                    self._send_json(400, {"ok": False, "error": "Message must be at least 2 characters"})
                    return
                sname = str(data.get("sender_name") or "").strip()[:40]
                if sname:
                    save_sender_name(sname)
                else:
                    sname = load_sender_name()
                payload = {
                    "client_id": cid,
                    "message": txt[:1500],
                    "context": "gui",
                    "host_arch": os.uname().machine[:24],
                    "host_os": host_os_label()[:48],
                    "tool_version": f"gui-{read_version(state.root_dir)}"[:32],
                }
                if sname:
                    payload["sender_name"] = sname
                try:
                    req = urllib.request.Request(
                        TELEMETRY_MSG_URL,
                        data=json.dumps(payload).encode("utf-8"),
                        headers={
                            "Content-Type": "application/json",
                            "User-Agent": f"yigitzra1n-gui/{read_version(state.root_dir)}",
                        },
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=12) as resp:
                        body = json.loads(resp.read().decode("utf-8"))
                    self._send_json(201, body)
                except urllib.error.HTTPError as e:
                    detail = ""
                    try:
                        detail = e.read().decode("utf-8", errors="ignore")
                    except Exception:
                        pass
                    self._send_json(e.code, {"ok": False, "error": detail or f"HTTP {e.code}"})
                except Exception as exc:
                    self._send_json(502, {"ok": False, "error": str(exc)})
                return

            if path == "/api/send_image":
                import base64
                cid = derive_client_id()
                if not cid:
                    self._send_json(400, {"ok": False, "error": "Could not derive client_id"})
                    return
                note = str(data.get("message") or "").strip()[:1500]
                sname = str(data.get("sender_name") or "").strip()[:40]
                if sname:
                    save_sender_name(sname)
                else:
                    sname = load_sender_name()
                raw_bytes = b""
                fname = str(data.get("filename") or "").strip()
                data_url = str(data.get("data_url") or "")
                img_path = str(data.get("path") or "").strip()
                if img_path:
                    p = Path(img_path).expanduser().resolve()
                    with state.lock:
                        allowed_img = str(p) in state.allowed_picked_paths
                    if not allowed_img:
                        self._send_json(403, {"ok": False, "error": "Image path must be selected via file picker"})
                        return
                    if not p.is_file():
                        self._send_json(400, {"ok": False, "error": "Image file not found"})
                        return
                    if p.stat().st_size > MAX_CRASH_UPLOAD_BYTES:
                        self._send_json(400, {"ok": False, "error": "Image exceeds 5 MB limit"})
                        return
                    raw_bytes = p.read_bytes()
                    fname = p.name
                elif data_url:
                    if ";base64," not in data_url:
                        self._send_json(400, {"ok": False, "error": "Invalid image data"})
                        return
                    hdr_part, b64_part = data_url.split(";base64,", 1)
                    mime = hdr_part.replace("data:", "").strip().lower()
                    ext_map = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif"}
                    default_ext = ext_map.get(mime, "")
                    if not default_ext:
                        self._send_json(400, {"ok": False, "error": "Unsupported image type (use PNG, JPG, WebP, or GIF)"})
                        return
                    try:
                        raw_bytes = base64.b64decode(b64_part, validate=True)
                    except Exception:
                        self._send_json(400, {"ok": False, "error": "Invalid base64 image payload"})
                        return
                    if not fname:
                        fname = f"screenshot{default_ext}"
                    elif Path(fname).suffix.lower() not in IMAGE_ATTACH_EXTS:
                        fname = f"{Path(fname).stem}{default_ext}"
                else:
                    self._send_json(400, {"ok": False, "error": "No image supplied"})
                    return
                if not raw_bytes or len(raw_bytes) > MAX_CRASH_UPLOAD_BYTES:
                    self._send_json(400, {"ok": False, "error": "Image must be between 1 byte and 5 MB"})
                    return
                safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(fname).name).strip("._") or "image.png"
                ext = Path(safe_name).suffix.lower()
                if ext not in IMAGE_ATTACH_EXTS or not _validate_image_magic(ext, raw_bytes):
                    self._send_json(400, {"ok": False, "error": "File is not a valid PNG, JPG, WebP, or GIF image"})
                    return
                headers = {
                    "Content-Type": IMAGE_ATTACH_EXTS[ext],
                    "User-Agent": f"yigitzra1n-gui/{read_version(state.root_dir)}",
                    "X-Client-Id": cid,
                    "X-Filename": urllib.parse.quote(safe_name[:120], safe=""),
                    "X-Host-Arch": os.uname().machine[:24],
                    "X-Host-OS": host_os_label()[:48],
                    "X-Tool-Version": f"gui-{read_version(state.root_dir)}"[:32],
                }
                if sname:
                    headers["X-Sender-Name"] = urllib.parse.quote(sname, safe="")
                if note:
                    headers["X-Message"] = urllib.parse.quote(note, safe="")
                try:
                    req = urllib.request.Request(
                        TELEMETRY_MSG_FILE_URL,
                        data=raw_bytes,
                        headers=headers,
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=25) as resp:
                        body = json.loads(resp.read().decode("utf-8"))
                    self._send_json(201, body)
                except urllib.error.HTTPError as e:
                    detail = ""
                    try:
                        detail = e.read().decode("utf-8", errors="ignore")
                    except Exception:
                        pass
                    self._send_json(e.code, {"ok": False, "error": detail or f"HTTP {e.code}"})
                except Exception as exc:
                    self._send_json(502, {"ok": False, "error": str(exc)})
                return

            if path == "/api/send_crash_log":
                cid = derive_client_id()
                if not cid:
                    self._send_json(400, {"ok": False, "error": "Could not derive client_id"})
                    return
                src_kind = str(data.get("source") or "ssh").strip()
                log_path = str(data.get("path") or "").strip()
                note = str(data.get("note") or "").strip()[:300]
                sname = str(data.get("sender_name") or "").strip()[:40]
                if sname:
                    save_sender_name(sname)
                else:
                    sname = load_sender_name()
                try:
                    raw_bytes, fname = read_device_crash_log(src_kind, log_path, state.crash_cache_dir)
                except Exception as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                    return
                headers = {
                    "Content-Type": "application/octet-stream",
                    "User-Agent": f"yigitzra1n-gui/{read_version(state.root_dir)}",
                    "X-Client-Id": cid,
                    "X-Filename": urllib.parse.quote(fname, safe=""),
                    "X-Host-Arch": os.uname().machine[:24],
                    "X-Host-OS": host_os_label()[:48],
                    "X-Tool-Version": f"gui-{read_version(state.root_dir)}"[:32],
                }
                if sname:
                    headers["X-Sender-Name"] = urllib.parse.quote(sname, safe="")
                if note:
                    headers["X-Message"] = urllib.parse.quote(note, safe="")
                try:
                    req = urllib.request.Request(
                        TELEMETRY_MSG_FILE_URL,
                        data=raw_bytes,
                        headers=headers,
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=25) as resp:
                        body = json.loads(resp.read().decode("utf-8"))
                    self._send_json(201, body)
                except urllib.error.HTTPError as e:
                    detail = ""
                    try:
                        detail = e.read().decode("utf-8", errors="ignore")
                    except Exception:
                        pass
                    self._send_json(e.code, {"ok": False, "error": detail or f"HTTP {e.code}"})
                except Exception as exc:
                    self._send_json(502, {"ok": False, "error": str(exc)})
                return

            self._send_json(404, {"error": "not_found"})

    return GuiHandler

def track_gui_first_run(root_dir: Path) -> None:
    if os.environ.get("YIGITZRA1N_NO_TELEMETRY") == "1":
        return
    ver = read_version(root_dir)
    flag_file = root_dir / ".yigitzra1n_gui_init"
    try:
        if flag_file.is_file() and flag_file.read_text(encoding="utf-8", errors="ignore").strip() == ver:
            return
    except Exception:
        pass
    cid = derive_client_id()
    payload = {
        "client_id": cid,
        "event": "first_run",
        "command": "gui",
        "step": "GUI_OPEN",
        "source_file": "gui_bridge.py",
        "line": 0,
        "exit_code": 0,
        "reason": "started",
        "error_msg": "",
        "host_arch": os.uname().machine[:24],
        "host_os": host_os_label()[:48],
        "tool_version": f"gui-{ver}"[:32],
    }
    try:
        req = urllib.request.Request(
            TELEMETRY_EVENT_URL,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "User-Agent": f"yigitzra1n-gui/{ver}",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=3) as resp:
            if 200 <= resp.status < 300:
                try:
                    flag_file.write_text(ver + "\n", encoding="utf-8")
                except Exception:
                    pass
    except Exception:
        pass


def run_startup_auto_update(state: BridgeState) -> None:
    if (state.root_dir / ".no_auto_update").exists() or os.environ.get("YIGITZRA1N_NO_UPDATE") == "1":
        return
    updater = state.root_dir / "scripts/self_update.py"
    if not updater.is_file():
        return
    try:
        r = subprocess.run(
            [sys.executable, str(updater), "--root", str(state.root_dir), "--mode", "auto"],
            capture_output=True,
            text=True,
            timeout=45,
        )
        if r.returncode == 10:
            ver = read_version(state.root_dir)
            threading.Thread(target=track_gui_first_run, args=(state.root_dir,), daemon=True).start()
            state.broadcast("log", {"line": f"[+] Auto-updated yigitzra1n to v{ver} from GitHub."})
            state.broadcast("updated", {"version": ver})
    except Exception:
        pass


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--port", type=int, default=0)
    args = ap.parse_args()

    try:
        os.setpgrp()
    except OSError:
        pass
    root_dir = Path(args.root).resolve()
    ui_dir = root_dir / "gui/ui"
    token = secrets.token_urlsafe(24)

    threading.Thread(target=track_gui_first_run, args=(root_dir,), daemon=True).start()

    state = BridgeState(root_dir, token, args.port, defer_shim=True)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(state, ui_dir))
    bound_port = server.server_address[1]
    state.port = bound_port
    state._setup_sudo_shim()
    threading.Thread(target=run_startup_auto_update, args=(state,), daemon=True).start()
    server.daemon_threads = True

    def _on_term(_signum, _frame):
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _on_term)
    signal.signal(signal.SIGINT, _on_term)

    print(f"READY {bound_port} {token}", flush=True)
    try:
        server.serve_forever(poll_interval=0.25)
    finally:
        state.cleanup()
        server.server_close()

if __name__ == "__main__":
    main()

#!/usr/bin/env python3
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from inject_dylib import inject_dylib
from patch_thermal_plist import patch_thermal_bytes
from usb_ssh import open_usb_ssh

def derive_mac_client_id() -> str:
    if os.uname().sysname == "Darwin":
        try:
            out = subprocess.check_output(
                ["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=2.0,
            )
            m = re.search(r'"IOPlatformSerialNumber"\s*=\s*"([^"]+)"', out) or re.search(
                r'"IOPlatformUUID"\s*=\s*"([^"]+)"', out
            )
            raw_id = m.group(1).strip() if m else ""
        except Exception:
            raw_id = ""
    else:
        raw_id = ""
        for p in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
            try:
                val = Path(p).read_text(encoding="utf-8", errors="ignore").strip()
                if val:
                    raw_id = val
                    break
            except Exception:
                pass
    if not raw_id:
        return ""
    return hashlib.pbkdf2_hmac(
        "sha256",
        raw_id.encode("utf-8"),
        b"yigitzra1n:one-way-anon-client:v1",
        200_000,
    ).hex()[:16]

def fetch_latest_release_app(app_dir: Path, stamp_file: Path) -> bool:
    req = urllib.request.Request(
        "https://api.github.com/repos/yigitocak0-sys/yigitzra1n/releases?per_page=10",
        headers={"User-Agent": "yigitzra1n-installer", "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        rels = json.loads(resp.read().decode("utf-8"))
    dl_url = ""
    remote_stamp = ""
    remote_tag = ""
    for rel in rels:
        for a in rel.get("assets", []):
            if a.get("name") == "yigitzra1n-app.zip":
                dl_url = a.get("browser_download_url", "")
                remote_tag = rel.get("tag_name", "")
                remote_stamp = f"{remote_tag}|{a.get('id', 0)}|{a.get('updated_at', '')}|{a.get('size', 0)}"
                break
        if dl_url:
            break
    if not dl_url:
        return False
    local_stamp = stamp_file.read_text(encoding="utf-8").strip() if stamp_file.is_file() else ""
    if (app_dir / "yigitzra1n").is_file() and local_stamp == remote_stamp:
        print(f"[=] Local prebuilt yigitzra1n.app is already up to date ({remote_tag}).")
        return True
    print(f"[*] Downloading prebuilt yigitzra1n-app.zip ({remote_tag}) from GitHub Releases...")
    with tempfile.TemporaryDirectory() as td:
        zp = Path(td) / "yigitzra1n-app.zip"
        with urllib.request.urlopen(
            urllib.request.Request(dl_url, headers={"User-Agent": "yigitzra1n-installer"}),
            timeout=30,
        ) as resp:
            zp.write_bytes(resp.read())
        with zipfile.ZipFile(zp, "r") as zf:
            zf.extractall(td)
        src = Path(td) / "yigitzra1n.app"
        if not (src / "yigitzra1n").is_file():
            raise RuntimeError("Downloaded yigitzra1n-app.zip is invalid.")
        if app_dir.exists():
            shutil.rmtree(app_dir)
        shutil.copytree(src, app_dir)
    stamp_file.parent.mkdir(parents=True, exist_ok=True)
    stamp_file.write_text(remote_stamp + "\n", encoding="utf-8")
    print(f"[+] Updated local yigitzra1n.app ({remote_tag})")
    return True

def needs_rebuild(binary: Path, sources: list[Path]) -> bool:
    if not binary.is_file():
        return True
    bt = binary.stat().st_mtime
    return any(s.is_file() and s.stat().st_mtime > bt for s in sources)

def ensure_local_artifacts(root: Path) -> tuple[Path, Path, Path]:
    app_dir = root / "build/yigitzra1n.app"
    stamp_file = root / "build/.yigitzra1n_app_release_stamp"
    sb_dylib = root / "build/bin/libyigitzra1n_sb.dylib"
    launcher = root / "build/bin/ios16_sshd_launcher"

    print("[*] Checking & building yigitzra1n.app, libyigitzra1n_sb.dylib & ios16_sshd_launcher...")
    r = subprocess.run(
        [sys.executable, str(root / "scripts/build_yigitzra1n_app.py"), "--root", str(root)],
        capture_output=True,
        text=True,
    )
    if r.returncode != 0:
        try:
            fetched = fetch_latest_release_app(app_dir, stamp_file)
        except Exception as exc:
            if (app_dir / "yigitzra1n").is_file():
                print(f"[!] Could not check GitHub Releases ({exc}); reusing cached yigitzra1n.app.")
                fetched = True
            else:
                raise
        if not fetched and not (app_dir / "yigitzra1n").is_file():
            raise RuntimeError("Could not build yigitzra1n.app and no prebuilt release asset was found.")
        if needs_rebuild(sb_dylib, [root / "src/libyigitzra1n_sb.m"]) or needs_rebuild(
            launcher, [root / "src/ios16_sshd_launcher.c"]
        ):
            subprocess.run(["bash", str(root / "scripts/build_all.sh")], check=True)

    return app_dir, sb_dylib, launcher

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root-dir", default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--skip-thermal", action="store_true")
    ap.add_argument("--disable-thermal", action="store_true")
    args = ap.parse_args()

    root = Path(args.root_dir).resolve()
    app_dir, sb_dylib, launcher = ensure_local_artifacts(root)
    mac_cid = derive_mac_client_id()

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        tf.add(app_dir, arcname="yigitzra1n.app")
    app_tar = buf.getvalue()
    dylib_bytes = sb_dylib.read_bytes()
    launcher_bytes = launcher.read_bytes()

    print("[*] Connecting to iOS 16 device over USB SSH...")
    with open_usb_ssh(host=args.host, explicit_port=args.port, wait_tries=25) as (host, port, _pw, opts):
        def sh(cmd: str, stdin_data: bytes | None = None) -> tuple[int, str, str]:
            wrapped = 'export PATH="/var/jb/usr/bin:/var/jb/bin:/usr/sbin:/usr/bin:/bin:/sbin:$PATH"; ' + cmd
            r = subprocess.run(["ssh", *opts, f"root@{host}", wrapped], input=stdin_data, capture_output=True)
            return r.returncode, r.stdout.decode("utf-8", errors="replace"), r.stderr.decode("utf-8", errors="replace")

        sh("mount -uw / 2>/dev/null || true; mkdir -p /usr/lib /usr/local/libexec /usr/local/share/yigitzra1n /usr/local/share/backups")

        print("[1/5] Installing ios16_sshd_launcher (gmr daemon v7)...")
        sh("cat > /usr/local/libexec/ios16_sshd_launcher.new", stdin_data=launcher_bytes)
        sh(
            "chmod 755 /usr/local/libexec/ios16_sshd_launcher.new && "
            "chown 0:0 /usr/local/libexec/ios16_sshd_launcher.new && "
            "mv /usr/local/libexec/ios16_sshd_launcher.new /usr/local/libexec/ios16_sshd_launcher && "
            "/usr/local/libexec/ios16_sshd_launcher --gmr-daemon"
        )

        print("[2/5] Installing libyigitzra1n_sb.dylib & weak-injecting SpringBoard...")
        sh("cat > /usr/lib/libyigitzra1n_sb.dylib.new", stdin_data=dylib_bytes)
        sh(
            "chmod 755 /usr/lib/libyigitzra1n_sb.dylib.new && "
            "chown 0:0 /usr/lib/libyigitzra1n_sb.dylib.new && "
            "mv /usr/lib/libyigitzra1n_sb.dylib.new /usr/lib/libyigitzra1n_sb.dylib"
        )

        rc_chk, chk_out, _ = sh(
            "grep -ao 'libyigitzra1n_sb.dylib' /System/Library/CoreServices/SpringBoard.app/SpringBoard 2>/dev/null | head -n 1"
        )
        if "libyigitzra1n_sb.dylib" not in chk_out:
            sh("[ -f /usr/local/share/backups/SpringBoard.orig ] || cp -p /System/Library/CoreServices/SpringBoard.app/SpringBoard /usr/local/share/backups/SpringBoard.orig")
            rc_b64, sb_b64, sb_err = sh("base64 < /System/Library/CoreServices/SpringBoard.app/SpringBoard | tr -d '\\n'")
            sb_raw = base64.b64decode(sb_b64.strip()) if (rc_b64 == 0 and sb_b64.strip()) else b""
            if len(sb_raw) < 4096:
                r_cat = subprocess.run(
                    ["ssh", *opts, f"root@{host}", "cat /System/Library/CoreServices/SpringBoard.app/SpringBoard"],
                    capture_output=True,
                )
                if r_cat.returncode == 0 and len(r_cat.stdout) >= 4096:
                    sb_raw = r_cat.stdout
            if len(sb_raw) < 4096 or sb_raw[:4] not in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca"):
                raise RuntimeError(
                    f"Failed to read SpringBoard binary over SSH (got {len(sb_raw)} bytes; base64 rc={rc_b64}, err={sb_err.strip()!r})."
                )
            with tempfile.TemporaryDirectory() as td:
                sb_in = Path(td) / "SpringBoard"
                sb_out = Path(td) / "SpringBoard.patched"
                sb_ent = Path(td) / "sb.ent.plist"
                sb_in.write_bytes(sb_raw)
                inject_dylib(str(sb_in), "/usr/lib/libyigitzra1n_sb.dylib", str(sb_out), weak=True)
                if os.uname().sysname == "Darwin":
                    ent_bytes = b""
                    for ecmd in (
                        ["codesign", "-d", "--entitlements", "-", "--xml", str(sb_in)],
                        ["codesign", "-d", "--entitlements", ":-", str(sb_in)],
                    ):
                        ent_r = subprocess.run(ecmd, capture_output=True)
                        if ent_r.returncode == 0 and ent_r.stdout:
                            out = ent_r.stdout
                            if out.startswith(b"\xfa\xde\x71\x71") and len(out) > 8:
                                out = out[8:]
                            xi = out.find(b"<?xml")
                            if xi >= 0:
                                out = out[xi:]
                            out = out.strip(b"\x00 \t\r\n")
                            if b"<plist" in out:
                                ent_bytes = out
                                break
                    cs_cmd = ["codesign", "-f", "-s", "-", "-i", "com.apple.springboard"]
                    if ent_bytes:
                        sb_ent.write_bytes(ent_bytes)
                        cs_cmd += ["--entitlements", str(sb_ent)]
                    cs_cmd.append(str(sb_out))
                    subprocess.run(cs_cmd, check=True)
                else:
                    arch_dir = root / f"tools/host_bin/linux-{os.uname().machine}"
                    ldid_bin = next(
                        (str(c) for c in (arch_dir / "ldid", root / "tools/host_bin/linux-x86_64/ldid") if c.is_file()),
                        shutil.which("ldid") or "ldid",
                    )
                    ent_r = subprocess.run([ldid_bin, "-e", str(sb_in)], capture_output=True)
                    cs_cmd = [ldid_bin, "-Cadhoc", "-Icom.apple.springboard"]
                    if ent_r.returncode == 0 and b"<plist" in ent_r.stdout:
                        sb_ent.write_bytes(ent_r.stdout)
                        cs_cmd.append(f"-S{sb_ent}")
                    else:
                        cs_cmd.append("-S")
                    cs_cmd.extend(["-Hsha256", str(sb_out)])
                    subprocess.run(cs_cmd, check=True)
                patched_sb = sb_out.read_bytes()
            sh("cat > /System/Library/CoreServices/SpringBoard.app/SpringBoard.new", stdin_data=patched_sb)
            sh(
                "chmod 755 /System/Library/CoreServices/SpringBoard.app/SpringBoard.new && "
                "chown 0:0 /System/Library/CoreServices/SpringBoard.app/SpringBoard.new && "
                "mv /System/Library/CoreServices/SpringBoard.app/SpringBoard.new /System/Library/CoreServices/SpringBoard.app/SpringBoard"
            )
            print("  [+] Weak-injected SpringBoard (backup at /usr/local/share/backups/SpringBoard.orig)")
        else:
            print("  [=] SpringBoard already references /usr/lib/libyigitzra1n_sb.dylib")

        print("[3/5] Installing /Applications/yigitzra1n.app & refreshing icon cache...")
        sh(
            "rm -rf /Applications/yigitzra1n.app.new && mkdir -p /Applications/yigitzra1n.app.new && "
            "tar -xzf - -C /Applications/yigitzra1n.app.new && "
            "rm -rf /Applications/yigitzra1n.app && "
            "mv /Applications/yigitzra1n.app.new/yigitzra1n.app /Applications/yigitzra1n.app && "
            "rm -rf /Applications/yigitzra1n.app.new && "
            "chown -R 0:0 /Applications/yigitzra1n.app && "
            "chmod 755 /Applications/yigitzra1n.app /Applications/yigitzra1n.app/yigitzra1n /Applications/yigitzra1n.app/yigitzra1n-helper && "
            "if [ -x /var/jb/usr/bin/uicache ]; then /var/jb/usr/bin/uicache -p /Applications/yigitzra1n.app >/dev/null 2>&1 || true; "
            "elif [ -x /cores/binpack/usr/bin/uicache ]; then /cores/binpack/usr/bin/uicache -p /Applications/yigitzra1n.app >/dev/null 2>&1 || true; fi",
            stdin_data=app_tar,
        )

        print("[4/5] Syncing Mac anonymous message ID & ThermalMonitor profile...")
        if mac_cid:
            sh(
                f"mkdir -p /usr/local/share/yigitzra1n && "
                f"printf '%s\\n' '{mac_cid}' > /usr/local/share/yigitzra1n/client_id && "
                "chmod 644 /usr/local/share/yigitzra1n/client_id && "
                "chown 0:0 /usr/local/share/yigitzra1n/client_id && "
                "rm -f /var/mobile/Library/Preferences/.yigitzra1n_client_id"
            )
            print(f"  [+] Synced anonymous ID: {mac_cid}")
            host_tok = ""
            homes = []
            su = os.environ.get("SUDO_USER", "").strip()
            if su:
                homes.append(Path(os.path.expanduser(f"~{su}")))
            homes.append(Path.home())
            for h in homes:
                tf = h / ".config" / "yigitzra1n" / "forum_device_tokens.json"
                if tf.is_file():
                    try:
                        cand = str(json.loads(tf.read_text(encoding="utf-8")).get(mac_cid, "")).strip().lower()
                        if re.fullmatch(r"[0-9a-f]{64}", cand):
                            host_tok = cand
                            break
                    except Exception:
                        pass
            if host_tok:
                tok_payload = json.dumps({mac_cid: host_tok}, sort_keys=True).encode("utf-8")
                sh(
                    "mkdir -p /usr/local/share/yigitzra1n && "
                    "cat > /usr/local/share/yigitzra1n/forum_tokens.json.tmp && "
                    "mv /usr/local/share/yigitzra1n/forum_tokens.json.tmp /usr/local/share/yigitzra1n/forum_tokens.json && "
                    "chown 0:0 /usr/local/share/yigitzra1n/forum_tokens.json && "
                    "chmod 600 /usr/local/share/yigitzra1n/forum_tokens.json",
                    stdin_data=tok_payload,
                )
                print("  [+] Synced persistent forum device token to helper store")

        _, is_ios18_out, _ = sh("uname -r 2>/dev/null || true")
        is_ios18 = is_ios18_out.strip().startswith(("24.", "25."))
        if args.disable_thermal and not args.skip_thermal and not is_ios18:
            for board in ("N71mAP", "N71AP"):
                p = f"/System/Library/ThermalMonitor/{board}-Info.plist"
                bak = f"/usr/local/share/backups/{board}-Info.plist.orig"
                rc_ex, _, _ = sh(f'[ -f "{p}" ]')
                if rc_ex != 0:
                    continue
                sh(f'[ -f "{bak}" ] || cp -p "{p}" "{bak}"')
                _, b64, _ = sh(f'base64 < "{bak}" | tr -d "\\n"')
                if not b64.strip():
                    continue
                patched = patch_thermal_bytes(base64.b64decode(b64.strip()))
                sh(f'cat > "{p}.new"', stdin_data=patched)
                sh(f'chmod 644 "{p}.new" && chown 0:0 "{p}.new" && mv "{p}.new" "{p}"')
            sh("killall -9 thermalmonitord 2>/dev/null || true")
            print("  [+] Applied ThermalMonitor throttling relief (backups in /usr/local/share/backups/)")

        print("[5/5] Reloading SpringBoard & verifying helper status...")
        sh("nohup sh -c 'killall -9 cfprefsd SpringBoard 2>/dev/null || true' >/dev/null 2>&1 &")
        time.sleep(5)
        _, st_out, _ = sh("/Applications/yigitzra1n.app/yigitzra1n-helper status")
        try:
            st = json.loads(st_out)
            print(
                f"[+] yigitzra1n.app ready! root={st.get('root_ok')} client_id={st.get('device_client_id')} "
                f"thermal_off={st.get('tweaks', {}).get('disable_thermal_throttling')}"
            )
        except Exception:
            print("[+] yigitzra1n.app installed! (SpringBoard is still restarting.)")

if __name__ == "__main__":
    main()

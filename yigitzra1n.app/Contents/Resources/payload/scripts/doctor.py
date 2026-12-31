#!/usr/bin/env python3

from __future__ import annotations

import argparse
import hashlib
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

def sha256_short(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()[:16]

def which_bin(name: str, extra_dirs: tuple[str, ...] = ("/opt/homebrew/bin", "/usr/local/bin")) -> str:
    found = shutil.which(name)
    if found and os.access(found, os.X_OK):
        return found
    for d in extra_dirs:
        cand = Path(d) / name
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return ""

def run_cmd(cmd: list[str], timeout: float = 3.0) -> tuple[int, str, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"
    except Exception as exc:
        return 127, "", str(exc)

def main() -> int:
    ap = argparse.ArgumentParser(description="yigitzra1n environment & device doctor")
    ap.add_argument("--root", required=True)
    ap.add_argument("--ipsw-dir", required=True)
    ap.add_argument("--caller-pwd", default="")
    args = ap.parse_args()

    root = Path(args.root).resolve()
    ipsw_dir = Path(args.ipsw_dir)
    build_dir = root / "build"
    engine_dir = build_dir / "engine"
    venv_py = root / ".venv/bin/python3"

    ok_cnt = 0
    warn_cnt = 0
    fail_cnt = 0

    def p_ok(msg: str) -> None:
        nonlocal ok_cnt
        ok_cnt += 1
        print(f"  [OK]   {msg}")

    def p_warn(msg: str) -> None:
        nonlocal warn_cnt
        warn_cnt += 1
        print(f"  [WARN] {msg}")

    def p_fail(msg: str) -> None:
        nonlocal fail_cnt
        fail_cnt += 1
        print(f"  [FAIL] {msg}")

    def p_info(msg: str) -> None:
        print(f"  [INFO] {msg}")

    ver_file = root / "VERSION"
    ver_str = ver_file.read_text(encoding="utf-8", errors="ignore").strip() if ver_file.is_file() else "5.4.6"
    print("======================================================================")
    print(f"  yigitzra1n doctor (v{ver_str}) — Host, Toolchain & Device Diagnostics")
    print("======================================================================")

    host_os = platform.system()
    host_arch = platform.machine()
    linux_tool_dir = root / f"tools/host_bin/linux-{host_arch}"
    if not linux_tool_dir.is_dir():
        linux_tool_dir = root / "tools/host_bin/linux-x86_64"
    llvm_bins = sorted([str(p) for p in Path("/usr/lib").glob("llvm-*/bin") if p.is_dir()], reverse=True) if host_os == "Linux" else []
    mac_tool_dir = root / "tools/host_bin/macos-universal"
    extra_tool_dirs = (
        (str(linux_tool_dir), "/usr/local/bin", "/usr/bin", *llvm_bins)
        if host_os == "Linux"
        else (str(mac_tool_dir), "/opt/homebrew/bin", "/usr/local/bin", "/opt/local/bin")
    )

    print("\n[1] Host & Working Directory")
    if host_os == "Darwin":
        _, ver_out, _ = run_cmd(["sw_vers", "-productVersion"])
        macos_ver = ver_out.strip() or platform.mac_ver()[0]
        p_ok(f"macOS {macos_ver} ({host_arch})")
    elif host_os == "Linux":
        pretty = "Linux"
        os_rel = Path("/etc/os-release")
        if os_rel.is_file():
            for ln in os_rel.read_text(errors="ignore").splitlines():
                if ln.startswith("PRETTY_NAME="):
                    pretty = ln.split("=", 1)[1].strip().strip('"')
                    break
        if host_arch == "x86_64":
            p_ok(f"{pretty} ({host_arch})")
        else:
            p_fail(f"Unsupported Linux architecture: {host_arch} (x86_64 required)")
    else:
        p_fail(f"Unsupported OS: {host_os} (macOS or Linux x86_64 required)")

    check_path = args.caller_pwd or str(root)
    if "Mobile Documents" in check_path or "com~apple~CloudDocs" in check_path:
        p_warn(f"Path is inside iCloud Drive ({check_path}); large IPSWs may be offloaded")
    elif build_dir.is_symlink():
        p_ok(f"Workspace path: {root} (build/ -> {build_dir.resolve()})")
    elif host_os == "Darwin" and any(seg in check_path for seg in ("/Desktop", "/Documents")) and "Application Support" not in str(root):
        p_warn(f"Source path ({check_path}) may be synced by iCloud Drive Desktop/Documents")
    else:
        p_ok(f"Install path: {root}")

    if host_os == "Darwin":
        print("\n[2] Xcode CLT & Host Build Tools")
        rc_clt, clt_out, _ = run_cmd(["xcode-select", "-p"])
        if rc_clt == 0 and clt_out.strip():
            p_ok(f"Developer dir: {clt_out.strip()}")
        else:
            p_fail("Xcode Command Line Tools missing (run: xcode-select --install)")

        for tool in ("clang", "codesign", "hdiutil", "asr", "curl", "tar", "unzip", "python3"):
            path = which_bin(tool, extra_tool_dirs)
            if path:
                p_ok(f"{tool}: {path}")
            else:
                p_fail(f"Missing core tool: {tool} (run: xcode-select --install)")

        print("\n[3] Homebrew & USB/SSH Dependencies")
        brew = which_bin("brew", extra_tool_dirs)
        if brew:
            p_ok(f"brew: {brew}")
        else:
            p_warn("Homebrew not installed yet (prepare/install will offer to install it automatically, or visit https://brew.sh)")

        for tool, pkg in (
            ("zstd", "zstd"),
            ("iproxy", "libimobiledevice"),
            ("idevice_id", "libimobiledevice"),
            ("ideviceinfo", "libimobiledevice"),
            ("irecovery", "libirecovery"),
            ("sshpass", "hudochenkov/sshpass/sshpass"),
        ):
            path = which_bin(tool, extra_tool_dirs)
            if path:
                p_ok(f"{tool}: {path}")
            else:
                p_fail(f"Missing {tool} (brew install {pkg})")

        libusb_found = next(
            (p for p in ("/opt/homebrew/lib/libusb-1.0.dylib", "/usr/local/lib/libusb-1.0.dylib") if os.path.isfile(p)),
            "",
        )
        if libusb_found:
            p_ok(f"libusb: {libusb_found}")
        else:
            p_fail("Missing libusb-1.0.dylib (brew install libusb)")
    else:
        print("\n[2] Linux Compiler, Mach-O Cross-Toolchain & APFS/DMG Tools")
        ld_env = os.environ.copy()
        ld_env["LD_LIBRARY_PATH"] = f"{linux_tool_dir}:{ld_env.get('LD_LIBRARY_PATH', '')}".rstrip(":")
        for tool in ("clang", "cc", "ld.lld", "llvm-otool", "ar", "arm64-apple-darwin-ld", "ldid", "apfs-tool", "dmg", "img4", "mkfs.hfsplus", "fsck.hfsplus", "curl", "tar", "unzip", "python3"):
            path = which_bin(tool, extra_tool_dirs)
            if path:
                if tool in ("arm64-apple-darwin-ld", "ldid", "apfs-tool", "dmg", "img4"):
                    try:
                        r_ldd = subprocess.run(["ldd", path], capture_output=True, text=True, timeout=3.0, env=ld_env)
                        missing_so = [ln.split()[0] for ln in r_ldd.stdout.splitlines() if "not found" in ln]
                    except Exception:
                        missing_so = []
                    if missing_so:
                        p_fail(f"{tool}: {path} (missing shared libs: {', '.join(missing_so)})")
                        continue
                p_ok(f"{tool}: {path}")
            else:
                hint = " (install hfsprogs)" if tool in ("mkfs.hfsplus", "fsck.hfsplus") else ""
                p_fail(f"Missing Linux toolchain binary: {tool}{hint}")
        path_7z = which_bin("7z", extra_tool_dirs) or which_bin("7zz", extra_tool_dirs)
        if path_7z:
            p_ok(f"7z: {path_7z}")
        else:
            p_fail("Missing 7z/7zz (install 7zip / p7zip-full / p7zip)")

        for hdr_rel, pkg_hint in (
            ("openssl/sha.h", "libssl-dev / openssl-devel / openssl"),
            ("zlib.h", "zlib1g-dev / zlib-devel / zlib"),
        ):
            hdr_found = next(
                (p for p in (f"/usr/include/{hdr_rel}", f"/usr/local/include/{hdr_rel}", f"/usr/include/x86_64-linux-gnu/{hdr_rel}") if os.path.isfile(p)),
                "",
            )
            if hdr_found:
                p_ok(f"{hdr_rel}: {hdr_found}")
            else:
                p_fail(f"Missing C header {hdr_rel} (install {pkg_hint})")

        rc_venv, _, _ = run_cmd([sys.executable, "-c", "import venv, ensurepip"], timeout=5.0)
        if rc_venv == 0:
            p_ok("python3 venv + ensurepip: available")
        else:
            p_fail("Missing python3-venv / ensurepip (sudo apt install python3-venv)")

        print("\n[3] Linux USB/SSH & iOS SDK Dependencies")
        for tool in ("zstd", "iproxy", "idevice_id", "ideviceinfo", "irecovery", "sshpass"):
            path = which_bin(tool, extra_tool_dirs)
            if path:
                p_ok(f"{tool}: {path}")
            else:
                p_fail(f"Missing {tool} (install libimobiledevice-utils / irecovery / zstd / sshpass)")

        libusb_found = next(
            (p for p in (
                "/usr/lib/x86_64-linux-gnu/libusb-1.0.so.0",
                "/usr/lib/x86_64-linux-gnu/libusb-1.0.so",
                "/lib/x86_64-linux-gnu/libusb-1.0.so.0",
                "/usr/lib/libusb-1.0.so.0",
                "/usr/local/lib/libusb-1.0.so.0",
            ) if os.path.exists(p)),
            "",
        )
        if libusb_found:
            p_ok(f"libusb: {libusb_found}")
        else:
            p_fail("Missing libusb-1.0.so.0 (sudo apt install libusb-1.0-0-dev)")

        rc_sdk, sdk_out, _ = run_cmd([sys.executable, str(root / "scripts/prepare_ios_sdk.py"), str(root)], timeout=10.0)
        if rc_sdk == 0 and sdk_out.strip():
            p_ok(f"iOS SDK: {sdk_out.strip()}")
        else:
            p_warn("Theos iPhoneOS SDK not cached yet (will auto-download on first prepare)")

        udev_rule_path = Path("/etc/udev/rules.d/70-yigitzra1n.rules")
        udev_has_pongo = (
            udev_rule_path.is_file()
            and "yigitzra1n-udev-v5" in udev_rule_path.read_text(encoding="utf-8", errors="ignore")
        )
        if not udev_has_pongo and sys.stdin.isatty() and os.geteuid() != 0:
            p_warn("udev rules: /etc/udev/rules.d/70-yigitzra1n.rules (v5) missing or outdated")
            ans = input("  [?] Install/update udev rules now with sudo? [Y/n]: ").strip().lower()
            if ans in ("", "y", "yes"):
                ub = ', RUN+="/bin/sh -c \'echo -n %k > /sys/bus/usb/drivers/apple-mfi-fastcharge/unbind 2>/dev/null || true\'"'
                mux_env = 'MODE="0666", TAG+="uaccess", ENV{ID_MM_DEVICE_IGNORE}="1", ENV{MTP_NO_PROBE}="1", ENV{ID_GPHOTO2}="0", ENV{GVFS_IGNORE}="1"'
                rule_txt = (
                    "# yigitzra1n-udev-v5\n"
                    f'ACTION!="remove", SUBSYSTEM=="usb", ATTR{{idVendor}}=="05ac", ATTR{{idProduct}}=="1222", {mux_env}{ub}\n'
                    f'ACTION!="remove", SUBSYSTEM=="usb", ATTR{{idVendor}}=="05ac", ATTR{{idProduct}}=="1227", {mux_env}{ub}\n'
                    f'ACTION!="remove", SUBSYSTEM=="usb", ATTR{{idVendor}}=="05ac", ATTR{{idProduct}}=="128[0-3]", {mux_env}{ub}\n'
                    f'ACTION!="remove", SUBSYSTEM=="usb", ATTR{{idVendor}}=="05ac", ATTR{{idProduct}}=="1338", {mux_env}{ub}\n'
                    f'ACTION!="remove", SUBSYSTEM=="usb", ATTR{{idVendor}}=="05ac", ATTR{{idProduct}}=="4141", {mux_env}{ub}\n'
                    f'ACTION!="remove", SUBSYSTEM=="usb", ENV{{DEVTYPE}}=="usb_device", ATTR{{idVendor}}=="05ac", ATTR{{idProduct}}=="12a8", {mux_env}{ub}\n'
                    f'ACTION!="remove", SUBSYSTEM=="usb", ENV{{DEVTYPE}}=="usb_device", ATTR{{idVendor}}=="05ac", ATTR{{idProduct}}=="12ab", {mux_env}{ub}\n'
                )
                subprocess.run(["sudo", "rm", "-f", "/etc/udev/rules.d/99-yigitzra1n.rules", "/etc/udev/rules.d/99-yigitzra1n-pongo.rules"], check=False)
                r1 = subprocess.run(["sudo", "tee", str(udev_rule_path)], input=rule_txt, text=True, stdout=subprocess.DEVNULL)
                if r1.returncode == 0:
                    subprocess.run(["sudo", "tee", "/etc/modprobe.d/yigitzra1n-apple-fastcharge.conf"], input="blacklist apple_mfi_fastcharge\ninstall apple_mfi_fastcharge /bin/true\n", text=True, stdout=subprocess.DEVNULL, check=False)
                    subprocess.run(["sudo", "modprobe", "-r", "apple_mfi_fastcharge"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
                    subprocess.run(["sudo", "udevadm", "control", "--reload-rules"], check=False)
                    subprocess.run(["sudo", "udevadm", "trigger", "--subsystem-match=usb", "--attr-match=idVendor=05ac"], check=False)
                    udev_has_pongo = True
        if udev_has_pongo:
            p_ok("udev rules: 70-yigitzra1n.rules (v5: DFU/Recovery/Download/Pongo + fastcharge unbind + usbmuxd/GVFS guard) configured")
        else:
            p_warn("udev rules: /etc/udev/rules.d/70-yigitzra1n.rules missing or outdated — needed for non-root DFU/PongoOS")

        try:
            osrel = Path("/proc/sys/kernel/osrelease").read_text(encoding="utf-8", errors="ignore").lower()
            if "microsoft" in osrel or "wsl" in osrel:
                p_fail("WSL2 detected — USB DFU re-enumeration cannot run inside WSL2 (use native Linux or macOS)")
        except OSError:
            pass
        rc_v, virt_out, _ = run_cmd(["systemd-detect-virt"], timeout=2.0)
        if rc_v == 0 and virt_out.strip() in ("oracle", "vmware", "qemu", "kvm"):
            p_warn(f"VM detected ({virt_out.strip()}) — add USB passthrough filter for Vendor ID 05ac or use bare-metal Linux")
        rc_fs, fs_out, _ = run_cmd(["stat", "-f", "-c", "%T", str(root)], timeout=2.0)
        if rc_fs == 0 and fs_out.strip().lower() in ("ntfs", "ntfs3", "fuseblk", "vfat", "exfat", "msdos", "cifs"):
            p_fail(f"Workspace {root} is on non-POSIX filesystem ({fs_out.strip()}) — move yigitzra1n to ext4/btrfs/xfs (e.g. ~/yigitzra1n)")
        try:
            asusp = Path("/sys/module/usbcore/parameters/autosuspend").read_text(encoding="utf-8", errors="ignore").strip()
            if asusp.isdigit() and int(asusp) > 0:
                p_warn(f"Linux USB autosuspend={asusp}s (if USB drops during restore, try: echo -1 | sudo tee /sys/module/usbcore/parameters/autosuspend)")
        except OSError:
            pass

        has_mux = os.path.exists("/var/run/usbmuxd")
        if not has_mux and sys.stdin.isatty():
            p_warn("usbmuxd: /var/run/usbmuxd not running (required for USB transfer / install)")
            ans = input("  [?] Start usbmuxd now with sudo? [Y/n]: ").strip().lower()
            if ans in ("", "y", "yes"):
                r_mux = subprocess.run(["sudo", "systemctl", "start", "usbmuxd"])
                if r_mux.returncode != 0:
                    subprocess.Popen(["sudo", "usbmuxd", "-f"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                for _ in range(10):
                    if os.path.exists("/var/run/usbmuxd"):
                        has_mux = True
                        break
                    time.sleep(0.3)
        if has_mux:
            p_ok("usbmuxd: /var/run/usbmuxd active")
        else:
            p_warn("usbmuxd: /var/run/usbmuxd not running (run: sudo systemctl start usbmuxd)")

    print("\n[4] Python Virtual Environment")
    if venv_py.is_file() and os.access(venv_py, os.X_OK):
        rc_mod, mod_out, mod_err = run_cmd(
            [str(venv_py), "-c", "import pyimg4, capstone, remotezip, requests; print('pyimg4,capstone,remotezip,requests')"],
            timeout=15.0,
        )
        if rc_mod == 0:
            p_ok(f".venv modules ready ({mod_out.strip()})")
        else:
            p_fail(f".venv module check failed: {(mod_err or mod_out).strip()}")
    else:
        p_warn(".venv not created yet (created automatically on first prepare/install)")

    print("\n[5] Disk Space, IPSWs, Host Tools & Boot Block")
    try:
        disk_target = build_dir.resolve() if build_dir.exists() else (root if root.exists() else Path.home())
        usage = shutil.disk_usage(disk_target)
        free_gb = usage.free / (1024 ** 3)
        vol_hint = f" on {disk_target}" if build_dir.is_symlink() else ""
        if free_gb >= 35:
            p_ok(f"Free disk space{vol_hint}: {free_gb:.1f} GB")
        elif free_gb >= 5:
            p_warn(f"Free disk space{vol_hint}: {free_gb:.1f} GB (35+ GB recommended for a fresh prepare)")
        else:
            p_fail(f"Critically low disk space{vol_hint}: {free_gb:.1f} GB (< 5 GB)")
    except Exception as exc:
        p_warn(f"Could not check disk space: {exc}")

    ipsw_globs = [
        ("iPhone 6s 15.8.8", "iPhone_4.7_15.8.8_19H422_Restore.ipsw"),
        ("iPhone 6s Plus 15.8.8", "iPhone_5.5_15.8.8_19H422_Restore.ipsw"),
        ("iPad 5 16.7.16", "iPad_64bit_TouchID_ASTC_16.7.16_20H392_Restore.ipsw"),
        ("iPhone 8 16.7.16", "iPhone_4.7_P3_16.7.16_20H392_Restore.ipsw"),
        ("iPhone 8 Plus 16.7.16", "iPhone_5.5_P3_16.7.16_20H392_Restore.ipsw"),
    ]
    for label, exact in ipsw_globs:
        matches = list(ipsw_dir.glob(exact)) if ipsw_dir.is_dir() else []
        if matches and matches[0].is_file():
            sz_gb = matches[0].stat().st_size / (1024 ** 3)
            p_ok(f"IPSW {label}: {matches[0].name} ({sz_gb:.2f} GB)")
        else:
            p_info(f"IPSW {label}: not downloaded yet (fetched during prepare)")

    block_dir = engine_dir / "block"
    blocks = []
    if block_dir.is_dir():
        for pat in ("*pteblock*.bin", "*shcblock*.bin", "*.bin"):
            for m in sorted(block_dir.glob(pat), key=lambda x: x.stat().st_mtime, reverse=True):
                if m not in blocks:
                    blocks.append(m)
    if blocks:
        blk = blocks[0]
        p_ok(f"Boot block: {blk.name} ({blk.stat().st_size} B, sha256:{sha256_short(blk)})")
        if len(blocks) > 1:
            p_info(f"Additional block: {blocks[1].name}")
    else:
        p_info("No saved SHC/PTE boot block yet (captured during install)")

    sep_img4s = sorted((engine_dir / "image4").glob("*-signed-SEP.img4"), key=lambda x: x.stat().st_mtime, reverse=True) if (engine_dir / "image4").is_dir() else []
    if sep_img4s:
        p_ok(f"Signed SEP artifact: {sep_img4s[0].name}")

    host_req = ("Kernel64Patcher", "img4", "iBootpatch2")
    if host_os == "Linux":
        host_dir = linux_tool_dir if linux_tool_dir.is_dir() else build_dir / "host_bin"
    else:
        host_dir = root / "tools/host_bin" if (root / "tools/host_bin").is_dir() else build_dir / "host_bin"
    host_missing = [t for t in host_req if not (host_dir / t).is_file()]
    rel_host = host_dir.relative_to(root)
    if not host_missing:
        p_ok(f"Host patcher tools ready in {rel_host} ({', '.join(host_req)})")
    else:
        p_warn(f"Missing host patcher tools in {rel_host}: {', '.join(host_missing)}")

    kpf_ok = (build_dir / "kernelcache.release.n71.im4p").is_file() or any(build_dir.glob("kernelcache*")) if build_dir.is_dir() else False
    n66_kpf_ok = (build_dir / "n66_ios16/kernelcache.release.n66.im4p").is_file()
    if (build_dir / "hybrid_ipsw/098-68805-067.dmg").is_file() and (build_dir / "ssh_ramdisk_ipsw").is_dir() and (build_dir / "bin/hw_init_probe.bin").is_file():
        p_ok("Patched iPhone 6s (n71_ios16) build artifacts + Hybrid RootFS present (ready for install/boot)")
    if (build_dir / "n66_ios16/hybrid_ipsw/098-68819-067.dmg").is_file() and (build_dir / "n66_ios16/ssh_ramdisk_ipsw").is_dir() and (build_dir / "bin/hw_init_probe.bin").is_file():
        p_ok("Patched iPhone 6s Plus (n66_ios16) build artifacts + Hybrid RootFS present (ready for install/boot)")
    elif n66_kpf_ok:
        p_warn("Partial build/n66_ios16/ artifacts found — run './yigitzra1n.sh --target n66_ios16 prepare' to finish")
    elif not ((build_dir / "hybrid_ipsw/098-68805-067.dmg").is_file() and (build_dir / "ssh_ramdisk_ipsw").is_dir() and (build_dir / "bin/hw_init_probe.bin").is_file()):
        if kpf_ok:
            p_warn("Partial build/ artifacts found — run './yigitzra1n.sh prepare' to finish")
        else:
            p_info("No build/ artifacts yet (run './yigitzra1n.sh prepare')")

    print("\n[6] Connected USB iOS Device")
    irec = which_bin("irecovery")
    idevice_id = which_bin("idevice_id")
    ideviceinfo = which_bin("ideviceinfo")
    iproxy = which_bin("iproxy")
    sshpass = which_bin("sshpass")

    found_any_dev = False
    if irec:
        rc_ir, ir_out, ir_err = run_cmd([irec, "-q"], timeout=2.0)
        txt = ir_out + "\n" + ir_err
        if rc_ir == 0 and "CPID:" in txt:
            found_any_dev = True
            kv = {}
            for line in txt.splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    kv[k.strip().upper()] = v.strip()
            mode = kv.get("MODE", "unknown")
            cpid = kv.get("CPID", "").lower()
            bdid = kv.get("BDID", "").lower()
            pwnd = kv.get("PWND", "none")
            p_info(f"USB Recovery/DFU device: MODE={mode} CPID={cpid} BDID={bdid} PWND={pwnd}")
            if bdid and bdid not in ("0x04", "0x06"):
                p_fail(f"Unsupported board BDID={bdid} (supported A9 targets: iPhone 6s 0x04, iPhone 6s Plus 0x06)")
            elif bdid == "0x06" and cpid == "0x8003":
                p_ok("TSMC A9 (CPID 0x8003 / BDID 0x06 / N66mAP iPhone 6s Plus) — experimental target (n66_ios16)")
            elif bdid == "0x06" and cpid == "0x8000":
                p_ok("Samsung A9 (CPID 0x8000 / BDID 0x06 / N66AP iPhone 6s Plus) — experimental target (n66_ios16)")
            elif cpid == "0x8003":
                p_ok("TSMC A9 (CPID 0x8003 / N71mAP) — supported target")
            elif cpid == "0x8000":
                p_ok("Samsung A9 (CPID 0x8000 / N71AP) — supported target")
            else:
                p_fail(f"Unsupported CPID {cpid}")
            if mode == "Recovery":
                p_info("Device is in Recovery mode (for DFU hold Power+Home, or run 'irecovery -n' to exit)")

    if not found_any_dev and idevice_id and ideviceinfo:
        rc_id, id_out, _ = run_cmd([idevice_id, "-l"], timeout=2.5)
        udids = [u.strip() for u in id_out.splitlines() if u.strip() and not u.startswith(("SSHRD", "ffffffff"))]
        if rc_id == 0 and udids:
            found_any_dev = True
            udid = udids[0]
            def prop(k: str) -> str:
                r, o, _ = run_cmd([ideviceinfo, "-u", udid, "-k", k], timeout=2.5)
                return o.strip() if r == 0 else ""

            ptype = prop("ProductType")
            hw = prop("HardwareModel")
            ios_ver = prop("ProductVersion")
            ios_build = prop("BuildVersion")
            p_info(f"USB Normal device: ProductType={ptype or '?'} HardwareModel={hw or '?'} iOS={ios_ver or '?'} ({ios_build or '?'})")
            if ptype in ("iPhone8,1", "iPhone8,2"):
                if ptype == "iPhone8,2":
                    if hw.lower() == "n66ap":
                        p_ok("Supported iPhone 6s Plus — Samsung A9 (N66AP / CPID 0x8000 / BDID 0x06)")
                    else:
                        p_ok(f"Supported iPhone 6s Plus ({hw or 'N66mAP'})")
                elif hw.lower() == "n71ap":
                    p_ok("Supported iPhone 6s — Samsung A9 (N71AP / CPID 0x8000)")
                else:
                    p_ok(f"Supported iPhone 6s ({hw or 'N71mAP'})")
                if ios_ver == "15.8.8":
                    p_ok("iOS 15.8.8 baseline detected — ready for './yigitzra1n.sh install'")
                elif ios_ver == "16.7.16":
                    p_ok("iOS 16.7.16 installed on device")
                    if iproxy and sshpass:
                        port = 2297
                        ip_args = [iproxy, "-u", udid, f"{port}:22"]
                        ip_proc = subprocess.Popen(ip_args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                        try:
                            time.sleep(0.7)
                            rc_ssh, s_out, _ = run_cmd(
                                [
                                    sshpass, "-p", "alpine", "ssh",
                                    "-o", "StrictHostKeyChecking=no",
                                    "-o", "UserKnownHostsFile=/dev/null",
                                    "-o", "PubkeyAuthentication=no",
                                    "-o", "PreferredAuthentications=password",
                                    "-o", "ConnectTimeout=3",
                                    "-p", str(port), "root@127.0.0.1",
                                    "test -S /var/run/yigitzra1n_gmr.sock && echo SSH_AND_GMR_OK || echo SSH_OK",
                                ],
                                timeout=5.0,
                            )
                            if rc_ssh == 0 and "SSH_AND_GMR_OK" in s_out:
                                p_ok("USB SSH & Sileo root helper daemon reachable")
                            elif rc_ssh == 0 and "SSH_OK" in s_out:
                                p_warn("USB SSH reachable, but Sileo gmr daemon socket missing (check RootFS build via './yigitzra1n.sh prepare')")
                            else:
                                p_warn("iOS 16.7.16 detected, but USB SSH did not respond yet")
                        finally:
                            ip_proc.terminate()
                            try:
                                ip_proc.wait(timeout=1.5)
                            except Exception:
                                ip_proc.kill()
                elif ios_ver:
                    p_warn(f"Device is on iOS {ios_ver} (install requires iOS 15.8.8 baseline)")
            elif ptype:
                p_fail(f"Unsupported device {ptype} (supported A9 models: iPhone 6s / iPhone8,1 and iPhone 6s Plus / iPhone8,2)")

    if not found_any_dev:
        p_info("No USB iOS device detected (plug in your iPhone 6s via USB-A to Lightning for device checks)")
        p_info("Tip: Avoid USB-C to Lightning cables — they often fail DFU exploitation on A9")

    print("\n----------------------------------------------------------------------")
    print(f"  Summary: {ok_cnt} ok, {warn_cnt} warnings, {fail_cnt} failures")
    print("----------------------------------------------------------------------")
    return 1 if fail_cnt > 0 else 0

if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
from __future__ import annotations
import argparse
import hashlib
import json
import os
import platform
import plistlib
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import uuid
import zipfile

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
import a10_host

TARGET_DIR = os.path.dirname(SCRIPT_DIR)
V5_ROOT = os.path.dirname(os.path.dirname(TARGET_DIR))
BUILD_DIR = os.path.join(V5_ROOT, "build", "d111_ios18")
SRC_DYLIBS = os.path.join(TARGET_DIR, "src", "dylibs")
SRC_INST = os.path.join(TARGET_DIR, "src", "installer")
SRC_SPLIT = os.path.join(TARGET_DIR, "src", "apfs_split")
HOST_BIN = os.path.join(V5_ROOT, "tools", "host_bin")

def _run_checked_capture(cmd: list[str], env: dict[str, str] | None = None) -> None:
    r = subprocess.run(cmd, env=env, capture_output=True, text=True)
    if r.returncode != 0:
        raise subprocess.CalledProcessError(r.returncode, cmd, output=r.stdout, stderr=r.stderr)

def find_host_bin(name: str) -> str:
    return a10_host.find_host_bin(name)

def _needs_rebuild(out_path: str, deps: list[str]) -> bool:
    if not (os.path.isfile(out_path) and os.path.getsize(out_path) > 0):
        return True
    mt = os.path.getmtime(out_path)
    return any(os.path.isfile(d) and os.path.getmtime(d) > mt for d in deps)

def compile_a10_components() -> dict[str, str]:
    import concurrent.futures as _cf
    out_dir = os.path.join(BUILD_DIR, "compiled")
    _clear_broken_symlink(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    env = a10_host.tool_env()
    ios_sdk = subprocess.check_output(
        [sys.executable, os.path.join(V5_ROOT, "scripts", "prepare_ios_sdk.py"), V5_ROOT], text=True, env=env
    ).strip()
    print(f"[*] Using yigitzra1n iOS SDK: {ios_sdk}", flush=True)
    cc = a10_host.apple_clang_cmd(ios_sdk, ios_ver="15.0")

    nw = [] if a10_host.IS_LINUX else ["-Wl,-no_warn_inits"]
    sshd_ent = os.path.join(V5_ROOT, "entitlements", "sshd_launcher.entitlements.plist")
    gmr_ent = os.path.join(V5_ROOT, "entitlements", "givemeroot.entitlements.plist")
    dyn_extra = ["-Wl,-undefined,dynamic_lookup,-not_for_dyld_shared_cache"] if a10_host.IS_LINUX else ["-Wl,-undefined,dynamic_lookup,-not_for_dyld_shared_cache,-no_warn_inits"]

    sb_out = os.path.join(out_dir, "libyigitzra1n_sb.dylib")
    tips_out = os.path.join(out_dir, "libygr_tipsmodel.dylib")
    daemon_out = os.path.join(out_dir, "ygr_a10_daemon")
    gmr_out = os.path.join(out_dir, "ios16_sshd_launcher")
    gmr_cli_out = os.path.join(out_dir, "yigitzra1n_givemeroot")
    motion_ar_out = os.path.join(out_dir, "libygr_motion_ar.dylib")
    bootlogo_src = os.path.join(TARGET_DIR, "src", "bootlogo", "ygr_a10_bootlogo.c")
    bootlogo_out = os.path.join(out_dir, "ygr_a10_bootlogo.bin")

    jobs = [
        (sb_out, [os.path.join(V5_ROOT, "src", "libyigitzra1n_sb.m")],
         [*cc, "-dynamiclib", "-fobjc-arc", "-framework", "Foundation", "-lobjc", *nw, "-install_name", "/usr/lib/libyigitzra1n_sb.dylib", "-o", sb_out, os.path.join(V5_ROOT, "src", "libyigitzra1n_sb.m")],
         ("com.yigitzra1n.sb", None, False)),
        (tips_out, [os.path.join(SRC_DYLIBS, "libygr_tipsmodel.m")],
         [*cc, "-dynamiclib", "-fobjc-arc", "-framework", "Foundation", "-lobjc", *nw, "-install_name", "/usr/lib/libygr_tipsmodel.dylib", "-o", tips_out, os.path.join(SRC_DYLIBS, "libygr_tipsmodel.m")],
         ("com.yigitzra1n.libygr_tipsmodel", None, False)),
        (daemon_out, [os.path.join(SRC_INST, "ygr_a10_daemon.c"), sshd_ent],
         [*cc, "-o", daemon_out, os.path.join(SRC_INST, "ygr_a10_daemon.c")],
         ("com.yigitzra1n.daemon", sshd_ent, True)),
        (gmr_out, [os.path.join(V5_ROOT, "src", "ios16_sshd_launcher.c"), sshd_ent],
         [*cc, "-o", gmr_out, os.path.join(V5_ROOT, "src", "ios16_sshd_launcher.c")],
         ("com.yigitzra1n.gmr", sshd_ent, True)),
        (gmr_cli_out, [os.path.join(V5_ROOT, "src", "yigitzra1n_givemeroot.c"), gmr_ent],
         [*cc, "-o", gmr_cli_out, os.path.join(V5_ROOT, "src", "yigitzra1n_givemeroot.c")],
         ("com.yigitzra1n.givemeroot", gmr_ent, True)),
        (motion_ar_out, [os.path.join(SRC_DYLIBS, "libygr_motion_ar.c")],
         [*cc, "-dynamiclib", "-framework", "CoreFoundation", "-lobjc", *dyn_extra, "-install_name", "/var/jb/usr/lib/TweakInject/libygr_motion_ar.dylib", "-o", motion_ar_out, os.path.join(SRC_DYLIBS, "libygr_motion_ar.c")],
         ("com.yigitzra1n.libygr_motion_ar", None, False)),
    ]
    for name, extra in [
        ("libygr_cellular", nw),
        ("libygr_sensors", ["-framework", "CoreFoundation", *dyn_extra]),
        ("libygr_camera", nw),
        ("libygr_audiofix", ["-framework", "CoreFoundation", *dyn_extra]),
    ]:
        out_p = os.path.join(out_dir, f"{name}.dylib")
        src_p = os.path.join(SRC_DYLIBS, f"{name}.c")
        jobs.append((
            out_p, [src_p],
            [*cc, "-dynamiclib", "-install_name", f"/usr/lib/{name}.dylib", *extra, "-o", out_p, src_p],
            (f"com.yigitzra1n.{name}", None, False),
        ))
    if os.path.isfile(bootlogo_src):
        jobs.append((bootlogo_out, [bootlogo_src], [*a10_host.apple_kext_cmd(), bootlogo_src, "-o", bootlogo_out], None))

    to_build = [j for j in jobs if _needs_rebuild(j[0], j[1])]
    def _build_one(job):
        out_p, _deps, cmd, sign_cfg = job
        subprocess.check_call(cmd, env=env)
        if sign_cfg is not None:
            ident, ent_p, der = sign_cfg
            a10_host.sign_macho(out_p, ident, ent_plist=ent_p, der=der)

    if to_build:
        with _cf.ThreadPoolExecutor(max_workers=min(8, max(2, os.cpu_count() or 4))) as ex:
            for fut in [ex.submit(_build_one, j) for j in to_build]:
                fut.result()
        print(f"[+] Compiled {len(to_build)}/{len(jobs)} A10 binaries, dylibs & bootlogo into {out_dir}")
    else:
        print(f"[SKIP] All {len(jobs)} A10 compiled binaries up to date in {out_dir}")
    return {"sb_dylib": sb_out, "tips_dylib": tips_out, "daemon": daemon_out, "gmr": gmr_out, "gmr_client": gmr_cli_out, "bootlogo": bootlogo_out, "dir": out_dir}

def sync_preboot_tar(boot_dir: str) -> None:
    kc = os.path.join(boot_dir, "kernelcachd")
    pb_tar = os.path.join(boot_dir, "preboot.tar")
    if not (os.path.isfile(kc) and os.path.isfile(pb_tar)):
        return
    with tempfile.TemporaryDirectory() as td:
        subprocess.check_call(["tar", "-xf", pb_tar, "-C", td])
        dst_kc = os.path.join(td, "System", "Library", "Caches", "com.apple.kernelcaches", "kernelcachd")
        os.makedirs(os.path.dirname(dst_kc), exist_ok=True)
        shutil.copy2(kc, dst_kc)
        tmp_tar = pb_tar + ".tmp"
        a10_host.tar_create(tmp_tar, td)
        os.replace(tmp_tar, pb_tar)
        print(f"[+] Synchronized {pb_tar} with latest kernelcachd ({os.path.getsize(kc)} B)")

def print_banner(title: str) -> None:
    ver_p = os.path.join(V5_ROOT, "VERSION")
    ver = open(ver_p).read().strip() if os.path.isfile(ver_p) else "5.2.1"
    print("")
    print("======================================================================")
    print(f"  yigitzra1n v{ver} :: {title}")
    print("======================================================================")

def board_meta(board: str) -> dict[str, str]:
    table = {
        "d101ap": {
            "board": "d101ap",
            "board_upper": "D101AP",
            "target_id": "d101_ios18",
            "name": "iPhone 7 Intel (Experimental)",
            "short_name": "iPhone 7",
            "family": "d10",
            "is_qc": "",
            "manifest": "BuildManifest_iphone7_15.8.8.plist",
            "dt_in": "DeviceTree_d101ap_15.8.8.im4p",
            "dt_out": "DeviceTree_d101ap_18.bin",
            "kc_im4p": "kernelcache_d111_18.7.12.im4p",
            "llb_in": "LLB.d10.im4p",
            "llb_out": "llb_d10.bin",
            "f15_dir": "15files_d101",
            "overlay": "ygr_overlay_d101.tar",
        },
        "d11ap": {
            "board": "d11ap",
            "board_upper": "D11AP",
            "target_id": "d11_ios18",
            "name": "iPhone 7 Plus Qualcomm (Experimental)",
            "short_name": "iPhone 7 Plus",
            "family": "d11",
            "is_qc": "1",
            "manifest": "BuildManifest_iphone7p_15.8.8.plist",
            "dt_in": "DeviceTree_d11ap_15.8.8.im4p",
            "dt_out": "DeviceTree_d11ap_18.bin",
            "kc_im4p": "kernelcache_d11_qc_18.7.12.im4p",
            "llb_in": "LLB.d11.im4p",
            "llb_out": "llb_d11.bin",
            "f15_dir": "15files",
            "overlay": "ygr_overlay_d11.tar",
        },
        "d10ap": {
            "board": "d10ap",
            "board_upper": "D10AP",
            "target_id": "d10_ios18",
            "name": "iPhone 7 Qualcomm (Experimental)",
            "short_name": "iPhone 7",
            "family": "d10",
            "is_qc": "1",
            "manifest": "BuildManifest_iphone7_15.8.8.plist",
            "dt_in": "DeviceTree_d10ap_15.8.8.im4p",
            "dt_out": "DeviceTree_d10ap_18.bin",
            "kc_im4p": "kernelcache_d11_qc_18.7.12.im4p",
            "llb_in": "LLB.d10.im4p",
            "llb_out": "llb_d10.bin",
            "f15_dir": "15files_d101",
            "overlay": "ygr_overlay_d10.tar",
        },
        "d111ap": {
            "board": "d111ap",
            "board_upper": "D111AP",
            "target_id": "d111_ios18",
            "name": "iPhone 7 Plus",
            "short_name": "iPhone 7 Plus",
            "family": "d11",
            "is_qc": "",
            "manifest": "BuildManifest_iphone7p_15.8.8.plist",
            "dt_in": "DeviceTree_d111ap_15.8.8.im4p",
            "dt_out": "DeviceTree_d111ap_18.bin",
            "kc_im4p": "kernelcache_d111_18.7.12.im4p",
            "llb_in": "LLB.d11.im4p",
            "llb_out": "llb_d11.bin",
            "f15_dir": "15files",
            "overlay": "ygr_overlay_d111.tar",
        },
    }
    return table.get(board.lower(), table["d111ap"])

def cmd_doctor(board: str = "d111ap") -> int:
    bm = board_meta(board)
    print_banner(f"Doctor — {bm['name']} ({bm['board_upper']} · iOS 18.7.12)")
    missing_tools = []
    tools = (
        ("irecovery", "iproxy", "idevice_id", "openra1n", "img4", "iBootpatch2", "ipsw", "clang", "codesign")
        if a10_host.IS_MACOS
        else (
            "irecovery", "iproxy", "idevice_id", "openra1n", "img4", "iBootpatch2",
            "ipsw", "clang", "arm64-apple-darwin-ld", "ldid", "apfs-tool", "dmg",
        )
    )
    deps_dir_doc = os.environ.get("YIGITZRA1N_A10_DEPS") or os.path.join(BUILD_DIR, "deps")
    ipsw_bin_dir = os.path.join(deps_dir_doc, "boot_tools", "bin")
    if not find_host_bin("ipsw"):
        try:
            ensure_ipsw_cli(ipsw_bin_dir)
        except Exception:
            pass
    for t in tools:
        p = find_host_bin(t)
        if not p:
            if t == "ipsw":
                print(f"  [{'WARN':7s}] {t:22s} -> not cached yet (auto-downloads during prepare)")
                continue
            missing_tools.append(t)
        print(f"  [{'OK' if p else 'MISSING':7s}] {t:22s} -> {p or 'not found'}")
    if a10_host.IS_LINUX:
        lzvn_p = os.path.join(HOST_BIN, "linux-x86_64", "liblzvn.so")
        has_lzvn = os.path.isfile(lzvn_p)
        if not has_lzvn:
            missing_tools.append("liblzvn.so")
        print(f"  [{'OK' if has_lzvn else 'MISSING':7s}] {'liblzvn.so':22s} -> {lzvn_p if has_lzvn else 'not found'}")
        has_mux = os.path.exists("/var/run/usbmuxd")
        if not has_mux and sys.stdin.isatty():
            print("  [WARN   ] usbmuxd                -> not running (required for USB transfer / install)")
            ans = input("  [?] Start usbmuxd now with sudo? [Y/n]: ").strip().lower()
            if ans in ("", "y", "yes"):
                r = subprocess.run(["sudo", "systemctl", "start", "usbmuxd"])
                if r.returncode != 0:
                    subprocess.Popen(["sudo", "usbmuxd", "-f"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                import time as _t
                for _ in range(10):
                    if os.path.exists("/var/run/usbmuxd"):
                        has_mux = True
                        break
                    _t.sleep(0.3)
        print(f"  [{'OK' if has_mux else 'WARN':7s}] {'usbmuxd':22s} -> {'/var/run/usbmuxd' if has_mux else 'not running (sudo systemctl start usbmuxd)'}")
        udev_p = "/etc/udev/rules.d/70-yigitzra1n.rules"
        has_udev = os.path.isfile(udev_p) and ("yigitzra1n-udev-v5" in open(udev_p, errors="ignore").read())
        if not has_udev and sys.stdin.isatty() and os.geteuid() != 0:
            print("  [WARN   ] udev 70-yigitzra1n     -> missing or outdated (required for non-root DFU/PongoOS)")
            ans = input("  [?] Install udev rules now with sudo? [Y/n]: ").strip().lower()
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
                r1 = subprocess.run(["sudo", "tee", udev_p], input=rule_txt, text=True, stdout=subprocess.DEVNULL)
                if r1.returncode == 0:
                    subprocess.run(["sudo", "tee", "/etc/modprobe.d/yigitzra1n-apple-fastcharge.conf"], input="blacklist apple_mfi_fastcharge\ninstall apple_mfi_fastcharge /bin/true\n", text=True, stdout=subprocess.DEVNULL, check=False)
                    subprocess.run(["sudo", "modprobe", "-r", "apple_mfi_fastcharge"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
                    subprocess.run(["sudo", "udevadm", "control", "--reload-rules"], check=False)
                    subprocess.run(["sudo", "udevadm", "trigger", "--subsystem-match=usb", "--attr-match=idVendor=05ac"], check=False)
                    has_udev = True
        print(f"  [{'OK' if has_udev else 'WARN':7s}] {'udev 70-yigitzra1n':22s} -> {'configured (v5)' if has_udev else 'missing/outdated (needed for non-root DFU/PongoOS)'}")
    if missing_tools:
        sys.stderr.write(f"[!] Doctor missing tools: {', '.join(missing_tools)}\n")
        return 1
    return 0

def normalize_ecid(raw: str, *, dec: bool = False) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    if s.lower().startswith("0x"):
        return f"{int(s, 16):X}"
    if dec:
        return f"{int(s, 10):X}"
    return f"{int(s, 16):X}"

def detect_connected_ecid(board: str = "d111ap") -> str:
    b_map = {
        "d101ap": ({"0x0c"}, {"iPhone9,3"}, "d101ap"),
        "d111ap": ({"0x0e"}, {"iPhone9,4"}, "d111ap"),
        "d10ap":  ({"0x08"}, {"iPhone9,1"}, "d10ap"),
        "d11ap":  ({"0x0a"}, {"iPhone9,2"}, "d11ap"),
    }
    want_bdids, want_prods, want_hw = b_map.get(board.lower(), b_map["d111ap"])
    irec = find_host_bin("irecovery")
    if irec:
        try:
            r = subprocess.run([irec, "-q"], capture_output=True, text=True, timeout=2.0)
            kv = {}
            for ln in (r.stdout + "\n" + r.stderr).splitlines():
                if ":" in ln:
                    k, v = ln.split(":", 1)
                    kv[k.strip().upper()] = v.strip()
            if kv.get("ECID") and kv.get("CPID", "").lower() == "0x8010" and kv.get("BDID", "").lower() in want_bdids:
                return normalize_ecid(kv["ECID"])
        except Exception:
            pass
    idev = find_host_bin("ideviceinfo")
    if idev:
        for extra in (["-s"], []):
            try:
                r = subprocess.run([idev, *extra], capture_output=True, text=True, timeout=2.5)
                if r.returncode == 0 and r.stdout.strip():
                    kv = {}
                    for ln in r.stdout.splitlines():
                        if ":" in ln:
                            k, v = ln.split(":", 1)
                            kv[k.strip()] = v.strip()
                    prod = kv.get("ProductType", "")
                    hw = kv.get("HardwareModel", "").lower()
                    ecid_v = kv.get("UniqueChipID", "")
                    if ecid_v and (prod in want_prods or hw == want_hw):
                        return normalize_ecid(ecid_v, dec=(not ecid_v.lower().startswith("0x") and ecid_v.isdigit()))
            except Exception:
                pass
    return ""

def detect_connected_device() -> dict[str, str]:
    cpid_bdid_map = {
        ("0x8010", "0x0e"): ("d111ap", "iPhone 7 Plus Intel", "d111_ios18"),
        ("0x8010", "0x0c"): ("d101ap", "iPhone 7 Intel", "d101_ios18"),
        ("0x8010", "0x0a"): ("d11ap", "iPhone 7 Plus Qualcomm", "d11_ios18"),
        ("0x8010", "0x08"): ("d10ap", "iPhone 7 Qualcomm", "d10_ios18"),
        ("0x8000", "0x04"): ("n71ap", "iPhone 6s (Samsung)", "n71_ios16"),
        ("0x8003", "0x04"): ("n71map", "iPhone 6s (TSMC)", "n71_ios16"),
        ("0x8000", "0x06"): ("n66ap", "iPhone 6s Plus (Samsung)", "n66_ios16"),
        ("0x8003", "0x06"): ("n66map", "iPhone 6s Plus (TSMC)", "n66_ios16"),
    }
    prod_map = {
        "iPhone9,4": ("d111ap", "iPhone 7 Plus Intel", "d111_ios18"),
        "iPhone9,3": ("d101ap", "iPhone 7 Intel", "d101_ios18"),
        "iPhone9,2": ("d11ap", "iPhone 7 Plus Qualcomm", "d11_ios18"),
        "iPhone9,1": ("d10ap", "iPhone 7 Qualcomm", "d10_ios18"),
        "iPhone8,1": ("n71ap", "iPhone 6s", "n71_ios16"),
        "iPhone8,2": ("n66ap", "iPhone 6s Plus", "n66_ios16"),
    }
    irec = find_host_bin("irecovery")
    if irec:
        try:
            r = subprocess.run([irec, "-q"], capture_output=True, text=True, timeout=2.0)
            kv = {}
            for ln in (r.stdout + "\n" + r.stderr).splitlines():
                if ":" in ln:
                    k, v = ln.split(":", 1)
                    kv[k.strip().upper()] = v.strip()
            cpid = kv.get("CPID", "").lower()
            bdid = kv.get("BDID", "").lower()
            if cpid or bdid:
                b, desc, tgt = cpid_bdid_map.get((cpid, bdid), ("", f"CPID {cpid or '?'} / BDID {bdid or '?'}", ""))
                return {"cpid": cpid, "bdid": bdid, "board": b, "desc": desc, "target": tgt, "ecid": normalize_ecid(kv["ECID"]) if kv.get("ECID") else ""}
        except Exception:
            pass
    idev = find_host_bin("ideviceinfo")
    if idev:
        for extra in (["-s"], []):
            try:
                r = subprocess.run([idev, *extra], capture_output=True, text=True, timeout=2.5)
                if r.returncode == 0 and r.stdout.strip():
                    kv = {}
                    for ln in r.stdout.splitlines():
                        if ":" in ln:
                            k, v = ln.split(":", 1)
                            kv[k.strip()] = v.strip()
                    prod = kv.get("ProductType", "")
                    hw = kv.get("HardwareModel", "").lower()
                    ecid_v = kv.get("UniqueChipID", "")
                    if prod or hw:
                        b, desc, tgt = prod_map.get(prod, (hw, prod or hw, ""))
                        ecid_n = normalize_ecid(ecid_v, dec=(not ecid_v.lower().startswith("0x") and ecid_v.isdigit())) if ecid_v else ""
                        return {"cpid": "", "bdid": "", "board": b, "desc": desc, "target": tgt, "ecid": ecid_n}
            except Exception:
                pass
    return {}

def resolve_ecid(explicit_ecid: str | None, required: bool = True, board: str = "d111ap") -> str:
    if explicit_ecid:
        return normalize_ecid(explicit_ecid)
    live = detect_connected_ecid(board)
    if live:
        return live
    if required:
        other = detect_connected_device()
        if other and (other.get("board", "").lower() != board.lower()):
            det_lbl = other.get("desc") or other.get("board") or "unknown device"
            det_tgt = other.get("target")
            hint = f" Re-run with --target {det_tgt}." if det_tgt else ""
            raise SystemExit(
                f"[!] Connected device is {det_lbl} (board={other.get('board') or '?'}), "
                f"but selected target is {board}.{hint}"
            )
    boot_root = os.path.join(BUILD_DIR, "boot")
    if os.path.isdir(boot_root):
        cands = []
        for name in os.listdir(boot_root):
            p = os.path.join(boot_root, name)
            if os.path.isdir(p) and not name.startswith((".", "_")):
                bf = os.path.join(p, ".board")
                if not os.path.isfile(bf):
                    continue
                if open(bf, "r", encoding="utf-8", errors="ignore").read().strip().lower() != board:
                    continue
                try:
                    cands.append((os.path.getmtime(p), normalize_ecid(name)))
                except ValueError:
                    pass
        if cands:
            cands.sort(reverse=True)
            return cands[0][1]
    if not required:
        return ""
    dev_nm = board_meta(board)["name"]
    raise SystemExit(
        f"[!] Could not detect {dev_nm} ECID automatically. "
        "Connect your device over USB or pass --ecid <HEX>."
    )

def _clear_broken_symlink(path: str) -> None:
    if os.path.islink(path) and not os.path.exists(path):
        os.unlink(path)

def ensure_v5_a10_workspace(ecid: str) -> tuple[str, str]:
    _clear_broken_symlink(BUILD_DIR)
    deps_dir = os.path.join(BUILD_DIR, "deps")
    boot_dir = os.path.join(BUILD_DIR, "boot", ecid)
    _clear_broken_symlink(deps_dir)
    _clear_broken_symlink(boot_dir)
    legacy = os.environ.get("YIGITZRA1N_A10_LEGACY_7P", "")
    if legacy:
        if not os.path.exists(deps_dir) and os.path.isdir(os.path.join(legacy, "deps")):
            os.makedirs(BUILD_DIR, exist_ok=True)
            os.symlink(os.path.join(legacy, "deps"), deps_dir)
        if not os.path.exists(boot_dir) and os.path.isdir(os.path.join(legacy, "boot", ecid)):
            os.makedirs(os.path.dirname(boot_dir), exist_ok=True)
            os.symlink(os.path.join(legacy, "boot", ecid), boot_dir)
    return deps_dir, boot_dir

def verify_manifest(files: list[str], label: str) -> None:
    missing = [p for p in files if not os.path.isfile(p) or os.path.getsize(p) == 0]
    if missing:
        raise SystemExit(f"[!] Missing or empty mandatory {label} artifact(s):\n  " + "\n  ".join(missing))

def _find_cached_boot_tool(rel: str, tools_dir: str) -> str:
    cur_root = os.path.abspath(V5_ROOT)
    parent_dir = os.path.dirname(cur_root)
    search_roots: list[str] = []
    if os.path.isdir(parent_dir):
        try:
            for entry in sorted(os.listdir(parent_dir)):
                if "yigitzra1n" in entry.lower():
                    cand_root = os.path.join(parent_dir, entry)
                    if os.path.isdir(cand_root) and os.path.abspath(cand_root) != cur_root:
                        search_roots.append(cand_root)
        except OSError:
            pass
    for sr in search_roots:
        cand = os.path.join(sr, "build", "d111_ios18", "deps", "boot_tools", rel)
        if os.path.isfile(cand) and os.path.getsize(cand) > 0:
            return cand
    return ""

def _curl_download(url: str, dst: str, executable: bool = False) -> None:
    if os.path.isfile(dst) and os.path.getsize(dst) > 0:
        if executable:
            os.chmod(dst, 0o755)
        return
    parent = os.path.dirname(dst)
    if parent:
        _clear_broken_symlink(parent)
        os.makedirs(parent, exist_ok=True)
    part = dst + ".part"
    print(f"  [GET] {os.path.basename(dst)}...", flush=True)
    base_cmd = [
        "curl", "-fsSL",
        "--connect-timeout", "25",
        "--max-time", "300",
        "--speed-limit", "4096",
        "--speed-time", "45",
        "--retry", "3",
        "--retry-delay", "2",
    ]
    attempts = [
        base_cmd + ["-o", part, url],
        base_cmd + ["-4", "-o", part, url],
    ]
    last_exc: Exception | None = None
    for idx, cmd in enumerate(attempts):
        try:
            subprocess.check_call(cmd)
            last_exc = None
            break
        except subprocess.CalledProcessError as exc:
            last_exc = exc
            if os.path.exists(part):
                try:
                    os.remove(part)
                except OSError:
                    pass
            if exc.returncode == 6 and idx == 0:
                print(f"  [!] DNS lookup failed for {os.path.basename(dst)} (curl rc=6) — retrying with IPv4 (-4)...", flush=True)
                continue
            break
        except Exception as exc:
            last_exc = exc
            if os.path.exists(part):
                try:
                    os.remove(part)
                except OSError:
                    pass
            break
    if last_exc is not None:
        if isinstance(last_exc, subprocess.CalledProcessError) and last_exc.returncode == 6:
            raise SystemExit(
                f"[!] Cannot download {os.path.basename(dst)}: DNS resolution failed (curl rc=6, Could not resolve host).\n"
                f"    1. Check internet/Wi-Fi and DNS (e.g. 'ping -c 1 1.1.1.1' and 'getent hosts github.com').\n"
                f"    2. If you already downloaded files in an older yigitzra1n folder, copy 'build/d111_ios18/deps/boot_tools/' into:\n"
                f"       {os.path.dirname(dst)}"
            )
        raise last_exc
    if executable:
        os.chmod(part, 0o755)
    if a10_host.IS_MACOS:
        subprocess.call(["xattr", "-cr", part], stderr=subprocess.DEVNULL)
    os.replace(part, dst)

def ensure_ipsw_cli(bin_dir: str) -> None:
    if find_host_bin("ipsw"):
        return
    dst = os.path.join(bin_dir, "ipsw")
    if os.path.isfile(dst) and os.access(dst, os.X_OK):
        return
    if a10_host.IS_MACOS:
        want_subs = ("macOS_universal.tar.gz", f"macOS_{a10_host.HOST_ARCH}.tar.gz")
        label = "macOS universal"
    else:
        arch = "arm64" if a10_host.HOST_ARCH in ("aarch64", "arm64") else "x86_64"
        want_subs = (f"linux_{arch}.tar.gz", "linux_x86_64.tar.gz")
        label = f"Linux {arch}"
    print(f"  [GET] ipsw CLI ({label})...", flush=True)

    dl_urls: list[str] = []
    latest_tag = ""
    try:
        r_head = subprocess.run(
            ["curl", "-fsSI", "-o", os.devnull, "-w", "%{redirect_url}", "https://github.com/blacktop/ipsw/releases/latest"],
            capture_output=True, text=True, timeout=15,
        )
        redir = (r_head.stdout or "").strip()
        if "/releases/tag/" in redir:
            latest_tag = redir.rsplit("/releases/tag/", 1)[-1].strip("/")
    except Exception:
        latest_tag = ""

    for tag in ([latest_tag] if latest_tag else []) + ["v3.1.763"]:
        ver = tag.lstrip("v")
        for sub in want_subs:
            u = f"https://github.com/blacktop/ipsw/releases/download/{tag}/ipsw_{ver}_{sub}"
            if u not in dl_urls:
                dl_urls.append(u)

    if not latest_tag:
        try:
            req = urllib.request.Request(
                "https://api.github.com/repos/blacktop/ipsw/releases/latest",
                headers={"User-Agent": "yigitzra1n-v5", "Accept": "application/vnd.github+json"},
            )
            with urllib.request.urlopen(req, timeout=20) as r:
                rel = json.loads(r.read().decode("utf-8"))
            for sub in want_subs:
                for a in rel.get("assets", []):
                    nm = a.get("name", "")
                    if nm.startswith("ipsw_") and sub in nm and "extras" not in nm and "frida" not in nm:
                        u = a["browser_download_url"]
                        if u not in dl_urls:
                            dl_urls.insert(0, u)
                        break
        except Exception:
            pass

    with tempfile.TemporaryDirectory() as td:
        tgz = os.path.join(td, "ipsw.tar.gz")
        last_err: Exception | None = None
        for dl_url in dl_urls:
            try:
                subprocess.check_call(
                    [
                        "curl", "-fsSL",
                        "--connect-timeout", "25",
                        "--max-time", "300",
                        "--speed-limit", "4096",
                        "--speed-time", "45",
                        "--retry", "3",
                        "--retry-delay", "2",
                        "-o", tgz, dl_url,
                    ]
                )
                if os.path.isfile(tgz) and os.path.getsize(tgz) > 100000:
                    last_err = None
                    break
                last_err = RuntimeError(f"Downloaded ipsw archive too small ({os.path.getsize(tgz) if os.path.exists(tgz) else 0} bytes)")
            except Exception as exc:
                last_err = exc
        if last_err is not None or not os.path.isfile(tgz) or os.path.getsize(tgz) <= 100000:
            raise RuntimeError(f"Could not download ipsw CLI for {label}: {last_err}")
        subprocess.check_call(["tar", "-xzf", tgz, "-C", td, "ipsw"])
        _clear_broken_symlink(bin_dir)
        os.makedirs(bin_dir, exist_ok=True)
        shutil.move(os.path.join(td, "ipsw"), dst)
        os.chmod(dst, 0o755)
        if a10_host.IS_MACOS:
            subprocess.call(["xattr", "-cr", dst], stderr=subprocess.DEVNULL)

TURDUSRA1N_LINUX_RELEASES = {
    "x86_64": (
        "https://sep.lol/files/releases/v1.3r3/92e743ea87b3286aad9f24699ef6344f5eb12c9200a55733d4ad174563bc406182f499a8bb8950623d382fdfad504543/turdus_m3rula_v1.3_1fc7203b_linux-amd64.tar.gz",
        "12957d423876d180e14df8703ddc33a5137e5cfcf3dd7405239c1665b4111d0f",
    ),
    "amd64": (
        "https://sep.lol/files/releases/v1.3r3/92e743ea87b3286aad9f24699ef6344f5eb12c9200a55733d4ad174563bc406182f499a8bb8950623d382fdfad504543/turdus_m3rula_v1.3_1fc7203b_linux-amd64.tar.gz",
        "12957d423876d180e14df8703ddc33a5137e5cfcf3dd7405239c1665b4111d0f",
    ),
    "aarch64": (
        "https://sep.lol/files/releases/v1.3r3/22e2a9ebd15824fe0a78db10d47483659b8869ce67add372d2788fe7192370d8841e444803ff744296c3c24b4b361bd2/turdus_m3rula_v1.3_1fc7203b_linux-arm64.tar.gz",
        "",
    ),
    "arm64": (
        "https://sep.lol/files/releases/v1.3r3/22e2a9ebd15824fe0a78db10d47483659b8869ce67add372d2788fe7192370d8841e444803ff744296c3c24b4b361bd2/turdus_m3rula_v1.3_1fc7203b_linux-arm64.tar.gz",
        "",
    ),
}

def ensure_turdusra1n_cli(bin_dir: str) -> bool:
    if not a10_host.IS_LINUX or os.environ.get("YIGITZRA1N_NO_TURDUSRA1N", "0") == "1":
        return False
    existing = find_host_bin("turdusra1n")
    if existing and os.path.isfile(existing) and os.access(existing, os.X_OK):
        return True
    dst = os.path.join(bin_dir, "turdusra1n")
    if os.path.isfile(dst) and os.path.getsize(dst) > 0:
        os.chmod(dst, 0o755)
        return True
    cached = _find_cached_boot_tool("bin/turdusra1n", os.path.dirname(bin_dir))
    if cached:
        os.makedirs(bin_dir, exist_ok=True)
        shutil.copy2(cached, dst)
        os.chmod(dst, 0o755)
        print(f"  [+] Reused cached turdusra1n from {os.path.dirname(cached)}", flush=True)
        return True
    arch = platform.machine().lower()
    rel_info = TURDUSRA1N_LINUX_RELEASES.get(arch)
    if not rel_info:
        return False
    url, expected_sha = rel_info
    os.makedirs(bin_dir, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix="ygr_turdus_") as td:
            tgz = os.path.join(td, "turdus_m3rula.tar.gz")
            _curl_download(url, tgz, executable=False)
            tmp_bin = os.path.join(bin_dir, f"turdusra1n.tmp.{os.getpid()}")
            extracted = False
            with tarfile.open(tgz, "r:gz") as tf:
                for m in tf.getmembers():
                    if m.isfile() and os.path.basename(m.name) == "turdusra1n":
                        src_f = tf.extractfile(m)
                        if src_f is None:
                            continue
                        with open(tmp_bin, "wb") as out_f:
                            shutil.copyfileobj(src_f, out_f)
                        extracted = True
                        break
            if not extracted or not os.path.isfile(tmp_bin) or os.path.getsize(tmp_bin) == 0:
                if os.path.exists(tmp_bin):
                    os.remove(tmp_bin)
                raise RuntimeError("bin/turdusra1n missing inside turdus_m3rula archive")
            if expected_sha:
                with open(tmp_bin, "rb") as _bf:
                    got_sha = hashlib.sha256(_bf.read()).hexdigest().lower()
                if got_sha != expected_sha.lower():
                    os.remove(tmp_bin)
                    raise RuntimeError(f"turdusra1n SHA-256 mismatch: {got_sha[:16]} != {expected_sha[:16]}")
            os.chmod(tmp_bin, 0o755)
            os.replace(tmp_bin, dst)
            print("  [+] Installed official Linux turdusra1n (liteusb-linux) backend.", flush=True)
            return True
    except (SystemExit, Exception) as exc:
        print(f"  [!] Could not install optional Linux turdusra1n backend ({exc}) — will use openra1n/palera1n.", flush=True)
        return False

def ensure_a10_boot_tools(deps_dir: str, boot_only: bool = False) -> None:
    _clear_broken_symlink(deps_dir)
    tools = os.path.join(deps_dir, "boot_tools")
    bin_dir = os.path.join(tools, "bin")
    os.makedirs(bin_dir, exist_ok=True)
    palera1n_url = (
        "https://github.com/palera1n/palera1n/releases/download/v2.4/palera1n-macos-universal"
        if a10_host.IS_MACOS
        else "https://github.com/palera1n/palera1n/releases/download/v2.4/palera1n-linux-x86_64"
    )
    hfsplus_url = (
        "https://raw.githubusercontent.com/LukeZGD/Legacy-iOS-Kit/145fe0b9be1a3de979d3cc396fca478ea58b8e67/bin/macos/hfsplus"
        if a10_host.IS_MACOS
        else "https://raw.githubusercontent.com/LukeZGD/Legacy-iOS-Kit/145fe0b9be1a3de979d3cc396fca478ea58b8e67/bin/linux/x86_64/hfsplus"
    )
    has_linux_turdusra1n = ensure_turdusra1n_cli(bin_dir)
    downloads = [
        ("Pongo.bin", "https://github.com/asdfugil/ipad6-ipados18/releases/download/2025.11.17/Pongo.bin", False, has_linux_turdusra1n),
        ("ramdisk.dmg", "https://github.com/asdfugil/ipad6-ipados18/releases/download/2025.11.17/ramdisk.dmg", False, False),
        ("checkra1n-kpf-pongo", "https://github.com/asdfugil/ipad6-ipados18/releases/download/2025.11.17/checkra1n-kpf-pongo", False, False),
        ("sep_racer", "https://sep.lol/files/releases/v1.0.4/046aaa68a518c270f3050363c4ce6e0eab0129797a8a0b711f1e9f526266970c47eb4b482298d620e9b8d6546f764fd3/sep_racer", False, False),
    ]
    if not boot_only:
        downloads.extend([
            ("binpack.dmg", "https://github.com/asdfugil/ipad6-ipados18/releases/download/2025.11.17/binpack.dmg", False, False),
            ("palera1n", palera1n_url, True, has_linux_turdusra1n),
            ("bin/hfsplus", hfsplus_url, True, False),
        ])
    elif not has_linux_turdusra1n:
        downloads.append(("palera1n", palera1n_url, True, False))

    import concurrent.futures as _cf
    def _fetch_one_tool(item):
        rel, url, is_exec, optional_offline = item
        dst = os.path.join(tools, rel)
        if not (os.path.isfile(dst) and os.path.getsize(dst) > 0):
            cached = _find_cached_boot_tool(rel, tools)
            if cached:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(cached, dst)
                if is_exec:
                    os.chmod(dst, 0o755)
                print(f"  [+] Reused cached {os.path.basename(dst)} from {os.path.dirname(cached)}", flush=True)
                return
        try:
            _curl_download(url, dst, executable=is_exec)
        except (SystemExit, Exception) as exc:
            if optional_offline:
                print(f"  [!] Skipping optional {os.path.basename(dst)} download (turdusra1n backend available): {exc}", flush=True)
                return
            raise

    with _cf.ThreadPoolExecutor(max_workers=4) as _ex:
        for _f in [_ex.submit(_fetch_one_tool, it) for it in downloads]:
            _f.result()
    if not boot_only:
        ensure_ipsw_cli(bin_dir)

def _normalize_apnonce_hex(apnonce_hex: str | None) -> str | None:
    if not apnonce_hex:
        return None
    clean = apnonce_hex.strip().lower()
    if clean.startswith("0x"):
        clean = clean[2:]
    if len(clean) in (40, 64) and all(c in "0123456789abcdef" for c in clean):
        return clean
    return None

def _read_live_or_cached_nonc(boot_dir: str) -> str | None:
    cache_p = os.path.join(boot_dir, ".last_device_nonc")
    cached = None
    if os.path.isfile(cache_p):
        try:
            with open(cache_p, "r", encoding="utf-8") as cf:
                cached = _normalize_apnonce_hex(cf.read())
        except OSError:
            cached = None
        try:
            os.remove(cache_p)
        except OSError:
            pass
    if cached:
        return cached
    irec = find_host_bin("irecovery")
    if not irec:
        return None
    try:
        r = subprocess.run([irec, "-q"], capture_output=True, text=True, env=a10_host.tool_env(), timeout=5.0)
    except Exception:
        return None
    kv = {}
    for ln in ((r.stdout or "") + "\n" + (r.stderr or "")).splitlines():
        if ":" in ln:
            k, v = ln.split(":", 1)
            kv[k.strip().upper()] = v.strip()
    if kv.get("MODE", "").lower() == "recovery":
        norm = _normalize_apnonce_hex(kv.get("NONC"))
        if norm:
            return norm
    return None

def fetch_im4m_tss(bm15_path: str, ecid_hex: str, out_im4m: str, board: str = "d111ap", apnonce_hex: str | None = None) -> None:
    if os.path.isfile(out_im4m) and os.path.getsize(out_im4m) > 1000:
        return
    norm_nonc = _normalize_apnonce_hex(apnonce_hex)
    ap_nonce = bytes.fromhex(norm_nonc) if norm_nonc else hashlib.sha384(b"\x11" * 8).digest()[:32]
    nonc_lbl = f"device NONC {norm_nonc[:12]}..." if norm_nonc else "default generator"
    print(f"[*] Fetching Apple-signed 15.8.8 IM4M ticket via TSS (ECID={ecid_hex}, board={board}, {nonc_lbl})...", flush=True)
    bm = plistlib.load(open(bm15_path, "rb"))
    bi = next(
        b for b in bm["BuildIdentities"]
        if b.get("Info", {}).get("DeviceClass", "").lower() == board.lower()
        and b.get("Info", {}).get("RestoreBehavior") == "Erase"
    )
    req = {
        "@ApImg4Ticket": True,
        "@HostPlatformInfo": "mac",
        "@UUID": str(uuid.uuid4()).upper(),
        "@VersionInfo": "libauthinstall-850.0.1.0.1",
        "ApBoardID": int(bi["ApBoardID"], 16),
        "ApChipID": int(bi["ApChipID"], 16),
        "ApECID": int(ecid_hex, 16),
        "ApNonce": ap_nonce,
        "ApProductionMode": True,
        "ApSecurityDomain": int(bi["ApSecurityDomain"], 16),
        "ApSecurityMode": True,
        "SepNonce": bytes(20),
        "UniqueBuildID": bi["UniqueBuildID"],
    }
    for name, item in bi["Manifest"].items():
        if name in ("BasebandFirmware", "OS", "FTAB"):
            continue
        info = item.get("Info", {})
        if info.get("IsFTAB") or "Digest" not in item:
            continue
        if not (item.get("Trusted", False) or info.get("Personalize", False)):
            continue
        entry = {"Digest": item["Digest"], "Trusted": bool(item.get("Trusted", False))}
        for rule in info.get("RestoreRequestRules", []):
            conds = rule.get("Conditions", {})
            ok = True
            for ck, cv in conds.items():
                if ck in ("ApRawProductionMode", "ApCurrentProductionMode", "ApRawSecurityMode", "ApRequiresImage4") and cv is not True:
                    ok = False
                elif ck in ("ApDemotionPolicyOverride", "ApInRomDFU"):
                    ok = False
            if ok:
                for ak, av in rule.get("Actions", {}).items():
                    if av != 255:
                        entry[ak] = av
        req[name] = entry
    body = plistlib.dumps(req, fmt=plistlib.FMT_XML)
    curl_bin = "/usr/bin/curl" if os.path.isfile("/usr/bin/curl") else "curl"
    p = subprocess.run(
        [
            curl_bin, "-fsS", "--retry", "3", "--retry-delay", "1", "--max-time", "25",
            "-X", "POST",
            "-H", "User-Agent: InetURL/1.0",
            "-H", 'Content-Type: text/xml; charset="utf-8"',
            "--data-binary", "@-",
            "https://gs.apple.com/TSS/controller?action=2",
        ],
        input=body,
        capture_output=True,
    )
    if p.returncode != 0:
        p = subprocess.run(
            [
                curl_bin, "-fsS", "--retry", "3", "--retry-delay", "1", "--max-time", "25",
                "-X", "POST",
                "-H", "User-Agent: InetURL/1.0",
                "-H", 'Content-Type: text/xml; charset="utf-8"',
                "--data-binary", "@-",
                "http://gs.apple.com/TSS/controller?action=2",
            ],
            input=body,
            capture_output=True,
        )
    if p.returncode != 0:
        raise RuntimeError(f"Apple TSS curl failed (rc={p.returncode}): {p.stderr.decode('utf-8', 'replace')[:300]}")
    resp = p.stdout.decode("utf-8", "replace")
    kv = dict(part.split("=", 1) for part in resp.split("&") if "=" in part)
    if kv.get("STATUS") != "0":
        raise RuntimeError(f"Apple TSS request failed ({kv.get('STATUS')}): {kv.get('MESSAGE')}")
    pl = plistlib.loads(kv["REQUEST_STRING"].encode("utf-8"))
    ticket = pl["ApImg4Ticket"]
    os.makedirs(os.path.dirname(out_im4m), exist_ok=True)
    with open(out_im4m, "wb") as f:
        f.write(ticket)
    print(f"[+] Saved Apple-signed IM4M ({len(ticket)} B) -> {out_im4m}", flush=True)

def ensure_a10_built_images(deps_dir: str, env: dict[str, str], board: str = "d111ap") -> None:
    bm = board_meta(board)
    raw = os.path.join(deps_dir, "raw")
    built = os.path.join(deps_dir, "built")
    _clear_broken_symlink(built)
    os.makedirs(built, exist_ok=True)

    custom_sep = os.path.join(built, "custom_sep.im4p")
    if not os.path.isfile(custom_sep):
        subprocess.check_call([
            sys.executable, os.path.join(SCRIPT_DIR, "build_sep_a10.py"),
            "--src", os.path.join(raw, "sep-firmware.j121.im4p"),
            "--dst", os.path.join(raw, "sep-firmware.j171ap.im4p"),
            "--out", custom_sep,
        ], env=env)

    def _stale_out(out_p: str, *deps: str) -> bool:
        if not os.path.isfile(out_p) or os.path.getsize(out_p) == 0:
            return True
        omt = os.path.getmtime(out_p)
        return any(os.path.isfile(d) and os.path.getmtime(d) > omt for d in deps)

    dt_out = os.path.join(built, bm["dt_out"])
    dt_script = os.path.join(SCRIPT_DIR, "build_dt_a10.py")
    if _stale_out(dt_out, dt_script):
        subprocess.check_call([
            sys.executable, dt_script,
            "--base", os.path.join(raw, bm["dt_in"]),
            "--dt17", os.path.join(raw, "DeviceTree_j171ap_17.7.im4p"),
            "--dt18", os.path.join(raw, "DeviceTree_j171ap_18.7.12.im4p"),
            "--out", dt_out,
        ], env=env)

    kc_base_bin = os.path.join(built, "kernelcache_d111_18.7.12.bin")
    kc_base_im4p = os.path.join(built, "kernelcache_d111_18.7.12.im4p")
    kc_script = os.path.join(SCRIPT_DIR, "build_kernel_a10.py")
    kc_bindings = os.path.join(SCRIPT_DIR, "a10_22h390_bindings.json")
    if _stale_out(kc_base_im4p, kc_script, kc_bindings) or (bm["is_qc"] and _stale_out(kc_base_bin, kc_script, kc_bindings)):
        subprocess.check_call([
            sys.executable, kc_script,
            "--raw-dir", raw,
            "--bindings", kc_bindings,
            "--out-raw", kc_base_bin,
            "--out-im4p", kc_base_im4p,
        ], env=env)

    if bm["is_qc"]:
        kc_qc_raw = os.path.join(built, "kernelcache_d11_qc_18.7.12.bin")
        kc_qc_im4p = os.path.join(built, bm["kc_im4p"])
        qc_script = os.path.join(SCRIPT_DIR, "relink_qc_baseband_a10.py")
        qc_stamp = os.path.join(built, ".qc_relink_v3")
        if _stale_out(kc_qc_im4p, qc_script, kc_base_bin) or not os.path.isfile(qc_stamp):
            kc17_cache = os.path.join(deps_dir, "kc_cache", "17.7.11.bin")
            kc17_src = kc17_cache if os.path.isfile(kc17_cache) else os.path.join(raw, "kernelcache_ipadpro2_17.7.11.im4p")
            subprocess.check_call([
                sys.executable, qc_script,
                "--kc18", kc_base_bin,
                "--kc17", kc17_src,
                "--out-raw", kc_qc_raw,
                "--out-im4p", kc_qc_im4p,
            ], env=env)
            with open(qc_stamp, "w", encoding="utf-8") as sf:
                sf.write("v3\n")

    llb_bin = os.path.join(built, bm["llb_out"])
    llb_script = os.path.join(SCRIPT_DIR, "build_llb_a10.py")
    if _stale_out(llb_bin, llb_script):
        subprocess.check_call([
            sys.executable, llb_script,
            "--in", os.path.join(raw, bm["llb_in"]),
            "--family", bm["family"],
            "--out", llb_bin,
        ], env=env)

def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()

def _img4_extract_payload_sha(img4: str, img4_path: str, img4_env: dict[str, str]) -> str | None:
    if not os.path.isfile(img4_path):
        return None
    with tempfile.TemporaryDirectory() as td:
        out = os.path.join(td, "payload.bin")
        r = subprocess.run([img4, "-i", img4_path, "-o", out], env=img4_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if r.returncode != 0 or not os.path.isfile(out) or os.path.getsize(out) == 0:
            return None
        return _sha256_file(out)

def _verify_boot_bundle(boot_dir: str, built_dir: str, bm: dict[str, str], img4: str, img4_env: dict[str, str]) -> tuple[bool, str]:
    req = ("im4m", "llb.img4", "kernelcachd", "preboot.tar", "cryptex.tar", ".board")
    for fn in req:
        p = os.path.join(boot_dir, fn)
        if not os.path.isfile(p) or os.path.getsize(p) == 0:
            return False, f"missing {fn}"
    if os.path.getsize(os.path.join(boot_dir, "im4m")) <= 1000:
        return False, "invalid im4m"
    try:
        cached_board = open(os.path.join(boot_dir, ".board"), "r", encoding="utf-8").read().strip().lower()
    except OSError:
        return False, "unreadable .board"
    if cached_board != bm["board"].lower():
        return False, f"board mismatch ({cached_board} != {bm['board']})"

    meta_path = os.path.join(boot_dir, ".bundle_meta.json")
    meta = {}
    if os.path.isfile(meta_path):
        try:
            meta = json.loads(open(meta_path, "r", encoding="utf-8").read())
            if meta.get("im4m_board", "").lower() != bm["board"].lower():
                return False, f"im4m board mismatch ({meta.get('im4m_board')} != {bm['board']})"
        except Exception:
            return False, "invalid .bundle_meta.json"

    llb_src = os.path.join(built_dir, bm["llb_out"])
    dt_src = os.path.join(built_dir, bm["dt_out"])
    kc_src = os.path.join(built_dir, bm["kc_im4p"])
    if not (os.path.isfile(llb_src) and os.path.isfile(dt_src) and os.path.isfile(kc_src)):
        return False, "missing built source binaries"

    if meta and meta.get("kc_sha256") and meta.get("kc_sha256") != _sha256_file(kc_src):
        return False, f"kernelcache source changed for {bm['board']}"

    got_llb = _img4_extract_payload_sha(img4, os.path.join(boot_dir, "llb.img4"), img4_env)
    if got_llb != _sha256_file(llb_src):
        return False, f"llb.img4 payload mismatch for {bm['board']}"

    try:
        with tempfile.TemporaryDirectory() as td:
            with tarfile.open(os.path.join(boot_dir, "preboot.tar"), "r:*") as tf:
                members = {m.name.lstrip("./"): m for m in tf.getmembers()}
                dt_key = "usr/standalone/firmware/devicetred.img4"
                kc_key = "System/Library/Caches/com.apple.kernelcaches/kernelcachd"
                if dt_key not in members or kc_key not in members:
                    return False, "preboot.tar missing devicetred.img4 or kernelcachd"
                dt_extracted = os.path.join(td, "devicetred.img4")
                with tf.extractfile(members[dt_key]) as src_f, open(dt_extracted, "wb") as dst_f:
                    shutil.copyfileobj(src_f, dst_f)
                kc_extracted = os.path.join(td, "kernelcachd")
                with tf.extractfile(members[kc_key]) as src_f, open(kc_extracted, "wb") as dst_f:
                    shutil.copyfileobj(src_f, dst_f)
            got_dt = _img4_extract_payload_sha(img4, dt_extracted, img4_env)
            if got_dt != _sha256_file(dt_src):
                return False, f"devicetred.img4 payload mismatch for {bm['board']}"
            if _sha256_file(kc_extracted) != _sha256_file(os.path.join(boot_dir, "kernelcachd")):
                return False, "preboot.tar kernelcachd out of sync"
    except Exception as exc:
        return False, f"preboot.tar verify error: {exc}"

    return True, "ok"

def ensure_a10_boot_bundle(deps_dir: str, boot_dir: str, ecid: str, board: str = "d111ap", force_rebuild: bool = False, preserve_im4m: bool = False, apnonce_hex: str | None = None) -> None:
    bm = board_meta(board)
    _clear_broken_symlink(boot_dir)
    try:
        os.makedirs(boot_dir, exist_ok=True)
        if not os.access(os.path.dirname(os.path.abspath(boot_dir)), os.W_OK):
            raise PermissionError(f"Not writable: {os.path.dirname(os.path.abspath(boot_dir))}")
    except PermissionError as exc:
        base_parent = os.path.dirname(os.path.abspath(boot_dir))
        raise SystemExit(
            f"[!] Permission denied writing A10 boot directory ({exc}). "
            f"Run 'sudo chown -R $(id -u):$(id -g) \"{base_parent}\"' and retry."
        )
    img4 = find_host_bin("img4")
    if not img4:
        raise SystemExit("[!] img4 tool not found in tools/host_bin")

    raw = os.path.join(deps_dir, "raw")
    built = os.path.join(deps_dir, "built")
    img18 = os.path.join(deps_dir, "18images")
    img4_env = a10_host.tool_env()

    req_built = [
        os.path.join(built, bm["llb_out"]),
        os.path.join(built, bm["dt_out"]),
        os.path.join(built, bm["kc_im4p"]),
        os.path.join(raw, "AOP.im4p"),
        os.path.join(raw, "AVE18.im4p"),
    ]
    missing_built = [p for p in req_built if not os.path.isfile(p) or os.path.getsize(p) == 0]
    if missing_built:
        tgt_id = bm["target_id"]
        other_targets: list[str] = []
        for other_b, other_llb, other_dt, other_tgt in (
            ("d111ap", "llb_d11.bin", "DeviceTree_d111ap_18.bin", "d111_ios18"),
            ("d11ap", "llb_d11.bin", "DeviceTree_d11ap_18.bin", "d11_ios18"),
            ("d101ap", "llb_d10.bin", "DeviceTree_d101ap_18.bin", "d101_ios18"),
            ("d10ap", "llb_d10.bin", "DeviceTree_d10ap_18.bin", "d10_ios18"),
        ):
            if other_b == board.lower():
                continue
            if os.path.isfile(os.path.join(built, other_llb)) and os.path.isfile(os.path.join(built, other_dt)):
                other_targets.append(other_tgt)
        hint_lines = [
            "[!] Missing prepared A10 build artifact(s):",
            *("  " + p for p in missing_built),
        ]
        if other_targets:
            hint_lines.append(
                f"    Prepared artifacts found for: {', '.join(other_targets)} (not {tgt_id})."
            )
        has_raw_for_board = (
            os.path.isfile(os.path.join(raw, bm["llb_in"]))
            and os.path.isfile(os.path.join(raw, bm["dt_in"]))
            and os.path.isfile(os.path.join(img18, "root.dmg"))
        )
        if has_raw_for_board:
            hint_lines.append(
                f"    Raw deps are already cached — run 'yigitzra1n prepare --target {tgt_id}' for a quick board build in: {V5_ROOT}"
            )
        else:
            hint_lines.append(
                f"    Run 'yigitzra1n prepare --target {tgt_id}' first in: {V5_ROOT}"
            )
        raise SystemExit("\n".join(hint_lines))

    if not force_rebuild:
        ok, reason = _verify_boot_bundle(boot_dir, built, bm, img4, img4_env)
        if ok:
            return
        if os.path.isfile(os.path.join(boot_dir, "llb.img4")) or os.path.isfile(os.path.join(boot_dir, "preboot.tar")):
            print(f"[*] Rebuilding boot bundle for {bm['board_upper']} ({reason})...", flush=True)

    norm_nonc = _normalize_apnonce_hex(apnonce_hex)
    if not norm_nonc and not preserve_im4m:
        norm_nonc = _read_live_or_cached_nonc(boot_dir)
    im4m_existing = os.path.join(boot_dir, "im4m")
    reuse_im4m = False
    im4m_source = "tss_device_nonc" if norm_nonc else "tss"
    meta_path = os.path.join(boot_dir, ".bundle_meta.json")
    prev_meta = {}
    if os.path.isfile(meta_path):
        try:
            prev_meta = json.loads(open(meta_path, "r", encoding="utf-8").read())
        except Exception:
            prev_meta = {}
    if preserve_im4m and os.path.isfile(im4m_existing) and os.path.getsize(im4m_existing) > 1000:
        reuse_im4m = True
        im4m_source = "device_apticket"
    elif not force_rebuild and os.path.isfile(im4m_existing) and os.path.getsize(im4m_existing) > 1000:
        if prev_meta:
            if prev_meta.get("im4m_board", "").lower() == board.lower():
                reuse_im4m = True
                im4m_source = prev_meta.get("im4m_source", "tss")
        elif os.path.isfile(os.path.join(boot_dir, ".board")):
            try:
                b_old = open(os.path.join(boot_dir, ".board"), "r", encoding="utf-8").read().strip().lower()
                if b_old == board.lower() and _img4_extract_payload_sha(img4, os.path.join(boot_dir, "llb.img4"), img4_env) == _sha256_file(os.path.join(built, bm["llb_out"])):
                    reuse_im4m = True
            except Exception:
                reuse_im4m = False

    with tempfile.TemporaryDirectory(prefix=".bundle_stage_", dir=os.path.dirname(boot_dir)) as stage_dir:
        stage_im4m = os.path.join(stage_dir, "im4m")
        if reuse_im4m:
            shutil.copy2(im4m_existing, stage_im4m)
        else:
            bm15_path = os.path.join(raw, bm["manifest"])
            if not os.path.isfile(bm15_path):
                raise SystemExit(f"[!] Missing prepared iOS 15.8.8 manifest ({bm15_path}). Run 'prepare' first.")
            fetch_im4m_tss(bm15_path, ecid, stage_im4m, board=board, apnonce_hex=norm_nonc)

        stage_llb = os.path.join(stage_dir, "llb.img4")
        _run_checked_capture([img4, "-i", os.path.join(built, bm["llb_out"]), "-o", stage_llb, "-M", stage_im4m, "-A", "-T", "ibss"], env=img4_env)

        stage_kc = os.path.join(stage_dir, "kernelcachd")
        _run_checked_capture([img4, "-i", os.path.join(built, bm["kc_im4p"]), "-o", stage_kc, "-M", stage_im4m], env=img4_env)

        stage_pb = os.path.join(stage_dir, "preboot.tar")
        with tempfile.TemporaryDirectory() as td:
            kc_dir = os.path.join(td, "System", "Library", "Caches", "com.apple.kernelcaches")
            fw_dir = os.path.join(td, "usr", "standalone", "firmware")
            fud_dir = os.path.join(fw_dir, "FUD")
            os.makedirs(kc_dir, exist_ok=True)
            os.makedirs(fud_dir, exist_ok=True)
            shutil.copy2(stage_kc, os.path.join(kc_dir, "kernelcachd"))
            _run_checked_capture([img4, "-i", os.path.join(built, bm["dt_out"]),
                                  "-o", os.path.join(fw_dir, "devicetred.img4"), "-M", stage_im4m, "-A", "-T", "dtre"], env=img4_env)
            _run_checked_capture([img4, "-i", os.path.join(raw, "AOP.im4p"),
                                  "-o", os.path.join(fud_dir, "AOP.img4"), "-M", stage_im4m], env=img4_env)
            _run_checked_capture([img4, "-i", os.path.join(raw, "AVE18.im4p"),
                                  "-o", os.path.join(fud_dir, "EVA.img4"), "-M", stage_im4m], env=img4_env)
            a10_host.tar_create(stage_pb, td)

        stage_cx = os.path.join(stage_dir, "cryptex.tar")
        with tempfile.TemporaryDirectory() as td:
            for fn in ("app.dmg.root_hash", "app.dmg.trustcache", "os.dmg.root_hash", "os.dmg.trustcache"):
                src = os.path.join(img18, fn)
                if not os.path.isfile(src):
                    raise SystemExit(f"[!] Missing cryptex metadata file: {src}")
                shutil.copy2(src, os.path.join(td, fn))
            for board_tag in ("d10ap", "d101ap", "d11ap", "d111ap", "j171ap"):
                shutil.copy2(stage_im4m, os.path.join(td, f"apticket.{board_tag}.{ecid}.im4m"))
            a10_host.tar_create(stage_cx, td)

        with open(os.path.join(stage_dir, ".board"), "w", encoding="utf-8") as bf:
            bf.write(board + "\n")
        meta_obj = {
            "board": board,
            "im4m_board": board,
            "im4m_source": im4m_source,
            "im4m_apnonce": norm_nonc or prev_meta.get("im4m_apnonce", ""),
            "llb_sha256": _sha256_file(os.path.join(built, bm["llb_out"])),
            "dt_sha256": _sha256_file(os.path.join(built, bm["dt_out"])),
            "kc_sha256": _sha256_file(os.path.join(built, bm["kc_im4p"])),
        }
        with open(os.path.join(stage_dir, ".bundle_meta.json"), "w", encoding="utf-8") as mf:
            mf.write(json.dumps(meta_obj, indent=2) + "\n")

        ok_new, reason_new = _verify_boot_bundle(stage_dir, built, bm, img4, img4_env)
        if not ok_new:
            raise SystemExit(f"[!] Boot bundle verification failed for {bm['board_upper']}: {reason_new}")

        for fn in ("im4m", "llb.img4", "kernelcachd", "preboot.tar", "cryptex.tar", ".board", ".bundle_meta.json"):
            os.replace(os.path.join(stage_dir, fn), os.path.join(boot_dir, fn))

        stage1_mark = os.path.join(boot_dir, ".stage1_done")
        if os.path.exists(stage1_mark):
            os.remove(stage1_mark)
        print(f"[+] Built & verified {bm['board_upper']} boot bundle in {boot_dir}", flush=True)

def cmd_prepare(ecid: str, force_overlay: bool = False, board: str = "d111ap") -> int:
    bm = board_meta(board)
    ecid_label = f"ECID {ecid}" if ecid else "device-agnostic"
    print_banner(f"Prepare — {bm['name']} ({bm['board_upper']} · iOS 18.7.12 · {ecid_label})")
    _clear_broken_symlink(BUILD_DIR)
    os.makedirs(BUILD_DIR, exist_ok=True)
    deps_dir, boot_dir = ensure_v5_a10_workspace(ecid or "_pending")
    has_18_imgs = (
        os.path.isfile(os.path.join(deps_dir, "18images", "root.dmg"))
        and os.path.isfile(os.path.join(deps_dir, "18images", "os.dmg"))
    )
    min_gb = 12 if has_18_imgs else 20
    free_gb = shutil.disk_usage(BUILD_DIR).free / (1024 ** 3)
    if free_gb < min_gb:
        raise SystemExit(
            f"[!] Not enough free disk space in {BUILD_DIR}: {free_gb:.1f} GB free "
            f"(need at least {min_gb} GB for A10 prepare)."
        )
    elif free_gb < 25:
        print(f"[WARN] Low free disk space in {BUILD_DIR}: {free_gb:.1f} GB (25+ GB recommended for a fresh prepare).", flush=True)

    env = a10_host.tool_env({"YIGITZRA1N_A10_DEPS": deps_dir})
    os.environ["TMPDIR"] = a10_host.work_tmp_root()

    ensure_a10_boot_tools(deps_dir)
    if not find_host_bin("ipsw"):
        raise SystemExit(
            "[!] Missing required host tool 'ipsw' (needed to decrypt AEA rootfs & decompress kernelcaches).\n"
            "    Install via Homebrew: brew install blacktop/tap/ipsw"
        )

    need_small_files = [
        os.path.join(deps_dir, "raw", "sep-firmware.j171ap.im4p"),
        os.path.join(deps_dir, "raw", "ramdisk15_update.im4p"),
        os.path.join(deps_dir, "raw", "ramdisk17_update.im4p"),
        os.path.join(deps_dir, "raw", "kernelcache_iphone8_16.6.im4p"),
        os.path.join(deps_dir, "raw", "kernelcache_ipadpro2_17.7.11.im4p"),
        os.path.join(deps_dir, "raw", bm["dt_in"]),
        os.path.join(deps_dir, "raw", bm["llb_in"]),
        os.path.join(deps_dir, "raw", bm["manifest"]),
        os.path.join(deps_dir, "18images", "app.dmg"),
        os.path.join(deps_dir, "18images", "os.dmg.root_hash"),
        os.path.join(deps_dir, "18images", "app.dmg.trustcache"),
    ]
    if any(not os.path.isfile(p) for p in need_small_files):
        subprocess.check_call([sys.executable, os.path.join(SCRIPT_DIR, "fetch_deps.py"), "small", "--board", board], env=env)
    if not (os.path.isfile(os.path.join(deps_dir, "18images", "root.dmg")) and os.path.isfile(os.path.join(deps_dir, "18images", "os.dmg"))):
        subprocess.check_call([sys.executable, os.path.join(SCRIPT_DIR, "fetch_deps.py"), "18images"], env=env)
    if not os.path.isfile(os.path.join(deps_dir, bm["f15_dir"], ".complete")):
        subprocess.check_call([sys.executable, os.path.join(SCRIPT_DIR, "fetch_deps.py"), "15files", "--board", board], env=env)
    se2_ok = os.path.isfile(os.path.join(deps_dir, "se2_18", ".complete")) or (
        os.path.isfile(os.path.join(deps_dir, "se2_18", "extracted", "Applications", "MobilePhone.app", "MobilePhone"))
        and os.path.isfile(os.path.join(deps_dir, "se2_18", "extracted", "usr", "sbin", "fairplayd.H2"))
        and os.path.isfile(os.path.join(deps_dir, "se2_18", "extracted", "System", "Library", "ThermalMonitor", "D79AP-Info.plist"))
    )
    if not se2_ok:
        subprocess.check_call([sys.executable, os.path.join(SCRIPT_DIR, "fetch_se2_ota.py")], env=env)

    ensure_a10_built_images(deps_dir, env, board=board)
    if ecid:
        ensure_a10_boot_bundle(deps_dir, boot_dir, ecid, board=board)
    else:
        print(f"[*] No {bm['short_name']} connected yet — ECID-signed boot bundle will be generated automatically at Install/Boot.", flush=True)

    bp_src = os.path.join(deps_dir, "boot_tools", "binpack.dmg")
    rd15_src = os.path.join(deps_dir, "raw", "ramdisk15_update.im4p")
    rd_src = os.path.join(deps_dir, "raw", "ramdisk17_update.im4p")
    hfsplus = os.path.join(deps_dir, "boot_tools", "bin", "hfsplus")
    req_inputs = [
        os.path.join(deps_dir, "18images", "root.dmg"),
        os.path.join(deps_dir, "18images", "os.dmg"),
        os.path.join(deps_dir, "18images", "app.dmg"),
        os.path.join(deps_dir, "raw", "sep-firmware.j171ap.im4p"),
        os.path.join(deps_dir, "built", "custom_sep.im4p"),
        bp_src, rd15_src, rd_src, hfsplus,
    ]
    if ecid:
        req_inputs.extend([
            os.path.join(boot_dir, "llb.img4"),
            os.path.join(boot_dir, "preboot.tar"),
            os.path.join(boot_dir, "cryptex.tar"),
            os.path.join(boot_dir, "kernelcachd"),
        ])
    verify_manifest(req_inputs, "A10 prepare input")

    comp = compile_a10_components()

    procursus_cache = os.path.join(V5_ROOT, ".cache", "procursus")
    bs_zst = os.path.join(procursus_cache, "bootstrap-iphoneos-arm64.tar.zst")
    has_ek = os.path.isdir(os.path.join(procursus_cache, "debs")) and any(
        fn.startswith("ellekit_") and fn.endswith(".deb")
        for fn in os.listdir(os.path.join(procursus_cache, "debs"))
    )
    if force_overlay or not os.path.isfile(bs_zst) or not has_ek:
        subprocess.check_call([
            sys.executable, os.path.join(V5_ROOT, "scripts", "resolve_procursus_debs.py"),
            "--cache-dir", procursus_cache,
        ], env=env)

    app_out = os.path.join(V5_ROOT, "build", "yigitzra1n.app")
    prebuilt_zip = os.path.join(a10_host.ASSETS_DIR, "yigitzra1n-app.zip")
    if a10_host.IS_MACOS and subprocess.call(
        [sys.executable, os.path.join(V5_ROOT, "scripts", "build_yigitzra1n_app.py"),
         "--root", V5_ROOT, "--out-app", app_out],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    ) == 0:
        print(f"[+] Built full v5 yigitzra1n.app from source with Xcode -> {app_out}")
    elif os.path.isfile(prebuilt_zip):
        if os.path.islink(app_out):
            os.unlink(app_out)
        elif os.path.isdir(app_out):
            try:
                shutil.rmtree(app_out)
            except PermissionError as exc:
                raise SystemExit(
                    f"[!] Permission denied removing {app_out} ({exc}). "
                    f"Run 'sudo chown -R $(id -u):$(id -g) \"{os.path.dirname(app_out)}\"' and retry."
                )
        os.makedirs(os.path.dirname(app_out), exist_ok=True)
        with zipfile.ZipFile(prebuilt_zip, "r") as zf:
            zf.extractall(os.path.dirname(app_out))
        for bname in ("yigitzra1n", "yigitzra1n-helper"):
            bp = os.path.join(app_out, bname)
            if os.path.isfile(bp):
                os.chmod(bp, 0o755)
        print(f"[+] Staged bundled v5 yigitzra1n.app -> {app_out}")
    elif os.path.isdir(app_out):
        print(f"[=] Reusing verified v5 yigitzra1n.app -> {app_out}")
    else:
        raise SystemExit(f"[!] Missing {app_out}; install Xcode or bundled targets/d111_ios18/assets/yigitzra1n-app.zip")

    ov_out = os.path.join(BUILD_DIR, bm["overlay"])
    need_ov = force_overlay or not os.path.isfile(ov_out)
    if not need_ov:
        ov_mt = os.path.getmtime(ov_out)
        for dep in (
            comp["sb_dylib"], comp["tips_dylib"], comp["gmr"], comp["gmr_client"], bs_zst,
            os.path.join(comp["dir"], "libygr_camera.dylib"),
            os.path.join(comp["dir"], "libygr_cellular.dylib"),
            os.path.join(comp["dir"], "libygr_sensors.dylib"),
            os.path.join(comp["dir"], "libygr_audiofix.dylib"),
            os.path.join(comp["dir"], "libygr_motion_ar.dylib"),
            os.path.join(SRC_DYLIBS, "libygr_motion_ar.plist"),
            os.path.join(app_out, "yigitzra1n"), os.path.join(app_out, "yigitzra1n-helper"),
            os.path.join(SCRIPT_DIR, "build_overlay_a10.py"),
            os.path.join(SCRIPT_DIR, "a10_overlay_bins.py"),
            os.path.join(SCRIPT_DIR, "a10_overlay_plists.py"),
            os.path.join(SCRIPT_DIR, "ygr_arm64_retarget.py"),
        ):
            if os.path.isfile(dep) and os.path.getmtime(dep) > ov_mt:
                need_ov = True
                break
    if need_ov:
        subprocess.check_call([sys.executable, os.path.join(SCRIPT_DIR, "build_overlay_a10.py"), "--board", board], env=env)

    bp_out = os.path.join(BUILD_DIR, "ygr_binpack.dmg")
    subprocess.check_call([
        sys.executable, os.path.join(SCRIPT_DIR, "build_ygr_binpack.py"),
        "--base", bp_src, "--out", bp_out, "--hfsplus", hfsplus, "--daemon", comp["daemon"],
    ], env=env)

    rd1_out = os.path.join(BUILD_DIR, "ygr_a10_stage1_rd.dmg")
    subprocess.check_call([
        sys.executable, os.path.join(SCRIPT_DIR, "build_installer_ramdisk.py"),
        "--rd-im4p", rd15_src, "--hfsplus", hfsplus, "--out", rd1_out,
        "--target-ios", "15.0", "--no-split",
    ], env=env)
    rd_out = os.path.join(BUILD_DIR, "ygr_a10_installer_rd.dmg")
    subprocess.check_call([
        sys.executable, os.path.join(SCRIPT_DIR, "build_installer_ramdisk.py"),
        "--rd-im4p", rd_src, "--hfsplus", hfsplus, "--out", rd_out,
    ], env=env)

    if ecid:
        sync_preboot_tar(boot_dir)
    verify_manifest([ov_out, bp_out, rd1_out, rd_out], "A10 prepare output")
    print("[+] Prepare complete.")
    return 0

def _ensure_valid_ramdisk(rd_dmg: str, rd_im4p: str, hfsplus: str, target_ios: str, include_split: bool, env: dict[str, str]) -> None:
    import build_installer_ramdisk as _bir
    want_stamp = _bir.current_ramdisk_stamp(include_split=include_split).strip()
    if os.path.isfile(rd_dmg) and os.path.isfile(hfsplus):
        size_ok = (not include_split) or (os.path.getsize(rd_dmg) <= 126 * 1024 * 1024)
        with tempfile.TemporaryDirectory() as td:
            chk = os.path.join(td, "ru.plist")
            r = subprocess.run(
                [hfsplus, rd_dmg, "extract", "System/Library/LaunchDaemons/com.apple.restored_update.plist", chk],
                env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            plist_ok = False
            if r.returncode == 0 and os.path.isfile(chk) and os.path.getsize(chk) > 0:
                try:
                    with open(chk, "rb") as pf:
                        pl = plistlib.load(pf)
                    plist_ok = (
                        pl.get("ProgramArguments") == ["/usr/local/bin/ygr_a10_installer"]
                        and "Program" not in pl
                        and not pl.get("Disabled")
                        and bool(pl.get("RunAtLoad"))
                    )
                except Exception:
                    plist_ok = False
            stamp_p = os.path.join(td, "stamp")
            rs = subprocess.run(
                [hfsplus, rd_dmg, "extract", "usr/local/bin/.ygr_rd_v7", stamp_p],
                env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            stamp_ok = (
                rs.returncode == 0
                and os.path.isfile(stamp_p)
                and open(stamp_p, "r", encoding="utf-8", errors="ignore").read().strip() == want_stamp
            )
            if plist_ok and size_ok and stamp_ok:
                req_bins = ["usr/local/bin/ygr_a10_installer", "usr/local/bin/.ygr_rd_v7"] + (
                    [
                        "usr/local/bin/ygr_apfs_split",
                        "usr/libexec/xpcproxy",
                        "System/Library/Frameworks/Network.framework/Network",
                        "System/Library/Extensions/IOUSBDeviceFamily.kext/PlugIns/IOUSBDeviceLib.plugin/IOUSBDeviceLib",
                    ]
                    if include_split
                    else []
                )
                bins_ok = True
                for rb in req_bins:
                    rb_chk = subprocess.run([hfsplus, rd_dmg, "ls", rb], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    if rb_chk.returncode != 0:
                        bins_ok = False
                        break
                if bins_ok:
                    return
    if not os.path.isfile(rd_im4p):
        raise FileNotFoundError(f"Missing source ramdisk IM4P: {rd_im4p}")
    if not os.path.isfile(hfsplus):
        raise FileNotFoundError(f"Missing hfsplus tool: {hfsplus}")
    print(f"[*] Rebuilding {os.path.basename(rd_dmg)} (updating installer launch daemon)...", flush=True)
    cmd = [
        sys.executable, os.path.join(SCRIPT_DIR, "build_installer_ramdisk.py"),
        "--rd-im4p", rd_im4p, "--hfsplus", hfsplus, "--out", rd_dmg,
        "--target-ios", target_ios,
    ]
    if not include_split:
        cmd.append("--no-split")
    subprocess.check_call(cmd, env=env)
    if include_split and os.path.isfile(rd_dmg) and os.path.getsize(rd_dmg) > 126 * 1024 * 1024:
        raise RuntimeError(
            f"Rebuilt {os.path.basename(rd_dmg)} is {os.path.getsize(rd_dmg)/1048576:.1f} MiB (exceeds 126 MiB PongoOS upload budget)."
        )

def cmd_install(ecid: str, stage: int = 2, board: str = "d111ap") -> int:
    bm = board_meta(board)
    deps_dir, boot_dir = ensure_v5_a10_workspace(ecid)
    ensure_a10_boot_tools(deps_dir)
    raw = os.path.join(deps_dir, "raw")
    built = os.path.join(deps_dir, "built")
    if bm["is_qc"] and not os.path.isfile(os.path.join(built, ".qc_relink_v3")):
        if os.path.isfile(os.path.join(built, "kernelcache_d111_18.7.12.bin")) and (
            os.path.isfile(os.path.join(deps_dir, "kc_cache", "17.7.11.bin"))
            or os.path.isfile(os.path.join(raw, "kernelcache_ipadpro2_17.7.11.im4p"))
        ):
            ensure_a10_built_images(deps_dir, a10_host.tool_env({"YIGITZRA1N_A10_DEPS": deps_dir}), board=board)
    ensure_a10_boot_bundle(deps_dir, boot_dir, ecid, board=board)
    iproxy = find_host_bin("iproxy")
    if not iproxy:
        raise SystemExit("[!] iproxy not found")
    env = a10_host.tool_env({"YIGITZRA1N_A10_DEPS": deps_dir})
    hfsplus = os.path.join(deps_dir, "boot_tools", "bin", "hfsplus")

    if stage == 1:
        print_banner(f"Install Step 1/2 — {bm['name']}")
        rd1_dmg = os.path.join(BUILD_DIR, "ygr_a10_stage1_rd.dmg")
        _ensure_valid_ramdisk(rd1_dmg, os.path.join(deps_dir, "raw", "ramdisk15_update.im4p"), hfsplus, "15.0", False, env)
        verify_manifest([rd1_dmg, os.path.join(boot_dir, "preboot.tar")], "A10 install stage 1")
        print("[*] Booting Step 1 ramdisk...", flush=True)
        llb_s1 = os.path.join(boot_dir, "llb.img4")
        s1_cmd = [
            sys.executable, os.path.join(SCRIPT_DIR, "a10_boot.py"),
            "--direct-pongo", "--ramdisk", rd1_dmg, "--ecid", ecid, "--board", board, "--no-overlay",
        ]
        if os.path.isfile(llb_s1):
            s1_cmd += ["--llb", llb_s1]
        _run_a10_boot_with_stale_recovery(s1_cmd, env, deps_dir, boot_dir, ecid, board)
        subprocess.check_call([
            sys.executable, os.path.join(SCRIPT_DIR, "ygr_a10_install.py"),
            "--build-dir", deps_dir,
            "--boot-dir", boot_dir,
            "--ecid", ecid,
            "--board", board,
            "--iproxy", iproxy,
            "--stage1-preboot-only",
        ], env=env)
        return 0

    print_banner(f"Install Step 2/2 — {bm['name']} (iOS 18.7.12)")
    rd_dmg = os.path.join(BUILD_DIR, "ygr_a10_installer_rd.dmg")
    _ensure_valid_ramdisk(rd_dmg, os.path.join(deps_dir, "raw", "ramdisk17_update.im4p"), hfsplus, "17.0", True, env)
    ov_tar = os.path.join(BUILD_DIR, bm["overlay"])
    llb = os.path.join(boot_dir, "llb.img4")
    sep = os.path.join(deps_dir, "raw", "sep-firmware.j171ap.im4p")
    verify_manifest([
        rd_dmg, ov_tar, llb, sep,
        os.path.join(boot_dir, "preboot.tar"),
        os.path.join(boot_dir, "cryptex.tar"),
        os.path.join(deps_dir, "built", "custom_sep.im4p"),
        os.path.join(BUILD_DIR, "ygr_binpack.dmg"),
    ], "A10 install + boot prerequisites")
    print("[*] Booting installer ramdisk...", flush=True)
    _run_a10_boot_with_stale_recovery([
        sys.executable, os.path.join(SCRIPT_DIR, "a10_boot.py"),
        "--llb", llb, "--sep", sep, "--ramdisk", rd_dmg, "--ecid", ecid, "--board", board, "--no-overlay",
    ], env, deps_dir, boot_dir, ecid, board)
    cmd = [
        sys.executable, os.path.join(SCRIPT_DIR, "ygr_a10_install.py"),
        "--build-dir", deps_dir,
        "--boot-dir", boot_dir,
        "--overlay", ov_tar,
        "--board", board,
        "--iproxy", iproxy,
    ]
    subprocess.check_call(cmd, env=env)
    return 0

def _run_a10_boot_with_stale_recovery(cmd: list[str], env: dict[str, str], deps_dir: str, boot_dir: str, ecid: str, board: str) -> None:
    rc = subprocess.call(cmd, env=env)
    if rc == 0:
        return
    if rc == 44:
        dev_nonc = _read_live_or_cached_nonc(boot_dir)
        if dev_nonc:
            print(f"[*] Stale LLB bundle detected — regenerating fresh LLB bundle via TSS for device NONC ({dev_nonc[:12]}...) and retrying boot...", flush=True)
        else:
            print("[*] Stale LLB bundle detected — regenerating fresh LLB bundle via TSS and retrying boot...", flush=True)
        ensure_a10_boot_bundle(deps_dir, boot_dir, ecid, board=board, force_rebuild=True, preserve_im4m=False, apnonce_hex=dev_nonc)
        rc2 = subprocess.call(cmd, env=env)
        if rc2 == 0:
            return
        if rc2 == 44:
            tgt_hint = board_meta(board).get("target_id", "d111_ios18")
            stage1_hint = (
                f" If the device was restored or its Preboot ticket changed, re-run 'yigitzra1n install --target {tgt_hint}'."
                if os.path.isfile(os.path.join(boot_dir, ".stage1_done"))
                else ""
            )
            raise RuntimeError(
                f"Persistent A10 LLB nonce mismatch (rc=44) even after automatic TSS regeneration "
                f"(board={board}, device_nonc={(dev_nonc[:12] + '...') if dev_nonc else 'unavailable'}). "
                f"Boot into stock iOS 15.8.8 once or re-enter clean DFU from Recovery, then retry.{stage1_hint}"
            )
        raise subprocess.CalledProcessError(rc2, cmd)
    raise subprocess.CalledProcessError(rc, cmd)


def cmd_boot(ecid: str, boot_args: str | None, board: str = "d111ap", force: bool = False) -> int:
    bm = board_meta(board)
    print_banner(f"Tethered Boot — {bm['name']} (iOS 18.7.12)")
    deps_dir, boot_dir = ensure_v5_a10_workspace(ecid)
    done_mark = os.path.join(boot_dir, ".install_done")
    if not force and not os.path.isfile(done_mark):
        tgt_hint = bm.get("target_id", "d111_ios18")
        raise SystemExit(
            f"[!] {bm['name']} ({ecid}) has not completed installation yet (missing {done_mark}). "
            f"Run './yigitzra1n.sh install --target {tgt_hint}' first, or pass --force if it was already installed on v6.2.2 or earlier."
        )
    ensure_a10_boot_tools(deps_dir, boot_only=True)
    raw = os.path.join(deps_dir, "raw")
    built = os.path.join(deps_dir, "built")
    if os.path.isfile(os.path.join(raw, bm["dt_in"])) and os.path.isfile(os.path.join(raw, bm["llb_in"])):
        need_qc_relink = bm["is_qc"] and not os.path.isfile(os.path.join(built, ".qc_relink_v3"))
        if need_qc_relink or not (os.path.isfile(os.path.join(built, bm["dt_out"])) and os.path.isfile(os.path.join(built, bm["kc_im4p"])) and os.path.isfile(os.path.join(built, bm["llb_out"]))):
            ensure_a10_built_images(deps_dir, a10_host.tool_env({"YIGITZRA1N_A10_DEPS": deps_dir}), board=board)
    ensure_a10_boot_bundle(deps_dir, boot_dir, ecid, board=board)
    llb = os.path.join(boot_dir, "llb.img4")
    sep = os.path.join(deps_dir, "built", "custom_sep.im4p")
    ygr_bp = os.path.join(BUILD_DIR, "ygr_binpack.dmg")
    verify_manifest([llb, sep, ygr_bp], "A10 boot")
    env = a10_host.tool_env({"YIGITZRA1N_A10_DEPS": deps_dir, "YGR_BINPACK_DMG": ygr_bp})
    cmd = [sys.executable, os.path.join(SCRIPT_DIR, "a10_boot.py"), "--llb", llb, "--sep", sep, "--ecid", ecid, "--board", board]
    if boot_args:
        cmd += ["--boot-args", boot_args]
    _run_a10_boot_with_stale_recovery(cmd, env, deps_dir, boot_dir, ecid, board)
    try:
        done_mark = os.path.join(boot_dir, ".install_done")
        if not os.path.isfile(done_mark):
            with open(done_mark, "w", encoding="utf-8") as df:
                json.dump({"board": board, "ts": int(time.time()), "source": "boot"}, df)
    except Exception:
        pass
    return 0

def cmd_patch(board: str = "d111ap", force: bool = False) -> int:
    import tarfile
    import time
    import zipfile
    import build_overlay_a10 as bo
    scripts_dir = os.path.join(V5_ROOT, "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import usb_ssh

    bm = board_meta(board)
    deps_dir = os.environ.get("YIGITZRA1N_A10_DEPS") or os.path.join(BUILD_DIR, "deps")
    env = a10_host.tool_env({"YIGITZRA1N_A10_DEPS": deps_dir})
    se2_ext = os.path.join(deps_dir, "se2_18", "extracted")
    se2_cb = os.path.join(se2_ext, "System", "Library", "Carrier Bundles", "iPhone")
    se2_country = os.path.join(se2_ext, "System", "Library", "CountryBundles", "iPhone")
    f15_dir = os.path.join(deps_dir, bm["f15_dir"], "files")
    if not os.path.isdir(f15_dir):
        f15_dir = os.path.join(deps_dir, "15files", "files")
    if not os.path.isdir(f15_dir):
        print(f"[*] Local iOS 15 extracts missing for {bm['name']}; running fetch_deps.py 15files...", flush=True)
        subprocess.check_call([sys.executable, os.path.join(SCRIPT_DIR, "fetch_deps.py"), "15files", "--board", board], env=env)
        f15_dir = os.path.join(deps_dir, bm["f15_dir"], "files")
        if not os.path.isdir(f15_dir):
            f15_dir = os.path.join(deps_dir, "15files", "files")
    if not os.path.isdir(se2_cb):
        print(f"[*] Local SE 2 Carrier Bundles missing for {bm['name']}; running fetch_se2_ota.py...", flush=True)
        subprocess.check_call([sys.executable, os.path.join(SCRIPT_DIR, "fetch_se2_ota.py")], env=env)
    if not os.path.isdir(se2_cb):
        raise SystemExit(f"[!] Missing extracted SE 2 Carrier Bundles at {se2_cb}")

    print(f"======================================================================", flush=True)
    print(f"  yigitzra1n :: Live USB Patch — {bm['name']} (iOS 18.7.12, Keep Data)", flush=True)
    print(f"======================================================================", flush=True)

    comp = compile_a10_components()
    comp_dir = comp["dir"]
    model_dir = {"d111ap": "D111", "d11ap": "D11", "d101ap": "D101", "d10ap": "D10"}.get(board.lower(), "D111")
    vp_prefix = "d11" if board.lower().startswith("d11") else "d10"

    with tempfile.TemporaryDirectory(prefix="ygr_a10_patch_") as td:
        stage = os.path.join(td, "root")
        os.makedirs(os.path.join(stage, "usr", "lib"), exist_ok=True)
        os.makedirs(os.path.join(stage, "usr", "local", "libexec"), exist_ok=True)
        os.makedirs(os.path.join(stage, "private", "var", "jb", "usr", "lib", "TweakInject"), exist_ok=True)
        os.makedirs(os.path.join(stage, "System", "Library", "Carrier Bundles"), exist_ok=True)
        os.makedirs(os.path.join(stage, "System", "Library", "CountryBundles"), exist_ok=True)
        os.makedirs(os.path.join(stage, "Library", "Audio", "Tunings"), exist_ok=True)
        os.makedirs(os.path.join(stage, "Applications"), exist_ok=True)

        staged_country = False
        shutil.copytree(se2_cb, os.path.join(stage, "System", "Library", "Carrier Bundles", "iPhone"), symlinks=True)
        if os.path.isdir(se2_country):
            shutil.copytree(se2_country, os.path.join(stage, "System", "Library", "CountryBundles", "iPhone"), symlinks=True)
            staged_country = True
        validator = os.path.join(V5_ROOT, "scripts", "validate_carrier_bundles.py")
        if os.path.isfile(validator):
            subprocess.check_call([sys.executable, validator, "--target-root", stage, "--donor-root", se2_ext, "--no-pri-check"])

        staged_intel_cellular = False
        if not bm["is_qc"]:
            f15_cb = os.path.join(f15_dir, "System", "Library", "Carrier Bundles", "iPhone")
            if os.path.isdir(f15_cb):
                bo.stage_intel_carrier_files(f15_cb, stage)
                staged_intel_cellular = True

        src_tunings = os.path.join(f15_dir, "Library", "Audio", "Tunings", model_dir)
        if not os.path.isdir(src_tunings):
            alt_dir = "D111" if vp_prefix == "d11" else "D101"
            src_tunings = os.path.join(f15_dir, "Library", "Audio", "Tunings", alt_dir)
            if os.path.isdir(src_tunings):
                model_dir = alt_dir
        if os.path.isdir(src_tunings):
            dst_tunings = os.path.join(stage, "Library", "Audio", "Tunings", model_dir)
            shutil.copytree(src_tunings, dst_tunings, symlinks=True)
            n_d79 = bo.generate_d79_tunings(dst_tunings, vp_prefix)
            os.symlink(model_dir, os.path.join(stage, "Library", "Audio", "Tunings", "D79"))
            print(f"[+] Staged {n_d79} d79-* VoiceProcessor tunings ({model_dir})", flush=True)

        for dylib_name in ("libygr_cellular.dylib", "libygr_audiofix.dylib", "libygr_sensors.dylib", "libygr_camera.dylib", "libygr_tipsmodel.dylib", "libyigitzra1n_sb.dylib"):
            src_d = os.path.join(comp_dir, dylib_name)
            if os.path.isfile(src_d):
                dst_d = os.path.join(stage, "usr", "lib", dylib_name)
                shutil.copy2(src_d, dst_d)
                os.chmod(dst_d, 0o755)

        mar_bin = os.path.join(comp_dir, "libygr_motion_ar.dylib")
        mar_pl = os.path.join(SRC_DYLIBS, "libygr_motion_ar.plist")
        if os.path.isfile(mar_bin) and os.path.isfile(mar_pl):
            shutil.copy2(mar_bin, os.path.join(stage, "private", "var", "jb", "usr", "lib", "TweakInject", "libygr_motion_ar.dylib"))
            os.chmod(os.path.join(stage, "private", "var", "jb", "usr", "lib", "TweakInject", "libygr_motion_ar.dylib"), 0o755)
            shutil.copy2(mar_pl, os.path.join(stage, "private", "var", "jb", "usr", "lib", "TweakInject", "libygr_motion_ar.plist"))
            os.chmod(os.path.join(stage, "private", "var", "jb", "usr", "lib", "TweakInject", "libygr_motion_ar.plist"), 0o644)

        gmr_src = os.path.join(comp_dir, "ios16_sshd_launcher")
        if os.path.isfile(gmr_src):
            shutil.copy2(gmr_src, os.path.join(stage, "usr", "local", "libexec", "ios16_sshd_launcher"))
            os.chmod(os.path.join(stage, "usr", "local", "libexec", "ios16_sshd_launcher"), 0o755)

        app_zip = os.path.join(TARGET_DIR, "assets", "yigitzra1n-app.zip")
        if os.path.isfile(app_zip):
            with zipfile.ZipFile(app_zip, "r") as zf:
                zf.extractall(os.path.join(stage, "Applications"))
            for exe in ("yigitzra1n", "yigitzra1n-helper"):
                ep = os.path.join(stage, "Applications", "yigitzra1n.app", exe)
                if os.path.isfile(ep):
                    os.chmod(ep, 0o755)

        tar_path = os.path.join(td, "a10_live_patch.tar")
        def _tar_root_owner(ti):
            ti.uid = 0
            ti.gid = 0
            ti.uname = "root"
            ti.gname = "wheel"
            return ti
        with tarfile.open(tar_path, "w", format=tarfile.PAX_FORMAT) as tf:
            for item in sorted(os.listdir(stage)):
                tf.add(os.path.join(stage, item), arcname=item, filter=_tar_root_owner)

        print("[*] Connecting to booted iPhone 7 / 7 Plus over USB SSH...", flush=True)
        with usb_ssh.open_usb_ssh(host="127.0.0.1", explicit_port=0) as (ssh_host, ssh_port, _pw, ssh_opts):
            remote_path = "export PATH=/cores/binpack/usr/bin:/cores/binpack/bin:/cores/binpack/usr/sbin:/cores/binpack/sbin:/var/jb/usr/bin:/var/jb/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
            rm_dirs = "'/System/Library/Carrier Bundles/iPhone' /Library/Audio/Tunings/D79 /Applications/yigitzra1n.app"
            if staged_country:
                rm_dirs += " '/System/Library/CountryBundles/iPhone'"
            if staged_intel_cellular:
                rm_dirs += " /usr/share/yigitzra1n/cellular"
            extract_cmd = (
                f"{remote_path}; set -e; "
                f"rm -rf {rm_dirs}; "
                f"tar -xf - -C /; "
                f"chown 0:0 / /private /private/var /private/var/root /private/var/root/.ssh 2>/dev/null || true; "
                f"chown -R 0:0 /usr/lib/libygr_*.dylib /usr/lib/libyigitzra1n_sb.dylib /usr/local/libexec/ios16_sshd_launcher /Applications/yigitzra1n.app /Library/Audio/Tunings/{model_dir} '/System/Library/Carrier Bundles/iPhone' '/System/Library/CountryBundles/iPhone' /usr/share/yigitzra1n/cellular /private/var/jb/usr/lib/TweakInject/libygr_motion_ar.dylib /private/var/jb/usr/lib/TweakInject/libygr_motion_ar.plist 2>/dev/null || true; "
                f"chmod 755 /usr/lib/libygr_*.dylib /usr/lib/libyigitzra1n_sb.dylib /usr/local/libexec/ios16_sshd_launcher /Applications/yigitzra1n.app/yigitzra1n /Applications/yigitzra1n.app/yigitzra1n-helper /private/var/jb/usr/lib/TweakInject/libygr_motion_ar.dylib 2>/dev/null || true; "
                f"if [ -f /Applications/Sileo.app/giveMeRoot ]; then chown 0:0 /Applications/Sileo.app/giveMeRoot && chmod 4755 /Applications/Sileo.app/giveMeRoot; fi; "
                f"rm -f /var/wireless/Library/Preferences/com.apple.commcenter.carrier_bundle.plist /var/wireless/Library/Preferences/com.apple.commcenter.country_bundle.plist /var/mobile/Library/Preferences/com.apple.carrier.plist /var/mobile/Library/Preferences/com.apple.operator.plist /tmp/yigitzra1n-ota* 2>/dev/null || true; "
                f"echo A10_PATCH_STREAM_OK"
            )
            print(f"[*] Streaming clean Carrier Bundles, VoLTE, Call Mic & system updates ({os.path.getsize(tar_path) // 1024} KB)...", flush=True)
            with open(tar_path, "rb") as tf_in:
                proc = subprocess.run(["ssh", *ssh_opts, f"root@{ssh_host}", extract_cmd], stdin=tf_in, check=True)
                if proc.returncode != 0:
                    raise SystemExit(proc.returncode)

            ver_file = os.path.join(V5_ROOT, "VERSION")
            ygr_ver = open(ver_file, "r", encoding="utf-8").read().strip() if os.path.isfile(ver_file) else "7.5.4"
            now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            cur_pj = subprocess.run(
                ["ssh", *ssh_opts, f"root@{ssh_host}", f"{remote_path}; cat /usr/local/share/yigitzra1n/patches.json 2>/dev/null || echo '{{}}'"],
                capture_output=True, text=True,
            )
            try:
                pj_obj = json.loads(cur_pj.stdout.strip() or "{}")
                if not isinstance(pj_obj, dict):
                    pj_obj = {}
            except Exception:
                pj_obj = {}
            pj_obj.setdefault("schema", 1)
            pj_obj.setdefault("target", "a10_ios18")
            pj_obj["yigitzra1n_version"] = ygr_ver
            pj_obj["updated_at"] = now_iso
            patches_map = pj_obj.get("patches")
            if not isinstance(patches_map, dict):
                patches_map = {}
                pj_obj["patches"] = patches_map
            for pid, pver in (
                ("a10_volte_carrier_fix", "1.0.0"),
                ("a10_cellular_fix", "1.0.0"),
                ("a10_audio_fix", "1.2.0"),
                ("a10_sensors_fix", "1.2.0"),
                ("a10_motion_ar_fix", "1.1.1"),
                ("a10_gmr_launcher", "1.1.6"),
                ("a10_sb_tweak", ygr_ver),
            ):
                patches_map[pid] = {"version": pver, "updated_at": now_iso}
            pj_bytes = (json.dumps(pj_obj, indent=2, sort_keys=True) + "\n").encode("utf-8")
            subprocess.run(
                ["ssh", *ssh_opts, f"root@{ssh_host}", f"{remote_path}; mkdir -p /usr/local/share/yigitzra1n && cat > /usr/local/share/yigitzra1n/patches.json.tmp && mv /usr/local/share/yigitzra1n/patches.json.tmp /usr/local/share/yigitzra1n/patches.json && chown 0:0 /usr/local/share/yigitzra1n/patches.json && chmod 644 /usr/local/share/yigitzra1n/patches.json"],
                input=pj_bytes, check=True,
            )

            dev_cid_proc = subprocess.run(
                ["ssh", *ssh_opts, f"root@{ssh_host}", f"{remote_path}; cat /usr/local/share/yigitzra1n/client_id 2>/dev/null || true"],
                capture_output=True, text=True,
            )
            dev_cid = (dev_cid_proc.stdout or "").strip().lower()
            if re.fullmatch(r"[0-9a-f]{16,32}", dev_cid):
                host_homes = []
                su_user = os.environ.get("SUDO_USER", "").strip()
                if su_user:
                    host_homes.append(os.path.expanduser(f"~{su_user}"))
                host_homes.append(os.path.expanduser("~"))
                host_tok = ""
                for hh in host_homes:
                    tf_path = os.path.join(hh, ".config", "yigitzra1n", "forum_device_tokens.json")
                    if os.path.isfile(tf_path):
                        try:
                            with open(tf_path, "r", encoding="utf-8") as _ftf:
                                _cand = str(json.load(_ftf).get(dev_cid, "")).strip().lower()
                            if re.fullmatch(r"[0-9a-f]{64}", _cand):
                                host_tok = _cand
                                break
                        except Exception:
                            pass
                if host_tok:
                    tok_bytes = json.dumps({dev_cid: host_tok}, sort_keys=True).encode("utf-8")
                    subprocess.run(
                        ["ssh", *ssh_opts, f"root@{ssh_host}", f"{remote_path}; mkdir -p /usr/local/share/yigitzra1n && cat > /usr/local/share/yigitzra1n/forum_tokens.json.tmp && mv /usr/local/share/yigitzra1n/forum_tokens.json.tmp /usr/local/share/yigitzra1n/forum_tokens.json && chown 0:0 /usr/local/share/yigitzra1n/forum_tokens.json && chmod 600 /usr/local/share/yigitzra1n/forum_tokens.json"],
                        input=tok_bytes, check=True,
                    )

            post_cmd = (
                f"{remote_path}; "
                f"CUR_PROF=$(/Applications/yigitzra1n.app/yigitzra1n-helper status 2>/dev/null | sed -n 's/.*\"a10_profile\"[[:space:]]*:[[:space:]]*\"\\([^\"]*\\)\".*/\\1/p'); "
                f"if [ \"$CUR_PROF\" = \"balanced\" ] || [ \"$CUR_PROF\" = \"ultra\" ]; then /Applications/yigitzra1n.app/yigitzra1n-helper performance \"$CUR_PROF\" 1 >/dev/null 2>&1 || true; fi; "
                f"launchctl bootout system/com.apple.naturallanguaged 2>/dev/null || true; "
                f"killall -9 CommCenter audiomxd mediaserverd locationd Compass Measure SpringBoard yigitzra1n 2>/dev/null || true; "
                f"echo A10_PATCH_POST_OK"
            )
            subprocess.run(["ssh", *ssh_opts, f"root@{ssh_host}", post_cmd], check=True)
    print(f"[+] {bm['name']} patched successfully! VoLTE, call microphone, sensors & yigitzra1n.app are now live.", flush=True)
    return 0

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["doctor", "prepare", "install", "boot", "patch"])
    ap.add_argument("--ecid", default=None)
    ap.add_argument("--boot-args", default=None)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--stage", type=int, choices=[1, 2], default=2)
    ap.add_argument("--board", default="d111ap", choices=["d111ap", "d101ap", "d11ap", "d10ap"])
    args = ap.parse_args()
    if args.cmd == "doctor":
        return cmd_doctor(board=args.board)
    if args.cmd == "patch":
        return cmd_patch(board=args.board, force=args.force)
    ecid = resolve_ecid(args.ecid, required=(args.cmd != "prepare"), board=args.board)
    if args.cmd == "prepare":
        return cmd_prepare(ecid, force_overlay=args.force, board=args.board)
    if args.cmd == "install":
        return cmd_install(ecid, stage=args.stage, board=args.board)
    return cmd_boot(ecid, args.boot_args, board=args.board, force=args.force)

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except subprocess.CalledProcessError as exc:
        cmd_str = " ".join(str(x) for x in exc.cmd) if isinstance(exc.cmd, (list, tuple)) else str(exc.cmd)
        sys.stderr.write(f"[!] Subprocess failed (rc={exc.returncode}): {cmd_str}\n")
        out_txt = exc.stdout if exc.stdout is not None else exc.output
        if isinstance(out_txt, bytes):
            out_txt = out_txt.decode("utf-8", errors="replace")
        err_txt = exc.stderr
        if isinstance(err_txt, bytes):
            err_txt = err_txt.decode("utf-8", errors="replace")
        if out_txt and out_txt.strip():
            sys.stderr.write(f"--- stdout ---\n{out_txt.rstrip()}\n")
        if err_txt and err_txt.strip():
            sys.stderr.write(f"--- stderr ---\n{err_txt.rstrip()}\n")
        raise SystemExit(exc.returncode or 1)
    except KeyboardInterrupt:
        raise SystemExit(130)

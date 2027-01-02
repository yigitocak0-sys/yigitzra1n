#!/usr/bin/env python3
"""yigitzra1n iOS 26.7.5 (23H250) A10 Intel Pipeline (`prepare`, `doctor`, `install`, `boot`).

100% dynamic pipeline following targets/d111_ios18/tools/a10_pipeline.py:
- Local IPSW extraction + `ipsw fw aea` decryption (fetch_deps_ios26.py)
- Dynamic tvOS 26.6.1 T8010 kernel relinking + verification (gen_bindings_ios26, build_kernel_a10_ios26, verify_kernel_ios26)
- Dynamic DeviceTree build (build_dt_a10_ios26.py)
- Reuse of yigitzra1n SEP, LLB, binpack, and installer ramdisk builders
- APFS CoW DMG cloning + parallel arm64e->arm64 retargeting for root/app + DSC retargeting for os
- Strict verify_arm64_clean.py gate across root.dmg, os.dmg, app.dmg
- Dynamic overlay tar assembly + strict `./var/` symlink guard
- Full JSON prepare report at build/d111_ios26/prepare_report_<board>.json
"""
from __future__ import annotations

import argparse
import atexit
import hashlib
import json
import os
import plistlib
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path
from typing import Optional

REPO_ROOT = Path(__file__).resolve().parents[3]
TOOLS_26 = REPO_ROOT / "targets" / "d111_ios26" / "tools"
TOOLS_18 = REPO_ROOT / "targets" / "d111_ios18" / "tools"
if str(TOOLS_18) not in sys.path:
    sys.path.insert(0, str(TOOLS_18))
import a10_host

DEPS_DIR = Path(os.environ.get("YIGITZRA1N_IOS26_DEPS", str(REPO_ROOT / "deps_ios26")))
BUILD_DIR = REPO_ROOT / "build" / "d111_ios26"
IOS18_BUILD_DIR = REPO_ROOT / "build" / "d111_ios18"
BUILT_DIR = BUILD_DIR / "deps" / "built"
IMG26_OUT = BUILD_DIR / "26images"
RAW_DIR = DEPS_DIR / "raw"
RAW_IMG26 = DEPS_DIR / "26images"
CRYPTEX_META_FILES = (
    "app.dmg.root_hash",
    "app.dmg.trustcache",
    "os.dmg.root_hash",
    "os.dmg.trustcache",
)
DEFAULT_IPSW_DIR = str(REPO_ROOT / "ipsw")
MIN_FREE_GB_MAC = 50
MIN_FREE_GB_LINUX_CACHED = 18
MIN_FREE_GB_LINUX_REPACK = 26
MIN_FREE_GB = MIN_FREE_GB_LINUX_CACHED if a10_host.IS_LINUX else MIN_FREE_GB_MAC

IMAGE_STAMPS: dict[str, str] = {
    "root.dmg": "23H250-root-v1\n",
    "os.dmg": "23H250-quartzcore-mg-a10-v2\n",
    "app.dmg": "23H250-app-v1\n",
}
IMAGE_MIN_BYTES: dict[str, int] = {
    "root.dmg": 4 * 1024 ** 3,
    "os.dmg": 3 * 1024 ** 3,
    "app.dmg": 10 * 1024 ** 2,
}
OVERLAY_MIN_BYTES = 100 * 1024 ** 2
QC_STAMP_NAME = ".qc_relink_v3"
SUPPORTED_BOARDS = ("d111ap", "d101ap", "d11ap", "d10ap")

_ACTIVE_MOUNTS: list[str] = []
_SIGNAL_HANDLERS_INSTALLED = False


def board_meta(board: str) -> dict[str, str]:
    b = (board or "").strip().lower()
    table = {
        "d111ap": {
            "board": "d111ap",
            "board_upper": "D111AP",
            "target_id": "d111_ios26",
            "name": "iPhone 7 Plus Intel (iOS 26.7.5 Beta)",
            "short_name": "iPhone 7 Plus",
            "family": "d11",
            "is_qc": "",
            "bdid": "0x0e",
            "prod": "iPhone9,4",
            "manifest": "BuildManifest_iphone7p_15.8.8.plist",
            "dt_in": "dt_15.8.8_d111ap.im4p",
            "dt_out": "devicetree.d111ap.bin",
            "dt_im4p": "devicetree.d111ap.im4p",
            "kc_im4p": "kernelcache_d111_26.7.5.im4p",
            "llb_in": "LLB.d11.im4p",
            "llb_out": "llb_d11.bin",
            "f15_dir": "15files_d111",
            "overlay": "ygr_overlay_d111ap.tar",
            "overlay_short": "ygr_overlay_d111.tar",
            "rd15": "rd15_d111.dmg",
        },
        "d101ap": {
            "board": "d101ap",
            "board_upper": "D101AP",
            "target_id": "d101_ios26",
            "name": "iPhone 7 Intel (iOS 26.7.5 Beta)",
            "short_name": "iPhone 7",
            "family": "d10",
            "is_qc": "",
            "bdid": "0x0c",
            "prod": "iPhone9,3",
            "manifest": "BuildManifest_iphone7_15.8.8.plist",
            "dt_in": "dt_15.8.8_d101ap.im4p",
            "dt_out": "devicetree.d101ap.bin",
            "dt_im4p": "devicetree.d101ap.im4p",
            "kc_im4p": "kernelcache_d111_26.7.5.im4p",
            "llb_in": "LLB.d10.im4p",
            "llb_out": "llb_d10.bin",
            "f15_dir": "15files_d101",
            "overlay": "ygr_overlay_d101ap.tar",
            "overlay_short": "ygr_overlay_d101.tar",
            "rd15": "rd15_d101.dmg",
        },
        "d11ap": {
            "board": "d11ap",
            "board_upper": "D11AP",
            "target_id": "d11_ios26",
            "name": "iPhone 7 Plus Qualcomm (iOS 26.7.5 Beta)",
            "short_name": "iPhone 7 Plus",
            "family": "d11",
            "is_qc": "1",
            "bdid": "0x0a",
            "prod": "iPhone9,2",
            "manifest": "BuildManifest_iphone7p_15.8.8.plist",
            "dt_in": "dt_15.8.8_d11ap.im4p",
            "dt_out": "devicetree.d11ap.bin",
            "dt_im4p": "devicetree.d11ap.im4p",
            "kc_im4p": "kernelcache_d11_qc_26.7.5.im4p",
            "llb_in": "LLB.d11.im4p",
            "llb_out": "llb_d11.bin",
            "f15_dir": "15files_d11",
            "overlay": "ygr_overlay_d11ap.tar",
            "overlay_short": "ygr_overlay_d11.tar",
            "rd15": "rd15_d111.dmg",
        },
        "d10ap": {
            "board": "d10ap",
            "board_upper": "D10AP",
            "target_id": "d10_ios26",
            "name": "iPhone 7 Qualcomm (iOS 26.7.5 Beta)",
            "short_name": "iPhone 7",
            "family": "d10",
            "is_qc": "1",
            "bdid": "0x08",
            "prod": "iPhone9,1",
            "manifest": "BuildManifest_iphone7_15.8.8.plist",
            "dt_in": "dt_15.8.8_d10ap.im4p",
            "dt_out": "devicetree.d10ap.bin",
            "dt_im4p": "devicetree.d10ap.im4p",
            "kc_im4p": "kernelcache_d11_qc_26.7.5.im4p",
            "llb_in": "LLB.d10.im4p",
            "llb_out": "llb_d10.bin",
            "f15_dir": "15files_d10",
            "overlay": "ygr_overlay_d10ap.tar",
            "overlay_short": "ygr_overlay_d10.tar",
            "rd15": "rd15_d101.dmg",
        },
    }
    if b not in table:
        raise SystemExit(
            f"[!] Unsupported iOS 26.7.5 board {board!r}. "
            "Supported boards: d111ap (d111_ios26), d101ap (d101_ios26), "
            "d11ap (d11_ios26), d10ap (d10_ios26)."
        )
    return table[b]


def _valid_file(path: Path, min_bytes: int = 1) -> bool:
    try:
        return path.is_file() and path.stat().st_size >= min_bytes
    except OSError:
        return False


def _atomic_copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".{dst.name}.tmp")
    try:
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
    finally:
        if tmp.exists():
            tmp.unlink()


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def _ensure_overlay_symlink(board: str, overlay_tar: Path) -> Path:
    bm = board_meta(board)
    short_link = overlay_tar.parent / bm["overlay_short"]
    if short_link == overlay_tar:
        return short_link
    if short_link.is_symlink() or short_link.exists():
        if short_link.is_symlink() and os.readlink(short_link) == overlay_tar.name:
            return short_link
        short_link.unlink()
    os.symlink(overlay_tar.name, short_link)
    return short_link


def _overlay_stamp_path(board: str) -> Path:
    return BUILD_DIR / f".overlay_{board}.stamp.json"


def _compute_overlay_fingerprint(board: str, perf_profile: str, root_stamp: str) -> dict:
    key_sources = (
        TOOLS_26 / "build_overlay_a10_ios26.py",
        TOOLS_26 / "a10_overlay_bins_ios26.py",
        TOOLS_26 / "a10_overlay_plists_ios26.py",
        TOOLS_26 / "a10_perf_opt_ios26.py",
        TOOLS_26 / "ygr_inject_dylibs_26.py",
        TOOLS_26 / "ygr_patch_mobileactivationd_26.py",
        TOOLS_26 / "inject_sb_ccfix.py",
    )
    src_state: dict[str, list[int]] = {}
    for sp in key_sources:
        if sp.is_file():
            st = sp.stat()
            src_state[sp.name] = [int(st.st_mtime), int(st.st_size)]
    return {
        "board": board,
        "perf_profile": perf_profile,
        "root_stamp": root_stamp,
        "sources": src_state,
    }


def _overlay_is_current(board: str, overlay_tar: Path, perf_profile: str) -> bool:
    if not _valid_file(overlay_tar, OVERLAY_MIN_BYTES):
        return False
    sp = _overlay_stamp_path(board)
    if not sp.is_file():
        return False
    root_stamp_p = IMG26_OUT / ".root.dmg.retargeted"
    root_stamp = root_stamp_p.read_text(encoding="utf-8", errors="ignore") if root_stamp_p.is_file() else ""
    try:
        saved = json.loads(sp.read_text(encoding="utf-8"))
        want = _compute_overlay_fingerprint(board, perf_profile, root_stamp)
        if saved.get("overlay_size") != overlay_tar.stat().st_size:
            return False
        for k, v in want.items():
            if saved.get(k) != v:
                return False
        return tarfile.is_tarfile(str(overlay_tar))
    except Exception:
        return False


def _write_overlay_stamp(board: str, overlay_tar: Path, perf_profile: str) -> None:
    root_stamp_p = IMG26_OUT / ".root.dmg.retargeted"
    root_stamp = root_stamp_p.read_text(encoding="utf-8", errors="ignore") if root_stamp_p.is_file() else ""
    data = _compute_overlay_fingerprint(board, perf_profile, root_stamp)
    data["overlay_size"] = overlay_tar.stat().st_size
    data["ts"] = int(time.time())
    _atomic_write_text(_overlay_stamp_path(board), json.dumps(data, indent=2) + "\n")


def _cleanup_active_mounts() -> None:
    while _ACTIVE_MOUNTS:
        dev = _ACTIVE_MOUNTS.pop()
        subprocess.run(["hdiutil", "detach", "-force", dev], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _install_mount_signal_handlers() -> None:
    global _SIGNAL_HANDLERS_INSTALLED
    if _SIGNAL_HANDLERS_INSTALLED or a10_host.IS_LINUX:
        return
    _SIGNAL_HANDLERS_INSTALLED = True
    atexit.register(_cleanup_active_mounts)

    def _on_sig(signum, _frame):
        _cleanup_active_mounts()
        raise SystemExit(128 + signum)

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _on_sig)
        except Exception:
            pass


def _curl_download(url: str, dst: Path, executable: bool = False) -> None:
    if _valid_file(dst, 1):
        if executable:
            os.chmod(dst, 0o755)
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".{dst.name}.tmp")
    base_cmd = [
        "curl", "-fsSL",
        "--connect-timeout", "25",
        "--max-time", "300",
        "--speed-limit", "4096",
        "--speed-time", "45",
        "--retry", "3",
        "--retry-delay", "2",
    ]
    attempts = [base_cmd + ["-o", str(tmp), url], base_cmd + ["-4", "-o", str(tmp), url]]
    last_exc: Optional[Exception] = None
    for idx, cmd in enumerate(attempts):
        try:
            subprocess.check_call(cmd)
            if not _valid_file(tmp, 1):
                raise RuntimeError(f"Downloaded empty file from {url}")
            os.replace(tmp, dst)
            if executable:
                os.chmod(dst, 0o755)
            return
        except subprocess.CalledProcessError as exc:
            last_exc = exc
            if tmp.exists():
                tmp.unlink()
            if exc.returncode == 6 and idx == 0:
                print(f"  [!] DNS lookup failed for {dst.name} (curl rc=6) — retrying with IPv4 (-4)...", flush=True)
                continue
            break
        except Exception as exc:
            last_exc = exc
            if tmp.exists():
                tmp.unlink()
            break
    raise RuntimeError(f"Download failed for {dst.name} ({url}): {last_exc}")


def _run(cmd: list[str], cwd: Optional[Path] = None, env: Optional[dict] = None) -> None:
    print(f"[RUN] {' '.join(cmd)}", flush=True)
    subprocess.check_call(cmd, cwd=str(cwd or REPO_ROOT), env=env)


def _existing_anchor(path: Path) -> Path:
    cur = path
    while not cur.exists() and cur != cur.parent:
        cur = cur.parent
    return cur if cur.exists() else REPO_ROOT


def _free_gb_at(path: Path) -> tuple[float, float, Path]:
    anchor = _existing_anchor(path)
    st = os.statvfs(str(anchor))
    free_gb = (st.f_bavail * st.f_frsize) / (1024 ** 3)
    total_gb = (st.f_blocks * st.f_frsize) / (1024 ** 3)
    return free_gb, total_gb, anchor


def _log_disk(label: str, path: Optional[Path] = None) -> float:
    target = path if path is not None else BUILD_DIR
    free_gb, total_gb, anchor = _free_gb_at(target)
    print(f"[DISK] {label}: {free_gb:.1f} / {total_gb:.1f} GiB free at {anchor}", flush=True)
    return free_gb


def _required_free_gb(force: bool = False) -> tuple[float, float]:
    """Compute realistic (build_req_gb, deps_req_gb) by subtracting already-cached artifacts.

    When BUILD_DIR and DEPS_DIR share a filesystem, callers sum or take the combined need.
    """
    root_done = (not force) and _image_current(IMG26_OUT / "root.dmg", IMG26_OUT / ".root.dmg.retargeted")
    os_done = (not force) and _image_current(IMG26_OUT / "os.dmg", IMG26_OUT / ".os.dmg.retargeted")
    app_done = (not force) and _image_current(IMG26_OUT / "app.dmg", IMG26_OUT / ".app.dmg.retargeted")
    raw_root_ok = _valid_file(RAW_IMG26 / "root.dmg", 2 * 1024 ** 3)
    raw_os_ok = _valid_file(RAW_IMG26 / "os.dmg", 1 * 1024 ** 3)
    raw_app_ok = _valid_file(RAW_IMG26 / "app.dmg", 10 * 1024 ** 2)

    deps_need = 0.0
    if not root_done and not raw_root_ok:
        deps_need += 8.0
    if not os_done and not raw_os_ok:
        deps_need += 5.5
    if not app_done and not raw_app_ok:
        deps_need += 0.5
    if not (DEPS_DIR / "se2_26" / ".complete").is_file():
        deps_need += 1.5
    if not (DEPS_DIR / "a10_18_donors" / ".complete").is_file():
        deps_need += 1.5

    if a10_host.IS_LINUX:
        # Base workspace (overlay tar, ramdisks, kernel, DT, temp staging)
        build_need = 4.0
        if not root_done:
            build_need += 10.0
        if not os_done:
            build_need += 7.0
        if not app_done:
            build_need += 0.5
        build_need = max(6.0, min(build_need, float(MIN_FREE_GB_LINUX_REPACK)))
    else:
        # macOS uses APFS CoW clones for DMG copies, so incremental/cached builds need far less than 50 GiB.
        build_need = 5.0
        if not root_done:
            build_need += 9.0
        if not os_done:
            build_need += 6.0
        if not app_done:
            build_need += 0.5
        build_need = max(8.0, min(build_need, 34.0))

    return round(build_need, 1), round(deps_need, 1)


def _check_disk(min_free_gb: Optional[float] = None, force: bool = False) -> float:
    build_anchor = _existing_anchor(BUILD_DIR)
    deps_anchor = _existing_anchor(DEPS_DIR)
    same_fs = False
    try:
        same_fs = os.stat(build_anchor).st_dev == os.stat(deps_anchor).st_dev
    except OSError:
        same_fs = True

    if min_free_gb is not None:
        req_gb = float(min_free_gb)
        free_gb = _log_disk("check", BUILD_DIR)
        if free_gb < req_gb:
            raise RuntimeError(f"Insufficient free space: {free_gb:.1f} GiB < {req_gb:.0f} GiB required")
        return free_gb

    build_req, deps_req = _required_free_gb(force=force)
    if same_fs:
        total_req = min(
            build_req + deps_req,
            34.0 if not a10_host.IS_LINUX else 32.0,
        )
        free_gb = _log_disk("check", BUILD_DIR)
        if free_gb < total_req:
            raise RuntimeError(
                f"Insufficient free space at {build_anchor}: {free_gb:.1f} GiB < {total_req:.1f} GiB required "
                f"(build={build_req:.1f} GiB, deps={deps_req:.1f} GiB)"
            )
        return free_gb

    free_build = _log_disk("check-build", BUILD_DIR)
    if free_build < build_req:
        raise RuntimeError(
            f"Insufficient free space on build volume {build_anchor}: {free_build:.1f} GiB < {build_req:.1f} GiB required"
        )
    if deps_req > 0.0:
        free_deps = _log_disk("check-deps", DEPS_DIR)
        if free_deps < deps_req:
            raise RuntimeError(
                f"Insufficient free space on deps volume {deps_anchor}: {free_deps:.1f} GiB < {deps_req:.1f} GiB required"
            )
    return free_build


def _is_udif_dmg(path: Path) -> bool:
    sz = path.stat().st_size
    if sz < 512:
        return False
    with open(path, "rb") as f:
        f.seek(sz - 512)
        return f.read(4) == b"koly"


def _estimate_apfs_mb(work_tree: Path, extra_mb: int) -> int:
    total_bytes = 0
    entry_count = 0
    for cur, dnames, fnames in os.walk(work_tree):
        entry_count += len(dnames) + len(fnames)
        for fn in fnames:
            fp = os.path.join(cur, fn)
            try:
                if not os.path.islink(fp):
                    total_bytes += os.path.getsize(fp)
            except OSError:
                pass
    overhead = entry_count * 4096 + max(64, extra_mb) * 1024 * 1024
    # Add 12% APFS extent/btree metadata margin on top of raw bytes + requested headroom.
    est_bytes = int(total_bytes * 1.12) + overhead
    size_mb = max(128, (est_bytes + (1024 * 1024 - 1)) // (1024 * 1024))
    return size_mb


def _linux_ensure_tree_accessible(work_tree: Path) -> list[tuple[str, int]]:
    """Ensure non-root Linux tools (retarget, verify, apfs-tool addall, rmtree)
    can read/traverse Apple APFS trees that contain mode 0000 files (e.g. /.file)
    or 0555 dirs (e.g. /dev). Returns [(apfs_rel_path, orig_perm_bits), ...]."""
    adjusted: list[tuple[str, int]] = []
    for dirpath, dirnames, filenames in os.walk(work_tree, topdown=True, followlinks=False):
        dp = Path(dirpath)
        try:
            st = dp.lstat()
            if stat.S_ISDIR(st.st_mode):
                perm = stat.S_IMODE(st.st_mode)
                if (perm & 0o700) != 0o700:
                    os.chmod(dp, perm | 0o700)
                    rel = dp.relative_to(work_tree).as_posix()
                    adjusted.append(("/" if rel == "." else f"/{rel}", perm))
        except OSError:
            pass
        for name in filenames:
            fp = dp / name
            try:
                st = fp.lstat()
                if stat.S_ISREG(st.st_mode):
                    perm = stat.S_IMODE(st.st_mode)
                    if (perm & 0o600) != 0o600:
                        os.chmod(fp, perm | 0o600)
                        rel = fp.relative_to(work_tree).as_posix()
                        adjusted.append((f"/{rel}", perm))
            except OSError:
                pass
    return adjusted


def _fast_rmtree(path: Path) -> None:
    if not path.exists():
        return
    if a10_host.IS_LINUX and shutil.which("rm"):
        r = subprocess.run(["rm", "-rf", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if r.returncode == 0 and not path.exists():
            return
    shutil.rmtree(path, ignore_errors=True)


_ROOT_TARGETED_SKIP_EXTS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".heic", ".heif", ".icns", ".svg", ".svgz",
    ".pdf", ".bmp", ".tif", ".tiff", ".ico", ".strings", ".stringsdict", ".nib",
    ".ttf", ".otf", ".ttc", ".woff", ".woff2",
    ".json", ".xml", ".html", ".htm", ".css", ".js", ".mjs", ".txt", ".md", ".rtf",
    ".csv", ".tsv", ".yaml", ".yml", ".ini", ".cfg", ".conf", ".log",
    ".pem", ".cer", ".crt", ".der", ".p12", ".mobileprovision", ".entitlements", ".pkginfo",
    ".caf", ".aif", ".aiff", ".wav", ".mp3", ".m4a", ".m4r", ".aac", ".ogg", ".flac",
    ".mov", ".mp4", ".m4v", ".mkv",
    ".gz", ".bz2", ".xz", ".zip", ".tar", ".zst", ".lzma", ".7z",
    ".dat", ".db", ".sqlite", ".sqlite3", ".sql", ".mom", ".omo", ".cdm", ".lut", ".icc", ".icm", ".cube",
    ".metallib", ".mtl", ".metal", ".glsl", ".vsh", ".fsh", ".spv",
    ".weights", ".net", ".shape", ".espresso", ".raw", ".map", ".idx",
    ".trie", ".lex", ".lm", ".fst", ".dict", ".pak", ".kbd", ".rule", ".phone", ".g2p",
    ".py", ".pyc", ".sh", ".h", ".hpp", ".c", ".m", ".mm", ".swift", ".modulemap", ".tbd", ".apinotes", ".d", ".a",
}

_BUNDLE_EXEC_SUFFIXES = (".framework", ".bundle", ".app", ".appex", ".xpc", ".plugin", ".driver", ".dext")


def _build_root_overlay_exact_set() -> set[str]:
    """Exact root.dmg paths required by a10_overlay_plists_ios26 + a10_perf_opt_ios26 + build_overlay_a10_ios26."""
    exact: set[str] = {
        "System/Library/CoreServices/SpringBoard.app/SpringBoard",
        "usr/libexec/mobileactivationd",
        "usr/libexec/audiomxd",
        "usr/libexec/locationd",
        "usr/libexec/tipsd",
        "System/Library/Frameworks/CoreTelephony.framework/Support/CommCenter",
        "System/Library/LaunchDaemons/com.apple.biometrickitd.plist",
        "System/Library/FeatureFlags/Domain/VirtualAudio.plist",
        "System/Library/FeatureFlags/Domain/MessageProtection.plist",
        "System/Library/PrivateFrameworks/SettingsCellularUI.framework/Cellular.loctable",
        "System/Library/PrivateFrameworks/SettingsCellularUI.framework/Aries.loctable",
        "System/Library/PrivateFrameworks/SettingsCellularUI.framework/VONR-D63.loctable",
        "System/Library/PreferenceBundles/CarrierSettings.bundle/Carrier.loctable",
        "System/Library/PrivateFrameworks/SIMSetupSupport.framework/Localizable.loctable",
        "Applications/SIMSetupUIService.app/Localizable.loctable",
        "System/Library/LocationBundles/Oos.bundle/InfoPlist.loctable",
        "System/Library/LocationBundles/WifiCalling.bundle/InfoPlist.loctable",
        "System/Library/LocationBundles/Wea.bundle/InfoPlist.loctable",
        "System/Library/PreferenceBundles/AirPortSettings.bundle/AirPort.loctable",
        "System/Library/PreferenceBundles/VPNPreferences.bundle/MobileVPN.loctable",
        "System/Library/PreferenceBundles/KeyboardSettings.bundle/Keyboard.loctable",
        "System/Library/PreferenceBundles/KeyboardSettings.bundle/Preferences_hwr.loctable",
        "System/Library/PreferenceBundles/AccountSettings/DAVSettings.bundle/DAVAdvancedSetup.loctable",
        "System/Library/PreferenceBundles/AccountSettings/LDAPSettings.bundle/LDAPAccountSetup.loctable",
        "System/Library/PrivateFrameworks/WirelessDiagnostics.framework/InfoPlist.loctable",
        "System/Library/PreferenceBundles/CallingLineIdRestrictionTelephonySettings.bundle/CallingLineIdRestriction.loctable",
        "System/Library/PrivateFrameworks/TelephonyPreferences.framework/SubscriptionLabel.loctable",
        "System/Library/PrivateFrameworks/SettingsCellularUI.framework/Assets.car",
        "System/Library/PrivateFrameworks/PreferencesUI.framework/Assets.car",
        "System/Library/PrivateFrameworks/Preferences.framework/Assets.car",
        "System/Library/PrivateFrameworks/TelephonyUI.framework/Assets.car",
    }
    donor_tags = ("J317", "J320", "J171", "J172")
    model_tags = ("D101", "D111", "D10", "D11")
    for tag in donor_tags:
        exact.add(f"System/Library/PrivateFrameworks/CMCapture.framework/{tag}/AVCaptureSession.plist")
        exact.add(f"System/Library/PrivateFrameworks/CMCapture.framework/{tag}/CameraSetup.plist")
        exact.add(f"System/Library/PrivateFrameworks/ACTFramework.framework/{tag}/firebreak-Configuration.plist")
        exact.add(f"System/Library/ThermalMonitor/{tag}AP-Info.plist")
        exact.add(f"System/Library/LaunchDaemons/com.apple.jetsamproperties.{tag}.plist")
        for kind in ("Default", "Pencil", "Touch"):
            exact.add(f"System/Library/EventTimingProfiles/{tag}.{kind}.plist")
    for mtag in model_tags:
        exact.add(f"System/Library/ThermalMonitor/{mtag}AP-Info.plist")
        exact.add(f"System/Library/LaunchDaemons/com.apple.jetsamproperties.{mtag}.plist")
    policy_path = REPO_ROOT / "src" / "yigitzra1n_app" / "a10_perf_policy.json"
    if policy_path.is_file():
        try:
            policy = json.loads(policy_path.read_text(encoding="utf-8"))
            for tier in ("balanced", "ultra"):
                for label in policy.get(tier, {}):
                    exact.add(f"System/Library/LaunchDaemons/{label}.plist")
        except Exception:
            pass
    return exact


def _is_bundle_executable_path(rel: str, base: str) -> bool:
    parent = os.path.basename(os.path.dirname(rel))
    if not parent:
        return False
    for sfx in _BUNDLE_EXEC_SUFFIXES:
        if parent.endswith(sfx):
            return parent[: -len(sfx)] == base
    return False


def _linux_extract_root_targeted(apfs_tool: str, src_dmg: Path, work_tree: Path, env: dict[str, str]) -> Optional[list[tuple[str, int]]]:
    """Fast Linux targeted extraction for unsealed raw root.dmg using apfs-tool inventory +
    parallel extractfiles. Extracts 100% of Mach-O candidates and exact overlay inputs
    (~10-15k files instead of 230k), cutting extraction + rmtree dramatically. Returns None on fallback."""
    if _is_udif_dmg(src_dmg):
        return None
    if work_tree.exists():
        _linux_ensure_tree_accessible(work_tree)
        _fast_rmtree(work_tree)
    work_tree.mkdir(parents=True, exist_ok=True)
    inv_json = work_tree.parent / ".inv_root.json"
    overlay_exact = _build_root_overlay_exact_set()
    try:
        t0 = time.time()
        r_inv = subprocess.run(
            [apfs_tool, str(src_dmg), "-q", "inventory", str(inv_json), "--metadata-only"],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        if r_inv.returncode != 0 or not inv_json.is_file():
            return None
        inv = json.loads(inv_json.read_text(encoding="utf-8"))
        req: list[dict[str, Any]] = []
        made_dirs: set[str] = set()
        work_str = str(work_tree)
        for node in inv.get("nodes", []):
            if "content" not in node:
                continue
            nid = node["id"]
            content = node.get("content")
            sz = int(content.get("size", 0)) if isinstance(content, dict) else 0
            for p in node.get("paths", []):
                rel = p.lstrip("/")
                if not rel or rel == ".file":
                    continue
                base = os.path.basename(rel)
                _, ext = os.path.splitext(base.lower())
                want = False
                if rel in overlay_exact:
                    want = True
                elif (
                    sz >= 32
                    and base not in ("CodeResources", "PkgInfo")
                    and "/_CodeSignature/" not in rel
                    and (
                        _is_bundle_executable_path(rel, base)
                        or (ext not in _ROOT_TARGETED_SKIP_EXTS and ".lproj/" not in rel)
                    )
                ):
                    want = True
                if want:
                    d = os.path.dirname(os.path.join(work_str, rel))
                    if d and d not in made_dirs:
                        os.makedirs(d, exist_ok=True)
                        made_dirs.add(d)
                    req.append({"id": nid, "path": rel})
        del inv
        inv_json.unlink(missing_ok=True)
        if not req:
            return None

        import concurrent.futures as _cf
        workers = min(6, max(2, os.cpu_count() or 4))
        chunk = max(1500, (len(req) + workers - 1) // workers)
        batches = [req[i : i + chunk] for i in range(0, len(req), chunk)]

        def _extract_batch(idx_items: tuple[int, list[dict[str, Any]]]) -> None:
            bidx, items = idx_items
            req_p = work_tree.parent / f".req_root_{bidx}.json"
            try:
                req_p.write_text(json.dumps({"files": items}), encoding="utf-8")
                subprocess.check_call(
                    [apfs_tool, str(src_dmg), "-q", "extractfiles", str(work_tree), "--request", str(req_p)],
                    env=env,
                    stdout=subprocess.DEVNULL,
                )
            finally:
                req_p.unlink(missing_ok=True)

        with _cf.ThreadPoolExecutor(max_workers=workers) as ex:
            for fut in [ex.submit(_extract_batch, (bi, b)) for bi, b in enumerate(batches)]:
                fut.result()
        adj = _linux_ensure_tree_accessible(work_tree)
        print(
            f"[*] Linux targeted extract ({src_dmg.name}): {len(req)} files in {time.time() - t0:.1f}s ({workers} workers)",
            flush=True,
        )
        return adj
    except Exception as exc:
        print(f"[!] Targeted extract fallback to extractall ({src_dmg.name}): {exc}", flush=True)
        return None
    finally:
        inv_json.unlink(missing_ok=True)


def _linux_extract_apfs(apfs_tool: str, src_dmg: Path, work_tree: Path, manifest: Optional[Path], env: dict[str, str]) -> list[tuple[str, int]]:
    if work_tree.exists():
        _linux_ensure_tree_accessible(work_tree)
        _fast_rmtree(work_tree)
    work_tree.mkdir(parents=True, exist_ok=True)
    raw_src = src_dmg
    tmp_raw: Optional[Path] = None
    try:
        if _is_udif_dmg(src_dmg):
            dmg_bin = a10_host.find_host_bin("dmg")
            if not dmg_bin:
                raise RuntimeError("Missing dmg tool in tools/host_bin/linux-x86_64")
            tmp_raw = work_tree.parent / f".raw_{src_dmg.stem}.apfs"
            if tmp_raw.exists():
                tmp_raw.unlink()
            _run([dmg_bin, "extract", str(src_dmg), str(tmp_raw)], env=env)
            raw_src = tmp_raw
        # Sealed/snapshot Apple APFS volumes reject `--manifest`; use plain POSIX extractall / <tree>.
        _run([apfs_tool, str(raw_src), "-q", "extractall", "/", str(work_tree)], env=env)
        return _linux_ensure_tree_accessible(work_tree)
    finally:
        if tmp_raw is not None and tmp_raw.exists():
            tmp_raw.unlink()


def _snapshot_tree_meta(work_tree: Path) -> dict[str, tuple[bool, int, int, int, str]]:
    """Fast os.scandir snapshot of {rel_posix: (is_link, st_ino, st_mtime_ns, st_size, link_target)}."""
    snap: dict[str, tuple[bool, int, int, int, str]] = {}
    root_str = str(work_tree)
    prefix_len = len(root_str) + 1

    def _walk(dpath: str) -> None:
        try:
            it = os.scandir(dpath)
        except OSError:
            return
        with it:
            for entry in it:
                ep = entry.path
                rel = ep[prefix_len:].replace(os.sep, "/")
                try:
                    if entry.is_symlink():
                        st = entry.stat(follow_symlinks=False)
                        snap[rel] = (True, st.st_ino, st.st_mtime_ns, st.st_size, os.readlink(ep))
                    elif entry.is_dir(follow_symlinks=False):
                        _walk(ep)
                    elif entry.is_file(follow_symlinks=False):
                        st = entry.stat(follow_symlinks=False)
                        snap[rel] = (False, st.st_ino, st.st_mtime_ns, st.st_size, "")
                except OSError:
                    pass

    _walk(root_str)
    return snap


def _build_delta_tree(
    work_tree: Path,
    snap_before: dict[str, tuple[bool, int, int, int, str]],
    delta_dir: Path,
) -> tuple[int, int, list[str]]:
    """Hardlink/symlink only newly created or modified files from work_tree into delta_dir.
    Returns (changed_count, changed_bytes, deleted_rel_paths)."""
    if delta_dir.exists():
        shutil.rmtree(delta_dir)
    delta_dir.mkdir(parents=True, exist_ok=True)

    root_str = str(work_tree)
    prefix_len = len(root_str) + 1
    seen: set[str] = set()
    changed = 0
    changed_bytes = 0

    def _walk(dpath: str) -> None:
        nonlocal changed, changed_bytes
        try:
            it = os.scandir(dpath)
        except OSError:
            return
        with it:
            for entry in it:
                ep = entry.path
                rel = ep[prefix_len:].replace(os.sep, "/")
                try:
                    if entry.is_symlink():
                        seen.add(rel)
                        tgt = os.readlink(ep)
                        prev = snap_before.get(rel)
                        if prev is None or not prev[0] or prev[4] != tgt:
                            dst = delta_dir / rel
                            dst.parent.mkdir(parents=True, exist_ok=True)
                            if dst.is_symlink() or dst.exists():
                                dst.unlink()
                            os.symlink(tgt, dst)
                            changed += 1
                    elif entry.is_dir(follow_symlinks=False):
                        _walk(ep)
                    elif entry.is_file(follow_symlinks=False):
                        seen.add(rel)
                        st = entry.stat(follow_symlinks=False)
                        prev = snap_before.get(rel)
                        if (
                            prev is None
                            or prev[0]
                            or prev[1] != st.st_ino
                            or prev[2] != st.st_mtime_ns
                            or prev[3] != st.st_size
                        ):
                            dst = delta_dir / rel
                            dst.parent.mkdir(parents=True, exist_ok=True)
                            try:
                                os.link(ep, dst)
                            except OSError:
                                shutil.copy2(ep, dst)
                            changed += 1
                            changed_bytes += st.st_size
                except OSError:
                    pass

    _walk(root_str)
    deleted = [rel for rel in snap_before if rel not in seen]
    return changed, changed_bytes, deleted


def _linux_copy_file_fast(src: Path, dst: Path) -> None:
    """Copy a large raw APFS image quickly using cp --reflink=auto when available."""
    cp_bin = shutil.which("cp")
    if cp_bin:
        r = subprocess.run([cp_bin, "--reflink=auto", str(src), str(dst)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if r.returncode == 0 and dst.is_file():
            return
    with open(src, "rb") as fin, open(dst, "wb") as fout:
        shutil.copyfileobj(fin, fout, length=8 * 1024 * 1024)


def _linux_delta_repack_apfs(
    apfs_tool: str,
    src_dmg: Path,
    work_tree: Path,
    snap_before: dict[str, tuple[bool, int, int, int, str]],
    out_dmg: Path,
    extra_mb: int,
    env: dict[str, str],
    compress_lzfse: bool = True,
) -> bool:
    """In-place APFS unseal + grow + delta addall on Linux.
    Preserves Apple LZFSE compression, xattrs, hardlinks, and untouched file modes while
    writing only the modified/added subset (~3k files instead of 230k on root.dmg).
    Returns True on success, False if caller should fall back to full repack."""
    delta_dir = work_tree.parent / f".delta_{out_dmg.stem}"
    out_dmg.parent.mkdir(parents=True, exist_ok=True)
    tmp_dmg = out_dmg.with_name(f".{out_dmg.name}.tmp")
    if tmp_dmg.exists():
        tmp_dmg.unlink()
    try:
        changed, changed_bytes, deleted = _build_delta_tree(work_tree, snap_before, delta_dir)
        print(
            f"[*] Linux APFS delta repack ({out_dmg.name}): "
            f"{changed} changed/added ({changed_bytes / (1024 * 1024):.1f} MB), {len(deleted)} deleted",
            flush=True,
        )
        if _is_udif_dmg(src_dmg):
            dmg_bin = a10_host.find_host_bin("dmg")
            if not dmg_bin:
                return False
            _run([dmg_bin, "extract", str(src_dmg), str(tmp_dmg)], env=env)
        else:
            _linux_copy_file_fast(src_dmg, tmp_dmg)

        # Unseal if sealed (no-op / non-zero harmless if already unsealed)
        subprocess.run([apfs_tool, str(tmp_dmg), "unseal"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)

        orig_mb = (tmp_dmg.stat().st_size + (1024 * 1024 - 1)) // (1024 * 1024)
        delta_mb = (changed_bytes + (1024 * 1024 - 1)) // (1024 * 1024)
        target_mb = max(orig_mb + extra_mb, orig_mb + delta_mb + 256)
        _run([apfs_tool, str(tmp_dmg), "grow", f"{target_mb}M"], env=env)

        for rel in deleted:
            subprocess.run([apfs_tool, str(tmp_dmg), "rm", "-r", f"/{rel}"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)

        if changed > 0:
            add_cmd = [apfs_tool, str(tmp_dmg), "-q", "addall"]
            if compress_lzfse:
                add_cmd.extend(["-c", "lzfse", "-s"])
            add_cmd.extend(["-O", "0:0", str(delta_dir), "/"])
            _run(add_cmd, env=env)

        _run([apfs_tool, str(tmp_dmg), "verify"], env=env)
        _run([apfs_tool, str(tmp_dmg), "ls", "/"], env=env)
        os.replace(tmp_dmg, out_dmg)
        return True
    except Exception as exc:
        print(f"[!] Linux APFS delta repack fallback for {out_dmg.name}: {exc}", flush=True)
        return False
    finally:
        if tmp_dmg.exists():
            tmp_dmg.unlink()
        if delta_dir.exists():
            shutil.rmtree(delta_dir, ignore_errors=True)


def _linux_repack_apfs(
    apfs_tool: str,
    work_tree: Path,
    manifest: Path,
    out_dmg: Path,
    extra_mb: int,
    env: dict[str, str],
    vol_name: str = "System",
    vol_role: str = "none",
    restore_modes: Optional[list[tuple[str, int]]] = None,
    compress_lzfse: bool = False,
) -> None:
    _linux_ensure_tree_accessible(work_tree)
    size_mb = _estimate_apfs_mb(work_tree, extra_mb)
    out_dmg.parent.mkdir(parents=True, exist_ok=True)
    tmp_dmg = out_dmg.with_name(f".{out_dmg.name}.tmp")
    if tmp_dmg.exists():
        tmp_dmg.unlink()
    try:
        # Explicitly emit raw APFS (-f raw) owned by root:wheel (-O 0:0) matching macOS raw APFS images
        # so apfs_invert and Cryptex mounting work identically on device (never UDIF-wrapped).
        _run([
            apfs_tool, str(tmp_dmg), "create", f"{size_mb}M",
            "-f", "raw", "-n", vol_name, "-r", vol_role, "-O", "0:0",
        ], env=env)
        add_cmd = [apfs_tool, str(tmp_dmg), "-q", "addall"]
        if compress_lzfse:
            add_cmd.extend(["-c", "lzfse", "-s"])
        add_cmd.extend(["-O", "0:0", str(work_tree), "/"])
        _run(add_cmd, env=env)
        for apfs_rel, orig_perm in (restore_modes or []):
            subprocess.run(
                [apfs_tool, str(tmp_dmg), "chmod", f"{orig_perm:04o}", apfs_rel],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        _run([apfs_tool, str(tmp_dmg), "verify"], env=env)
        _run([apfs_tool, str(tmp_dmg), "ls", "/"], env=env)
        os.replace(tmp_dmg, out_dmg)
    finally:
        if tmp_dmg.exists():
            tmp_dmg.unlink()


def _image_stamp(dmg_name: str) -> str:
    return IMAGE_STAMPS.get(dmg_name, "23H250-unknown-v1\n")


def _image_current(image: Path, stamp: Path) -> bool:
    min_sz = IMAGE_MIN_BYTES.get(image.name, 1)
    return (
        _valid_file(image, min_sz)
        and stamp.is_file()
        and stamp.read_bytes() == _image_stamp(image.name).encode("ascii")
    )


def _cow_clone(src: Path, dst: Path, grow_mb: int) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()
    try:
        subprocess.check_call(["cp", "-c", str(src), str(dst)])
    except subprocess.CalledProcessError:
        shutil.copy2(src, dst)
    # Pre-grow backing raw APFS image; container is resized after attach.
    cur_bytes = dst.stat().st_size
    target_bytes = cur_bytes + max(0, grow_mb) * 1024 * 1024
    if target_bytes > cur_bytes:
        with open(dst, "r+b") as f:
            f.truncate(target_bytes)


def _attach_rw(dmg: Path, grow_apfs: bool = False) -> tuple[str, str]:
    _install_mount_signal_handlers()
    out = subprocess.check_output(
        [
            "hdiutil",
            "attach",
            "-readwrite",
            "-owners",
            "off",
            "-nobrowse",
            "-plist",
            str(dmg),
        ]
    )
    info = plistlib.loads(out)
    vol_dev = mnt = container_dev = None
    for ent in info.get("system-entities", []):
        if ent.get("mount-point"):
            vol_dev, mnt = ent["dev-entry"], ent["mount-point"]
        if ent.get("content-hint") == "Apple_APFS":
            container_dev = ent["dev-entry"]
    if not vol_dev or not mnt:
        raise RuntimeError(f"Failed to attach RW DMG: {dmg}")
    if vol_dev not in _ACTIVE_MOUNTS:
        _ACTIVE_MOUNTS.append(vol_dev)
    if grow_apfs:
        import re
        cdev = container_dev or re.sub(r"s\d+$", "", vol_dev)
        res = subprocess.run(["diskutil", "apfs", "resizeContainer", cdev, "0"], capture_output=True, text=True)
        if res.returncode != 0:
            print(f"[WARN] apfs resizeContainer {cdev} on {dmg.name}: {res.stderr.strip() or res.stdout.strip()}", flush=True)
    return vol_dev, mnt


def _detach(dev: str) -> None:
    if dev in _ACTIVE_MOUNTS:
        _ACTIVE_MOUNTS.remove(dev)
    subprocess.run(["hdiutil", "detach", "-force", dev], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _current_dmg_gb(dmg: Path) -> float:
    return dmg.stat().st_size / (1024 ** 3)


def _inject_a10_frameworks(root_mnt: Path) -> dict:
    donor_root = DEPS_DIR / "a10_18_donors" / "files"
    tvos26_agx_root = DEPS_DIR / "tvos26_agx" / "files"
    injected = []
    for rel in (
        "System/Library/Extensions/AGXMetalA10.bundle",
        "System/Library/PrivateFrameworks/H9ISPServices.framework",
    ):
        src = (tvos26_agx_root / rel) if (rel.endswith("AGXMetalA10.bundle") and (tvos26_agx_root / rel / "AGXMetalA10").is_file()) else (donor_root / rel)
        dst = root_mnt / rel
        if not src.exists():
            raise FileNotFoundError(f"Missing A10 donor framework: {src}")
        if dst.exists():
            shutil.rmtree(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, dst, symlinks=True)
        # Extraction can inherit a private umask. Render clients need to
        # traverse the bundle even before the overlay is applied.
        if rel.endswith("AGXMetalA10.bundle"):
            for directory, _, _ in os.walk(dst):
                os.chmod(directory, 0o755)
        injected.append(rel)
    return {"injected": injected}


def _find_tool(name: str) -> Optional[str]:
    non_exec: list[Path] = []
    for cand in (
        DEPS_DIR / "boot_tools" / "bin" / name,
        DEPS_DIR / "boot_tools" / name,
    ):
        if cand.is_file():
            if os.access(str(cand), os.X_OK):
                return str(cand)
            non_exec.append(cand)
    found = a10_host.find_host_bin(name)
    if found:
        return found
    in_path = shutil.which(name)
    if in_path:
        return in_path
    for p in non_exec:
        print(f"[WARN] Found {name} at {p} but it is not executable; run: chmod +x \"{p}\"", file=sys.stderr, flush=True)
    return None


def _build_env() -> dict[str, str]:
    if a10_host.IS_LINUX:
        return a10_host.tool_env()
    env = dict(os.environ)
    xcode_dev = Path("/Applications/Xcode.app/Contents/Developer")
    if xcode_dev.is_dir() and "DEVELOPER_DIR" not in env:
        env["DEVELOPER_DIR"] = str(xcode_dev)
    return env


def _rd_stage1_path(board: str) -> Path:
    bm = board_meta(board)
    return BUILD_DIR / ("rd_stage1_15_d101.dmg" if bm["rd15"] == "rd15_d101.dmg" else "rd_stage1_15.dmg")


def _ramdisk_stamp_matches(rd_dmg: Path, hfsplus: Optional[str], include_split: bool, rd_source_name: str = "") -> bool:
    if not _valid_file(rd_dmg, 1024 * 1024):
        return False
    if include_split and rd_dmg.stat().st_size > 126 * 1024 * 1024:
        return False
    if not hfsplus:
        return True
    try:
        import build_installer_ramdisk as _bir
        want = _bir.current_ramdisk_stamp(include_split=include_split).strip()
        with tempfile.TemporaryDirectory(prefix="ygr_rdchk_") as td:
            st_p = Path(td) / "stamp"
            r = subprocess.run(
                [hfsplus, str(rd_dmg), "extract", "usr/local/bin/.ygr_rd_v7", str(st_p)],
                env=_build_env(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if r.returncode != 0 or not st_p.is_file():
                return False
            return st_p.read_text(encoding="utf-8", errors="ignore").strip() == want
    except Exception:
        return False


def _ensure_cryptex_meta_files(py: str, ipsw_dir: str, board: str) -> None:
    missing_raw = [fn for fn in CRYPTEX_META_FILES if not _valid_file(RAW_IMG26 / fn, 1)]
    if missing_raw:
        print(f"[*] Extracting missing iOS 26 cryptex metadata ({', '.join(missing_raw)})...", flush=True)
        _run([py, str(TOOLS_26 / "fetch_deps_ios26.py"), "26images", "--ipsw-dir", ipsw_dir, "--board", board])
    still_missing = [fn for fn in CRYPTEX_META_FILES if not _valid_file(RAW_IMG26 / fn, 1)]
    if still_missing:
        raise RuntimeError(
            f"Missing iOS 26 cryptex metadata in {RAW_IMG26}: {', '.join(still_missing)}"
        )
    IMG26_OUT.mkdir(parents=True, exist_ok=True)
    for fn in CRYPTEX_META_FILES:
        src = RAW_IMG26 / fn
        dst = IMG26_OUT / fn
        if not _valid_file(dst, 1) or dst.stat().st_size != src.stat().st_size:
            _atomic_copy(src, dst)


def _norm_ecid_token(raw: str) -> str:
    s = str(raw or "").strip().upper()
    if s.startswith("0X"):
        s = s[2:]
    return s.lstrip("0")


def _find_ios18_boot_dir(ecid: str) -> Optional[Path]:
    want = _norm_ecid_token(ecid)
    if not want:
        return None
    broot = IOS18_BUILD_DIR / "boot"
    if not broot.is_dir():
        return None
    direct = broot / want
    if direct.is_dir():
        return direct
    for cand in broot.iterdir():
        if cand.is_dir() and _norm_ecid_token(cand.name) == want:
            return cand
    return None


def _seed_im4m_from_ios18(boot_dir: Path, ecid: str, prefer_ios18: bool = False) -> bool:
    """Copy a real live device apticket.der (im4m) from an existing iOS 18 boot dir if available.

    When prefer_ios18=True (e.g. during iOS 18 -> 26 upgrade), or when the iOS 18 im4m is newer
    than an older cached iOS 26 im4m with different bytes, overwrite the stale iOS 26 im4m so
    ensure_a10_ios26_boot_bundle re-signs llb.img4 with the device's current boot nonce.
    """
    d18 = _find_ios18_boot_dir(ecid)
    if not d18:
        return False
    src_im4m = d18 / "im4m"
    if not _valid_file(src_im4m, 1000):
        return False
    src_bytes = src_im4m.read_bytes()
    if b"IM4M" not in src_bytes[:64]:
        return False

    dst_im4m = boot_dir / "im4m"
    meta_p = boot_dir / ".bundle_meta.json"
    if _valid_file(dst_im4m, 1000):
        dst_bytes = dst_im4m.read_bytes()
        if dst_bytes == src_bytes:
            return False
        if not prefer_ios18 and meta_p.is_file():
            try:
                meta = json.loads(meta_p.read_text(encoding="utf-8"))
                src_newer = src_im4m.stat().st_mtime > dst_im4m.stat().st_mtime
                if meta.get("im4m_source") == "device_apticket" and b"IM4M" in dst_bytes[:64] and not src_newer:
                    return False
            except Exception:
                pass

    boot_dir.mkdir(parents=True, exist_ok=True)
    _atomic_copy(src_im4m, dst_im4m)
    print(f"[+] Seeded real device IM4M from existing iOS 18 bundle ({src_im4m})", flush=True)
    return True


def cmd_doctor(board: str, ipsw_dir: str, strict: bool = False) -> int:
    bm = board_meta(board)
    print(f"=== yigitzra1n iOS 26.7.5 doctor ({board}) ===")
    build_req, deps_req = _required_free_gb(force=False)
    build_anchor = _existing_anchor(BUILD_DIR)
    deps_anchor = _existing_anchor(DEPS_DIR)
    try:
        same_fs = os.stat(build_anchor).st_dev == os.stat(deps_anchor).st_dev
    except OSError:
        same_fs = True
    req_gb = (
        min(build_req + deps_req, 34.0 if not a10_host.IS_LINUX else 32.0)
        if same_fs
        else build_req
    )
    free_gb = _log_disk("check", BUILD_DIR)
    disk_ok = free_gb >= req_gb
    if not same_fs and deps_req > 0.0:
        free_deps_gb = _log_disk("check-deps", DEPS_DIR)
        disk_ok = disk_ok and (free_deps_gb >= deps_req)
    has_pyimg4 = False
    try:
        import pyimg4  # noqa: F401
        has_pyimg4 = True
    except ImportError:
        has_pyimg4 = False
    has_ipsw = bool(_find_tool("ipsw"))
    has_apfs = bool(_find_tool("apfs-tool"))
    has_dmg = bool(_find_tool("dmg"))
    has_ldid = bool(_find_tool("ldid"))
    has_hfsplus = bool(_find_tool("hfsplus"))
    has_img4 = bool(_find_tool("img4"))
    has_clang = bool(_find_tool("clang"))
    has_hdiutil = bool(shutil.which("hdiutil")) if not a10_host.IS_LINUX else False
    has_codesign = bool(shutil.which("codesign")) if not a10_host.IS_LINUX else False
    missing_req: list[str] = []
    if a10_host.IS_LINUX:
        for nm, ok in (
            ("ipsw", has_ipsw),
            ("apfs-tool", has_apfs),
            ("dmg", has_dmg),
            ("ldid", has_ldid),
            ("hfsplus", has_hfsplus),
            ("img4", has_img4),
            ("clang", has_clang),
        ):
            if not ok:
                missing_req.append(nm)
    else:
        for nm, ok in (("ipsw", has_ipsw), ("hdiutil", has_hdiutil), ("codesign", has_codesign), ("hfsplus", has_hfsplus), ("img4", has_img4)):
            if not ok:
                missing_req.append(nm)
    checks = {
        "board": board,
        "is_qc": bool(bm["is_qc"]),
        "platform": "linux" if a10_host.IS_LINUX else sys.platform,
        "min_free_gb": req_gb,
        "free_gb": round(free_gb, 1),
        "disk_ok": disk_ok,
        "pyimg4": has_pyimg4,
        "ipsw_dir_exists": Path(ipsw_dir).is_dir(),
        "xcode_sdk": Path("/Applications/Xcode.app/Contents/Developer/Platforms/iPhoneOS.platform/Developer/SDKs/iPhoneOS.sdk").is_dir() if not a10_host.IS_LINUX else False,
        "ipsw_cli": has_ipsw,
        "apfs_tool": has_apfs,
        "dmg_tool": has_dmg,
        "ldid": has_ldid,
        "hfsplus": has_hfsplus,
        "img4": has_img4,
        "hdiutil": has_hdiutil,
        "codesign": has_codesign,
        "clang": has_clang,
        "missing_required_tools": missing_req,
        "raw_small_ready": (RAW_DIR / ".small.complete").is_file(),
        "raw_26images_ready": (RAW_IMG26 / ".complete").is_file(),
        "se2_ready": (DEPS_DIR / "se2_26" / ".complete").is_file(),
        "se2_libbkdm1_ready": (DEPS_DIR / "se2_26" / "files" / "usr" / "lib" / "libBKDM1.dylib").is_file(),
        "donors18_ready": (DEPS_DIR / "a10_18_donors" / ".complete").is_file(),
        "donors18_lib18_count": len(list((DEPS_DIR / "a10_18_donors" / "files" / "usr" / "lib" / "18").glob("*.dylib"))) if (DEPS_DIR / "a10_18_donors" / "files" / "usr" / "lib" / "18").is_dir() else 0,
        "kernel_built": _valid_file(BUILT_DIR / bm["kc_im4p"], 1024),
        "qc_relink_v3": (BUILT_DIR / QC_STAMP_NAME).is_file() if bm["is_qc"] else True,
        "dt_built": _valid_file(BUILT_DIR / bm["dt_im4p"], 1024),
        "overlay_built": _valid_file(BUILD_DIR / bm["overlay"], OVERLAY_MIN_BYTES),
    }
    print(json.dumps(checks, indent=2))
    if strict and (missing_req or not disk_ok):
        if missing_req:
            print(f"[!] Missing required host tools: {', '.join(missing_req)}", file=sys.stderr)
        if not disk_ok:
            print(f"[!] Insufficient free disk space: {free_gb:.1f} GiB < {req_gb:.0f} GiB required", file=sys.stderr)
        return 1
    return 0


def _qc_kernel_is_current() -> bool:
    intel_kc = BUILT_DIR / "kernelcache_d111_26.7.5.im4p"
    qc_donor = RAW_DIR / "kernelcache_17.7.11_j121ap.im4p"
    qc_im4p = BUILT_DIR / "kernelcache_d11_qc_26.7.5.im4p"
    qc_stamp = BUILT_DIR / QC_STAMP_NAME
    if not (_valid_file(qc_im4p, 1024 * 1024) and qc_stamp.is_file()):
        return False
    try:
        import relink_qc_baseband_a10_ios26 as rqc26
        return rqc26.verify_qc_stamp_manifest(qc_stamp, intel_kc, qc_donor, qc_im4p)
    except Exception:
        return False


def _ensure_qc_kernel_ios26(force: bool = False) -> Path:
    intel_kc = BUILT_DIR / "kernelcache_d111_26.7.5.im4p"
    qc_donor = RAW_DIR / "kernelcache_17.7.11_j121ap.im4p"
    qc_raw = BUILT_DIR / "kernelcache_d11_qc_26.7.5.bin"
    qc_im4p = BUILT_DIR / "kernelcache_d11_qc_26.7.5.im4p"
    qc_stamp = BUILT_DIR / QC_STAMP_NAME
    if not force and _qc_kernel_is_current():
        return qc_im4p
    _run([
        sys.executable, str(TOOLS_26 / "relink_qc_baseband_a10_ios26.py"),
        "--kc26", str(intel_kc),
        "--kc17", str(qc_donor),
        "--out-raw", str(qc_raw),
        "--out-im4p", str(qc_im4p),
        "--stamp", str(qc_stamp),
    ])
    return qc_im4p


def cmd_prepare(board: str, ipsw_dir: str, force: bool = False, perf_profile: str = "balanced") -> int:
    bm = board_meta(board)
    t0 = time.time()
    report: dict = {
        "board": board,
        "is_qc": bool(bm["is_qc"]),
        "ios_version": "26.7.5",
        "ios_build": "23H250",
        "perf_profile": perf_profile,
        "stages": {},
    }
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    BUILT_DIR.mkdir(parents=True, exist_ok=True)
    IMG26_OUT.mkdir(parents=True, exist_ok=True)
    py = sys.executable

    report["stages"]["free_gb_start"] = round(_check_disk(force=force), 1)

    # 1. Dependencies & local IPSW extraction
    _run([py, str(TOOLS_26 / "fetch_deps_ios26.py"), "all", "--ipsw-dir", ipsw_dir, "--board", board])
    _ensure_cryptex_meta_files(py, ipsw_dir, board)
    report["stages"]["fetch_deps"] = "ok"

    # 2. AVE26.im4p (official tvOS 26.6.1 AppleAVE2FW_H9.im4p)
    ave_src = RAW_DIR / "AVE26.im4p"
    ave_dst = BUILT_DIR / "AVE26.im4p"
    if not _valid_file(ave_src, 1024):
        raise RuntimeError(f"Missing or empty AVE26 firmware: {ave_src}")
    if force or not _valid_file(ave_dst, 1024) or ave_dst.stat().st_size != ave_src.stat().st_size:
        _atomic_copy(ave_src, ave_dst)
    report["stages"]["ave"] = {"path": str(ave_dst), "size": ave_dst.stat().st_size}

    # 3. SEP (T8011 -> T8010) & LLB
    sep_out = BUILT_DIR / "sep_d111_ios26.im4p"
    if force or not _valid_file(sep_out, 1024):
        sep_tmp = sep_out.with_name(f".{sep_out.name}.tmp")
        try:
            _run([
                py, str(TOOLS_18 / "build_sep_a10.py"),
                "--src", str(RAW_DIR / "sep_17.7_j121ap.im4p"),
                "--dst-template", str(RAW_DIR / "sep_17.7_j171ap.im4p"),
                "--out", str(sep_tmp),
            ])
            if not _valid_file(sep_tmp, 1024):
                raise RuntimeError(f"build_sep_a10.py emitted empty/invalid output: {sep_tmp}")
            os.replace(sep_tmp, sep_out)
        finally:
            if sep_tmp.exists():
                sep_tmp.unlink()
    family = bm["family"]
    llb_out = BUILT_DIR / bm["llb_out"]
    if force or not _valid_file(llb_out, 1024):
        llb_tmp = llb_out.with_name(f".{llb_out.name}.tmp")
        try:
            _run([
                py, str(TOOLS_18 / "build_llb_a10.py"),
                "--in", str(RAW_DIR / bm["llb_in"]),
                "--family", family,
                "--out", str(llb_tmp),
            ])
            if not _valid_file(llb_tmp, 1024):
                raise RuntimeError(f"build_llb_a10.py emitted empty/invalid output: {llb_tmp}")
            os.replace(llb_tmp, llb_out)
        finally:
            if llb_tmp.exists():
                llb_tmp.unlink()
    report["stages"]["sep_llb"] = "ok"

    # 4. Dynamic DeviceTree
    dt_bin = BUILT_DIR / bm["dt_out"]
    dt_im4p = BUILT_DIR / bm["dt_im4p"]
    dt_script = TOOLS_26 / "build_dt_a10_ios26.py"
    dt_stale = (
        not _valid_file(dt_bin, 1024)
        or not _valid_file(dt_im4p, 1024)
        or dt_script.stat().st_mtime > min(dt_bin.stat().st_mtime, dt_im4p.stat().st_mtime)
    )
    if force or dt_stale:
        dt_bin_tmp = dt_bin.with_name(f".{dt_bin.name}.tmp")
        dt_im4p_tmp = dt_im4p.with_name(f".{dt_im4p.name}.tmp")
        try:
            _run([
                py, str(TOOLS_26 / "build_dt_a10_ios26.py"),
                "--board", board,
                "--dt15", str(RAW_DIR / bm["dt_in"]),
                "--dt18", str(RAW_DIR / "dt_18.7.13_j171ap.im4p"),
                "--dt26", str(RAW_DIR / "dt_26.7.5_j317ap.im4p"),
                "--out-bin", str(dt_bin_tmp),
                "--out-im4p", str(dt_im4p_tmp),
            ])
            if not _valid_file(dt_bin_tmp, 1024) or not _valid_file(dt_im4p_tmp, 1024):
                raise RuntimeError(f"build_dt_a10_ios26.py emitted empty/invalid DT for {board}")
            os.replace(dt_bin_tmp, dt_bin)
            os.replace(dt_im4p_tmp, dt_im4p)
        finally:
            for p_tmp in (dt_bin_tmp, dt_im4p_tmp):
                if p_tmp.exists():
                    p_tmp.unlink()
    report["stages"]["devicetree"] = {"bin": str(dt_bin), "im4p": str(dt_im4p)}

    # 5. Dynamic Kernel + Verify Gate 1 (+ Qualcomm relink on d11ap/d10ap)
    bindings = BUILD_DIR / "a10_23h250_bindings.json"
    kc_intel = BUILT_DIR / "kernelcache_d111_26.7.5.im4p"
    if force or not _valid_file(bindings, 1024):
        b_tmp = bindings.with_name(f".{bindings.name}.tmp")
        try:
            _run([py, str(TOOLS_26 / "gen_bindings_ios26.py"), "--raw-dir", str(RAW_DIR), "--out", str(b_tmp)])
            if not _valid_file(b_tmp, 1024):
                raise RuntimeError(f"gen_bindings_ios26.py emitted empty/invalid bindings: {b_tmp}")
            os.replace(b_tmp, bindings)
        finally:
            if b_tmp.exists():
                b_tmp.unlink()
    if force or not _valid_file(kc_intel, 1024 * 1024):
        kc_tmp = kc_intel.with_name(f".{kc_intel.name}.tmp")
        try:
            _run([py, str(TOOLS_26 / "build_kernel_a10_ios26.py"), "--raw-dir", str(RAW_DIR), "--bindings", str(bindings), "--out", str(kc_tmp)])
            if not _valid_file(kc_tmp, 1024 * 1024):
                raise RuntimeError(f"build_kernel_a10_ios26.py emitted empty/invalid kernel: {kc_tmp}")
            os.replace(kc_tmp, kc_intel)
        finally:
            if kc_tmp.exists():
                kc_tmp.unlink()
    _run([py, str(TOOLS_26 / "verify_kernel_ios26.py"), "--raw-dir", str(RAW_DIR), "--bindings", str(bindings), str(kc_intel)])
    if bm["is_qc"]:
        kc_out = _ensure_qc_kernel_ios26(force=force)
        _run([py, str(TOOLS_26 / "verify_kernel_ios26.py"), "--qc", "--raw-dir", str(RAW_DIR), "--bindings", str(bindings), str(kc_out)])
        report["stages"]["kernel"] = {
            "path": str(kc_out),
            "size": kc_out.stat().st_size,
            "verified": True,
            "qc_post_verified": True,
            "hardware_verified": False,
            "qc_relink_v3": True,
        }
    else:
        kc_out = kc_intel
        report["stages"]["kernel"] = {"path": str(kc_out), "size": kc_out.stat().st_size, "verified": True}

    # 6 & 7. APFS retargeting (root/os/app) + Verify Gate 2 + Overlay tar (Gate 3)
    overlay_tar = BUILD_DIR / bm["overlay"]
    if a10_host.IS_LINUX:
        apfs_tool = a10_host.find_host_bin("apfs-tool")
        if not apfs_tool:
            raise RuntimeError("Missing apfs-tool in tools/host_bin/linux-x86_64")
        lenv = a10_host.tool_env()
        work_root = IMG26_OUT / "_linux_work"
        work_root.mkdir(parents=True, exist_ok=True)
        try:
            for dmg_name, extra_mb, vname, vrole in (
                ("root.dmg", 1536, "System", "system"),
                ("os.dmg", 1536, "OSCryptex", "none"),
                ("app.dmg", 64, "AppCryptex", "none"),
            ):
                src_dmg = RAW_IMG26 / dmg_name
                dst_dmg = IMG26_OUT / dmg_name
                stamp = IMG26_OUT / f".{dmg_name}.retargeted"
                need_retarget = force or not _image_current(dst_dmg, stamp)
                need_overlay = dmg_name == "root.dmg" and (
                    force or need_retarget or not _overlay_is_current(board, overlay_tar, perf_profile)
                )
                if not need_retarget and not need_overlay:
                    print(f"[SKIP] {dmg_name} (already retargeted)", flush=True)
                    continue

                stem = dmg_name[:-4]
                work_tree = work_root / f"tree_{stem}"
                manifest = work_root / f"manifest_{stem}.json"
                _log_disk(f"before {dmg_name}")
                try:
                    extract_src = src_dmg if need_retarget else dst_dmg
                    restore_modes: Optional[list[tuple[str, int]]] = None
                    used_targeted = False
                    if dmg_name == "root.dmg":
                        restore_modes = _linux_extract_root_targeted(apfs_tool, extract_src, work_tree, lenv)
                        if restore_modes is not None:
                            used_targeted = True
                    if restore_modes is None:
                        restore_modes = _linux_extract_apfs(apfs_tool, extract_src, work_tree, manifest if need_retarget else None, lenv)
                    snap_before: Optional[dict[str, tuple[bool, int, int, int, str]]] = None
                    if need_retarget and dmg_name in ("root.dmg", "app.dmg"):
                        snap_before = _snapshot_tree_meta(work_tree)
                    if need_retarget:
                        if dmg_name == "root.dmg":
                            _inject_a10_frameworks(work_tree)
                            _run([
                                py, str(TOOLS_26 / "ygr_arm64_retarget_26.py"),
                                str(work_tree),
                                "--report", str(BUILD_DIR / "retarget_root_report.json"),
                            ], env=lenv)
                        elif dmg_name == "app.dmg":
                            _run([
                                py, str(TOOLS_26 / "ygr_arm64_retarget_26.py"),
                                str(work_tree),
                                "--report", str(BUILD_DIR / "retarget_app_report.json"),
                            ], env=lenv)
                        elif dmg_name == "os.dmg":
                            _run([
                                py, str(TOOLS_26 / "ygr_dsc_retarget.py"),
                                str(work_tree),
                                "--report", str(BUILD_DIR / "retarget_os_report.json"),
                            ], env=lenv)
                        _run([
                            py, str(TOOLS_26 / "verify_arm64_clean.py"),
                            str(work_tree),
                            "--report", str(BUILD_DIR / f"verify_{dmg_name}.json"),
                        ], env=lenv)
                    if need_retarget:
                        stamp.unlink(missing_ok=True)
                        delta_ok = False
                        if snap_before is not None:
                            delta_ok = _linux_delta_repack_apfs(
                                apfs_tool,
                                src_dmg,
                                work_tree,
                                snap_before,
                                dst_dmg,
                                extra_mb=2048 if dmg_name == "root.dmg" else extra_mb,
                                env=lenv,
                                compress_lzfse=(dmg_name != "root.dmg"),
                            )
                        if not delta_ok:
                            if used_targeted:
                                # CRITICAL: Never pass a targeted (~10-15k file) tree to _linux_repack_apfs,
                                # which creates a brand-new APFS image and would silently drop ~215k system files.
                                print(
                                    f"[!] Delta repack failed after targeted extract of {dmg_name}; "
                                    "performing full extract + retarget before safe full APFS repack...",
                                    flush=True,
                                )
                                restore_modes = _linux_extract_apfs(apfs_tool, src_dmg, work_tree, manifest, lenv)
                                used_targeted = False
                                if dmg_name == "root.dmg":
                                    _inject_a10_frameworks(work_tree)
                                    _run([
                                        py, str(TOOLS_26 / "ygr_arm64_retarget_26.py"),
                                        str(work_tree),
                                        "--report", str(BUILD_DIR / "retarget_root_report.json"),
                                    ], env=lenv)
                                    _run([
                                        py, str(TOOLS_26 / "verify_arm64_clean.py"),
                                        str(work_tree),
                                        "--report", str(BUILD_DIR / f"verify_{dmg_name}.json"),
                                    ], env=lenv)
                            _linux_repack_apfs(
                                apfs_tool, work_tree, manifest, dst_dmg, extra_mb, lenv,
                                vol_name=vname, vol_role=vrole, restore_modes=restore_modes,
                                compress_lzfse=(dmg_name != "root.dmg"),
                            )
                        _atomic_write_text(stamp, _image_stamp(dmg_name))
                    if need_overlay:
                        ov_tmp = overlay_tar.with_name(f".{overlay_tar.name}.tmp")
                        try:
                            _run([
                                py, str(TOOLS_26 / "build_overlay_a10_ios26.py"),
                                "--board", board,
                                "--root26-mount", str(work_tree),
                                "--deps-dir", str(DEPS_DIR),
                                "--out-tar", str(ov_tmp),
                                "--apply-binpatches",
                                "--perf-profile", perf_profile,
                                "--summary-json", str(BUILD_DIR / f"overlay_summary_{board}.json"),
                            ], env=lenv)
                            if not _valid_file(ov_tmp, OVERLAY_MIN_BYTES) or not tarfile.is_tarfile(str(ov_tmp)):
                                raise RuntimeError(f"Generated overlay tar is invalid or too small: {ov_tmp}")
                            os.replace(ov_tmp, overlay_tar)
                            _write_overlay_stamp(board, overlay_tar, perf_profile)
                        finally:
                            if ov_tmp.exists():
                                ov_tmp.unlink()
                finally:
                    if work_tree.exists():
                        _fast_rmtree(work_tree)
                    if manifest.exists():
                        manifest.unlink()
                    _log_disk(f"after {dmg_name}")
        finally:
            if work_root.exists():
                _fast_rmtree(work_root)
        short_ov = _ensure_overlay_symlink(board, overlay_tar)
        report["stages"]["images26"] = "verified"
        report["stages"]["overlay"] = {"path": str(overlay_tar), "symlink": str(short_ov), "size": overlay_tar.stat().st_size}
    else:
        _install_mount_signal_handlers()
        for dmg_name, extra_mb in (("root.dmg", 3072), ("os.dmg", 5120), ("app.dmg", 64)):
            src_dmg = RAW_IMG26 / dmg_name
            dst_dmg = IMG26_OUT / dmg_name
            stamp = IMG26_OUT / f".{dmg_name}.retargeted"
            if force or not _image_current(dst_dmg, stamp):
                stamp.unlink(missing_ok=True)
                dst_tmp = dst_dmg.with_name(f".{dst_dmg.stem}.tmp.dmg")
                dev = None
                try:
                    _cow_clone(src_dmg, dst_tmp, extra_mb)
                    dev, mnt = _attach_rw(dst_tmp, grow_apfs=True)
                    mnt_p = Path(mnt)
                    if dmg_name == "root.dmg":
                        _inject_a10_frameworks(mnt_p)
                        _run([
                            py, str(TOOLS_26 / "ygr_arm64_retarget_26.py"),
                            str(mnt_p),
                            "--report", str(BUILD_DIR / "retarget_root_report.json"),
                        ])
                    elif dmg_name == "app.dmg":
                        _run([
                            py, str(TOOLS_26 / "ygr_arm64_retarget_26.py"),
                            str(mnt_p),
                            "--report", str(BUILD_DIR / "retarget_app_report.json"),
                        ])
                    elif dmg_name == "os.dmg":
                        _run([
                            py, str(TOOLS_26 / "ygr_dsc_retarget.py"),
                            str(mnt_p),
                            "--report", str(BUILD_DIR / "retarget_os_report.json"),
                        ])
                    _run([
                        py, str(TOOLS_26 / "verify_arm64_clean.py"),
                        str(mnt_p),
                        "--report", str(BUILD_DIR / f"verify_{dmg_name}.json"),
                    ])
                    _detach(dev)
                    dev = None
                    os.replace(dst_tmp, dst_dmg)
                    _atomic_write_text(stamp, _image_stamp(dmg_name))
                finally:
                    if dev:
                        _detach(dev)
                    if dst_tmp.exists():
                        dst_tmp.unlink()
        report["stages"]["images26"] = "verified"

        if not force and _overlay_is_current(board, overlay_tar, perf_profile):
            print(f"[SKIP] {overlay_tar.name} (up-to-date, idempotent)", flush=True)
        else:
            dev_root = None
            ov_tmp = overlay_tar.with_name(f".{overlay_tar.name}.tmp")
            try:
                dev_root, root_mnt = _attach_rw(IMG26_OUT / "root.dmg")
                _run([
                    py, str(TOOLS_26 / "build_overlay_a10_ios26.py"),
                    "--board", board,
                    "--root26-mount", root_mnt,
                    "--deps-dir", str(DEPS_DIR),
                    "--out-tar", str(ov_tmp),
                    "--apply-binpatches",
                    "--perf-profile", perf_profile,
                    "--summary-json", str(BUILD_DIR / f"overlay_summary_{board}.json"),
                ])
                if not _valid_file(ov_tmp, OVERLAY_MIN_BYTES) or not tarfile.is_tarfile(str(ov_tmp)):
                    raise RuntimeError(f"Generated overlay tar is invalid or too small: {ov_tmp}")
                os.replace(ov_tmp, overlay_tar)
                _write_overlay_stamp(board, overlay_tar, perf_profile)
            finally:
                if dev_root:
                    _detach(dev_root)
                if ov_tmp.exists():
                    ov_tmp.unlink()
        short_ov = _ensure_overlay_symlink(board, overlay_tar)
        report["stages"]["overlay"] = {"path": str(overlay_tar), "symlink": str(short_ov), "size": overlay_tar.stat().st_size}

    # 8. Ensure upstream palera1n v3.0.0-beta.5 iOS 26 boot_tools (KPF/Pongo/ramdisk/binpack + palera1n + sep_racer + hfsplus)
    boot_tools_dir = DEPS_DIR / "boot_tools"
    boot_tools_bin = boot_tools_dir / "bin"
    boot_tools_bin.mkdir(parents=True, exist_ok=True)
    kpf_path = boot_tools_dir / "checkra1n-kpf-pongo"
    p1_stamp = boot_tools_dir / ".palera1n_v3_beta5"
    if force or not (
        _valid_file(kpf_path, 1024)
        and _valid_file(boot_tools_dir / "ramdisk.dmg", 1024)
        and _valid_file(boot_tools_dir / "binpack.dmg", 1024)
        and p1_stamp.is_file()
    ):
        p1_url = "https://github.com/palera1n/palera1n/releases/download/v3.0.0-beta.5/resource.tar.gz"
        tmp_tgz = boot_tools_dir / "resource.tar.gz.tmp"
        print(f"[*] Downloading palera1n v3.0.0-beta.5 KPF/ramdisk/binpack -> {boot_tools_dir}", flush=True)
        try:
            _curl_download(p1_url, tmp_tgz, executable=False)
            # Keep Pongo.bin from 2025.11.17 (exports _DERDecodeItem required by sep_racer);
            # only KPF, ramdisk and binpack come from palera1n v3.0.0-beta.5.
            want = {"checkra1n-kpf-pongo", "ramdisk.dmg", "binpack.dmg"}
            with tarfile.open(str(tmp_tgz), "r:gz") as tf:
                for m in tf.getmembers():
                    bn = Path(m.name).name
                    if bn in want and m.isfile():
                        dst_b = boot_tools_dir / bn
                        tmp_b = dst_b.with_name(f".{dst_b.name}.tmp")
                        try:
                            with tf.extractfile(m) as src_f, open(tmp_b, "wb") as dst_f:
                                shutil.copyfileobj(src_f, dst_f)
                            os.replace(tmp_b, dst_b)
                        finally:
                            if tmp_b.exists():
                                tmp_b.unlink()
            _atomic_write_text(p1_stamp, "v3.0.0-beta.5\n")
        finally:
            if tmp_tgz.exists():
                tmp_tgz.unlink()

    extra_downloads = [
        (
            boot_tools_dir / "Pongo.bin",
            "https://github.com/asdfugil/ipad6-ipados18/releases/download/2025.11.17/Pongo.bin",
            False,
        ),
        (
            boot_tools_dir / "palera1n",
            "https://github.com/palera1n/palera1n/releases/download/v2.4/palera1n-macos-universal"
            if a10_host.IS_MACOS
            else "https://github.com/palera1n/palera1n/releases/download/v2.4/palera1n-linux-x86_64",
            True,
        ),
        (
            boot_tools_dir / "sep_racer",
            "https://sep.lol/files/releases/v1.0.4/046aaa68a518c270f3050363c4ce6e0eab0129797a8a0b711f1e9f526266970c47eb4b482298d620e9b8d6546f764fd3/sep_racer",
            False,
        ),
    ]
    if not _find_tool("hfsplus"):
        extra_downloads.append((
            boot_tools_bin / "hfsplus",
            "https://raw.githubusercontent.com/LukeZGD/Legacy-iOS-Kit/145fe0b9be1a3de979d3cc396fca478ea58b8e67/bin/macos/hfsplus"
            if a10_host.IS_MACOS
            else "https://raw.githubusercontent.com/LukeZGD/Legacy-iOS-Kit/145fe0b9be1a3de979d3cc396fca478ea58b8e67/bin/linux/x86_64/hfsplus",
            True,
        ))
    for dst_p, url_p, is_exec in extra_downloads:
        if not _valid_file(dst_p, 1):
            print(f"[*] Downloading {dst_p.name} -> {dst_p}", flush=True)
            _curl_download(url_p, dst_p, executable=is_exec)

    # Binpack + iOS 26 fakedyld boot ramdisk + Installer Ramdisks (<=126 MiB)
    hfsplus = _find_tool("hfsplus")
    img4 = _find_tool("img4")
    if not hfsplus or not img4:
        raise RuntimeError(
            f"Missing required host tool(s) for ramdisk/binpack build: "
            f"hfsplus={bool(hfsplus)} img4={bool(img4)}. "
            "Run doctor --strict to inspect your environment."
        )
    bp_src = boot_tools_dir / "binpack.dmg"
    benv = _build_env()
    if _valid_file(boot_tools_dir / "ramdisk.dmg", 1024):
        _ensure_ios26_fakedyld_ramdisk(boot_tools_dir, hfsplus, force=force)
    if _valid_file(bp_src, 1024):
        bp_out = BUILD_DIR / "ygr_binpack.dmg"
        daemon_bin = BUILD_DIR / "compiled" / "ygr_a10_daemon"
        if force or not _valid_file(bp_out, 1024 * 1024) or bp_src.stat().st_mtime > bp_out.stat().st_mtime:
            bp_tmp = bp_out.with_name(f".{bp_out.name}.tmp")
            try:
                bp_cmd = [
                    py, str(TOOLS_18 / "build_ygr_binpack.py"),
                    "--base", str(bp_src), "--out", str(bp_tmp),
                    "--hfsplus", hfsplus,
                    "--bootlogo-h", str(REPO_ROOT / "src" / "bootlogo_data.h"),
                ]
                if _valid_file(daemon_bin, 1024):
                    bp_cmd += ["--daemon", str(daemon_bin)]
                _run(bp_cmd, env=benv)
                if not _valid_file(bp_tmp, 1024 * 1024):
                    raise RuntimeError(f"build_ygr_binpack.py emitted empty/invalid image: {bp_tmp}")
                os.replace(bp_tmp, bp_out)
            finally:
                if bp_tmp.exists():
                    bp_tmp.unlink()
    rd_s1 = _rd_stage1_path(board)
    rd_s2 = BUILD_DIR / "rd_stage2_17.dmg"
    if force or not _ramdisk_stamp_matches(rd_s1, hfsplus, include_split=False):
        rd1_tmp = rd_s1.with_name(f".{rd_s1.name}.tmp")
        try:
            _run([
                py, str(TOOLS_18 / "build_installer_ramdisk.py"),
                "--rd-im4p", str(RAW_DIR / bm["rd15"]),
                "--img4", img4, "--hfsplus", hfsplus,
                "--out", str(rd1_tmp), "--target-ios", "15.0", "--no-split",
            ], env=benv)
            if not _valid_file(rd1_tmp, 1024 * 1024):
                raise RuntimeError(f"Stage 1 ramdisk build emitted empty/invalid image: {rd1_tmp}")
            os.replace(rd1_tmp, rd_s1)
        finally:
            if rd1_tmp.exists():
                rd1_tmp.unlink()
    if force or not _ramdisk_stamp_matches(rd_s2, hfsplus, include_split=True):
        rd2_tmp = rd_s2.with_name(f".{rd_s2.name}.tmp")
        try:
            _run([
                py, str(TOOLS_18 / "build_installer_ramdisk.py"),
                "--rd-im4p", str(RAW_DIR / "rd17_ipad7.dmg"),
                "--img4", img4, "--hfsplus", hfsplus,
                "--out", str(rd2_tmp), "--target-ios", "17.0",
            ], env=benv)
            if not _valid_file(rd2_tmp, 1024 * 1024):
                raise RuntimeError(f"Stage 2 ramdisk build emitted empty/invalid image: {rd2_tmp}")
            os.replace(rd2_tmp, rd_s2)
        finally:
            if rd2_tmp.exists():
                rd2_tmp.unlink()
    report["stages"]["ramdisks"] = {
        "stage1": str(rd_s1),
        "stage2": str(rd_s2),
        "stage2_bytes": rd_s2.stat().st_size,
    }

    # 9. Boot manifest
    _run([py, str(TOOLS_26 / "a10_boot_ios26.py"), "--board", board, "--out-dir", str(BUILD_DIR / "boot_bundle")])
    report["elapsed_sec"] = round(time.time() - t0, 1)
    rep_path = BUILD_DIR / f"prepare_report_{board}.json"
    _atomic_write_text(rep_path, json.dumps(report, indent=2) + "\n")
    print(f"[DONE] iOS 26.7.5 prepare complete for {board} in {report['elapsed_sec']}s -> {rep_path}", flush=True)
    return 0


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


_KNOWN_BOARD_BY_CPID_BDID: dict[tuple[str, str], tuple[str, str, str]] = {
    ("0x8010", "0x0e"): ("d111ap", "iPhone 7 Plus Intel", "d111_ios26"),
    ("0x8010", "0x0c"): ("d101ap", "iPhone 7 Intel", "d101_ios26"),
    ("0x8010", "0x0a"): ("d11ap", "iPhone 7 Plus Qualcomm", "d11_ios26"),
    ("0x8010", "0x08"): ("d10ap", "iPhone 7 Qualcomm", "d10_ios26"),
    ("0x8000", "0x04"): ("n71ap", "iPhone 6s", "n71_ios16"),
    ("0x8003", "0x04"): ("n71map", "iPhone 6s", "n71_ios16"),
    ("0x8000", "0x06"): ("n66ap", "iPhone 6s Plus", "n66_ios16"),
    ("0x8003", "0x06"): ("n66map", "iPhone 6s Plus", "n66_ios16"),
}

_KNOWN_BOARD_BY_PROD: dict[str, tuple[str, str, str]] = {
    "iPhone9,4": ("d111ap", "iPhone 7 Plus Intel", "d111_ios26"),
    "iPhone9,3": ("d101ap", "iPhone 7 Intel", "d101_ios26"),
    "iPhone9,2": ("d11ap", "iPhone 7 Plus Qualcomm", "d11_ios26"),
    "iPhone9,1": ("d10ap", "iPhone 7 Qualcomm", "d10_ios26"),
    "iPhone8,1": ("n71ap", "iPhone 6s", "n71_ios16"),
    "iPhone8,2": ("n66ap", "iPhone 6s Plus", "n66_ios16"),
}

_KNOWN_BOARD_BY_HW: dict[str, tuple[str, str, str]] = {
    "d111ap": ("d111ap", "iPhone 7 Plus Intel", "d111_ios26"),
    "d101ap": ("d101ap", "iPhone 7 Intel", "d101_ios26"),
    "d11ap": ("d11ap", "iPhone 7 Plus Qualcomm", "d11_ios26"),
    "d10ap": ("d10ap", "iPhone 7 Qualcomm", "d10_ios26"),
    "n71ap": ("n71ap", "iPhone 6s", "n71_ios16"),
    "n71map": ("n71map", "iPhone 6s", "n71_ios16"),
    "n66ap": ("n66ap", "iPhone 6s Plus", "n66_ios16"),
    "n66map": ("n66map", "iPhone 6s Plus", "n66_ios16"),
}


def detect_connected_device() -> Optional[dict[str, str]]:
    """Return metadata for ANY connected Apple device (DFU/Recovery or normal mode), or None."""
    import a10_pipeline as p18

    irec = _find_tool("irecovery")
    if irec:
        try:
            r = subprocess.run([irec, "-q"], capture_output=True, text=True, timeout=2.0)
            kv: dict[str, str] = {}
            for ln in (r.stdout + "\n" + r.stderr).splitlines():
                if ":" in ln:
                    k, v = ln.split(":", 1)
                    kv[k.strip().upper()] = v.strip()
            if kv.get("ECID") or kv.get("CPID"):
                cpid = kv.get("CPID", "").lower()
                bdid = kv.get("BDID", "").lower()
                prod = kv.get("PRODUCT", "")
                ecid = p18.normalize_ecid(kv["ECID"]) if kv.get("ECID") else ""
                info = _KNOWN_BOARD_BY_CPID_BDID.get((cpid, bdid))
                det_board = info[0] if info else (kv.get("MODEL", "").lower() or f"cpid={cpid}/bdid={bdid}")
                det_name = info[1] if info else (prod or det_board)
                det_tgt = info[2] if info else ""
                return {
                    "mode": kv.get("MODE", "DFU/Recovery"),
                    "cpid": cpid,
                    "bdid": bdid,
                    "prod": prod,
                    "board": det_board,
                    "name": det_name,
                    "suggested_target": det_tgt,
                    "ecid": ecid,
                }
        except Exception:
            pass

    idev = _find_tool("ideviceinfo")
    if idev:
        for extra in (["-s"], []):
            try:
                r = subprocess.run([idev, *extra], capture_output=True, text=True, timeout=2.5)
                if r.returncode == 0 and r.stdout.strip():
                    kv2: dict[str, str] = {}
                    for ln in r.stdout.splitlines():
                        if ":" in ln:
                            k, v = ln.split(":", 1)
                            kv2[k.strip()] = v.strip()
                    prod = kv2.get("ProductType", "")
                    hw = kv2.get("HardwareModel", "").lower()
                    ecid_raw = kv2.get("UniqueChipID", "")
                    if prod or hw or ecid_raw:
                        ecid = p18.normalize_ecid(ecid_raw, dec=(not ecid_raw.lower().startswith("0x") and ecid_raw.isdigit())) if ecid_raw else ""
                        info = _KNOWN_BOARD_BY_HW.get(hw) or _KNOWN_BOARD_BY_PROD.get(prod)
                        det_board = info[0] if info else (hw or prod or "unknown")
                        det_name = info[1] if info else (prod or det_board)
                        det_tgt = info[2] if info else ""
                        return {
                            "mode": "Normal",
                            "cpid": "",
                            "bdid": "",
                            "prod": prod,
                            "board": det_board,
                            "name": det_name,
                            "suggested_target": det_tgt,
                            "ecid": ecid,
                        }
            except Exception:
                pass
    return None


def detect_connected_ecid(board: str = "d111ap") -> str:
    bm = board_meta(board)
    dev = detect_connected_device()
    if dev is None:
        return ""
    if dev["board"] != bm["board"]:
        hint = f" Re-run with --target {dev['suggested_target']}." if dev["suggested_target"] else ""
        raise SystemExit(
            f"[!] Connected device mismatch: detected {dev['board']} ({dev['name']}, "
            f"mode={dev['mode']}, cpid={dev['cpid'] or '?'}, bdid={dev['bdid'] or '?'}), "
            f"but requested target is {bm['board']} (--target {bm['target_id']}).{hint}"
        )
    return dev["ecid"]


def resolve_ecid_strict(explicit_ecid: Optional[str], board: str = "d111ap", required: bool = True) -> str:
    import a10_pipeline as p18

    bm = board_meta(board)
    live = detect_connected_ecid(bm["board"])
    if explicit_ecid:
        norm_exp = p18.normalize_ecid(explicit_ecid)
        if live and live != norm_exp:
            raise SystemExit(
                f"[!] Connected {bm['board']} ECID ({live}) does not match explicit --ecid {norm_exp}."
            )
        return norm_exp
    if live:
        return live
    boot_root = BUILD_DIR / "boot"
    if boot_root.is_dir():
        cands: list[tuple[float, str]] = []
        for entry in boot_root.iterdir():
            if not entry.is_dir() or entry.name.startswith((".", "_")):
                continue
            bf = entry / ".board"
            if not bf.is_file():
                # Never default a missing .board file to d111ap!
                continue
            if bf.read_text(encoding="utf-8", errors="ignore").strip().lower() != bm["board"]:
                continue
            try:
                cands.append((entry.stat().st_mtime, p18.normalize_ecid(entry.name)))
            except ValueError:
                pass
        if cands:
            cands.sort(reverse=True)
            return cands[0][1]
    if not required:
        return ""
    raise SystemExit(
        f"[!] Could not detect {bm['name']} ({bm['board']}) ECID automatically. "
        "Connect your device over USB or pass --ecid <HEX>."
    )


def _install_done_matches(boot_dir: Path, ecid: str, board: str) -> tuple[bool, str]:
    mark = boot_dir / ".install_done"
    if not mark.is_file():
        return False, f"missing {mark}"
    try:
        data = json.loads(mark.read_text(encoding="utf-8"))
        m_board = str(data.get("board", "")).strip().lower()
        m_ecid = str(data.get("ecid", "")).strip().upper()
        if m_ecid.startswith("0X"):
            m_ecid = m_ecid[2:]
        m_ecid = m_ecid.lstrip("0")
        w_ecid = str(ecid).strip().upper()
        if w_ecid.startswith("0X"):
            w_ecid = w_ecid[2:]
        w_ecid = w_ecid.lstrip("0")
        if m_board != board.lower():
            return False, f"board mismatch in .install_done ({m_board!r} != {board.lower()!r})"
        if m_ecid and w_ecid and m_ecid != w_ecid:
            return False, f"ecid mismatch in .install_done ({m_ecid!r} != {w_ecid!r})"
        return True, "ok"
    except Exception as exc:
        return False, f"invalid .install_done JSON ({exc})"


def verify_prepare_complete(
    board: str,
    mode: str = "install",
    ecid: Optional[str] = None,
    force: bool = False,
) -> list[str]:
    """Host-side pre-flight check callable BEFORE TSS fetch or prompt_dfu."""
    bm = board_meta(board)
    problems: list[str] = []

    req_files: list[tuple[Path, int, str]] = [
        (BUILT_DIR / bm["llb_out"], 1024, "LLB"),
        (BUILT_DIR / bm["dt_im4p"], 1024, "DeviceTree (.im4p)"),
        (BUILT_DIR / bm["kc_im4p"], 1024 * 1024, "KernelCache (.im4p)"),
        (RAW_DIR / f"aop_{bm['board']}.im4p", 1024, "AOP (.im4p)"),
        (BUILT_DIR / "AVE26.im4p", 1024, "AVE26 (.im4p)"),
        (BUILT_DIR / "sep_d111_ios26.im4p", 1024, "SEP (.im4p)"),
        (BUILD_DIR / "ygr_binpack.dmg", 1024 * 1024, "ygr_binpack.dmg"),
        (BUILD_DIR / "ygr_ramdisk_26.dmg", 1024 * 1024, "ygr_ramdisk_26.dmg"),
    ]
    if bm["is_qc"]:
        req_files.append((BUILT_DIR / QC_STAMP_NAME, 1, f"QC relink stamp ({QC_STAMP_NAME})"))

    for cx_fn in CRYPTEX_META_FILES:
        if not _valid_file(IMG26_OUT / cx_fn, 1) and not _valid_file(RAW_IMG26 / cx_fn, 1):
            problems.append(f"iOS 26 cryptex metadata missing: {cx_fn} (expected in {IMG26_OUT})")

    if mode in ("install", "upgrade"):
        req_files.extend([
            (BUILD_DIR / bm["overlay"], OVERLAY_MIN_BYTES, f"Overlay ({bm['overlay']})"),
            (BUILD_DIR / "rd_stage2_17.dmg", 1024 * 1024, "rd_stage2_17.dmg"),
        ])
        if mode == "install":
            rd_s1 = _rd_stage1_path(bm["board"])
            req_files.append((rd_s1, 1024 * 1024, rd_s1.name))
        for dmg_name in ("root.dmg", "os.dmg", "app.dmg"):
            dmg_p = IMG26_OUT / dmg_name
            st_p = IMG26_OUT / f".{dmg_name}.retargeted"
            if not _image_current(dmg_p, st_p):
                problems.append(f"retargeted {dmg_name} missing, too small, or stale stamp ({dmg_p})")

    for path, min_sz, label in req_files:
        if not _valid_file(path, min_sz):
            problems.append(f"{label} missing or invalid: {path}")

    if problems:
        hint = f"./yigitzra1n.sh prepare --target {bm['target_id']}"
        msg = (
            f"[!] iOS 26.7.5 {mode} pre-flight failed for {bm['board']} (--target {bm['target_id']}):\n  - "
            + "\n  - ".join(problems)
            + f"\nRun '{hint}' first."
        )
        raise SystemExit(msg)

    if mode == "boot" and not force:
        resolved = resolve_ecid_strict(ecid, board=bm["board"], required=True)
        boot_dir = BUILD_DIR / "boot" / resolved
        ok_done, reason = _install_done_matches(boot_dir, resolved, bm["board"])
        if not ok_done:
            raise SystemExit(
                f"[!] Refusing to boot {bm['board']} (ECID {resolved}): iOS 26.7.5 install is not marked complete "
                f"({reason}).\nRun './yigitzra1n.sh install --target {bm['target_id']}' first "
                "(or pass --force to override)."
            )
    return problems


def _verify_boot_bundle(boot_dir: Path, bm: dict[str, str]) -> tuple[bool, str]:
    llb_bin = BUILT_DIR / bm["llb_out"]
    dt_bin = BUILT_DIR / bm["dt_out"]
    dt_im4p = BUILT_DIR / bm["dt_im4p"]
    dt_src = dt_bin if _valid_file(dt_bin, 1024) else dt_im4p
    kc_im4p = BUILT_DIR / bm["kc_im4p"]
    ave_im4p = BUILT_DIR / "AVE26.im4p"
    meta_path = boot_dir / ".bundle_meta.json"
    if not _valid_file(boot_dir / "im4m", 1000):
        return False, "missing or invalid im4m"
    bf = boot_dir / ".board"
    if bf.is_file() and bf.read_text(encoding="utf-8", errors="ignore").strip().lower() != bm["board"]:
        return False, "board marker mismatch"
    for req in ("llb.img4", "kernelcachd", "preboot.tar", "cryptex.tar"):
        if not _valid_file(boot_dir / req, 1):
            return False, f"missing {req}"
    if not _valid_file(meta_path, 1):
        return False, "missing .bundle_meta.json"
    try:
        cur_meta = json.loads(meta_path.read_text(encoding="utf-8"))
        want = {
            "board": bm["board"],
            "llb_sha256": _sha256_file(llb_bin),
            "dt_sha256": _sha256_file(dt_src),
            "kc_sha256": _sha256_file(kc_im4p),
            "ave_sha256": _sha256_file(ave_im4p),
        }
        for k, v in want.items():
            if cur_meta.get(k) != v:
                return False, f"{k} mismatch"
        return True, "ok"
    except Exception as exc:
        return False, str(exc)


def ensure_a10_ios26_boot_bundle(
    boot_dir: Path,
    ecid: str,
    board: str = "d111ap",
    force_rebuild: bool = False,
    preserve_im4m: bool = True,
    apnonce_hex: Optional[str] = None,
) -> None:
    import a10_pipeline as p18

    bm = board_meta(board)
    img4 = _find_tool("img4")
    if not img4:
        raise SystemExit("[!] img4 tool not found in tools/host_bin")
    llb_bin = BUILT_DIR / bm["llb_out"]
    dt_bin = BUILT_DIR / bm["dt_out"]
    dt_im4p = BUILT_DIR / bm["dt_im4p"]
    dt_src = dt_bin if _valid_file(dt_bin, 1024) else dt_im4p
    kc_im4p = BUILT_DIR / bm["kc_im4p"]
    aop_im4p = RAW_DIR / f"aop_{bm['board']}.im4p"
    ave_im4p = BUILT_DIR / "AVE26.im4p"
    bm15 = RAW_DIR / bm["manifest"]

    for req in (llb_bin, dt_src, kc_im4p, aop_im4p, ave_im4p, bm15):
        if not _valid_file(req, 1):
            other_targets: list[str] = []
            for other_b, other_llb, other_dt, other_tgt in (
                ("d111ap", "llb_d11.bin", "devicetree.d111ap.bin", "d111_ios26"),
                ("d11ap", "llb_d11.bin", "devicetree.d11ap.bin", "d11_ios26"),
                ("d101ap", "llb_d10.bin", "devicetree.d101ap.bin", "d101_ios26"),
                ("d10ap", "llb_d10.bin", "devicetree.d10ap.bin", "d10_ios26"),
            ):
                if other_b == board.lower():
                    continue
                if _valid_file(BUILT_DIR / other_llb, 1) and _valid_file(BUILT_DIR / other_dt, 1):
                    other_targets.append(other_tgt)
            extra = (
                f" Prepared artifacts found for: {', '.join(other_targets)} (not {bm['target_id']})."
                if other_targets
                else ""
            )
            raise SystemExit(
                f"[!] Missing prepared iOS 26 boot artifact: {req}.{extra} "
                f"Run './yigitzra1n.sh prepare --target {bm['target_id']}' first."
            )

    boot_dir.mkdir(parents=True, exist_ok=True)
    img4_env = a10_host.tool_env()
    im4m_existing = boot_dir / "im4m"

    want_sha = {
        "board": bm["board"],
        "llb_sha256": _sha256_file(llb_bin),
        "dt_sha256": _sha256_file(dt_src),
        "kc_sha256": _sha256_file(kc_im4p),
        "ave_sha256": _sha256_file(ave_im4p),
    }
    if not force_rebuild:
        ok_bundle, _ = _verify_boot_bundle(boot_dir, bm)
        if ok_bundle:
            return

    norm_nonc = p18._normalize_apnonce_hex(apnonce_hex)
    reuse_im4m = False
    im4m_source = "tss_device_nonc" if norm_nonc else "tss"
    if preserve_im4m and im4m_existing.is_file() and im4m_existing.stat().st_size > 1000:
        head_im4m = im4m_existing.read_bytes()[:64]
        if b"IM4M" in head_im4m:
            reuse_im4m = True
            im4m_source = "device_apticket"
            print(f"[*] Preserving live device IM4M ({im4m_existing.stat().st_size} B) in {boot_dir}", flush=True)

    with tempfile.TemporaryDirectory(prefix=".bundle26_stage_", dir=str(boot_dir.parent)) as stage_s:
        stage_dir = Path(stage_s)
        stage_im4m = stage_dir / "im4m"
        if reuse_im4m:
            shutil.copy2(im4m_existing, stage_im4m)
        else:
            p18.fetch_im4m_tss(str(bm15), ecid, str(stage_im4m), board=board, apnonce_hex=norm_nonc)

        stage_llb = stage_dir / "llb.img4"
        subprocess.check_call([img4, "-i", str(llb_bin), "-o", str(stage_llb), "-M", str(stage_im4m), "-A", "-T", "ibss"], env=img4_env)

        stage_kc = stage_dir / "kernelcachd"
        subprocess.check_call([img4, "-i", str(kc_im4p), "-o", str(stage_kc), "-M", str(stage_im4m)], env=img4_env)

        stage_pb = stage_dir / "preboot.tar"
        with tempfile.TemporaryDirectory() as td:
            kc_dir = Path(td) / "System" / "Library" / "Caches" / "com.apple.kernelcaches"
            fw_dir = Path(td) / "usr" / "standalone" / "firmware"
            fud_dir = fw_dir / "FUD"
            kc_dir.mkdir(parents=True, exist_ok=True)
            fud_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(stage_kc, kc_dir / "kernelcachd")
            if dt_src == dt_bin:
                subprocess.check_call([img4, "-i", str(dt_bin), "-A", "-T", "dtre", "-o", str(fw_dir / "devicetred.img4"), "-M", str(stage_im4m)], env=img4_env)
            else:
                subprocess.check_call([img4, "-i", str(dt_im4p), "-o", str(fw_dir / "devicetred.img4"), "-M", str(stage_im4m)], env=img4_env)
            subprocess.check_call([img4, "-i", str(aop_im4p), "-o", str(fud_dir / "AOP.img4"), "-M", str(stage_im4m)], env=img4_env)
            subprocess.check_call([img4, "-i", str(ave_im4p), "-o", str(fud_dir / "EVA.img4"), "-M", str(stage_im4m)], env=img4_env)
            a10_host.tar_create(str(stage_pb), td)

        stage_cx = stage_dir / "cryptex.tar"
        with tempfile.TemporaryDirectory() as td:
            for fn in ("app.dmg.root_hash", "app.dmg.trustcache", "os.dmg.root_hash", "os.dmg.trustcache"):
                src = IMG26_OUT / fn
                if not src.is_file():
                    src = RAW_IMG26 / fn
                if not src.is_file():
                    raise SystemExit(f"[!] Missing iOS 26 cryptex metadata file: {fn} (expected in {IMG26_OUT})")
                shutil.copy2(src, Path(td) / fn)
            for btag in ("d10ap", "d101ap", "d11ap", "d111ap", "j171ap", "j317ap"):
                shutil.copy2(stage_im4m, Path(td) / f"apticket.{btag}.{ecid}.im4m")
            a10_host.tar_create(str(stage_cx), td)

        (stage_dir / ".board").write_text(board + "\n", encoding="utf-8")
        meta_obj = dict(want_sha)
        meta_obj["im4m_board"] = board
        meta_obj["im4m_source"] = im4m_source
        meta_obj["im4m_apnonce"] = norm_nonc or ""
        (stage_dir / ".bundle_meta.json").write_text(json.dumps(meta_obj, indent=2) + "\n", encoding="utf-8")

        for fn in ("im4m", "llb.img4", "kernelcachd", "preboot.tar", "cryptex.tar", ".board", ".bundle_meta.json"):
            os.replace(stage_dir / fn, boot_dir / fn)
        print(f"[+] Built & verified iOS 26.7.5 {board.upper()} boot bundle in {boot_dir}", flush=True)


def _run_boot_with_stale_recovery(cmd: list[str], env: dict[str, str], boot_dir: Path, ecid: str, board: str) -> None:
    import a10_pipeline as p18
    rc = subprocess.call(cmd, env=env)
    if rc == 0:
        return
    if rc == 44:
        dev_nonc = p18._read_live_or_cached_nonc(str(boot_dir))
        print(f"[*] Stale LLB bundle detected — regenerating fresh iOS 26 LLB bundle via TSS (NONC={dev_nonc[:12] if dev_nonc else 'auto'}) and retrying...", flush=True)
        ensure_a10_ios26_boot_bundle(boot_dir, ecid, board=board, force_rebuild=True, preserve_im4m=False, apnonce_hex=dev_nonc)
        rc2 = subprocess.call(cmd, env=env)
        if rc2 == 0:
            return
        raise subprocess.CalledProcessError(rc2, cmd)
    raise subprocess.CalledProcessError(rc, cmd)


def cmd_install(ecid: str, stage: int = 2, board: str = "d111ap") -> int:
    bm = board_meta(board)
    ecid = resolve_ecid_strict(ecid or None, board=bm["board"], required=True)
    if bm["is_qc"] and not _qc_kernel_is_current():
        if _valid_file(BUILT_DIR / "kernelcache_d111_26.7.5.im4p", 1024 * 1024) and _valid_file(RAW_DIR / "kernelcache_17.7.11_j121ap.im4p", 1024):
            _ensure_qc_kernel_ios26(force=True)
    verify_prepare_complete(bm["board"], mode="install", ecid=ecid)
    boot_dir = BUILD_DIR / "boot" / ecid
    ensure_a10_ios26_boot_bundle(boot_dir, ecid, board=bm["board"])
    iproxy = _find_tool("iproxy")
    if not iproxy:
        raise SystemExit("[!] iproxy not found")
    env = a10_host.tool_env({
        "YIGITZRA1N_A10_DEPS": str(DEPS_DIR),
        "YGR_P1_RAMDISK_FLAGS": "0x4000001",
    })
    a10_boot = str(TOOLS_18 / "a10_boot.py")

    if stage == 1:
        print(f"=== Install Step 1/2 — {bm['name']} ===", flush=True)
        rd1_dmg = _rd_stage1_path(bm["board"])
        s1_cmd = [
            sys.executable, a10_boot,
            "--direct-pongo", "--ramdisk", str(rd1_dmg), "--ecid", ecid, "--board", bm["board"], "--no-overlay",
        ]
        llb_s1 = boot_dir / "llb.img4"
        if _valid_file(llb_s1, 1):
            s1_cmd += ["--llb", str(llb_s1)]
        _run_boot_with_stale_recovery(s1_cmd, env, boot_dir, ecid, bm["board"])
        subprocess.check_call([
            sys.executable, str(TOOLS_26 / "ygr_a10_install_ios26.py"),
            "--build-dir", str(BUILD_DIR),
            "--boot-dir", str(boot_dir),
            "--ecid", ecid,
            "--board", bm["board"],
            "--iproxy", iproxy,
            "--stage1-preboot-only",
        ], env=env)
        return 0

    print(f"=== Install Step 2/2 — {bm['name']} ===", flush=True)
    rd2_dmg = BUILD_DIR / "rd_stage2_17.dmg"
    ov_tar = BUILD_DIR / bm["overlay"]
    llb = boot_dir / "llb.img4"
    sep = RAW_DIR / "sep_17.7_j171ap.im4p"
    for req in (rd2_dmg, ov_tar, llb, sep, boot_dir / "preboot.tar", boot_dir / "cryptex.tar", BUILT_DIR / "sep_d111_ios26.im4p", BUILD_DIR / "ygr_binpack.dmg"):
        if not _valid_file(req, 1):
            raise SystemExit(f"[!] Missing Stage 2 install artifact: {req}")
    _run_boot_with_stale_recovery([
        sys.executable, a10_boot,
        "--llb", str(llb), "--sep", str(sep), "--ramdisk", str(rd2_dmg),
        "--boot-args", "-v rd=md0 wdt=-1",
        "--ecid", ecid, "--board", bm["board"], "--no-overlay",
    ], env, boot_dir, ecid, bm["board"])
    subprocess.check_call([
        sys.executable, str(TOOLS_26 / "ygr_a10_install_ios26.py"),
        "--build-dir", str(BUILD_DIR),
        "--boot-dir", str(boot_dir),
        "--overlay", str(ov_tar),
        "--ecid", ecid,
        "--board", bm["board"],
        "--iproxy", iproxy,
    ], env=env)
    return 0


def cmd_upgrade(ecid: str, board: str = "d111ap", force: bool = False) -> int:
    bm = board_meta(board)
    ecid = resolve_ecid_strict(ecid or None, board=bm["board"], required=True)
    if bm["is_qc"] and not _qc_kernel_is_current():
        if _valid_file(BUILT_DIR / "kernelcache_d111_26.7.5.im4p", 1024 * 1024) and _valid_file(RAW_DIR / "kernelcache_17.7.11_j121ap.im4p", 1024):
            _ensure_qc_kernel_ios26(force=True)
    verify_prepare_complete(bm["board"], mode="upgrade", ecid=ecid, force=force)
    boot_dir = BUILD_DIR / "boot" / ecid
    ios18_boot_dir = _find_ios18_boot_dir(ecid)
    seeded_im4m = _seed_im4m_from_ios18(boot_dir, ecid, prefer_ios18=True)
    ensure_a10_ios26_boot_bundle(
        boot_dir,
        ecid,
        board=bm["board"],
        force_rebuild=seeded_im4m,
        preserve_im4m=True,
    )
    iproxy = _find_tool("iproxy")
    if not iproxy:
        raise SystemExit("[!] iproxy not found")
    hfsplus = _find_tool("hfsplus")
    img4 = _find_tool("img4")
    rd2_dmg = BUILD_DIR / "rd_stage2_17.dmg"
    if not _ramdisk_stamp_matches(rd2_dmg, hfsplus, include_split=True):
        if hfsplus and img4 and _valid_file(RAW_DIR / "rd17_ipad7.dmg", 1024):
            print("[*] Updating rd_stage2_17.dmg with APFS volume-delete support for Keep-Data upgrade...", flush=True)
            rd2_tmp = rd2_dmg.with_name(f".{rd2_dmg.name}.tmp")
            try:
                _run([
                    sys.executable, str(TOOLS_18 / "build_installer_ramdisk.py"),
                    "--rd-im4p", str(RAW_DIR / "rd17_ipad7.dmg"),
                    "--img4", img4, "--hfsplus", hfsplus,
                    "--out", str(rd2_tmp), "--target-ios", "17.0",
                ], env=_build_env())
                os.replace(rd2_tmp, rd2_dmg)
            finally:
                if rd2_tmp.exists():
                    rd2_tmp.unlink()
        else:
            raise SystemExit(
                "[!] rd_stage2_17.dmg is outdated and lacks Keep-Data APFS delete support. "
                f"Run './yigitzra1n.sh prepare --target {bm['target_id']} --force' first."
            )

    ov_tar = BUILD_DIR / bm["overlay"]
    llb = boot_dir / "llb.img4"
    sep = RAW_DIR / "sep_17.7_j171ap.im4p"
    for req in (rd2_dmg, ov_tar, llb, sep, boot_dir / "preboot.tar", boot_dir / "cryptex.tar", BUILT_DIR / "sep_d111_ios26.im4p", BUILD_DIR / "ygr_binpack.dmg"):
        if not _valid_file(req, 1):
            raise SystemExit(f"[!] Missing Keep-Data upgrade artifact: {req}")

    print(f"=== Upgrade iOS 18 -> iOS 26.7.5 (Keep Data) — {bm['name']} ===", flush=True)
    env = a10_host.tool_env({
        "YIGITZRA1N_A10_DEPS": str(DEPS_DIR),
        "YGR_P1_RAMDISK_FLAGS": "0x4000001",
    })
    a10_boot = str(TOOLS_18 / "a10_boot.py")
    _run_boot_with_stale_recovery([
        sys.executable, a10_boot,
        "--llb", str(llb), "--sep", str(sep), "--ramdisk", str(rd2_dmg),
        "--boot-args", "-v rd=md0 wdt=-1",
        "--ecid", ecid, "--board", bm["board"], "--no-overlay",
    ], env, boot_dir, ecid, bm["board"])

    up_cmd = [
        sys.executable, str(TOOLS_26 / "ygr_a10_install_ios26.py"),
        "--build-dir", str(BUILD_DIR),
        "--boot-dir", str(boot_dir),
        "--overlay", str(ov_tar),
        "--ecid", ecid,
        "--board", bm["board"],
        "--iproxy", iproxy,
        "--upgrade-from-18",
    ]
    if ios18_boot_dir is not None:
        up_cmd += ["--ios18-boot-dir", str(ios18_boot_dir)]
    subprocess.check_call(up_cmd, env=env)
    return 0


def _ensure_ios26_fakedyld_ramdisk(boot_tools_dir: Path, hfsplus: str, force: bool = False) -> Path:
    """Build open-source palera1n/jbinit fakedyld with iOS 26.7.5 DYLD_IN_CACHE xref window
    and package it into build/d111_ios26/ygr_ramdisk_26.dmg."""
    rd_src = boot_tools_dir / "ramdisk.dmg"
    rd_out = BUILD_DIR / "ygr_ramdisk_26.dmg"
    fakedyld_out = BUILD_DIR / "fakedyld_ios26"
    prebuilt_fakedyld = REPO_ROOT / "targets" / "d111_ios26" / "compiled" / "fakedyld_ios26"
    rd_out_fresh = (
        not force
        and rd_out.is_file()
        and fakedyld_out.is_file()
        and rd_out.stat().st_mtime >= rd_src.stat().st_mtime
        and (not prebuilt_fakedyld.is_file() or rd_out.stat().st_mtime >= prebuilt_fakedyld.stat().st_mtime)
    )
    if rd_out_fresh:
        return rd_out
    if not rd_src.is_file():
        raise SystemExit(f"[!] Missing base ramdisk.dmg: {rd_src}")
    if prebuilt_fakedyld.is_file() and os.environ.get("YIGITZRA1N_REBUILD_FAKEDYLD", "0") != "1":
        shutil.copy2(prebuilt_fakedyld, fakedyld_out)
        os.chmod(fakedyld_out, 0o755)
        shutil.copy2(rd_src, rd_out)
        _run([hfsplus, str(rd_out), "rm", "/dyld"], env=_build_env())
        _run([hfsplus, str(rd_out), "add", str(fakedyld_out), "/dyld"], env=_build_env())
        _run([hfsplus, str(rd_out), "chmod", "755", "/dyld"], env=_build_env())
        print(f"[+] Packaged prebuilt iOS 26 fakedyld ramdisk -> {rd_out}", flush=True)
        return rd_out
    if sys.platform != "darwin":
        if fakedyld_out.is_file():
            shutil.copy2(rd_src, rd_out)
            _run([hfsplus, str(rd_out), "rm", "/dyld"], env=_build_env())
            _run([hfsplus, str(rd_out), "add", str(fakedyld_out), "/dyld"], env=_build_env())
            _run([hfsplus, str(rd_out), "chmod", "755", "/dyld"], env=_build_env())
            return rd_out
        raise SystemExit(
            f"[!] Missing prebuilt iOS 26 fakedyld binary ({prebuilt_fakedyld}); "
            "cannot build fakedyld from source on non-macOS host."
        )

    jb_dir = DEPS_DIR / "src" / "jbinit"
    if not (jb_dir / "src" / "fakedyld" / "patch_dyld" / "patcher.c").is_file():
        jb_dir.parent.mkdir(parents=True, exist_ok=True)
        _run(["git", "clone", "--depth", "1", "https://github.com/palera1n/jbinit.git", str(jb_dir)])

    patcher_c = jb_dir / "src" / "fakedyld" / "patch_dyld" / "patcher.c"
    src_txt = patcher_c.read_text()
    old_block = (
        "    uint32_t* no_cache = cbz +((*cbz >> 5) & 0xfff);\n\n"
        "    uint32_t* adrp = pf_find_prev(stream, 10, 0x90000001, 0x9f00001f); // adrp x1, ...\n"
        "    char* env = pf_follow_xref(arm64_dyld_buf, adrp);\n\n"
        "    if (!env)\n"
        "        return false;\n\n"
        "    if (strcmp(env, \"DYLD_IN_CACHE\")) {\n"
        "        LOG(\"%s: environment variable is not DYLD_IN_CACHE\\n\", __func__);\n"
        "        return false;\n"
        "    }\n\n"
        "    uint32_t* appleinternal_callsite = pf_find_prev(adrp - 2, 5, 0x94000000, 0xfc000000); // bl"
    )
    new_block = (
        "    int32_t cbz_imm = ((int32_t)(*cbz << 8)) >> 13;\n"
        "    uint32_t* no_cache = cbz + cbz_imm;\n\n"
        "    uint32_t* adrp = NULL;\n"
        "    uint32_t* scan = stream;\n"
        "    for (int depth = 0; depth < 8; depth++) {\n"
        "        uint32_t* cand = pf_find_prev(scan, 128, 0x90000001, 0x9f00001f); // adrp x1, ...\n"
        "        if (!cand) break;\n"
        "        char* env = pf_follow_xref(arm64_dyld_buf, cand);\n"
        "        if (env && strcmp(env, \"DYLD_IN_CACHE\") == 0) {\n"
        "            adrp = cand;\n"
        "            break;\n"
        "        }\n"
        "        scan = cand - 1;\n"
        "    }\n\n"
        "    if (!adrp) {\n"
        "        LOG(\"%s: failed to find DYLD_IN_CACHE xref\\n\", __func__);\n"
        "        return false;\n"
        "    }\n\n"
        "    uint32_t* appleinternal_callsite = pf_find_prev(adrp - 2, 10, 0x94000000, 0xfc000000); // bl"
    )
    if old_block in src_txt:
        patcher_c.write_text(src_txt.replace(old_block, new_block, 1))

    xc_env = os.environ.copy()
    if Path("/Applications/Xcode.app/Contents/Developer").is_dir():
        xc_env.setdefault("DEVELOPER_DIR", "/Applications/Xcode.app/Contents/Developer")
    cc = subprocess.check_output(["xcrun", "--find", "clang"], env=xc_env, text=True).strip()
    strip_bin = subprocess.check_output(["xcrun", "--find", "strip"], env=xc_env, text=True).strip()
    sdk = ""
    for sdk_name in ("appletvos", "iphoneos"):
        r = subprocess.run(["xcrun", "--sdk", sdk_name, "--show-sdk-path"], env=xc_env, capture_output=True, text=True)
        if r.returncode == 0 and r.stdout.strip():
            sdk = r.stdout.strip()
            break
    if not sdk:
        raise SystemExit("[!] Could not locate appletvos or iphoneos SDK to build fakedyld")

    srcs = [
        jb_dir / "src/fakedyld/asm/start.S",
        jb_dir / "src/fakedyld/asm/syscall.S",
        *sorted((jb_dir / "src/fakedyld/lib").glob("*.c")),
        *sorted((jb_dir / "src/fakedyld/main").glob("*.c")),
        jb_dir / "src/fakedyld/patch_dyld/patcher.c",
        jb_dir / "src/fakedyld/patch_dyld/patches/platform/patch.c",
        jb_dir / "src/fakedyld/patch_dyld/patches/platform/shellcode.c",
        *sorted((jb_dir / "src/fakedyld/patch_dyld/plooshfinder/src").glob("*.c")),
        *sorted((jb_dir / "src/fakedyld/patch_dyld/plooshfinder/src/asm").glob("*.c")),
        *sorted((jb_dir / "src/fakedyld/patch_dyld/plooshfinder/src/formats").glob("*.c")),
    ]
    tmp_dir = Path(tempfile.mkdtemp(prefix="ygr_fakedyld_"))
    try:
        objs = []
        common = [
            "-arch", "arm64", "--target=arm64-apple-tvos12.0", "-isysroot", sdk,
            "-Oz", "-flto=full", "-DFAKEDYLD_ENABLE_LOGGING",
            "-nostdlib", "-nostdlibinc", "-fno-stack-protector", "-fomit-frame-pointer",
            "-fvisibility=hidden", "-std=gnu17", "-ffreestanding", "-U__nonnull",
            "-isystem", str(jb_dir / "apple-include"),
            "-I", str(jb_dir / "include"),
            "-I", str(jb_dir / "include/plooshfinder"),
            "-Wno-deprecated-declarations",
        ]
        for idx, s in enumerate(srcs):
            o = tmp_dir / f"o_{idx}.o"
            subprocess.check_call([cc, *common, "-c", str(s), "-o", str(o)], env=xc_env)
            objs.append(str(o))
        dyld_bin = tmp_dir / "dyld"
        subprocess.check_call([
            cc, "-arch", "arm64", "--target=arm64-apple-tvos12.0", "-isysroot", sdk,
            "-Oz", "-flto=full", "-nostdlib", "-static",
            "-e", "__dyld_start", "-Wl,-dylinker", "-Wl,-dylinker_install_name,/usr/lib/dyld",
            "-Wl,-fatal_warnings", "-Wl,-dead_strip", "-Wl,-Z",
            "-Wno-unused-command-line-argument",
            *objs, "-o", str(dyld_bin),
        ], env=xc_env)
        subprocess.check_call([strip_bin, str(dyld_bin)], env=xc_env)
        subprocess.check_call(["codesign", "-f", "-s", "-", "-i", "com.apple.dyld", str(dyld_bin)], env=xc_env)
        shutil.copy2(dyld_bin, fakedyld_out)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    shutil.copy2(rd_src, rd_out)
    benv = _build_env()
    _run([hfsplus, str(rd_out), "rm", "/dyld"], env=benv)
    _run([hfsplus, str(rd_out), "add", str(fakedyld_out), "/dyld"], env=benv)
    _run([hfsplus, str(rd_out), "chmod", "755", "/dyld"], env=benv)
    print(f"[+] Built open-source iOS 26 fakedyld ramdisk -> {rd_out}", flush=True)
    return rd_out


def cmd_boot(ecid: str, boot_args: str, board: str = "d111ap", force: bool = False) -> int:
    bm = board_meta(board)
    ecid = resolve_ecid_strict(ecid or None, board=bm["board"], required=True)
    if bm["is_qc"] and not _qc_kernel_is_current():
        if _valid_file(BUILT_DIR / "kernelcache_d111_26.7.5.im4p", 1024 * 1024) and _valid_file(RAW_DIR / "kernelcache_17.7.11_j121ap.im4p", 1024):
            _ensure_qc_kernel_ios26(force=True)
    verify_prepare_complete(bm["board"], mode="boot", ecid=ecid, force=force)
    print(f"=== Tethered Boot — {bm['name']} ===", flush=True)
    boot_dir = BUILD_DIR / "boot" / ecid
    ensure_a10_ios26_boot_bundle(boot_dir, ecid, board=bm["board"])
    llb = boot_dir / "llb.img4"
    sep = BUILT_DIR / "sep_d111_ios26.im4p"
    bp = BUILD_DIR / "ygr_binpack.dmg"
    for req in (llb, sep, bp):
        if not _valid_file(req, 1):
            raise SystemExit(f"[!] Missing boot artifact: {req}")
    hfsplus = _find_tool("hfsplus")
    rd_26 = BUILD_DIR / "ygr_ramdisk_26.dmg"
    if not _valid_file(rd_26, 1024 * 1024) and hfsplus:
        rd_26 = _ensure_ios26_fakedyld_ramdisk(DEPS_DIR / "boot_tools", hfsplus)
    effective_args = boot_args or "-v wdt=-1 wlan.factory=1 fips_mode=0x40"
    if "fips_mode=" not in effective_args:
        effective_args = f"{effective_args} fips_mode=0x40"
    p1_boot_flags = "0x4000081" if "-v" in effective_args.split() else "0x81"
    env = a10_host.tool_env({
        "YIGITZRA1N_A10_DEPS": str(DEPS_DIR),
        "YGR_BINPACK_DMG": str(bp),
        "YGR_P1_FLAGS": p1_boot_flags,
        "YGR_IOS_VER": "26.7.5 Beta",
    })
    cmd = [
        sys.executable, str(TOOLS_18 / "a10_boot.py"),
        "--llb", str(llb), "--sep", str(sep), "--ecid", ecid, "--board", bm["board"],
        "--boot-args", effective_args,
    ]
    if _valid_file(rd_26, 1024 * 1024):
        cmd.extend(["--ramdisk", str(rd_26)])
    _run_boot_with_stale_recovery(cmd, env, boot_dir, ecid, bm["board"])
    done_mark = boot_dir / ".install_done"
    if not done_mark.is_file():
        payload = {
            "ecid": ecid,
            "board": bm["board"],
            "ios_version": "26.7.5",
            "volume": "YGRoot26",
            "ts": int(time.time()),
            "source": "boot",
        }
        _atomic_write_text(done_mark, json.dumps(payload) + "\n")
    return 0


def cmd_update_os(ecid: str, board: str = "d111ap") -> int:
    bm = board_meta(board)
    ecid = resolve_ecid_strict(ecid or None, board=bm["board"], required=True)
    print(f"=== Update SystemOS Cryptex (os.dmg) — {bm['name']} ===", flush=True)
    boot_dir = BUILD_DIR / "boot" / ecid
    ensure_a10_ios26_boot_bundle(boot_dir, ecid, board=bm["board"])
    llb = boot_dir / "llb.img4"
    sep = RAW_DIR / "sep_17.7_j171ap.im4p"
    rd2_dmg = BUILD_DIR / "rd_stage2_17.dmg"
    for req in (llb, sep, rd2_dmg, BUILD_DIR / "26images" / "os.dmg"):
        if not _valid_file(req, 1):
            raise SystemExit(f"[!] Missing artifact: {req}")
    env = a10_host.tool_env({
        "YIGITZRA1N_A10_DEPS": str(DEPS_DIR),
        "YGR_P1_RAMDISK_FLAGS": "0x4000001",
    })
    cmd = [
        sys.executable, str(TOOLS_18 / "a10_boot.py"),
        "--llb", str(llb), "--sep", str(sep), "--ramdisk", str(rd2_dmg),
        "--ecid", ecid, "--board", bm["board"], "--no-overlay",
    ]
    _run_boot_with_stale_recovery(cmd, env, boot_dir, ecid, bm["board"])
    iproxy = _find_tool("iproxy") or "iproxy"
    _run([
        sys.executable, str(TOOLS_26 / "ygr_a10_install_ios26.py"),
        "--build-dir", str(BUILD_DIR),
        "--boot-dir", str(boot_dir),
        "--board", bm["board"],
        "--iproxy", iproxy,
        "--update-os-only",
    ], env=env)
    return 0


def cmd_fix_perms(ecid: str, board: str = "d111ap") -> int:
    bm = board_meta(board)
    ecid = resolve_ecid_strict(ecid or None, board=bm["board"], required=True)
    print(f"=== Fix Executable Permissions & rc.d Hooks — {bm['name']} ===", flush=True)
    boot_dir = BUILD_DIR / "boot" / ecid
    ensure_a10_ios26_boot_bundle(boot_dir, ecid, board=bm["board"])
    llb = boot_dir / "llb.img4"
    sep = RAW_DIR / "sep_17.7_j171ap.im4p"
    rd2_dmg = BUILD_DIR / "rd_stage2_17.dmg"
    ov_tar = BUILD_DIR / bm["overlay"]
    for req in (llb, sep, rd2_dmg, ov_tar):
        if not _valid_file(req, 1):
            raise SystemExit(f"[!] Missing artifact: {req}")
    env = a10_host.tool_env({
        "YIGITZRA1N_A10_DEPS": str(DEPS_DIR),
        "YGR_P1_RAMDISK_FLAGS": "0x4000001",
    })
    cmd = [
        sys.executable, str(TOOLS_18 / "a10_boot.py"),
        "--llb", str(llb), "--sep", str(sep), "--ramdisk", str(rd2_dmg),
        "--ecid", ecid, "--board", bm["board"], "--no-overlay",
    ]
    _run_boot_with_stale_recovery(cmd, env, boot_dir, ecid, bm["board"])
    iproxy = _find_tool("iproxy") or "iproxy"
    _run([
        sys.executable, str(TOOLS_26 / "ygr_a10_install_ios26.py"),
        "--build-dir", str(BUILD_DIR),
        "--boot-dir", str(boot_dir),
        "--board", bm["board"],
        "--iproxy", iproxy,
        "--fix-perms-only",
    ], env=env)
    return 0


def cmd_diag_crashes(ecid: str, board: str = "d111ap", no_reboot: bool = False) -> int:
    bm = board_meta(board)
    ecid = resolve_ecid_strict(ecid or None, board=bm["board"], required=True)
    print(f"=== Crash Log Diagnostics — {bm['name']} ===", flush=True)
    boot_dir = BUILD_DIR / "boot" / ecid
    ensure_a10_ios26_boot_bundle(boot_dir, ecid, board=bm["board"])
    llb = boot_dir / "llb.img4"
    sep = RAW_DIR / "sep_17.7_j171ap.im4p"
    rd2_dmg = BUILD_DIR / "rd_stage2_17.dmg"
    for req in (llb, sep, rd2_dmg):
        if not _valid_file(req, 1):
            raise SystemExit(f"[!] Missing artifact: {req}")
    env = a10_host.tool_env({
        "YIGITZRA1N_A10_DEPS": str(DEPS_DIR),
        "YGR_P1_RAMDISK_FLAGS": "0x4000001",
    })
    cmd = [
        sys.executable, str(TOOLS_18 / "a10_boot.py"),
        "--llb", str(llb), "--sep", str(sep), "--ramdisk", str(rd2_dmg),
        "--ecid", ecid, "--board", bm["board"], "--no-overlay",
    ]
    _run_boot_with_stale_recovery(cmd, env, boot_dir, ecid, bm["board"])
    iproxy = _find_tool("iproxy") or "iproxy"
    diag_cmd = [
        sys.executable, str(TOOLS_26 / "ygr_a10_install_ios26.py"),
        "--build-dir", str(BUILD_DIR),
        "--boot-dir", str(boot_dir),
        "--board", bm["board"],
        "--iproxy", iproxy,
        "--diag-crashes",
    ]
    if no_reboot:
        diag_cmd.append("--no-reboot")
    _run(diag_cmd, env=env)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="yigitzra1n iOS 26.7.5 A10 pipeline (d111ap/d101ap/d11ap/d10ap)")
    ap.add_argument("action", nargs="?", choices=["doctor", "prepare", "install", "upgrade", "boot", "update-os", "fix-perms", "diag-crashes"])
    ap.add_argument("--board", default="d111ap", choices=list(SUPPORTED_BOARDS))
    ap.add_argument("--ipsw-dir", default=os.environ.get("YIGITZRA1N_IPSW_DIR", DEFAULT_IPSW_DIR))
    ap.add_argument("--ecid", default="")
    ap.add_argument("--boot-args", default="")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--strict", action="store_true", help="Exit non-zero from doctor if required tools or disk are missing")
    ap.add_argument("--check-ready", choices=["install", "upgrade", "boot"], default=None, help="Verify prepare/install readiness without touching TSS or DFU")
    ap.add_argument("--perf-profile", default="balanced", choices=["balanced", "ultra", "stock"])
    ap.add_argument("--stage", type=int, choices=[1, 2], default=2)
    ap.add_argument("--no-reboot", action="store_true")
    args = ap.parse_args()

    if args.check_ready:
        verify_prepare_complete(args.board, mode=args.check_ready, ecid=args.ecid or None, force=args.force)
        print(f"OK   iOS 26.7.5 {args.board} ready for {args.check_ready}")
        return 0
    if not args.action:
        ap.error("action is required unless --check-ready is provided")

    if args.action == "doctor":
        return cmd_doctor(args.board, args.ipsw_dir, strict=args.strict)
    if args.action == "prepare":
        return cmd_prepare(args.board, args.ipsw_dir, force=args.force, perf_profile=args.perf_profile)
    if args.action == "install":
        return cmd_install(args.ecid, stage=args.stage, board=args.board)
    if args.action == "upgrade":
        return cmd_upgrade(args.ecid, board=args.board, force=args.force)
    if args.action == "boot":
        return cmd_boot(args.ecid, args.boot_args, board=args.board, force=args.force)
    if args.action == "update-os":
        return cmd_update_os(args.ecid, board=args.board)
    if args.action == "fix-perms":
        return cmd_fix_perms(args.ecid, board=args.board)
    if args.action == "diag-crashes":
        return cmd_diag_crashes(args.ecid, board=args.board, no_reboot=args.no_reboot)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

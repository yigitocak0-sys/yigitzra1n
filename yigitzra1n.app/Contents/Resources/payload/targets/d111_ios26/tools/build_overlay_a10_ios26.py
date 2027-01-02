#!/usr/bin/env python3
"""Assemble yigitzra1n iOS 26.7.5 (23H250) A10 overlay tars (d111ap / d101ap / d11ap / d10ap).

Follows the architecture of targets/d111_ios18/tools/build_overlay_a10.py.
Strict invariants:
- NEVER emits `./var/...` entries in the tar (always `./private/var/...`).
- Stages system apps directly into `./Applications/*.app` owned `0:0` (zero cloud icons).
- Automatic post-build tar verifier fails immediately on any `./var/` or `arm64e` violation.
- Stock thermal throttling stays ENABLED by default.
- Emits a JSON summary with `entries`, `bytes`, `var_violations`, `staged_components`.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import plistlib
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
from typing import Dict, List, Optional, Tuple
import zipfile

TOOLS_DIR = Path(__file__).resolve().parent
BASE_DIR = TOOLS_DIR.parent
REPO_ROOT = TOOLS_DIR.parents[2]
IOS18_TOOLS = REPO_ROOT / "targets" / "d111_ios18" / "tools"

for p in (TOOLS_DIR, IOS18_TOOLS):
    if p.is_dir() and str(p) not in sys.path:
        sys.path.insert(0, str(p))

import a10_overlay_bins_ios26 as bins26
import a10_overlay_plists_ios26 as plists26
import inject_sb_ccfix
import ygr_inject_dylibs_26 as inject26
import ygr_patch_mobileactivationd_26 as patch_ma26

try:
    import a10_host  # type: ignore
except ImportError:
    a10_host = None

SUPPORTED_BOARDS = ("d111ap", "d101ap", "d11ap", "d10ap")
QC_BOARDS = ("d11ap", "d10ap")

DEPS_DIR = Path(os.environ.get("YIGITZRA1N_IOS26_DEPS", str(REPO_ROOT / "deps_ios26")))
BUILD_DIR = REPO_ROOT / "build" / "d111_ios26"
COMPILED_DIR = BASE_DIR / "compiled"
PROCURSUS_CACHE = REPO_ROOT / ".cache" / "procursus"
YGR_APP_BUILD = BUILD_DIR / "yigitzra1n.app"
YGR_APP_ZIP = REPO_ROOT / "targets" / "d111_ios18" / "assets" / "yigitzra1n-app.zip"
SPRINGBOARD_REL = "System/Library/CoreServices/SpringBoard.app/SpringBoard"
MOBILEACTIVATIOND_REL = "usr/libexec/mobileactivationd"
SPRINGBOARD_INJECT_DYLIBS = (
    "/usr/lib/libygr_ccfix.dylib",
    "/usr/lib/libyigitzra1n_sb.dylib",
)
ROOT26_DAEMON_RELS = (
    "usr/libexec/audiomxd",
    "usr/libexec/locationd",
    "usr/libexec/tipsd",
    "System/Library/Frameworks/CoreTelephony.framework/Support/CommCenter",
)
GMR_LAUNCHDAEMON_PLIST = {
    "Label": "com.yigitzra1n.gmr",
    "ProgramArguments": ["/usr/local/libexec/ios16_sshd_launcher", "--gmr-service"],
    "ProcessType": "Interactive",
    "LowPriorityIO": False,
    "LowPriorityBackgroundIO": False,
    "RunAtLoad": True,
    "KeepAlive": True,
    "UserName": "root",
    "GroupName": "wheel",
}

A10_18_DONOR_PATHS = (
    "System/Library/Extensions/AGXMetalA10.bundle",
    "System/Library/PrivateFrameworks/H9ISPServices.framework",
    "System/Library/MediaCapture/H9ISP.mediacapture",
    "System/Library/VideoProcessors/GNR.videoprocessor",
    "System/Library/VideoProcessors/HDR.videoprocessor",
    "usr/lib/18",
    "usr/lib/libTelephonyUtilDynamic.dylib",
    "usr/lib/libATCommandStudioDynamic.dylib",
)

MANDATORY_DONOR_EXECUTABLES = (
    "System/Library/PrivateFrameworks/H9ISPServices.framework/H9ISPServices",
    "System/Library/MediaCapture/H9ISP.mediacapture",
    "System/Library/VideoProcessors/GNR.videoprocessor",
    "System/Library/VideoProcessors/HDR.videoprocessor",
)
AGX_EXECUTABLE_REL = "System/Library/Extensions/AGXMetalA10.bundle/AGXMetalA10"

COMPILED_DYLIB_NAMES = (
    "libygr_camera.dylib",
    "libygr_cellular.dylib",
    "libygr_ccfix.dylib",
    "libygr_sensors.dylib",
    "libygr_tipsmodel.dylib",
    "libygr_audiofix.dylib",
    "libyigitzra1n_sb.dylib",
    "libygr_motion_ar.dylib",
)

MGCACHE_RESET_SH = """#!/cores/binpack/bin/sh
export PATH="/cores/binpack/usr/bin:/cores/binpack/bin:/usr/bin:/bin:/sbin:/usr/sbin"
# One-shot MobileGestalt cache reset on first boot for A10 iOS 26.7.5 overlay.
/sbin/mount -uw / 2>/dev/null || true
rm -f /private/var/containers/Shared/SystemGroup/systemgroup.com.apple.mobilegestaltcache/Library/Caches/com.apple.MobileGestalt.plist 2>/dev/null || true
rm -f /private/etc/rc.d/mgcache_reset.sh 2>/dev/null || true
exit 0
"""

YGR_JB_LINK_SH = """#!/cores/binpack/bin/sh
export PATH="/cores/binpack/usr/bin:/cores/binpack/bin:/usr/bin:/bin:/sbin:/usr/sbin"
if [ -d /usr/local/procursus ] && [ ! -e /var/jb ]; then
  /sbin/mount -uw / 2>/dev/null || true
  ln -sfn /usr/local/procursus /var/jb 2>/dev/null || true
fi
exit 0
"""

YGR_GMR_SH = """#!/cores/binpack/bin/sh
export PATH="/cores/binpack/usr/bin:/cores/binpack/bin:/usr/bin:/bin:/sbin:/usr/sbin"
if [ ! -S /var/run/yigitzra1n_gmr.sock ] && [ -x /usr/local/libexec/ios16_sshd_launcher ]; then
  if [ -f /Library/LaunchDaemons/com.yigitzra1n.gmr.plist ] && command -v launchctl >/dev/null 2>&1; then
    launchctl bootstrap system /Library/LaunchDaemons/com.yigitzra1n.gmr.plist 2>/dev/null || true
  fi
  if [ ! -S /var/run/yigitzra1n_gmr.sock ]; then
    /usr/local/libexec/ios16_sshd_launcher --gmr-service >/var/log/ygr_gmr.log 2>&1 &
  fi
fi
exit 0
"""

YGR_KILL_UICACHE_LOOP_SH = """#!/cores/binpack/bin/sh
export PATH="/cores/binpack/usr/bin:/cores/binpack/bin:/usr/bin:/bin:/sbin:/usr/sbin"
# Defensive POSIX guard stopping any try_uicache.sh spinning on missing palera1nLoader.app.
(
  i=0
  while [ "$i" -lt 30 ]; do
    if command -v pgrep >/dev/null 2>&1; then
      for pid in $(pgrep -f 'try_uicache\\.sh.*palera1nLoader\\.app' 2>/dev/null); do
        kill -9 "$pid" 2>/dev/null || true
      done
    else
      ps ax -o pid=,command= 2>/dev/null | while read -r pid cmd; do
        case "$cmd" in
          *try_uicache.sh*palera1nLoader.app*)
            [ -n "$pid" ] && kill -9 "$pid" 2>/dev/null || true
            ;;
        esac
      done
    fi
    sleep 2
    i=$((i + 1))
  done
) >/dev/null 2>&1 &
exit 0
"""

YGR_DEFAULT_HAPTICS_SH = """#!/cores/binpack/bin/sh
export PATH="/cores/binpack/usr/bin:/cores/binpack/bin:/usr/bin:/bin:/sbin:/usr/sbin"
PREF="/private/var/mobile/Library/Preferences/com.apple.preferences.sounds.plist"
if [ ! -e "$PREF" ]; then
  mkdir -p /private/var/mobile/Library/Preferences 2>/dev/null || true
  cat > "$PREF" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>effects-haptic</key>
	<true/>
	<key>ring-vibrate</key>
	<true/>
	<key>silent-vibrate</key>
	<true/>
</dict>
</plist>
EOF
  chown 501:501 "$PREF" 2>/dev/null || true
  chmod 0644 "$PREF" 2>/dev/null || true
fi
exit 0
"""


def copy_any(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.is_symlink():
        if dst.is_symlink() or dst.exists():
            dst.unlink()
        os.symlink(os.readlink(src), dst)
    else:
        if dst.is_symlink() or dst.exists():
            dst.unlink()
        shutil.copy2(src, dst)


def copy_tree_merge(src: Path, dst: Path) -> int:
    count = 0
    for root, dirs, files in os.walk(src):
        rel = os.path.relpath(root, src)
        tdir = dst if rel == "." else dst / rel
        tdir.mkdir(parents=True, exist_ok=True)
        for d in dirs:
            sp = Path(root) / d
            dp = tdir / d
            if sp.is_symlink():
                if dp.is_symlink() or dp.exists():
                    dp.unlink()
                os.symlink(os.readlink(sp), dp)
        for fn in files:
            copy_any(Path(root) / fn, tdir / fn)
            count += 1
    return count


def _is_var_violation(arcname: str) -> bool:
    norm = arcname
    while norm.startswith("./"):
        norm = norm[2:]
    norm = norm.lstrip("/")
    return norm == "var" or norm.startswith("var/")


def verify_overlay_tar(tar_path: Path) -> Dict[str, object]:
    entries = 0
    total_bytes = 0
    violations: List[str] = []
    apps_uid_bad: List[str] = []
    arm64e_violations: List[str] = []
    direct_apps = set()

    with tarfile.open(tar_path, "r:") as tf:
        for member in tf.getmembers():
            entries += 1
            total_bytes += member.size
            if _is_var_violation(member.name):
                violations.append(member.name)
            norm = member.name
            while norm.startswith("./"):
                norm = norm[2:]
            if norm.startswith("Applications/"):
                parts = norm.split("/")
                if len(parts) >= 2 and parts[1].endswith(".app"):
                    direct_apps.add(parts[1])
                if member.uid != 0 or member.gid != 0:
                    apps_uid_bad.append(f"{member.name}({member.uid}:{member.gid})")
            if member.isfile() and member.size >= 16:
                fh = tf.extractfile(member)
                if fh is not None:
                    hdr = fh.read(16)
                    if hdr[:4] == b"\xcf\xfa\xed\xfe":
                        sub = struct.unpack_from("<I", hdr, 8)[0] & 0x00FFFFFF
                        if sub == 2:
                            arm64e_violations.append(member.name)

    if violations:
        sample = ", ".join(violations[:10])
        raise ValueError(f"Tar contains forbidden ./var/ entries ({len(violations)}): {sample}")
    if apps_uid_bad:
        sample = ", ".join(apps_uid_bad[:10])
        raise ValueError(f"Tar contains non-root Applications entries ({len(apps_uid_bad)}): {sample}")
    if arm64e_violations:
        sample = ", ".join(arm64e_violations[:10])
        raise ValueError(f"Tar contains un-retargeted arm64e Mach-O binaries ({len(arm64e_violations)}): {sample}")

    return {
        "tar_path": str(tar_path),
        "entries": entries,
        "bytes": total_bytes,
        "var_violations": len(violations),
        "arm64e_violations": len(arm64e_violations),
        "apps_non_root": len(apps_uid_bad),
        "direct_apps_count": len(direct_apps),
    }


def write_overlay_tar(stage_dir: Path, out_tar: Path) -> None:
    """Create a deterministic uncompressed tar with `./` prefix and 0:0 ownership (incl. Applications/*.app)."""
    out_tar.parent.mkdir(parents=True, exist_ok=True)
    if (stage_dir / "var").exists() or (stage_dir / "var").is_symlink():
        raise ValueError("Refusing to pack forbidden var/ path: var")
    if a10_host is not None and a10_host.IS_LINUX and shutil.which("tar"):
        r = subprocess.run(
            ["tar", "--numeric-owner", "--owner=0", "--group=0", "--sort=name", "-cf", str(out_tar), "-C", str(stage_dir), "."],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        if r.returncode == 0 and out_tar.is_file() and out_tar.stat().st_size > 0:
            return
    with tarfile.open(out_tar, "w:") as tf:
        for root, dirs, files in os.walk(stage_dir):
            dirs.sort()
            files.sort()
            rel_root = os.path.relpath(root, stage_dir)
            items = [] if rel_root == "." else [Path(root)]
            items.extend(Path(root) / d for d in dirs if (Path(root) / d).is_symlink())
            items.extend(Path(root) / f for f in files)
            for item in items:
                rel = os.path.relpath(item, stage_dir).replace(os.sep, "/")
                if rel == "var" or rel.startswith("var/"):
                    raise ValueError(f"Refusing to pack forbidden var/ path: {rel}")
                arcname = "./" + rel
                tinfo = tf.gettarinfo(str(item), arcname=arcname)
                tinfo.uid = 0
                tinfo.gid = 0
                tinfo.uname = "root"
                tinfo.gname = "wheel"
                if item.is_file() and not item.is_symlink():
                    with open(item, "rb") as fh:
                        tf.addfile(tinfo, fh)
                else:
                    tf.addfile(tinfo)


def retarget_app_info_plists(stage: Path) -> int:
    """Lower UIRequiredDeviceCapabilities arm64e -> arm64 across all stage/Applications/*.app."""
    apps_root = stage / "Applications"
    if not apps_root.is_dir():
        return 0
    patched_plists = 0
    for app_dir in sorted(apps_root.iterdir()):
        if not app_dir.is_dir() or not app_dir.name.endswith(".app"):
            continue
        info_p = app_dir / "Info.plist"
        if not info_p.is_file():
            continue
        try:
            with info_p.open("rb") as fh:
                info = plistlib.load(fh)
        except Exception:
            continue
        if not isinstance(info, dict):
            continue
        caps = info.get("UIRequiredDeviceCapabilities")
        changed = False
        if isinstance(caps, list):
            new_caps = ["arm64" if c == "arm64e" else c for c in caps]
            if new_caps != caps:
                info["UIRequiredDeviceCapabilities"] = new_caps
                changed = True
        elif isinstance(caps, dict) and "arm64e" in caps:
            caps["arm64"] = caps.pop("arm64e")
            changed = True
        if changed:
            with info_p.open("wb") as fh:
                plistlib.dump(info, fh, fmt=plistlib.FMT_BINARY)
            os.chmod(info_p, 0o644)
            patched_plists += 1
    return patched_plists


def write_direct_system_apps_manifest(stage: Path) -> List[str]:
    """Write sorted <App>.app bundle names staged under Applications/ (excluding third-party apps)."""
    excluded = {"yigitzra1n.app", "Sileo.app"}
    apps_root = stage / "Applications"
    names: List[str] = []
    if apps_root.is_dir():
        names = sorted(
            d.name
            for d in apps_root.iterdir()
            if d.is_dir() and d.name.endswith(".app") and d.name not in excluded
        )
    manifest_dir = stage / "usr" / "local" / "share" / "yigitzra1n"
    manifest_dir.mkdir(parents=True, exist_ok=True)
    out_p = manifest_dir / "direct_system_apps.json"
    out_p.write_text(json.dumps(names, indent=2) + "\n", encoding="utf-8")
    os.chmod(out_p, 0o644)
    return names


def stage_se2_files(se2_dir: Path, stage: Path) -> Dict[str, int]:
    stats = {"iphone_files": 0, "direct_system_apps": 0}
    if not se2_dir.is_dir():
        return stats
    skip_prefixes = (
        "System/Library/ThermalMonitor",
    )
    for root, _, files in os.walk(se2_dir):
        for fn in files:
            src = Path(root) / fn
            rel = os.path.relpath(src, se2_dir).replace(os.sep, "/")
            if any(rel == sp or rel.startswith(sp + "/") for sp in skip_prefixes):
                continue
            if rel.startswith("var/"):
                rel = "private/" + rel
            if rel.startswith("private/var/staged_system_apps/"):
                # Place directly under /Applications/<App>.app (0:0) to eliminate cloud placeholder icons.
                sub = rel[len("private/var/staged_system_apps/"):]
                dst = stage / "Applications" / sub
                copy_any(src, dst)
                if not dst.is_symlink():
                    mode = src.stat().st_mode & 0o777
                    os.chmod(dst, 0o755 if (mode & 0o111) else 0o644)
                stats["direct_system_apps"] += 1
            elif rel.startswith("Applications/MobilePhone.app/"):
                dst = stage / rel
                copy_any(src, dst)
                if not dst.is_symlink():
                    mode = src.stat().st_mode & 0o777
                    os.chmod(dst, 0o755 if (mode & 0o111) else 0o644)
                stats["direct_system_apps"] += 1
            elif "~iphone" in rel.lower() or "iphone" in fn.lower():
                copy_any(src, stage / rel)
                stats["iphone_files"] += 1
    stats["app_info_plists_retargeted"] = retarget_app_info_plists(stage)
    # iPhone SE 2 fairplayd.H2 replaces iPad Pro A12X fairplayd.A2 (retargeted to arm64 before tar packing)
    fp_src = se2_dir / "usr/sbin/fairplayd.H2"
    if fp_src.is_file():
        fp_dst = stage / "usr/sbin/fairplayd.A2"
        copy_any(fp_src, fp_dst)
        os.chmod(fp_dst, 0o755)
        stats["fairplayd_a2"] = 1
    # Standalone arm64 Touch ID (Mesa) BKDM1 module recovered from SE 2 26.6.2 SystemOS DSC
    bkdm_src = se2_dir / "usr/lib/libBKDM1.dylib"
    if bkdm_src.is_file():
        bkdm_dst = stage / "usr/lib/libBKDM1.dylib"
        copy_any(bkdm_src, bkdm_dst)
        os.chmod(bkdm_dst, 0o755)
        stats["libbkdm1"] = 1
    return stats


def stage_ios15_files(ios15_dir: Path, stage: Path, model: str, is_qc: bool = False) -> Dict[str, int]:
    stats = {"hw_files": 0, "carrier_files": 0}
    if not ios15_dir.is_dir():
        return stats
    hw_dirs = (
        "usr/share/firmware/multitouch",
        "usr/share/firmware/wifi",
        "Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin",
        f"Library/Audio/Tunings/{model}",
        "Library/Audio/Tunings/Generic/Haptics",
        "System/Library/ThermalMonitor",
    )
    for sub in hw_dirs:
        src = ios15_dir / sub
        if src.is_dir():
            stats["hw_files"] += copy_tree_merge(src, stage / sub)
    # Qualcomm boards (d11ap/d10ap) skip Intel-only baseband/carrier overrides.
    if not is_qc:
        carrier_src = ios15_dir / "System/Library/Carrier Bundles/iPhone"
        if carrier_src.is_dir():
            stats["carrier_files"] += copy_tree_merge(carrier_src, stage / "System/Library/Carrier Bundles/iPhone")
    return stats


def stage_a10_18_donors(donors_dir: Path, stage: Path) -> Dict[str, object]:
    staged: List[str] = []
    missing: List[str] = []
    file_count = 0
    for rel in A10_18_DONOR_PATHS:
        src = donors_dir / rel
        if src.is_dir():
            file_count += copy_tree_merge(src, stage / rel)
            staged.append(rel)
        elif src.is_file() or src.is_symlink():
            copy_any(src, stage / rel)
            file_count += 1
            staged.append(rel)
        else:
            missing.append(rel)
    missing_execs = [rel for rel in MANDATORY_DONOR_EXECUTABLES if not (stage / rel).is_file()]
    if missing_execs:
        raise RuntimeError(f"Incomplete A10 18.7.13 donor bundle(s), missing executables: {missing_execs}")
    return {"files": file_count, "staged": staged, "missing": missing}


def stage_tvos26_agx(tvos26_agx_dir: Path, stage: Path) -> Dict[str, object]:
    """Overlay native iOS 26 / Metal 373.7.0 AGXMetalA10.bundle from tvOS 26.6.1 OTA."""
    src_bundle = tvos26_agx_dir / "System/Library/Extensions/AGXMetalA10.bundle"
    if not src_bundle.is_dir() or not (src_bundle / "AGXMetalA10").is_file():
        return {"staged": False, "reason": "tvos26_agx_not_found"}
    dst_bundle = stage / "System/Library/Extensions/AGXMetalA10.bundle"
    if dst_bundle.exists():
        shutil.rmtree(dst_bundle)
    count = copy_tree_merge(src_bundle, dst_bundle)
    os.chmod(dst_bundle / "AGXMetalA10", 0o755)
    return {"staged": True, "files": count, "bin_size": (dst_bundle / "AGXMetalA10").stat().st_size}


def retarget_stage_arm64(stage: Path) -> Dict[str, object]:
    """Retarget any arm64e Mach-O binaries in the overlay stage (e.g. SE 2 apps, plugins, fairplayd.A2) to A10 arm64."""
    import ygr_arm64_retarget_26 as ret26

    res = ret26.retarget_tree(stage)
    if res.get("failed", 0):
        raise RuntimeError(f"Overlay arm64e->arm64 retargeting failed on {res['failed']} binaries: {res}")
    return {
        "scanned": res.get("total", res.get("scanned", 0)),
        "converted": res.get("retargeted", res.get("converted", 0)),
        "failed": res.get("failed", 0),
    }


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def stage_compiled_dylibs(compiled_dir: Path, stage: Path) -> Dict[str, object]:
    staged: List[str] = []
    if not compiled_dir.is_dir():
        return {"staged": staged, "manifest_written": False}
    for name in COMPILED_DYLIB_NAMES:
        src = compiled_dir / name
        if src.is_file():
            dst = stage / "usr" / "lib" / name
            copy_any(src, dst)
            os.chmod(dst, 0o755)
            staged.append(name)
    for pinned in ("libygr_ccfix.dylib", "libyigitzra1n_sb.dylib"):
        src = compiled_dir / pinned
        dst = stage / "usr" / "lib" / pinned
        if src.is_file() and (not dst.is_file() or _sha256_file(src) != _sha256_file(dst)):
            raise RuntimeError(f"Staged {dst} does not match {src}")
    manifest_dir = stage / "usr" / "local" / "share" / "yigitzra1n"
    manifest_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema": 1,
        "target": "a10_ios26",
        "build": "23H250",
        "compiled_dir": str(compiled_dir),
        "compiled_dylibs": staged,
        "thermal_throttling": "stock_enabled",
    }
    (manifest_dir / "compiled_manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return {"staged": staged, "manifest_written": True}


def _app_build_mtime() -> float:
    for cand in (YGR_APP_BUILD / "Info.plist", YGR_APP_BUILD):
        if cand.exists():
            return cand.stat().st_mtime
    return -1.0


def stage_yigitzra1n_app(stage: Path) -> str:
    dst = stage / "Applications" / "yigitzra1n.app"
    has_build = YGR_APP_BUILD.is_dir()
    has_zip = YGR_APP_ZIP.is_file()
    use_build = False
    if has_build and has_zip:
        use_build = _app_build_mtime() > YGR_APP_ZIP.stat().st_mtime
    elif has_build:
        use_build = True

    if use_build:
        if dst.exists():
            shutil.rmtree(dst)
        copy_tree_merge(YGR_APP_BUILD, dst)
        source_used = str(YGR_APP_BUILD)
    elif has_zip:
        if dst.exists():
            shutil.rmtree(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(YGR_APP_ZIP, "r") as zf:
            zf.extractall(dst.parent)
        source_used = str(YGR_APP_ZIP)
    else:
        return "missing"

    if dst.is_dir():
        for root, dirs, files in os.walk(dst):
            os.chmod(root, 0o755)
            for d in dirs:
                os.chmod(os.path.join(root, d), 0o755)
            for fn in files:
                fp = os.path.join(root, fn)
                if not os.path.islink(fp):
                    is_exec = fn in ("yigitzra1n", "yigitzra1n-helper") or fn.endswith(".dylib")
                    os.chmod(fp, 0o755 if is_exec else 0o644)
    return source_used


def _resolve_or_build_helper_bin(name: str, src_rel: str, ent_rel: str, ident: str, tmp_dir: Path) -> Optional[Path]:
    candidates = (
        REPO_ROOT / "build" / "bin" / name,
        BUILD_DIR / "compiled" / name,
        COMPILED_DIR / name,
        REPO_ROOT / "build" / "d111_ios18" / "compiled" / name,
    )
    for cand in candidates:
        if cand.is_file():
            return cand

    if YGR_APP_ZIP.is_file():
        with zipfile.ZipFile(YGR_APP_ZIP, "r") as zf:
            matches = [m for m in zf.namelist() if m.endswith("/" + name) or m == name]
            if matches:
                out_p = tmp_dir / name
                out_p.write_bytes(zf.read(matches[0]))
                os.chmod(out_p, 0o755)
                return out_p

    src_p = REPO_ROOT / src_rel
    ent_p = REPO_ROOT / ent_rel
    if not src_p.is_file():
        return None
    dev_dir = Path("/Applications/Xcode.app/Contents/Developer")
    clang = dev_dir / "Toolchains/XcodeDefault.xctoolchain/usr/bin/clang"
    sdks = sorted((dev_dir / "Platforms/iPhoneOS.platform/Developer/SDKs").glob("iPhoneOS*.sdk"))
    if not clang.is_file() or not sdks:
        return None
    out_p = tmp_dir / name
    subprocess.run(
        [
            str(clang),
            "-isysroot", str(sdks[-1]),
            "-target", "arm64-apple-ios15.0",
            "-O2",
            str(src_p),
            "-o", str(out_p),
        ],
        check=True,
    )
    if a10_host is not None:
        a10_host.sign_macho(str(out_p), ident, ent_plist=str(ent_p) if ent_p.is_file() else None, der=True)
    elif shutil.which("codesign"):
        cmd = ["codesign", "-f", "-s", "-", "--identifier", ident]
        if ent_p.is_file():
            cmd += ["--entitlements", str(ent_p)]
        cmd.append(str(out_p))
        subprocess.run(cmd, check=True, capture_output=True)
    os.chmod(out_p, 0o755)
    return out_p


def stage_gmr_and_tools(stage: Path, tmp_dir: Path) -> Dict[str, object]:
    stats: Dict[str, object] = {
        "ios16_sshd_launcher": False,
        "yigitzra1n_givemeroot": False,
        "gmr_plist": False,
        "sileo_givemeroot": False,
    }
    launcher = _resolve_or_build_helper_bin(
        "ios16_sshd_launcher",
        "src/ios16_sshd_launcher.c",
        "entitlements/sshd_launcher.entitlements.plist",
        "com.yigitzra1n.sshd_launcher",
        tmp_dir,
    )
    if launcher is not None:
        dst_launcher = stage / "usr" / "local" / "libexec" / "ios16_sshd_launcher"
        copy_any(launcher, dst_launcher)
        os.chmod(dst_launcher, 0o755)
        stats["ios16_sshd_launcher"] = True

    gmr_cli = _resolve_or_build_helper_bin(
        "yigitzra1n_givemeroot",
        "src/yigitzra1n_givemeroot.c",
        "entitlements/givemeroot.entitlements.plist",
        "com.yigitzra1n.givemeroot",
        tmp_dir,
    )
    if gmr_cli is not None:
        dst_gmr = stage / "usr" / "local" / "bin" / "yigitzra1n_givemeroot"
        copy_any(gmr_cli, dst_gmr)
        os.chmod(dst_gmr, 0o755)
        stats["yigitzra1n_givemeroot"] = True
        sileo_app = stage / "Applications" / "Sileo.app"
        if sileo_app.is_dir():
            sileo_gmr = sileo_app / "giveMeRoot"
            copy_any(gmr_cli, sileo_gmr)
            os.chmod(sileo_gmr, 0o4755)
            stats["sileo_givemeroot"] = True

    ld_dir = stage / "Library" / "LaunchDaemons"
    ld_dir.mkdir(parents=True, exist_ok=True)
    gmr_pl_path = ld_dir / "com.yigitzra1n.gmr.plist"
    gmr_pl_path.write_bytes(plistlib.dumps(GMR_LAUNCHDAEMON_PLIST, fmt=plistlib.FMT_XML))
    os.chmod(gmr_pl_path, 0o644)
    stats["gmr_plist"] = True
    return stats


def stage_root26_patch_inputs(root26_mount: Path, stage: Path) -> List[str]:
    """Copy SpringBoard, mobileactivationd, and injectable daemons from root26_mount before arm64 retargeting."""
    copied: List[str] = []
    for rel in (SPRINGBOARD_REL, MOBILEACTIVATIOND_REL, *ROOT26_DAEMON_RELS):
        src = root26_mount / rel
        if not src.is_file():
            continue
        dst = stage / rel
        copy_any(src, dst)
        os.chmod(dst, 0o755)
        copied.append(rel)
    return copied


def stage_springboard_injected(root26_mount: Optional[Path], stage: Path) -> Dict[str, object]:
    """Inject libygr_ccfix.dylib + libyigitzra1n_sb.dylib into SpringBoard with full entitlements preserved."""
    sb_stage = stage / SPRINGBOARD_REL
    sb_orig = (root26_mount / SPRINGBOARD_REL) if (root26_mount is not None and (root26_mount / SPRINGBOARD_REL).is_file()) else None
    if not sb_stage.is_file():
        if sb_orig is None:
            return {"staged": False, "reason": "springboard_not_found"}
        copy_any(sb_orig, sb_stage)
        os.chmod(sb_stage, 0o755)
    res = inject_sb_ccfix.inject_springboard_weak_many(
        sb_stage,
        SPRINGBOARD_INJECT_DYLIBS,
        sb_stage,
        resign=True,
        bundle_id="com.apple.springboard",
        ent_source=sb_orig if sb_orig is not None else sb_stage,
        min_ent_bytes=40960,
    )
    return {"staged": True, **res}


def stage_mobileactivationd_patched(root26_mount: Optional[Path], stage: Path) -> Dict[str, object]:
    """Patch mobileactivationd dynamically to preserve valid activation records and verify."""
    ma_stage = stage / MOBILEACTIVATIOND_REL
    ma_orig = (root26_mount / MOBILEACTIVATIOND_REL) if (root26_mount is not None and (root26_mount / MOBILEACTIVATIOND_REL).is_file()) else None
    if not ma_stage.is_file():
        if ma_orig is None:
            return {"patched": False, "reason": "mobileactivationd_not_found"}
        copy_any(ma_orig, ma_stage)
        os.chmod(ma_stage, 0o755)
    patches = patch_ma26.patch_mobileactivationd_file(str(ma_stage), str(ma_stage))
    os.chmod(ma_stage, 0o755)
    if not patch_ma26.verify_mobileactivationd_patched(ma_stage.read_bytes()):
        raise RuntimeError("Post-patch verification failed for usr/libexec/mobileactivationd")
    return {
        "patched": True,
        "patch_count": len(patches),
        "verified": True,
    }


def stage_procursus(stage: Path, tmp_dir: Path) -> str:
    """Resolve and stage Procursus/ElleKit/Sileo from .cache/procursus/ (auto-downloading if absent)."""
    bs_zst = PROCURSUS_CACHE / "bootstrap-iphoneos-arm64.tar.zst"
    deb_dir = PROCURSUS_CACHE / "debs"
    has_ek = deb_dir.is_dir() and any(
        fn.startswith("ellekit_") and fn.endswith(".deb")
        for fn in os.listdir(deb_dir)
    )
    resolve_py = REPO_ROOT / "scripts" / "resolve_procursus_debs.py"
    if (not bs_zst.is_file() or not has_ek) and resolve_py.is_file():
        try:
            subprocess.check_call([
                sys.executable, str(resolve_py),
                "--cache-dir", str(PROCURSUS_CACHE),
            ])
        except Exception as exc:
            print(f"[!] Warning: resolve_procursus_debs.py failed ({exc})", flush=True)
    if not bs_zst.is_file():
        return "missing_bootstrap"
    zstd_bin = None
    if a10_host is not None:
        zstd_bin = a10_host.find_host_bin("zstd")
    zstd_bin = zstd_bin or shutil.which("zstd")
    if not zstd_bin:
        return "missing_zstd"

    jb_tmp = tmp_dir / "procursus_stage"
    jb_tmp.mkdir(parents=True, exist_ok=True)
    p1 = subprocess.Popen([zstd_bin, "-dc", str(bs_zst)], stdout=subprocess.PIPE)
    p2 = subprocess.Popen(["tar", "-C", str(jb_tmp), "-xf", "-"], stdin=p1.stdout)
    assert p1.stdout is not None
    p1.stdout.close()
    if p2.wait() != 0 or p1.wait() != 0:
        return "extract_failed"

    jb_src = jb_tmp / "var" / "jb"
    if not jb_src.is_dir():
        return "missing_var_jb"

    stage_debs = REPO_ROOT / "scripts" / "stage_procursus_debs.py"
    deb_dir = PROCURSUS_CACHE / "debs"
    if stage_debs.is_file() and deb_dir.is_dir():
        py_bin = sys.executable
        for cand in (
            REPO_ROOT / ".venv" / "bin" / "python3",
            Path.home() / "Library" / "Application Support" / "yigitzra1n" / ".venv" / "bin" / "python3",
            Path.home() / ".local" / "share" / "yigitzra1n" / ".venv" / "bin" / "python3",
        ):
            if cand.is_file():
                chk = subprocess.run([str(cand), "-c", "import pyimg4"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                if chk.returncode == 0:
                    py_bin = str(cand)
                    break
        subprocess.check_call([
            py_bin,
            str(stage_debs),
            "--stage-root", str(jb_src),
            "--deb-dir", str(deb_dir),
            "--fallback-ent", str(REPO_ROOT / "entitlements" / "sshd_launcher.entitlements.plist"),
        ])

    sileo_src = jb_src / "Applications" / "Sileo.app"
    if sileo_src.is_dir():
        sileo_dst = stage / "Applications" / "Sileo.app"
        if sileo_dst.exists():
            shutil.rmtree(sileo_dst)
        sileo_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(sileo_src), str(sileo_dst))
        gmr_cli = _resolve_or_build_helper_bin(
            "yigitzra1n_givemeroot",
            "src/yigitzra1n_givemeroot.c",
            "entitlements/givemeroot.entitlements.plist",
            "com.yigitzra1n.givemeroot",
            tmp_dir,
        )
        if gmr_cli is not None:
            copy_any(gmr_cli, sileo_dst / "giveMeRoot")
        for bname, mode in (("Sileo", 0o755), ("giveMeRoot", 0o4755)):
            bp = sileo_dst / bname
            if bp.is_file():
                os.chmod(bp, mode)
        os.symlink("/Applications/Sileo.app", sileo_src)

    proc_dst = stage / "usr" / "local" / "procursus"
    if proc_dst.exists():
        shutil.rmtree(proc_dst)
    proc_dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(jb_src), str(proc_dst))

    sources_dir = proc_dst / "etc" / "apt" / "sources.list.d"
    sources_dir.mkdir(parents=True, exist_ok=True)
    (sources_dir / "sileo.sources").write_text(
        "Types: deb\nURIs: https://havoc.app/\nSuites: ./\nComponents:\n\n"
        "Types: deb\nURIs: https://repo.chariz.com/\nSuites: ./\nComponents:\n\n"
        "Types: deb\nURIs: https://ellekit.space/\nSuites: ./\nComponents:\nTrusted: yes\n\n"
        "Types: deb\nURIs: https://opa334.github.io/\nSuites: ./\nComponents:\nTrusted: yes\n\n"
        "Types: deb\nURIs: http://apt.thebigboss.org/repofiles/cydia/\nSuites: stable\nComponents: main\nTrusted: yes\n\n"
        "Types: deb\nURIs: https://www.tigisoftware.com/\nSuites: ./\nComponents:\nTrusted: yes\n",
        encoding="utf-8",
    )

    # Patch ElleKit pspawn.dylib to skip DriverKit so userspace reboot preserves Wi-Fi.
    ek_pspawn_p = proc_dst / "usr" / "lib" / "ellekit" / "pspawn.dylib"
    if ek_pspawn_p.is_file():
        ek_raw = ek_pspawn_p.read_bytes()
        ek_old = b"jailbreakd\x00\x00\x00\x00\x00\xea"
        ek_new = b"DriverKit\x00\x00\x00\x00\x00\x00\xe9"
        ek_cnt = ek_raw.count(ek_old)
        if ek_cnt in (1, 2):
            ek_pspawn_p.write_bytes(ek_raw.replace(ek_old, ek_new))
            if a10_host is not None:
                a10_host.sign_macho(str(ek_pspawn_p), "pspawn.dylib")
            elif shutil.which("codesign"):
                subprocess.run(
                    ["codesign", "-f", "-s", "-", "--identifier", "pspawn.dylib", "--pagesize", "4096", str(ek_pspawn_p)],
                    check=True,
                    capture_output=True,
                )
            os.chmod(ek_pspawn_p, 0o644)
            print(f"  [+] Patched ElleKit pspawn.dylib ({ek_cnt} slice(s)) to skip DriverKit", flush=True)

    # Stage libygr_motion_ar.dylib + libygr_motion_ar_26.plist into ElleKit TweakInject
    # so Measure.app and ARKit/CoreMotion clients receive AOP report expansion.
    mar_src = COMPILED_DIR / "libygr_motion_ar.dylib"
    mar_plist_src = TARGET_DIR / "src" / "dylibs" / "libygr_motion_ar_26.plist"
    if mar_src.is_file() and mar_plist_src.is_file():
        ti_dir = proc_dst / "usr" / "lib" / "TweakInject"
        ti_dir.mkdir(parents=True, exist_ok=True)
        mar_dst = ti_dir / "libygr_motion_ar.dylib"
        mar_plist_dst = ti_dir / "libygr_motion_ar.plist"
        copy_any(mar_src, mar_dst)
        copy_any(mar_plist_src, mar_plist_dst)
        os.chmod(mar_dst, 0o755)
        os.chmod(mar_plist_dst, 0o644)
        print("  [+] Staged libygr_motion_ar.dylib + libygr_motion_ar_26.plist into ElleKit TweakInject", flush=True)

    return "staged"


def stage_boot_hooks(stage: Path) -> List[str]:
    rcd = stage / "private" / "etc" / "rc.d"
    rcd.mkdir(parents=True, exist_ok=True)
    hooks = {
        "mgcache_reset.sh": MGCACHE_RESET_SH,
        "01_ygr_jb_link.sh": YGR_JB_LINK_SH,
        "02_ygr_gmr.sh": YGR_GMR_SH,
        "03_ygr_kill_uicache_loop.sh": YGR_KILL_UICACHE_LOOP_SH,
        "04_ygr_default_haptics.sh": YGR_DEFAULT_HAPTICS_SH,
    }
    for name, body in hooks.items():
        if "awk" in body:
            raise ValueError(f"Hook {name} must be POSIX-only (no awk)")
        p = rcd / name
        with p.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(body)
        os.chmod(p, 0o755)
    return sorted(hooks.keys())


def _run_self_test() -> int:
    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        # 1. Valid tar with direct Applications/*.app owned 0:0 should pass.
        good_tar = td_p / "good.tar"
        with tarfile.open(good_tar, "w:") as tf:
            data = b"ok\n"
            info = tarfile.TarInfo("./Applications/Test.app/Test")
            info.size = len(data)
            info.uid = 0
            info.gid = 0
            info.mode = 0o755
            tf.addfile(info, io.BytesIO(data))
        res = verify_overlay_tar(good_tar)
        assert res["var_violations"] == 0, "Expected 0 var violations"
        assert res["apps_non_root"] == 0, "Expected 0 non-root app entries"
        assert res["direct_apps_count"] == 1, "Expected 1 direct app"
        assert res["entries"] == 1, "Expected 1 entry"

        # 2. Forbidden ./var/ entry must raise ValueError.
        bad_tar = td_p / "bad.tar"
        with tarfile.open(bad_tar, "w:") as tf:
            data = b"bad\n"
            info = tarfile.TarInfo("./var/staged_system_apps/Test.app/Test")
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
        rejected = False
        try:
            verify_overlay_tar(bad_tar)
        except ValueError:
            rejected = True
        assert rejected, "Validator failed to reject ./var/ entry!"

        # 3. write_overlay_tar must also refuse stage_dir/var/ directly.
        bad_stage = td_p / "bad_stage"
        (bad_stage / "var" / "tmp").mkdir(parents=True)
        (bad_stage / "var" / "tmp" / "x").write_text("x", encoding="utf-8")
        writer_rejected = False
        try:
            write_overlay_tar(bad_stage, td_p / "out_bad.tar")
        except ValueError:
            writer_rejected = True
        assert writer_rejected, "Writer failed to reject var/ directory!"

    print(json.dumps({"self_test": "PASS", "good_tar_verified": True, "bad_var_rejected": True}, indent=2))
    return 0


def stage_intel_carrier_files(f15_cb: Path, stage: Path) -> Dict[str, int]:
    """Extract signed Intel ICE16 PRI overrides from iOS 15.8.8 Carrier Bundles into /usr/share/yigitzra1n/cellular/pri."""
    pri_root = stage / "usr" / "share" / "yigitzra1n" / "cellular" / "pri"
    cb_stage = stage / "System" / "Library" / "Carrier Bundles" / "iPhone"
    pri_root.mkdir(parents=True, exist_ok=True)
    pri_cnt = 0
    ov_cnt = 0
    link_cnt = 0
    for bdir in sorted(f15_cb.glob("*.bundle")):
        bname = bdir.name
        if bdir.is_symlink():
            link_tgt = os.readlink(bdir)
            dst_link = cb_stage / bname
            if not dst_link.exists() and not dst_link.is_symlink():
                resolved_tgt = (cb_stage / link_tgt).resolve()
                if resolved_tgt.exists():
                    cb_stage.mkdir(parents=True, exist_ok=True)
                    os.symlink(link_tgt, dst_link)
                    link_cnt += 1
            continue
        if not bdir.is_dir() or bname == "Default.bundle":
            continue
        ov_path = bdir / "overrides_D101_D111.plist"
        sig_path = bdir / "signatures" / "overrides_D101_D111.plist"
        if not (ov_path.is_file() and sig_path.is_file()):
            continue
        try:
            with ov_path.open("rb") as fh:
                ov = plistlib.load(fh)
        except Exception:
            continue
        if not isinstance(ov, dict):
            continue
        fn = ov.get("DerPriFileName")
        ver = ov.get("DerPriFileVersion")
        if fn and ver:
            pri_src = bdir / str(fn)
            if pri_src.is_file():
                dst_b = pri_root / bname
                (dst_b / "signatures").mkdir(parents=True, exist_ok=True)
                info_p = bdir / "Info.plist"
                if info_p.is_file():
                    shutil.copy2(info_p, dst_b / "Info.plist")
                shutil.copy2(ov_path, dst_b / "overrides_D101_D111.plist")
                shutil.copy2(pri_src, dst_b / str(fn))
                shutil.copy2(sig_path, dst_b / "signatures" / "overrides_D101_D111.plist")
                (dst_b / "pri").write_text(f"{fn}\n{ver}\n", encoding="utf-8")
                pri_cnt += 1
        dst_cb_bundle = cb_stage / bname
        if dst_cb_bundle.is_dir() and not dst_cb_bundle.is_symlink():
            dst_ov = dst_cb_bundle / "overrides_D101_D111.plist"
            if not dst_ov.exists():
                shutil.copy2(ov_path, dst_ov)
                (dst_cb_bundle / "signatures").mkdir(parents=True, exist_ok=True)
                dst_sig = dst_cb_bundle / "signatures" / "overrides_D101_D111.plist"
                if not dst_sig.exists():
                    shutil.copy2(sig_path, dst_sig)
                ov_cnt += 1
    return {"pri_bundles": pri_cnt, "overrides_copied": ov_cnt, "mnc_links": link_cnt}


def _resolve_f15_sub(deps_dir: Path, board: str) -> str:
    preferred = f"15files_{board[:-2]}"
    if (deps_dir / preferred / "files").is_dir():
        return preferred
    return "15files_d101" if board in ("d101ap", "d10ap") else "15files_d111"


def build_overlay(
    board: str,
    deps_dir: Path,
    out_tar: Path,
    root26_mount: Optional[Path] = None,
    apply_binpatches: bool = False,
    perf_profile: str = "balanced",
) -> Dict[str, object]:
    model = plists26.BOARD_TO_MODEL[board]
    is_qc = board in QC_BOARDS
    se2_dir = deps_dir / "se2_26" / "files"
    f15_sub = _resolve_f15_sub(deps_dir, board)
    ios15_dir = deps_dir / f15_sub / "files"
    donors_dir = deps_dir / "a10_18_donors" / "files"

    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        stage = td_p / "stage"
        stage.mkdir(parents=True, exist_ok=True)

        staged_components: Dict[str, object] = {}
        staged_components["se2_26"] = stage_se2_files(se2_dir, stage)
        staged_components["ios15_hw"] = stage_ios15_files(ios15_dir, stage, model, is_qc=is_qc)
        staged_components["f15_sub"] = f15_sub
        staged_components["is_qc"] = is_qc
        se2_carrier = se2_dir / "System/Library/Carrier Bundles/iPhone"
        if se2_carrier.is_dir():
            staged_components["ios15_hw"]["se2_carrier_files"] = copy_tree_merge(
                se2_carrier, stage / "System/Library/Carrier Bundles/iPhone"
            )
        if not is_qc:
            f15_cb = ios15_dir / "System/Library/Carrier Bundles/iPhone"
            if f15_cb.is_dir():
                staged_components["intel_carrier_pri"] = stage_intel_carrier_files(f15_cb, stage)
        se2_country = se2_dir / "System/Library/CountryBundles/iPhone"
        if se2_country.is_dir():
            staged_components["ios15_hw"]["se2_country_files"] = copy_tree_merge(
                se2_country, stage / "System/Library/CountryBundles/iPhone"
            )
        staged_components["a10_18_donors"] = stage_a10_18_donors(donors_dir, stage)
        tvos26_agx_dir = deps_dir / "tvos26_agx" / "files"
        staged_components["tvos26_agx"] = stage_tvos26_agx(tvos26_agx_dir, stage)
        if not (stage / AGX_EXECUTABLE_REL).is_file():
            raise RuntimeError(f"Missing runnable AGXMetalA10 executable after staging donors + tvos26_agx: {AGX_EXECUTABLE_REL}")
        staged_components["compiled_dylibs"] = stage_compiled_dylibs(COMPILED_DIR, stage)
        staged_components["yigitzra1n_app"] = stage_yigitzra1n_app(stage)
        staged_components["procursus"] = stage_procursus(stage, td_p)
        staged_components["gmr"] = stage_gmr_and_tools(stage, td_p)
        staged_components["boot_hooks"] = stage_boot_hooks(stage)

        if root26_mount is not None and root26_mount.is_dir():
            staged_components["plists"] = plists26.stage_all_plists(
                board=board,
                root26_mount=root26_mount,
                ios15_dir=ios15_dir,
                se2_dir=se2_dir,
                out_dir=stage,
                perf_profile=perf_profile,
            )
            bin_report = bins26.run_audit(
                root26_mount=root26_mount,
                se2_dir=se2_dir,
                ios15_dir=ios15_dir,
                selected=list(bins26.TARGETS.keys()),
                apply_changes=apply_binpatches,
                out_dir=stage if apply_binpatches else None,
            )
            staged_components["binpatches"] = {
                "mode": bin_report["mode"],
                "unmatched_targets": bin_report["unmatched_targets"],
                "optional_unmatched_targets": bin_report.get("optional_unmatched_targets", []),
                "missing_targets": bin_report["missing_targets"],
            }
            if apply_binpatches and bin_report["unmatched_targets"]:
                print(
                    f"  [!] WARNING: Unmatched required binary patch target(s): {bin_report['unmatched_targets']}",
                    file=sys.stderr,
                    flush=True,
                )
                critical_23h250 = {
                    "ModuleACM", "MechPasscode", "coreauthd",
                    "AppleCredentialManagerDaemon", "accessoryd_matching",
                    "usermanagerd", "powerd", "watchdogd",
                }
                crit_bad = [t for t in bin_report["unmatched_targets"] if t in critical_23h250]
                if crit_bad:
                    raise RuntimeError(f"Critical 23H250 binary patch rules failed to match: {crit_bad}")
            staged_components["root26_patch_inputs"] = stage_root26_patch_inputs(root26_mount, stage)
        else:
            staged_components["plists"] = "skipped_no_root26_mount"
            staged_components["binpatches"] = "skipped_no_root26_mount"
            staged_components["root26_patch_inputs"] = []

        staged_components["app_info_plists_retargeted"] = retarget_app_info_plists(stage)
        staged_components["direct_system_apps"] = len(write_direct_system_apps_manifest(stage))
        staged_components["arm64_retarget"] = retarget_stage_arm64(stage)

        if root26_mount is not None and root26_mount.is_dir():
            staged_components["springboard_injected"] = stage_springboard_injected(root26_mount, stage)
            staged_components["mobileactivationd"] = stage_mobileactivationd_patched(root26_mount, stage)
        else:
            staged_components["springboard_injected"] = "skipped_no_root26_mount"
            staged_components["mobileactivationd"] = "skipped_no_root26_mount"

        staged_components["injected_dylibs"] = inject26.inject_overlay_targets(
            stage_dir=stage,
            compiled_dir=COMPILED_DIR,
            root26_mount=root26_mount if (root26_mount is not None and root26_mount.is_dir()) else None,
        )

        write_overlay_tar(stage, out_tar)
        verify = verify_overlay_tar(out_tar)
        summary: Dict[str, object] = {
            "board": board,
            "model": model,
            "is_qc": is_qc,
            "build": "23H250",
            "thermal_throttling": "stock_enabled",
            "entries": verify["entries"],
            "bytes": verify["bytes"],
            "var_violations": verify["var_violations"],
            "arm64e_violations": verify["arm64e_violations"],
            "apps_non_root": verify["apps_non_root"],
            "direct_apps_count": verify["direct_apps_count"],
            "out_tar": str(out_tar),
            "staged_components": staged_components,
        }
        return summary


def build_display_update(root: Path, deps: Path, out_tar: Path) -> Dict[str, object]:
    """Package only the two signed files changed on an existing A10 system."""
    from verify_arm64_clean import verify_thin_macho_bytes
    from ygr_extract_agx_runnable import IMAGE

    driver = IMAGE.lstrip("/")
    cache = deps / "tvos26_agx"
    if "compute_dispatch=uniform-v1" not in (cache / ".complete").read_text().splitlines():
        raise ValueError("Refresh the tvOS AGX extraction before creating the update")
    payload = {}
    for name in (driver, "usr/libexec/MTLAssetUpgraderD"):
        data = (root / name).read_bytes()
        if name == driver and data != (cache / "files" / name).read_bytes():
            raise ValueError("AGX in root does not match the generated driver")
        result = verify_thin_macho_bytes(data, name)
        if not result["checked"] or any(result[k] for k in ("arm64e_headers", "auth_fixups", "opcodes")):
            raise ValueError(f"Invalid A10 payload {name} {result}")
        payload[name] = data
    out_tar.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(out_tar, "w:") as tf:
        for name, data in payload.items():
            info = tarfile.TarInfo("./" + name)
            info.uname, info.gname = "root", "wheel"
            info.mode, info.size = 0o755, len(data)
            tf.addfile(info, io.BytesIO(data))
    return verify_overlay_tar(out_tar)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description="Build yigitzra1n iOS 26.7.5 (23H250) A10 overlay tar."
    )
    ap.add_argument("--board", default="d111ap", choices=list(SUPPORTED_BOARDS))
    ap.add_argument("--deps-dir", type=Path, default=DEPS_DIR)
    ap.add_argument("--root26-mount", type=Path, default=None, help="Mounted iPadOS 26.7.5 root.dmg")
    ap.add_argument("--out-tar", type=Path, default=None)
    ap.add_argument("--perf-profile", default="balanced", choices=["balanced", "ultra", "stock"])
    ap.add_argument("--display-only", action="store_true", help="Package AGX and MTLAssetUpgraderD from a rebuilt root")
    ap.add_argument("--apply-binpatches", action="store_true", help="Apply verified arm64 patches (never blind-patches)")
    ap.add_argument("--summary-json", type=Path, default=None, help="Optional JSON summary output path")
    ap.add_argument("--self-test", action="store_true", help="Run ./var/ tar validator self-test and exit")
    args = ap.parse_args(argv)

    if args.self_test:
        return _run_self_test()

    if args.display_only:
        if not args.root26_mount or args.apply_binpatches:
            ap.error("--display-only requires --root26-mount and excludes --apply-binpatches")
        out_tar = args.out_tar or (BUILD_DIR / f"ygr_display_{args.board}.tar")
        summary = build_display_update(args.root26_mount, args.deps_dir, out_tar)
    else:
        out_tar = args.out_tar or (BUILD_DIR / f"ygr_overlay_{args.board}.tar")
        summary = build_overlay(
            board=args.board,
            deps_dir=args.deps_dir,
            out_tar=out_tar,
            root26_mount=args.root26_mount,
            apply_binpatches=args.apply_binpatches,
            perf_profile=args.perf_profile,
        )
    payload = json.dumps(summary, indent=2, sort_keys=True)
    if args.summary_json is not None:
        args.summary_json.parent.mkdir(parents=True, exist_ok=True)
        args.summary_json.write_text(payload + "\n", encoding="utf-8")
    print(payload)
    return 0


if __name__ == "__main__":
    sys.exit(main())

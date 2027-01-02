#!/usr/bin/env python3
from __future__ import annotations
import argparse
import glob
import json
import os
import plistlib
import shutil
import stat
import struct
import subprocess
import sys
import tempfile

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
V5_ROOT = os.path.dirname(os.path.dirname(BASE))
DEPS_DIR = os.environ.get("YIGITZRA1N_A10_DEPS") or os.path.join(V5_ROOT, "build", "d111_ios18", "deps")
sys.path.insert(0, os.path.join(BASE, "tools"))
import a10_host
import a10_overlay_bins as binpatches
from a10_overlay_bins import (
    patch_batteryusageui,
    patch_corespeechd,
    patch_lockdownd,
    patch_mobilephone_binary,
    patch_moduleacm,
    patch_powerd,
    patch_thermalmonitord,
    patch_virtualaudio_avap,
)
import a10_overlay_plists as resources
from a10_overlay_plists import (
    convert_avcapture_plist,
    convert_camerasetup_plist,
    patch_haptics_plist,
    patch_loctable_iphone,
)
import macho_lc
import a10_patchfinder as pf
import ygr_arm64_retarget as retarget

ROOT_DMG = os.path.join(DEPS_DIR, "18images", "root.dmg")
F15_DIR = os.path.join(DEPS_DIR, "15files", "files")
SE2_DIR = os.path.join(DEPS_DIR, "se2_18", "extracted")
DYLIBS_DIR = os.path.join(V5_ROOT, "build", "d111_ios18", "compiled")
YGR_APP_SRC = os.path.join(V5_ROOT, "build", "yigitzra1n.app")
SSH_KEY_DIR = os.path.join(DEPS_DIR, "ssh")
OUT_TAR = os.path.join(V5_ROOT, "build", "d111_ios18", "ygr_overlay_d111.tar")

MODEL_DIR = "D111"
MODEL_UPPER = "D111AP"

def ensure_ssh_key() -> tuple[str, str]:
    os.makedirs(SSH_KEY_DIR, exist_ok=True)
    priv = os.path.join(SSH_KEY_DIR, "ygr_a10_ed25519")
    pub = priv + ".pub"
    if not os.path.exists(pub):
        subprocess.check_call(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "yigitzra1n-7p", "-f", priv])
    return priv, pub

def copy_any(src: str, dst: str):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.islink(src):
        if os.path.lexists(dst):
            os.remove(dst)
        os.symlink(os.readlink(src), dst)
    else:
        if os.path.lexists(dst):
            os.remove(dst)
        shutil.copy2(src, dst)

def copy_tree_merge(src: str, dst: str):
    for root, dirs, files in os.walk(src):
        rel = os.path.relpath(root, src)
        tdir = dst if rel == "." else os.path.join(dst, rel)
        os.makedirs(tdir, exist_ok=True)
        for d in dirs:
            sp = os.path.join(root, d)
            dp = os.path.join(tdir, d)
            if os.path.islink(sp):
                if os.path.lexists(dp):
                    os.remove(dp)
                os.symlink(os.readlink(sp), dp)
        for f in files:
            copy_any(os.path.join(root, f), os.path.join(tdir, f))

def _load_plist_safe(path: str):
    try:
        with open(path, "rb") as f:
            data = plistlib.load(f)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def generate_d79_tunings(tunings_dir: str, src_prefix: str) -> int:
    if not os.path.isdir(tunings_dir):
        return 0
    prefix = f"{src_prefix.lower()}-"
    written = 0
    for sub in ("VPV5", "AU"):
        sub_dir = os.path.join(tunings_dir, sub)
        if not os.path.isdir(sub_dir):
            continue
        for name in sorted(os.listdir(sub_dir)):
            if not name.startswith(prefix):
                continue
            src = os.path.join(sub_dir, name)
            if os.path.islink(src) or not os.path.isfile(src):
                continue
            dst = os.path.join(sub_dir, "d79-" + name[len(prefix):])
            raw = open(src, "rb").read()
            out_bytes = raw
            try:
                obj = plistlib.loads(raw)
                if isinstance(obj, dict):
                    for key in ("name", "displayname"):
                        val = obj.get(key)
                        if isinstance(val, str) and val.startswith(prefix):
                            obj[key] = "d79-" + val[len(prefix):]
                    out_bytes = plistlib.dumps(obj, fmt=plistlib.FMT_BINARY)
            except Exception:
                out_bytes = raw
            if os.path.lexists(dst):
                os.remove(dst)
            with open(dst, "wb") as df:
                df.write(out_bytes)
            os.chmod(dst, 0o644)
            written += 1
    return written


def _prepare_linux_ldid_wrapper(td: str) -> dict[str, str]:
    env = os.environ.copy()
    if a10_host.IS_MACOS:
        return env
    real_ldid = shutil.which("ldid") or os.path.join(V5_ROOT, "tools", "host_bin", "linux-x86_64", "ldid")
    if not real_ldid or not os.path.isfile(real_ldid):
        return env
    wrap_dir = os.path.join(td, "ldid_wrap")
    os.makedirs(wrap_dir, exist_ok=True)
    wrap_p = os.path.join(wrap_dir, "ldid")
    wrap_src = f"""#!{sys.executable}
from __future__ import annotations
import os, plistlib, subprocess, sys, tempfile

REAL = {real_ldid!r}
args = sys.argv[1:]

def extract_first_plist(raw):
    s = raw.find(b"<?xml")
    if s < 0:
        s = raw.find(b"<plist")
    if s < 0:
        return None
    e = raw.find(b"</plist>", s)
    if e < 0:
        return None
    cand = raw[s : e + len(b"</plist>")] + b"\\n"
    try:
        plistlib.loads(cand)
        return cand
    except Exception:
        return None

if len(args) >= 2 and args[0] == "-e":
    proc = subprocess.run([REAL, *args], capture_output=True)
    if proc.returncode == 0 and proc.stdout:
        clean = extract_first_plist(proc.stdout)
        if clean is not None:
            sys.stdout.buffer.write(clean)
            raise SystemExit(0)
    sys.stdout.buffer.write(proc.stdout)
    sys.stderr.buffer.write(proc.stderr)
    raise SystemExit(proc.returncode)

tmp_paths = []
new_args = []
try:
    for a in args:
        if a.startswith("-S") and len(a) > 2 and os.path.isfile(a[2:]):
            p = a[2:]
            raw = open(p, "rb").read()
            clean = extract_first_plist(raw)
            if clean is not None and clean != raw:
                fd, tp = tempfile.mkstemp(prefix="ygr_ent_", suffix=".plist")
                os.write(fd, clean)
                os.close(fd)
                tmp_paths.append(tp)
                new_args.append("-S" + tp)
                continue
        new_args.append(a)
    raise SystemExit(subprocess.call([REAL, *new_args]))
finally:
    for tp in tmp_paths:
        try:
            os.remove(tp)
        except OSError:
            pass
"""
    with open(wrap_p, "w", encoding="utf-8") as wf:
        wf.write(wrap_src)
    os.chmod(wrap_p, 0o755)
    env["PATH"] = wrap_dir + os.pathsep + env.get("PATH", "")
    return env


def stage_intel_carrier_files(f15_cb: str, stage: str):
    cell_out = os.path.join(stage, "usr", "share", "yigitzra1n", "cellular")
    pri_root = os.path.join(cell_out, "pri")
    gri_bundle = os.path.join(cell_out, "gri_bundle")
    os.makedirs(pri_root, exist_ok=True)
    pri_cnt = 0
    skipped: dict[str, list[str]] = {}

    def record_skip(reason: str, name: str):
        skipped.setdefault(reason, []).append(name)

    for bdir in sorted(glob.glob(os.path.join(f15_cb, "*.bundle"))):
        bname = os.path.basename(bdir)
        if os.path.islink(bdir) or not os.path.isdir(bdir) or bname == "Default.bundle":
            continue
        ov_path = os.path.join(bdir, "overrides_D101_D111.plist")
        sig_path = os.path.join(bdir, "signatures", "overrides_D101_D111.plist")
        if not os.path.exists(ov_path):
            record_skip("missing_overrides", bname)
            continue
        if not os.path.exists(sig_path):
            record_skip("missing_signature", bname)
            continue
        ov = _load_plist_safe(ov_path)
        if ov is None:
            record_skip("invalid_overrides_plist", bname)
            continue
        fn = ov.get("DerPriFileName")
        ver = ov.get("DerPriFileVersion")
        if not (fn and ver):
            record_skip("missing_pri_meta", bname)
            continue
        pri_src = os.path.join(bdir, fn)
        if not os.path.exists(pri_src):
            record_skip("missing_pri_file", f"{bname}:{fn}")
            continue
        dst_b = os.path.join(pri_root, bname)
        sig_dir = os.path.join(dst_b, "signatures")
        os.makedirs(sig_dir, exist_ok=True)
        info_p = os.path.join(bdir, "Info.plist")
        if os.path.exists(info_p):
            shutil.copy2(info_p, os.path.join(dst_b, "Info.plist"))
        shutil.copy2(ov_path, os.path.join(dst_b, "overrides_D101_D111.plist"))
        shutil.copy2(pri_src, os.path.join(dst_b, fn))
        shutil.copy2(sig_path, os.path.join(sig_dir, "overrides_D101_D111.plist"))
        d79_sig_ln = os.path.join(sig_dir, "overrides_D79.plist")
        if os.path.lexists(d79_sig_ln):
            os.remove(d79_sig_ln)
        os.symlink("overrides_D101_D111.plist", d79_sig_ln)
        with open(os.path.join(dst_b, "pri"), "w") as pf:
            pf.write(f"{fn}\n{ver}\n")
        pri_cnt += 1

    def15 = os.path.join(f15_cb, "Default.bundle")
    ov_def = os.path.join(def15, "overrides_D101_D111.plist")
    gri_info = "none"
    if os.path.exists(ov_def):
        ov = _load_plist_safe(ov_def)
        if ov is None:
            record_skip("invalid_overrides_plist", "Default.bundle")
        else:
            gri = ov.get("GRIFileName")
            gver = ov.get("GRIVersion")
            if gri and gver and os.path.exists(os.path.join(def15, gri)):
                os.makedirs(os.path.join(gri_bundle, "signatures"), exist_ok=True)
                shutil.copy2(os.path.join(def15, gri), os.path.join(gri_bundle, gri))
                c15_p = os.path.join(def15, "signatures", "common.plist")
                if os.path.exists(c15_p):
                    shutil.copy2(c15_p, os.path.join(gri_bundle, "signatures", "common.plist"))
                info15_p = os.path.join(def15, "Info.plist")
                if os.path.exists(info15_p):
                    shutil.copy2(info15_p, os.path.join(gri_bundle, "Info.plist"))
                with open(os.path.join(cell_out, "gri"), "w") as gf:
                    gf.write(f"{gri}\n{gver}\n")
                gri_info = f"{gri} {gver}"
            else:
                record_skip("missing_gri", "Default.bundle")
    else:
        record_skip("missing_overrides", "Default.bundle")

    print(
        f"  [+] Staged {pri_cnt} Intel PRIs (with D79 sig links) + isolated GRI ({gri_info}); "
        f"SE 2 Carrier Bundles preserved untouched"
    )
    if skipped:
        summary = ", ".join(f"{reason}={len(names)}" for reason, names in sorted(skipped.items()))
        print(f"  [!] Skipped Intel carrier profiles: {summary}")
        for reason, names in sorted(skipped.items()):
            sample = ", ".join(names[:8])
            more = f" (+{len(names) - 8} more)" if len(names) > 8 else ""
            print(f"      - {reason}: {sample}{more}")


ROOT18_FILES = [
    "System/Library/Frameworks/LocalAuthentication.framework/Support/ModulePlugins/ModuleACM.bundle/ModuleACM",
    "usr/libexec/lockdownd",
    "System/Library/CoreServices/powerd.bundle/powerd",
    "System/Library/PreferenceBundles/BatteryUsageUI.bundle/BatteryUsageUI",
    "usr/libexec/thermalmonitord",
    "System/Library/PrivateFrameworks/CoreSpeech.framework/corespeechd",
    "System/Library/Frameworks/CoreTelephony.framework/Support/CommCenter",
    "System/Library/CoreServices/SpringBoard.app/SpringBoard",
    "usr/libexec/locationd",
    "usr/libexec/tipsd",
    "usr/libexec/audiomxd",
    "private/var/staged_system_apps/Camera.app/Camera",
    *resources.ROOT_PLISTS,
    "System/Library/FeatureFlags/Domain/MessageProtection.plist",
    "usr/sbin/fairplayd.A2",
]

def main():
    global F15_DIR, OUT_TAR, MODEL_DIR, MODEL_UPPER
    ap = argparse.ArgumentParser()
    ap.add_argument("--board", default="d111ap", choices=["d111ap", "d101ap", "d11ap", "d10ap"])
    args = ap.parse_args()
    is_small = args.board in ("d101ap", "d10ap")
    is_qc = args.board in ("d11ap", "d10ap")
    model_map = {
        "d111ap": ("D111", "D111AP", "ygr_overlay_d111.tar", "iPhone 7 Plus (D111AP)"),
        "d101ap": ("D101", "D101AP", "ygr_overlay_d101.tar", "iPhone 7 (D101AP)"),
        "d11ap":  ("D11",  "D11AP",  "ygr_overlay_d11.tar",  "iPhone 7 Plus Qualcomm (D11AP)"),
        "d10ap":  ("D10",  "D10AP",  "ygr_overlay_d10.tar",  "iPhone 7 Qualcomm (D10AP)"),
    }
    MODEL_DIR, MODEL_UPPER, out_name, dev_label = model_map[args.board]
    F15_DIR = os.path.join(DEPS_DIR, "15files_d101" if is_small else "15files", "files")
    OUT_TAR = os.path.join(V5_ROOT, "build", "d111_ios18", out_name)

    assert os.path.exists(ROOT_DMG), f"Missing {ROOT_DMG}"
    assert os.path.isdir(F15_DIR), f"Missing {F15_DIR}"
    assert os.path.isdir(SE2_DIR), f"Missing {SE2_DIR}"

    _, ssh_pub = ensure_ssh_key()

    with tempfile.TemporaryDirectory() as td:
        mnt = os.path.join(td, "mnt18")
        stage = os.path.join(td, "stage")
        os.makedirs(mnt)
        os.makedirs(stage)

        dev = None
        if a10_host.IS_MACOS:
            print("[*] Mounting iPadOS 18.7.12 root.dmg read-only...")
            dev = subprocess.check_output(
                ["hdiutil", "attach", "-readonly", "-nobrowse", "-noautoopen", "-noverify",
                 "-imagekey", "diskimage-class=CRawDiskImage", "-mountpoint", mnt, ROOT_DMG], text=True
            ).splitlines()[0].split()[0]
        else:
            print("[*] Extracting required iPadOS 18.7.12 files from root.dmg via apfs-tool (userspace)...")
            a10_host.extract_apfs_subset_linux(ROOT_DMG, mnt, rel_paths=ROOT18_FILES)

        try:
            def pull18(rel: str, keep_orig: bool = False) -> str:
                src = os.path.join(mnt, rel)
                dst = os.path.join(stage, rel)
                copy_any(src, dst)
                if keep_orig:
                    copy_any(src, dst + ".orig")
                return dst

            print("[1/7] Applying core iOS 18.7.12 binary patches...")
            patch_moduleacm(pull18("System/Library/Frameworks/LocalAuthentication.framework/Support/ModulePlugins/ModuleACM.bundle/ModuleACM", True), td)
            patch_lockdownd(pull18("usr/libexec/lockdownd", True), td)
            patch_powerd(pull18("System/Library/CoreServices/powerd.bundle/powerd", True), td)
            patch_batteryusageui(pull18("System/Library/PreferenceBundles/BatteryUsageUI.bundle/BatteryUsageUI", True))
            patch_thermalmonitord(pull18("usr/libexec/thermalmonitord", True), td)
            patch_corespeechd(pull18("System/Library/PrivateFrameworks/CoreSpeech.framework/corespeechd", False), td)

            print("[2/7] Staging yigitzra1n dylibs and injecting target binaries...")
            for dname in ("libygr_camera.dylib", "libygr_cellular.dylib", "libygr_sensors.dylib", "libygr_tipsmodel.dylib", "libygr_audiofix.dylib"):
                src_d = os.path.join(DYLIBS_DIR, dname)
                if os.path.exists(src_d):
                    dst = os.path.join(stage, "usr", "lib", dname)
                    copy_any(src_d, dst)
                    os.chmod(dst, 0o755)
            sb_dylib_src = os.path.join(DYLIBS_DIR, "libyigitzra1n_sb.dylib")
            if os.path.exists(sb_dylib_src):
                dst_sb_d = os.path.join(stage, "usr", "lib", "libyigitzra1n_sb.dylib")
                copy_any(sb_dylib_src, dst_sb_d)
                os.chmod(dst_sb_d, 0o755)

            gmr_src = os.path.join(DYLIBS_DIR, "ios16_sshd_launcher")
            if os.path.exists(gmr_src):
                gmr_dst = os.path.join(stage, "usr", "local", "libexec", "ios16_sshd_launcher")
                copy_any(gmr_src, gmr_dst)
                os.chmod(gmr_dst, 0o755)
                ld_dir = os.path.join(stage, "Library", "LaunchDaemons")
                os.makedirs(ld_dir, exist_ok=True)
                gmr_plist = {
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
                gmr_pl_path = os.path.join(ld_dir, "com.yigitzra1n.gmr.plist")
                plistlib.dump(gmr_plist, open(gmr_pl_path, "wb"), fmt=plistlib.FMT_XML)
                os.chmod(gmr_pl_path, 0o644)
                print("  [+] Staged /usr/local/libexec/ios16_sshd_launcher + com.yigitzra1n.gmr.plist")

            try:
                pol_path = os.path.join(V5_ROOT, "src", "yigitzra1n_app", "a10_perf_policy.json")
                if os.path.isfile(pol_path):
                    pol = json.loads(open(pol_path, "r", encoding="utf-8").read())
                    board_low = args.board.lower()
                    model_key = {"d111ap": "D111", "d11ap": "D11", "d101ap": "D101", "d10ap": "D10"}.get(board_low, "D111")
                    ram_gb = 3 if board_low.startswith("d11") else 2
                    disabled_list = []
                    missing_list = []
                    ld_out = os.path.join(stage, "System", "Library", "LaunchDaemons")
                    os.makedirs(ld_out, exist_ok=True)
                    for lbl, exe in sorted(pol.get("balanced", {}).items()):
                        rel_pl = f"System/Library/LaunchDaemons/{lbl}.plist"
                        try:
                            src_pl = pull18(rel_pl, False)
                        except OSError:
                            src_pl = None
                        if not src_pl or not os.path.isfile(src_pl):
                            missing_list.append(lbl)
                            continue
                        raw_b = open(src_pl, "rb").read()
                        pl_obj = plistlib.loads(raw_b)
                        if not isinstance(pl_obj, dict):
                            missing_list.append(lbl)
                            continue
                        p_args = pl_obj.get("ProgramArguments")
                        p_exe = pl_obj.get("Program") or (p_args[0] if isinstance(p_args, list) and p_args else "")
                        if pl_obj.get("Label") != lbl or p_exe != exe:
                            missing_list.append(lbl)
                            continue
                        orig_dst = os.path.join(ld_out, f"{lbl}.plist.ygr.orig")
                        cur_dst = os.path.join(ld_out, f"{lbl}.plist")
                        with open(orig_dst, "wb") as f_orig:
                            f_orig.write(raw_b)
                        os.chmod(orig_dst, 0o644)
                        pl_obj["Disabled"] = True
                        pl_obj["RunAtLoad"] = False
                        with open(cur_dst, "wb") as f_cur:
                            plistlib.dump(pl_obj, f_cur, fmt=plistlib.FMT_BINARY)
                        os.chmod(cur_dst, 0o644)
                        disabled_list.append(lbl)
                    j_rel = f"System/Library/LaunchDaemons/com.apple.jetsamproperties.{model_key}.plist"
                    jetsam_map = {}
                    try:
                        j_src = pull18(j_rel, False)
                    except OSError:
                        j_src = None
                    if j_src and os.path.isfile(j_src):
                        j_raw = open(j_src, "rb").read()
                        j_obj = plistlib.loads(j_raw)
                        if isinstance(j_obj, dict) and isinstance(j_obj.get("Version4"), dict):
                            for sec, caps in pol.get("limits_mb", {}).items():
                                ov = j_obj["Version4"].get(sec, {}).get("Override", {})
                                if not isinstance(ov, dict):
                                    continue
                                for j_lbl, lims in caps.items():
                                    ent = ov.get(j_lbl)
                                    if not isinstance(ent, dict):
                                        continue
                                    act_lim, inact_lim = lims[:2] if ram_gb == 2 else lims[2:]
                                    for k, v in list(ent.items()):
                                        if k in ("ActiveHardMemoryLimit", "ActiveSoftMemoryLimit",
                                                 "WidgetRenderer_PrioritizedRenderingSoftMemoryLimit",
                                                 "WidgetRenderer_HighMemorySoftMemoryLimit"):
                                            lim = act_lim
                                        elif k in ("InactiveHardMemoryLimit", "InactiveSoftMemoryLimit"):
                                            lim = inact_lim
                                        else:
                                            continue
                                        if type(v) is int and v > lim:
                                            ent[k] = lim
                            j_orig = os.path.join(ld_out, f"com.apple.jetsamproperties.{model_key}.plist.ygr.orig")
                            j_cur = os.path.join(ld_out, f"com.apple.jetsamproperties.{model_key}.plist")
                            with open(j_orig, "wb") as fo:
                                fo.write(j_raw)
                            os.chmod(j_orig, 0o644)
                            with open(j_cur, "wb") as fc:
                                plistlib.dump(j_obj, fc, fmt=plistlib.FMT_BINARY)
                            os.chmod(j_cur, 0o644)
                            jetsam_map[model_key] = {"ram_gb": ram_gb}
                    perf_dir = os.path.join(stage, "usr", "local", "share", "yigitzra1n")
                    os.makedirs(perf_dir, exist_ok=True)
                    perf_state = {
                        "schema": 2,
                        "profile": "balanced",
                        "board": board_low,
                        "model": model_key,
                        "ram_gb": ram_gb,
                        "reduced_blur": False,
                        "jetsam": jetsam_map,
                        "disabled_daemons": sorted(disabled_list),
                        "missing_daemons": sorted(missing_list),
                    }
                    with open(os.path.join(perf_dir, "perf_profile.json"), "w", encoding="utf-8") as pf:
                        json.dump(perf_state, pf, sort_keys=True)
                    os.chmod(os.path.join(perf_dir, "perf_profile.json"), 0o644)
                    print(f"  [+] Pre-baked iOS 18 balanced perf profile ({len(disabled_list)} daemons, jetsam={bool(jetsam_map)})")
            except (NameError, TypeError, AttributeError, KeyError):
                raise
            except Exception as _perf_exc:
                print(f"  [!] WARNING: Pre-baked iOS 18 perf profile failed: {_perf_exc}", file=sys.stderr)

            sudo_shim_src = os.path.join(DYLIBS_DIR, "ygr_sudo_shim")
            if os.path.exists(sudo_shim_src):
                sudo_share = os.path.join(stage, "usr", "local", "share", "yigitzra1n")
                os.makedirs(sudo_share, exist_ok=True)
                sudo_dst = os.path.join(sudo_share, "ygr_sudo_shim")
                copy_any(sudo_shim_src, sudo_dst)
                os.chmod(sudo_dst, 0o755)

            cc_p = pull18("System/Library/Frameworks/CoreTelephony.framework/Support/CommCenter", True)
            cc_ent = os.path.join(td, "cc.ent")
            has_ent = macho_lc.dump_entitlements(cc_p, cc_ent)
            macho_lc.swap_dylib_path(cc_p, "/usr/appleinternal/lib/liblinkguard.dylib", "/usr/lib/libygr_cellular.dylib")
            macho_lc.resign(cc_p, "com.apple.CommCenter", cc_ent if has_ent else None)
            print("  [+] Patched CommCenter -> /usr/lib/libygr_cellular.dylib")

            sb_p = pull18("System/Library/CoreServices/SpringBoard.app/SpringBoard", True)
            sb_ent = os.path.join(td, "sb.ent")
            has_ent = macho_lc.dump_entitlements(sb_p, sb_ent)
            sb_orig_entry = open(sb_p, "rb").read()[0x568:0x578]
            macho_lc.add_weak_dylib(sb_p, "/usr/lib/libyigitzra1n_sb.dylib")
            macho_lc.resign(sb_p, "com.apple.springboard", sb_ent if has_ent else None)
            assert open(sb_p, "rb").read()[0x568:0x578] == sb_orig_entry, "SpringBoard entry point corrupted!"
            print("  [+] Patched SpringBoard -> /usr/lib/libyigitzra1n_sb.dylib (entry verified intact)")

            loc_p = pull18("usr/libexec/locationd", True)
            loc_ent = os.path.join(td, "loc.ent")
            has_ent = macho_lc.dump_entitlements(loc_p, loc_ent)
            macho_lc.add_weak_dylib(loc_p, "/usr/lib/libygr_sensors.dylib")
            macho_lc.resign(loc_p, "com.apple.locationd", loc_ent if has_ent else None)
            print("  [+] Patched locationd -> /usr/lib/libygr_sensors.dylib")

            if os.path.exists(os.path.join(stage, "usr", "lib", "libygr_tipsmodel.dylib")):
                tipsd_p = pull18("usr/libexec/tipsd", True)
                tipsd_ent = os.path.join(td, "tipsd.ent")
                has_ent = macho_lc.dump_entitlements(tipsd_p, tipsd_ent)
                macho_lc.add_weak_dylib(tipsd_p, "/usr/lib/libygr_tipsmodel.dylib")
                macho_lc.resign(tipsd_p, "com.apple.tipsd", tipsd_ent if has_ent else None)
                print("  [+] Patched tipsd -> /usr/lib/libygr_tipsmodel.dylib")

            if os.path.exists(os.path.join(stage, "usr", "lib", "libygr_audiofix.dylib")):
                amx_p = pull18("usr/libexec/audiomxd", True)
                amx_ent = os.path.join(td, "amx.ent")
                has_ent = macho_lc.dump_entitlements(amx_p, amx_ent)
                macho_lc.add_weak_dylib(amx_p, "/usr/lib/libygr_audiofix.dylib")
                macho_lc.resign(amx_p, "com.apple.audiomxd", amx_ent if has_ent else None)
                print("  [+] Patched audiomxd -> /usr/lib/libygr_audiofix.dylib")

            cam_src = os.path.join(mnt, "private/var/staged_system_apps/Camera.app/Camera")
            cam_dst = os.path.join(stage, "usr/share/yigitzra1n/Camera")
            copy_any(cam_src, cam_dst)
            cam_ent = os.path.join(td, "cam.ent")
            has_ent = macho_lc.dump_entitlements(cam_dst, cam_ent)
            macho_lc.add_weak_dylib(cam_dst, "/usr/lib/libygr_camera.dylib")
            macho_lc.resign(cam_dst, "com.apple.camera", cam_ent if has_ent else None)
            os.chmod(cam_dst, 0o755)
            print("  [+] Staged patched Camera binary -> /usr/share/yigitzra1n/Camera")

            print(f"[3/7] Staging {dev_label} 15.8.8 hardware files...")
            copy_tree_merge(os.path.join(F15_DIR, "usr/share/firmware/multitouch"), os.path.join(stage, "usr/share/firmware/multitouch"))
            copy_tree_merge(
                os.path.join(F15_DIR, "usr/share/firmware/wifi/C-4355__s-C0"),
                os.path.join(stage, "System/Library/DriverExtensions/com.apple.DriverKit-AppleBCMWLAN.dext/Firmware/C-4355__s-C0"),
            )
            copy_tree_merge(os.path.join(F15_DIR, "Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin"), os.path.join(stage, "Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin"))
            va_bin = os.path.join(stage, "Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin/VirtualAudio")
            if os.path.exists(va_bin):
                patch_virtualaudio_avap(va_bin, td)
            tunings_dst = os.path.join(stage, f"Library/Audio/Tunings/{MODEL_DIR}")
            copy_tree_merge(os.path.join(F15_DIR, f"Library/Audio/Tunings/{MODEL_DIR}"), tunings_dst)
            vp_src_prefix = "d10" if is_small else "d11"
            d79_cnt = generate_d79_tunings(tunings_dst, vp_src_prefix)
            print(f"  [+] Generated {d79_cnt} d79-* VPV5/AU tuning binary plists from {vp_src_prefix}-* in {MODEL_DIR}")
            hapt_p = os.path.join(tunings_dst, "Haptics/hapticengineconfig.plist")
            if os.path.exists(hapt_p):
                patch_haptics_plist(hapt_p)
            for j in ("J171", "J172", "D79"):
                lp = os.path.join(stage, "Library/Audio/Tunings", j)
                os.makedirs(os.path.dirname(lp), exist_ok=True)
                if os.path.lexists(lp): os.remove(lp)
                os.symlink(MODEL_DIR, lp)

            resources.stage_cameras(F15_DIR, mnt, stage, MODEL_DIR)
            resources.patch_virtual_audio_flags(pull18(str(resources.VIRTUAL_AUDIO)))

            mp_ff = pull18("System/Library/FeatureFlags/Domain/MessageProtection.plist")
            mp_pl = plistlib.load(open(mp_ff, "rb"))
            mp_pl.pop("KyberInTheSEPRegisteredKeys", None)
            mp_pl.pop("KyberInTheSEPRatchetingKeys", None)
            plistlib.dump(mp_pl, open(mp_ff, "wb"))

            resources.stage_profiles(mnt, stage)
            resources.stage_thermal(F15_DIR, mnt, SE2_DIR, stage, MODEL_DIR)

            print("[4/7] Staging SE 2 18.7.8 ~iphone files, MobilePhone.app & fairplayd.H2...")
            se2_copied = 0
            se2_skip_prefixes = (
                "Applications/MobilePhone.app",
                "usr/sbin/fairplayd.H2",
                "System/Library/Carrier Bundles",
                "System/Library/CountryBundles",
                "System/Library/ThermalMonitor",
            )
            for sroot, _, sfiles in os.walk(SE2_DIR):
                for sfn in sfiles:
                    src = os.path.join(sroot, sfn)
                    rel = os.path.relpath(src, SE2_DIR)
                    if any(rel == sp or rel.startswith(sp + "/") for sp in se2_skip_prefixes):
                        continue
                    if rel == "System/Library/PrivateFrameworks/ControlCenterUI.framework/DefaultModuleSettings~iphone.plist":
                        continue
                    if "~iphone" in rel.lower() or "iphone" in sfn.lower():
                        copy_any(src, os.path.join(stage, rel))
                        se2_copied += 1
            for kb_rel in (
                "System/Library/PrivateFrameworks/TextInputUI.framework/KBLayouts_iPhone.dat",
                "System/Library/TextInput/KBLayouts_iPhone.dat",
            ):
                kb_src = os.path.join(SE2_DIR, kb_rel)
                if os.path.exists(kb_src):
                    copy_any(kb_src, os.path.join(stage, kb_rel))
            for logo in glob.glob(os.path.join(F15_DIR, "System/Library/PrivateFrameworks/ProgressUI.framework/apple-logo*~iphone.png")):
                dst = os.path.join(stage, "System/Library/PrivateFrameworks/ProgressUI.framework", os.path.basename(logo))
                if not os.path.exists(dst):
                    copy_any(logo, dst)
            if not is_small:
                for wdir in glob.glob(os.path.join(stage, "Library/Wallpaper/Collections/*~iphone.wallpaperCollection/Wallpapers/*-375w-667h@2x~iphone.wallpaper")):
                    dst_w = wdir.replace("375w-667h@2x~iphone", "414w-736h@3x~iphone")
                    if not os.path.exists(dst_w):
                        copy_tree_merge(wdir, dst_w)
                        for fn in list(os.listdir(dst_w)):
                            if "375w-667h@2x~iphone" in fn:
                                os.rename(os.path.join(dst_w, fn), os.path.join(dst_w, fn.replace("375w-667h@2x~iphone", "414w-736h@3x~iphone")))
                        wp = os.path.join(dst_w, "Wallpaper.plist")
                        if os.path.exists(wp):
                            wpl = plistlib.load(open(wp, "rb"))
                            def rw(o):
                                if isinstance(o, str): return o.replace("375w-667h@2x~iphone", "414w-736h@3x~iphone")
                                if isinstance(o, dict): return {k: rw(v) for k, v in o.items()}
                                if isinstance(o, list): return [rw(x) for x in o]
                                return o
                            plistlib.dump(rw(wpl), open(wp, "wb"), fmt=plistlib.FMT_BINARY)
            print(f"  [+] Copied {se2_copied} SE 2 ~iphone resource files")

            cb_src = os.path.join(SE2_DIR, "System/Library/Carrier Bundles/iPhone")
            cb_dst = os.path.join(stage, "System/Library/Carrier Bundles/iPhone")
            if os.path.isdir(cb_src):
                copy_tree_merge(cb_src, cb_dst)
            ctry_src = os.path.join(SE2_DIR, "System/Library/CountryBundles/iPhone")
            ctry_dst = os.path.join(stage, "System/Library/CountryBundles/iPhone")
            os.makedirs(os.path.dirname(ctry_dst), exist_ok=True)
            if os.path.isdir(ctry_src) and any(os.scandir(ctry_src)):
                if os.path.islink(ctry_dst) or os.path.isfile(ctry_dst):
                    os.remove(ctry_dst)
                elif os.path.isdir(ctry_dst):
                    shutil.rmtree(ctry_dst)
                copy_tree_merge(ctry_src, ctry_dst)
                ctry_cnt = sum(len(fs) for _, _, fs in os.walk(ctry_dst))
                print(f"  [+] Staged {ctry_cnt} SE 2 CountryBundles/iPhone files")
            else:
                if os.path.islink(ctry_dst) or os.path.isfile(ctry_dst):
                    os.remove(ctry_dst)
                elif os.path.isdir(ctry_dst):
                    shutil.rmtree(ctry_dst)
                os.symlink("iPad", ctry_dst)
                print("  [!] SE 2 CountryBundles/iPhone unavailable; fell back to iPad symlink")
            if not is_qc:
                stage_intel_carrier_files(os.path.join(F15_DIR, "System/Library/Carrier Bundles/iPhone"), stage)
            cb_validator = os.path.join(V5_ROOT, "scripts", "validate_carrier_bundles.py")
            if os.path.isfile(cb_validator) and os.path.isdir(cb_src) and os.path.isdir(ctry_src) and any(os.scandir(ctry_src)):
                subprocess.check_call([
                    sys.executable, cb_validator,
                    "--donor-root", SE2_DIR,
                    "--target-root", stage,
                ])
                print("  [+] Verified SE 2 Carrier Bundles & CountryBundles signature/hash integrity")

            loc_merged, loc_copied, loc_assets = resources.stage_iphone_loctables(mnt, SE2_DIR, stage)
            print(f"  [+] Staged iPhone loctables: merged={loc_merged}, copied={loc_copied}, assets={loc_assets}")

            mp_src_dir = os.path.join(SE2_DIR, "Applications/MobilePhone.app")
            mp_dst_dir = os.path.join(stage, "Applications/MobilePhone.app")
            copy_tree_merge(mp_src_dir, mp_dst_dir)
            mp_bin = os.path.join(mp_dst_dir, "MobilePhone")
            mp_ent = os.path.join(td, "mp.ent")
            has_ent = macho_lc.dump_entitlements(mp_bin, mp_ent)
            patch_mobilephone_binary(mp_bin)
            retarget.retarget_binary(mp_bin, None, None)
            for rroot, _, rfiles in os.walk(mp_dst_dir):
                for rf in rfiles:
                    fp = os.path.join(rroot, rf)
                    if fp == mp_bin or os.path.islink(fp): continue
                    try:
                        if open(fp, "rb").read(4) == b"\xcf\xfa\xed\xfe":
                            sub_ent = os.path.join(td, f"sub_{rf}.ent")
                            sub_has_ent = macho_lc.dump_entitlements(fp, sub_ent)
                            retarget.retarget_binary(fp, f"com.apple.mobilephone.{rf}", sub_ent if sub_has_ent else None)
                    except Exception:
                        pass
            macho_lc.resign(mp_dst_dir if a10_host.IS_MACOS else mp_bin, "com.apple.mobilephone", mp_ent if has_ent else None)
            print("  [+] Retargeted & signed /Applications/MobilePhone.app")

            fp_orig_dst = pull18("usr/sbin/fairplayd.A2")
            os.rename(fp_orig_dst, fp_orig_dst + ".orig")
            os.chmod(fp_orig_dst + ".orig", 0o555)
            fp_src = os.path.join(SE2_DIR, "usr/sbin/fairplayd.H2")
            copy_any(fp_src, fp_orig_dst)
            fp_ent = os.path.join(td, "fp.ent")
            has_ent = macho_lc.dump_entitlements(fp_orig_dst, fp_ent)
            retarget.retarget_binary(fp_orig_dst, "com.apple.fairplayd.H2", fp_ent if has_ent else None)
            os.chmod(fp_orig_dst, 0o555)
            print("  [+] Retargeted & signed /usr/sbin/fairplayd.A2 (from SE 2 fairplayd.H2)")

            cp_hal_src = os.path.join(SE2_DIR, "System/Library/Audio/Plug-Ins/HAL/CarPlayHalogen.driver")
            cp_hal_dst = os.path.join(stage, "System/Library/Audio/Plug-Ins/HAL/CarPlayHalogen.driver")
            if os.path.isdir(cp_hal_src):
                copy_tree_merge(cp_hal_src, cp_hal_dst)
                cp_bin = os.path.join(cp_hal_dst, "CarPlayHalogen")
                if os.path.isfile(cp_bin):
                    cp_ent = os.path.join(td, "cp_hal.ent")
                    cp_has_ent = macho_lc.dump_entitlements(cp_bin, cp_ent)
                    retarget.retarget_binary(cp_bin, "com.apple.audio.CarPlayHalogen", cp_ent if cp_has_ent else None)
                    os.chmod(cp_bin, 0o755)
                    print("  [+] Retargeted & signed /System/Library/Audio/Plug-Ins/HAL/CarPlayHalogen.driver")

            cp_bundles = (
                ("Applications/CarPlaySettings.app", "CarPlaySettings"),
                ("Applications/CarPlaySplashScreen.app", "CarPlaySplashScreen"),
                ("Applications/CarPlayWallpaper.app", "CarPlayWallpaper"),
                ("System/Library/CoreServices/CarPlay.app", "CarPlay"),
                ("System/Library/CoreServices/CarPlayTemplateUIHost.app", "CarPlayTemplateUIHost"),
                ("System/Library/PreferenceBundles/CarKitSettings.bundle", "CarKitSettings"),
            )
            cp_staged = 0
            for cp_rel, cp_exe in cp_bundles:
                cp_src = os.path.join(SE2_DIR, cp_rel)
                if not os.path.isdir(cp_src):
                    continue
                cp_dst = os.path.join(stage, cp_rel)
                copy_tree_merge(cp_src, cp_dst)
                cp_ident = f"com.apple.{cp_exe}"
                cp_info = os.path.join(cp_dst, "Info.plist")
                if os.path.isfile(cp_info):
                    try:
                        cp_ident = plistlib.load(open(cp_info, "rb")).get("CFBundleIdentifier") or cp_ident
                    except Exception:
                        pass
                cp_bin = os.path.join(cp_dst, cp_exe)
                if os.path.isfile(cp_bin):
                    cp_ent = os.path.join(td, f"{cp_exe}.ent")
                    cp_has_ent = macho_lc.dump_entitlements(cp_bin, cp_ent)
                    retarget.retarget_binary(cp_bin, cp_ident, cp_ent if cp_has_ent else None)
                    macho_lc.resign(cp_dst if a10_host.IS_MACOS else cp_bin, cp_ident, cp_ent if cp_has_ent else None)
                    os.chmod(cp_bin, 0o755)
                    cp_staged += 1
            for cp_pl in ("com.apple.CarPlayApp.plist", "com.apple.carkitd.plist"):
                pl_src = os.path.join(SE2_DIR, "System/Library/LaunchDaemons", cp_pl)
                if os.path.isfile(pl_src):
                    for dsub in ("System/Library/LaunchDaemons", "Library/LaunchDaemons"):
                        pl_dst = os.path.join(stage, dsub, cp_pl)
                        os.makedirs(os.path.dirname(pl_dst), exist_ok=True)
                        shutil.copy2(pl_src, pl_dst)
                        os.chmod(pl_dst, 0o644)
            if cp_staged:
                print(f"  [+] Staged & retargeted {cp_staged} CarPlay apps/bundles + LaunchDaemons")

            print("[5/7] Staging /Applications/yigitzra1n.app & yigitzra1n statusBarOverrides...")
            ygr_dst = os.path.join(stage, "Applications/yigitzra1n.app")
            if os.path.isdir(YGR_APP_SRC):
                copy_tree_merge(YGR_APP_SRC, ygr_dst)
                for rroot, rdirs, rfiles in os.walk(ygr_dst):
                    os.chmod(rroot, 0o755)
                    for rd in rdirs:
                        os.chmod(os.path.join(rroot, rd), 0o755)
                    for rf in rfiles:
                        fp = os.path.join(rroot, rf)
                        if not os.path.islink(fp):
                            os.chmod(fp, 0o755 if rf in ("yigitzra1n", "yigitzra1n-helper") else 0o644)
                print("  [+] Staged /Applications/yigitzra1n.app (0755/0644 verified)")

            sb_ov_script = os.path.join(V5_ROOT, "scripts", "build_statusbar_overrides.py")
            assert os.path.isfile(sb_ov_script), f"Missing {sb_ov_script}"
            sb_ov_dst = os.path.join(stage, "usr", "local", "share", "yigitzra1n", "statusBarOverrides")
            subprocess.check_call([sys.executable, sb_ov_script, "--carrier", "yigitzra1n", "--keep-real-bars", "--out", sb_ov_dst])
            os.chmod(sb_ov_dst, 0o644)
            print("  [+] Staged statusBarOverrides")

            try:
                scripts_dir = os.path.join(V5_ROOT, "scripts")
                if scripts_dir not in sys.path:
                    sys.path.insert(0, scripts_dir)
                import install_yigitzra1n_app
                host_cid = install_yigitzra1n_app.derive_mac_client_id()
                if host_cid and len(host_cid) >= 8:
                    cid_dst = os.path.join(stage, "usr", "local", "share", "yigitzra1n", "client_id")
                    os.makedirs(os.path.dirname(cid_dst), exist_ok=True)
                    with open(cid_dst, "w", encoding="utf-8") as cf:
                        cf.write(host_cid + "\n")
                    os.chmod(cid_dst, 0o644)
                    print(f"  [+] Staged host client_id ({host_cid[:8]}...)")
            except Exception as exc:
                print(f"  [!] Skipped host client_id staging: {exc}")

            procursus_dir = os.path.join(V5_ROOT, ".cache", "procursus")
            bs_zst = os.path.join(procursus_dir, "bootstrap-iphoneos-arm64.tar.zst")
            if os.path.isfile(bs_zst):
                jb_tmp = os.path.join(td, "procursus_stage")
                os.makedirs(jb_tmp, exist_ok=True)
                zstd_bin = a10_host.find_host_bin("zstd") or "zstd"
                p1 = subprocess.Popen([zstd_bin, "-dc", bs_zst], stdout=subprocess.PIPE)
                p2 = subprocess.Popen(["tar", "-C", jb_tmp, "-xf", "-"], stdin=p1.stdout)
                assert p1.stdout is not None
                p1.stdout.close()
                if p2.wait() != 0 or p1.wait() != 0:
                    raise RuntimeError("Failed to extract Procursus bootstrap")
                jb_src = os.path.join(jb_tmp, "var", "jb")
                if os.path.isdir(jb_src):
                    stage_env = _prepare_linux_ldid_wrapper(td)
                    subprocess.check_call([
                        sys.executable,
                        os.path.join(V5_ROOT, "scripts", "stage_procursus_debs.py"),
                        "--stage-root", jb_src,
                        "--deb-dir", os.path.join(procursus_dir, "debs"),
                        "--fallback-ent", os.path.join(V5_ROOT, "entitlements", "sshd_launcher.entitlements.plist"),
                    ], env=stage_env)
                    sileo_src = os.path.join(jb_src, "Applications", "Sileo.app")
                    if os.path.isdir(sileo_src):
                        sileo_dst = os.path.join(stage, "Applications", "Sileo.app")
                        if os.path.exists(sileo_dst):
                            shutil.rmtree(sileo_dst)
                        os.makedirs(os.path.dirname(sileo_dst), exist_ok=True)
                        shutil.move(sileo_src, sileo_dst)
                        gmr_cli = os.path.join(DYLIBS_DIR, "yigitzra1n_givemeroot")
                        if os.path.isfile(gmr_cli):
                            shutil.copy2(gmr_cli, os.path.join(sileo_dst, "giveMeRoot"))
                        for bname, mode in (("Sileo", 0o755), ("giveMeRoot", 0o4755)):
                            bp = os.path.join(sileo_dst, bname)
                            if os.path.isfile(bp):
                                os.chmod(bp, mode)
                        os.symlink("/Applications/Sileo.app", sileo_src)

                    proc_dst = os.path.join(stage, "usr", "local", "procursus")
                    if os.path.exists(proc_dst):
                        shutil.rmtree(proc_dst)
                    os.makedirs(os.path.dirname(proc_dst), exist_ok=True)
                    shutil.move(jb_src, proc_dst)

                    sources_dir = os.path.join(proc_dst, "etc", "apt", "sources.list.d")
                    os.makedirs(sources_dir, exist_ok=True)
                    with open(os.path.join(sources_dir, "sileo.sources"), "w", encoding="utf-8") as sf:
                        sf.write(
                            "Types: deb\nURIs: https://havoc.app/\nSuites: ./\nComponents:\n\n"
                            "Types: deb\nURIs: https://repo.chariz.com/\nSuites: ./\nComponents:\n\n"
                            "Types: deb\nURIs: https://ellekit.space/\nSuites: ./\nComponents:\nTrusted: yes\n\n"
                            "Types: deb\nURIs: https://opa334.github.io/\nSuites: ./\nComponents:\nTrusted: yes\n\n"
                            "Types: deb\nURIs: http://apt.thebigboss.org/repofiles/cydia/\nSuites: stable\nComponents: main\nTrusted: yes\n\n"
                            "Types: deb\nURIs: https://www.tigisoftware.com/\nSuites: ./\nComponents:\nTrusted: yes\n"
                        )
                    pref_p = os.path.join(proc_dst, "etc", "apt", "preferences.d", "procursus")
                    if os.path.isfile(pref_p):
                        open(pref_p, "w", encoding="utf-8").write(
                            open(pref_p, "r", encoding="utf-8", errors="ignore").read().replace("Pin-Priority: 1001", "Pin-Priority: 500")
                        )
                    for sub in (
                        "var/lib/apt/lists", "var/lib/apt/sileolists/partial",
                        "var/cache/apt/archives/partial", "var/tmp",
                        "var/mobile/Library/Caches", "var/mobile/Library/Preferences",
                    ):
                        os.makedirs(os.path.join(proc_dst, sub), exist_ok=True)

                    bash_ln = os.path.join(stage, "bin", "bash")
                    os.makedirs(os.path.dirname(bash_ln), exist_ok=True)
                    if os.path.lexists(bash_ln): os.remove(bash_ln)
                    os.symlink("/var/jb/usr/bin/bash", bash_ln)

                    apt_ln = os.path.join(stage, "private", "etc", "apt")
                    os.makedirs(os.path.dirname(apt_ln), exist_ok=True)
                    if os.path.lexists(apt_ln): os.remove(apt_ln)
                    os.symlink("/var/jb/etc/apt", apt_ln)

                    for tool in ("env", "apt", "apt-get", "apt-cache", "apt-key", "apt-mark", "dpkg", "dpkg-deb", "plutil", "sbreload"):
                        tl = os.path.join(stage, "usr", "bin", tool)
                        os.makedirs(os.path.dirname(tl), exist_ok=True)
                        if not os.path.lexists(tl):
                            os.symlink(f"/var/jb/usr/bin/{tool}", tl)
                    uc_ln = os.path.join(stage, "usr", "bin", "uicache")
                    os.makedirs(os.path.dirname(uc_ln), exist_ok=True)
                    if os.path.lexists(uc_ln): os.remove(uc_ln)
                    os.symlink("/cores/binpack/usr/bin/uicache", uc_ln)

                    prof_p = os.path.join(stage, "private", "etc", "profile")
                    os.makedirs(os.path.dirname(prof_p), exist_ok=True)
                    with open(prof_p, "w", encoding="utf-8") as pf:
                        pf.write('export PATH="/var/jb/usr/local/sbin:/var/jb/usr/local/bin:/var/jb/usr/sbin:/var/jb/usr/bin:/var/jb/sbin:/var/jb/bin:/cores/binpack/usr/sbin:/cores/binpack/usr/bin:/cores/binpack/sbin:/cores/binpack/bin:/usr/sbin:/usr/bin:/sbin:/bin"\n')
                    os.chmod(prof_p, 0o644)
                    ek_pspawn_p = os.path.join(proc_dst, "usr", "lib", "ellekit", "pspawn.dylib")
                    if os.path.isfile(ek_pspawn_p):
                        ek_raw = open(ek_pspawn_p, "rb").read()
                        ek_old = b"jailbreakd\x00\x00\x00\x00\x00\xea"
                        ek_new = b"DriverKit\x00\x00\x00\x00\x00\x00\xe9"
                        ek_cnt = ek_raw.count(ek_old)
                        if ek_cnt in (1, 2):
                            open(ek_pspawn_p, "wb").write(ek_raw.replace(ek_old, ek_new))
                            a10_host.sign_macho(ek_pspawn_p, "pspawn.dylib")
                            os.chmod(ek_pspawn_p, 0o644)
                            print(f"  [+] Patched ElleKit pspawn.dylib ({ek_cnt} slice(s)) to skip DriverKit (preserves Wi-Fi on userspace reboot)")
                    mar_src = os.path.join(DYLIBS_DIR, "libygr_motion_ar.dylib")
                    mar_plist_src = os.path.join(BASE, "src", "dylibs", "libygr_motion_ar.plist")
                    if os.path.isfile(mar_src) and os.path.isfile(mar_plist_src):
                        ti_dir = os.path.join(proc_dst, "usr", "lib", "TweakInject")
                        os.makedirs(ti_dir, exist_ok=True)
                        mar_dst = os.path.join(ti_dir, "libygr_motion_ar.dylib")
                        mar_plist_dst = os.path.join(ti_dir, "libygr_motion_ar.plist")
                        copy_any(mar_src, mar_dst)
                        copy_any(mar_plist_src, mar_plist_dst)
                        os.chmod(mar_dst, 0o755)
                        os.chmod(mar_plist_dst, 0o644)
                        print("  [+] Installed libygr_motion_ar.dylib into ElleKit TweakInject")
                    print("  [+] Embedded Sileo.app, Procursus & ElleKit into overlay")

            print("[6/7] Installing yigitzra1n rc.d hooks & Wi-Fi SSH...")
            ygr_root = os.path.join(stage, "yigitzra1n", "ssh")
            os.makedirs(ygr_root, exist_ok=True)
            shutil.copy2(ssh_pub, os.path.join(ygr_root, "authorized_keys"))
            os.chmod(os.path.join(ygr_root, "authorized_keys"), 0o644)
            ver_p = os.path.join(V5_ROOT, "VERSION")
            ygr_ver = open(ver_p).read().strip() if os.path.isfile(ver_p) else "5.2.1"
            open(os.path.join(stage, "yigitzra1n", "version"), "w").write(f"yigitzra1n-v{ygr_ver}-{MODEL_DIR.lower()}-18.7.12\n")
            os.makedirs(os.path.join(stage, "usr", "local", "share", "yigitzra1n"), exist_ok=True)
            import json as _json
            _patches_manifest = {
                "schema": 1,
                "target": "a10_ios18",
                "yigitzra1n_version": ygr_ver,
                "patches": {
                    "a10_tips_fix": {"version": "1.0.0"},
                    "a10_sensors_fix": {"version": "1.1.0"},
                    "a10_motion_ar_fix": {"version": "1.0.0"},
                    "a10_audio_fix": {"version": "1.1.0"},
                    "a10_thermal_fix": {"version": "1.1.0"},
                    "a10_d101_camera_fix": {"version": "1.0.2"},
                    "a10_carplay_fix": {"version": "1.0.0"},
                    "a10_ellekit_fix": {"version": "1.0.0"},
                    "a10_newterm_fix": {"version": "1.0.0"},
                    "a10_sudo_bridge": {"version": "1.0.0"},
                    "a10_sileo_fix": {"version": "1.0.1"},
                    "a10_jetsam_fix": {"version": "1.0.0"},
                    "a10_sb_tweak": {"version": ygr_ver},
                    "a10_gmr_launcher": {"version": "1.1.5"},
                },
            }
            open(os.path.join(stage, "usr", "local", "share", "yigitzra1n", "patches.json"), "w").write(
                _json.dumps(_patches_manifest, indent=2) + "\n"
            )

            bin_sh = os.path.join(stage, "bin", "sh")
            os.makedirs(os.path.dirname(bin_sh), exist_ok=True)
            if os.path.lexists(bin_sh): os.remove(bin_sh)
            os.symlink("/cores/binpack/bin/sh", bin_sh)

            usr_ldid = os.path.join(stage, "usr", "bin", "ldid")
            os.makedirs(os.path.dirname(usr_ldid), exist_ok=True)
            if os.path.lexists(usr_ldid): os.remove(usr_ldid)
            os.symlink("/cores/binpack/usr/bin/ldid", usr_ldid)

            rcd = os.path.join(stage, "private", "etc", "rc.d")
            os.makedirs(rcd, exist_ok=True)

            scripts = {
                "00_ygr_daemon.sh": """#!/cores/binpack/bin/sh
if [ -x /cores/binpack/usr/libexec/ygr_a10_daemon ]; then
  /cores/binpack/usr/libexec/ygr_a10_daemon >/var/log/ygr_a10_daemon.log 2>&1 &
fi
exit 0
""",
                "99_ygr_sshd.sh": """#!/cores/binpack/bin/sh
B=/cores/binpack
K=/yigitzra1n/ssh
/sbin/mount -uw / 2>/dev/null || true
$B/bin/mkdir -p $K /var/root/.ssh
$B/bin/cp $K/authorized_keys /var/root/.ssh/authorized_keys 2>/dev/null || true
$B/bin/chmod 700 /var/root/.ssh
$B/bin/chmod 600 /var/root/.ssh/authorized_keys 2>/dev/null || true
[ -s $K/hostkey ] || $B/usr/bin/dropbearkey -t ed25519 -f $K/hostkey > $K/hostkey.log 2>&1
$B/usr/sbin/dropbear -s -r $K/hostkey -p 2222 -P $K/pid < /dev/null > $K/dropbear.log 2>&1
$B/bin/date > $K/started
$B/bin/sync
exit 0
""",
            }
            for sname, body in scripts.items():
                sp = os.path.join(rcd, sname)
                open(sp, "w").write(body)
                os.chmod(sp, 0o755)

            print(f"[7/7] Packing {OUT_TAR}...")
            os.makedirs(os.path.dirname(OUT_TAR), exist_ok=True)
            a10_host.tar_create(OUT_TAR, stage)
            print(f"OK built {OUT_TAR} ({os.path.getsize(OUT_TAR)/1048576:.1f} MB)")
        finally:
            if dev:
                subprocess.call(["hdiutil", "detach", dev, "-quiet"])

if __name__ == "__main__":
    main()

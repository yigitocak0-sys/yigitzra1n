#!/usr/bin/env python3
from __future__ import annotations
import argparse
import copy
import glob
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

def patch_moduleacm(path: str, td: str):
    ent = os.path.join(td, "moduleacm.ent")
    has_ent = macho_lc.dump_entitlements(path, ent)
    macho_lc.strip_sig(path)
    buf = bytearray(open(path, "rb").read())
    pf.patch_u32_by_seq(buf, (0xAA1303E4, 0x940076B7, 0xAA0003FB), 1, 0x52800020, "ModuleACM DTO")
    open(path, "wb").write(buf)
    macho_lc.resign(path, "com.apple.LocalAuthentication.ModuleACM", ent if has_ent else None)
    print("  [+] Patched ModuleACM (17 sepOS DTO bypass)")

def patch_lockdownd(path: str, td: str):
    ent = os.path.join(td, "lockdownd.ent")
    has_ent = macho_lc.dump_entitlements(path, ent)
    macho_lc.strip_sig(path)
    buf = bytearray(open(path, "rb").read())
    pf.patch_u32_by_seq(buf, (0xF94047E8, 0x52808089, 0xF9000D09), 1, 0x52800049, "lockdownd Trust")
    open(path, "wb").write(buf)
    macho_lc.resign(path, "com.apple.lockdownd", ent if has_ent else None)
    print("  [+] Patched lockdownd (Trust Computer policy 0x404 -> 2)")

def patch_powerd(path: str, td: str):
    ent = os.path.join(td, "powerd.ent")
    has_ent = macho_lc.dump_entitlements(path, ent)
    macho_lc.strip_sig(path)
    buf = bytearray(open(path, "rb").read())
    needle = b"\x00AppleSmartBattery\x00"
    assert buf.count(needle) == 1, "powerd AppleSmartBattery string count != 1"
    idx = buf.find(needle) + 1
    buf[idx : idx + 18] = b"IOPMPowerSource".ljust(18, b"\x00")
    auth_off = pf.find_unique_u32_seq(buf, (0x940159F1, 0xD101C3FF, 0xA9054FF4), 1, "powerd battery auth")
    struct.pack_into("<II", buf, auth_off, 0x52800020, 0xD65F03C0)
    open(path, "wb").write(buf)
    os.chmod(path, 0o755)
    macho_lc.resign(path, "com.apple.powerd", ent if has_ent else None)
    print("  [+] Patched powerd (IOPMPowerSource + battery auth=1)")

def patch_batteryusageui(path: str):
    macho_lc.strip_sig(path)
    buf = bytearray(open(path, "rb").read())
    pf.patch_u32_by_seq(buf, (0x14000003, 0x12800014, 0x94010CEF), 1, 0x52800014, "BatteryUsageUI genuineBatteryStatus")
    open(path, "wb").write(buf)
    os.chmod(path, 0o755)
    macho_lc.resign(path, "com.apple.settings.BatteryUsageUI", None)
    print("  [+] Patched BatteryUsageUI (no-auth status -1 -> 0)")

def patch_thermalmonitord(path: str, td: str):
    ent = os.path.join(td, "thermal.ent")
    has_ent = macho_lc.dump_entitlements(path, ent)
    macho_lc.strip_sig(path)
    buf = bytearray(open(path, "rb").read())
    assert b"tm1999e121298b648399d013196e64b976" in buf, "thermalmonitord J171 guard mismatch"
    adrp_off = pf.patch_u32_by_seq(buf, (0x14000006, 0xD0000368, 0x91024108), 1, 0xF0000448, "thermal case adrp")
    struct.pack_into("<I", buf, adrp_off + 4, 0x91032108)
    pf.patch_u32_by_seq(buf, (0x6B09011F, 0x54003821, 0xD0000368), 1, 0x540036E1, "thermal D101/D111 leaf")
    pf.patch_u32_by_seq(buf, (0x6B09011F, 0x54003D81, 0xD0000368), 1, 0x54003C41, "thermal D10/D11 leaf")
    open(path, "wb").write(buf)
    os.chmod(path, 0o755)
    macho_lc.resign(path, "com.apple.thermalmonitord", ent if has_ent else None)
    print("  [+] Patched thermalmonitord (D10/D101/D11/D111 -> CommonProduct)")

def patch_corespeechd(path: str, td: str):
    ent = os.path.join(td, "corespeechd.ent")
    assert macho_lc.dump_entitlements(path, ent), "corespeechd missing entitlements"
    pl = plistlib.load(open(ent, "rb"))
    pl.pop("com.apple.sensorkit.writer.allow", None)
    plistlib.dump(pl, open(ent, "wb"))
    macho_lc.resign(path, "com.apple.corespeechd", ent)
    print("  [+] Re-signed corespeechd (dropped SensorKit writer entitlement)")

def patch_mobilephone_binary(path: str):
    buf = bytearray(open(path, "rb").read())
    stub_off = pf.find_unique_u32_seq(buf, (0xD4200020, 0xF0000681, 0xF9463C21), 1, "MobilePhone setHidden stub")
    pill_off = pf.patch_u32_by_seq(buf, (0x1E204100, 0xD2800002, 0x9405CFDF), 1, 0xD2800022, "MobilePhone pillView hidden=1")
    bl_ins = 0x94000000 | (((stub_off - (pill_off + 4)) >> 2) & 0x03FFFFFF)
    struct.pack_into("<I", buf, pill_off + 4, bl_ins)
    pf.patch_u32_by_seq(buf, (0xAA0003F4, 0xB4000215, 0x52800002), 1, 0x14000010, "MobilePhone senderIdentity hide")
    open(path, "wb").write(buf)
    print("  [+] Patched MobilePhone (hid empty dual-SIM pill)")

def convert_avcapture_plist(src_path: str, dst_path: str):
    pl = plistlib.load(open(src_path, "rb"))
    devs = pl.get("AVCaptureDevices", [])
    if len(devs) > 0:
        devs[0]["stillImageNoiseReductionAndFusionScheme"] = 2
    if len(devs) > 3:
        devs[2]["PortraitEffectsMatteMainImageDownscalingFactor"] = 2
        try:
            devs[2]["MultiStream"]["AVCaptureDeviceFormats"]["12MP"].pop("StereoFusionSupported", None)
        except Exception:
            pass
        devs[3]["stillImageNoiseReductionAndFusionScheme"] = 2
    wide_nr = devs[0].get("stillImageNoiseReductionAndFusionScheme", 2) if devs else 2
    for d in devs:
        dt = d.get("deviceType")
        if dt == 3:
            d["uniqueName"] = "Back Telephoto Camera"
            d["baseCaptureDeviceUniqueName"] = "Back Camera"
            d.setdefault("visionDataDeliverySupported", False)
            d.setdefault("stillImageNoiseReductionAndFusionScheme", wide_nr)
            for k in ("baseCaptureDeviceUniqueID", "synchronizedStreamUniqueIDs", "deviceType"):
                d.pop(k, None)
        elif dt == 4:
            d["uniqueName"] = "Back Dual Camera"
            d["baseCaptureDeviceUniqueName"] = "Back Camera"
            d.setdefault("visionDataDeliverySupported", False)
            d.setdefault("stillImageNoiseReductionAndFusionScheme", wide_nr)
            for k in ("baseCaptureDeviceUniqueID", "synchronizedStreamUniqueIDs", "deviceType"):
                d.pop(k, None)
        else:
            if d.get("mediaType") == "soun":
                d["uniqueName"] = "Microphone"
            elif d.get("localizedName"):
                d["uniqueName"] = d["localizedName"]
            elif d.get("position") == 1:
                d["uniqueName"] = "Back Camera"
            elif d.get("position") == 2:
                d["uniqueName"] = "Front Camera"
            for k in ("uniqueID", "modelID", "position", "localizedName"):
                d.pop(k, None)
        ms = d.get("MultiStream", {})
        for subk in ("FigCaptureStreamFormats", "AVCaptureDeviceFormats"):
            fmts = ms.get(subk)
            if isinstance(fmts, dict):
                for fv in fmts.values():
                    if isinstance(fv, dict):
                        for fk in [k for k in fv if k.startswith("VideoStabilizationTypeOverride")]:
                            fv.pop(fk, None)
            elif isinstance(fmts, list):
                for fv in fmts:
                    if isinstance(fv, dict):
                        for fk in [k for k in fv if k.startswith("VideoStabilizationTypeOverride")]:
                            fv.pop(fk, None)
    os.makedirs(os.path.dirname(dst_path), exist_ok=True)
    plistlib.dump(pl, open(dst_path, "wb"), fmt=plistlib.FMT_BINARY)

def convert_camerasetup_plist(ipad18_path: str, out_path: str, ios15_path: str | None, dual_cam: bool = True):
    pl = plistlib.load(open(ipad18_path, "rb"))
    p15 = plistlib.load(open(ios15_path, "rb")) if (ios15_path and os.path.exists(ios15_path)) else {}
    tp = pl.get("TuningParameters", {})
    ids15 = p15.get("TuningParameters", {}).get("DefaultSensorIDs", {}) or p15.get("DefaultSensorIDs", {})
    drop_keys = {
        "FocusScanPeakPrediction", "FocusScanPositions", "MatrixFocus",
        "PeakTrackingVideoFocusSpeed", "StillInfinityPosition", "VideoInfinityPosition", "UseFocusNow",
    }
    def clean_tuning(obj):
        if isinstance(obj, dict):
            for k in list(obj.keys()):
                if k in drop_keys:
                    obj.pop(k, None)
                else:
                    clean_tuning(obj[k])
            if "GNRParameters" in obj and isinstance(obj["GNRParameters"], dict):
                for gv in obj["GNRParameters"].values():
                    if isinstance(gv, dict) and "SISParameters" in gv and "OISParameters" not in gv:
                        gv["OISParameters"] = copy.deepcopy(gv["SISParameters"])
        elif isinstance(obj, list):
            for it in obj:
                clean_tuning(it)

    ports = [
        ("PortTypeBack", "0x0229", "0x0303"),
        ("PortTypeFront", "0x9762", "0x0314"),
    ]
    if dual_cam:
        ports.insert(1, ("PortTypeBackTelephoto", "0x0229", "0x0313"))
    for port, src_id, fallback_dst in ports:
        dst_id = str(ids15.get(port, fallback_dst))
        src_port = "PortTypeBack" if "Back" in port else "PortTypeFront"
        src_block = tp.get(src_port, {}).get(src_id)
        if src_block is not None:
            cloned = copy.deepcopy(src_block)
            clean_tuning(cloned)
            if port == "PortTypeBackTelephoto":
                t15 = p15.get("TuningParameters", {}).get(port, {}).get(dst_id, {})
                if isinstance(t15, dict) and "FocalLengthCharacterization" in t15:
                    cloned["FocalLengthCharacterization"] = copy.deepcopy(t15["FocalLengthCharacterization"])
            tp.setdefault(port, {})[dst_id] = cloned
            pl.setdefault("DefaultSensorIDs", {})[port] = dst_id
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    plistlib.dump(pl, open(out_path, "wb"), fmt=plistlib.FMT_BINARY)

def patch_virtualaudio_avap(path: str, td: str):
    import hashlib
    ent = os.path.join(td, "virtualaudio.ent")
    has_ent = macho_lc.dump_entitlements(path, ent)
    macho_lc.strip_sig(path)
    buf = bytearray(open(path, "rb").read())
    avap_off = pf.patch_u32_by_seq(buf, (0x97F55250, 0xD10443FF, 0x6D092BEB), 1, 0xD65F03C0, "VirtualAudio avap Bluetooth callback")
    open(path, "wb").write(buf)
    os.chmod(path, 0o755)
    macho_lc.resign(path, "com.apple.audio.VirtualAudio", ent if has_ent else None)
    print(f"  [+] Patched VirtualAudio ({hex(avap_off)} avap callback -> ret, sha256={hashlib.sha256(buf).hexdigest()[:12]})")

def patch_haptics_plist(path: str):
    pl = plistlib.load(open(path, "rb"))
    layers = pl["Events"][0]["Layers"]
    if any(l.get("Locality") == "DefaultWithFullStrength" for l in layers):
        return
    by_name = {l.get("Name"): l for l in layers}
    add = []
    if "FullGamut Sine Lookup" in by_name:
        l1 = copy.deepcopy(by_name["FullGamut Sine Lookup"])
        l1["Name"] = "DefaultWithFullStrength Sine Lookup"
        l1["Locality"] = "DefaultWithFullStrength"
        l1["LayerTypeID"] = 93
        add.append(l1)
    if "FullGamut Sine Transient" in by_name:
        l2 = copy.deepcopy(by_name["FullGamut Sine Transient"])
        l2["Name"] = "DefaultWithFullStrength Sine Transient"
        l2["Locality"] = "DefaultWithFullStrength"
        l2["LayerTypeID"] = 94
        add.append(l2)
    if "Default Taps" in by_name:
        l3 = copy.deepcopy(by_name["Default Taps"])
        l3["Name"] = "DefaultWithFullStrength Taps"
        l3["Locality"] = "DefaultWithFullStrength"
        l3["LayerTypeID"] = 104
        l3.pop("LocalityGain", None)
        for z in l3.get("Zones", []):
            if isinstance(z, dict):
                z.pop("LocalityGain", None)
        add.append(l3)
    layers.extend(add)
    plistlib.dump(pl, open(path, "wb"), fmt=plistlib.FMT_BINARY)

def patch_loctable_iphone(path: str):
    pl = plistlib.load(open(path, "rb"))
    def replace_ipad(obj):
        if isinstance(obj, str):
            return obj.replace("iPad", "iPhone")
        if isinstance(obj, dict):
            return {k: replace_ipad(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [replace_ipad(x) for x in obj]
        return obj
    changed = False
    for k in list(pl.keys()):
        if k.endswith("~ipad"):
            plain = k[:-5]
            if plain not in pl:
                pl[plain] = replace_ipad(pl[k])
                changed = True
    for k, v in pl.items():
        if isinstance(v, dict) and "CURRENT_CALL_PERIOD" not in v and "CURRENT_DATA_PERIOD" in v:
            v["CURRENT_CALL_PERIOD"] = v["CURRENT_DATA_PERIOD"]
            changed = True
    if changed:
        plistlib.dump(pl, open(path, "wb"), fmt=plistlib.FMT_BINARY)

def stage_intel_carrier_files(f15_cb: str, stage: str):
    cell_out = os.path.join(stage, "usr", "share", "yigitzra1n", "cellular")
    pri_root = os.path.join(cell_out, "pri")
    os.makedirs(pri_root, exist_ok=True)
    pri_cnt = 0
    for bdir in sorted(glob.glob(os.path.join(f15_cb, "*.bundle"))):
        if os.path.islink(bdir) or not os.path.isdir(bdir):
            continue
        ov_path = os.path.join(bdir, "overrides_D101_D111.plist")
        sig_path = os.path.join(bdir, "signatures", "overrides_D101_D111.plist")
        if not (os.path.exists(ov_path) and os.path.exists(sig_path)):
            continue
        ov = plistlib.load(open(ov_path, "rb"))
        fn = ov.get("DerPriFileName")
        ver = ov.get("DerPriFileVersion")
        if not (fn and ver):
            continue
        pri_src = os.path.join(bdir, fn)
        if not os.path.exists(pri_src):
            continue
        bname = os.path.basename(bdir)
        dst_b = os.path.join(pri_root, bname)
        os.makedirs(os.path.join(dst_b, "signatures"), exist_ok=True)
        info_p = os.path.join(bdir, "Info.plist")
        if os.path.exists(info_p):
            shutil.copy2(info_p, os.path.join(dst_b, "Info.plist"))
        shutil.copy2(pri_src, os.path.join(dst_b, fn))
        shutil.copy2(sig_path, os.path.join(dst_b, "signatures", "overrides_D101_D111.plist"))
        open(os.path.join(dst_b, "pri"), "w").write(f"{fn}\n{ver}\n")
        pri_cnt += 1

    def15 = os.path.join(f15_cb, "Default.bundle")
    ov_def = os.path.join(def15, "overrides_D101_D111.plist")
    if os.path.exists(ov_def):
        ov = plistlib.load(open(ov_def, "rb"))
        gri = ov.get("GRIFileName")
        gver = ov.get("GRIVersion")
        if gri and gver and os.path.exists(os.path.join(def15, gri)):
            dst_def = os.path.join(stage, "System", "Library", "Carrier Bundles", "iPhone", "Default.bundle")
            os.makedirs(os.path.join(dst_def, "signatures"), exist_ok=True)
            shutil.copy2(os.path.join(def15, gri), os.path.join(dst_def, gri))
            open(os.path.join(cell_out, "gri"), "w").write(f"{gri}\n{gver}\n")
            c15 = plistlib.load(open(os.path.join(def15, "signatures", "common.plist"), "rb"))
            c18_p = os.path.join(dst_def, "signatures", "common.plist")
            c18 = plistlib.load(open(c18_p, "rb")) if os.path.exists(c18_p) else {}
            for sfx in ("1", "2", "3"):
                k = f"{gri}{sfx}"
                if k in c15:
                    c18[k] = c15[k]
            plistlib.dump(c18, open(c18_p, "wb"), fmt=plistlib.FMT_BINARY)
            print(f"  [+] Staged {pri_cnt} Intel PRIs + GRI ({gri} {gver})")

import a10_host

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
    "private/var/staged_system_apps/Camera.app/Camera",
    "System/Library/PrivateFrameworks/CMCapture.framework/J171/CameraSetup.plist",
    "System/Library/PrivateFrameworks/ACTFramework.framework/J171/firebreak-Configuration.plist",
    "System/Library/FeatureFlags/Domain/VirtualAudio.plist",
    "System/Library/FeatureFlags/Domain/MessageProtection.plist",
    "System/Library/EventTimingProfiles/J171.Default.plist",
    "System/Library/EventTimingProfiles/J171.Pencil.plist",
    "System/Library/EventTimingProfiles/J171.Touch.plist",
    "System/Library/ThermalMonitor/J171AP-Info.plist",
    "System/Library/PrivateFrameworks/SettingsCellularUI.framework/Cellular.loctable",
    "usr/sbin/fairplayd.A2",
]

def main():
    global F15_DIR, OUT_TAR, MODEL_DIR, MODEL_UPPER
    ap = argparse.ArgumentParser()
    ap.add_argument("--board", default="d111ap", choices=["d111ap", "d101ap"])
    args = ap.parse_args()
    is_d101 = (args.board == "d101ap")
    MODEL_DIR = "D101" if is_d101 else "D111"
    MODEL_UPPER = "D101AP" if is_d101 else "D111AP"
    F15_DIR = os.path.join(DEPS_DIR, "15files_d101" if is_d101 else "15files", "files")
    OUT_TAR = os.path.join(V5_ROOT, "build", "d111_ios18", "ygr_overlay_d101.tar" if is_d101 else "ygr_overlay_d111.tar")
    dev_label = "iPhone 7 (D101AP)" if is_d101 else "iPhone 7 Plus (D111AP)"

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
                    "RunAtLoad": True,
                    "KeepAlive": True,
                    "UserName": "root",
                    "GroupName": "wheel",
                }
                gmr_pl_path = os.path.join(ld_dir, "com.yigitzra1n.gmr.plist")
                plistlib.dump(gmr_plist, open(gmr_pl_path, "wb"), fmt=plistlib.FMT_XML)
                os.chmod(gmr_pl_path, 0o644)
                print("  [+] Staged /usr/local/libexec/ios16_sshd_launcher + com.yigitzra1n.gmr.plist")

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
            copy_tree_merge(os.path.join(F15_DIR, f"Library/Audio/Tunings/{MODEL_DIR}"), os.path.join(stage, f"Library/Audio/Tunings/{MODEL_DIR}"))
            hapt_p = os.path.join(stage, f"Library/Audio/Tunings/{MODEL_DIR}/Haptics/hapticengineconfig.plist")
            if os.path.exists(hapt_p):
                patch_haptics_plist(hapt_p)
            for j in ("J171", "J172"):
                lp = os.path.join(stage, "Library/Audio/Tunings", j)
                os.makedirs(os.path.dirname(lp), exist_ok=True)
                if os.path.lexists(lp): os.remove(lp)
                os.symlink(MODEL_DIR, lp)

            avc15 = os.path.join(F15_DIR, f"System/Library/PrivateFrameworks/CMCapture.framework/{MODEL_DIR}/AVCaptureSession.plist")
            for target_m in ("J171", "J172", MODEL_DIR):
                convert_avcapture_plist(avc15, os.path.join(stage, f"System/Library/PrivateFrameworks/CMCapture.framework/{target_m}/AVCaptureSession.plist"))
            convert_camerasetup_plist(
                os.path.join(mnt, "System/Library/PrivateFrameworks/CMCapture.framework/J171/CameraSetup.plist"),
                os.path.join(stage, f"System/Library/PrivateFrameworks/CMCapture.framework/{MODEL_DIR}/CameraSetup.plist"),
                os.path.join(F15_DIR, f"System/Library/PrivateFrameworks/CMCapture.framework/{MODEL_DIR}/CameraSetup.plist"),
                dual_cam=not is_d101,
            )
            fb_src = os.path.join(mnt, "System/Library/PrivateFrameworks/ACTFramework.framework/J171/firebreak-Configuration.plist")
            if os.path.exists(fb_src):
                fb_pl = plistlib.load(open(fb_src, "rb"))
                fb_pl["ACTFrameWidth"] = 4032
                fb_pl["ACTFrameHeight"] = 3024
                fb_pl["ACTPanoramaMaxWidth"] = 16382
                fb_dst = os.path.join(stage, f"System/Library/PrivateFrameworks/ACTFramework.framework/{MODEL_DIR}/firebreak-Configuration.plist")
                os.makedirs(os.path.dirname(fb_dst), exist_ok=True)
                plistlib.dump(fb_pl, open(fb_dst, "wb"), fmt=plistlib.FMT_BINARY)

            va_ff = pull18("System/Library/FeatureFlags/Domain/VirtualAudio.plist")
            va_pl = plistlib.load(open(va_ff, "rb"))
            va_pl.pop("siri_ducking_for_speaker", None)
            va_pl.pop("siri_recording_flexibility", None)
            plistlib.dump(va_pl, open(va_ff, "wb"))

            mp_ff = pull18("System/Library/FeatureFlags/Domain/MessageProtection.plist")
            mp_pl = plistlib.load(open(mp_ff, "rb"))
            mp_pl.pop("KyberInTheSEPRegisteredKeys", None)
            mp_pl.pop("KyberInTheSEPRatchetingKeys", None)
            plistlib.dump(mp_pl, open(mp_ff, "wb"))

            for kind in ("Default", "Pencil", "Touch"):
                src_et = os.path.join(mnt, f"System/Library/EventTimingProfiles/J171.{kind}.plist")
                if os.path.exists(src_et):
                    for bm in ("D10", "D101", "D11", "D111"):
                        dst_et = os.path.join(stage, f"System/Library/EventTimingProfiles/{bm}.{kind}.plist")
                        copy_any(src_et, dst_et)
                        os.chmod(dst_et, 0o644)

            se2_tm = os.path.join(SE2_DIR, "System/Library/ThermalMonitor/D79AP-Info.plist")
            tm_tmpl = se2_tm if os.path.exists(se2_tm) else os.path.join(mnt, "System/Library/ThermalMonitor/J171AP-Info.plist")
            tm_pl = plistlib.load(open(tm_tmpl, "rb"))
            tm15_p = os.path.join(F15_DIR, f"System/Library/ThermalMonitor/{MODEL_UPPER}-Info.plist")
            if os.path.exists(tm15_p):
                tm15 = plistlib.load(open(tm15_p, "rb"))
                wra = tm15.get("contextualClampParams", {}).get("UPOMitigationsThresholdWRa")
                if wra is not None:
                    tm_pl.setdefault("contextualClampParams", {}).setdefault("batteryParams", {}).setdefault("UPOMitigationsThresholdWRa", {})["-1"] = wra
            dst_tm = os.path.join(stage, "System/Library/ThermalMonitor", f"{MODEL_UPPER}-Info.plist")
            os.makedirs(os.path.dirname(dst_tm), exist_ok=True)
            plistlib.dump(tm_pl, open(dst_tm, "wb"), fmt=plistlib.FMT_BINARY)

            ams_ld = os.path.join(mnt, "System/Library/LaunchDaemons/com.apple.amsengagementd.plist")
            if os.path.exists(ams_ld):
                ams_dst = pull18("System/Library/LaunchDaemons/com.apple.amsengagementd.plist")
                ams_pl = plistlib.load(open(ams_dst, "rb"))
                ams_pl["Disabled"] = True
                ams_pl.pop("MachServices", None)
                ams_pl.pop("LaunchEvents", None)
                plistlib.dump(ams_pl, open(ams_dst, "wb"), fmt=plistlib.FMT_BINARY)
                os.chmod(ams_dst, 0o644)

            j171_js = os.path.join(mnt, "System/Library/LaunchDaemons/com.apple.jetsamproperties.J171.plist")
            if os.path.exists(j171_js):
                j_dir = os.path.join(stage, "System/Library/LaunchDaemons")
                os.makedirs(j_dir, exist_ok=True)
                for jtag in ("D111", "D101", "D11", "D10"):
                    jdst = os.path.join(j_dir, f"com.apple.jetsamproperties.{jtag}.plist")
                    shutil.copy2(j171_js, jdst)
                    os.chmod(jdst, 0o644)
                print("  [+] Installed iOS 18 jetsamproperties plists (D111/D101/D11/D10 from J171)")

            print("[4/7] Staging SE 2 18.7.8 ~iphone files, MobilePhone.app & fairplayd.H2...")
            se2_copied = 0
            se2_skip_prefixes = (
                "Applications/MobilePhone.app",
                "usr/sbin/fairplayd.H2",
                "System/Library/Carrier Bundles",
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
            if not is_d101:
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
            ctry = os.path.join(stage, "System/Library/CountryBundles/iPhone")
            os.makedirs(os.path.dirname(ctry), exist_ok=True)
            if os.path.lexists(ctry): os.remove(ctry)
            os.symlink("iPad", ctry)
            stage_intel_carrier_files(os.path.join(F15_DIR, "System/Library/Carrier Bundles/iPhone"), stage)

            loc_t = pull18("System/Library/PrivateFrameworks/SettingsCellularUI.framework/Cellular.loctable")
            copy_any(loc_t, loc_t + ".ipad")
            patch_loctable_iphone(loc_t)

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
            macho_lc.resign(mp_dst_dir, "com.apple.mobilephone", mp_ent if has_ent else None)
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
                    subprocess.check_call([
                        sys.executable,
                        os.path.join(V5_ROOT, "scripts", "stage_procursus_debs.py"),
                        "--stage-root", jb_src,
                        "--deb-dir", os.path.join(procursus_dir, "debs"),
                        "--fallback-ent", os.path.join(V5_ROOT, "entitlements", "sshd_launcher.entitlements.plist"),
                    ])
                    sileo_src = os.path.join(jb_src, "Applications", "Sileo.app")
                    if os.path.isdir(sileo_src):
                        sileo_dst = os.path.join(stage, "Applications", "Sileo.app")
                        if os.path.exists(sileo_dst):
                            shutil.rmtree(sileo_dst)
                        copy_tree_merge(sileo_src, sileo_dst)
                        gmr_cli = os.path.join(DYLIBS_DIR, "yigitzra1n_givemeroot")
                        if os.path.isfile(gmr_cli):
                            shutil.copy2(gmr_cli, os.path.join(sileo_dst, "giveMeRoot"))
                        for bname, mode in (("Sileo", 0o755), ("giveMeRoot", 0o4755)):
                            bp = os.path.join(sileo_dst, bname)
                            if os.path.isfile(bp):
                                os.chmod(bp, mode)
                        shutil.rmtree(sileo_src)
                        os.symlink("/Applications/Sileo.app", sileo_src)

                    proc_dst = os.path.join(stage, "usr", "local", "procursus")
                    if os.path.exists(proc_dst):
                        shutil.rmtree(proc_dst)
                    copy_tree_merge(jb_src, proc_dst)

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
                    print("  [+] Embedded Sileo.app, Procursus & ElleKit into overlay")

            print("[6/7] Installing yigitzra1n rc.d hooks & Wi-Fi SSH...")
            ygr_root = os.path.join(stage, "yigitzra1n", "ssh")
            os.makedirs(ygr_root, exist_ok=True)
            shutil.copy2(ssh_pub, os.path.join(ygr_root, "authorized_keys"))
            os.chmod(os.path.join(ygr_root, "authorized_keys"), 0o644)
            ver_p = os.path.join(V5_ROOT, "VERSION")
            ygr_ver = open(ver_p).read().strip() if os.path.isfile(ver_p) else "5.0.5"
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
                    "a10_audio_fix": {"version": "1.0.0"},
                    "a10_sileo_fix": {"version": "1.0.0"},
                    "a10_jetsam_fix": {"version": "1.0.0"},
                    "a10_sb_tweak": {"version": ygr_ver},
                    "a10_gmr_launcher": {"version": "1.1.1"},
                },
            }
            open(os.path.join(stage, "usr", "local", "share", "yigitzra1n", "patches.json"), "w").write(
                _json.dumps(_patches_manifest, indent=2) + "\n"
            )

            bin_sh = os.path.join(stage, "bin", "sh")
            os.makedirs(os.path.dirname(bin_sh), exist_ok=True)
            if os.path.lexists(bin_sh): os.remove(bin_sh)
            os.symlink("/cores/binpack/bin/sh", bin_sh)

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

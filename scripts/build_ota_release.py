#!/usr/bin/env python3
"""Build GitHub Release OTA assets: yigitzra1n-app.zip, yigitzra1n-ota-patches.zip, and yigitzra1n-ota-manifest.json."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import build_yigitzra1n_app
import patch_pmu


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def build_extra_ota_binaries(root: Path, sdk: Path, clang: Path, out_dir: Path) -> dict[str, Path]:
    env = os.environ.copy()
    env.pop("SDKROOT", None)
    out_dir.mkdir(parents=True, exist_ok=True)

    charger_bin = out_dir / "sn2400_charger_daemon"
    print("[+] Building sn2400_charger_daemon (arm64-apple-ios15.0)...")
    subprocess.run(
        [
            str(clang),
            "-isysroot", str(sdk),
            "-target", "arm64-apple-ios15.0",
            "-O2", "-Wall", "-Wextra",
            "-framework", "CoreFoundation",
            str(root / "src/sn2400_charger_daemon.c"),
            "-o", str(charger_bin),
        ],
        check=True,
        env=env,
    )
    subprocess.run(
        [
            "codesign", "-f", "-s", "-", "--pagesize", "4096",
            "--entitlements", str(root / "entitlements/sn2400_charger_daemon.entitlements.plist"),
            str(charger_bin),
        ],
        check=True,
    )
    os.chmod(charger_bin, 0o755)

    photos_dylib = out_dir / "libn71m_photosposterfix.dylib"
    print("[+] Building libn71m_photosposterfix.dylib (arm64-apple-ios15.0)...")
    subprocess.run(
        [
            str(clang),
            "-isysroot", str(sdk),
            "-target", "arm64-apple-ios15.0",
            "-O2", "-Wall", "-Wextra",
            "-dynamiclib", "-fobjc-arc",
            "-framework", "Foundation",
            "-Wl,-no_warn_inits",
            "-install_name", "/usr/lib/libn71m_photosposterfix.dylib",
            str(root / "src/libn71m_photosposterfix.m"),
            "-o", str(photos_dylib),
        ],
        check=True,
        env=env,
    )
    subprocess.run(["codesign", "-f", "-s", "-", "--pagesize", "4096", str(photos_dylib)], check=True)
    os.chmod(photos_dylib, 0o755)

    poster_dylib = out_dir / "libn71m_posterfix.dylib"
    print("[+] Building libn71m_posterfix.dylib (arm64-apple-ios15.0)...")
    subprocess.run(
        [
            str(clang),
            "-isysroot", str(sdk),
            "-target", "arm64-apple-ios15.0",
            "-O2", "-Wall", "-Wextra",
            "-dynamiclib", "-fobjc-arc",
            "-framework", "Foundation",
            "-framework", "CoreFoundation",
            "-Wl,-no_warn_inits",
            "-install_name", "/usr/lib/libn71m_posterfix.dylib",
            str(root / "src/libn71m_posterfix.m"),
            "-o", str(poster_dylib),
        ],
        check=True,
        env=env,
    )
    subprocess.run(["codesign", "-f", "-s", "-", "--pagesize", "4096", str(poster_dylib)], check=True)
    os.chmod(poster_dylib, 0o755)

    notes_dylib = out_dir / "libn71m_notesfix.dylib"
    print("[+] Building libn71m_notesfix.dylib (arm64-apple-ios15.0)...")
    subprocess.run(
        [
            str(clang),
            "-isysroot", str(sdk),
            "-target", "arm64-apple-ios15.0",
            "-O2", "-Wall", "-Wextra",
            "-dynamiclib", "-fobjc-arc",
            "-framework", "Foundation",
            "-Wl,-no_warn_inits",
            "-install_name", "/usr/lib/libn71m_notesfix.dylib",
            str(root / "src/libn71m_notesfix.m"),
            "-o", str(notes_dylib),
        ],
        check=True,
        env=env,
    )
    subprocess.run(["codesign", "-f", "-s", "-", "--pagesize", "4096", str(notes_dylib)], check=True)
    os.chmod(notes_dylib, 0o755)

    bbvoice_dylib = out_dir / "libn71m_bbvoice.dylib"
    print("[+] Building libn71m_bbvoice.dylib (arm64-apple-ios15.0)...")
    subprocess.run(
        [
            str(clang),
            "-isysroot", str(sdk),
            "-target", "arm64-apple-ios15.0",
            "-O2", "-Wall", "-Wextra",
            "-dynamiclib",
            "-Wl,-no_warn_inits",
            "-install_name", "/usr/lib/libn71m_bbvoice.dylib",
            str(root / "src/libn71m_bbvoice.c"),
            "-o", str(bbvoice_dylib),
        ],
        check=True,
        env=env,
    )
    subprocess.run(["codesign", "-f", "-s", "-", "--pagesize", "4096", str(bbvoice_dylib)], check=True)
    os.chmod(bbvoice_dylib, 0o755)

    vpfix_dylib = out_dir / "libn71m_vpfix.dylib"
    print("[+] Building libn71m_vpfix.dylib (arm64-apple-ios15.0)...")
    subprocess.run(
        [
            str(clang),
            "-isysroot", str(sdk),
            "-target", "arm64-apple-ios15.0",
            "-O2", "-Wall", "-Wextra",
            "-dynamiclib",
            "-framework", "CoreFoundation",
            "-Wl,-no_warn_inits",
            "-install_name", "/usr/lib/libn71m_vpfix.dylib",
            str(root / "src/libn71m_vpfix.c"),
            "-o", str(vpfix_dylib),
        ],
        check=True,
        env=env,
    )
    subprocess.run(["codesign", "-f", "-s", "-", "--pagesize", "4096", str(vpfix_dylib)], check=True)
    os.chmod(vpfix_dylib, 0o755)

    login_shim_bin = out_dir / "ygr_login_shim"
    print("[+] Building ygr_login_shim (arm64-apple-ios16.0 + DER)...")
    subprocess.run(
        [
            str(clang),
            "-isysroot", str(sdk),
            "-target", "arm64-apple-ios16.0",
            "-O2", "-Wall", "-Wextra",
            str(root / "src/ygr_login_shim.c"),
            "-o", str(login_shim_bin),
        ],
        check=True,
        env=env,
    )
    subprocess.run(
        [
            "codesign", "-f", "-s", "-", "-i", "com.yigitzra1n.loginshim", "--pagesize", "4096",
            "--generate-entitlement-der",
            "--entitlements", str(root / "entitlements/ygr_login_shim.entitlements.plist"),
            str(login_shim_bin),
        ],
        check=True,
    )
    os.chmod(login_shim_bin, 0o755)

    sudo_shim_bin = out_dir / "ygr_sudo_shim"
    print("[+] Building ygr_sudo_shim (arm64-apple-ios16.0 + DER)...")
    subprocess.run(
        [
            str(clang),
            "-isysroot", str(sdk),
            "-target", "arm64-apple-ios16.0",
            "-O2", "-Wall", "-Wextra",
            str(root / "src/ygr_sudo_shim.c"),
            "-o", str(sudo_shim_bin),
        ],
        check=True,
        env=env,
    )
    subprocess.run(
        [
            "codesign", "-f", "-s", "-", "-i", "com.yigitzra1n.sudoshim", "--pagesize", "4096",
            "--generate-entitlement-der",
            "--entitlements", str(root / "entitlements/ygr_sudo_shim.entitlements.plist"),
            str(sudo_shim_bin),
        ],
        check=True,
    )
    os.chmod(sudo_shim_bin, 0o755)

    avgestalt_dylib = out_dir / "libn71m_avgestalt.dylib"
    print("[+] Building libn71m_avgestalt.dylib (arm64-apple-ios15.0)...")
    subprocess.run(
        [
            str(clang),
            "-isysroot", str(sdk),
            "-target", "arm64-apple-ios15.0",
            "-O2", "-Wall", "-Wextra",
            "-dynamiclib",
            "-framework", "Foundation",
            "-Wl,-no_warn_inits",
            "-install_name", "/usr/lib/libn71m_avgestalt.dylib",
            str(root / "src/libn71m_avgestalt.m"),
            "-o", str(avgestalt_dylib),
        ],
        check=True,
        env=env,
    )
    subprocess.run(["codesign", "-f", "-s", "-", "--pagesize", "4096", str(avgestalt_dylib)], check=True)
    os.chmod(avgestalt_dylib, 0o755)

    return {
        "sn2400_charger_daemon": charger_bin,
        "libn71m_photosposterfix.dylib": photos_dylib,
        "libn71m_posterfix.dylib": poster_dylib,
        "libn71m_notesfix.dylib": notes_dylib,
        "libn71m_bbvoice.dylib": bbvoice_dylib,
        "libn71m_vpfix.dylib": vpfix_dylib,
        "libn71m_avgestalt.dylib": avgestalt_dylib,
        "ygr_login_shim": login_shim_bin,
        "ygr_sudo_shim": sudo_shim_bin,
    }


def build_a10_ota_binaries(root: Path, sdk: Path, clang: Path, out_dir: Path) -> dict[str, Path]:
    env = os.environ.copy()
    env.pop("SDKROOT", None)
    out_dir.mkdir(parents=True, exist_ok=True)
    src_dylibs = root / "targets/d111_ios18/src/dylibs"

    tips_dylib = out_dir / "libygr_tipsmodel.dylib"
    print("[+] Building A10 libygr_tipsmodel.dylib (arm64-apple-ios16.0)...")
    subprocess.run(
        [
            str(clang),
            "-isysroot", str(sdk),
            "-target", "arm64-apple-ios16.0",
            "-O2", "-dynamiclib", "-fobjc-arc",
            "-framework", "Foundation", "-lobjc",
            "-Wl,-no_warn_inits",
            "-install_name", "/usr/lib/libygr_tipsmodel.dylib",
            str(src_dylibs / "libygr_tipsmodel.m"),
            "-o", str(tips_dylib),
        ],
        check=True,
        env=env,
    )
    subprocess.run(["codesign", "-f", "-s", "-", "-i", "com.yigitzra1n.libygr_tipsmodel", "--pagesize", "4096", str(tips_dylib)], check=True)
    os.chmod(tips_dylib, 0o755)

    sensors_dylib = out_dir / "libygr_sensors.dylib"
    print("[+] Building A10 libygr_sensors.dylib (arm64-apple-ios16.0)...")
    subprocess.run(
        [
            str(clang),
            "-isysroot", str(sdk),
            "-target", "arm64-apple-ios16.0",
            "-O2", "-dynamiclib",
            "-framework", "CoreFoundation",
            "-Wl,-undefined,dynamic_lookup,-not_for_dyld_shared_cache,-no_warn_inits",
            "-install_name", "/usr/lib/libygr_sensors.dylib",
            str(src_dylibs / "libygr_sensors.c"),
            "-o", str(sensors_dylib),
        ],
        check=True,
        env=env,
    )
    subprocess.run(["codesign", "-f", "-s", "-", "-i", "com.yigitzra1n.libygr_sensors", "--pagesize", "4096", str(sensors_dylib)], check=True)
    os.chmod(sensors_dylib, 0o755)

    audio_dylib = out_dir / "libygr_audiofix.dylib"
    print("[+] Building A10 libygr_audiofix.dylib (arm64-apple-ios16.0)...")
    subprocess.run(
        [
            str(clang),
            "-isysroot", str(sdk),
            "-target", "arm64-apple-ios16.0",
            "-O2", "-dynamiclib",
            "-Wl,-undefined,dynamic_lookup,-not_for_dyld_shared_cache,-no_warn_inits",
            "-install_name", "/usr/lib/libygr_audiofix.dylib",
            str(src_dylibs / "libygr_audiofix.c"),
            "-o", str(audio_dylib),
        ],
        check=True,
        env=env,
    )
    subprocess.run(["codesign", "-f", "-s", "-", "-i", "com.yigitzra1n.libygr_audiofix", "--pagesize", "4096", str(audio_dylib)], check=True)
    os.chmod(audio_dylib, 0o755)

    cellular_dylib = out_dir / "libygr_cellular.dylib"
    print("[+] Building A10 libygr_cellular.dylib (arm64-apple-ios16.0)...")
    subprocess.run(
        [
            str(clang),
            "-isysroot", str(sdk),
            "-target", "arm64-apple-ios16.0",
            "-O2", "-dynamiclib",
            "-Wl,-no_warn_inits",
            "-install_name", "/usr/lib/libygr_cellular.dylib",
            str(src_dylibs / "libygr_cellular.c"),
            "-o", str(cellular_dylib),
        ],
        check=True,
        env=env,
    )
    subprocess.run(["codesign", "-f", "-s", "-", "-i", "com.yigitzra1n.libygr_cellular", "--pagesize", "4096", str(cellular_dylib)], check=True)
    os.chmod(cellular_dylib, 0o755)

    motion_ar_dylib = out_dir / "libygr_motion_ar.dylib"
    print("[+] Building A10 libygr_motion_ar.dylib (arm64-apple-ios16.0)...")
    subprocess.run(
        [
            str(clang),
            "-isysroot", str(sdk),
            "-target", "arm64-apple-ios16.0",
            "-O2", "-dynamiclib",
            "-framework", "CoreFoundation",
            "-lobjc",
            "-Wl,-undefined,dynamic_lookup",
            "-install_name", "/var/jb/usr/lib/TweakInject/libygr_motion_ar.dylib",
            str(src_dylibs / "libygr_motion_ar.c"),
            "-o", str(motion_ar_dylib),
        ],
        check=True,
        env=env,
    )
    subprocess.run(["codesign", "-f", "-s", "-", "-i", "com.yigitzra1n.libygr_motion_ar", "--pagesize", "4096", str(motion_ar_dylib)], check=True)
    os.chmod(motion_ar_dylib, 0o755)

    gmr_bin = out_dir / "ios16_sshd_launcher_a10"
    print("[+] Building A10 ios16_sshd_launcher (arm64-apple-ios16.0 + DER)...")
    subprocess.run(
        [
            str(clang),
            "-isysroot", str(sdk),
            "-target", "arm64-apple-ios16.0",
            "-O2", "-Wall", "-Wextra",
            str(root / "src/ios16_sshd_launcher.c"),
            "-o", str(gmr_bin),
        ],
        check=True,
        env=env,
    )
    subprocess.run(
        [
            "codesign", "-f", "-s", "-", "-i", "com.yigitzra1n.gmr", "--pagesize", "4096",
            "--generate-entitlement-der",
            "--entitlements", str(root / "entitlements/sshd_launcher.entitlements.plist"),
            str(gmr_bin),
        ],
        check=True,
    )
    os.chmod(gmr_bin, 0o755)

    gmr_cli_bin = out_dir / "giveMeRoot_a10"
    print("[+] Building A10 giveMeRoot (arm64-apple-ios16.0 + DER)...")
    subprocess.run(
        [
            str(clang),
            "-isysroot", str(sdk),
            "-target", "arm64-apple-ios16.0",
            "-O2", "-Wall", "-Wextra",
            str(root / "src/yigitzra1n_givemeroot.c"),
            "-o", str(gmr_cli_bin),
        ],
        check=True,
        env=env,
    )
    subprocess.run(
        [
            "codesign", "-f", "-s", "-", "-i", "com.yigitzra1n.givemeroot", "--pagesize", "4096",
            "--generate-entitlement-der",
            "--entitlements", str(root / "entitlements/givemeroot.entitlements.plist"),
            str(gmr_cli_bin),
        ],
        check=True,
    )
    os.chmod(gmr_cli_bin, 0o755)

    res: dict[str, Path] = {
        "libygr_tipsmodel.dylib": tips_dylib,
        "libygr_sensors.dylib": sensors_dylib,
        "libygr_audiofix.dylib": audio_dylib,
        "libygr_cellular.dylib": cellular_dylib,
        "libygr_motion_ar.dylib": motion_ar_dylib,
        "libygr_motion_ar.plist": src_dylibs / "libygr_motion_ar.plist",
        "ios16_sshd_launcher": gmr_bin,
        "giveMeRoot": gmr_cli_bin,
    }

    se2_candidates = [
        Path(os.environ.get("YIGITZRA1N_A10_DEPS", "")) / "se2_18/extracted" if os.environ.get("YIGITZRA1N_A10_DEPS") else None,
        Path.home() / ".ygr_deps_cache/se2_18/extracted",
        Path.home() / "Library/Application Support/yigitzra1n/build/d111_ios18/deps/se2_18/extracted",
        Path.home() / "Desktop/yigitzra1n-v5/build/d111_ios18/deps/se2_18/extracted",
        root / "build/d111_ios18/deps/se2_18/extracted",
    ]
    cp_src_dir = None
    se2_ext_dir = None
    for cand in se2_candidates:
        if cand is not None and (cand / "System/Library/Audio/Plug-Ins/HAL/CarPlayHalogen.driver/CarPlayHalogen").is_file():
            cp_src_dir = cand / "System/Library/Audio/Plug-Ins/HAL/CarPlayHalogen.driver"
            se2_ext_dir = cand
            break
    if cp_src_dir is not None:
        a10_tools = str(root / "targets/d111_ios18/tools")
        if a10_tools not in sys.path:
            sys.path.insert(0, a10_tools)
        import ygr_arm64_retarget as a10_retarget
        import macho_lc as a10_macho_lc
        cp_bin = out_dir / "CarPlayHalogen"
        cp_plist = out_dir / "CarPlayHalogen_Info.plist"
        shutil.copy2(cp_src_dir / "CarPlayHalogen", cp_bin)
        shutil.copy2(cp_src_dir / "Info.plist", cp_plist)
        cp_ent = out_dir / "cp_hal.ent"
        has_ent = a10_macho_lc.dump_entitlements(str(cp_bin), str(cp_ent))
        a10_retarget.retarget_binary(str(cp_bin), "com.apple.audio.CarPlayHalogen", str(cp_ent) if has_ent else None)
        os.chmod(cp_bin, 0o755)
        os.chmod(cp_plist, 0o644)
        res["CarPlayHalogen"] = cp_bin
        res["CarPlayHalogen_Info.plist"] = cp_plist
        print("[+] Packaged retargeted A10 CarPlayHalogen.driver for OTA")
    else:
        print("[!] Warning: SE 2 CarPlayHalogen.driver not found in cache; A10 OTA will skip CarPlayHalogen.driver")

    se2_d79 = None
    for cand in se2_candidates:
        if cand is not None and (cand / "System/Library/ThermalMonitor/D79AP-Info.plist").is_file():
            se2_d79 = cand / "System/Library/ThermalMonitor/D79AP-Info.plist"
            break
    for model_key, f15_dir_name in (("D111AP", "15files"), ("D101AP", "15files_d101")):
        orig_th = None
        for base_c in (
            Path(os.environ.get("YIGITZRA1N_A10_DEPS", "")) if os.environ.get("YIGITZRA1N_A10_DEPS") else None,
            Path.home() / ".ygr_deps_cache",
            Path.home() / "Library/Application Support/yigitzra1n/build/d111_ios18/deps",
            Path.home() / "Desktop/yigitzra1n-v5/build/d111_ios18/deps",
            root / "build/d111_ios18/deps",
        ):
            if base_c is None:
                continue
            cand_p = base_c / f15_dir_name / "files/System/Library/ThermalMonitor" / f"{model_key}-Info.plist"
            if cand_p.is_file():
                orig_th = cand_p
                break
        if orig_th is not None:
            import copy as _copy
            import plistlib as _plistlib
            th_cfg = _plistlib.loads(orig_th.read_bytes())
            th_clamp = th_cfg.setdefault("contextualClampParams", {})
            upo_v = th_clamp.get("UPOMitigationsThresholdWRa")
            if se2_d79 is not None and "batteryParams" not in th_clamp:
                bp_src = _plistlib.loads(se2_d79.read_bytes()).get("contextualClampParams", {}).get("batteryParams")
                if isinstance(bp_src, dict):
                    bp_cp = _copy.deepcopy(bp_src)
                    if upo_v is not None:
                        bp_cp.setdefault("UPOMitigationsThresholdWRa", {})["-1"] = upo_v
                    th_clamp["batteryParams"] = bp_cp
            out_th = out_dir / f"{model_key}-Info.plist"
            out_th.write_bytes(_plistlib.dumps(th_cfg, fmt=_plistlib.FMT_BINARY))
            os.chmod(out_th, 0o644)
            res[f"{model_key}-Info.plist"] = out_th
            print(f"[+] Packaged native A10 thermal profile {model_key}-Info.plist for OTA")

    ek_debs = sorted((root / ".cache/procursus/debs").glob("ellekit_*.deb"))
    if not ek_debs:
        ek_debs = sorted((Path.home() / "Desktop/yigitzra1n-v5/.cache/procursus/debs").glob("ellekit_*.deb"))
    if ek_debs:
        ek_td = out_dir / "_ek_extract"
        shutil.rmtree(ek_td, ignore_errors=True)
        ek_td.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ar", "x", str(ek_debs[-1])], cwd=str(ek_td), check=True)
        data_tars = sorted(ek_td.glob("data.tar.*"))
        if data_tars:
            ek_root = ek_td / "root"
            ek_root.mkdir(exist_ok=True)
            subprocess.run(["tar", "-xf", str(data_tars[0]), "-C", str(ek_root)], check=True)
            cand_ps = list(ek_root.rglob("ellekit/pspawn.dylib"))
            if cand_ps:
                ps_raw = cand_ps[0].read_bytes()
                ek_old = b"jailbreakd\x00\x00\x00\x00\x00\xea"
                ek_new = b"DriverKit\x00\x00\x00\x00\x00\x00\xe9"
                ek_cnt = ps_raw.count(ek_old)
                if ek_cnt in (1, 2):
                    ps_out = out_dir / "pspawn_dk.dylib"
                    ps_out.write_bytes(ps_raw.replace(ek_old, ek_new))
                    subprocess.run(["codesign", "-f", "-s", "-", "--pagesize", "4096", "-i", "pspawn.dylib", str(ps_out)], check=True)
                    os.chmod(ps_out, 0o644)
                    res["pspawn_dk.dylib"] = ps_out
                    print(f"[+] Packaged DriverKit-safe ElleKit pspawn.dylib ({ek_cnt} slice(s)) for OTA")
        shutil.rmtree(ek_td, ignore_errors=True)

    se2_cp_dir = None
    for cand in se2_candidates:
        if cand is not None and (cand / "Applications/CarPlaySettings.app/CarPlaySettings").is_file():
            se2_cp_dir = cand
            break
    if se2_cp_dir is not None:
        se2_ext_dir = se2_cp_dir
        import plistlib as _plistlib
        a10_tools = str(root / "targets/d111_ios18/tools")
        if a10_tools not in sys.path:
            sys.path.insert(0, a10_tools)
        import ygr_arm64_retarget as a10_retarget
        import macho_lc as a10_macho_lc
        cp_stage = out_dir / "carplay_stage"
        shutil.rmtree(cp_stage, ignore_errors=True)
        cp_stage.mkdir(parents=True, exist_ok=True)
        cp_bundles = (
            ("Applications/CarPlaySettings.app", "CarPlaySettings"),
            ("Applications/CarPlaySplashScreen.app", "CarPlaySplashScreen"),
            ("Applications/CarPlayWallpaper.app", "CarPlayWallpaper"),
            ("System/Library/CoreServices/CarPlay.app", "CarPlay"),
            ("System/Library/CoreServices/CarPlayTemplateUIHost.app", "CarPlayTemplateUIHost"),
            ("System/Library/PreferenceBundles/CarKitSettings.bundle", "CarKitSettings"),
        )
        cp_entries: list[tuple[str, str, str, Path]] = []
        for cp_rel, cp_exe in cp_bundles:
            b_src = se2_ext_dir / cp_rel
            if not b_src.is_dir():
                continue
            b_dst = cp_stage / cp_rel
            b_dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(b_src, b_dst, symlinks=True)
            cp_ident = f"com.apple.{cp_exe}"
            info_p = b_dst / "Info.plist"
            if info_p.is_file():
                try:
                    cp_ident = _plistlib.loads(info_p.read_bytes()).get("CFBundleIdentifier") or cp_ident
                except Exception:
                    pass
            bin_p = b_dst / cp_exe
            if bin_p.is_file():
                ent_p = out_dir / f"{cp_exe}.ent"
                has_ent = a10_macho_lc.dump_entitlements(str(bin_p), str(ent_p))
                a10_retarget.retarget_binary(str(bin_p), cp_ident, str(ent_p) if has_ent else None)
                a10_macho_lc.resign(str(b_dst), cp_ident, str(ent_p) if has_ent else None)
                os.chmod(bin_p, 0o755)
            for f_p in sorted(b_dst.rglob("*")):
                if f_p.is_file() and not f_p.is_symlink():
                    rel_in = str(f_p.relative_to(cp_stage))
                    mode_s = "0755" if f_p == bin_p else "0644"
                    cp_entries.append((f"files/carplay/{rel_in}", f"/{rel_in}", mode_s, f_p))
        for cp_pl in ("com.apple.CarPlayApp.plist", "com.apple.carkitd.plist"):
            pl_src = se2_ext_dir / "System/Library/LaunchDaemons" / cp_pl
            if pl_src.is_file():
                for dsub in ("System/Library/LaunchDaemons", "Library/LaunchDaemons"):
                    pl_dst = cp_stage / dsub / cp_pl
                    pl_dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(pl_src, pl_dst)
                    os.chmod(pl_dst, 0o644)
                    rel_in = f"{dsub}/{cp_pl}"
                    cp_entries.append((f"files/carplay/{rel_in}", f"/{rel_in}", "0644", pl_dst))
        if cp_entries:
            res["carplay_entries"] = cp_entries  # type: ignore[assignment]
            print(f"[+] Packaged {len(cp_entries)} retargeted A10 CarPlay files for OTA")

    return res


def main() -> None:
    ap = argparse.ArgumentParser(description="Build yigitzra1n iOS App & OTA Patch release assets")
    ap.add_argument("--root", default=str(SCRIPT_DIR.parent))
    ap.add_argument("--out-dir", default="")
    ap.add_argument("--version", default="")
    args = ap.parse_args()

    root = Path(args.root).resolve()
    out_dir = Path(args.out_dir).resolve() if args.out_dir else (root / "build/ota_release")
    out_dir.mkdir(parents=True, exist_ok=True)

    ver = args.version.strip()
    if not ver:
        vf = root / "VERSION"
        ver = vf.read_text(encoding="utf-8", errors="ignore").strip() if vf.is_file() else "5.4.6"

    app_zip = out_dir / "yigitzra1n-app.zip"
    app_out = root / "build/yigitzra1n.app"

    print("=== [1/3] Building yigitzra1n.app, libyigitzra1n_sb.dylib & ios16_sshd_launcher ===")
    subprocess.run(
        [
            sys.executable,
            str(SCRIPT_DIR / "build_yigitzra1n_app.py"),
            "--root", str(root),
            "--out-app", str(app_out),
            "--zip-out", str(app_zip),
            "--version", ver,
        ],
        check=True,
    )

    sdk, _swiftc, clang = build_yigitzra1n_app.find_xcode_toolchain()
    pv = patch_pmu.PATCH_VERSIONS

    print("=== [2/3] Building OTA daemon & tweak binaries ===")
    with tempfile.TemporaryDirectory(prefix="yg_ota_stage_") as td_s:
        td = Path(td_s)
        files_dir = td / "files"
        extras = build_extra_ota_binaries(root, sdk, clang, files_dir)

        sb_src = root / "build/bin/libyigitzra1n_sb.dylib"
        launcher_src = root / "build/bin/ios16_sshd_launcher"
        assert sb_src.is_file() and launcher_src.is_file()

        ota_files: dict[str, Path] = {
            "files/sn2400_charger_daemon": extras["sn2400_charger_daemon"],
            "files/ios16_sshd_launcher": launcher_src,
            "files/libyigitzra1n_sb.dylib": sb_src,
            "files/libn71m_photosposterfix.dylib": extras["libn71m_photosposterfix.dylib"],
            "files/libn71m_posterfix.dylib": extras["libn71m_posterfix.dylib"],
            "files/libn71m_notesfix.dylib": extras["libn71m_notesfix.dylib"],
            "files/libn71m_bbvoice.dylib": extras["libn71m_bbvoice.dylib"],
            "files/libn71m_vpfix.dylib": extras["libn71m_vpfix.dylib"],
            "files/libn71m_avgestalt.dylib": extras["libn71m_avgestalt.dylib"],
            "files/ygr_login_shim": extras["ygr_login_shim"],
            "files/ygr_sudo_shim": extras["ygr_sudo_shim"],
        }

        dt_n71map_src = root / "build/ota_dt/DeviceTree.n71map.im4p"
        dt_n71ap_src = root / "build/ota_dt/DeviceTree.n71ap.im4p"
        if not dt_n71map_src.is_file():
            dt_n71map_src = root / "build/DeviceTree.n71map.im4p"
        if not dt_n71ap_src.is_file():
            dt_n71ap_src = root / "build/DeviceTree.n71ap.im4p"
        if dt_n71map_src.is_file() and dt_n71ap_src.is_file():
            patch_pmu.verify_v22_dt_im4p(dt_n71map_src)
            patch_pmu.verify_v22_dt_im4p(dt_n71ap_src)
            ota_files["files/DeviceTree.n71map.im4p"] = dt_n71map_src
            ota_files["files/DeviceTree.n71ap.im4p"] = dt_n71ap_src

        patches_list = [
            {
                "id": "sn2400_charger",
                "version": pv["sn2400_charger"],
                "title": "Smart Charging & Battery Protection",
                "summary": "Balances heat while charging and reduces idle battery drain.",
                "title_tr": "Akıllı Şarj ve Pil Koruması",
                "summary_tr": "Şarj sırasında ısınmayı dengeler ve bekleme modunda pil tüketimini azaltır.",
                "technical_detail": "/usr/local/libexec/sn2400_charger_daemon (thermal-aware charging & low-wakeup daemon)",
                "requires_respring": False,
                "requires_reboot": False,
                "files": [
                    {
                        "src": "files/sn2400_charger_daemon",
                        "dst": "/usr/local/libexec/sn2400_charger_daemon",
                        "mode": "0755",
                        "sha256": sha256_file(ota_files["files/sn2400_charger_daemon"]),
                    }
                ],
                "actions": ["reload_sn2400"],
            },
            {
                "id": "sshd_launcher",
                "version": pv["sshd_launcher"],
                "title": "Tweak, Sileo & SSH Startup Fix",
                "summary": "Automatically signs installed tweaks and Sileo apps so they load cleanly at boot.",
                "title_tr": "Tweak, Sileo ve SSH Başlatma Düzeltmesi",
                "summary_tr": "Kurulan tweak ve Sileo uygulamalarının açılışta otomatik imzalanıp sorunsuz çalışmasını sağlar.",
                "technical_detail": f"ios16_sshd_launcher / gmr v{pv['sshd_launcher']} + APT 4KB CS_ADHOC/DER hook + ElleKit loader",
                "requires_respring": False,
                "requires_reboot": False,
                "files": [
                    {
                        "src": "files/ios16_sshd_launcher",
                        "dst": "/usr/local/libexec/ios16_sshd_launcher",
                        "mode": "0755",
                        "sha256": sha256_file(ota_files["files/ios16_sshd_launcher"]),
                    }
                ],
                "actions": ["fix_jb_apps", "activate_ellekit"],
            },
            {
                "id": "sb_tweak",
                "version": ver,
                "title": "Home Screen, Dynamic Island & Gestures",
                "summary": "Updates iPhone X gestures, Dynamic Island, Lock Screen, and Control Center features.",
                "title_tr": "Ana Ekran, Dynamic Island ve Hareketler",
                "summary_tr": "iPhone X hareketleri, Dynamic Island, kilit ekranı ve Denetim Merkezi özelliklerini günceller.",
                "technical_detail": "/usr/lib/libyigitzra1n_sb.dylib",
                "requires_respring": True,
                "requires_reboot": False,
                "files": [
                    {
                        "src": "files/libyigitzra1n_sb.dylib",
                        "dst": "/usr/lib/libyigitzra1n_sb.dylib",
                        "mode": "0755",
                        "sha256": sha256_file(ota_files["files/libyigitzra1n_sb.dylib"]),
                    }
                ],
                "actions": ["respring"],
            },
            {
                "id": "photos_poster_fix",
                "version": pv["photos_poster_fix"],
                "title": "Black Photo Wallpaper Preview Fix",
                "summary": "Fixes photo wallpapers turning black in the Lock Screen preview.",
                "title_tr": "Fotoğraf Duvar Kâğıdı Siyah Ekran Düzeltmesi",
                "summary_tr": "Kilit ekranına fotoğraf eklerken önizlemenin siyah görünmesi sorununu giderir.",
                "technical_detail": "/usr/lib/libn71m_photosposterfix.dylib (PhotosPosterProvider)",
                "requires_respring": False,
                "requires_reboot": False,
                "files": [
                    {
                        "src": "files/libn71m_photosposterfix.dylib",
                        "dst": "/usr/lib/libn71m_photosposterfix.dylib",
                        "mode": "0755",
                        "sha256": sha256_file(ota_files["files/libn71m_photosposterfix.dylib"]),
                    }
                ],
                "actions": ["kill_photos_poster"],
            },
            {
                "id": "notes_fix",
                "version": pv["notes_fix"],
                "title": "Notes App Crash Fix",
                "summary": "Prevents the Notes app from crashing during iCloud sync.",
                "title_tr": "Notlar Uygulaması Çökme Düzeltmesi",
                "summary_tr": "Notlar uygulamasının iCloud senkronizasyonu sırasında kapanmasını engeller.",
                "technical_detail": "/usr/lib/libn71m_notesfix.dylib (MobileNotes Coherence fix)",
                "requires_respring": False,
                "requires_reboot": False,
                "files": [
                    {
                        "src": "files/libn71m_notesfix.dylib",
                        "dst": "/usr/lib/libn71m_notesfix.dylib",
                        "mode": "0755",
                        "sha256": sha256_file(ota_files["files/libn71m_notesfix.dylib"]),
                    }
                ],
                "actions": ["patch_mobile_notes"],
            },
            {
                "id": "thermal_relief",
                "version": pv["thermal_relief"],
                "title": "Default Thermal Management Restore",
                "summary": "Restores the device's heat control behavior to stock Apple defaults.",
                "title_tr": "Orijinal Isı Yönetimi Ayarları",
                "summary_tr": "Cihazın ısı kontrol ayarlarını Apple'ın varsayılan değerlerine döndürür.",
                "technical_detail": "ThermalMonitor stock plist restore + thermalmonitord reload",
                "requires_respring": False,
                "requires_reboot": False,
                "files": [],
                "actions": ["restore_thermal_defaults"],
            },
            {
                "id": "sileo_dpkg_krw0",
                "version": pv["sileo_dpkg_krw0"],
                "title": "Sileo Package Install Repair",
                "summary": "Fixes interrupted package installs and missing Sileo/dpkg folders.",
                "title_tr": "Sileo Paket Kurulumu Onarımı",
                "summary_tr": "Yarıda kalan paket kurulumlarını temizler ve Sileo/dpkg klasör hatalarını onarır.",
                "technical_detail": "/var/jb/var/lib/dpkg & sileolists permissions + dpkg --configure -a",
                "requires_respring": False,
                "requires_reboot": False,
                "files": [],
                "actions": ["repair_dpkg"],
            },
            {
                "id": "bbvoice_fix",
                "version": pv["bbvoice_fix"],
                "title": "Cellular Calls, SMS & LTE Fix",
                "summary": "Fixes cellular voice calls, SMS messaging, and LTE mobile data reliability.",
                "title_tr": "Hücresel Arama, SMS ve LTE Düzeltmesi",
                "summary_tr": "Sesli arama, SMS ve mobil veri bağlantısının kararlı çalışmasını sağlar.",
                "technical_detail": "/usr/lib/libn71m_bbvoice.dylib (CommCenter Mav13 D20/J128 hybrid)",
                "requires_respring": False,
                "requires_reboot": False,
                "files": [
                    {
                        "src": "files/libn71m_bbvoice.dylib",
                        "dst": "/usr/lib/libn71m_bbvoice.dylib",
                        "mode": "0755",
                        "sha256": sha256_file(ota_files["files/libn71m_bbvoice.dylib"]),
                    }
                ],
                "actions": ["patch_commcenter_bbvoice"],
            },
            {
                "id": "vp_audio_fix",
                "version": pv["vp_audio_fix"],
                "title": "Call Microphone Volume & Echo Fix",
                "summary": "Fixes low call microphone volume, noise reduction, and echo cancellation.",
                "title_tr": "Arama Mikrofon Sesi ve Yankı Düzeltmesi",
                "summary_tr": "Telefon görüşmelerinde kısık mikrofon sesini yükseltir, gürültü ve yankı engellemeyi düzeltir.",
                "technical_detail": "/usr/lib/libn71m_vpfix.dylib (mediaserverd VoiceProcessorV4 + d20-* AU tunings)",
                "requires_respring": False,
                "requires_reboot": False,
                "files": [
                    {
                        "src": "files/libn71m_vpfix.dylib",
                        "dst": "/usr/lib/libn71m_vpfix.dylib",
                        "mode": "0755",
                        "sha256": sha256_file(ota_files["files/libn71m_vpfix.dylib"]),
                    }
                ],
                "actions": ["patch_mediaserverd_vpfix"],
            },
            {
                "id": "siri_mic_fix",
                "version": pv["siri_mic_fix"],
                "title": "Siri, Dictation & 6s Plus Call Audio Fix",
                "summary": "Fixes Siri and Dictation microphone input and restores iPhone 6s Plus call and speaker audio.",
                "title_tr": "Siri, Dikte ve 6s Plus Arama Sesi Düzeltmesi",
                "summary_tr": "Siri ve sesle yazmanın mikrofonu duymasını sağlar; iPhone 6s Plus arama ve hoparlör sesini düzeltir.",
                "technical_detail": "VirtualAudio.plugin CS42L71 vspd patch + N66 audio/EANC/Taptic tables",
                "requires_respring": False,
                "requires_reboot": False,
                "files": [],
                "actions": ["patch_virtualaudio_vspd"],
            },
            {
                "id": "jetsam_stability",
                "version": "1.1",
                "title": "2 GB RAM Stability & Crash Fix",
                "summary": "Tunes memory limits (including J71t) to reduce sudden closes of Lock Screen, calling, and system services.",
                "title_tr": "2 GB RAM Uygulama Kapanma Düzeltmesi",
                "summary_tr": "J71t dâhil bellek sınırlarını optimize ederek kilit ekranı, arama ve sistem servislerinin ani kapanmasını azaltır.",
                "technical_detail": "com.apple.jetsamproperties.{N71*,N66*,J71*,J72*}.plist (TrustedPeersHelper, CommCenter, mediaserverd, assetsd, contacts.donation-agent, biometrickitd)",
                "requires_respring": False,
                "requires_reboot": True,
                "files": [],
                "actions": ["patch_jetsam_stability"],
            },
            {
                "id": "webinspectord_fix",
                "version": "1.0",
                "title": "Stop Background Crash Loop & Battery Drain",
                "summary": "Stops the background Web Inspector service from restarting every 10 seconds and wearing down storage.",
                "title_tr": "Arka Plan Çökme Döngüsü ve Pil Tüketimi Düzeltmesi",
                "summary_tr": "Web Inspector servisinin her 10 saniyede bir yeniden başlayıp pil ve depolama tüketmesini durdurur.",
                "technical_detail": "Disables user/501/com.apple.webinspectord in launchd disabled.501.plist",
                "requires_respring": False,
                "requires_reboot": False,
                "files": [],
                "actions": ["disable_webinspectord"],
            },
            {
                "id": "newterm_login_fix",
                "version": "1.0.0",
                "title": "NewTerm \"Session Ended\" Fix",
                "summary": "Fixes NewTerm closing immediately when opening a shell session.",
                "title_tr": "NewTerm \"Oturum Sonlandı\" Düzeltmesi",
                "summary_tr": "NewTerm terminal uygulamasının açılır açılmaz kapanması sorununu giderir.",
                "technical_detail": "/usr/local/share/yigitzra1n/ygr_login_shim (C locale, controlling tty, helper signing)",
                "requires_respring": False,
                "requires_reboot": False,
                "files": [
                    {
                        "src": "files/ygr_login_shim",
                        "dst": "/usr/local/share/yigitzra1n/ygr_login_shim",
                        "mode": "0755",
                        "sha256": sha256_file(extras["ygr_login_shim"]),
                    }
                ],
                "actions": ["fix_newterm_login"],
            },
            {
                "id": "sudo_bridge",
                "version": "1.0.0",
                "title": "Terminal sudo Support",
                "summary": "Enables password-verified sudo commands inside NewTerm.",
                "title_tr": "Terminalde sudo Komutu Desteği",
                "summary_tr": "NewTerm içinde root parolasıyla güvenli sudo kullanımını etkinleştirir.",
                "technical_detail": "ygr_sudo_shim + GMR SHA-512 root verification bridge",
                "requires_respring": False,
                "requires_reboot": False,
                "files": [
                    {
                        "src": "files/ios16_sshd_launcher",
                        "dst": "/usr/local/libexec/ios16_sshd_launcher",
                        "mode": "0755",
                        "sha256": sha256_file(launcher_src),
                    },
                    {
                        "src": "files/ygr_sudo_shim",
                        "dst": "/usr/local/share/yigitzra1n/ygr_sudo_shim",
                        "mode": "0755",
                        "sha256": sha256_file(extras["ygr_sudo_shim"]),
                    },
                ],
                "actions": ["install_sudo_bridge"],
            },
            {
                "id": "camera_orientation_fix",
                "version": pv["camera_orientation_fix"],
                "title": "Camera Landscape UI Fix",
                "summary": "Stops the Camera interface from rotating awkwardly like an iPad in landscape mode.",
                "title_tr": "Kamera Yatay Ekran Düzeltmesi",
                "summary_tr": "Telefonu yan tutunca Kamera arayüzünün iPad gibi bozulmasını engeller.",
                "technical_detail": "/usr/lib/libn71m_avgestalt.dylib",
                "requires_respring": False,
                "requires_reboot": False,
                "files": [
                    {
                        "src": "files/libn71m_avgestalt.dylib",
                        "dst": "/usr/lib/libn71m_avgestalt.dylib",
                        "mode": "0755",
                        "sha256": sha256_file(ota_files["files/libn71m_avgestalt.dylib"]),
                    }
                ],
                "actions": ["restart_camera"],
            },
            {
                "id": "posterboard_alpha_fix",
                "version": pv["posterboard_alpha_fix"],
                "title": "Lock Screen Depth Wallpaper Black Background Fix",
                "summary": "Fixes black backgrounds behind layered Lock Screen wallpapers in the switcher.",
                "title_tr": "Kilit Ekranı Derinlik Efekti Siyah Arka Plan Düzeltmesi",
                "summary_tr": "Kilit ekranı duvar kâğıdı seçicisinde derinlik katmanının siyah görünmesini düzeltir.",
                "technical_detail": "/usr/lib/libn71m_posterfix.dylib (PosterBoard sRGB BGRA floating-layer alpha)",
                "requires_respring": True,
                "requires_reboot": False,
                "files": [
                    {
                        "src": "files/libn71m_posterfix.dylib",
                        "dst": "/usr/lib/libn71m_posterfix.dylib",
                        "mode": "0755",
                        "sha256": sha256_file(ota_files["files/libn71m_posterfix.dylib"]),
                    }
                ],
                "actions": ["patch_posterboard_alpha"],
            },
        ]

        if "files/DeviceTree.n71map.im4p" in ota_files and "files/DeviceTree.n71ap.im4p" in ota_files:
            patches_list.append(
                {
                    "id": "usb_charger_dt_fix",
                    "version": pv["usb_charger_dt_fix"],
                    "title": "Wall Charger & Powerbank Speed Fix",
                    "summary": "Restores full-speed charging from wall adapters, USB-C PD chargers, and powerbanks (requires 1 DFU Boot).",
                    "title_tr": "Duvar Adaptörü ve Hızlı Şarj Düzeltmesi",
                    "summary_tr": "iPhone 6s'in duvar prizi, USB-C adaptör ve powerbank ile tam hızda şarj olmasını sağlar (1 kez DFU Boot gerekir).",
                    "technical_detail": "Preboot DeviceTree.n71(m)ap.im4p stock USB charger detection",
                    "requires_respring": False,
                    "requires_reboot": True,
                    "files": [
                        {
                            "src": "files/DeviceTree.n71map.im4p",
                            "dst": "/usr/local/share/yigitzra1n/DeviceTree.n71map.im4p",
                            "mode": "0644",
                            "sha256": sha256_file(ota_files["files/DeviceTree.n71map.im4p"]),
                        },
                        {
                            "src": "files/DeviceTree.n71ap.im4p",
                            "dst": "/usr/local/share/yigitzra1n/DeviceTree.n71ap.im4p",
                            "mode": "0644",
                            "sha256": sha256_file(ota_files["files/DeviceTree.n71ap.im4p"]),
                        },
                    ],
                    "actions": ["install_usb_charger_dt"],
                }
            )

        desktop_only = [
            {
                "id": "pmu_kernel_dt",
                "version": pv["pmu_kernel_dt"],
                "title": "Power Management & 3.5mm Headphone Fix",
                "note": "Requires yigitzra1n patch on Mac/Linux followed by DFU Boot.",
                "title_tr": "Güç Yönetimi ve 3.5 mm Kulaklık Düzeltmesi",
                "note_tr": "Bilgisayardan yigitzra1n patch + DFU Boot ile kurulur.",
            },
            {
                "id": "health_support",
                "version": pv["health_support"],
                "title": "Apple Health App Support",
                "note": "Requires yigitzra1n patch on Mac/Linux.",
                "title_tr": "Sağlık Uygulaması Desteği",
                "note_tr": "Bilgisayardan yigitzra1n patch ile kurulur.",
            },
        ]

        inner_manifest = {
            "schema": 1,
            "target": "a9_ios16",
            "yigitzra1n_version": ver,
            "built_at": int(time.time()),
            "patches": patches_list,
            "desktop_only": desktop_only,
        }

        print("=== [3/4] Packaging iPhone 6s OTA patches & manifest ===")
        ota_zip = out_dir / "yigitzra1n-ota-patches.zip"
        with zipfile.ZipFile(ota_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("manifest.json", json.dumps(inner_manifest, indent=2) + "\n")
            for arc_name, src_p in ota_files.items():
                zf.write(src_p, arcname=arc_name)

        app_zip_sha = sha256_file(app_zip)
        zip_sha = sha256_file(ota_zip)
        public_manifest = {
            "schema": 1,
            "target": "a9_ios16",
            "yigitzra1n_version": ver,
            "built_at": inner_manifest["built_at"],
            "archive_sha256": zip_sha,
            "app_zip_sha256": app_zip_sha,
            "patches": [
                {
                    "id": p["id"],
                    "version": p["version"],
                    "title": p["title"],
                    "summary": p["summary"],
                    "title_tr": p["title_tr"],
                    "summary_tr": p["summary_tr"],
                    "technical_detail": p["technical_detail"],
                    "requires_respring": p["requires_respring"],
                    "requires_reboot": p["requires_reboot"],
                }
                for p in patches_list
            ],
            "desktop_only": desktop_only,
        }
        pub_manifest_path = out_dir / "yigitzra1n-ota-manifest.json"
        pub_manifest_path.write_text(json.dumps(public_manifest, indent=2) + "\n", encoding="utf-8")

        print("=== [4/4] Building & packaging A10 (iPhone 7 / 7 Plus) iOS 18 OTA patches ===")
        a10_dir = td / "a10_files"
        a10_bins = build_a10_ota_binaries(root, sdk, clang, a10_dir)
        a10_files: dict[str, Path] = {
            "files/libygr_tipsmodel.dylib": a10_bins["libygr_tipsmodel.dylib"],
            "files/libygr_sensors.dylib": a10_bins["libygr_sensors.dylib"],
            "files/libygr_audiofix.dylib": a10_bins["libygr_audiofix.dylib"],
            "files/libygr_cellular.dylib": a10_bins["libygr_cellular.dylib"],
            "files/libygr_motion_ar.dylib": a10_bins["libygr_motion_ar.dylib"],
            "files/libygr_motion_ar.plist": a10_bins["libygr_motion_ar.plist"],
            "files/libyigitzra1n_sb.dylib": sb_src,
            "files/ios16_sshd_launcher": a10_bins["ios16_sshd_launcher"],
            "files/giveMeRoot": a10_bins["giveMeRoot"],
            "files/ygr_login_shim": extras["ygr_login_shim"],
            "files/ygr_sudo_shim": extras["ygr_sudo_shim"],
        }
        a10_audio_files = [
            {
                "src": "files/libygr_audiofix.dylib",
                "dst": "/usr/lib/libygr_audiofix.dylib",
                "mode": "0755",
                "sha256": sha256_file(a10_files["files/libygr_audiofix.dylib"]),
            }
        ]
        a10_audio_actions = ["patch_a10_audiomxd", "patch_a10_virtualaudio_bt", "generate_a10_d79_tunings"]
        if "CarPlayHalogen" in a10_bins and "CarPlayHalogen_Info.plist" in a10_bins:
            a10_files["files/CarPlayHalogen.driver/CarPlayHalogen"] = a10_bins["CarPlayHalogen"]
            a10_files["files/CarPlayHalogen.driver/Info.plist"] = a10_bins["CarPlayHalogen_Info.plist"]
            a10_audio_files.extend([
                {
                    "src": "files/CarPlayHalogen.driver/CarPlayHalogen",
                    "dst": "/System/Library/Audio/Plug-Ins/HAL/CarPlayHalogen.driver/CarPlayHalogen",
                    "mode": "0755",
                    "sha256": sha256_file(a10_bins["CarPlayHalogen"]),
                },
                {
                    "src": "files/CarPlayHalogen.driver/Info.plist",
                    "dst": "/System/Library/Audio/Plug-Ins/HAL/CarPlayHalogen.driver/Info.plist",
                    "mode": "0644",
                    "sha256": sha256_file(a10_bins["CarPlayHalogen_Info.plist"]),
                },
            ])
            a10_audio_actions.append("restart_a10_audio_airplay")
        for mk in ("D111AP", "D101AP"):
            if f"{mk}-Info.plist" in a10_bins:
                a10_files[f"files/ThermalMonitor/{mk}-Info.plist"] = a10_bins[f"{mk}-Info.plist"]
        if "pspawn_dk.dylib" in a10_bins:
            a10_files["files/ellekit/pspawn.dylib"] = a10_bins["pspawn_dk.dylib"]
        a10_carplay_files = []
        for c_src, c_dst, c_mode, c_path in a10_bins.get("carplay_entries", []):  # type: ignore[assignment]
            a10_files[c_src] = c_path
            a10_carplay_files.append({
                "src": c_src,
                "dst": c_dst,
                "mode": c_mode,
                "sha256": sha256_file(c_path),
            })
        a10_patches_list = [
            {
                "id": "a10_tips_fix",
                "version": "1.0.0",
                "title": "Apple Tips App Fix",
                "summary": "Fixes the Apple Tips app failing to load on iOS 18.",
                "title_tr": "İpuçları Uygulaması Açılma Düzeltmesi",
                "summary_tr": "Apple İpuçları uygulamasının iOS 18'de açılmama veya boş kalma sorununu giderir.",
                "technical_detail": "/usr/lib/libygr_tipsmodel.dylib (tipsd & Tips.app model override)",
                "requires_respring": False,
                "requires_reboot": False,
                "files": [
                    {
                        "src": "files/libygr_tipsmodel.dylib",
                        "dst": "/usr/lib/libygr_tipsmodel.dylib",
                        "mode": "0755",
                        "sha256": sha256_file(a10_files["files/libygr_tipsmodel.dylib"]),
                    }
                ],
                "actions": ["patch_a10_tipsd"],
            },
            {
                "id": "a10_sensors_fix",
                "version": "1.2.0",
                "title": "High CPU Usage & Overheating Fix",
                "summary": "Stops location services from constantly using 20–35% CPU and overheating the phone.",
                "title_tr": "Yüksek İşlemci Kullanımı ve Isınma Düzeltmesi",
                "summary_tr": "Konum servisinin sürekli %20–35 işlemci tüketip cihazı ısıtmasını durdurur.",
                "technical_detail": "/usr/lib/libygr_sensors.dylib (AppleSPUHIDDriver vtbl_v1/v2 +0x50)",
                "requires_respring": False,
                "requires_reboot": False,
                "files": [
                    {
                        "src": "files/libygr_sensors.dylib",
                        "dst": "/usr/lib/libygr_sensors.dylib",
                        "mode": "0755",
                        "sha256": sha256_file(a10_files["files/libygr_sensors.dylib"]),
                    }
                ],
                "actions": ["restart_locationd"],
            },
            {
                "id": "a10_motion_ar_fix",
                "version": "1.1.1",
                "title": "Compass & Measure App Fix",
                "summary": "Fixes motion sensor translation so Compass and Measure work accurately.",
                "title_tr": "Pusula ve Ölçüm Uygulaması Düzeltmesi",
                "summary_tr": "Hareket sensörlerini uyarlayarak Pusula ve Ölçüm uygulamalarının doğru çalışmasını sağlar.",
                "technical_detail": "/private/var/jb/usr/lib/TweakInject/libygr_motion_ar.dylib (CoreMotion HID + AppleCV3D)",
                "requires_respring": False,
                "requires_reboot": False,
                "files": [
                    {
                        "src": "files/libygr_motion_ar.dylib",
                        "dst": "/private/var/jb/usr/lib/TweakInject/libygr_motion_ar.dylib",
                        "mode": "0755",
                        "sha256": sha256_file(a10_files["files/libygr_motion_ar.dylib"]),
                    },
                    {
                        "src": "files/libygr_motion_ar.plist",
                        "dst": "/private/var/jb/usr/lib/TweakInject/libygr_motion_ar.plist",
                        "mode": "0644",
                        "sha256": sha256_file(a10_files["files/libygr_motion_ar.plist"]),
                    },
                ],
                "actions": ["restart_compass_measure"],
            },
            {
                "id": "a10_audio_fix",
                "version": "1.2.0",
                "title": "Call Microphone, Bluetooth & Audio CPU Fix",
                "summary": "Fixes outgoing call microphone audio, Bluetooth output routing, and audio service CPU spikes.",
                "title_tr": "Arama Mikrofonu, Bluetooth ve Ses Servisi Düzeltmesi",
                "summary_tr": "Aramada karşıya ses gitmeme sorununu, Bluetooth ses yönlendirmesini ve ses servisi işlemci döngüsünü düzeltir.",
                "technical_detail": "/usr/lib/libygr_audiofix.dylib (VoiceProcessorV5 D79) + VirtualAudio BT + CarPlayHalogen",
                "requires_respring": False,
                "requires_reboot": False,
                "files": a10_audio_files,
                "actions": a10_audio_actions,
            },
            {
                "id": "a10_cellular_fix",
                "version": "1.0.0",
                "title": "VoLTE & Cellular Baseband Fix",
                "summary": "Updates cellular hardware configuration and PRI/GRI routing for VoLTE and IMS support.",
                "title_tr": "VoLTE ve Hücresel Şebeke Düzeltmesi",
                "summary_tr": "VoLTE ve IMS desteği için hücresel donanım yapılandırmasını ve PRI/GRI yönlendirmesini günceller.",
                "technical_detail": "/usr/lib/libygr_cellular.dylib (D79 overrides + isolated ICE16 PRI/GRI hooks)",
                "requires_respring": False,
                "requires_reboot": False,
                "files": [
                    {
                        "src": "files/libygr_cellular.dylib",
                        "dst": "/usr/lib/libygr_cellular.dylib",
                        "mode": "0755",
                        "sha256": sha256_file(a10_files["files/libygr_cellular.dylib"]),
                    }
                ],
                "actions": ["restart_commcenter"],
            },
            *(
                [
                    {
                        "id": "a10_thermal_fix",
                        "version": "1.1.0",
                        "title": "Native Thermal Control & Heat Protection",
                        "summary": "Enables proper iPhone 7 and 7 Plus thermal management so the phone cools safely under load.",
                        "title_tr": "Doğal Isı Kontrolü ve Aşırı Isınma Koruması",
                        "summary_tr": "iPhone 7 / 7 Plus'a özel ısı profillerini etkinleştirerek aşırı ısınmada güvenli soğutma sağlar.",
                        "technical_detail": "thermalmonitord tm1999 class fix + native D101AP/D111AP ThermalMonitor plists",
                        "requires_respring": False,
                        "requires_reboot": False,
                        "files": [
                            {
                                "src": f"files/ThermalMonitor/{mk}-Info.plist",
                                "dst": f"/System/Library/ThermalMonitor/{mk}-Info.plist",
                                "mode": "0644",
                                "sha256": sha256_file(a10_bins[f"{mk}-Info.plist"]),
                            }
                            for mk in ("D111AP", "D101AP")
                            if f"{mk}-Info.plist" in a10_bins
                        ],
                        "actions": ["patch_a10_thermalmonitord", "restart_thermalmonitord"],
                    }
                ]
                if any(f"{mk}-Info.plist" in a10_bins for mk in ("D111AP", "D101AP"))
                else []
            ),
            {
                "id": "a10_d101_camera_fix",
                "version": "1.0.2",
                "title": "iPhone 7 Camera & Switching Fix",
                "summary": "Fixes camera capture and front/back camera switching issues on iPhone 7.",
                "title_tr": "iPhone 7 Kamera ve Lens Geçişi Düzeltmesi",
                "summary_tr": "iPhone 7'de kamera açılma, fotoğraf işleme ve ön/arka kamera geçiş sorunlarını giderir.",
                "technical_detail": "D101 CMCapture AVCaptureSession.plist sync + cameracaptured restart",
                "requires_respring": False,
                "requires_reboot": False,
                "files": [],
                "actions": ["fix_a10_d101_camera"],
            },
            {
                "id": "a10_sileo_fix",
                "version": "1.0.2",
                "title": "Sileo Permissions, Repos & TrollStore Lite Fix",
                "summary": "Fixes Sileo package install permissions, verifies password database rebuild, adds default repos, and fixes TrollStore Lite error 175.",
                "title_tr": "Sileo İzinleri, Repo ve TrollStore Lite Düzeltmesi",
                "summary_tr": "Sileo paket kurulum izinlerini düzeltir, parola veritabanını doğrular, eksik depoları ekler ve TrollStore Lite 175 hatasını giderir.",
                "technical_detail": "Sileo giveMeRoot (04755) + /usr/bin/ldid + pwd_mkdb/libiosexec re-sign & pwd.db verification",
                "requires_respring": False,
                "requires_reboot": False,
                "files": [
                    {
                        "src": "files/giveMeRoot",
                        "dst": "/Applications/Sileo.app/giveMeRoot",
                        "mode": "4755",
                        "sha256": sha256_file(a10_files["files/giveMeRoot"]),
                    }
                ],
                "actions": ["fix_sileo_perms"],
            },
            {
                "id": "a10_jetsam_fix",
                "version": "1.0.0",
                "title": "Boot Crash & Memory Stability Fix",
                "summary": "Adds missing memory limits to prevent kernel panics and boot load spikes.",
                "title_tr": "Açılış Çökmesi ve Bellek Kararlılığı Düzeltmesi",
                "summary_tr": "Eksik bellek limitlerini ekleyerek açılışta çekirdek çökmesini (kernel panic) ve donmaları önler.",
                "technical_detail": "com.apple.jetsamproperties.{D111,D101,D11,D10}.plist from J171",
                "requires_respring": False,
                "requires_reboot": True,
                "files": [],
                "actions": ["patch_a10_jetsam"],
            },
            {
                "id": "a10_sb_tweak",
                "version": ver,
                "title": "Home Screen, Dynamic Island & Gestures",
                "summary": "Updates iPhone X gestures, Dynamic Island, Lock Screen, and Control Center features.",
                "title_tr": "Ana Ekran, Dynamic Island ve Hareketler",
                "summary_tr": "iPhone X hareketleri, Dynamic Island, kilit ekranı ve Denetim Merkezi özelliklerini günceller.",
                "technical_detail": "/usr/lib/libyigitzra1n_sb.dylib",
                "requires_respring": True,
                "requires_reboot": False,
                "files": [
                    {
                        "src": "files/libyigitzra1n_sb.dylib",
                        "dst": "/usr/lib/libyigitzra1n_sb.dylib",
                        "mode": "0755",
                        "sha256": sha256_file(a10_files["files/libyigitzra1n_sb.dylib"]),
                    }
                ],
                "actions": ["respring"],
            },
            *(
                [
                    {
                        "id": "a10_carplay_fix",
                        "version": "1.0.0",
                        "title": "CarPlay Settings & Connection Fix",
                        "summary": "Adds CarPlay apps, Settings menu, and background services (requires 1 Tethered Boot).",
                        "title_tr": "CarPlay Ayarları ve Bağlantı Düzeltmesi",
                        "summary_tr": "Ayarlar > Genel > CarPlay menüsünü ve araç bağlantısı servislerini ekler (1 kez Tethered Boot gerekir).",
                        "technical_detail": "Retargeted SE 2 CarPlaySettings/CarKitSettings/CarPlay apps + LaunchDaemons",
                        "requires_respring": False,
                        "requires_reboot": True,
                        "files": a10_carplay_files,
                        "actions": [],
                    }
                ]
                if a10_carplay_files
                else []
            ),
            *(
                [
                    {
                        "id": "a10_ellekit_fix",
                        "version": "1.0.0",
                        "title": "Wi-Fi Safe Tweak Loader Fix",
                        "summary": "Prevents the tweak loader from breaking Wi-Fi drivers after restarts.",
                        "title_tr": "Wi-Fi Kopma Önleyici Tweak Düzeltmesi",
                        "summary_tr": "Tweak yükleyicisinin Wi-Fi sürücüsüne müdahale etmesini engelleyerek Wi-Fi'nin çalışır kalmasını sağlar.",
                        "technical_detail": "DriverKit-safe ElleKit pspawn.dylib",
                        "requires_respring": False,
                        "requires_reboot": True,
                        "files": [
                            {
                                "src": "files/ellekit/pspawn.dylib",
                                "dst": "/private/var/jb/usr/lib/ellekit/pspawn.dylib",
                                "mode": "0644",
                                "sha256": sha256_file(a10_files["files/ellekit/pspawn.dylib"]),
                            },
                            {
                                "src": "files/ellekit/pspawn.dylib",
                                "dst": "/usr/local/procursus/usr/lib/ellekit/pspawn.dylib",
                                "mode": "0644",
                                "sha256": sha256_file(a10_files["files/ellekit/pspawn.dylib"]),
                            },
                        ],
                        "actions": [],
                    }
                ]
                if "files/ellekit/pspawn.dylib" in a10_files
                else []
            ),
            {
                "id": "a10_gmr_launcher",
                "version": "1.1.6",
                "title": "App \"Loading Device Info\" Hang Fix",
                "summary": "Prioritizes the background helper service so yigitzra1n.app no longer stalls on startup.",
                "title_tr": "Uygulama \"Cihaz Bilgisi Yükleniyor\" Takılma Düzeltmesi",
                "summary_tr": "Arka plan yardımcı servisine öncelik vererek yigitzra1n uygulamasının donmasını önler.",
                "technical_detail": "/usr/local/libexec/ios16_sshd_launcher (gmr Interactive ProcessType)",
                "requires_respring": False,
                "requires_reboot": True,
                "files": [
                    {
                        "src": "files/ios16_sshd_launcher",
                        "dst": "/usr/local/libexec/ios16_sshd_launcher",
                        "mode": "0755",
                        "sha256": sha256_file(a10_files["files/ios16_sshd_launcher"]),
                    }
                ],
                "actions": ["ensure_gmr_plist"],
            },
            {
                "id": "a10_newterm_fix",
                "version": "1.0.0",
                "title": "NewTerm \"Session Ended\" Fix",
                "summary": "Fixes NewTerm closing immediately when opening a shell session.",
                "title_tr": "NewTerm \"Oturum Sonlandı\" Düzeltmesi",
                "summary_tr": "NewTerm terminal uygulamasının açılır açılmaz kapanması sorununu giderir.",
                "technical_detail": "/usr/local/share/yigitzra1n/ygr_login_shim (C locale, controlling tty, helper signing)",
                "requires_respring": False,
                "requires_reboot": False,
                "files": [
                    {
                        "src": "files/ygr_login_shim",
                        "dst": "/usr/local/share/yigitzra1n/ygr_login_shim",
                        "mode": "0755",
                        "sha256": sha256_file(a10_files["files/ygr_login_shim"]),
                    }
                ],
                "actions": ["fix_newterm_login"],
            },
            {
                "id": "a10_sudo_bridge",
                "version": "1.0.0",
                "title": "Terminal sudo Support",
                "summary": "Enables password-verified sudo commands inside NewTerm (requires 1 reboot).",
                "title_tr": "Terminalde sudo Komutu Desteği",
                "summary_tr": "NewTerm içinde root parolasıyla güvenli sudo kullanımını etkinleştirir (1 kez yeniden başlatma gerekir).",
                "technical_detail": "ygr_sudo_shim + GMR SHA-512 root verification bridge",
                "requires_respring": False,
                "requires_reboot": True,
                "files": [
                    {
                        "src": "files/ios16_sshd_launcher",
                        "dst": "/usr/local/libexec/ios16_sshd_launcher",
                        "mode": "0755",
                        "sha256": sha256_file(a10_files["files/ios16_sshd_launcher"]),
                    },
                    {
                        "src": "files/ygr_sudo_shim",
                        "dst": "/usr/local/share/yigitzra1n/ygr_sudo_shim",
                        "mode": "0755",
                        "sha256": sha256_file(a10_files["files/ygr_sudo_shim"]),
                    },
                ],
                "actions": ["install_sudo_bridge"],
            },
        ]
        a10_desktop_only = [
            {
                "id": "a10_volte_carrier_fix",
                "version": "1.0.0",
                "title": "VoLTE, Carrier Bundles & Full System Repair",
                "note": "Run yigitzra1n patch on Mac/Linux over USB (keeps all data) to restore intact Carrier Bundles and enable VoLTE.",
                "title_tr": "VoLTE, Operatör Paketleri ve Tam Sistem Onarımı",
                "note_tr": "Verileri silmeden temiz operatör paketlerini yükleyip VoLTE'yi açmak için bilgisayardan USB ile yigitzra1n patch çalıştır.",
            },
        ]
        a10_inner_manifest = {
            "schema": 1,
            "target": "a10_ios18",
            "yigitzra1n_version": ver,
            "built_at": inner_manifest["built_at"],
            "patches": a10_patches_list,
            "desktop_only": a10_desktop_only,
        }
        a10_ota_zip = out_dir / "yigitzra1n-ota-patches-d111.zip"
        with zipfile.ZipFile(a10_ota_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("manifest.json", json.dumps(a10_inner_manifest, indent=2) + "\n")
            for arc_name, src_p in a10_files.items():
                zf.write(src_p, arcname=arc_name)

        a10_zip_sha = sha256_file(a10_ota_zip)
        a10_public_manifest = {
            "schema": 1,
            "target": "a10_ios18",
            "yigitzra1n_version": ver,
            "built_at": inner_manifest["built_at"],
            "archive_sha256": a10_zip_sha,
            "app_zip_sha256": app_zip_sha,
            "patches": [
                {
                    "id": p["id"],
                    "version": p["version"],
                    "title": p["title"],
                    "summary": p["summary"],
                    "title_tr": p["title_tr"],
                    "summary_tr": p["summary_tr"],
                    "technical_detail": p["technical_detail"],
                    "requires_respring": p["requires_respring"],
                    "requires_reboot": p["requires_reboot"],
                }
                for p in a10_patches_list
            ],
            "desktop_only": a10_desktop_only,
        }
        a10_pub_manifest_path = out_dir / "yigitzra1n-ota-manifest-d111.json"
        a10_pub_manifest_path.write_text(json.dumps(a10_public_manifest, indent=2) + "\n", encoding="utf-8")

    print("")
    print(f"[+] Built OTA release artifacts in: {out_dir}")
    print(f"    - {app_zip.name} ({app_zip.stat().st_size // 1024} KB)")
    print(f"    - {ota_zip.name} ({ota_zip.stat().st_size // 1024} KB, sha256={zip_sha[:16]}...)")
    print(f"    - {pub_manifest_path.name} ({pub_manifest_path.stat().st_size} B)")
    print(f"    - {a10_ota_zip.name} ({a10_ota_zip.stat().st_size // 1024} KB, sha256={a10_zip_sha[:16]}...)")
    print(f"    - {a10_pub_manifest_path.name} ({a10_pub_manifest_path.stat().st_size} B)")


if __name__ == "__main__":
    main()

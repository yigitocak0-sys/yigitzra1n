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

    motion_ar_dylib = out_dir / "libygr_motion_ar.dylib"
    print("[+] Building A10 libygr_motion_ar.dylib (arm64-apple-ios16.0)...")
    subprocess.run(
        [
            str(clang),
            "-isysroot", str(sdk),
            "-target", "arm64-apple-ios16.0",
            "-O2", "-dynamiclib",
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
                "title": "SN2400 Charger Daemon",
                "summary": "Thermal-aware charging & low-wakeup battery daemon.",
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
                "title": "SSH, Boot & ElleKit Tweak Launcher",
                "summary": f"gmr v{pv['sshd_launcher']} helper trust, dpkg self-heal, automatic Sileo app/tweak 4KB CS_ADHOC + DER re-signing hook & ElleKit tweak injection on boot.",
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
                "title": "SpringBoard Tweak Library",
                "summary": "Updates /usr/lib/libyigitzra1n_sb.dylib for iPhone X Gestures, Dynamic Island, Lock Screen & Control Center tweaks.",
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
                "title": "Photos Wallpaper Fix Library",
                "summary": "Updates libn71m_photosposterfix.dylib to prevent black wallpaper previews.",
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
                "title": "Notes Crash Fix (Coherence)",
                "summary": "Installs libn71m_notesfix.dylib and patches MobileNotes (including App Container copy) to prevent iCloud Coherence crashes.",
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
                "title": "Stock ThermalMonitor Defaults",
                "summary": "Restores stock ThermalMonitor defaults.",
                "requires_respring": False,
                "requires_reboot": False,
                "files": [],
                "actions": ["restore_thermal_defaults"],
            },
            {
                "id": "sileo_dpkg_krw0",
                "version": pv["sileo_dpkg_krw0"],
                "title": "Sileo / dpkg Repair",
                "summary": "Fixes interrupted dpkg state and missing /var/jb/var/lib/dpkg dirs.",
                "requires_respring": False,
                "requires_reboot": False,
                "files": [],
                "actions": ["repair_dpkg"],
            },
            {
                "id": "bbvoice_fix",
                "version": pv["bbvoice_fix"],
                "title": "Cellular Voice, SMS & LTE Data Fix",
                "summary": "Installs libn71m_bbvoice.dylib into CommCenter (Mav13 D20/J128 hybrid), preserves stock com.apple.coretelephony signing ID and entitlements, and reports carrier bundle tree status without blindly deleting overrides.",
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
                "title": "Call Microphone Gain & VoiceProcessorV4 Fix",
                "summary": "Installs libn71m_vpfix.dylib into mediaserverd and generates d20-* VPV4/AU tuning plists so call microphone volume, 4-mic beamforming and echo cancellation work properly.",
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
                "title": "Siri & Keyboard Dictation Built-In Mic Fix",
                "summary": "Patches VirtualAudio.plugin so CS42L71 codec microphone power ('iend') activates for SpeechDetection (vspd), fixing built-in mic Siri and Dictation with zero idle battery drain.",
                "requires_respring": False,
                "requires_reboot": False,
                "files": [],
                "actions": ["patch_virtualaudio_vspd"],
            },
            {
                "id": "jetsam_stability",
                "version": pv["jetsam_stability"],
                "title": "2 GB RAM Jetsam Stability Tuning",
                "summary": "Raises tight per-process Jetsam limits for TrustedPeersHelper, lock screen poster extensions, accessoryupdaterd, CommCenter, mediaserverd and corespeechd.",
                "requires_respring": False,
                "requires_reboot": True,
                "files": [],
                "actions": ["patch_jetsam_stability"],
            },
            {
                "id": "newterm_login_fix",
                "version": "1.0.0",
                "title": "NewTerm Terminal Fix",
                "summary": "Fixes NewTerm 'session ended' on nosuid RootFS (ygr_login_shim with C locale for readline 8.2, controlling tty, root dir ownership check, and .app helper re-signing).",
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
                "title": "Password-Verified sudo Bridge",
                "summary": "Enables sudo in NewTerm on nosuid RootFS by verifying the root password inside the GMR root daemon (SHA-512 crypt + rate limiting + 5-min tty session cache).",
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
                "summary": "Stops Camera.app from rotating its full UI like an iPad when holding iPhone 6s in landscape (locks viewfinder to portrait while keeping icon and EXIF rotation).",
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
                "title": "Lock Screen 3D Wallpaper Fix",
                "summary": "Installs libn71m_posterfix.dylib into PosterBoard to preserve floating-layer alpha transparency (fixes black background in Lock Screen Switcher / Collections on sRGB 8-bit BGRA displays) and refreshes cached floating-layer snapshots.",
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
                    "title": "Wall Adapter & USB Charging Fix",
                    "summary": "Restores stock USB charger detection (removes disable-charger-detect/no-pmu and restores function-usb_500_100 + function-dock_parent) in Preboot DeviceTree so iPhone 6s charges at full speed from wall adapters, USB-C PD chargers, and powerbanks. Requires 1 DFU -> Boot cycle after applying.",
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
                "title": "PMU Kernel & 3.5mm Audio Fix",
                "note": "Requires Mac/Linux (run yigitzra1n patch), then power off, enter DFU mode, and Boot to apply.",
            },
            {
                "id": "health_support",
                "version": pv["health_support"],
                "title": "Health.app Support",
                "note": "Requires Mac/Linux (run yigitzra1n patch), then reboot via DFU + Boot if kernel/system patches were also updated.",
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

        zip_sha = sha256_file(ota_zip)
        public_manifest = {
            "schema": 1,
            "target": "a9_ios16",
            "yigitzra1n_version": ver,
            "built_at": inner_manifest["built_at"],
            "archive_sha256": zip_sha,
            "patches": [
                {
                    "id": p["id"],
                    "version": p["version"],
                    "title": p["title"],
                    "summary": p["summary"],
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
        a10_audio_actions = ["patch_a10_audiomxd", "patch_a10_virtualaudio_bt"]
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
                "title": "Tips App Fix (A2275)",
                "summary": "Installs libygr_tipsmodel.dylib into tipsd and Tips.app so Apple Tips loads properly on iOS 18.",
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
                "version": "1.1.0",
                "title": "Sensors & locationd CPU Fix",
                "summary": "Fixes AppleSPUHIDDriver SendCommand vtable slot (0xc0) to eliminate continuous 20-35% locationd CPU usage and overheating.",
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
                "version": "1.0.0",
                "title": "Compass & Measure (CoreMotion / ARKit) Fix",
                "summary": "Translates A10 15.8.8 device-motion HID packets for CoreMotion apps and maps Intel D101AP/D111AP to native D10AP/D11AP calibration in AppleCV3D so Compass and Measure work.",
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
                "version": "1.1.0",
                "title": "Bluetooth Audio, CarPlay HAL & Workgroup Fix",
                "summary": "Fixes Bluetooth headphone/speaker audio routing in VirtualAudio, installs missing CarPlayHalogen.driver to stop 80% audiomxd CPU/overheating loop, and updates libygr_audiofix.dylib.",
                "requires_respring": False,
                "requires_reboot": False,
                "files": a10_audio_files,
                "actions": a10_audio_actions,
            },
            *(
                [
                    {
                        "id": "a10_thermal_fix",
                        "version": "1.1.0",
                        "title": "A10 Native Thermal Control & Throttling Fix (D101/D111)",
                        "summary": "Fixes thermalmonitord class allocation (tm1999 instead of abstract CommonProduct so CPU, GPU, and backlight thermal mitigation actually run) alongside native A10 D101AP/D111AP thermal profiles.",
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
                "title": "iPhone 7 (D101) Camera & Switch Fix",
                "summary": "Syncs D101 CMCapture AVCaptureSession.plist with fresh-install rules (scheme=2, needsPhotoTNR=false, strips StereoFusionSupported and VideoStabilizationTypeOverride keys) and restarts Camera/cameracaptured.",
                "requires_respring": False,
                "requires_reboot": False,
                "files": [],
                "actions": ["fix_a10_d101_camera"],
            },
            {
                "id": "a10_sileo_fix",
                "version": "1.0.1",
                "title": "Sileo Permissions, Root Helper, ldid & Repos Fix",
                "summary": "Updates Sileo giveMeRoot (setuid/setgid + PATH), links /usr/bin/ldid for TrollStore Lite (fixes error 175), rebuilds /var/jb/etc/pwd.db, fixes sileolists ownership and adds Chariz & TigiSoftware repos.",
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
                "title": "iOS 18 Jetsam & Stability Fix (D111/D101)",
                "summary": "Installs missing com.apple.jetsamproperties.D111/D101.plist from J171 to prevent initproc Daemon jetsam kernel panics and tame boot memory/load spikes.",
                "requires_respring": False,
                "requires_reboot": True,
                "files": [],
                "actions": ["patch_a10_jetsam"],
            },
            {
                "id": "a10_sb_tweak",
                "version": ver,
                "title": "SpringBoard Tweak Library",
                "summary": "Updates /usr/lib/libyigitzra1n_sb.dylib for iPhone X Gestures, Dynamic Island, Lock Screen & Control Center tweaks.",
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
                        "title": "A10 CarPlay Settings & Daemons",
                        "summary": "Installs retargeted SE 2 iOS 18 CarPlaySettings, CarKitSettings, CarPlay apps and LaunchDaemons so Settings > General > CarPlay works on iPhone 7 / 7 Plus.",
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
                        "title": "ElleKit DriverKit Wi-Fi Fix",
                        "summary": "Patches ElleKit pspawn.dylib to skip DriverKit extensions so Wi-Fi (DriverKit-AppleBCMWLAN) stays working after userspace reboot.",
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
                "version": "1.1.5",
                "title": "GMR Root Helper Daemon",
                "summary": "Updates /usr/local/libexec/ios16_sshd_launcher (gmr daemon) to run at interactive CPU/I/O priority so yigitzra1n.app no longer stalls on 'Loading device info'.",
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
                "actions": [],
            },
            {
                "id": "a10_newterm_fix",
                "version": "1.0.0",
                "title": "NewTerm Terminal Fix",
                "summary": "Fixes NewTerm 'session ended' on nosuid RootFS (ygr_login_shim with C locale for readline 8.2, controlling tty, root dir ownership check, and .app helper re-signing).",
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
                "title": "Password-Verified sudo Bridge",
                "summary": "Enables sudo in NewTerm on nosuid RootFS by verifying the root password inside the GMR root daemon (requires one reboot to restart the launchd GMR service).",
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
        a10_inner_manifest = {
            "schema": 1,
            "target": "a10_ios18",
            "yigitzra1n_version": ver,
            "built_at": inner_manifest["built_at"],
            "patches": a10_patches_list,
            "desktop_only": [],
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
            "patches": [
                {
                    "id": p["id"],
                    "version": p["version"],
                    "title": p["title"],
                    "summary": p["summary"],
                    "requires_respring": p["requires_respring"],
                    "requires_reboot": p["requires_reboot"],
                }
                for p in a10_patches_list
            ],
            "desktop_only": [],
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

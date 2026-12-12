#!/usr/bin/env python3
"""Build GitHub Release OTA assets: yigitzra1n-app.zip, yigitzra1n-ota-patches.zip, and yigitzra1n-ota-manifest.json."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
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
            "codesign", "-f", "-s", "-",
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
    subprocess.run(["codesign", "-f", "-s", "-", str(photos_dylib)], check=True)
    os.chmod(photos_dylib, 0o755)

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
    subprocess.run(["codesign", "-f", "-s", "-", str(notes_dylib)], check=True)
    os.chmod(notes_dylib, 0o755)

    return {
        "sn2400_charger_daemon": charger_bin,
        "libn71m_photosposterfix.dylib": photos_dylib,
        "libn71m_notesfix.dylib": notes_dylib,
    }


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
        ver = vf.read_text(encoding="utf-8", errors="ignore").strip() if vf.is_file() else "3.0"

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
            "files/libn71m_notesfix.dylib": extras["libn71m_notesfix.dylib"],
        }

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
                "summary": "gmr v7 helper trust, dpkg self-heal & automatic ElleKit tweak injection on boot (activates installed tweaks immediately).",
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
                "actions": ["activate_ellekit"],
            },
            {
                "id": "sb_tweak",
                "version": ver,
                "title": "SpringBoard Tweak Library",
                "summary": "Updates /usr/lib/libyigitzra1n_sb.dylib for status bar & Dynamic Island tweaks.",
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
                "summary": "Restores stock ThermalMonitor defaults (toggleable in Features).",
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
        ]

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
            "yigitzra1n_version": ver,
            "built_at": int(time.time()),
            "patches": patches_list,
            "desktop_only": desktop_only,
        }

        print("=== [3/3] Packaging yigitzra1n-ota-patches.zip & yigitzra1n-ota-manifest.json ===")
        ota_zip = out_dir / "yigitzra1n-ota-patches.zip"
        with zipfile.ZipFile(ota_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("manifest.json", json.dumps(inner_manifest, indent=2) + "\n")
            for arc_name, src_p in ota_files.items():
                zf.write(src_p, arcname=arc_name)

        zip_sha = sha256_file(ota_zip)
        public_manifest = {
            "schema": 1,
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

    print("")
    print(f"[+] Built OTA release artifacts in: {out_dir}")
    print(f"    - {app_zip.name} ({app_zip.stat().st_size // 1024} KB)")
    print(f"    - {ota_zip.name} ({ota_zip.stat().st_size // 1024} KB, sha256={zip_sha[:16]}...)")
    print(f"    - {pub_manifest_path.name} ({pub_manifest_path.stat().st_size} B)")


if __name__ == "__main__":
    main()

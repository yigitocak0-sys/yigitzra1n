#!/usr/bin/env python3
"""Linux user-space Hybrid RootFS builder for yigitzra1n using apfs-tool, dmg, and ldid."""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import platform
import plistlib
import re
import shutil
import stat
import struct
import subprocess
import sys
import time
import zipfile
import zlib
from pathlib import Path

import pyimg4

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
import build_health_support

os.umask(0o022)


def find_host_tool(name: str, host_bin_dir: Path, root_dir: Path) -> str:
    cands = [
        host_bin_dir / name,
        root_dir / f"tools/host_bin/linux-{platform.machine()}" / name,
        root_dir / "tools/host_bin/linux-x86_64" / name,
    ]
    for c in cands:
        if c.is_file() and os.access(c, os.X_OK):
            return str(c)
    found = shutil.which(name)
    if found and os.access(found, os.X_OK):
        return found
    raise FileNotFoundError(f"Required Linux host tool not found: {name}")


def extract_zip_entry_progress(ipsw: Path, member: str, out_path: Path, label: str) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(ipsw, "r") as zf:
        info = zf.getinfo(member)
        total = info.file_size
        done = 0
        t0 = time.monotonic()
        last_print = 0.0
        chunk_sz = 8 * 1024 * 1024
        with zf.open(info, "r") as src, out_path.open("wb") as dst:
            while True:
                buf = src.read(chunk_sz)
                if not buf:
                    break
                dst.write(buf)
                done += len(buf)
                now = time.monotonic()
                if now - last_print >= 0.25 or done == total:
                    elapsed = max(now - t0, 1e-3)
                    pct = (done * 100.0 / total) if total else 100.0
                    mb_done = done / (1024 * 1024)
                    mb_tot = total / (1024 * 1024)
                    speed = mb_done / elapsed
                    sys.stdout.write(
                        f"\r  [*] Extracting {label}: {pct:5.1f}% ({mb_done:6.1f} / {mb_tot:6.1f} MB) @ {speed:5.1f} MB/s"
                    )
                    sys.stdout.flush()
                    last_print = now
    sys.stdout.write("\n")
    sys.stdout.flush()


class ApfsImage:
    def __init__(self, apfs_tool: str, path: Path) -> None:
        self.tool = apfs_tool
        self.path = path
        self._nodes_by_path: dict[str, dict] | None = None
        self._dir_paths: set[str] | None = None

    def run(self, *args: str, check: bool = True, capture: bool = False) -> subprocess.CompletedProcess:
        cmd = [self.tool, str(self.path), "-q", *args]
        try:
            return subprocess.run(cmd, check=check, capture_output=capture, text=True)
        except subprocess.CalledProcessError as e:
            if e.stdout:
                sys.stderr.write(e.stdout[-2000:] + "\n")
            if e.stderr:
                sys.stderr.write(e.stderr[-2000:] + "\n")
            raise

    def load_inventory(self, json_out: Path) -> dict[str, dict]:
        if self._nodes_by_path is not None:
            return self._nodes_by_path
        if json_out.exists():
            json_out.unlink()
        self.run("inventory", str(json_out), "--metadata-only", check=True)
        inv = json.loads(json_out.read_text(encoding="utf-8"))
        json_out.unlink(missing_ok=True)
        nodes: dict[str, dict] = {}
        dirs: set[str] = {""}
        for node in inv.get("nodes", []):
            nid = node["id"]
            is_link = "symlink" in node
            is_reg = "content" in node
            is_dir = not is_link and not is_reg
            info = {
                "id": nid,
                "is_dir": is_dir,
                "is_reg": is_reg,
                "is_link": is_link,
                "symlink": node.get("symlink", ""),
            }
            for p in node.get("paths", []):
                rel = p.lstrip("/")
                if not rel:
                    continue
                nodes[rel] = info
                if is_dir:
                    dirs.add(rel)
        del inv
        self._nodes_by_path = nodes
        self._dir_paths = dirs
        return nodes

    def extract_subset(self, inv_json: Path, rel_paths: list[str], dest_dir: Path) -> tuple[int, int]:
        nodes = self.load_inventory(inv_json)
        dest_dir.mkdir(parents=True, exist_ok=True)
        req_files = []
        seen_ids = set()
        link_count = 0

        for rel in sorted(set(rel_paths)):
            rel_n = rel.strip("/")
            if not rel_n:
                continue
            info = nodes.get(rel_n)
            if not info:
                continue
            out_p = dest_dir / rel_n
            if info["is_dir"]:
                out_p.mkdir(parents=True, exist_ok=True)
            elif info["is_link"]:
                out_p.parent.mkdir(parents=True, exist_ok=True)
                if out_p.exists() or out_p.is_symlink():
                    out_p.unlink()
                out_p.symlink_to(info["symlink"])
                link_count += 1
            elif info["is_reg"]:
                if out_p.exists() or out_p.is_symlink():
                    continue
                out_p.parent.mkdir(parents=True, exist_ok=True)
                key = (info["id"], rel_n)
                if key not in seen_ids:
                    seen_ids.add(key)
                    req_files.append({"id": info["id"], "path": rel_n})

        if req_files:
            # Chunk requests to keep request JSON comfortably below 16 MiB limit.
            batch_size = 4000
            for i in range(0, len(req_files), batch_size):
                batch = req_files[i : i + batch_size]
                req_file = inv_json.parent / f"{inv_json.stem}_req_{i}.json"
                req_file.write_text(json.dumps({"files": batch}), encoding="utf-8")
                try:
                    self.run("extractfiles", str(dest_dir), "--request", str(req_file), check=True, capture=True)
                finally:
                    req_file.unlink(missing_ok=True)
        return len(req_files), link_count


def sign_with_ldid(ldid_bin: str, target: Path, bundle_id: str, ent_path: Path | None) -> None:
    cmd = [ldid_bin, "-Cadhoc", f"-I{bundle_id}"]
    cmd.append(f"-S{ent_path}" if ent_path is not None else "-S")
    cmd.extend(["-Hsha256", str(target)])
    subprocess.run(cmd, check=True, capture_output=True)


def extract_entitlements_ldid(ldid_bin: str, target: Path) -> bytes:
    r = subprocess.run([ldid_bin, "-e", str(target)], capture_output=True)
    if r.returncode == 0 and b"<plist" in r.stdout:
        return r.stdout
    return b""


def merge_tree(
    src: Path,
    dst: Path,
    existing_files: set[str] | None = None,
    base_rel: str = "",
    overwrite: bool = True,
    symlink_paths: set[str] | None = None,
) -> None:
    if not src.exists() and not src.is_symlink():
        return
    if not overwrite and symlink_paths is not None and base_rel in symlink_paths:
        return
    if src.is_symlink():
        rel = base_rel
        if not overwrite and existing_files is not None and rel in existing_files:
            return
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists() or dst.is_symlink():
            if dst.is_dir() and not dst.is_symlink():
                shutil.rmtree(dst)
            else:
                dst.unlink()
        dst.symlink_to(os.readlink(src))
        return
    if src.is_file():
        rel = base_rel
        if not overwrite and existing_files is not None and rel in existing_files:
            return
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists() or dst.is_symlink():
            if dst.is_dir() and not dst.is_symlink():
                shutil.rmtree(dst)
            elif not overwrite:
                return
            else:
                dst.unlink()
        shutil.copy2(src, dst)
        return

    dst.mkdir(parents=True, exist_ok=True)
    for item in src.iterdir():
        sub_rel = f"{base_rel}/{item.name}" if base_rel else item.name
        merge_tree(
            item,
            dst / item.name,
            existing_files=existing_files,
            base_rel=sub_rel,
            overwrite=overwrite,
            symlink_paths=symlink_paths,
        )


def build_sileo_sources(procursus_root: Path) -> None:
    apt_sources_dir = procursus_root / "etc/apt/sources.list.d"
    apt_sources_dir.mkdir(parents=True, exist_ok=True)
    (apt_sources_dir / "sileo.sources").write_text(
        "Types: deb\nURIs: https://havoc.app/\nSuites: ./\nComponents:\n\n"
        "Types: deb\nURIs: https://repo.chariz.com/\nSuites: ./\nComponents:\n\n"
        "Types: deb\nURIs: https://ellekit.space/\nSuites: ./\nComponents:\nTrusted: yes\n\n"
        "Types: deb\nURIs: https://opa334.github.io/\nSuites: ./\nComponents:\nTrusted: yes\n\n"
        "Types: deb\nURIs: http://apt.thebigboss.org/repofiles/cydia/\nSuites: stable\nComponents: main\nTrusted: yes\n\n"
        "Types: deb\nURIs: https://www.tigisoftware.com/\nSuites: ./\nComponents:\nTrusted: yes\n",
        encoding="utf-8",
    )
    os.chmod(apt_sources_dir / "sileo.sources", 0o644)

    pref = procursus_root / "etc/apt/preferences.d/procursus"
    if pref.is_file():
        txt = pref.read_text(encoding="utf-8", errors="ignore").replace("Pin-Priority: 1001", "Pin-Priority: 500")
        pref.write_text(txt, encoding="utf-8")

    (procursus_root / ".yigitzra1n_repos_ready").write_bytes(b"")
    (procursus_root / ".yigitzra1n_repos_v2_ready").write_bytes(b"")
    for d in (
        "var/lib/apt/lists/partial",
        "var/lib/apt/sileolists/partial",
        "var/cache/apt/archives/partial",
        "var/tmp",
        "var/mobile/Library/Caches",
        "var/mobile/Library/Preferences",
    ):
        (procursus_root / d).mkdir(parents=True, exist_ok=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--build-dir", required=True)
    ap.add_argument("--hybrid-dir", required=True)
    ap.add_argument("--bin-dir", required=True)
    ap.add_argument("--host-bin-dir", required=True)
    ap.add_argument("--procursus-dir", required=True)
    ap.add_argument("--venv-py", required=True)
    ap.add_argument("--work-dir", required=True)
    ap.add_argument("--ipsw-1588", required=True)
    ap.add_argument("--ipsw-ipad5", required=True)
    ap.add_argument("--ipsw-ip8", required=True)
    ap.add_argument("--ipad-os", required=True)
    ap.add_argument("--ipad-sys", required=True)
    ap.add_argument("--ipad-app", required=True)
    ap.add_argument("--i15-os", required=True)
    ap.add_argument("--ip8-os", required=True)
    ap.add_argument("--ip8-sys", default="")
    ap.add_argument("--ip8-app", default="")
    ap.add_argument("--target-model", choices=["n71", "n66"], default="n71")
    ap.add_argument("--os-dmg-name", default="098-68805-067.dmg")
    args = ap.parse_args()

    is_n66 = args.target_model == "n66"
    model_a = "N66" if is_n66 else "N71"
    model_b = "N66m" if is_n66 else "N71m"
    model_a_low = "n66" if is_n66 else "n71"
    model_ap = "N66AP" if is_n66 else "N71AP"
    model_map = "N66mAP" if is_n66 else "N71mAP"
    device_label = "iPhone 6s Plus" if is_n66 else "iPhone 6s"
    ip8_label = "iPhone 8 Plus" if is_n66 else "iPhone 8"
    jetsam_donor_base = "D21" if is_n66 else "D20"
    os_dmg_name = args.os_dmg_name

    root_dir = Path(args.root)
    build_dir = Path(args.build_dir)
    hybrid_dir = Path(args.hybrid_dir)
    bin_dir = Path(args.bin_dir)
    host_bin_dir = Path(args.host_bin_dir)
    procursus_dir = Path(args.procursus_dir)
    work = Path(args.work_dir)
    dmgs_dir = work / "dmgs"
    dmgs_dir.mkdir(parents=True, exist_ok=True)

    apfs_tool = find_host_tool("apfs-tool", host_bin_dir, root_dir)
    dmg_tool = find_host_tool("dmg", host_bin_dir, root_dir)
    ldid_bin = find_host_tool("ldid", host_bin_dir, root_dir)
    zstd_bin = find_host_tool("zstd", host_bin_dir, root_dir)

    print("=== [3/7] Creating Writable Hybrid RootFS Raw Image (8.5 GB) & Merging iPad 5 Cryptexes ===")
    ipad5_os_dmg = dmgs_dir / "ipad5_os.dmg"
    extract_zip_entry_progress(Path(args.ipsw_ipad5), args.ipad_os, ipad5_os_dmg, f"iPad 5 RootFS ({args.ipad_os})")
    r16_raw = work / "hybrid_rootfs.raw"
    print("  [*] Extracting raw APFS disk from iPad 5 RootFS DMG...")
    subprocess.run([apfs_tool, str(ipad5_os_dmg), "-q", "raw", str(r16_raw)], check=True)
    ipad5_os_dmg.unlink(missing_ok=True)

    r16_img = ApfsImage(apfs_tool, r16_raw)
    print("  [*] Unsealing APFS volume & growing container to 9500m...")
    r16_img.run("unseal", check=True)
    r16_img.run("grow", "9500m", check=True)

    r16_inv_json = work / "r16_inv.json"
    r16_nodes = r16_img.load_inventory(r16_inv_json)
    r16_all_paths = set(r16_nodes.keys())
    r16_dirs = {p for p, info in r16_nodes.items() if info["is_dir"]}

    stage_r16 = work / "mnt_r16"
    stage_r16.mkdir(parents=True, exist_ok=True)

    # Extract Cryptexes directly into staging overlay
    ipad5_sys_dmg = dmgs_dir / "ipad5_sys.dmg"
    ipad5_app_dmg = dmgs_dir / "ipad5_app.dmg"
    extract_zip_entry_progress(Path(args.ipsw_ipad5), args.ipad_sys, ipad5_sys_dmg, f"iPad 5 Cryptex SystemOS ({args.ipad_sys})")
    extract_zip_entry_progress(Path(args.ipsw_ipad5), args.ipad_app, ipad5_app_dmg, f"iPad 5 Cryptex AppOS ({args.ipad_app})")

    print("  [*] Merging SystemOS + AppOS Cryptexes into Hybrid RootFS overlay...")
    sys_dst = stage_r16 / "System/Cryptexes/OS"
    app_dst = stage_r16 / "System/Cryptexes/App"
    sys_dst.mkdir(parents=True, exist_ok=True)
    app_dst.mkdir(parents=True, exist_ok=True)
    ApfsImage(apfs_tool, ipad5_sys_dmg).run("extractall", "/", str(sys_dst), check=True)
    ApfsImage(apfs_tool, ipad5_app_dmg).run("extractall", "/", str(app_dst), check=True)
    ipad5_sys_dmg.unlink(missing_ok=True)
    ipad5_app_dmg.unlink(missing_ok=True)

    print(f"  [*] Patching dyld_shared_cache_arm64.05 ({model_ap}/{model_map} -> J128AP Mav13 PCIe profile)...")
    dsc_dir = sys_dst / "System/Library/Caches/com.apple.dyld"
    dsc05 = dsc_dir / "dyld_shared_cache_arm64.05"
    dsc05_pat = work / "dyld_shared_cache_arm64.05.patched"
    dsc_cmd = [str(bin_dir / "dscpatch_n71"), str(dsc05), str(dsc05_pat)]
    if is_n66:
        dsc_cmd.append("--n66")
    subprocess.run(dsc_cmd, check=True)
    shutil.move(str(dsc05_pat), str(dsc05))
    os.chmod(dsc05, 0o755)
    if is_n66:
        for dsc_num, dsc_mode in (("09", "atc"), ("13", "mav13"), ("31", "pool31")):
            dsc_file = dsc_dir / f"dyld_shared_cache_arm64.{dsc_num}"
            if dsc_file.is_file():
                print(f"  [*] Patching dyld_shared_cache_arm64.{dsc_num} ({dsc_mode}, n66)...")
                dsc_pat = work / f"dyld_shared_cache_arm64.{dsc_num}.patched"
                subprocess.run([str(bin_dir / "dscpatch_n71"), str(dsc_file), str(dsc_pat), dsc_mode], check=True)
                shutil.move(str(dsc_pat), str(dsc_file))
                os.chmod(dsc_file, 0o755)
            else:
                print(f"  [!] DSC{dsc_num} not found at {dsc_file} — skipping {dsc_mode} patch")

    # Extract specific files needed from R16 (for patching, backups, jetsam merging, loctables)
    from fix_loctables_iphone import EXPLICIT_IP8_COPIES, MERGE_WITH_IPAD_FALLBACK

    r16_extract_list = [
        "Applications/Camera.app/Camera",
        "Applications/Preferences.app/Preferences",
        "usr/libexec/tipsd",
        "System/Library/CoreServices/SpringBoard.app/SpringBoard",
        "System/Library/PrivateFrameworks/PridePoster.framework/PlugIns/PridePosterExtension.appex/PridePosterExtension",
        "private/var/staged_system_apps/MobileNotes.app/MobileNotes",
        "Applications/MobileNotes.app/MobileNotes",
        "System/Library/PrivateFrameworks/CoreSpeech.framework/corespeechd",
        "System/Library/PrivateFrameworks/PhotosUIPrivate.framework/PlugIns/PhotosPosterProvider.appex/PhotosPosterProvider",
        "System/Library/Frameworks/CoreTelephony.framework/Support/CommCenter",
        "usr/sbin/mediaserverd",
        "Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin/VirtualAudio",
        "usr/libexec/backboardd",
        "usr/libexec/locationd",
        "usr/libexec/watchdogd",
        "System/Library/DataClassMigrators/CoreLocationMigrator.migrator/CoreLocationMigrator",
        "System/Library/xpc/launchd.plist",
        "System/Library/LaunchDaemons/com.apple.jetsamproperties.J71s.plist",
        "System/Library/LaunchDaemons/com.apple.jetsamproperties.J71t.plist",
        "System/Library/LaunchDaemons/com.apple.jetsamproperties.J72t.plist",
        f"System/Library/LaunchDaemons/com.apple.jetsamproperties.{model_a}.plist",
        f"System/Library/LaunchDaemons/com.apple.jetsamproperties.{model_b}.plist",
    ]
    r16_loctable_rels: list[str] = []
    for p in r16_all_paths:
        if p.endswith(".loctable") and (p.startswith("System/Library/") or p.startswith("Applications/")):
            r16_extract_list.append(p)
            r16_loctable_rels.append(p)
        elif p in MERGE_WITH_IPAD_FALLBACK:
            r16_extract_list.append(p)
    r16_img.extract_subset(r16_inv_json, r16_extract_list, stage_r16)

    # Snapshot unmodified iPad .loctable hashes so we can prune untouched ones before APFS commit
    r16_loctable_orig: dict[str, tuple[int, str]] = {}
    for rel_lt in r16_loctable_rels:
        lt_p = stage_r16 / rel_lt
        if lt_p.is_file() and not lt_p.is_symlink():
            raw_b = lt_p.read_bytes()
            r16_loctable_orig[rel_lt] = (len(raw_b), hashlib.sha256(raw_b).hexdigest())

    # Ensure existing R16 parent dirs for EXPLICIT_IP8_COPIES and target frameworks exist in stage_r16
    for rel in EXPLICIT_IP8_COPIES:
        par = Path(rel).parent.as_posix()
        if par in r16_dirs:
            (stage_r16 / par).mkdir(parents=True, exist_ok=True)
    for rel_dir in (
        "System/Library/PrivateFrameworks/WatchFacesWallpaperSupport.framework",
        "System/Library/Carrier Bundles/iPhone",
        "System/Library/CountryBundles/iPhone",
    ):
        if rel_dir in r16_dirs:
            (stage_r16 / rel_dir).mkdir(parents=True, exist_ok=True)

    print(f"=== [4/7] Copying {device_label} 15.8.8 Hardware Firmware, Thermal Profile, Camera ISP Profiles, Audio Tunings & AOP ===")
    i15_dmg = dmgs_dir / "i15_os.dmg"
    extract_zip_entry_progress(Path(args.ipsw_1588), args.i15_os, i15_dmg, f"{device_label} 15.8.8 RootFS ({args.i15_os})")
    i15_img = ApfsImage(apfs_tool, i15_dmg)
    i15_inv_json = work / "i15_inv.json"
    i15_nodes = i15_img.load_inventory(i15_inv_json)
    mnt_r15 = work / "mnt_r15"
    i15_want_prefixes = (
        "usr/share/firmware/",
        "usr/lib/bbmasks/",
        f"System/Library/Frameworks/MediaToolbox.framework/{model_a}",
        f"System/Library/Frameworks/MediaToolbox.framework/{model_b}",
        f"System/Library/PrivateFrameworks/ACTFramework.framework/{model_a}",
        f"System/Library/PrivateFrameworks/ACTFramework.framework/{model_b}",
        f"System/Library/PrivateFrameworks/CMCapture.framework/{model_a}",
        f"System/Library/PrivateFrameworks/CMCapture.framework/{model_b}",
        f"Library/Audio/Tunings/{model_a}",
    )
    i15_want_exact = {
        f"System/Library/ThermalMonitor/{model_ap}-Info.plist",
        f"System/Library/ThermalMonitor/{model_map}-Info.plist",
        f"System/Library/LaunchDaemons/com.apple.jetsamproperties.{model_a}.plist",
        f"System/Library/LaunchDaemons/com.apple.jetsamproperties.{model_b}.plist",
    }
    i15_subset = []
    for p in i15_nodes:
        if p in i15_want_exact or any(p.startswith(pref) for pref in i15_want_prefixes):
            i15_subset.append(p)
        elif p.startswith("System/Library/ProductDocuments/RegulatoryImages/") and model_a in Path(p).name:
            i15_subset.append(p)
    i15_img.extract_subset(i15_inv_json, i15_subset, mnt_r15)
    i15_dmg.unlink(missing_ok=True)

    r16_symlinks = {p for p, info in r16_nodes.items() if info.get("is_link")}
    # Apply 15.8.8 hardware profiles & firmwares onto stage_r16 (respecting --ignore-existing against r16_all_paths!)
    merge_tree(mnt_r15 / "usr/share/firmware", stage_r16 / "usr/share/firmware", existing_files=r16_all_paths, base_rel="usr/share/firmware", overwrite=False, symlink_paths=r16_symlinks)
    if is_n66:
        n66_mt_src = mnt_r15 / "usr/share/firmware/multitouch/N66.mtprops"
        if n66_mt_src.is_file():
            mt_dst_dir = stage_r16 / "usr/share/firmware/multitouch"
            mt_dst_dir.mkdir(parents=True, exist_ok=True)
            for mt_name in ("J71s.mtprops", "J71t.mtprops", "N66AP.mtprops", "N66mAP.mtprops"):
                dst_p = mt_dst_dir / mt_name
                shutil.copy2(n66_mt_src, dst_p)
                os.chmod(dst_p, 0o644)
    if (mnt_r15 / "usr/lib/bbmasks").is_dir():
        merge_tree(mnt_r15 / "usr/lib/bbmasks", stage_r16 / "usr/lib/bbmasks", existing_files=r16_all_paths, base_rel="usr/lib/bbmasks", overwrite=False, symlink_paths=r16_symlinks)
    for rel in (
        f"System/Library/ThermalMonitor/{model_ap}-Info.plist",
        f"System/Library/ThermalMonitor/{model_map}-Info.plist",
        f"System/Library/Frameworks/MediaToolbox.framework/{model_a}",
        f"System/Library/Frameworks/MediaToolbox.framework/{model_b}",
        f"System/Library/PrivateFrameworks/ACTFramework.framework/{model_a}",
        f"System/Library/PrivateFrameworks/ACTFramework.framework/{model_b}",
        f"System/Library/LaunchDaemons/com.apple.jetsamproperties.{model_a}.plist",
        f"System/Library/LaunchDaemons/com.apple.jetsamproperties.{model_b}.plist",
        "System/Library/ProductDocuments/RegulatoryImages",
        f"System/Library/PrivateFrameworks/CMCapture.framework/{model_a}",
        f"System/Library/PrivateFrameworks/CMCapture.framework/{model_b}",
        f"Library/Audio/Tunings/{model_a}",
    ):
        src_p = mnt_r15 / rel
        if src_p.exists():
            if rel == "System/Library/ProductDocuments/RegulatoryImages":
                merge_tree(src_p, stage_r16 / rel, existing_files=r16_all_paths, base_rel=rel, overwrite=False, symlink_paths=r16_symlinks)
            else:
                merge_tree(src_p, stage_r16 / rel, overwrite=True)

    for cam_model in (model_a, model_b):
        av_p = stage_r16 / f"System/Library/PrivateFrameworks/CMCapture.framework/{cam_model}/AVCaptureSession.plist"
        if av_p.is_file():
            subprocess.run([args.venv_py, str(root_dir / "scripts/patch_cmcapture_plist.py"), str(av_p)], check=True)
        cs_p = stage_r16 / f"System/Library/PrivateFrameworks/CMCapture.framework/{cam_model}/CameraSetup.plist"
        if cs_p.is_file():
            subprocess.run([args.venv_py, str(root_dir / "scripts/patch_cmcapture_plist.py"), str(cs_p)], check=True)

    tun_dir = stage_r16 / f"Library/Audio/Tunings/{model_a}"
    if tun_dir.is_dir():
        subprocess.run([args.venv_py, str(root_dir / "scripts/gen_vpv4_d20_tunings.py"), str(tun_dir), model_a_low], check=True)
        tun_b = stage_r16 / f"Library/Audio/Tunings/{model_b}"
        if not tun_b.exists() and not tun_b.is_symlink():
            os.symlink(model_a, tun_b)

    (stage_r16 / "usr/local/share/backups").mkdir(parents=True, exist_ok=True)
    for tm_board in (model_ap, model_map):
        tm_p = stage_r16 / f"System/Library/ThermalMonitor/{tm_board}-Info.plist"
        if tm_p.is_file():
            tm_bak = stage_r16 / f"usr/local/share/backups/{tm_board}-Info.plist.orig"
            shutil.copy2(tm_p, tm_bak)
            os.chmod(tm_p, 0o644)
            os.chmod(tm_bak, 0o644)

    (stage_r16 / "usr/local/share/yigitzra1n").mkdir(parents=True, exist_ok=True)
    cam_ready = stage_r16 / "usr/local/share/yigitzra1n/.cam_v1_ready"
    cam_ready.write_bytes(b"")
    os.chmod(cam_ready, 0o644)

    for d in ("usr/local/share/firmware", "usr/local/share/backups", "usr/local/libexec", "usr/local/bin"):
        (stage_r16 / d).mkdir(parents=True, exist_ok=True)

    aop_im = pyimg4.IM4P((hybrid_dir / "Firmware/AOP/aopfw-s8000aop.im4p").read_bytes())
    from pyimg4_compat import decompress_im4p_payload
    aop_data = decompress_im4p_payload(aop_im.payload)
    aop_out = stage_r16 / "usr/local/share/firmware/s8000aop.bin"
    aop_out.write_bytes(aop_data)
    os.chmod(aop_out, 0o644)
    print(f"[+] Extracted s8000aop.bin ({len(aop_data)} B)")

    print(f"=== [5/7] Integrating {ip8_label} (16.7.16) iPhone UI Layer, Carrier Bundles, Keyboard, Wallpapers & Ringtones ===")
    ip8_dmg = dmgs_dir / "ip8_os.dmg"
    extract_zip_entry_progress(Path(args.ipsw_ip8), args.ip8_os, ip8_dmg, f"{ip8_label} RootFS ({args.ip8_os})")
    ip8_img = ApfsImage(apfs_tool, ip8_dmg)
    ip8_inv_json = work / "ip8_inv.json"
    ip8_nodes = ip8_img.load_inventory(ip8_inv_json)
    mnt_ip8 = work / "mnt_ip8"

    ip8_prefixes = (
        *(f"Applications/{a}/" for a in ("MobilePhone.app", "FTMInternal-4.app", "Passbook.app", "Calculator.app", "Compass.app", "Health.app", "MobileNotes.app", "CarPlaySettings.app", "CarPlaySplashScreen.app", "CarPlayWallpaper.app")),
        *(f"private/var/staged_system_apps/{a}/" for a in ("MobilePhone.app", "FTMInternal-4.app", "Passbook.app", "Calculator.app", "Compass.app", "Health.app", "MobileNotes.app")),
        "System/Library/CoreServices/AegirProxyApp.app",
        "System/Library/CoreServices/CarPlay.app",
        "System/Library/CoreServices/CarPlayTemplateUIHost.app",
        "System/Library/PrivateFrameworks/NanoUniverse.framework/",
        "System/Library/PrivateFrameworks/ClockKitUI.framework/",
        "System/Library/PreinstalledAssetsV2/RequiredByOs/com_apple_MobileAsset_VoiceTriggerAssets",
        "System/Library/PreinstalledAssetsV2/RequiredByOs/com_apple_MobileAsset_VoiceTriggerHSAssets",
        "private/var/MobileAsset/PreinstalledAssetsV2/InstallWithOs/com_apple_MobileAsset_CarExperienceAssets",
        "System/Library/PreferenceBundles/CompassSettings.bundle",
        "System/Library/PreferenceBundles/MobilePhoneSettings.bundle",
        "System/Library/PreferenceBundles/HealthSettings.bundle",
        "System/Library/PreferenceBundles/CarKitSettings.bundle",
        "Library/Wallpaper/Collections/iOS_16~iphone.wallpaperCollection",
        "Library/Wallpaper/Collections/Clownfish~iphone.wallpaperCollection",
        "Library/Wallpaper/Collections/Stripe.wallpaperCollection/Wallpapers",
        "System/Library/PrivateFrameworks/WatchFacesWallpaperSupport.framework",
        "System/Library/Carrier Bundles/iPhone/",
        "System/Library/CountryBundles/iPhone/",
        *build_health_support.HEALTH_IP8_RESOURCE_PREFIXES,
    )
    ip8_exact = {
        "usr/sbin/fairplayd.H2",
        "System/Library/LaunchDaemons/com.apple.fairplayd.H2.plist",
        "System/Library/LaunchDaemons/com.apple.CarPlayApp.plist",
        "System/Library/LaunchDaemons/com.apple.carkitd.plist",
        "System/Library/CoreServices/SpringBoard.app/Assets.car",
        "System/Library/PrivateFrameworks/SpringBoardHome.framework/Assets.car",
        "System/Library/PrivateFrameworks/ControlCenterServices.framework/ModuleAllowedList.plist",
        "System/Library/PrivateFrameworks/ControlCenterUI.framework/DefaultModuleSettings~iphone.plist",
        "System/Library/PrivateFrameworks/TextInputUI.framework/Assets.car",
        "System/Library/PrivateFrameworks/TextInputUI.framework/KBLayouts_iPhone.dat",
        "System/Library/PrivateFrameworks/UIKitCore.framework/Artwork.bundle/Assets.car",
        "System/Library/PrivateFrameworks/UIKitCore.framework/BoundingPathData.bundle/Assets.car",
        "System/Library/ControlCenter/Bundles/ContinuousExposeModule.bundle/Assets.car",
        "System/Library/ControlCenter/Bundles/LowPowerModule.bundle/Assets.car",
        "System/Library/ControlCenter/Bundles/SilenceCallsCCWidget.bundle/Assets.car",
        "Library/Wallpaper/DefaultWallpapers~iphone.plist",
        "Library/Wallpaper/Collections/Collections~iphone.plist",
        "Library/Ringtones/Reflection.m4r",
        "System/Library/PrivateFrameworks/ToneLibrary.framework/Vibrations/Synchronized/Reflection.plist",
        "System/Library/PrivateFrameworks/ToneKit.framework/TKRingtones.plist",
        "System/Library/LaunchDaemons/com.apple.jetsamproperties.D20.plist",
        "System/Library/LaunchDaemons/com.apple.jetsamproperties.D21.plist",
        "System/Library/PrivateFrameworks/Preferences.framework/iconCache@3x.artwork",
        "System/Library/xpc/launchd.plist",
        *build_health_support.HEALTH_IP8_RESOURCE_EXACT,
        *EXPLICIT_IP8_COPIES,
        *MERGE_WITH_IPAD_FALLBACK,
    }
    ip8_subset = []
    for p in ip8_nodes:
        if p in ip8_exact or any(p.startswith(pref) for pref in ip8_prefixes):
            ip8_subset.append(p)
        elif p.startswith("System/Library/CoreServices/SpringBoard.app/DefaultIconState") and "iphone" in Path(p).name and p.endswith(".plist"):
            ip8_subset.append(p)
        elif p.startswith(("System/Library/ProceduralWallpaper/", "System/Library/PrivateFrameworks/", "System/Library/Frameworks/")):
            bname = Path(p).name
            if "~iphone" in p or "667h" in p or "568h" in p or "736h" in p or "~iphone" in bname or "667h" in bname or "568h" in bname or "736h" in bname:
                ip8_subset.append(p)
            elif is_n66 and p.startswith("System/Library/PrivateFrameworks/MobileIcons.framework/") and "@3x" in bname:
                ip8_subset.append(p)
            elif is_n66 and p.startswith("System/Library/PrivateFrameworks/Settings/GeneralSettingsUI.framework/") and "@3x.png" in bname:
                ip8_subset.append(p)
        elif is_n66 and p.startswith("Library/Wallpaper/Collections/") and "414w-736h@3x" in p:
            ip8_subset.append(p)
        elif p.endswith(".loctable") and p in r16_all_paths:
            ip8_subset.append(p)
    ip8_img.extract_subset(ip8_inv_json, ip8_subset, mnt_ip8)
    ip8_dmg.unlink(missing_ok=True)

    mnt_ip8_sys = work / "mnt_ip8_sys"
    if args.ip8_sys:
        ip8_sys_dmg = dmgs_dir / "ip8_sys.dmg"
        extract_zip_entry_progress(Path(args.ipsw_ip8), args.ip8_sys, ip8_sys_dmg, f"iPhone 8 Cryptex SystemOS ({args.ip8_sys})")
        ip8_sys_img = ApfsImage(apfs_tool, ip8_sys_dmg)
        dyld_dir_dst = mnt_ip8_sys / "System/Library/Caches/com.apple.dyld"
        dyld_dir_dst.mkdir(parents=True, exist_ok=True)
        ls_res = ip8_sys_img.run("ls", "/System/Library/Caches/com.apple.dyld", check=False, capture=True)
        extracted_dyld = 0
        for ln in ls_res.stdout.splitlines():
            parts = ln.split(None, 6)
            if len(parts) == 7 and parts[0].isdigit():
                name = parts[6].strip().split(" -> ", 1)[0].rstrip("/")
                if name.startswith("dyld_shared_cache_arm64") and not name.endswith(".symbols"):
                    ip8_sys_img.run("extract", f"/System/Library/Caches/com.apple.dyld/{name}", str(dyld_dir_dst / name), check=True)
                    extracted_dyld += 1
        if extracted_dyld == 0:
            ip8_sys_img.run("extractall", "/System/Library/Caches/com.apple.dyld", str(dyld_dir_dst), check=False)
        ip8_sys_dmg.unlink(missing_ok=True)

    mnt_ip8_app = work / "mnt_ip8_app"
    if args.ip8_app:
        ip8_app_dmg = dmgs_dir / "ip8_app.dmg"
        extract_zip_entry_progress(Path(args.ipsw_ip8), args.ip8_app, ip8_app_dmg, f"iPhone 8 Cryptex AppOS ({args.ip8_app})")
        ip8_app_img = ApfsImage(apfs_tool, ip8_app_dmg)
        for app_name in ("MobilePhone.app", "FTMInternal-4.app", "Passbook.app", "Calculator.app", "Compass.app", "Health.app", "MobileNotes.app"):
            if ip8_app_img.run("stat", f"/Applications/{app_name}", check=False, capture=True).returncode == 0:
                app_dst = mnt_ip8_app / "Applications" / app_name
                app_dst.mkdir(parents=True, exist_ok=True)
                ip8_app_img.run("extractall", f"/Applications/{app_name}", str(app_dst), check=True)
        ip8_app_dmg.unlink(missing_ok=True)

    for app in ("MobilePhone.app", "FTMInternal-4.app", "Passbook.app", "Calculator.app", "Compass.app", "Health.app", "MobileNotes.app", "CarPlaySettings.app", "CarPlaySplashScreen.app", "CarPlayWallpaper.app"):
        for app_dir in (mnt_ip8 / "Applications", mnt_ip8 / "private/var/staged_system_apps", mnt_ip8_app / "Applications"):
            cand = app_dir / app
            if cand.is_dir():
                merge_tree(cand, stage_r16 / "Applications" / app, overwrite=True)
                break
    if (stage_r16 / "Applications/MobileNotes.app").is_dir():
        shutil.rmtree(stage_r16 / "private/var/staged_system_apps/MobileNotes.app", ignore_errors=True)

    for rel, ovr in (
        ("System/Library/CoreServices/AegirProxyApp.app", True),
        ("System/Library/CoreServices/CarPlay.app", True),
        ("System/Library/CoreServices/CarPlayTemplateUIHost.app", True),
        ("System/Library/LaunchDaemons/com.apple.CarPlayApp.plist", True),
        ("System/Library/LaunchDaemons/com.apple.carkitd.plist", True),
        ("private/var/MobileAsset/PreinstalledAssetsV2/InstallWithOs/com_apple_MobileAsset_CarExperienceAssets", True),
        ("System/Library/PrivateFrameworks/NanoUniverse.framework", True),
        ("System/Library/PrivateFrameworks/ClockKitUI.framework", True),
        ("System/Library/PreinstalledAssetsV2/RequiredByOs/com_apple_MobileAsset_VoiceTriggerAssets", True),
        ("System/Library/PreinstalledAssetsV2/RequiredByOs/com_apple_MobileAsset_VoiceTriggerHSAssets", True),
        ("System/Library/CoreServices/SpringBoard.app/Assets.car", True),
        ("System/Library/PrivateFrameworks/SpringBoardHome.framework/Assets.car", True),
        ("System/Library/PrivateFrameworks/ControlCenterServices.framework/ModuleAllowedList.plist", True),
        ("System/Library/PrivateFrameworks/ControlCenterUI.framework/DefaultModuleSettings~iphone.plist", True),
        ("System/Library/PreferenceBundles/CompassSettings.bundle", True),
        ("System/Library/PreferenceBundles/MobilePhoneSettings.bundle", True),
        ("System/Library/PreferenceBundles/HealthSettings.bundle", True),
        ("System/Library/PreferenceBundles/CarKitSettings.bundle", True),
        ("System/Library/PrivateFrameworks/TextInputUI.framework/Assets.car", True),
        ("System/Library/PrivateFrameworks/TextInputUI.framework/KBLayouts_iPhone.dat", True),
        ("System/Library/PrivateFrameworks/UIKitCore.framework/Artwork.bundle/Assets.car", True),
        ("System/Library/PrivateFrameworks/UIKitCore.framework/BoundingPathData.bundle/Assets.car", True),
        ("System/Library/ControlCenter/Bundles/ContinuousExposeModule.bundle/Assets.car", True),
        ("System/Library/ControlCenter/Bundles/LowPowerModule.bundle/Assets.car", True),
        ("System/Library/ControlCenter/Bundles/SilenceCallsCCWidget.bundle/Assets.car", True),
        ("Library/Wallpaper/DefaultWallpapers~iphone.plist", True),
        ("Library/Wallpaper/Collections/Collections~iphone.plist", True),
        ("Library/Wallpaper/Collections/iOS_16~iphone.wallpaperCollection", True),
        ("Library/Wallpaper/Collections/Clownfish~iphone.wallpaperCollection", True),
        ("Library/Wallpaper/Collections/Stripe.wallpaperCollection/Wallpapers", True),
        ("Library/Ringtones/Reflection.m4r", True),
        ("System/Library/PrivateFrameworks/ToneLibrary.framework/Vibrations/Synchronized/Reflection.plist", True),
        ("System/Library/PrivateFrameworks/ToneKit.framework/TKRingtones.plist", True),
    ):
        src = mnt_ip8 / rel
        if src.exists() or src.is_symlink():
            merge_tree(src, stage_r16 / rel, overwrite=ovr)

    if is_n66:
        for rel_3x, ovr_3x in (
            ("System/Library/PrivateFrameworks/Preferences.framework/iconCache@3x.artwork", True),
            ("System/Library/PrivateFrameworks/MobileIcons.framework", True),
            ("System/Library/PrivateFrameworks/Settings/GeneralSettingsUI.framework", True),
            ("Library/Wallpaper/Collections", False),
        ):
            src_3x = mnt_ip8 / rel_3x
            if src_3x.exists():
                if rel_3x == "Library/Wallpaper/Collections":
                    merge_tree(src_3x, stage_r16 / rel_3x, existing_files=r16_all_paths, base_rel=rel_3x, overwrite=False, symlink_paths=r16_symlinks)
                else:
                    merge_tree(src_3x, stage_r16 / rel_3x, overwrite=ovr_3x)

    for pf in (mnt_ip8 / "System/Library/CoreServices/SpringBoard.app").glob("DefaultIconState*iphone*.plist"):
        shutil.copy2(pf, stage_r16 / "System/Library/CoreServices/SpringBoard.app" / pf.name)

    if (mnt_ip8 / "usr/sbin/fairplayd.H2").is_file() and (mnt_ip8 / "System/Library/LaunchDaemons/com.apple.fairplayd.H2.plist").is_file():
        print("  [*] Switching FairPlay daemon from iPad (fairplayd.A2) to iPhone 16.7.16 (fairplayd.H2)...")
        merge_tree(mnt_ip8 / "usr/sbin/fairplayd.H2", stage_r16 / "usr/sbin/fairplayd.H2", overwrite=True)
        merge_tree(mnt_ip8 / "System/Library/LaunchDaemons/com.apple.fairplayd.H2.plist", stage_r16 / "System/Library/LaunchDaemons/com.apple.fairplayd.H2.plist", overwrite=True)
        os.chmod(stage_r16 / "usr/sbin/fairplayd.H2", 0o555)
        os.chmod(stage_r16 / "System/Library/LaunchDaemons/com.apple.fairplayd.H2.plist", 0o644)

    if (mnt_ip8 / "System/Library/PrivateFrameworks/WatchFacesWallpaperSupport.framework").is_dir() and (mnt_ip8_sys / "System/Library/Caches/com.apple.dyld").is_dir():
        wf_dst = stage_r16 / "System/Library/PrivateFrameworks/WatchFacesWallpaperSupport.framework"
        merge_tree(mnt_ip8 / "System/Library/PrivateFrameworks/WatchFacesWallpaperSupport.framework", wf_dst, overwrite=True)
        shutil.rmtree(wf_dst / "_CodeSignature", ignore_errors=True)
        subprocess.run(
            [
                args.venv_py,
                str(root_dir / "scripts/build_watchfaces_support.py"),
                "--ip8-cache-dir", str(mnt_ip8_sys / "System/Library/Caches/com.apple.dyld"),
                "--r16-cache-dir", str(sys_dst / "System/Library/Caches/com.apple.dyld"),
                "--out", str(wf_dst / "WatchFacesWallpaperSupport"),
            ],
            check=True,
        )
        os.chmod(wf_dst / "WatchFacesWallpaperSupport", 0o755)

    for rel_sub in ("System/Library/ProceduralWallpaper", "System/Library/PrivateFrameworks", "System/Library/Frameworks"):
        src_d = mnt_ip8 / rel_sub
        if src_d.is_dir():
            merge_tree(
                src_d,
                stage_r16 / rel_sub,
                existing_files=r16_all_paths,
                base_rel=rel_sub,
                overwrite=False,
                symlink_paths=r16_symlinks,
            )

    print(f"  [*] Staging {ip8_label} Carrier Bundles and CountryBundles deterministically...")
    for cb_rel in ("System/Library/Carrier Bundles/iPhone", "System/Library/CountryBundles/iPhone"):
        src_cb = mnt_ip8 / cb_rel
        dst_cb = stage_r16 / cb_rel
        if src_cb.is_symlink() or not src_cb.is_dir():
            raise RuntimeError(f"Missing required donor directory: {src_cb}")
        if dst_cb.is_symlink():
            dst_cb.unlink()
        elif dst_cb.exists():
            shutil.rmtree(dst_cb)
        dst_cb.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src_cb, dst_cb, symlinks=True)
    subprocess.run(
        [
            args.venv_py,
            str(root_dir / "scripts/validate_carrier_bundles.py"),
            "--donor-root", str(mnt_ip8),
            "--target-root", str(stage_r16),
        ],
        check=True,
    )

    # Re-ensure WatchFacesWallpaperSupport._CodeSignature wasn't re-copied from iPhone 8 PrivateFrameworks merge above
    shutil.rmtree(stage_r16 / "System/Library/PrivateFrameworks/WatchFacesWallpaperSupport.framework/_CodeSignature", ignore_errors=True)

    if (mnt_ip8 / "System/Library/Health/FeedItemPlugins").is_dir() and (mnt_ip8_sys / "System/Library/Caches/com.apple.dyld").is_dir():
        print("  [*] Building standalone Health.app support (34 iPhone 16.7.16 dylibs + resources + healthappd)...")
        build_health_support.build_from_dirs(
            ip8_rootfs=mnt_ip8,
            ip8_cache_dir=mnt_ip8_sys / "System/Library/Caches/com.apple.dyld",
            ipad_cache_dir=sys_dst / "System/Library/Caches/com.apple.dyld",
            out_root=stage_r16,
            ipad_existing_paths=r16_all_paths,
        )

    print("  [*] Replacing iPad-only (~ipad) .loctable files & Cellular UI assets with iPhone 8 16.7.16 versions...")
    subprocess.run([args.venv_py, str(root_dir / "scripts/fix_loctables_iphone.py"), str(mnt_ip8), str(stage_r16)], check=True)

    # Prune untouched iPad .loctable files so APFS keeps their original inodes/compression untouched
    pruned_lt = 0
    for rel_lt, (orig_sz, orig_sha) in r16_loctable_orig.items():
        lt_p = stage_r16 / rel_lt
        if lt_p.is_file() and not lt_p.is_symlink():
            try:
                if lt_p.stat().st_size == orig_sz and hashlib.sha256(lt_p.read_bytes()).hexdigest() == orig_sha:
                    lt_p.unlink()
                    pruned_lt += 1
                    par = lt_p.parent
                    while par != stage_r16:
                        try:
                            par.rmdir()
                        except OSError:
                            break
                        par = par.parent
            except OSError:
                pass
    if pruned_lt:
        print(f"  [+] Pruned {pruned_lt} unmodified iPad .loctable file(s) from overlay (preserving stock APFS inodes).")

    print(f"  [*] Upgrading {model_a}/{model_b}/J71s/J71t PosterKit & daemon jetsam limits (preserving clean iOS 16.7.16 Carrier Bundle signatures)...")

    extra_jetsam_upgrades = {
        "Daemon": {
            "com.apple.contacts.donation-agent": {
                "ActiveHardMemoryLimit": 24,
                "ActiveSoftMemoryLimit": 24,
                "InactiveHardMemoryLimit": 16,
            },
            "com.apple.assetsd": {
                "InactiveHardMemoryLimit": 40,
            },
            "com.apple.biometrickitd.mesa": {
                "InactiveHardMemoryLimit": 12,
            },
            "com.apple.security.TrustedPeersHelper": {
                "ActiveSoftMemoryLimit": 32,
                "InactiveHardMemoryLimit": 24,
            },
        },
        "Extension": {
            "com.apple.PridePoster.PridePosterExtension": {
                "ActiveHardMemoryLimit": 80,
                "InactiveHardMemoryLimit": 48,
            },
            "com.apple.WatchFacesWallpaperSupport.ExtragalacticPoster": {
                "ActiveHardMemoryLimit": 80,
                "InactiveHardMemoryLimit": 48,
            },
        },
    }
    target_jetsam_models = []
    for _jm in (model_a, model_b, "J71s", "J71t"):
        if _jm not in target_jetsam_models:
            target_jetsam_models.append(_jm)

    d20_p = mnt_ip8 / f"System/Library/LaunchDaemons/com.apple.jetsamproperties.{jetsam_donor_base}.plist"
    if not d20_p.is_file():
        d20_p = mnt_ip8 / "System/Library/LaunchDaemons/com.apple.jetsamproperties.D20.plist"
    j72_p = stage_r16 / "System/Library/LaunchDaemons/com.apple.jetsamproperties.J72t.plist"
    if d20_p.is_file():
        base_j = plistlib.loads(d20_p.read_bytes())
        v4_base = base_j.setdefault("Version4", {})
        if j72_p.is_file():
            j72 = plistlib.loads(j72_p.read_bytes()).get("Version4", {})
            for sec in ("Daemon", "App", "XPCService", "Extension"):
                b_ovr = v4_base.setdefault(sec, {}).setdefault("Override", {})
                j_ovr = j72.get(sec, {}).get("Override", {})
                for k, v in j_ovr.items():
                    if k not in b_ovr:
                        b_ovr[k] = v
        for model in target_jetsam_models:
            jp = stage_r16 / f"System/Library/LaunchDaemons/com.apple.jetsamproperties.{model}.plist"
            merged = plistlib.loads(plistlib.dumps(base_j, fmt=plistlib.FMT_BINARY))
            v4_m = merged.setdefault("Version4", {})
            if jp.is_file():
                old15 = plistlib.loads(jp.read_bytes()).get("Version4", {})
                for sec in ("Daemon", "App", "XPCService", "Extension"):
                    m_ovr = v4_m.setdefault(sec, {}).setdefault("Override", {})
                    o_ovr = old15.get(sec, {}).get("Override", {})
                    for k, v in o_ovr.items():
                        if k not in m_ovr and isinstance(v, dict):
                            entry = dict(v)
                            pr = entry.get("JetsamPriority")
                            if isinstance(pr, int) and 1 <= pr <= 21:
                                entry["JetsamPriority"] = pr * 10
                            m_ovr[k] = entry
            for sec, entries in extra_jetsam_upgrades.items():
                m_ovr = v4_m.setdefault(sec, {}).setdefault("Override", {})
                for proc_id, limits in entries.items():
                    cur = m_ovr.get(proc_id)
                    if not isinstance(cur, dict):
                        cur = {}
                        m_ovr[proc_id] = cur
                    for lk, target in limits.items():
                        old = cur.get(lk)
                        if isinstance(old, int) and (old < 0 or old >= target):
                            continue
                        cur[lk] = target
            jp.write_bytes(plistlib.dumps(merged, fmt=plistlib.FMT_BINARY))
            os.chmod(jp, 0o644)
    print(f"[+] Upgraded {'/'.join(target_jetsam_models)} jetsam plists to iOS 16.7.16 {d20_p.stem.split('.')[-1]}+J72t base")
    subprocess.run(
        [
            args.venv_py,
            str(root_dir / "scripts/patch_jetsam_stability.py"),
            *[str(stage_r16 / f"System/Library/LaunchDaemons/com.apple.jetsamproperties.{m}.plist") for m in target_jetsam_models],
        ],
        check=True,
    )

    ip8_ld = mnt_ip8 / "System/Library/xpc/launchd.plist"
    ip8_exts = plistlib.loads(ip8_ld.read_bytes()).get("AppExtensions", {})
    extra_exts = {
        k: v for k, v in ip8_exts.items()
        if k in (
            "/System/Library/CoreServices/AegirProxyApp.app/PlugIns/AegirPoster.appex",
            "/System/Library/PrivateFrameworks/WatchFacesWallpaperSupport.framework/PlugIns/ExtragalacticPoster.appex",
        )
    }

    shutil.rmtree(mnt_r15, ignore_errors=True)
    shutil.rmtree(mnt_ip8, ignore_errors=True)
    shutil.rmtree(mnt_ip8_sys, ignore_errors=True)
    shutil.rmtree(mnt_ip8_app, ignore_errors=True)

    print("=== [6/7] Installing Daemons, Dylibs, Signed Procursus OpenSSH & Patching launchd.plist ===")
    for src_name, dst_rel in (
        ("sn2400_charger_daemon", "usr/local/libexec/sn2400_charger_daemon"),
        ("ios16_sshd_launcher", "usr/local/libexec/ios16_sshd_launcher"),
        ("sleepd_stub", "usr/libexec/sleepd_stub"),
        ("libn71m_avgestalt.dylib", "usr/lib/libn71m_avgestalt.dylib"),
        ("libn71m_tipsmodel.dylib", "usr/lib/libn71m_tipsmodel.dylib"),
        ("libn71m_pridefix.dylib", "usr/lib/libn71m_pridefix.dylib"),
        ("libn71m_sirifix.dylib", "usr/lib/libn71m_sirifix.dylib"),
        ("libn71m_notesfix.dylib", "usr/lib/libn71m_notesfix.dylib"),
        ("libn71m_photosposterfix.dylib", "usr/lib/libn71m_photosposterfix.dylib"),
        ("libn71m_posterfix.dylib", "usr/lib/libn71m_posterfix.dylib"),
        ("libn71m_bbvoice.dylib", "usr/lib/libn71m_bbvoice.dylib"),
        ("libn71m_vpfix.dylib", "usr/lib/libn71m_vpfix.dylib"),
    ):
        dp = stage_r16 / dst_rel
        dp.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(bin_dir / src_name, dp)
        os.chmod(dp, 0o755)

    if (bin_dir / "libyigitzra1n_sb.dylib").is_file():
        sb_d = stage_r16 / "usr/lib/libyigitzra1n_sb.dylib"
        sb_d.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(bin_dir / "libyigitzra1n_sb.dylib", sb_d)
        os.chmod(sb_d, 0o755)

    sb_out = stage_r16 / "usr/local/share/yigitzra1n/statusBarOverrides"
    subprocess.run([args.venv_py, str(root_dir / "scripts/build_statusbar_overrides.py"), "--carrier", "yigitzra1n", "--keep-real-bars", "--out", str(sb_out)], check=True)
    os.chmod(sb_out, 0o644)

    for id_path in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
        if Path(id_path).is_file():
            raw_mid = Path(id_path).read_text(encoding="utf-8", errors="ignore").strip()
            if raw_mid:
                cid = hashlib.pbkdf2_hmac("sha256", raw_mid.encode("utf-8"), b"yigitzra1n:one-way-anon-client:v1", 200_000).hex()[:16]
                cid_out = stage_r16 / "usr/local/share/yigitzra1n/client_id"
                cid_out.write_text(cid + "\n", encoding="utf-8")
                os.chmod(cid_out, 0o644)
                homes = []
                su = os.environ.get("SUDO_USER", "").strip()
                if su:
                    homes.append(Path(os.path.expanduser(f"~{su}")))
                homes.append(Path.home())
                for h in homes:
                    tf = h / ".config" / "yigitzra1n" / "forum_device_tokens.json"
                    if tf.is_file():
                        try:
                            tok = str(json.loads(tf.read_text(encoding="utf-8")).get(cid, "")).strip().lower()
                            if re.fullmatch(r"[0-9a-f]{64}", tok):
                                tok_out = stage_r16 / "usr/local/share/yigitzra1n/forum_tokens.json"
                                tok_out.write_text(json.dumps({cid: tok}, sort_keys=True), encoding="utf-8")
                                os.chmod(tok_out, 0o600)
                                break
                        except Exception:
                            pass
                break

    app_src = build_dir / "yigitzra1n.app"
    if (app_src / "yigitzra1n").is_file():
        app_dst = stage_r16 / "Applications/yigitzra1n.app"
        shutil.rmtree(app_dst, ignore_errors=True)
        app_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(app_src, app_dst, symlinks=True)
        os.chmod(app_dst, 0o755)
        for ex_f in ("yigitzra1n", "yigitzra1n-helper"):
            if (app_dst / ex_f).is_file():
                os.chmod(app_dst / ex_f, 0o755)
        print("[+] Installed yigitzra1n.app into /Applications/yigitzra1n.app")

    patch_targets = [
        ("Applications/Camera.app/Camera", "Camera.orig", "/usr/lib/libn71m_avgestalt.dylib", "com.apple.camera", False),
        ("Applications/Preferences.app/Preferences", "Preferences.orig", "/usr/lib/libn71m_avgestalt.dylib", "com.apple.Preferences", False),
        ("usr/libexec/tipsd", "tipsd.orig", "/usr/lib/libn71m_tipsmodel.dylib", "com.apple.tipsd", False),
        ("System/Library/PrivateFrameworks/PridePoster.framework/PlugIns/PridePosterExtension.appex/PridePosterExtension", "PridePosterExtension.orig", "/usr/lib/libn71m_pridefix.dylib", "com.apple.PridePoster.PridePosterExtension", False),
        ("System/Library/CoreServices/AegirProxyApp.app/PlugIns/AegirPoster.appex/AegirPoster", "AegirPoster.orig", "/usr/lib/libn71m_pridefix.dylib", "com.apple.NanoUniverse.AegirProxyApp.AegirPoster", False),
        ("System/Library/PrivateFrameworks/WatchFacesWallpaperSupport.framework/PlugIns/ExtragalacticPoster.appex/ExtragalacticPoster", "ExtragalacticPoster.orig", "/usr/lib/libn71m_pridefix.dylib", "com.apple.WatchFacesWallpaperSupport.ExtragalacticPoster", False),
        ("private/var/staged_system_apps/MobileNotes.app/MobileNotes", "MobileNotes.orig", "/usr/lib/libn71m_notesfix.dylib", "com.apple.mobilenotes", True),
        ("Applications/MobileNotes.app/MobileNotes", "MobileNotes.orig", "/usr/lib/libn71m_notesfix.dylib", "com.apple.mobilenotes", True),
        ("System/Library/PrivateFrameworks/CoreSpeech.framework/corespeechd", "corespeechd.orig", "/usr/lib/libn71m_sirifix.dylib", "com.apple.corespeechd", False),
        ("System/Library/PrivateFrameworks/PhotosUIPrivate.framework/PlugIns/PhotosPosterProvider.appex/PhotosPosterProvider", "PhotosPosterProvider.orig", "/usr/lib/libn71m_photosposterfix.dylib", "com.apple.PhotosUIPrivate.PhotosPosterProvider", True),
        ("Applications/PosterBoard.app/PosterBoard", "PosterBoard.orig", "/usr/lib/libn71m_posterfix.dylib", "com.apple.PosterBoard", True),
        ("System/Library/Frameworks/CoreTelephony.framework/Support/CommCenter", "CommCenter.orig", "/usr/lib/libn71m_bbvoice.dylib", "com.apple.coretelephony", True),
        ("usr/sbin/mediaserverd", "mediaserverd.orig", "/usr/lib/libn71m_vpfix.dylib", "com.apple.mediaserverd", True),
    ]
    if (stage_r16 / "usr/lib/libyigitzra1n_sb.dylib").is_file():
        patch_targets.append(("System/Library/CoreServices/SpringBoard.app/SpringBoard", "SpringBoard.orig", "/usr/lib/libyigitzra1n_sb.dylib", "com.apple.springboard", True))

    def _patch_one_target(item: tuple[str, str, str, str, bool]) -> None:
        target_rel, bkp, dylib, bid, weak = item
        req_ent = bid == "com.apple.coretelephony"
        tpath = stage_r16 / target_rel
        if not tpath.is_file():
            if req_ent:
                raise RuntimeError(f"Required binary missing from staged RootFS: {tpath}")
            return
        orig_bkp = stage_r16 / "usr/local/share/backups" / bkp
        shutil.copy2(tpath, orig_bkp)
        ent_bytes = extract_entitlements_ldid(ldid_bin, tpath)
        if req_ent and (not ent_bytes or b"<plist" not in ent_bytes):
            raise RuntimeError(f"Failed extracting required XML entitlements from {tpath}")
        pat_p = work / f"{bkp}.patched"
        inj_cmd = [args.venv_py, str(root_dir / "scripts/inject_dylib.py")]
        if weak:
            inj_cmd.append("--weak")
        inj_cmd.extend([str(tpath), dylib, str(pat_p)])
        subprocess.run(inj_cmd, check=True)
        ent_p = work / f"{bkp}.ent.plist"
        if ent_bytes:
            ent_p.write_bytes(ent_bytes)
        sign_with_ldid(ldid_bin, pat_p, bid, ent_p if ent_bytes else None)
        ent_p.unlink(missing_ok=True)
        ver_cmd = [
            args.venv_py,
            str(root_dir / "scripts/verify_macho_sig.py"),
            "--orig", str(orig_bkp),
            "--signed", str(pat_p),
            "--expect-id", bid,
            "--require-adhoc",
        ]
        if req_ent:
            ver_cmd.append("--require-ent")
        subprocess.run(ver_cmd, check=True)
        shutil.move(str(pat_p), str(tpath))
        os.chmod(tpath, 0o755)

    import concurrent.futures as _cf
    max_w = min(8, max(2, os.cpu_count() or 4))
    # Avoid duplicate backup name collision between staged_system_apps/MobileNotes and Applications/MobileNotes
    seen_bkps: set[str] = set()
    par_batch: list[tuple[str, str, str, str, bool]] = []
    seq_batch: list[tuple[str, str, str, str, bool]] = []
    for item in patch_targets:
        if item[1] in seen_bkps:
            seq_batch.append(item)
        else:
            seen_bkps.add(item[1])
            par_batch.append(item)
    with _cf.ThreadPoolExecutor(max_workers=max_w) as _ex:
        for _f in [_ex.submit(_patch_one_target, it) for it in par_batch]:
            _f.result()
    for item in seq_batch:
        _patch_one_target(item)

    patch_manifest_out = stage_r16 / "usr/local/share/yigitzra1n/patches.json"
    patch_manifest_out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [args.venv_py, str(root_dir / "scripts/patch_pmu.py"), "--root-dir", str(root_dir), "--write-initial-manifest", str(patch_manifest_out)],
        check=True,
    )
    os.chmod(patch_manifest_out, 0o644)

    bb_path = stage_r16 / "usr/libexec/backboardd"
    if bb_path.is_file():
        print("  [*] Patching backboardd (UI-sensor bs_map -> bs_compactMap)...")
        shutil.copy2(bb_path, stage_r16 / "usr/local/share/backups/backboardd.orig")
        ent_bytes = extract_entitlements_ldid(ldid_bin, bb_path)
        bb_pat = work / "backboardd.patched"
        subprocess.run([args.venv_py, str(root_dir / "scripts/patch_backboardd.py"), str(bb_path), str(bb_pat)], check=True)
        bb_ent = work / "backboardd.ent.plist"
        if ent_bytes:
            bb_ent.write_bytes(ent_bytes)
        sign_with_ldid(ldid_bin, bb_pat, "com.apple.backboardd", bb_ent if ent_bytes else None)
        bb_ent.unlink(missing_ok=True)
        shutil.move(str(bb_pat), str(bb_path))
        os.chmod(bb_path, 0o755)

    va_path = stage_r16 / "Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin/VirtualAudio"
    if va_path.is_file():
        print("  [*] Patching VirtualAudio.plugin (Siri & Dictation vspd built-in mic power fix)...")
        shutil.copy2(va_path, stage_r16 / "usr/local/share/backups/VirtualAudio.orig")
        va_ent_bytes = extract_entitlements_ldid(ldid_bin, va_path)
        va_pat = work / "VirtualAudio.patched"
        shutil.copy2(va_path, va_pat)
        va_cmd = [args.venv_py, str(root_dir / "scripts/patch_virtualaudio_vspd.py")]
        if is_n66:
            va_cmd.append("--n66-haptics")
        va_cmd.append(str(va_pat))
        subprocess.run(va_cmd, check=True)
        va_ent = work / "VirtualAudio.ent.plist"
        if va_ent_bytes:
            va_ent.write_bytes(va_ent_bytes)
        sign_with_ldid(ldid_bin, va_pat, "com.apple.audio.CoreAudio.VirtualAudio", va_ent if va_ent_bytes else None)
        va_ent.unlink(missing_ok=True)
        shutil.move(str(va_pat), str(va_path))
        os.chmod(va_path, 0o755)

    loc_path = stage_r16 / "usr/libexec/locationd"
    if loc_path.is_file():
        shutil.copy2(loc_path, stage_r16 / "usr/local/share/backups/locationd.orig")
        loc_pat = work / "locationd.patched"
        subprocess.run([args.venv_py, str(root_dir / "scripts/patch_locationd.py"), "--in", str(loc_path), "--out", str(loc_pat)], check=True)
        shutil.move(str(loc_pat), str(loc_path))
        os.chmod(loc_path, 0o755)

    wd_path = stage_r16 / "usr/libexec/watchdogd"
    if wd_path.is_file():
        shutil.copy2(wd_path, stage_r16 / "usr/local/share/backups/watchdogd.orig")
        wd_pat = work / "watchdogd.patched"
        subprocess.run([args.venv_py, str(root_dir / "scripts/patch_watchdogd.py"), "--in", str(wd_path), "--out", str(wd_pat)], check=True)
        shutil.move(str(wd_pat), str(wd_path))
        os.chmod(wd_path, 0o755)

    if is_n66:
        clm_path = stage_r16 / "System/Library/DataClassMigrators/CoreLocationMigrator.migrator/CoreLocationMigrator"
        if clm_path.is_file():
            print("  [*] Patching CoreLocationMigrator (CLCompassDatabaseSilo deadlock fix for n66)...")
            shutil.copy2(clm_path, stage_r16 / "usr/local/share/backups/CoreLocationMigrator.orig")
            clm_ent_bytes = extract_entitlements_ldid(ldid_bin, clm_path)
            clm_pat = work / "CoreLocationMigrator.patched"
            shutil.copy2(clm_path, clm_pat)
            subprocess.run([args.venv_py, str(root_dir / "scripts/patch_clmigrator_n66.py"), str(clm_pat)], check=True)
            clm_ent = work / "CoreLocationMigrator.ent.plist"
            if clm_ent_bytes:
                clm_ent.write_bytes(clm_ent_bytes)
            sign_with_ldid(ldid_bin, clm_pat, "com.apple.locationd.migrator", clm_ent if clm_ent_bytes else None)
            clm_ent.unlink(missing_ok=True)
            shutil.move(str(clm_pat), str(clm_path))
            os.chmod(clm_path, 0o755)

    bs_zst = procursus_dir / "bootstrap-iphoneos-arm64.tar.zst"
    has_procursus = False
    has_sileo = False
    if bs_zst.is_file():
        ssh_stage = work / "ssh_stage"
        ssh_stage.mkdir(parents=True, exist_ok=True)
        p1 = subprocess.Popen([zstd_bin, "-dc", str(bs_zst)], stdout=subprocess.PIPE)
        p2 = subprocess.Popen(["tar", "-C", str(ssh_stage), "-xf", "-"], stdin=p1.stdout)
        p1.stdout.close()
        p2.communicate()
        if p2.returncode != 0:
            raise RuntimeError("Failed extracting Procursus bootstrap")

        jb_stage = ssh_stage / "var/jb"
        if jb_stage.is_dir():
            has_procursus = True
            subprocess.run(
                [
                    args.venv_py,
                    str(root_dir / "scripts/stage_procursus_debs.py"),
                    "--stage-root", str(jb_stage),
                    "--deb-dir", str(procursus_dir / "debs"),
                    "--fallback-ent", str(root_dir / "entitlements/sshd_launcher.entitlements.plist"),
                ],
                check=True,
            )
            sileo_src = jb_stage / "Applications/Sileo.app"
            if sileo_src.is_dir():
                has_sileo = True
                sileo_dst = stage_r16 / "Applications/Sileo.app"
                shutil.rmtree(sileo_dst, ignore_errors=True)
                sileo_dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(sileo_src), str(sileo_dst))
                os.chmod(sileo_dst, 0o755)
                if (sileo_dst / "Sileo").is_file():
                    os.chmod(sileo_dst / "Sileo", 0o755)
                gmr = bin_dir / "yigitzra1n_givemeroot"
                if gmr.is_file():
                    shutil.copy2(gmr, sileo_dst / "giveMeRoot")
                    os.chmod(sileo_dst / "giveMeRoot", 0o4755)
                sileo_src.symlink_to("/Applications/Sileo.app")
                print("[+] Installed Sileo.app into /Applications/Sileo.app (giveMeRoot setuid) + /var/jb/Applications symlink")

            proc_dst = stage_r16 / "usr/local/procursus"
            shutil.rmtree(proc_dst, ignore_errors=True)
            proc_dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(jb_stage), str(proc_dst))
            dup_sshd_pl = proc_dst / "Library/LaunchDaemons/com.openssh.sshd.plist"
            if dup_sshd_pl.exists() or dup_sshd_pl.is_symlink():
                dup_sshd_pl.unlink()
            ssh_cfg_dir = proc_dst / "etc/ssh"
            ssh_cfg_dir.mkdir(parents=True, exist_ok=True)
            ssh_cfg_p = ssh_cfg_dir / "sshd_config_ios16"
            ssh_cfg_p.write_text(
                "Port 22\n"
                "ListenAddress 127.0.0.1\n"
                "ListenAddress ::1\n"
                "HostKey /var/jb/etc/ssh/ssh_host_rsa_key\n"
                "HostKey /var/jb/etc/ssh/ssh_host_ecdsa_key\n"
                "HostKey /var/jb/etc/ssh/ssh_host_ed25519_key\n"
                "PermitRootLogin yes\n"
                "PasswordAuthentication yes\n"
                "UsePAM no\n"
                "StrictModes no\n"
                "Subsystem sftp /var/jb/usr/libexec/sftp-server\n",
                encoding="utf-8",
            )
            os.chmod(ssh_cfg_p, 0o644)
            build_sileo_sources(proc_dst)
            lshim = bin_dir / "ygr_login_shim"
            if lshim.is_file():
                s_dir = stage_r16 / "usr/local/share/yigitzra1n"
                s_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(lshim, s_dir / "ygr_login_shim")
                os.chmod(s_dir / "ygr_login_shim", 0o755)
                login_p = proc_dst / "usr/bin/login"
                login_real = proc_dst / "usr/bin/login.real"
                if login_p.is_file() and not login_real.exists():
                    login_p.rename(login_real)
                    shutil.copy2(lshim, login_p)
                    os.chmod(login_p, 0o755)
                    os.chmod(login_real, 0o755)
            sshim = bin_dir / "ygr_sudo_shim"
            if sshim.is_file():
                s_dir = stage_r16 / "usr/local/share/yigitzra1n"
                s_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(sshim, s_dir / "ygr_sudo_shim")
                os.chmod(s_dir / "ygr_sudo_shim", 0o755)
                sudo_p = proc_dst / "usr/bin/sudo"
                sudo_real = proc_dst / "usr/bin/sudo.real"
                if sudo_p.is_file() and not sudo_real.exists():
                    sudo_p.rename(sudo_real)
                    shutil.copy2(sshim, sudo_p)
                    os.chmod(sudo_p, 0o755)
                    os.chmod(sudo_real, 0o755)

            (stage_r16 / "private/etc").mkdir(parents=True, exist_ok=True)
            prof_p = stage_r16 / "private/etc/profile"
            prof_p.write_text(
                'export PATH="/var/jb/usr/local/sbin:/var/jb/usr/local/bin:/var/jb/usr/sbin:/var/jb/usr/bin:/var/jb/sbin:/var/jb/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"\n',
                encoding="utf-8",
            )
            os.chmod(prof_p, 0o644)
            print("[+] Staged signed Procursus OpenSSH + Sileo + uikittools")

    ld_path = stage_r16 / "System/Library/xpc/launchd.plist"
    shutil.copy2(ld_path, stage_r16 / "usr/local/share/backups/launchd.plist.orig")
    ld_data = plistlib.loads(ld_path.read_bytes())
    if extra_exts:
        ld_data.setdefault("AppExtensions", {}).update(extra_exts)
        print(f"[+] Registered {len(extra_exts)} poster AppExtension(s) in launchd.plist")
    daemons = ld_data.setdefault("LaunchDaemons", {})
    for ck_rel in (
        "/System/Library/LaunchDaemons/com.apple.CarPlayApp.plist",
        "/System/Library/LaunchDaemons/com.apple.carkitd.plist",
    ):
        ck_file = stage_r16 / ck_rel.lstrip("/")
        if ck_file.is_file() and ck_rel not in daemons:
            try:
                ck_obj = plistlib.loads(ck_file.read_bytes())
                if isinstance(ck_obj, dict) and ck_obj.get("Label"):
                    daemons[ck_rel] = ck_obj
                    print(f"[+] Registered {ck_obj['Label']} in launchd.plist")
            except Exception:
                pass
    for stale_key in (
        "/System/Library/LaunchDaemons/com.apple.CommCenter-noncellular.plist",
        "/System/Library/LaunchDaemons/com.apple.dietapplecamerad.plist",
    ):
        daemons.pop(stale_key, None)
    for sec_name in ("LaunchDaemons", "LaunchAgents"):
        sec_map = ld_data.get(sec_name)
        if not isinstance(sec_map, dict):
            continue
        for k, entry in sec_map.items():
            if not isinstance(entry, dict):
                continue
            lbl = str(entry.get("Label") or "")
            if lbl == "com.apple.webinspectord" or k.endswith("/com.apple.webinspectord.plist"):
                entry["Disabled"] = True
                entry["ThrottleInterval"] = 300
                entry.pop("KeepAlive", None)
            elif lbl == "com.apple.proximitycontrold" or k.endswith("/com.apple.proximitycontrold.plist"):
                entry["Disabled"] = True
                entry.pop("KeepAlive", None)
    sshd_dict = {
        "Label": "com.openssh.sshd",
        "ProgramArguments": ["/usr/local/libexec/ios16_sshd_launcher"],
        "ProcessType": "Interactive",
        "LowPriorityIO": False,
        "LowPriorityBackgroundIO": False,
        "RunAtLoad": True,
        "KeepAlive": True,
        "EnablePressuredExit": False,
        "EnableTransactions": False,
        "StandardErrorPath": "/var/log/sshd.err",
        "UserName": "root",
    }
    daemons["/System/Library/LaunchDaemons/com.openssh.sshd.plist"] = sshd_dict
    daemons["/System/Library/LaunchDaemons/com.apple.sleepd.plist"] = {
        "Label": "com.apple.sleepd",
        "ProgramArguments": ["/usr/libexec/sleepd_stub"],
        "MachServices": {
            "com.apple.private.alloy.sleep.classd-idswake": True,
            "com.apple.sleepd.sleepserver": True,
        },
        "POSIXSpawnType": "Interactive",
        "RunAtLoad": True,
        "KeepAlive": {"Crashed": True},
        "EnablePressuredExit": False,
        "EnableTransactions": False,
        "UserName": "mobile",
    }
    daemons["/System/Library/LaunchDaemons/com.apple.sn2400charger.plist"] = {
        "Label": "com.apple.sn2400charger",
        "ProgramArguments": ["/usr/local/libexec/sn2400_charger_daemon", "--aop-clock-only", "--allow-deep-sleep"],
        "RunAtLoad": True,
        "KeepAlive": True,
        "UserName": "root",
    }
    wfl = daemons.get("/System/Library/LaunchDaemons/com.apple.wifiFirmwareLoader.plist")
    if isinstance(wfl, dict):
        wfl["RunAtLoad"] = True
    if "/System/Library/LaunchDaemons/com.apple.fairplayd.A2.plist" in daemons:
        fp_entry = dict(daemons.pop("/System/Library/LaunchDaemons/com.apple.fairplayd.A2.plist"))
        fp_entry["Label"] = "com.apple.fairplayd.H2"
        fp_entry["Program"] = "/usr/sbin/fairplayd.H2"
        fp_entry.pop("ProgramArguments", None)
        fp_entry["CFBundleIdentifier"] = "com.apple.fairplayd.H2"
        fp_entry["CFBundleName"] = "fairplayd.H2"
        daemons["/System/Library/LaunchDaemons/com.apple.fairplayd.H2.plist"] = fp_entry

    ld_path.write_bytes(plistlib.dumps(ld_data, fmt=plistlib.FMT_BINARY))
    os.chmod(ld_path, 0o644)
    ssh_plist = stage_r16 / "System/Library/LaunchDaemons/com.openssh.sshd.plist"
    ssh_plist.parent.mkdir(parents=True, exist_ok=True)
    ssh_plist.write_bytes(plistlib.dumps(sshd_dict, fmt=plistlib.FMT_BINARY))
    os.chmod(ssh_plist, 0o644)
    print("[+] Patched launchd.plist (native ios16_sshd_launcher :22, sleepd_stub, sn2400_charger_daemon, wifiFirmwareLoader)")

    print("=== [7/7] Committing Hybrid RootFS via apfs-tool & Converting to UDZO DMG ===")
    for rm_p in (
        "/System/Cryptexes/OS",
        "/System/Cryptexes/App",
        "/System/Library/PrivateFrameworks/WatchFacesWallpaperSupport.framework/_CodeSignature",
        "/usr/sbin/fairplayd.A2",
        "/System/Library/LaunchDaemons/com.apple.fairplayd.A2.plist",
        "/System/Library/LaunchDaemons/com.apple.CommCenter-noncellular.plist",
        "/System/Library/LaunchDaemons/com.apple.dietapplecamerad.plist",
        "/usr/local/procursus",
        "/Applications/Sileo.app",
        "/Applications/yigitzra1n.app",
    ):
        if rm_p.lstrip("/") in r16_all_paths:
            r16_img.run("rm", "-r", rm_p, check=False, capture=True)

    print("  [*] Normalizing staging file/directory permissions before APFS commit...")
    perm_fixed = 0
    for dp, dns, fns in os.walk(stage_r16, followlinks=False):
        dp_p = Path(dp)
        try:
            rel_d = dp_p.relative_to(stage_r16).as_posix()
            d_mode = os.lstat(dp_p).st_mode & 0o7777
            if rel_d == "usr/local/procursus/var/root":
                target_dm = 0o700
            else:
                target_dm = (d_mode & ~0o022) | 0o755
            if target_dm != d_mode:
                os.chmod(dp_p, target_dm)
                perm_fixed += 1
        except OSError:
            pass
        for fn in fns:
            fp = dp_p / fn
            try:
                st = os.lstat(fp)
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            rel_s = fp.relative_to(stage_r16).as_posix()
            if rel_s.endswith("master.passwd") or "/.ssh/" in f"/{rel_s}":
                continue
            cur_mode = st.st_mode & 0o7777
            new_mode = cur_mode & ~0o022
            if (new_mode & 0o004) == 0:
                is_exec = (new_mode & 0o111) != 0
                if not is_exec:
                    try:
                        with fp.open("rb") as hf:
                            hdr4 = hf.read(4)
                        if len(hdr4) >= 2 and hdr4[:2] == b"#!":
                            is_exec = True
                        elif len(hdr4) == 4 and struct.unpack("<I", hdr4)[0] in (
                            0xFEEDFACE, 0xCEFAEDFE, 0xFEEDFACF, 0xCFFAEDFE, 0xCAFEBABE, 0xBEBAFECA, 0x464C457F
                        ):
                            is_exec = True
                    except OSError:
                        pass
                new_mode = new_mode | (0o755 if is_exec else 0o644)
            if new_mode != cur_mode:
                os.chmod(fp, new_mode)
                perm_fixed += 1
    if perm_fixed:
        print(f"  [+] Normalized permissions on {perm_fixed} staged file(s)/dir(s).")

    print("  [*] Replacing Carrier Bundles / CountryBundles paths in APFS before commit...")
    expected_apfs_trees: dict[str, tuple[set[str], set[str], dict[str, str]]] = {}
    for cb_rel in ("System/Library/Carrier Bundles/iPhone", "System/Library/CountryBundles/iPhone"):
        cb_root = stage_r16 / cb_rel
        exp_dirs: set[str] = set()
        exp_regs: set[str] = set()
        exp_links: dict[str, str] = {}
        for c_dir, dnames, fnames in os.walk(cb_root, followlinks=False):
            c_p = Path(c_dir)
            kept_d: list[str] = []
            for d in dnames:
                dp = c_p / d
                rel = dp.relative_to(stage_r16).as_posix()
                if dp.is_symlink():
                    exp_links[rel] = os.readlink(dp)
                else:
                    exp_dirs.add(rel)
                    kept_d.append(d)
            dnames[:] = kept_d
            for fn in fnames:
                fp = c_p / fn
                rel = fp.relative_to(stage_r16).as_posix()
                if fp.is_symlink():
                    exp_links[rel] = os.readlink(fp)
                elif fp.is_file():
                    exp_regs.add(rel)
        expected_apfs_trees[cb_rel] = (exp_dirs, exp_regs, exp_links)
        if cb_rel in r16_all_paths:
            r16_img.run("rm", "-r", f"/{cb_rel}", check=True, capture=True)

    print("  [*] Writing merged overlay into APFS container (LZFSE compressed + sparse, UID/GID 0:0)...")
    r16_img.run("addall", "-c", "lzfse", "-s", "-O", "0:0", str(stage_r16), "/", check=True)
    r16_img._nodes_by_path = None
    r16_img._dir_paths = None
    post_nodes = r16_img.load_inventory(work / "post_commit_inv.json")
    for cb_rel, (exp_dirs, exp_regs, exp_links) in expected_apfs_trees.items():
        root_info = post_nodes.get(cb_rel)
        if not root_info or not root_info["is_dir"] or root_info["is_link"]:
            raise RuntimeError(f"Committed APFS missing real directory: /{cb_rel}")
        prefix = cb_rel + "/"
        got_dirs = {rp for rp, info in post_nodes.items() if rp.startswith(prefix) and info["is_dir"]}
        got_regs = {rp for rp, info in post_nodes.items() if rp.startswith(prefix) and info["is_reg"]}
        got_links = {rp: info["symlink"] for rp, info in post_nodes.items() if rp.startswith(prefix) and info["is_link"]}
        if got_dirs != exp_dirs:
            raise RuntimeError(
                f"Committed APFS directory mismatch in /{cb_rel}: "
                f"missing={len(exp_dirs - got_dirs)} extra={len(got_dirs - exp_dirs)}"
            )
        if got_regs != exp_regs:
            raise RuntimeError(
                f"Committed APFS regular-file mismatch in /{cb_rel}: "
                f"missing={len(exp_regs - got_regs)} extra={len(got_regs - exp_regs)}"
            )
        if got_links != exp_links:
            raise RuntimeError(
                f"Committed APFS symlink mismatch in /{cb_rel}: "
                f"missing={len(set(exp_links) - set(got_links))} extra={len(set(got_links) - set(exp_links))}"
            )
    shutil.rmtree(stage_r16, ignore_errors=True)

    # Create symlinks directly inside APFS
    def apfs_symlink(link_path: str, target: str) -> None:
        r16_img.run("rm", "-r", link_path, check=False, capture=True)
        r16_img.run("mkdir", "-p", os.path.dirname(link_path), check=False, capture=True)
        r16_img.run("ln", "-s", target, link_path, check=True)

    if "System/Library/Caches/com.apple.dyld" not in r16_all_paths:
        apfs_symlink("/System/Library/Caches/com.apple.dyld", "../../Cryptexes/OS/System/Library/Caches/com.apple.dyld")
    if f"Library/Audio/Tunings/{model_b}" not in r16_all_paths:
        apfs_symlink(f"/Library/Audio/Tunings/{model_b}", model_a)
    if "System/Library/Fonts/CoreAddition/AppleColorEmoji-160px.ttc" in r16_all_paths and "System/Library/Fonts/Core/AppleColorEmoji.ttc" not in r16_all_paths:
        apfs_symlink("/System/Library/Fonts/Core/AppleColorEmoji.ttc", "../CoreAddition/AppleColorEmoji-160px.ttc")

    if has_procursus:
        apfs_symlink("/bin/sh", "/var/jb/usr/bin/bash")
        apfs_symlink("/bin/bash", "/var/jb/usr/bin/bash")
        apfs_symlink("/usr/libexec/sftp-server", "/var/jb/usr/libexec/sftp-server")
        apfs_symlink("/private/etc/apt", "/var/jb/etc/apt")
        for tool in ("env", "apt", "apt-get", "apt-cache", "apt-key", "apt-mark", "dpkg", "dpkg-deb", "plutil", "uicache", "sbreload"):
            if f"usr/bin/{tool}" not in r16_all_paths:
                apfs_symlink(f"/usr/bin/{tool}", f"/var/jb/usr/bin/{tool}")
        r16_img.run("chown", "-R", "501:501", "/usr/local/procursus/var/lib/apt/sileolists", check=True)
        r16_img.run("chown", "-R", "501:501", "/usr/local/procursus/var/mobile", check=True)
        for p_dir in (
            "/usr/local/procursus/var/cache/apt/archives",
            "/usr/local/procursus/var/cache/apt/archives/partial",
            "/usr/local/procursus/var/tmp",
        ):
            r16_img.run("chmod", "1777", p_dir, check=True)
        r16_img.run("chmod", "600", "/usr/local/procursus/etc/master.passwd", check=True)
        r16_img.run("chmod", "700", "/usr/local/procursus/var/root", check=True)
        r16_img.run("chmod", "755", "/usr/local/procursus/var/empty", check=True)
        if has_sileo:
            r16_img.run("chmod", "4755", "/Applications/Sileo.app/giveMeRoot", check=True)

    print("  [*] Verifying APFS filesystem integrity...")
    r16_img.run("verify", check=True)

    out_dmg = hybrid_dir / os_dmg_name
    out_tmp = hybrid_dir / f"{os_dmg_name}.tmp"
    out_tmp.unlink(missing_ok=True)
    print(f"  [*] Compressing Hybrid RootFS to UDZO DMG (writing to {out_tmp})...")
    r16_img.run("dmg", str(out_tmp), "-c", "zlib", check=True)

    print("  [*] Verifying UDIF DMG checksums...")
    try:
        subprocess.run([dmg_tool, "verify", str(out_tmp)], check=True)
    except Exception:
        out_tmp.unlink(missing_ok=True)
        raise
    os.replace(out_tmp, out_dmg)
    r16_raw.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

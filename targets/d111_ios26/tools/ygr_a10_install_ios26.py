#!/usr/bin/env python3
"""yigitzra1n iOS 26.7.5 (23H250) A10 Intel installer (Stage 1 + Stage 2).

Follows the exact yigitzra1n A10 USB stream install sequence from
targets/d111_ios18/tools/ygr_a10_install.py:
- Stage 1 (--stage1-preboot-only): captures live iOS 15.8.8 apticket.der from
  Preboot, rebuilds real-IM4M boot bundle (kernelcachd, devicetred.img4,
  AOP.img4, EVA.img4), extracts preboot.tar, sets auto-boot=true, stamps
  .stage1_done, and reboots for Stage 2.
- Stage 2 (default): creates fresh YGRoot26 APFS volume, streams retargeted
  root.dmg and runs apfs_invert, streams retargeted SystemOS/AppOS cryptexes +
  ygr_overlay_<board>.tar + preboot.tar + cryptex.tar, verifies direct
  /Applications/*.app layout and strips duplicate AppPlaceholders, wires Intel
  ICE16->ICE17 / 00000060->00000065 OR Qualcomm Mav16->Mav17 / 0003B0E1->009540E1
  Baseband/FDR links, runs built-in APFS Data + User split, sets nvram
  p1-fakefs-rootdev, renames stock kernelcache -> kernelcache.ios15.bak, writes
  .install_done JSON, and reboots.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tarfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
IOS18_TOOLS = REPO_ROOT / "targets" / "d111_ios18" / "tools"
IOS26_TOOLS = REPO_ROOT / "targets" / "d111_ios26" / "tools"
for p in (str(IOS18_TOOLS), str(IOS26_TOOLS)):
    if p not in sys.path:
        sys.path.insert(0, p)

import ygr_a10_install as base_inst  # noqa: E402

VOLUME_NAME = "YGRoot26"
IOS18_VOLUME_NAME = "YGRoot18"
OP_APFS_DELETE = 13
UPGRADE_IN_PROGRESS_MARKER = "/mnt8/.ygr_upgrade_in_progress"
SUPPORTED_BOARDS = ("d111ap", "d101ap", "d11ap", "d10ap")

UPGRADE_18_TO_26_RC_SH = """#!/cores/binpack/bin/sh
export PATH="/cores/binpack/usr/bin:/cores/binpack/bin:/usr/bin:/bin:/sbin:/usr/sbin"
# One-shot cache migration hook for iOS 18.7.12 -> iOS 26.7.5 (Keep Data) upgrade.
# Cleans only stale iOS 18 system caches; never touches user photos, apps, messages, or settings.
/sbin/mount -uw / 2>/dev/null || true
rm -f /private/var/containers/Shared/SystemGroup/systemgroup.com.apple.mobilegestaltcache/Library/Caches/com.apple.MobileGestalt*.plist 2>/dev/null || true
rm -rf /private/var/containers/Shared/SystemGroup/systemgroup.com.apple.lsd.iconscache/Library/Caches/com.apple.IconsCache 2>/dev/null || true
rm -f /private/var/db/lsd/com.apple.lsdidentifiers.plist 2>/dev/null || true
rm -rf /private/var/staged_system_apps 2>/dev/null || true
if [ -d /usr/local/procursus ]; then
  if [ -d /var/jb ] && [ ! -L /var/jb ]; then
    rmdir /var/jb 2>/dev/null || true
  fi
  if [ -L /var/jb ] || [ ! -e /var/jb ]; then
    ln -sfn /usr/local/procursus /var/jb 2>/dev/null || true
  fi
fi
mkdir -p /usr/local/share/yigitzra1n 2>/dev/null || true
echo "upgraded_from=18.7.12" > /usr/local/share/yigitzra1n/upgraded_from_ios18.stamp 2>/dev/null || true
# Class C mobile caches may be locked during BFU on passcode-enabled devices.
# Only remove this one-shot hook once /private/var/mobile/Library/Caches is readable.
if [ -d /private/var/mobile/Library/Caches ] && ls /private/var/mobile/Library/Caches >/dev/null 2>&1; then
  rm -f /private/var/mobile/Library/Caches/com.apple.LaunchServices-*.csstore 2>/dev/null || true
  rm -rf /private/var/mobile/Library/Caches/com.apple.UIStatusBar 2>/dev/null || true
  rm -rf /private/var/mobile/Library/Caches/com.apple.IconsCache 2>/dev/null || true
  rm -f /private/var/mobile/Library/Caches/com.apple.SpringBoard.iconStateCache* 2>/dev/null || true
  rm -f /private/etc/rc.d/00_ygr_upgrade_18_to_26.sh 2>/dev/null || true
fi
exit 0
"""


def _dev_path(dev: str) -> str:
    if not dev:
        return ""
    return dev if dev.startswith("/dev/") else f"/dev/{dev}"


def _extract_overlay_direct_apps(overlay_tar: str) -> list[str]:
    apps: set[str] = set()
    if not overlay_tar or not os.path.isfile(overlay_tar):
        return []
    try:
        with tarfile.open(overlay_tar, "r") as tf:
            for m in tf.getmembers():
                norm = m.name.lstrip("./")
                if norm.startswith("Applications/"):
                    parts = norm.split("/")
                    if len(parts) >= 2 and parts[1].endswith(".app") and parts[1] != "yigitzra1n.app":
                        apps.add(parts[1])
    except Exception as exc:
        print(f"  [!] Warning: could not inspect overlay Applications/ list ({exc})", flush=True)
    return sorted(apps)


def _strip_duplicate_app_placeholders(cli, direct_apps: list[str]) -> int:
    apps = list(direct_apps)
    try:
        raw_manifest = cli.readfile("/mnt8/usr/local/share/yigitzra1n/direct_system_apps.json")
        if raw_manifest:
            parsed = json.loads(raw_manifest)
            if isinstance(parsed, list):
                apps = sorted(set(apps) | {str(a) for a in parsed if str(a).endswith(".app")})
            elif isinstance(parsed, dict) and isinstance(parsed.get("apps"), list):
                apps = sorted(set(apps) | {str(a) for a in parsed["apps"] if str(a).endswith(".app")})
    except Exception:
        pass
    if not apps:
        return 0
    existing = set(cli.listdir("/mnt8/System/Library/AppPlaceholders", check=False) or [])
    removed = 0
    for app_name in apps:
        if "/" in app_name or not app_name.endswith(".app"):
            continue
        if app_name in existing:
            cli.rm(f"/mnt8/System/Library/AppPlaceholders/{app_name}", check=False)
            removed += 1
    return removed


def install_stage1_preboot_ios26(build_dir: str, boot_dir: str, ecid: str, iproxy_bin: str, board: str = "d111ap") -> None:
    import a10_pipeline_ios26

    cli = base_inst.YgrStreamClient(iproxy_bin)
    cli.connect()
    try:
        print("[1/4] Discovering APFS Preboot volume (stock iOS 15.8.8)...", flush=True)
        _, _, vols = base_inst.discover_apfs_volumes(cli)
        existing_18 = vols.get(IOS18_VOLUME_NAME, [])
        if existing_18:
            raise RuntimeError(
                f"Existing yigitzra1n iOS 18 ({IOS18_VOLUME_NAME}) volume detected ({existing_18}). "
                "Use 'Upgrade to iOS 26.7.5 (Keep Data)' instead, or restore clean stock iOS 15.8.8 for a fresh Install."
            )
        existing_26 = vols.get(VOLUME_NAME, [])
        if existing_26:
            raise RuntimeError(
                f"Existing {VOLUME_NAME} volume(s) detected ({existing_26}). "
                "Restore clean stock iOS 15.8.8 before running a fresh Install, or use Boot."
            )
        preboot_vols = vols.get("Preboot", [])
        if len(preboot_vols) != 1:
            raise RuntimeError(f"Ambiguous Preboot layout: {preboot_vols}")
        preboot_dev = f"/dev/{preboot_vols[0]}"
        cli.exec(["/sbin/mount_apfs", preboot_dev, "/mnt6"])
        try:
            preboot_folder = cli.readfile("/mnt6/active").strip()
            if not preboot_folder or "/" in preboot_folder:
                raise RuntimeError(f"Unexpected /mnt6/active value: {preboot_folder!r}")

            print("[2/4] Capturing device's real 15.8.8 apticket.der (matching NVRAM boot-nonce)...", flush=True)
            ticket = b""
            for cand in (
                f"/mnt6/{preboot_folder}/System/Library/Caches/apticket.der",
                f"/mnt6/{preboot_folder}/usr/standalone/firmware/apticket.der",
            ):
                try:
                    data = cli.readfile_bytes(cand)
                    if len(data) > 1000 and b"IM4M" in data[:64]:
                        ticket = data
                        print(f"  [+] Captured live apticket.der ({len(data)} B) from {cand}", flush=True)
                        break
                except Exception:
                    pass
            if not ticket:
                raise RuntimeError(f"Could not read device apticket.der under /mnt6/{preboot_folder}")

            os.makedirs(boot_dir, exist_ok=True)
            with open(os.path.join(boot_dir, "im4m"), "wb") as f:
                f.write(ticket)
            a10_pipeline_ios26.ensure_a10_ios26_boot_bundle(
                boot_dir=Path(boot_dir),
                ecid=ecid,
                board=board,
                force_rebuild=True,
                preserve_im4m=True,
            )

            pb_tar = os.path.join(boot_dir, "preboot.tar")
            print(f"[3/4] Staging real-IM4M iOS 26.7.5 kernelcachd, DeviceTree & EVA into {preboot_dev}...", flush=True)
            tmp_pb = f"/mnt6/{preboot_folder}/.ygr_preboot.tar"
            cli.put(pb_tar, tmp_pb)
            print("  [tar] preboot:", cli.untar(tmp_pb, f"/mnt6/{preboot_folder}"), flush=True)
            cli.rm(tmp_pb, check=False)
        finally:
            cli.exec(["/sbin/umount", "/mnt6"], check=False)

        cli.exec(["/usr/sbin/nvram", "auto-boot=true"], check=False)
        with open(os.path.join(boot_dir, ".stage1_done"), "w", encoding="utf-8") as mf:
            mf.write(f"ecid={ecid}\nboard={board}\nts={int(time.time())}\n")
        print("[4/4] Stage 1 Preboot bootstrap complete! Rebooting for Stage 2...", flush=True)
        cli.reboot()
    finally:
        cli.close()


def install_a10_ios26(
    build_dir: str,
    boot_dir: str,
    overlay_tar: str,
    iproxy_bin: str,
    board: str = "d111ap",
    ecid: str = "",
) -> None:
    board = board.lower()
    if board not in SUPPORTED_BOARDS:
        raise ValueError(f"Unsupported iOS 26 board {board!r}; expected one of {list(SUPPORTED_BOARDS)}")
    is_qc = board in ("d11ap", "d10ap")
    resolved_ecid = (ecid or os.path.basename(os.path.normpath(boot_dir))).strip().upper()
    direct_apps_hint = _extract_overlay_direct_apps(overlay_tar)

    root_dmg = os.path.join(build_dir, "26images", "root.dmg")
    os_dmg = os.path.join(build_dir, "26images", "os.dmg")
    app_dmg = os.path.join(build_dir, "26images", "app.dmg")
    preboot_tar = os.path.join(boot_dir, "preboot.tar")
    cryptex_tar = os.path.join(boot_dir, "cryptex.tar")
    for rf in (overlay_tar, root_dmg, os_dmg, app_dmg, preboot_tar, cryptex_tar):
        if not os.path.isfile(rf):
            raise FileNotFoundError(f"Missing required iOS 26 install artifact: {rf}")

    cli = base_inst.YgrStreamClient(iproxy_bin)
    cli.connect()
    try:
        print("[1/7] Discovering APFS container layout...", flush=True)
        dev_prefix, c_dev, vols = base_inst.discover_apfs_volumes(cli)
        preboot_vols = vols.get("Preboot", [])
        hw_vols = vols.get("Hardware", [])
        data_vols = vols.get("Data", [])
        existing_yg = vols.get(VOLUME_NAME, [])
        if len(preboot_vols) != 1 or len(data_vols) != 1:
            raise RuntimeError(f"Ambiguous APFS layout: Preboot={preboot_vols}, Data={data_vols}")
        if len(hw_vols) != 1:
            raise RuntimeError(f"APFS Hardware volume missing or ambiguous ({hw_vols})")
        preboot_dev = f"/dev/{preboot_vols[0]}"
        hw_dev = f"/dev/{hw_vols[0]}"

        existing_18 = vols.get(IOS18_VOLUME_NAME, [])
        if existing_18:
            raise RuntimeError(
                f"Existing yigitzra1n iOS 18 ({IOS18_VOLUME_NAME}) volume detected ({existing_18}). "
                "Use 'Upgrade to iOS 26.7.5 (Keep Data)' instead, or restore clean stock iOS 15.8.8 for a fresh Install."
            )
        if existing_yg:
            user_vols_check = vols.get("User", [])
            if len(existing_yg) == 1 and not user_vols_check:
                print(
                    f"  [!] Incomplete {VOLUME_NAME} (/dev/{existing_yg[0]}) from an interrupted fresh install detected "
                    "(no User split volume yet); removing cleanly via OP_APFS_DELETE...",
                    flush=True,
                )
                _apfs_delete_volume(cli, existing_yg[0], VOLUME_NAME)
            else:
                raise RuntimeError(
                    f"Existing {VOLUME_NAME} volume(s) detected ({existing_yg}). Restore clean stock iOS 15.8.8 before retrying."
                )

        vol_re = re.compile(rf"^{re.escape(dev_prefix)}(\d+)$")
        before = sorted(d for d in cli.listdir("/dev") if vol_re.match(d))
        print(f"[2/7] Creating fresh {VOLUME_NAME} APFS volume on {c_dev}...", flush=True)
        rc_mk, out_mk = cli.exec(["/sbin/newfs_apfs", "-A", "-D", "-o", "role=r", "-v", VOLUME_NAME, c_dev], timeout=120.0, check=False)
        if rc_mk != 0:
            if rc_mk == 73 or "File exists" in out_mk:
                raise SystemExit(
                    f"[!] An existing APFS system/recovery volume already exists on {c_dev} (slices={before}). "
                    "Restore clean stock iOS 15.8.8 before running Install."
                )
            raise RuntimeError(f"newfs_apfs {VOLUME_NAME} failed ({rc_mk}): {out_mk}")
        time.sleep(2.0)
        after = sorted(d for d in cli.listdir("/dev") if vol_re.match(d))
        created = [d for d in after if d not in before]
        if len(created) != 1:
            raise RuntimeError(f"newfs_apfs created unexpected volume set: {created} (before={before}, after={after})")
        new_vol = created[0]
        vol_num = int(vol_re.match(new_vol).group(1))
        print(f"[+] Created {VOLUME_NAME} at /dev/{new_vol}", flush=True)

        print("[3/7] Streaming retargeted iOS 26.7.5 root.dmg & running apfs_invert...", flush=True)
        cli.exec(["/sbin/mount_apfs", f"/dev/{new_vol}", "/mnt8"])
        try:
            cli.put(root_dmg, "/mnt8/root.dmg")
        finally:
            try:
                cli.exec(["/sbin/umount", "/mnt8"], check=False)
            except Exception:
                pass
        rc_inv, out_inv = cli.exec(
            ["/System/Library/Filesystems/apfs.fs/apfs_invert", "-d", c_dev, "-s", str(vol_num), "-n", "root.dmg"],
            timeout=900.0,
            check=False,
        )
        if rc_inv != 0:
            print(f"  [!] apfs_invert returned rc={rc_inv}, retrying with -f for iOS 26 omap flags...", flush=True)
            rc_inv2, out_inv2 = cli.exec(
                ["/System/Library/Filesystems/apfs.fs/apfs_invert", "-f", "-d", c_dev, "-s", str(vol_num), "-n", "root.dmg"],
                timeout=900.0,
                check=False,
            )
            if rc_inv2 != 0:
                raise RuntimeError(f"apfs_invert failed (rc={rc_inv}/{rc_inv2}):\n{out_inv}\n{out_inv2}")

        print("[4/7] Streaming SystemOS & AppOS cryptexes + iOS 26 overlay + preboot...", flush=True)
        cli.exec(["/sbin/mount_apfs", preboot_dev, "/mnt6"])
        try:
            cli.exec(["/sbin/mount_apfs", f"/dev/{new_vol}", "/mnt8"])
            try:
                preboot_folder = cli.readfile("/mnt6/active").strip()
                if not preboot_folder or "/" in preboot_folder:
                    raise RuntimeError(f"Unexpected /mnt6/active value: {preboot_folder!r}")

                for p in ("/mnt6/cryptex1/current", "/mnt6/Cryptexes/OS", "/mnt6/Cryptexes/App"):
                    cli.mkdir(p)
                cli.put(os_dmg, "/mnt6/cryptex1/current/os.dmg")
                cli.put(app_dmg, "/mnt6/cryptex1/current/app.dmg")
                cli.put(overlay_tar, "/mnt8/ygr_overlay.tar")
                cli.put(preboot_tar, "/mnt8/preboot.tar")
                cli.put(cryptex_tar, "/mnt8/cryptex.tar")

                bb_label = "Qualcomm Mav16" if is_qc else "Intel ICE16"
                print(f"[5/7] Extracting overlay, preboot, cryptex & verifying {bb_label} Baseband/FDR...", flush=True)
                for d in (
                    "/mnt8/Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin",
                    "/mnt8/Library/Audio/Tunings/J317",
                    "/mnt8/Library/Audio/Tunings/J320",
                    "/mnt8/System/Library/Carrier Bundles/iPhone",
                    "/mnt8/private/var/staged_system_apps/KaleidoscopePosterApp.app",
                ):
                    cli.rm(d, check=False)

                print("  [tar] overlay:", cli.untar("/mnt8/ygr_overlay.tar", "/mnt8"), flush=True)
                print("  [tar] preboot:", cli.untar("/mnt8/preboot.tar", f"/mnt6/{preboot_folder}"), flush=True)
                print("  [tar] cryptex:", cli.untar("/mnt8/cryptex.tar", "/mnt6/cryptex1/current"), flush=True)
                for tmp in ("/mnt8/ygr_overlay.tar", "/mnt8/preboot.tar", "/mnt8/cryptex.tar"):
                    cli.rm(tmp, check=True)

                apps_dst = sorted(e for e in (cli.listdir("/mnt8/Applications", check=False) or []) if e.endswith(".app"))
                if not apps_dst:
                    raise RuntimeError("No direct /mnt8/Applications/*.app entries found after overlay extraction")
                ph_removed = _strip_duplicate_app_placeholders(cli, direct_apps_hint)
                print(
                    f"  [+] Verified /mnt8/Applications ({len(apps_dst)} .app bundles, 0:0); "
                    f"removed {ph_removed} duplicate AppPlaceholders",
                    flush=True,
                )

                fw_rel = "/usr/local/standalone/firmware"
                if cli.listdir(f"/mnt6/{preboot_folder}{fw_rel}/Baseband", check=False):
                    cli.mkdir("/mnt8/usr/local/standalone")
                    if not cli.listdir(f"/mnt8{fw_rel}", check=False):
                        cli.rm(f"/mnt8{fw_rel}", check=False)
                        cli.symlink(f"/private/preboot/{preboot_folder}{fw_rel}", f"/mnt8{fw_rel}", check=True)
                    print(f"  [+] Verified /mnt8{fw_rel} -> /private/preboot/{preboot_folder}{fw_rel}", flush=True)

                src_sub = "Mav16" if is_qc else "ICE16"
                dst_sub = "Mav17" if is_qc else "ICE17"
                bb_wired = 0
                for rel_bb in ("usr/local/standalone/firmware/Baseband", "usr/standalone/firmware/Baseband"):
                    bb_dir = f"/mnt6/{preboot_folder}/{rel_bb}"
                    bb_files = cli.listdir(f"{bb_dir}/{src_sub}", check=False)
                    if not bb_files:
                        continue
                    top_entries = set(cli.listdir(bb_dir, check=False) or [])
                    if dst_sub not in top_entries:
                        cli.symlink(src_sub, f"{bb_dir}/{dst_sub}", check=True)
                    for fn in bb_files:
                        if fn not in top_entries:
                            cli.symlink(f"{src_sub}/{fn}", f"{bb_dir}/{fn}", check=True)
                        bb_wired += 1
                    print(f"  [+] Verified & wired {len(bb_files)} {bb_label} links in {rel_bb}", flush=True)
                if bb_wired == 0:
                    raise RuntimeError(f"No {src_sub} baseband firmware found under /mnt6/{preboot_folder}")

                cli.exec(["/sbin/mount_apfs", hw_dev, "/mnt5"])
                try:
                    fd_dir = "/mnt5/FactoryData/System/Library/Caches/com.apple.factorydata"
                    fd_entries = cli.listdir(fd_dir, check=True)
                    fd_set = set(fd_entries)
                    linked = 0
                    src_chip = "0003B0E1" if is_qc else "00000060"
                    dst_chip = "009540E1" if is_qc else "00000065"
                    existing_dst = sum(
                        1 for fn in fd_entries
                        if fn.startswith((f"bbcl-{dst_chip}-", f"bbpc-{dst_chip}-", f"bbpv-{dst_chip}-"))
                    )
                    for fn in fd_entries:
                        for pref in (f"bbcl-{src_chip}-", f"bbpc-{src_chip}-", f"bbpv-{src_chip}-"):
                            if fn.startswith(pref):
                                dst_name = pref.replace(src_chip, dst_chip) + fn[len(pref):]
                                if dst_name not in fd_set:
                                    cli.symlink(fn, f"{fd_dir}/{dst_name}", check=True)
                                    fd_set.add(dst_name)
                                    linked += 1
                    if linked == 0 and existing_dst == 0:
                        raise RuntimeError(f"No {src_chip} or {dst_chip} baseband calibration files found in {fd_dir}")
                    print(f"  [+] Verified & wired {linked} FactoryData links ({src_chip}->{dst_chip}, existing={existing_dst})", flush=True)
                finally:
                    cli.exec(["/sbin/umount", "/mnt5"], check=False)
                # Marker directory so built-in ygr_apfs_split discovers YGRoot26 as target rootfs and writes state backup logs there
                cli.mkdir("/mnt8/yigitzra1n")
            finally:
                cli.exec(["/sbin/umount", "/mnt8"], check=False)
        finally:
            cli.exec(["/sbin/umount", "/mnt6"], check=False)

        print("[6/7] Running built-in APFS Data + User split (--no-reboot)...", flush=True)
        rc, split_out = cli.split_apfs()
        print(split_out[-1600:], flush=True)
        if rc != 0:
            raise RuntimeError(f"Built-in APFS split failed (rc={rc}); stock iOS 15 boot config was NOT modified!")

        print("[7/7] APFS split verified — committing iOS 26.7.5 boot config & rebooting...", flush=True)
        cli.exec(["/usr/sbin/nvram", f"p1-fakefs-rootdev={dev_prefix}{vol_num}"])
        cli.exec(["/usr/sbin/nvram", "auto-boot=true"])
        cli.exec(["/sbin/mount_apfs", preboot_dev, "/mnt6"])
        try:
            kc_base = f"/mnt6/{preboot_folder}/System/Library/Caches/com.apple.kernelcaches"
            cli.rename(f"{kc_base}/kernelcache", f"{kc_base}/kernelcache.ios15.bak")
        finally:
            cli.exec(["/sbin/umount", "/mnt6"], check=True)

        # Remove the in-progress marker ONLY after NVRAM rootdev & Preboot kernelcache commit succeed.
        cli.exec(["/sbin/mount_apfs", _dev_path(new_vol), "/mnt8"])
        try:
            cli.rm(UPGRADE_IN_PROGRESS_MARKER, check=False)
        finally:
            cli.exec(["/sbin/umount", "/mnt8"], check=True)
        s1_mark = os.path.join(boot_dir, ".stage1_done")
        if os.path.exists(s1_mark):
            os.remove(s1_mark)
        done_mark = os.path.join(boot_dir, ".install_done")
        done_payload = {
            "ecid": resolved_ecid,
            "board": board,
            "ios_version": "26.7.5",
            "volume": VOLUME_NAME,
            "ts": int(time.time()),
        }
        os.makedirs(boot_dir, exist_ok=True)
        done_tmp = done_mark + ".tmp"
        with open(done_tmp, "w", encoding="utf-8") as df:
            json.dump(done_payload, df)
            df.write("\n")
        os.replace(done_tmp, done_mark)
        print("[+] iOS 26.7.5 install complete! Rebooting into tethered boot...", flush=True)
        cli.reboot()
    finally:
        cli.close()


def _apfs_delete_volume(cli, slice_name: str, expected_label: str) -> None:
    if expected_label not in (IOS18_VOLUME_NAME, VOLUME_NAME):
        raise ValueError(f"Refusing to delete non-yigitzra1n volume {expected_label!r} ({slice_name})")
    dev_path = slice_name if slice_name.startswith("/dev/") else f"/dev/{slice_name}"
    rc, body = cli._rpc(OP_APFS_DELETE, dev_path.encode("utf-8"), timeout=120.0)
    if rc != 0:
        if rc == -78 or "unknown op" in body.lower():
            raise RuntimeError(
                "Stage 2 installer ramdisk does not support APFS volume deletion yet. "
                "Re-run './yigitzra1n.sh prepare --target d111_ios26 --force' to rebuild rd_stage2_17.dmg."
            )
        raise RuntimeError(f"Failed to delete {expected_label} ({dev_path}) (rc={rc}): {body}")
    print(f"  [+] {body.strip() or f'Deleted {expected_label} ({dev_path})'}", flush=True)
    bare = dev_path.split("/")[-1]
    for _ in range(20):
        devs = cli.listdir("/dev", check=False) or []
        if bare not in devs:
            return
        time.sleep(0.5)
    raise RuntimeError(f"Volume {dev_path} still present in /dev after APFSVolumeDelete")


def _install_rc_script(cli, rel_path: str, script_text: str) -> None:
    import io
    import tempfile

    rel_clean = rel_path.lstrip("./")
    data = script_text.encode("utf-8")
    with tempfile.TemporaryDirectory(prefix="ygr_rc_") as td:
        tar_p = os.path.join(td, "rc_hook.tar")
        with tarfile.open(tar_p, "w:") as tf:
            ti = tarfile.TarInfo(f"./{rel_clean}")
            ti.size = len(data)
            ti.mode = 0o755
            ti.uid = 0
            ti.gid = 0
            tf.addfile(ti, io.BytesIO(data))
        cli.put(tar_p, "/mnt8/.ygr_rc_hook.tar")
        cli.untar("/mnt8/.ygr_rc_hook.tar", "/mnt8")
        cli.rm("/mnt8/.ygr_rc_hook.tar", check=False)


def _write_remote_marker(cli, remote_path: str, text: str) -> None:
    import tempfile

    with tempfile.TemporaryDirectory(prefix="ygr_mk_") as td:
        local_p = os.path.join(td, "marker.txt")
        with open(local_p, "w", encoding="utf-8") as mf:
            mf.write(text)
        cli.put(local_p, remote_path)


def upgrade_a10_18_to_26(
    build_dir: str,
    boot_dir: str,
    overlay_tar: str,
    iproxy_bin: str,
    board: str = "d111ap",
    ecid: str = "",
    ios18_boot_dir: str = "",
) -> None:
    """In-place A10 upgrade from yigitzra1n iOS 18.7.12 (YGRoot18) to iOS 26.7.5 (YGRoot26)
    while preserving Data (/private/var) and User (/private/var/mobile) volumes."""
    import a10_pipeline_ios26

    board = board.lower()
    if board not in SUPPORTED_BOARDS:
        raise ValueError(f"Unsupported iOS 26 board {board!r}; expected one of {list(SUPPORTED_BOARDS)}")
    is_qc = board in ("d11ap", "d10ap")
    resolved_ecid = (ecid or os.path.basename(os.path.normpath(boot_dir))).strip().upper()
    if resolved_ecid.startswith("0X"):
        resolved_ecid = resolved_ecid[2:]
    resolved_ecid = resolved_ecid.lstrip("0")
    direct_apps_hint = _extract_overlay_direct_apps(overlay_tar)

    root_dmg = os.path.join(build_dir, "26images", "root.dmg")
    os_dmg = os.path.join(build_dir, "26images", "os.dmg")
    app_dmg = os.path.join(build_dir, "26images", "app.dmg")
    preboot_tar = os.path.join(boot_dir, "preboot.tar")
    cryptex_tar = os.path.join(boot_dir, "cryptex.tar")
    for rf in (overlay_tar, root_dmg, os_dmg, app_dmg, preboot_tar, cryptex_tar):
        if not os.path.isfile(rf):
            raise FileNotFoundError(f"Missing required iOS 26 upgrade artifact: {rf}")

    cli = base_inst.YgrStreamClient(iproxy_bin)
    cli.connect()
    try:
        print("[1/7] Discovering & validating existing yigitzra1n iOS 18 APFS layout (read-only)...", flush=True)
        dev_prefix, c_dev, vols = base_inst.discover_apfs_volumes(cli)
        preboot_vols = vols.get("Preboot", [])
        hw_vols = vols.get("Hardware", [])
        data_vols = vols.get("Data", [])
        user_vols = vols.get("User", [])
        xart_vols = vols.get("xART", [])
        yg18_vols = vols.get(IOS18_VOLUME_NAME, [])
        yg26_vols = vols.get(VOLUME_NAME, [])

        if len(preboot_vols) != 1 or len(data_vols) != 1:
            raise RuntimeError(f"Ambiguous APFS layout: Preboot={preboot_vols}, Data={data_vols}")
        if len(hw_vols) != 1:
            raise RuntimeError(f"APFS Hardware volume missing or ambiguous ({hw_vols})")
        if len(user_vols) != 1:
            raise RuntimeError(
                f"APFS User volume not found (User={user_vols}). "
                "Keep-Data upgrade requires an existing completed yigitzra1n iOS 18 install (YGRoot18 + Data + User). "
                "Use fresh Install from stock iOS 15.8.8 instead."
            )

        preboot_dev = _dev_path(preboot_vols[0])
        hw_dev = _dev_path(hw_vols[0])
        data_dev = _dev_path(data_vols[0])
        xart_dev = _dev_path(xart_vols[0]) if len(xart_vols) == 1 else ""

        delete_slice = ""
        delete_label = ""
        if len(yg18_vols) == 1 and not yg26_vols:
            delete_slice = yg18_vols[0]
            delete_label = IOS18_VOLUME_NAME
        elif not yg18_vols and len(yg26_vols) == 1:
            # Allow resuming ONLY on positive proof that an earlier upgrade crashed mid-way
            # (marker present, missing /Applications, or NVRAM explicitly points elsewhere).
            # Fail-closed when NVRAM cannot be read so a completed YGRoot26 is never wiped.
            cand26 = yg26_vols[0]
            resumable = False
            rc_nv, out_nv = cli.exec(["/usr/sbin/nvram", "p1-fakefs-rootdev"], check=False, timeout=15.0)
            nv_val = (out_nv or "").strip()
            if rc_nv == 0 and nv_val:
                if not re.search(rf"(?<![A-Za-z0-9]){re.escape(cand26)}(?![A-Za-z0-9])", nv_val):
                    resumable = True
            if not resumable:
                rc_m26, _ = cli.exec(["/sbin/mount_apfs", "-o", "ro", _dev_path(cand26), "/mnt8"], check=False, timeout=30.0)
                if rc_m26 == 0:
                    try:
                        top_entries = set(cli.listdir("/mnt8", check=False) or [])
                        app_entries = [e for e in (cli.listdir("/mnt8/Applications", check=False) or []) if e.endswith(".app")]
                        if ".ygr_upgrade_in_progress" in top_entries or not app_entries:
                            resumable = True
                    finally:
                        cli.exec(["/sbin/umount", "/mnt8"], check=False)
            if not resumable:
                raise RuntimeError(
                    f"Device already has a completed {VOLUME_NAME} (iOS 26.7.5) volume (/dev/{cand26}). "
                    "Your upgrade is already installed — click Boot to start iOS 26.7.5!"
                )
            print(f"  [!] Resuming interrupted upgrade: incomplete {VOLUME_NAME} (/dev/{cand26}) detected.", flush=True)
            delete_slice = cand26
            delete_label = VOLUME_NAME
        elif yg18_vols and yg26_vols:
            raise RuntimeError(
                f"Both {IOS18_VOLUME_NAME} ({yg18_vols}) and {VOLUME_NAME} ({yg26_vols}) exist; refusing to guess."
            )
        else:
            # Handle interrupted upgrade where YGRoot18 was already deleted before newfs_apfs created YGRoot26.
            # User + Data volumes exist; verify Preboot has kernelcache.ios15.bak proving an existing yigitzra1n install.
            has_ios15_bak = False
            rc_pchk, _ = cli.exec(["/sbin/mount_apfs", "-o", "ro", preboot_dev, "/mnt6"], check=False, timeout=30.0)
            if rc_pchk == 0:
                try:
                    pb_act = (cli.readfile("/mnt6/active") or "").strip()
                    if pb_act and "/" not in pb_act:
                        kc_list = set(cli.listdir(f"/mnt6/{pb_act}/System/Library/Caches/com.apple.kernelcaches", check=False) or [])
                        if "kernelcache.ios15.bak" in kc_list:
                            has_ios15_bak = True
                except Exception:
                    pass
                finally:
                    cli.exec(["/sbin/umount", "/mnt6"], check=False)
            if not has_ios15_bak:
                raise RuntimeError(
                    f"No {IOS18_VOLUME_NAME} volume found on this device. "
                    "Keep-Data upgrade requires an existing yigitzra1n iOS 18 installation. "
                    "Use fresh Install from stock iOS 15.8.8 instead."
                )
            print(
                f"  [!] Resuming interrupted upgrade: {IOS18_VOLUME_NAME} was already deleted "
                "(Data + User + kernelcache.ios15.bak intact); creating fresh YGRoot26...",
                flush=True,
            )
            delete_slice = ""
            delete_label = "(already deleted)"

        bb_label = "Qualcomm Mav16" if is_qc else "Intel ICE16"
        src_sub = "Mav16" if is_qc else "ICE16"
        dst_sub = "Mav17" if is_qc else "ICE17"
        src_chip = "0003B0E1" if is_qc else "00000060"
        dst_chip = "009540E1" if is_qc else "00000065"

        print("[2/7] Pre-flight check: verifying Preboot, live apticket.der, Baseband & FactoryData before modifying disk...", flush=True)
        cli.exec(["/sbin/mount_apfs", preboot_dev, "/mnt6"])
        try:
            preboot_folder = cli.readfile("/mnt6/active").strip()
            if not preboot_folder or "/" in preboot_folder:
                raise RuntimeError(f"Unexpected /mnt6/active value: {preboot_folder!r}")

            ticket = b""
            for cand in (
                f"/mnt6/{preboot_folder}/System/Library/Caches/apticket.der",
                f"/mnt6/{preboot_folder}/usr/standalone/firmware/apticket.der",
            ):
                try:
                    data = cli.readfile_bytes(cand)
                    if len(data) > 1000 and b"IM4M" in data[:64]:
                        ticket = data
                        print(f"  [+] Verified live device apticket.der ({len(data)} B) from {cand}", flush=True)
                        break
                except Exception:
                    pass
            if not ticket:
                raise RuntimeError(f"Could not read device apticket.der under /mnt6/{preboot_folder}; aborting before disk changes")

            local_im4m_p = os.path.join(boot_dir, "im4m")
            local_im4m = b""
            if os.path.isfile(local_im4m_p):
                with open(local_im4m_p, "rb") as lf:
                    local_im4m = lf.read()
            if local_im4m != ticket:
                print("  [*] Syncing live device apticket.der into iOS 26 boot bundle (rebuilding preboot.tar & cryptex.tar)...", flush=True)
                os.makedirs(boot_dir, exist_ok=True)
                with open(local_im4m_p, "wb") as lf:
                    lf.write(ticket)
                a10_pipeline_ios26.ensure_a10_ios26_boot_bundle(
                    boot_dir=Path(boot_dir),
                    ecid=resolved_ecid,
                    board=board,
                    force_rebuild=True,
                    preserve_im4m=True,
                )

            bb_found = False
            for rel_bb in ("usr/local/standalone/firmware/Baseband", "usr/standalone/firmware/Baseband"):
                if cli.listdir(f"/mnt6/{preboot_folder}/{rel_bb}/{src_sub}", check=False):
                    bb_found = True
                    break
            if not bb_found:
                raise RuntimeError(
                    f"No {src_sub} baseband firmware found under /mnt6/{preboot_folder}; aborting before deleting {delete_label}"
                )
        finally:
            cli.exec(["/sbin/umount", "/mnt6"], check=False)

        cli.exec(["/sbin/mount_apfs", hw_dev, "/mnt5"])
        try:
            fd_dir = "/mnt5/FactoryData/System/Library/Caches/com.apple.factorydata"
            fd_entries = cli.listdir(fd_dir, check=True)
            fd_set = set(fd_entries)
            linked = 0
            existing_dst = sum(
                1 for fn in fd_entries
                if fn.startswith((f"bbcl-{dst_chip}-", f"bbpc-{dst_chip}-", f"bbpv-{dst_chip}-"))
            )
            for fn in fd_entries:
                for pref in (f"bbcl-{src_chip}-", f"bbpc-{src_chip}-", f"bbpv-{src_chip}-"):
                    if fn.startswith(pref):
                        dst_name = pref.replace(src_chip, dst_chip) + fn[len(pref):]
                        if dst_name not in fd_set:
                            cli.symlink(fn, f"{fd_dir}/{dst_name}", check=True)
                            fd_set.add(dst_name)
                            linked += 1
            if linked == 0 and existing_dst == 0:
                raise RuntimeError(f"No {src_chip} or {dst_chip} FactoryData calibration files in {fd_dir}")
            print(f"  [+] Verified FactoryData ({src_chip}->{dst_chip}, linked={linked}, existing={existing_dst})", flush=True)
        finally:
            cli.exec(["/sbin/umount", "/mnt5"], check=False)

        if delete_slice:
            print(f"[3/7] Replacing {delete_label} (/dev/{delete_slice}) with fresh {VOLUME_NAME} (Data & User untouched)...", flush=True)
            _apfs_delete_volume(cli, delete_slice, delete_label)
        else:
            print(f"[3/7] Creating fresh {VOLUME_NAME} (Data & User untouched; previous root already removed)...", flush=True)

        # Free ~4.5 GB of stale iOS 18 Preboot cryptexes BEFORE streaming root.dmg / apfs_invert
        # to prevent ENOSPC on 32 GB devices during APFS inversion.
        cli.exec(["/sbin/mount_apfs", preboot_dev, "/mnt6"])
        try:
            cli.rm("/mnt6/cryptex1/current", check=False)
            print("  [+] Cleared stale iOS 18 Preboot cryptex1/current before apfs_invert", flush=True)
        finally:
            cli.exec(["/sbin/umount", "/mnt6"], check=False)

        vol_re = re.compile(rf"^{re.escape(dev_prefix)}(\d+)$")
        before = sorted(d for d in cli.listdir("/dev") if vol_re.match(d))
        rc_mk, out_mk = cli.exec(["/sbin/newfs_apfs", "-A", "-D", "-o", "role=r", "-v", VOLUME_NAME, c_dev], timeout=120.0, check=False)
        if rc_mk != 0:
            raise RuntimeError(f"newfs_apfs {VOLUME_NAME} failed ({rc_mk}): {out_mk}")
        time.sleep(2.0)
        after = sorted(d for d in cli.listdir("/dev") if vol_re.match(d))
        created = [d for d in after if d not in before]
        if len(created) != 1:
            raise RuntimeError(f"newfs_apfs created unexpected volume set: {created} (before={before}, after={after})")
        new_vol = created[0]
        vol_num = int(vol_re.match(new_vol).group(1))
        print(f"  [+] Created {VOLUME_NAME} at /dev/{new_vol}", flush=True)

        cli.exec(["/sbin/mount_apfs", f"/dev/{new_vol}", "/mnt8"])
        try:
            _write_remote_marker(cli, UPGRADE_IN_PROGRESS_MARKER, f"ecid={resolved_ecid}\nboard={board}\nstage=root_dmg\n")
            cli.put(root_dmg, "/mnt8/root.dmg")
        finally:
            try:
                cli.exec(["/sbin/umount", "/mnt8"], check=False)
            except Exception:
                pass

        rc_inv, out_inv = cli.exec(
            ["/System/Library/Filesystems/apfs.fs/apfs_invert", "-d", c_dev, "-s", str(vol_num), "-n", "root.dmg"],
            timeout=900.0,
            check=False,
        )
        if rc_inv != 0:
            print(f"  [!] apfs_invert returned rc={rc_inv}, retrying with -f for iOS 26 omap flags...", flush=True)
            rc_inv2, out_inv2 = cli.exec(
                ["/System/Library/Filesystems/apfs.fs/apfs_invert", "-f", "-d", c_dev, "-s", str(vol_num), "-n", "root.dmg"],
                timeout=900.0,
                check=False,
            )
            if rc_inv2 != 0:
                raise RuntimeError(f"apfs_invert failed (rc={rc_inv}/{rc_inv2}):\n{out_inv}\n{out_inv2}")

        print("[4/7] Replacing iOS 18 cryptexes with iOS 26.7.5 SystemOS/AppOS & streaming overlay + preboot...", flush=True)
        cli.exec(["/sbin/mount_apfs", preboot_dev, "/mnt6"])
        try:
            cli.exec(["/sbin/mount_apfs", f"/dev/{new_vol}", "/mnt8"])
            try:
                _write_remote_marker(cli, UPGRADE_IN_PROGRESS_MARKER, f"ecid={resolved_ecid}\nboard={board}\nstage=overlay\n")
                # Clean stale iOS 18 cryptex images & metadata so zero 18.x root_hash/trustcache remains
                cli.rm("/mnt6/cryptex1/current", check=False)
                for p in ("/mnt6/cryptex1/current", "/mnt6/Cryptexes/OS", "/mnt6/Cryptexes/App"):
                    cli.mkdir(p)
                cli.put(os_dmg, "/mnt6/cryptex1/current/os.dmg")
                cli.put(app_dmg, "/mnt6/cryptex1/current/app.dmg")
                cli.put(overlay_tar, "/mnt8/ygr_overlay.tar")
                cli.put(preboot_tar, "/mnt8/preboot.tar")
                cli.put(cryptex_tar, "/mnt8/cryptex.tar")

                print(f"[5/7] Extracting iOS 26 overlay, preboot, cryptex, {bb_label} links & first-boot migration hook...", flush=True)
                for d in (
                    "/mnt8/Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin",
                    "/mnt8/Library/Audio/Tunings/J317",
                    "/mnt8/Library/Audio/Tunings/J320",
                    "/mnt8/System/Library/Carrier Bundles/iPhone",
                    "/mnt8/private/var/staged_system_apps/KaleidoscopePosterApp.app",
                ):
                    cli.rm(d, check=False)

                print("  [tar] overlay:", cli.untar("/mnt8/ygr_overlay.tar", "/mnt8"), flush=True)
                print("  [tar] preboot:", cli.untar("/mnt8/preboot.tar", f"/mnt6/{preboot_folder}"), flush=True)
                print("  [tar] cryptex:", cli.untar("/mnt8/cryptex.tar", "/mnt6/cryptex1/current"), flush=True)
                for tmp in ("/mnt8/ygr_overlay.tar", "/mnt8/preboot.tar", "/mnt8/cryptex.tar"):
                    cli.rm(tmp, check=True)

                apps_dst = sorted(e for e in (cli.listdir("/mnt8/Applications", check=False) or []) if e.endswith(".app"))
                if not apps_dst:
                    raise RuntimeError("No direct /mnt8/Applications/*.app entries found after overlay extraction")
                ph_removed = _strip_duplicate_app_placeholders(cli, direct_apps_hint)
                print(
                    f"  [+] Verified /mnt8/Applications ({len(apps_dst)} .app bundles, 0:0); "
                    f"removed {ph_removed} duplicate AppPlaceholders",
                    flush=True,
                )

                fw_rel = "/usr/local/standalone/firmware"
                if cli.listdir(f"/mnt6/{preboot_folder}{fw_rel}/Baseband", check=False):
                    cli.mkdir("/mnt8/usr/local/standalone")
                    if not cli.listdir(f"/mnt8{fw_rel}", check=False):
                        cli.rm(f"/mnt8{fw_rel}", check=False)
                        cli.symlink(f"/private/preboot/{preboot_folder}{fw_rel}", f"/mnt8{fw_rel}", check=True)

                bb_wired = 0
                for rel_bb in ("usr/local/standalone/firmware/Baseband", "usr/standalone/firmware/Baseband"):
                    bb_dir = f"/mnt6/{preboot_folder}/{rel_bb}"
                    bb_files = cli.listdir(f"{bb_dir}/{src_sub}", check=False)
                    if not bb_files:
                        continue
                    top_entries = set(cli.listdir(bb_dir, check=False) or [])
                    if dst_sub not in top_entries:
                        cli.symlink(src_sub, f"{bb_dir}/{dst_sub}", check=True)
                    for fn in bb_files:
                        if fn not in top_entries:
                            cli.symlink(f"{src_sub}/{fn}", f"{bb_dir}/{fn}", check=True)
                        bb_wired += 1
                    print(f"  [+] Verified & wired {len(bb_files)} {bb_label} links in {rel_bb}", flush=True)
                if bb_wired == 0:
                    raise RuntimeError(f"No {src_sub} baseband firmware found under /mnt6/{preboot_folder}")

                cli.mkdir("/mnt8/yigitzra1n")
                _install_rc_script(cli, "private/etc/rc.d/00_ygr_upgrade_18_to_26.sh", UPGRADE_18_TO_26_RC_SH)
                print("  [+] Staged first-boot cache migration hook (/private/etc/rc.d/00_ygr_upgrade_18_to_26.sh)", flush=True)
                _write_remote_marker(cli, UPGRADE_IN_PROGRESS_MARKER, f"ecid={resolved_ecid}\nboard={board}\nstage=pre_commit\n")
            finally:
                cli.exec(["/sbin/umount", "/mnt8"], check=False)
        finally:
            cli.exec(["/sbin/umount", "/mnt6"], check=False)

        print("[6/7] Preserving APFS Data & User volumes (skipping split) and pre-cleaning stale iOS 18 system caches...", flush=True)
        if xart_dev:
            rc_x, _ = cli.exec(["/sbin/mount_apfs", xart_dev, "/mnt7"], check=False, timeout=20.0)
            if rc_x == 0:
                try:
                    rc_gl, _ = cli.exec(["/usr/libexec/seputil", "--gigalocker-init"], check=False, timeout=45.0)
                    if rc_gl == 0:
                        rc_dm, _ = cli.exec(["/sbin/mount_apfs", data_dev, "/mnt2"], check=False, timeout=30.0)
                        if rc_dm == 0:
                            try:
                                for stale in (
                                    "/mnt2/containers/Shared/SystemGroup/systemgroup.com.apple.mobilegestaltcache/Library/Caches/com.apple.MobileGestalt.plist",
                                    "/mnt2/containers/Shared/SystemGroup/systemgroup.com.apple.lsd.iconscache/Library/Caches/com.apple.IconsCache",
                                    "/mnt2/staged_system_apps",
                                ):
                                    cli.rm(stale, check=False)
                                print("  [+] Pre-cleaned iOS 18 MobileGestalt, IconsCache & staged_system_apps on Data (user data untouched)", flush=True)
                            finally:
                                cli.exec(["/sbin/umount", "/mnt2"], check=False, timeout=20.0)
                        else:
                            print("  [i] Data RW mount deferred to first-boot migration hook (00_ygr_upgrade_18_to_26.sh).", flush=True)
                        cli.exec(["/usr/libexec/seputil", "--gigalocker-shutdown"], check=False, timeout=30.0)
                finally:
                    cli.exec(["/sbin/umount", "/mnt7"], check=False, timeout=20.0)

        print("[7/7] Committing iOS 26.7.5 boot config & rebooting (your photos, apps & settings are preserved)...", flush=True)
        cli.exec(["/usr/sbin/nvram", f"p1-fakefs-rootdev={dev_prefix}{vol_num}"])
        cli.exec(["/usr/sbin/nvram", "auto-boot=true"])
        cli.exec(["/sbin/mount_apfs", preboot_dev, "/mnt6"])
        try:
            kc_base = f"/mnt6/{preboot_folder}/System/Library/Caches/com.apple.kernelcaches"
            kc_entries = set(cli.listdir(kc_base, check=False) or [])
            if "kernelcache.ios15.bak" in kc_entries:
                print("  [+] Stock kernelcache.ios15.bak already preserved in Preboot", flush=True)
            elif "kernelcache" in kc_entries:
                cli.rename(f"{kc_base}/kernelcache", f"{kc_base}/kernelcache.ios15.bak")
                print("  [+] Preserved stock kernelcache -> kernelcache.ios15.bak", flush=True)
        finally:
            cli.exec(["/sbin/umount", "/mnt6"], check=True)

        # Remove the in-progress marker ONLY after NVRAM rootdev & Preboot kernelcache commit succeed.
        cli.exec(["/sbin/mount_apfs", _dev_path(new_vol), "/mnt8"])
        try:
            cli.rm(UPGRADE_IN_PROGRESS_MARKER, check=False)
        finally:
            cli.exec(["/sbin/umount", "/mnt8"], check=True)

        s1_mark = os.path.join(boot_dir, ".stage1_done")
        if os.path.exists(s1_mark):
            os.remove(s1_mark)
        done_mark = os.path.join(boot_dir, ".install_done")
        done_payload = {
            "ecid": resolved_ecid,
            "board": board,
            "ios_version": "26.7.5",
            "volume": VOLUME_NAME,
            "upgraded_from": "18.7.12",
            "ts": int(time.time()),
        }
        os.makedirs(boot_dir, exist_ok=True)
        done_tmp = done_mark + ".tmp"
        with open(done_tmp, "w", encoding="utf-8") as df:
            json.dump(done_payload, df)
            df.write("\n")
        os.replace(done_tmp, done_mark)

        if ios18_boot_dir:
            old_done = os.path.join(ios18_boot_dir, ".install_done")
            if os.path.isfile(old_done):
                try:
                    os.replace(old_done, os.path.join(ios18_boot_dir, ".install_done.upgraded_to_ios26"))
                except OSError:
                    pass

        print("[+] Upgrade to iOS 26.7.5 (Keep Data) complete! Rebooting — click Boot to launch iOS 26.7.5.", flush=True)
        cli.reboot()
    finally:
        cli.close()


def _dump_user_crash_summary(cli, vols) -> None:
    import collections, json
    user_list = vols.get("User") or []
    user_dev = _dev_path(user_list[0] if isinstance(user_list, list) and user_list else user_list)
    xart_list = vols.get("xART") or []
    xart_dev = _dev_path(xart_list[0] if isinstance(xart_list, list) and xart_list else xart_list)
    if not user_dev:
        return
    if xart_dev:
        cli.exec(["/sbin/mount_apfs", xart_dev, "/mnt7"], check=False, timeout=20.0)
        cli.exec(["/usr/libexec/seputil", "--gigalocker-init"], check=False, timeout=30.0)
    rc_m, out_m = cli.exec(["/sbin/mount_apfs", "-R", "-o", "rdonly", user_dev, "/mnt2"], check=False, timeout=30.0)
    try:
        if rc_m == 0:
            entries = cli.listdir("/mnt2/Library/Logs/CrashReporter", check=False) or []
            ips = sorted(e for e in entries if e.endswith(".ips"))
            by_proc = collections.defaultdict(list)
            for fn in ips:
                proc = fn.split("-202", 1)[0]
                by_proc[proc].append(fn)
            print(f"  [diag] User CrashReporter: {len(ips)} .ips across {len(by_proc)} processes:", flush=True)
            for proc, fns in sorted(by_proc.items()):
                print(f"    {proc}: {len(fns)} (latest={fns[-1]})", flush=True)
            # Dump details for top critical processes (latest each, up to 10 unique procs)
            prio = ["SpringBoard", "backboardd", "lockdownd", "usbd", "WindowServer", "mediaserverd", "CommCenter", "webinspectord"]
            shown = []
            for p in prio + sorted(by_proc.keys()):
                if p in by_proc and p not in shown and not p.startswith(("ResetCounter", "SiriSearch", "StorageStatus", "Jetsam", "Analytics")):
                    shown.append(p)
                if len(shown) >= 10:
                    break
            for proc in shown:
                fn = by_proc[proc][-1]
                raw = cli.readfile(f"/mnt2/Library/Logs/CrashReporter/{fn}")
                lines = raw.splitlines()
                if len(lines) >= 2:
                    try:
                        j = json.loads("\n".join(lines[1:]))
                        ft = j.get("faultingThread", 0)
                        ths = j.get("threads", [])
                        imgs = j.get("usedImages", [])
                        top = ""
                        if isinstance(ths, list) and 0 <= ft < len(ths):
                            fr0 = (ths[ft].get("frames") or [{}])[0]
                            ii = fr0.get("imageIndex", -1)
                            iname = imgs[ii].get("name", "?") if isinstance(imgs, list) and 0 <= ii < len(imgs) else "?"
                            top = f"{iname}+{hex(fr0.get('imageOffset', 0))} {fr0.get('symbol', '')}"
                        print(f"    [CRASH] {fn}: exc={j.get('exception')} term={j.get('termination')} top={top}", flush=True)
                    except Exception:
                        pass
    finally:
        cli.exec(["/sbin/umount", "/mnt2"], check=False, timeout=15.0)
        if xart_dev:
            cli.exec(["/usr/libexec/seputil", "--gigalocker-shutdown"], check=False, timeout=15.0)
            cli.exec(["/sbin/umount", "/mnt7"], check=False, timeout=15.0)


def update_os_only_ios26(build_dir: str, iproxy: str = "iproxy") -> None:
    os_dmg = os.path.join(build_dir, "26images", "os.dmg")
    if not os.path.isfile(os_dmg):
        raise FileNotFoundError(f"Missing {os_dmg}")
    cli = base_inst.YgrStreamClient(iproxy)
    cli.connect()
    try:
        print("[1/3] Discovering APFS Preboot volume & summarizing User CrashReporter...", flush=True)
        _, _, vols = base_inst.discover_apfs_volumes(cli)
        _dump_user_crash_summary(cli, vols)
        preboot_list = vols.get("Preboot") or []
        preboot_dev = _dev_path(preboot_list[0] if isinstance(preboot_list, list) and preboot_list else preboot_list)
        if not preboot_dev:
            raise RuntimeError(f"Preboot volume not found: {vols}")
        print(f"[2/3] Updating /mnt6/cryptex1/current/os.dmg ({os.path.getsize(os_dmg) / (1024*1024):.1f} MB)...", flush=True)
        cli.exec(["/sbin/mount_apfs", preboot_dev, "/mnt6"])
        try:
            cli.mkdir("/mnt6/cryptex1/current")
            cli.rm("/mnt6/cryptex1/current/os.dmg", check=False)
            cli.put(os_dmg, "/mnt6/cryptex1/current/os.dmg")
        finally:
            cli.exec(["/sbin/umount", "/mnt6"], check=True)

        print("[3/3] os.dmg updated! Rebooting for tethered boot...", flush=True)
        cli.reboot()
    finally:
        cli.close()


def fix_perms_only_ios26(build_dir: str, board: str = "d111ap", iproxy: str = "iproxy") -> None:
    """Single-DFU diagnostic + hotfix: dumps CrashReporter .ips logs, then installs tvOS 26.6.1 AGXMetalA10,
    retargeted arm64 direct /Applications/*.app bundles & fairplayd.A2, 0755 system binaries, cleans duplicate
    AppPlaceholders, and updates rc.d hooks."""
    import io, tempfile
    import build_overlay_a10_ios26 as bo26

    mgcache_reset_sh = getattr(bo26, "MGCACHE_RESET_SH", "")
    overlay_tar = os.path.join(build_dir, f"ygr_overlay_{board}.tar")
    if not os.path.isfile(overlay_tar):
        raise FileNotFoundError(f"Missing {overlay_tar}")

    want_exec = {
        "usr/libexec/lockdownd",
        "usr/libexec/watchdogd",
        "usr/libexec/usermanagerd",
        "usr/sbin/fairplayd.A2",
        "usr/lib/libBKDM1.dylib",
        "System/Library/CoreServices/powerd.bundle/powerd",
        "System/Library/PrivateFrameworks/CoreSpeech.framework/corespeechd",
        "System/Library/Frameworks/LocalAuthentication.framework/Support/ModulePlugins/ModuleACM.bundle/ModuleACM",
        "System/Library/Frameworks/LocalAuthentication.framework/Support/MechanismPlugins/MechPasscode.bundle/MechPasscode",
        "System/Library/Frameworks/LocalAuthentication.framework/Support/coreauthd",
        "System/Library/PrivateFrameworks/AppleCredentialManager.framework/AppleCredentialManagerDaemon",
        "System/Library/UserEventPlugins/com.apple.accessoryd.matching.plugin/com.apple.accessoryd.matching",
        "Applications/yigitzra1n.app/libyigitzra1n_sb.dylib",
        "usr/local/procursus/usr/lib/libellekit.dylib",
        "usr/local/procursus/usr/lib/ellekit/MobileSafety.dylib",
        "usr/local/procursus/usr/lib/ellekit/libinjector.dylib",
        "usr/local/procursus/usr/lib/ellekit/pspawn.dylib",
    }
    want_prefixes = (
        "System/Library/Extensions/AGXMetalA10.bundle/",
        "System/Library/FeatureFlags/Domain/",
        "System/Library/ThermalMonitor/",
        "System/Library/SpringBoardPlugins/FindMyiPhoneLockScreen.lockbundle/",
        "Applications/",
        "usr/local/share/yigitzra1n/",
    )

    direct_apps: list[str] = []
    with tempfile.TemporaryDirectory(prefix="ygr_fixp_") as td:
        fix_tar = os.path.join(td, "fix_perms.tar")
        n_added = 0
        n_app_entries = 0
        with tarfile.open(overlay_tar, "r") as src_tf, tarfile.open(fix_tar, "w:") as dst_tf:
            for m in src_tf.getmembers():
                norm = m.name.lstrip("./")
                if norm.startswith("Applications/"):
                    parts = norm.split("/")
                    if len(parts) >= 2 and parts[1].endswith(".app") and parts[1] != "yigitzra1n.app":
                        if parts[1] not in direct_apps:
                            direct_apps.append(parts[1])
                    n_app_entries += 1
                if norm in want_exec or any(norm.startswith(p) for p in want_prefixes):
                    ti = tarfile.TarInfo(f"./{norm}")
                    ti.type = m.type
                    ti.mode = 0o755 if norm in want_exec else m.mode
                    ti.uid = 0
                    ti.gid = 0
                    ti.linkname = m.linkname
                    if m.isfile():
                        data = src_tf.extractfile(m).read()
                        ti.size = len(data)
                        dst_tf.addfile(ti, io.BytesIO(data))
                    else:
                        ti.size = 0
                        dst_tf.addfile(ti)
                    n_added += 1
            if mgcache_reset_sh:
                data = mgcache_reset_sh.encode("utf-8")
                ti = tarfile.TarInfo("./private/etc/rc.d/mgcache_reset.sh")
                ti.size = len(data)
                ti.mode = 0o755
                ti.uid = 0
                ti.gid = 0
                dst_tf.addfile(ti, io.BytesIO(data))
                n_added += 1
        print(
            f"[*] Built fix_perms.tar ({n_added} files, {n_app_entries} /Applications entries, "
            f"{os.path.getsize(fix_tar)/(1024*1024):.1f} MB)",
            flush=True,
        )

        cli = base_inst.YgrStreamClient(iproxy)
        cli.connect()
        try:
            print("[1/4] Discovering APFS volumes & reading CrashReporter logs (Gigalocker)...", flush=True)
            _, _, vols = base_inst.discover_apfs_volumes(cli)
            root_list = vols.get(VOLUME_NAME) or []
            root_dev = _dev_path(root_list[0] if isinstance(root_list, list) and root_list else root_list)
            if not root_dev:
                raise RuntimeError(f"{VOLUME_NAME} volume not found: {vols}")
            data_list = vols.get("Data") or []
            data_dev = _dev_path(data_list[0] if isinstance(data_list, list) and data_list else data_list)
            xart_list = vols.get("xART") or []
            xart_dev = _dev_path(xart_list[0] if isinstance(xart_list, list) and xart_list else xart_list)
            if data_dev and xart_dev:
                cli.exec(["/sbin/mount_apfs", xart_dev, "/mnt7"], check=False, timeout=20.0)
                cli.exec(["/usr/libexec/seputil", "--gigalocker-init"], check=False, timeout=30.0)
                rc_m, out_m = cli.exec(["/sbin/mount_apfs", "-R", "-o", "rdonly", data_dev, "/mnt2"], check=False, timeout=30.0)
                print(f"  [diag] mount_apfs {data_dev} -> rc={rc_m} {out_m.strip()}", flush=True)
                try:
                    if rc_m == 0:
                        for rel in ("/mnt2/mobile/Library/Logs/CrashReporter", "/mnt2/logs/CrashReporter"):
                            entries = cli.listdir(rel, check=False) or []
                            ips = sorted(e for e in entries if e.endswith((".ips", ".synced", ".crash")))
                            print(f"  [diag] {rel}: {len(ips)} logs (last 10: {ips[-10:]})", flush=True)
                            for fn in ips[-5:]:
                                raw = cli.readfile(f"{rel}/{fn}")
                                lines = raw.splitlines()
                                if len(lines) >= 2:
                                    try:
                                        j = json.loads("\n".join(lines[1:]))
                                        print(f"    {fn}: proc={j.get('procName')} exc={j.get('exception')} term={j.get('termination')}", flush=True)
                                    except Exception:
                                        print(f"    {fn}: {lines[0][:140]}", flush=True)
                finally:
                    cli.exec(["/sbin/umount", "/mnt2"], check=False, timeout=15.0)
                    cli.exec(["/usr/libexec/seputil", "--gigalocker-shutdown"], check=False, timeout=15.0)
                    cli.exec(["/sbin/umount", "/mnt7"], check=False, timeout=15.0)

            print(f"[2/4] Updating AGXMetalA10, direct /Applications/*.app (0:0), perms & rc.d on {root_dev}...", flush=True)
            cli.exec(["/sbin/mount_apfs", root_dev, "/mnt8"])
            try:
                cli.put(fix_tar, "/mnt8/fix_perms.tar")
                print("  [tar] fix_perms:", cli.untar("/mnt8/fix_perms.tar", "/mnt8"), flush=True)
                cli.rm("/mnt8/fix_perms.tar", check=True)
                print("[3/4] Cleaning duplicate /System/Library/AppPlaceholders/*.app entries...", flush=True)
                ph_removed = _strip_duplicate_app_placeholders(cli, direct_apps)
                print(f"  [+] Removed {ph_removed} duplicate AppPlaceholders", flush=True)
            finally:
                cli.exec(["/sbin/umount", "/mnt8"], check=True)
            print("[4/4] Hotfix complete (direct /Applications 0:0 + AppPlaceholders cleaned + 0755 perms)! Rebooting...", flush=True)
            cli.reboot()
        finally:
            cli.close()


def diag_crashes_ios26(iproxy: str = "iproxy", no_reboot: bool = False) -> None:
    import json
    cli = base_inst.YgrStreamClient(iproxy)
    cli.connect()
    try:
        print("[1/2] Discovering APFS volumes & initializing SEP Gigalocker...", flush=True)
        _, _, vols = base_inst.discover_apfs_volumes(cli)
        data_list = vols.get("Data") or []
        data_dev = _dev_path(data_list[0] if isinstance(data_list, list) and data_list else data_list)
        user_list = vols.get("User") or []
        user_dev = _dev_path(user_list[0] if isinstance(user_list, list) and user_list else user_list)
        xart_list = vols.get("xART") or []
        xart_dev = _dev_path(xart_list[0] if isinstance(xart_list, list) and xart_list else xart_list)
        if xart_dev:
            cli.exec(["/sbin/mount_apfs", xart_dev, "/mnt7"], check=False, timeout=20.0)
            cli.exec(["/usr/libexec/seputil", "--gigalocker-init"], check=False, timeout=30.0)

        def _dump_crash_dirs(dev: str, mnt: str, label: str, subdirs: tuple[str, ...]) -> None:
            if not dev:
                return
            rc_m, out_m = cli.exec(["/sbin/mount_apfs", "-R", "-o", "rdonly", dev, mnt], check=False, timeout=30.0)
            print(f"=== {label} ({dev} -> {mnt}) rc={rc_m} {out_m.strip()} ===", flush=True)
            if rc_m != 0:
                return
            try:
                import re as _re
                def _ts_key(fn: str) -> str:
                    m = _re.search(r"(\d{4}-\d{2}-\d{2}-\d{6})", fn)
                    return m.group(1) if m else ""

                for rel in subdirs:
                    full = f"{mnt}/{rel.lstrip('/')}"
                    entries = cli.listdir(full, check=False) or []
                    ips = sorted(
                        (e for e in entries if e.endswith((".ips", ".synced", ".crash", ".log", ".panic"))),
                        key=lambda fn: (_ts_key(fn), fn),
                    )
                    print(f"  {full}: {len(ips)} logs (total entries={len(entries)})", flush=True)
                    if not ips:
                        continue
                    # Group by process prefix and pick newest per process, sorted newest-first
                    by_proc: dict[str, list[str]] = {}
                    for fn in ips:
                        proc = _re.split(r"-\d{4}-\d{2}-\d{2}-", fn, maxsplit=1)[0]
                        by_proc.setdefault(proc, []).append(fn)
                    latest_per_proc = sorted(
                        ((proc, fns[-1], len(fns)) for proc, fns in by_proc.items()),
                        key=lambda it: _ts_key(it[1]),
                        reverse=True,
                    )
                    for proc, fn, cnt in latest_per_proc[:25]:
                        print(f"    PROC_SUMMARY: {proc}: {cnt}x (latest={fn})", flush=True)
                    for proc, fn, _ in latest_per_proc[:16]:
                        raw = cli.readfile(f"{full}/{fn}")
                        lines = raw.splitlines()
                        print(f"--- {fn} ({len(raw)} B) ---", flush=True)
                        if len(lines) >= 2:
                            try:
                                j = json.loads("\n".join(lines[1:]))
                                print("  PROC:", j.get("procName"), "PATH:", j.get("procPath"), "TIME:", j.get("captureTime"), flush=True)
                                print("  EXC:", j.get("exception"), "TERM:", j.get("termination"), flush=True)
                                asi = j.get("asi")
                                if asi:
                                    print("  ASI:", str(asi)[:300], flush=True)
                                ft = j.get("faultingThread", 0)
                                ths = j.get("threads", [])
                                if isinstance(ths, list) and 0 <= ft < len(ths):
                                    ts = ths[ft].get("threadState", {})
                                    pc_v = ts.get("pc", {}).get("value") if isinstance(ts, dict) else None
                                    lr_v = ts.get("lr", {}).get("value") if isinstance(ts, dict) else None
                                    if pc_v is not None:
                                        print(f"  REGS: pc={hex(pc_v)} lr={hex(lr_v) if lr_v is not None else '?'}", flush=True)
                                    frames = ths[ft].get("frames", [])[:8]
                                    imgs = j.get("usedImages", [])
                                    for fr in frames:
                                        ii = fr.get("imageIndex", -1)
                                        iname = imgs[ii].get("name", "?") if isinstance(imgs, list) and 0 <= ii < len(imgs) else "?"
                                        print(f"    frame: {iname} + {hex(fr.get('imageOffset', 0))} {fr.get('symbol', '')}", flush=True)
                            except Exception:
                                for l in lines[:4]:
                                    print(" ", l[:200], flush=True)
                        else:
                            for l in lines[:4]:
                                print(" ", l[:200], flush=True)
            finally:
                cli.exec(["/sbin/umount", mnt], check=False, timeout=15.0)

        try:
            _dump_crash_dirs(
                user_dev, "/mnt2", "User (/private/var/mobile)",
                (
                    "Library/Logs/CrashReporter",
                    "Library/Logs/CrashReporter/Retired",
                    "Library/Logs/CrashReporter/Panics",
                ),
            )
            _dump_crash_dirs(
                data_dev, "/mnt2", "Data (/private/var)",
                (
                    "logs/CrashReporter",
                    "logs/CrashReporter/Retired",
                    "db/PanicReporter",
                    "root/Library/Logs/CrashReporter",
                    "mobile/Library/Logs/CrashReporter",
                ),
            )
        finally:
            if xart_dev:
                cli.exec(["/usr/libexec/seputil", "--gigalocker-shutdown"], check=False, timeout=15.0)
                cli.exec(["/sbin/umount", "/mnt7"], check=False, timeout=15.0)
        if no_reboot:
            print("[2/2] Diagnostics complete (staying in ramdisk, --no-reboot).", flush=True)
        else:
            print("[2/2] Diagnostics complete. Rebooting...", flush=True)
            cli.reboot()
    finally:
        cli.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--build-dir", required=True)
    ap.add_argument("--boot-dir", required=True)
    ap.add_argument("--overlay", default="")
    ap.add_argument("--ecid", default="")
    ap.add_argument("--iproxy", default="iproxy")
    ap.add_argument("--board", default="d111ap", choices=["d111ap", "d101ap", "d11ap", "d10ap"])
    ap.add_argument("--stage1-preboot-only", action="store_true")
    ap.add_argument("--upgrade-from-18", action="store_true")
    ap.add_argument("--ios18-boot-dir", default="")
    ap.add_argument("--update-os-only", action="store_true")
    ap.add_argument("--fix-perms-only", action="store_true")
    ap.add_argument("--diag-crashes", action="store_true")
    ap.add_argument("--no-reboot", action="store_true")
    args = ap.parse_args()
    if args.stage1_preboot_only:
        install_stage1_preboot_ios26(args.build_dir, args.boot_dir, args.ecid, args.iproxy, board=args.board)
    elif args.upgrade_from_18:
        upgrade_a10_18_to_26(
            args.build_dir,
            args.boot_dir,
            args.overlay,
            args.iproxy,
            board=args.board,
            ecid=args.ecid,
            ios18_boot_dir=args.ios18_boot_dir,
        )
    elif args.update_os_only:
        update_os_only_ios26(args.build_dir, args.iproxy)
    elif args.fix_perms_only:
        fix_perms_only_ios26(args.build_dir, board=args.board, iproxy=args.iproxy)
    elif args.diag_crashes:
        diag_crashes_ios26(args.iproxy, no_reboot=args.no_reboot)
    else:
        install_a10_ios26(args.build_dir, args.boot_dir, args.overlay, args.iproxy, board=args.board, ecid=args.ecid)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

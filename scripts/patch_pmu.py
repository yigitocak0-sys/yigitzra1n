#!/usr/bin/env python3
from __future__ import annotations
import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import usb_ssh
from inject_dylib import inject_dylib
from gen_vpv4_d20_tunings import generate_d20_tunings
from patch_jetsam_stability import patch_jetsam_file
from patch_virtualaudio_vspd import patch_virtualaudio_vspd, patch_virtualaudio_n66_audio
from verify_macho_sig import parse_macho_cs_info, verify_signed_macho

WIFI_ORIG_CBZ = (0x1DB1C94, bytes.fromhex("800000b4"))
WIFI_ORIG_LDR = (0x1DB1D98, bytes.fromhex("680240f9084140f9"))
POSM_NULL_GUARD = (0x15EADBC, bytes.fromhex("000100b4"))
CS42_VCALL_CHECKS = (
    (0x1D320A0, bytes.fromhex("089145f9")),  # HP right amp _updateReg slot 356 (#0xb20)
    (0x1D34C98, bytes.fromhex("089145f9")),  # AppleCS42L71Mikey::start _updateReg slot 356 (#0xb20)
)

PATCH_MANIFEST_REMOTE = "/usr/local/share/yigitzra1n/patches.json"
PHOTOS_POSTER_BIN = "/System/Library/PrivateFrameworks/PhotosUIPrivate.framework/PlugIns/PhotosPosterProvider.appex/PhotosPosterProvider"
PHOTOS_POSTER_BAK = "/usr/local/share/backups/PhotosPosterProvider.orig"
PHOTOS_POSTER_DYLIB = "/usr/lib/libn71m_photosposterfix.dylib"
PHOTOS_POSTER_BID = "com.apple.PhotosUIPrivate.PhotosPosterProvider"

POSTERBOARD_BIN = "/Applications/PosterBoard.app/PosterBoard"
POSTERBOARD_BAK = "/usr/local/share/backups/PosterBoard.orig"
POSTERBOARD_DYLIB = "/usr/lib/libn71m_posterfix.dylib"
POSTERBOARD_BID = "com.apple.PosterBoard"

COMMCENTER_BIN = "/System/Library/Frameworks/CoreTelephony.framework/Support/CommCenter"
COMMCENTER_BAK = "/usr/local/share/backups/CommCenter.orig"
BBVOICE_DYLIB = "/usr/lib/libn71m_bbvoice.dylib"
COMMCENTER_BID = "com.apple.coretelephony"

MEDIASERVERD_BIN = "/usr/sbin/mediaserverd"
MEDIASERVERD_BAK = "/usr/local/share/backups/mediaserverd.orig"
VPFIX_DYLIB = "/usr/lib/libn71m_vpfix.dylib"
MEDIASERVERD_BID = "com.apple.mediaserverd"

VIRTUALAUDIO_BIN = "/Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin/VirtualAudio"
VIRTUALAUDIO_BAK = "/usr/local/share/backups/VirtualAudio.orig"
VIRTUALAUDIO_BID = "com.apple.audio.CoreAudio.VirtualAudio"

PATCH_VERSIONS: dict[str, str] = {
    "pmu_kernel_dt": "2.6.0",
    "usb_charger_dt_fix": "1.0.0",
    "thermal_relief": "2.0",
    "sshd_launcher": "7.7",
    "sileo_dpkg_krw0": "1.0",
    "photos_poster_fix": "1.0",
    "posterboard_alpha_fix": "1.0",
    "notes_fix": "1.0",
    "adhoc_sign_fix": "1.0",
    "sn2400_charger": "12.0",
    "health_support": "1.2",
    "bbvoice_fix": "1.1",
    "vp_audio_fix": "1.0",
    "siri_mic_fix": "1.1",
    "jetsam_stability": "1.0",
    "camera_video_fix": "1.0",
    "camera_orientation_fix": "1.0",
}

ADHOC_SIGN_TARGETS: tuple[tuple[str, str], ...] = (
    ("/Applications/Camera.app/Camera", "com.apple.camera"),
    ("/Applications/Preferences.app/Preferences", "com.apple.Preferences"),
    ("/usr/libexec/tipsd", "com.apple.tipsd"),
    ("/System/Library/PrivateFrameworks/PridePoster.framework/PlugIns/PridePosterExtension.appex/PridePosterExtension", "com.apple.PridePoster.PridePosterExtension"),
    ("/System/Library/CoreServices/AegirProxyApp.app/PlugIns/AegirPoster.appex/AegirPoster", "com.apple.NanoUniverse.AegirProxyApp.AegirPoster"),
    ("/System/Library/PrivateFrameworks/WatchFacesWallpaperSupport.framework/PlugIns/ExtragalacticPoster.appex/ExtragalacticPoster", "com.apple.WatchFacesWallpaperSupport.ExtragalacticPoster"),
    ("/System/Library/PrivateFrameworks/WatchFacesWallpaperSupport.framework/WatchFacesWallpaperSupport", "com.apple.WatchFacesWallpaperSupport"),
    ("/var/staged_system_apps/MobileNotes.app/MobileNotes", "com.apple.mobilenotes"),
    ("/Applications/MobileNotes.app/MobileNotes", "com.apple.mobilenotes"),
    ("/System/Library/PrivateFrameworks/CoreSpeech.framework/corespeechd", "com.apple.corespeechd"),
    ("/System/Library/PrivateFrameworks/PhotosUIPrivate.framework/PlugIns/PhotosPosterProvider.appex/PhotosPosterProvider", "com.apple.PhotosUIPrivate.PhotosPosterProvider"),
    ("/Applications/PosterBoard.app/PosterBoard", "com.apple.PosterBoard"),
    ("/System/Library/CoreServices/SpringBoard.app/SpringBoard", "com.apple.springboard"),
    ("/usr/sbin/mediaserverd", "com.apple.mediaserverd"),
    ("/Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin/VirtualAudio", "com.apple.audio.CoreAudio.VirtualAudio"),
    ("/usr/libexec/backboardd", "com.apple.backboardd"),
    ("/usr/libexec/locationd", "com.apple.locationd"),
    ("/usr/libexec/watchdogd", "com.apple.watchdogd"),
    ("/usr/lib/libn71m_avgestalt.dylib", "libn71m_avgestalt.dylib"),
    ("/usr/lib/libn71m_tipsmodel.dylib", "libn71m_tipsmodel.dylib"),
    ("/usr/lib/libn71m_pridefix.dylib", "libn71m_pridefix.dylib"),
    ("/usr/lib/libn71m_sirifix.dylib", "libn71m_sirifix.dylib"),
    ("/usr/lib/libn71m_notesfix.dylib", "libn71m_notesfix.dylib"),
    ("/usr/lib/libn71m_photosposterfix.dylib", "libn71m_photosposterfix.dylib"),
    ("/usr/lib/libn71m_bbvoice.dylib", "libn71m_bbvoice.dylib"),
    ("/usr/lib/libn71m_vpfix.dylib", "libn71m_vpfix.dylib"),
    ("/usr/lib/libyigitzra1n_sb.dylib", "libyigitzra1n_sb.dylib"),
    ("/usr/local/libexec/sn2400_charger_daemon", "sn2400_charger_daemon"),
    ("/usr/local/libexec/ios16_sshd_launcher", "ios16_sshd_launcher"),
    ("/usr/libexec/sleepd_stub", "sleepd_stub"),
)

def _require_pyimg4():
    import pyimg4
    return pyimg4

def parse_ver(ver: str) -> tuple[int, ...]:
    nums = [int(x) for x in re.findall(r"\d+", str(ver or ""))]
    if not nums:
        return (0,)
    while len(nums) > 1 and nums[-1] == 0:
        nums.pop()
    return tuple(nums)

def get_installed_patch_version(manifest: dict, name: str) -> str:
    patches = manifest.get("patches")
    if not isinstance(patches, dict):
        return ""
    entry = patches.get(name)
    if isinstance(entry, dict):
        return str(entry.get("version") or "").strip()
    if isinstance(entry, str):
        return entry.strip()
    return ""

def needs_patch(manifest: dict, name: str, force: bool = False) -> tuple[bool, str, str]:
    target = PATCH_VERSIONS[name]
    cur = get_installed_patch_version(manifest, name)
    if force:
        return True, cur, target
    if not cur:
        return True, "", target
    return parse_ver(cur) < parse_ver(target), cur, target

def read_tool_version(root_dir: Path) -> str:
    vf = root_dir / "VERSION"
    if vf.is_file():
        val = vf.read_text(encoding="utf-8", errors="ignore").strip()
        if val:
            return val
    return "5.4.6"

def utc_now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

def build_initial_manifest(root_dir: Path) -> dict:
    now_iso = utc_now_iso()
    patches = {
        name: {"version": ver, "updated_at": now_iso}
        for name, ver in PATCH_VERSIONS.items()
    }
    if "pmu_kernel_dt" in patches:
        patches["pmu_kernel_dt"] = {"version": "0.0.0", "updated_at": now_iso}
    if "bbvoice_fix" in patches:
        patches["bbvoice_fix"]["status"] = "installed_unverified"
        patches["bbvoice_fix"]["commcenter_id"] = COMMCENTER_BID
        patches["bbvoice_fix"]["entitlements_verified"] = True
        bb_local = root_dir / "build/bin/libn71m_bbvoice.dylib"
        if bb_local.is_file():
            patches["bbvoice_fix"]["binary_sha256"] = sha256_bytes(bb_local.read_bytes())
    return {
        "schema": 1,
        "yigitzra1n_version": read_tool_version(root_dir),
        "updated_at": now_iso,
        "patches": patches,
    }

def write_initial_manifest_file(root_dir: Path, out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    data = build_initial_manifest(root_dir)
    out_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

def verify_v22_kernel_im4p(path: Path) -> tuple[bytes, str]:
    pyimg4 = _require_pyimg4()
    raw = path.read_bytes()
    im = pyimg4.IM4P(raw)
    if im.fourcc != "krnl":
        raise RuntimeError(f"Expected krnl IM4P, got {im.fourcc!r}: {path}")
    if not im.payload.extra or len(im.payload.extra) != 49152:
        raise RuntimeError(f"Missing 49152-byte KPP extra in {path}")
    im.payload.decompress()
    dec = bytes(im.payload.data)
    for req_kext in (
        b"com.apple.driver.AppleD2255PMU",
        b"com.apple.driver.AppleChestnutDisplayPMU",
        b"com.apple.driver.ApplePinotLCD",
        b"com.apple.driver.AppleSN2400Charger",
    ):
        if req_kext not in dec:
            raise RuntimeError(f"Kernelcache missing {req_kext.decode()}: {path}")
    s2r_got = dec[0x07E1E00 : 0x07E1E08]
    if s2r_got != bytes.fromhex("ff0301d1f65701a9"):
        raise RuntimeError(f"Kernelcache still blocks S2R checkSleepAllowed at 0x7e1e00: {s2r_got.hex()}")
    for off, exp in (WIFI_ORIG_CBZ, WIFI_ORIG_LDR):
        got = dec[off : off + len(exp)]
        if got != exp:
            raise RuntimeError(f"Kernelcache still has legacy no-PMU Wi-Fi patch at 0x{off:x}: {got.hex()}")
    posm_off, posm_exp = POSM_NULL_GUARD
    posm_got = dec[posm_off : posm_off + len(posm_exp)]
    if posm_got != posm_exp:
        raise RuntimeError(f"Kernelcache missing AppleARMPMU storePosmState NULL guard at 0x{posm_off:x}: {posm_got.hex()}")
    for off, exp in CS42_VCALL_CHECKS:
        got = dec[off : off + len(exp)]
        if got != exp:
            raise RuntimeError(f"Kernelcache missing CS42L71 vcall24 audio fix at 0x{off:x}: {got.hex()}")
    return raw, sha256_bytes(dec)

def verify_v22_dt_im4p(path: Path) -> tuple[bytes, str]:
    pyimg4 = _require_pyimg4()
    raw = path.read_bytes()
    im = pyimg4.IM4P(raw)
    if im.fourcc != "dtre":
        raise RuntimeError(f"Expected dtre IM4P, got {im.fourcc!r}: {path}")
    im.payload.decompress()
    dec = bytes(im.payload.data)
    if b"pmu,d2255\x00" not in dec:
        raise RuntimeError(f"DeviceTree missing pmu,d2255 compatible: {path}")
    for req_tok in (
        b"mipi-dsim-1,synopsys\x00",
        b"display-pmu,chestnut\x00",
        b"charger,sn2400\x00",
        b"function-power_ana\x00",
        b"function-battery_swi_request\x00",
    ):
        if req_tok not in dec:
            raise RuntimeError(f"DeviceTree missing {req_tok.decode('latin1').rstrip(chr(0))}: {path}")
    if b"function-reg_on\x00" not in dec:
        raise RuntimeError(f"DeviceTree missing restored wlan function-reg_on: {path}")
    if b"function-mesa_pwr\x00" in dec or b"function-mesa_pwr1v8\x00" in dec:
        raise RuntimeError(f"DeviceTree still enables mesa power rails: {path}")
    if b"disable-charger-detect\x00" in dec:
        raise RuntimeError(f"DeviceTree still disables USB charger detect: {path}")
    if b"function-usb_500_100\x00" not in dec:
        raise RuntimeError(f"DeviceTree missing restored function-usb_500_100: {path}")
    return raw, sha256_bytes(dec)

def ssh_run(host: str, pw: str, opts: list[str], cmd: str, timeout: int = 30) -> subprocess.CompletedProcess:
    ssh_cmd = ["sshpass", "-p", pw, "ssh", *opts, f"root@{host}", cmd]
    try:
        return subprocess.run(
            ssh_cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(
            args=ssh_cmd,
            returncode=124,
            stdout="",
            stderr=f"SSH command timed out after {timeout}s",
        )

def scp_get(host: str, pw: str, opts: list[str], remote: str, local: Path, timeout: int = 60) -> None:
    scp_opts = [o if o != "-p" else "-P" for o in opts]
    try:
        subprocess.run(
            ["sshpass", "-p", pw, "scp", *scp_opts, f"root@{host}:{remote}", str(local)],
            check=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"SCP get timed out after {timeout}s: {remote}") from exc

def scp_put(host: str, pw: str, opts: list[str], local: Path, remote: str, timeout: int = 60) -> None:
    scp_opts = [o if o != "-p" else "-P" for o in opts]
    try:
        subprocess.run(
            ["sshpass", "-p", pw, "scp", *scp_opts, str(local), f"root@{host}:{remote}"],
            check=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"SCP put timed out after {timeout}s: {remote}") from exc

def detect_board_from_text(txt: str) -> str:
    low = txt.lower()
    if "n66map" in low:
        return "n66map"
    if "n66ap" in low:
        return "n66ap"
    if "iphone8,2" in low or "n66" in low:
        if "s8003" in low or "j71t" in low:
            return "n66map"
        return "n66ap"
    if "n71map" in low or "s8003" in low or "j71t" in low:
        return "n71map"
    if "n71ap" in low or "s8000" in low or "j71s" in low:
        return "n71ap"
    return ""

def detect_device_info(host: str, pw: str, opts: list[str]) -> tuple[str, str]:
    r = ssh_run(
        host,
        pw,
        opts,
        'export PATH="/var/jb/usr/bin:/var/jb/bin:/usr/sbin:/usr/bin:/bin:/sbin:$PATH"; '
        "cat /private/preboot/active 2>/dev/null; echo ''; echo '---BOARD---'; "
        "sysctl -n hw.model 2>/dev/null; "
        "ioreg -p IODeviceTree -d 2 -w 0 -l 2>/dev/null | grep -iE '(target-sub-type|compatible|model|target-type)' | head -n 40",
        timeout=20,
    )
    if r.returncode != 0:
        raise RuntimeError(f"Failed to query connected device: {r.stderr.strip()}")
    parts = r.stdout.split("---BOARD---", 1)
    uuid_raw = parts[0].strip().upper()
    if not re.fullmatch(r"[0-9A-F]{40}", uuid_raw):
        raise RuntimeError(f"Invalid or missing /private/preboot/active UUID: {uuid_raw!r}")
    board_txt = parts[1] if len(parts) > 1 else ""
    board = detect_board_from_text(board_txt)
    if not board and shutil.which("ideviceinfo"):
        try:
            hw = subprocess.check_output(
                ["ideviceinfo", "-k", "HardwareModel"],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=4.0,
            ).strip()
            board = detect_board_from_text(hw)
        except Exception:
            pass
    if not board:
        raise RuntimeError(f"Could not identify iPhone 6s board (N71mAP/N71AP) from IODeviceTree:\n{board_txt}")
    return uuid_raw, board

def pack_with_ticket(im4p_bytes: bytes, orig_img4_bytes: bytes, expected_fourcc: str) -> bytes:
    pyimg4 = _require_pyimg4()
    orig = pyimg4.IMG4(orig_img4_bytes)
    if not orig.im4m:
        raise RuntimeError(f"Original Preboot {expected_fourcc} IMG4 has no IM4M ticket")
    new_im4p = pyimg4.IM4P(im4p_bytes)
    if new_im4p.fourcc != expected_fourcc:
        raise RuntimeError(f"Expected {expected_fourcc} IM4P, got {new_im4p.fourcc}")
    packed = pyimg4.IMG4(im4p=new_im4p, im4m=orig.im4m).output()
    chk = pyimg4.IMG4(packed)
    if chk.im4m.output() != orig.im4m.output():
        raise RuntimeError(f"IM4M ticket verification failed for {expected_fourcc}")
    if chk.im4p.fourcc != expected_fourcc:
        raise RuntimeError(f"IMG4 round-trip fourcc mismatch for {expected_fourcc}")
    return packed

def sync_device_clock(host: str, pw: str, opts: list[str]) -> str:
    now_epoch = int(time.time())
    utc_iso = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(now_epoch))
    utc_bsd = time.strftime("%m%d%H%M%Y.%S", time.gmtime(now_epoch))
    cmd = f"""
    rm -f /var/db/timed/com.apple.timed.plist
    if [ -x /var/jb/usr/bin/date ]; then
      /var/jb/usr/bin/date -u -s "{utc_iso}" >/dev/null 2>&1 || /var/jb/usr/bin/date -u "{utc_bsd}" >/dev/null 2>&1 || true
    else
      date -u "{utc_bsd}" >/dev/null 2>&1 || true
    fi
    echo "{now_epoch}" > /var/db/n71m_last_clock
    /var/jb/usr/bin/killall -9 timed 2>/dev/null || killall -9 timed 2>/dev/null || true
    sync
    /var/jb/usr/bin/date 2>/dev/null || date 2>/dev/null || true
    """
    r = ssh_run(host, pw, opts, cmd, timeout=20)
    return r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""

def restore_preboot(host: str, pw: str, opts: list[str], backup_root: Path) -> None:
    uuid, board = detect_device_info(host, pw, opts)
    kc_dst = f"/private/preboot/{uuid}/System/Library/Caches/com.apple.kernelcaches/kernelcache"
    dt_dst = f"/private/preboot/{uuid}/usr/standalone/firmware/devicetree.img4"
    print(f"[*] Detected device board={board}, Preboot UUID={uuid}")

    r = ssh_run(
        host,
        pw,
        opts,
        f"""
        set -e
        if [ -f /var/root/preboot_bak_pmu/kernelcache.orig ] && [ -f /var/root/preboot_bak_pmu/devicetree.orig ]; then
          cp -f /var/root/preboot_bak_pmu/kernelcache.orig {kc_dst}.rest
          cp -f /var/root/preboot_bak_pmu/devicetree.orig {dt_dst}.rest
          chmod 644 {kc_dst}.rest {dt_dst}.rest
          chown 0:0 {kc_dst}.rest {dt_dst}.rest
          mv -f {kc_dst}.rest {kc_dst}
          mv -f {dt_dst}.rest {dt_dst}
          sync
          echo "RESTORED_FROM_DEVICE"
        else
          echo "NO_DEVICE_BACKUP"
        fi
        """,
        timeout=30,
    )
    if r.returncode != 0:
        raise RuntimeError(f"Restore failed on device: {r.stderr.strip()}")
    if "RESTORED_FROM_DEVICE" in r.stdout:
        print("[+] Restored original Preboot kernelcache & devicetree from /var/root/preboot_bak_pmu/.")
        print("    Power off the phone, enter DFU mode, and run: yigitzra1n boot")
        return

    mac_bak = backup_root / f"pmu_{uuid}"
    kc_bak = mac_bak / "kernelcache.orig.img4"
    dt_bak = mac_bak / "devicetree.orig.img4"
    if not (kc_bak.is_file() and dt_bak.is_file()):
        raise RuntimeError(
            f"No PMU backup found on device (/var/root/preboot_bak_pmu) or Mac ({mac_bak})."
        )
    kc_sha = sha256_bytes(kc_bak.read_bytes())
    dt_sha = sha256_bytes(dt_bak.read_bytes())
    scp_put(host, pw, opts, kc_bak, f"{kc_dst}.rest")
    scp_put(host, pw, opts, dt_bak, f"{dt_dst}.rest")
    r2 = ssh_run(
        host,
        pw,
        opts,
        f"""
        set -e
        SHA_BIN=$(command -v sha256sum 2>/dev/null || echo /var/jb/usr/bin/sha256sum)
        KL=$("$SHA_BIN" {kc_dst}.rest); DL=$("$SHA_BIN" {dt_dst}.rest)
        [ "${{KL%% *}}" = "{kc_sha}" ] && [ "${{DL%% *}}" = "{dt_sha}" ]
        chmod 644 {kc_dst}.rest {dt_dst}.rest
        chown 0:0 {kc_dst}.rest {dt_dst}.rest
        mv -f {kc_dst}.rest {kc_dst}
        mv -f {dt_dst}.rest {dt_dst}
        sync
        """,
        timeout=30,
    )
    if r2.returncode != 0:
        raise RuntimeError(f"Mac backup restore verification failed: {r2.stderr.strip()}")
    print(f"[+] Restored original Preboot kernelcache & devicetree from Mac backup ({mac_bak}).")

SAVED_TWEAKS = "/var/mobile/Library/Preferences/com.yigitzra1n.saved_tweaks.json"

def migrate_thermal_tweaks_ssh(host: str, pw: str, opts: list[str]) -> None:
    path = SAVED_TWEAKS
    result = ssh_run(host, pw, opts, f'if [ -f "{path}" ]; then base64 < "{path}"; else echo ABSENT; fi')
    if result.returncode:
        raise RuntimeError("Cannot read saved thermal settings")
    if result.stdout.strip() == "ABSENT":
        return
    raw = base64.b64decode("".join(result.stdout.split()), validate=True)
    cfg = json.loads(raw)
    if not isinstance(cfg, dict):
        raise ValueError("Expected a JSON object in saved tweaks")
    key = "disable_thermal_throttling"
    if key not in cfg or cfg[key] is False:
        return
    cfg[key] = False
    # Stage beside the original. Do not overwrite a concurrent app update.
    with tempfile.TemporaryDirectory(prefix="yg_thermal_") as td:
        local = Path(td) / "saved.json"
        local.write_text(json.dumps(cfg, allow_nan=False) + "\n", encoding="utf-8")
        remote = f"{path}.{os.urandom(12).hex()}"
        scp_put(host, pw, opts, local, remote)
        result = ssh_run(host, pw, opts, f"""
            set -e
            tmp="{remote}"
            trap 'rm -f "$tmp"' EXIT
            SHA_BIN=$(command -v sha256sum || echo /var/jb/usr/bin/sha256sum)
            staged=$("$SHA_BIN" "$tmp")
            [ "${{staged%% *}}" = "{sha256_bytes(local.read_bytes())}" ]
            chmod 644 "$tmp"
            chown 501:501 "$tmp"
            current=$("$SHA_BIN" "{path}")
            [ "${{current%% *}}" = "{sha256_bytes(raw)}" ]
            mv -f "$tmp" "{path}"
        """)
        if result.returncode:
            raise RuntimeError("Thermal preference migration failed or saved tweaks changed")

def restore_thermal_ssh(host: str, pw: str, opts: list[str]) -> bool:
    ssh_run(host, pw, opts, "mount -uw / 2>/dev/null || true", timeout=20)
    restored = False
    for board in ("N71mAP", "N71AP", "N66mAP", "N66AP"):
        p = f"/System/Library/ThermalMonitor/{board}-Info.plist"
        bak = f"/usr/local/share/backups/{board}-Info.plist.orig"
        r = ssh_run(
            host,
            pw,
            opts,
            f'if [ -f "{bak}" ]; then cp -p "{bak}" "{p}.rest" && chmod 644 "{p}.rest" && chown 0:0 "{p}.rest" && mv -f "{p}.rest" "{p}" && echo RESTORED; fi',
            timeout=20,
        )
        if r.returncode:
            raise RuntimeError(f"ThermalMonitor restore failed for {board}")
        if "RESTORED" in r.stdout:
            restored = True
    if restored:
        ssh_run(host, pw, opts, "killall -TERM thermalmonitord 2>/dev/null || true", timeout=15)
    migrate_thermal_tweaks_ssh(host, pw, opts)
    return restored

def repair_dpkg_status_text(raw: str) -> tuple[str, bool]:
    norm = raw.replace("\r\n", "\n")
    out_lines: list[str] = []
    prev_nonempty = False
    changed = norm != raw
    for ln in norm.split("\n"):
        if prev_nonempty and ln.startswith("Package:"):
            out_lines.append("")
            changed = True
        out_lines.append(ln)
        prev_nonempty = bool(ln)
    res = "\n".join(out_lines)
    if res:
        if not res.endswith("\n"):
            res += "\n\n"
            changed = True
        elif not res.endswith("\n\n"):
            res += "\n"
            changed = True
    return res, changed

def deploy_sshd_launcher_ssh(host: str, pw: str, opts: list[str], launcher_path: Path) -> bool:
    if not launcher_path.is_file():
        return False
    ssh_run(host, pw, opts, "mount -uw / 2>/dev/null || true; mkdir -p /usr/local/libexec", timeout=20)
    scp_put(host, pw, opts, launcher_path, "/usr/local/libexec/ios16_sshd_launcher.new")
    r = ssh_run(
        host,
        pw,
        opts,
        "chmod 755 /usr/local/libexec/ios16_sshd_launcher.new && "
        "chown 0:0 /usr/local/libexec/ios16_sshd_launcher.new && "
        "mv -f /usr/local/libexec/ios16_sshd_launcher.new /usr/local/libexec/ios16_sshd_launcher && "
        "/usr/local/libexec/ios16_sshd_launcher --gmr-daemon && "
        "if [ -x /var/jb/usr/libexec/ellekit/loader ] && [ ! -f /private/var/jb/.yigitzra1n_safe_mode ]; then "
        "/usr/local/libexec/ios16_sshd_launcher --activate-ellekit || true; fi",
        timeout=25,
    )
    return r.returncode == 0

def deploy_sn2400_charger_ssh(host: str, pw: str, opts: list[str], charger_path: Path) -> bool:
    if not charger_path.is_file():
        return False
    ssh_run(host, pw, opts, "mount -uw / 2>/dev/null || true; mkdir -p /usr/local/libexec", timeout=20)
    scp_put(host, pw, opts, charger_path, "/usr/local/libexec/sn2400_charger_daemon.new")
    r = ssh_run(
        host,
        pw,
        opts,
        r"""sh -s <<'STOP_CHARGER'
set -e
export PATH="/var/jb/usr/bin:/var/jb/bin:$PATH"
bin=/usr/local/libexec/sn2400_charger_daemon
chmod 755 "$bin.new"
chown 0:0 "$bin.new"
# Snapshot PIDs so launchd's replacement never receives the fallback signal.
processes=$(ps -ax -o pid=,command=)
pids=$(printf '%s\n' "$processes" | awk -v bin="$bin" '$1 ~ /^[0-9]+$/ && $1 > 1 && ($2 == bin || $2 == "sn2400_charger_daemon") {print $1}')
mv -f "$bin.new" "$bin"
for pid in $pids; do
    kill -TERM "$pid" 2>/dev/null || true
done
if [ -n "$pids" ]; then sleep 2; fi
for pid in $pids; do
    if kill -0 "$pid" 2>/dev/null; then
        if ! kill -KILL "$pid" 2>/dev/null && kill -0 "$pid" 2>/dev/null; then exit 1; fi
    fi
done
STOP_CHARGER""",
        timeout=25,
    )
    return r.returncode == 0

def _has_installed_pkg_or_provide(status_text: str, pkg_name: str, provide_name: str) -> bool:
    for blk in status_text.split("\n\n"):
        if not blk.strip():
            continue
        pkg = ""
        installed = False
        provides = ""
        for ln in blk.splitlines():
            if ln.startswith("Package:"):
                pkg = ln.split(":", 1)[1].strip()
            elif ln.startswith("Status:"):
                installed = "install ok installed" in ln
            elif ln.startswith("Provides:"):
                provides = ln.split(":", 1)[1]
        if not installed:
            continue
        if pkg == pkg_name:
            return True
        if provide_name and any(p.strip().split(" ", 1)[0] == provide_name for p in provides.split(",")):
            return True
    return False

def _find_or_fetch_libkrw0_tfp0(root_dir: Path, skip_download: bool) -> Path | None:
    cache_dir = root_dir / ".cache/procursus"
    debs_dir = cache_dir / "debs"
    existing = sorted(debs_dir.glob("libkrw0-tfp0_*.deb")) if debs_dir.is_dir() else []
    if existing:
        return existing[-1]
    if skip_download:
        return None
    resolver = root_dir / "scripts/resolve_procursus_debs.py"
    if not resolver.is_file():
        return None
    try:
        r = subprocess.run(
            [sys.executable, str(resolver), "--cache-dir", str(cache_dir), "--packages", "libkrw0-tfp0"],
            capture_output=True,
            text=True,
            timeout=120,
        )
    except subprocess.TimeoutExpired:
        return None
    if r.returncode != 0:
        return None
    existing = sorted(debs_dir.glob("libkrw0-tfp0_*.deb")) if debs_dir.is_dir() else []
    return existing[-1] if existing else None

def repair_sileo_dpkg_ssh(
    host: str, pw: str, opts: list[str], root_dir: Path, skip_download: bool = False
) -> list[str]:
    notes: list[str] = []
    status_remote = "/var/jb/Library/dpkg/status"
    r_chk = ssh_run(host, pw, opts, f'[ -f "{status_remote}" ]', timeout=15)
    if r_chk.returncode != 0:
        notes.append("Procursus dpkg status not found yet (skipped)")
        return notes

    with tempfile.TemporaryDirectory(prefix="yg_dpkg_") as td:
        local_st = Path(td) / "status"
        scp_get(host, pw, opts, status_remote, local_st)
        raw = local_st.read_text(encoding="utf-8", errors="replace")
        fixed, changed = repair_dpkg_status_text(raw)
        if changed:
            fixed_p = Path(td) / "status.ygfix"
            fixed_p.write_text(fixed, encoding="utf-8")
            scp_put(host, pw, opts, fixed_p, f"{status_remote}.ygfix")
            r_mv = ssh_run(
                host,
                pw,
                opts,
                f'chmod 644 "{status_remote}.ygfix" && chown 0:0 "{status_remote}.ygfix" && mv -f "{status_remote}.ygfix" "{status_remote}" && sync',
                timeout=20,
            )
            if r_mv.returncode == 0:
                notes.append("Repaired /var/jb/Library/dpkg/status (split glued Package: stanza / fixed EOF newline)")
            raw = fixed

        if not _has_installed_pkg_or_provide(raw, "libkrw0-tfp0", "libkrw0-plugin"):
            deb = _find_or_fetch_libkrw0_tfp0(root_dir, skip_download)
            if deb is not None and deb.is_file():
                scp_put(host, pw, opts, deb, "/tmp/libkrw0-tfp0.deb")
                r_ins = ssh_run(
                    host,
                    pw,
                    opts,
                    'export PATH="/var/jb/usr/local/sbin:/var/jb/usr/local/bin:/var/jb/usr/sbin:/var/jb/usr/bin:/var/jb/sbin:/var/jb/bin:$PATH"; '
                    "dpkg -i /tmp/libkrw0-tfp0.deb && rm -f /tmp/libkrw0-tfp0.deb",
                    timeout=45,
                )
                if r_ins.returncode == 0:
                    notes.append(f"Installed {deb.name} (provides libkrw0-plugin for Sileo)")
                else:
                    ssh_run(host, pw, opts, "rm -f /tmp/libkrw0-tfp0.deb", timeout=10)
                    notes.append(f"dpkg -i libkrw0-tfp0 returned rc={r_ins.returncode}")
            else:
                r_apt = ssh_run(
                    host,
                    pw,
                    opts,
                    'export PATH="/var/jb/usr/local/sbin:/var/jb/usr/local/bin:/var/jb/usr/sbin:/var/jb/usr/bin:/var/jb/sbin:/var/jb/bin:$PATH"; '
                    'apt-get -o Dpkg::Options::="--force-confdef" --fix-broken install -y',
                    timeout=90,
                )
                if r_apt.returncode == 0:
                    notes.append("Fixed broken Sileo dependencies via apt-get --fix-broken install")
        else:
            notes.append("libkrw0-plugin already satisfied")

    r_aud = ssh_run(
        host,
        pw,
        opts,
        'export PATH="/var/jb/usr/local/sbin:/var/jb/usr/local/bin:/var/jb/usr/sbin:/var/jb/usr/bin:/var/jb/sbin:/var/jb/bin:$PATH"; '
        "dpkg --audit",
        timeout=30,
    )
    if r_aud.returncode == 0 and not r_aud.stdout.strip():
        notes.append("dpkg --audit clean")
    else:
        ssh_run(
            host,
            pw,
            opts,
            'export PATH="/var/jb/usr/local/sbin:/var/jb/usr/local/bin:/var/jb/usr/sbin:/var/jb/usr/bin:/var/jb/sbin:/var/jb/bin:$PATH"; '
            "dpkg --configure -a",
            timeout=60,
        )
        r_aud2 = ssh_run(
            host,
            pw,
            opts,
            'export PATH="/var/jb/usr/local/sbin:/var/jb/usr/local/bin:/var/jb/usr/sbin:/var/jb/usr/bin:/var/jb/sbin:/var/jb/bin:$PATH"; '
            "dpkg --audit",
            timeout=30,
        )
        if r_aud2.returncode == 0 and not r_aud2.stdout.strip():
            notes.append("dpkg --configure -a & dpkg --audit clean")
        else:
            notes.append("dpkg --audit still reported pending items")
    return notes

def read_patch_manifest_ssh(host: str, pw: str, opts: list[str]) -> tuple[dict, bool]:
    r = ssh_run(
        host,
        pw,
        opts,
        f'if [ -f "{PATCH_MANIFEST_REMOTE}" ]; then cat "{PATCH_MANIFEST_REMOTE}"; fi',
        timeout=15,
    )
    if r.returncode != 0 or not r.stdout.strip():
        return {"schema": 1, "patches": {}}, False
    try:
        data = json.loads(r.stdout)
        if isinstance(data, dict):
            if not isinstance(data.get("patches"), dict):
                data["patches"] = {}
            return data, True
    except Exception:
        pass
    return {"schema": 1, "patches": {}}, False

def write_patch_manifest_ssh(host: str, pw: str, opts: list[str], manifest: dict, root_dir: Path) -> None:
    out_obj = {
        "schema": 1,
        "yigitzra1n_version": read_tool_version(root_dir),
        "updated_at": utc_now_iso(),
        "patches": manifest.get("patches", {}),
    }
    ssh_run(host, pw, opts, "mount -uw / 2>/dev/null || true; mkdir -p /usr/local/share/yigitzra1n", timeout=20)
    with tempfile.TemporaryDirectory(prefix="yg_pm_") as td:
        loc = Path(td) / "patches.json"
        loc.write_text(json.dumps(out_obj, indent=2) + "\n", encoding="utf-8")
        scp_put(host, pw, opts, loc, f"{PATCH_MANIFEST_REMOTE}.new")
    r = ssh_run(
        host,
        pw,
        opts,
        f'chmod 644 "{PATCH_MANIFEST_REMOTE}.new" && '
        f'chown 0:0 "{PATCH_MANIFEST_REMOTE}.new" && '
        f'mv -f "{PATCH_MANIFEST_REMOTE}.new" "{PATCH_MANIFEST_REMOTE}" && sync',
        timeout=20,
    )
    if r.returncode != 0:
        raise RuntimeError(f"Failed writing {PATCH_MANIFEST_REMOTE}: {r.stderr.strip()}")

def _sign_injected_macho(
    root_dir: Path,
    orig_bin: Path,
    patched_bin: Path,
    bundle_id: str,
    td: Path,
    *,
    require_entitlements: bool = False,
) -> None:
    ent_file = td / "ent.plist"
    if os.uname().sysname == "Darwin":
        ent_r = subprocess.run(
            ["codesign", "-d", "--entitlements", "-", "--xml", str(orig_bin)],
            capture_output=True,
        )
        if require_entitlements and (ent_r.returncode != 0 or b"<plist" not in ent_r.stdout):
            raise RuntimeError(f"Failed extracting required XML entitlements from {orig_bin}")
        cs_cmd = ["codesign", "-f", "-s", "-", "--pagesize", "4096", "-i", bundle_id]
        if ent_r.stdout.strip():
            ent_file.write_bytes(ent_r.stdout)
            cs_cmd += ["--entitlements", str(ent_file)]
        cs_cmd.append(str(patched_bin))
        subprocess.run(cs_cmd, check=True)
    else:
        arch_dir = root_dir / f"tools/host_bin/linux-{os.uname().machine}"
        ldid_bin = next(
            (str(c) for c in (arch_dir / "ldid", root_dir / "tools/host_bin/linux-x86_64/ldid") if c.is_file()),
            shutil.which("ldid") or "ldid",
        )
        ent_r = subprocess.run([ldid_bin, "-e", str(orig_bin)], capture_output=True)
        if require_entitlements and (ent_r.returncode != 0 or b"<plist" not in ent_r.stdout):
            raise RuntimeError(f"Failed extracting required XML entitlements from {orig_bin}")
        cs_cmd = [ldid_bin, "-Cadhoc", f"-I{bundle_id}"]
        if ent_r.returncode == 0 and b"<plist" in ent_r.stdout:
            ent_file.write_bytes(ent_r.stdout)
            cs_cmd.append(f"-S{ent_file}")
        else:
            cs_cmd.append("-S")
        cs_cmd.extend(["-Hsha256", str(patched_bin)])
        subprocess.run(cs_cmd, check=True)
    verify_signed_macho(
        patched_bin,
        bundle_id,
        orig_path=orig_bin,
        require_entitlements=require_entitlements,
        require_adhoc=True,
    )


def _parse_macho_cs_info(data: bytes) -> tuple[int | None, str, bytes] | None:
    info = parse_macho_cs_info(data)
    if info is None:
        return None
    return info["flags"], str(info["identifier"]), bytes(info["ent_xml_raw"])


def _sign_adhoc_file(root_dir: Path, target_bin: Path, bundle_id: str, ent_xml: bytes, td: Path) -> None:
    ent_file = td / f"{target_bin.name}.ent.plist"
    if ent_xml:
        ent_file.write_bytes(ent_xml)
    if os.uname().sysname == "Darwin":
        cs_cmd = ["codesign", "-f", "-s", "-", "--pagesize", "4096", "-i", bundle_id]
        if ent_xml:
            cs_cmd += ["--entitlements", str(ent_file)]
        cs_cmd.append(str(target_bin))
        subprocess.run(cs_cmd, check=True, capture_output=True)
    else:
        arch_dir = root_dir / f"tools/host_bin/linux-{os.uname().machine}"
        ldid_bin = next(
            (str(c) for c in (arch_dir / "ldid", root_dir / "tools/host_bin/linux-x86_64/ldid") if c.is_file()),
            shutil.which("ldid") or "ldid",
        )
        cs_cmd = [ldid_bin, "-Cadhoc", f"-I{bundle_id}"]
        cs_cmd.append(f"-S{ent_file}" if ent_xml else "-S")
        cs_cmd.extend(["-Hsha256", str(target_bin)])
        subprocess.run(cs_cmd, check=True, capture_output=True)


def apply_adhoc_sign_fix_ssh(host: str, pw: str, opts: list[str], root_dir: Path) -> str:
    ssh_run(host, pw, opts, "mount -uw / 2>/dev/null || true", timeout=20)
    fixed = 0
    checked = 0
    with tempfile.TemporaryDirectory(prefix="yg_adhoc_") as td_s:
        td = Path(td_s)
        for rpath, default_bid in ADHOC_SIGN_TARGETS:
            r_chk = ssh_run(host, pw, opts, f'[ -f "{rpath}" ]', timeout=15)
            if r_chk.returncode != 0:
                continue
            lf = td / f"{checked}_{Path(rpath).name}"
            scp_get(host, pw, opts, rpath, lf)
            checked += 1
            info = _parse_macho_cs_info(lf.read_bytes())
            if info is None:
                continue
            flags, ident, ent_xml = info
            if flags is not None and (flags & 0x2) != 0:
                continue
            bid = ident or default_bid
            _sign_adhoc_file(root_dir, lf, bid, ent_xml, td)
            scp_put(host, pw, opts, lf, f"{rpath}.new")
            r_mv = ssh_run(
                host,
                pw,
                opts,
                f'chmod 755 "{rpath}.new" && chown 0:0 "{rpath}.new" && mv -f "{rpath}.new" "{rpath}"',
                timeout=20,
            )
            if r_mv.returncode != 0:
                raise RuntimeError(f"Failed replacing {rpath}: {r_mv.stderr.strip()}")
            fixed += 1

    if fixed > 0:
        ssh_run(
            host,
            pw,
            opts,
            "rm -f /private/var/mobile/Containers/Data/InternalDaemon/*/Library/Caches/com.apple.LaunchServices-*.csstore "
            "/var/mobile/Containers/Data/Application/*/Library/Application\\ Support/PRBPosterExtensionDataStore/59/GalleryCache/*.plist 2>/dev/null || true; "
            "killall -9 lsd pkd PosterBoard 2>/dev/null || true; "
            "sync; sleep 2; "
            "killall -9 cfprefsd SpringBoard 2>/dev/null || true",
            timeout=45,
        )
        return f"Re-signed {fixed}/{checked} binary(s) with CS_ADHOC & rebuilt LaunchServices/PosterBoard cache"
    return f"All {checked} checked system binaries already have CS_ADHOC (no changes needed)"

def is_photos_poster_fix_installed_ssh(host: str, pw: str, opts: list[str]) -> bool:
    r = ssh_run(
        host,
        pw,
        opts,
        f'[ -f "{PHOTOS_POSTER_DYLIB}" ] && '
        f'[ -f "{PHOTOS_POSTER_BIN}" ] && '
        f'grep -ao "libn71m_photosposterfix.dylib" "{PHOTOS_POSTER_BIN}" 2>/dev/null | head -n 1 | grep -q "libn71m_photosposterfix.dylib"',
        timeout=15,
    )
    return r.returncode == 0

def apply_photos_poster_fix_ssh(
    host: str, pw: str, opts: list[str], root_dir: Path, dylib_path: Path
) -> str:
    if not dylib_path.is_file():
        raise RuntimeError(f"Missing Photos poster fix dylib: {dylib_path}")
    ssh_run(host, pw, opts, "mount -uw / 2>/dev/null || true; mkdir -p /usr/lib /usr/local/share/backups", timeout=20)
    scp_put(host, pw, opts, dylib_path, f"{PHOTOS_POSTER_DYLIB}.new")
    r_lib = ssh_run(
        host,
        pw,
        opts,
        f'chmod 755 "{PHOTOS_POSTER_DYLIB}.new" && '
        f'chown 0:0 "{PHOTOS_POSTER_DYLIB}.new" && '
        f'mv -f "{PHOTOS_POSTER_DYLIB}.new" "{PHOTOS_POSTER_DYLIB}"',
        timeout=20,
    )
    if r_lib.returncode != 0:
        raise RuntimeError(f"Failed installing {PHOTOS_POSTER_DYLIB}: {r_lib.stderr.strip()}")

    r_has = ssh_run(host, pw, opts, f'[ -f "{PHOTOS_POSTER_BIN}" ]', timeout=15)
    if r_has.returncode != 0:
        return "Installed libn71m_photosposterfix.dylib (PhotosPosterProvider binary not found on device)"

    r_ref = ssh_run(
        host,
        pw,
        opts,
        f'grep -ao "libn71m_photosposterfix.dylib" "{PHOTOS_POSTER_BIN}" 2>/dev/null | head -n 1',
        timeout=15,
    )
    injected = False
    if "libn71m_photosposterfix.dylib" not in r_ref.stdout:
        ssh_run(
            host,
            pw,
            opts,
            f'[ -f "{PHOTOS_POSTER_BAK}" ] || cp -p "{PHOTOS_POSTER_BIN}" "{PHOTOS_POSTER_BAK}"',
            timeout=20,
        )
        with tempfile.TemporaryDirectory(prefix="yg_pp_") as td_s:
            td = Path(td_s)
            bin_in = td / "PhotosPosterProvider"
            bin_out = td / "PhotosPosterProvider.patched"
            scp_get(host, pw, opts, PHOTOS_POSTER_BIN, bin_in)
            inject_dylib(str(bin_in), PHOTOS_POSTER_DYLIB, str(bin_out), weak=True)
            _sign_injected_macho(root_dir, bin_in, bin_out, PHOTOS_POSTER_BID, td)
            scp_put(host, pw, opts, bin_out, f"{PHOTOS_POSTER_BIN}.new")
        r_mv = ssh_run(
            host,
            pw,
            opts,
            f'chmod 755 "{PHOTOS_POSTER_BIN}.new" && '
            f'chown 0:0 "{PHOTOS_POSTER_BIN}.new" && '
            f'mv -f "{PHOTOS_POSTER_BIN}.new" "{PHOTOS_POSTER_BIN}"',
            timeout=20,
        )
        if r_mv.returncode != 0:
            raise RuntimeError(f"Failed replacing PhotosPosterProvider: {r_mv.stderr.strip()}")
        injected = True

    ssh_run(host, pw, opts, "killall -9 PhotosPosterProvider PosterBoard 2>/dev/null || true; sync", timeout=20)
    if injected:
        return f"Installed {PHOTOS_POSTER_DYLIB} & weak-injected PhotosPosterProvider (backup at {PHOTOS_POSTER_BAK})"
    return f"Updated {PHOTOS_POSTER_DYLIB} (PhotosPosterProvider already weak-injected)"

def is_posterboard_alpha_fix_installed_ssh(host: str, pw: str, opts: list[str]) -> bool:
    r = ssh_run(
        host,
        pw,
        opts,
        f'[ -f "{POSTERBOARD_DYLIB}" ] && '
        f'[ -f "{POSTERBOARD_BIN}" ] && '
        f'grep -ao "libn71m_posterfix.dylib" "{POSTERBOARD_BIN}" 2>/dev/null | head -n 1 | grep -q "libn71m_posterfix.dylib"',
        timeout=15,
    )
    return r.returncode == 0

def apply_posterboard_alpha_fix_ssh(
    host: str, pw: str, opts: list[str], root_dir: Path, dylib_path: Path
) -> str:
    if not dylib_path.is_file():
        raise RuntimeError(f"Missing PosterBoard alpha fix dylib: {dylib_path}")
    ssh_run(host, pw, opts, "mount -uw / 2>/dev/null || true; mkdir -p /usr/lib /usr/local/share/backups", timeout=20)
    scp_put(host, pw, opts, dylib_path, f"{POSTERBOARD_DYLIB}.new")
    r_lib = ssh_run(
        host,
        pw,
        opts,
        f'chmod 755 "{POSTERBOARD_DYLIB}.new" && '
        f'chown 0:0 "{POSTERBOARD_DYLIB}.new" && '
        f'mv -f "{POSTERBOARD_DYLIB}.new" "{POSTERBOARD_DYLIB}"',
        timeout=20,
    )
    if r_lib.returncode != 0:
        raise RuntimeError(f"Failed installing {POSTERBOARD_DYLIB}: {r_lib.stderr.strip()}")

    r_has = ssh_run(host, pw, opts, f'[ -f "{POSTERBOARD_BIN}" ]', timeout=15)
    if r_has.returncode != 0:
        return "Installed libn71m_posterfix.dylib (PosterBoard binary not found on device)"

    r_ref = ssh_run(
        host,
        pw,
        opts,
        f'grep -ao "libn71m_posterfix.dylib" "{POSTERBOARD_BIN}" 2>/dev/null | head -n 1',
        timeout=15,
    )
    injected = False
    if "libn71m_posterfix.dylib" not in r_ref.stdout:
        ssh_run(
            host,
            pw,
            opts,
            f'[ -f "{POSTERBOARD_BAK}" ] || cp -p "{POSTERBOARD_BIN}" "{POSTERBOARD_BAK}"',
            timeout=20,
        )
        with tempfile.TemporaryDirectory(prefix="yg_pb_") as td_s:
            td = Path(td_s)
            bin_in = td / "PosterBoard"
            bin_out = td / "PosterBoard.patched"
            scp_get(host, pw, opts, POSTERBOARD_BIN, bin_in)
            inject_dylib(str(bin_in), POSTERBOARD_DYLIB, str(bin_out), weak=True)
            _sign_injected_macho(root_dir, bin_in, bin_out, POSTERBOARD_BID, td)
            scp_put(host, pw, opts, bin_out, f"{POSTERBOARD_BIN}.new")
        r_mv = ssh_run(
            host,
            pw,
            opts,
            f'chmod 755 "{POSTERBOARD_BIN}.new" && '
            f'chown 0:0 "{POSTERBOARD_BIN}.new" && '
            f'mv -f "{POSTERBOARD_BIN}.new" "{POSTERBOARD_BIN}"',
            timeout=20,
        )
        if r_mv.returncode != 0:
            raise RuntimeError(f"Failed replacing PosterBoard: {r_mv.stderr.strip()}")
        injected = True

    ssh_run(
        host,
        pw,
        opts,
        'find /var/mobile/Containers/Data/Application \\( -name "*FLOATING_LAYER*.atx" -o -name "*floatingLayerOnly*.atx" \\) -delete 2>/dev/null || true; '
        'killall -9 PosterBoard CollectionsPoster PhotosPosterProvider 2>/dev/null || true; sync',
        timeout=25,
    )
    if injected:
        return f"Installed {POSTERBOARD_DYLIB} & weak-injected PosterBoard (backup at {POSTERBOARD_BAK})"
    return f"Updated {POSTERBOARD_DYLIB} & refreshed floating-layer snapshots (PosterBoard already weak-injected)"

NOTES_DYLIB = "/usr/lib/libn71m_notesfix.dylib"
NOTES_BID = "com.apple.mobilenotes"

def apply_notes_fix_ssh(
    host: str, pw: str, opts: list[str], root_dir: Path, dylib_path: Path
) -> str:
    ssh_run(host, pw, opts, "mount -uw / 2>/dev/null || true; mkdir -p /usr/lib /usr/local/share/backups", timeout=20)
    if dylib_path.is_file():
        scp_put(host, pw, opts, dylib_path, f"{NOTES_DYLIB}.new")
        r_lib = ssh_run(
            host,
            pw,
            opts,
            f'chmod 755 "{NOTES_DYLIB}.new" && chown 0:0 "{NOTES_DYLIB}.new" && mv -f "{NOTES_DYLIB}.new" "{NOTES_DYLIB}"',
            timeout=20,
        )
        if r_lib.returncode != 0:
            raise RuntimeError(f"Failed installing {NOTES_DYLIB}: {r_lib.stderr.strip()}")
    else:
        r_chk = ssh_run(host, pw, opts, f'[ -f "{NOTES_DYLIB}" ]', timeout=15)
        if r_chk.returncode != 0:
            raise RuntimeError(f"Missing Notes fix dylib locally ({dylib_path}) and on device ({NOTES_DYLIB})")

    r_bins = ssh_run(
        host,
        pw,
        opts,
        'for b in /Applications/MobileNotes.app/MobileNotes /private/var/containers/Bundle/Application/*/MobileNotes.app/MobileNotes; do '
        '[ -f "$b" ] && echo "$b"; done',
        timeout=15,
    )
    bins = [ln.strip() for ln in r_bins.stdout.splitlines() if ln.strip()]
    if not bins:
        return "Installed libn71m_notesfix.dylib (MobileNotes.app not present on device)"

    ssh_run(host, pw, opts, "killall -9 MobileNotes 2>/dev/null || true", timeout=15)
    patched_cnt = 0
    for rbin in bins:
        r_ref = ssh_run(
            host,
            pw,
            opts,
            f'grep -ao "libn71m_notesfix.dylib" "{rbin}" 2>/dev/null | head -n 1',
            timeout=15,
        )
        bak_path = "/usr/local/share/backups/MobileNotes.orig" if rbin.startswith("/Applications/") else "/usr/local/share/backups/MobileNotes.container.orig"
        owner_spec = "0:0" if rbin.startswith("/Applications/") else "_installd:_installd"
        if "libn71m_notesfix.dylib" not in r_ref.stdout:
            ssh_run(host, pw, opts, f'[ -f "{bak_path}" ] || cp -p "{rbin}" "{bak_path}"', timeout=20)
            with tempfile.TemporaryDirectory(prefix="yg_notes_") as td_s:
                td = Path(td_s)
                bin_in = td / "MobileNotes"
                bin_out = td / "MobileNotes.patched"
                scp_get(host, pw, opts, rbin, bin_in)
                inject_dylib(str(bin_in), NOTES_DYLIB, str(bin_out), weak=True)
                _sign_injected_macho(root_dir, bin_in, bin_out, NOTES_BID, td)
                scp_put(host, pw, opts, bin_out, f"{rbin}.new")
            r_mv = ssh_run(
                host,
                pw,
                opts,
                f'chmod 755 "{rbin}.new" && chown {owner_spec} "{rbin}.new" && mv -f "{rbin}.new" "{rbin}"',
                timeout=20,
            )
            if r_mv.returncode != 0:
                raise RuntimeError(f"Failed replacing {rbin}: {r_mv.stderr.strip()}")
            patched_cnt += 1

    ssh_run(host, pw, opts, "killall -9 MobileNotes 2>/dev/null || true; sync", timeout=15)
    if patched_cnt > 0:
        return f"Patched {patched_cnt}/{len(bins)} MobileNotes binary(s) with weak libn71m_notesfix.dylib"
    return f"All {len(bins)} MobileNotes binary(s) already weak-injected with libn71m_notesfix.dylib"

def _inspect_remote_carrier_trees_ssh(host: str, pw: str, opts: list[str]) -> dict[str, object]:
    cmd = (
        'CB="/System/Library/Carrier Bundles/iPhone"; '
        'CN="/System/Library/CountryBundles/iPhone"; '
        'CB_TYPE=missing; [ -L "$CB" ] && CB_TYPE=symlink || { [ -d "$CB" ] && CB_TYPE=dir; }; '
        'CN_TYPE=missing; [ -L "$CN" ] && CN_TYPE=symlink || { [ -d "$CN" ] && CN_TYPE=dir; }; '
        'CN_TGT=""; [ -L "$CN" ] && CN_TGT=$(readlink "$CN" 2>/dev/null || true); '
        'CB_N=0; [ "$CB_TYPE" = dir ] && CB_N=$(find "$CB" -maxdepth 3 -type f '
        '  \\( -name "overrides_N66*" -o -name "overrides_n66*" -o -name "overrides_N71*" -o -name "overrides_n71*" \\) '
        '  2>/dev/null | wc -l | tr -d " "); '
        'CN_N=0; [ "$CN_TYPE" = dir ] && CN_N=$(find "$CN" -maxdepth 3 -type f '
        '  \\( -name "overrides_N66*" -o -name "overrides_n66*" -o -name "overrides_N71*" -o -name "overrides_n71*" \\) '
        '  2>/dev/null | wc -l | tr -d " "); '
        'echo "CB_TYPE=$CB_TYPE CB_N=$CB_N CN_TYPE=$CN_TYPE CN_N=$CN_N CN_TGT=$CN_TGT"'
    )
    r = ssh_run(host, pw, opts, cmd, timeout=20)
    out = r.stdout.strip()
    def _val(key: str, default: str = "") -> str:
        m = re.search(rf"\b{key}=([^\s]*)", out)
        return m.group(1) if m else default
    cb_type = _val("CB_TYPE", "unknown")
    cn_type = _val("CN_TYPE", "unknown")
    cn_tgt = _val("CN_TGT", "")
    cb_n = int(_val("CB_N", "0") or 0)
    cn_n = int(_val("CN_N", "0") or 0)
    if cb_type != "dir" or cn_type != "dir":
        status = f"invalid(cb={cb_type},cn={cn_type}{'->' + cn_tgt if cn_tgt else ''})"
    elif cb_n > 0:
        status = f"needs_review(carrier_n_overrides={cb_n})"
    else:
        status = "ok_clean_donor_shape"
    return {
        "carrier_tree_status": status,
        "carrier_n_overrides": cb_n,
        "country_n_overrides": cn_n,
    }


def _is_clean_stock_commcenter(data: bytes) -> bool:
    """Best-effort structural provenance check for stock 20H392 CommCenter.

    NOTE: Without a pinned Apple CDHash manifest, this checks load commands,
    signing ID, XML/DER entitlement structure, and coretelephony/CommCenter markers.
    """
    if len(data) < 32 or struct.unpack_from("<I", data, 0)[0] != 0xFEEDFACF:
        return False
    ncmds, sizeofcmds = struct.unpack_from("<II", data, 16)
    cmds_end = 32 + sizeofcmds
    if sizeofcmds < 8 or cmds_end > len(data):
        return False
    if b"libn71m_bbvoice" in data[32:cmds_end]:
        return False
    info = parse_macho_cs_info(data)
    if info is None:
        return False
    ent = info["ent_plist"]
    if not isinstance(ent, dict):
        return False
    app_id = ent.get("application-identifier")
    profiles = ent.get("seatbelt-profiles")
    return (
        info["identifier"] == COMMCENTER_BID
        and bool(info["ent_xml_raw"])
        and bool(info["has_der_ent"])
        and app_id == COMMCENTER_BID
        and isinstance(profiles, list)
        and "CommCenter" in profiles
    )


def _remote_file_sha256_ssh(host: str, pw: str, opts: list[str], remote_path: str) -> str:
    r = ssh_run(
        host,
        pw,
        opts,
        f'OUT=""; '
        f'if command -v sha256sum >/dev/null 2>&1; then OUT=$(sha256sum "{remote_path}" 2>/dev/null || true); '
        f'elif command -v shasum >/dev/null 2>&1; then OUT=$(shasum -a 256 "{remote_path}" 2>/dev/null || true); '
        f'fi; '
        f'set -- $OUT; echo "${{1:-}}"',
        timeout=15,
    )
    val = r.stdout.strip().lower()
    return val if re.fullmatch(r"[0-9a-f]{64}", val) else ""


def is_bbvoice_fix_installed_ssh(
    host: str,
    pw: str,
    opts: list[str],
    manifest: dict | None = None,
    local_dylib: Path | None = None,
) -> bool:
    if manifest is None or local_dylib is None or not local_dylib.is_file():
        return False
    entry = (manifest.get("patches") or {}).get("bbvoice_fix")
    if not isinstance(entry, dict):
        return False
    if entry.get("commcenter_id") != COMMCENTER_BID or entry.get("entitlements_verified") is not True:
        return False
    want_sha = sha256_bytes(local_dylib.read_bytes())
    if entry.get("binary_sha256") != want_sha:
        return False
    r = ssh_run(
        host,
        pw,
        opts,
        f'[ -f "{BBVOICE_DYLIB}" ] && [ -f "{COMMCENTER_BIN}" ] && '
        f'grep -ao "libn71m_bbvoice.dylib" "{COMMCENTER_BIN}" 2>/dev/null | head -n 1 | grep -q "libn71m_bbvoice.dylib"',
        timeout=15,
    )
    if r.returncode != 0:
        return False
    remote_sha = _remote_file_sha256_ssh(host, pw, opts, BBVOICE_DYLIB)
    if not remote_sha or remote_sha != want_sha:
        return False
    return True


def apply_bbvoice_fix_ssh(
    host: str, pw: str, opts: list[str], root_dir: Path, dylib_path: Path
) -> tuple[str, dict[str, object]]:
    if not dylib_path.is_file():
        raise RuntimeError(f"Missing baseband voice/LTE fix dylib: {dylib_path}")
    dylib_sha = sha256_bytes(dylib_path.read_bytes())
    ssh_run(host, pw, opts, "mount -uw / 2>/dev/null || true; mkdir -p /usr/lib /usr/local/share/backups", timeout=20)

    r_ref = ssh_run(
        host,
        pw,
        opts,
        f'grep -Eao "libn71m_bbvoice(_test)?\\.dylib" "{COMMCENTER_BIN}" 2>/dev/null | tr "\\n" " "',
        timeout=15,
    )
    refs = r_ref.stdout
    needs_inject = ("libn71m_bbvoice.dylib" not in refs) or ("libn71m_bbvoice_test.dylib" in refs)
    injected = False
    resigned = False
    actual_cc_id = ""
    with tempfile.TemporaryDirectory(prefix="yg_bbv_") as td_s:
        td = Path(td_s)
        cur_bin = td / "CommCenter.cur"
        scp_get(host, pw, opts, COMMCENTER_BIN, cur_bin)
        cur_bytes = cur_bin.read_bytes()
        cur_info = parse_macho_cs_info(cur_bytes)
        if cur_info is None:
            raise RuntimeError("Could not parse CommCenter code signature (malformed or missing)")
        actual_cc_id = str(cur_info["identifier"])
        needs_resign = (
            actual_cc_id != COMMCENTER_BID
            or not cur_info["adhoc"]
            or not cur_info["ent_xml_raw"]
            or not isinstance(cur_info["ent_plist"], dict)
            or not cur_info["has_der_ent"]
        )

        # Validate backup and sign replacement BEFORE mutating live dylib or CommCenter.
        bin_out: Path | None = None
        create_backup_from_live = False
        if needs_inject or needs_resign:
            bin_in = td / "CommCenter"
            bin_out = td / "CommCenter.patched"
            if needs_inject:
                r_has_bak = ssh_run(host, pw, opts, f'[ -f "{COMMCENTER_BAK}" ]', timeout=15)
                if r_has_bak.returncode == 0:
                    scp_get(host, pw, opts, COMMCENTER_BAK, bin_in)
                    if not _is_clean_stock_commcenter(bin_in.read_bytes()):
                        raise RuntimeError(
                            f"Refusing to trust contaminated or invalid backup {COMMCENTER_BAK}"
                        )
                else:
                    if not _is_clean_stock_commcenter(cur_bytes):
                        raise RuntimeError(
                            f"Missing {COMMCENTER_BAK} and live CommCenter is not clean stock {COMMCENTER_BID}"
                        )
                    shutil.copy2(cur_bin, bin_in)
                    create_backup_from_live = True
                inject_dylib(str(bin_in), BBVOICE_DYLIB, str(bin_out), weak=True)
                injected = True
            else:
                shutil.copy2(cur_bin, bin_in)
                shutil.copy2(cur_bin, bin_out)
                resigned = True
            _sign_injected_macho(
                root_dir,
                bin_in,
                bin_out,
                COMMCENTER_BID,
                td,
                require_entitlements=True,
            )
            actual_cc_id = COMMCENTER_BID
        else:
            verify_signed_macho(
                cur_bin,
                COMMCENTER_BID,
                require_entitlements=True,
                require_adhoc=True,
            )

        # All validation/signing passed — now stage backup (if needed), dylib, and CommCenter.
        if create_backup_from_live:
            r_bak = ssh_run(host, pw, opts, f'cp -p "{COMMCENTER_BIN}" "{COMMCENTER_BAK}"', timeout=20)
            if r_bak.returncode != 0:
                raise RuntimeError(f"Failed creating backup {COMMCENTER_BAK}: {r_bak.stderr.strip()}")
        scp_put(host, pw, opts, dylib_path, f"{BBVOICE_DYLIB}.new")
        r_lib = ssh_run(
            host,
            pw,
            opts,
            f'chmod 755 "{BBVOICE_DYLIB}.new" && chown 0:0 "{BBVOICE_DYLIB}.new" && mv -f "{BBVOICE_DYLIB}.new" "{BBVOICE_DYLIB}"',
            timeout=20,
        )
        if r_lib.returncode != 0:
            raise RuntimeError(f"Failed installing {BBVOICE_DYLIB}: {r_lib.stderr.strip()}")
        if bin_out is not None:
            scp_put(host, pw, opts, bin_out, f"{COMMCENTER_BIN}.new")
            r_mv = ssh_run(
                host,
                pw,
                opts,
                f'chmod 755 "{COMMCENTER_BIN}.new" && chown 0:0 "{COMMCENTER_BIN}.new" && mv -f "{COMMCENTER_BIN}.new" "{COMMCENTER_BIN}"',
                timeout=20,
            )
            if r_mv.returncode != 0:
                raise RuntimeError(f"Failed replacing CommCenter: {r_mv.stderr.strip()}")

    ssh_run(
        host,
        pw,
        opts,
        'rm -f /usr/lib/libn71m_bbvoice_test.dylib 2>/dev/null || true; '
        'killall -9 CommCenter 2>/dev/null || true; sync',
        timeout=30,
    )
    tree_info = _inspect_remote_carrier_trees_ssh(host, pw, opts)
    meta: dict[str, object] = {
        "binary_sha256": dylib_sha,
        "commcenter_id": actual_cc_id,
        "entitlements_verified": True,
        "status": "installed_unverified",
        **tree_info,
    }
    cb_n = int(tree_info["carrier_n_overrides"])
    warn_suffix = ""
    if cb_n > 0:
        warn_suffix = f"; WARNING: {cb_n} legacy N66/N71 override file(s) present in Carrier Bundles/iPhone (not blindly deleted)"
    if injected:
        msg = (
            f"Installed {BBVOICE_DYLIB} (sha256={dylib_sha[:12]}), weak-injected & verified CommCenter "
            f"id={actual_cc_id}; carrier_tree={tree_info['carrier_tree_status']}{warn_suffix}"
        )
    elif resigned:
        msg = (
            f"Updated {BBVOICE_DYLIB} (sha256={dylib_sha[:12]}), re-signed & verified CommCenter "
            f"id={actual_cc_id}; carrier_tree={tree_info['carrier_tree_status']}{warn_suffix}"
        )
    else:
        msg = (
            f"Updated {BBVOICE_DYLIB} (sha256={dylib_sha[:12]}), CommCenter verified "
            f"id={actual_cc_id}; carrier_tree={tree_info['carrier_tree_status']}{warn_suffix}"
        )
    return msg, meta


def is_vp_audio_fix_installed_ssh(host: str, pw: str, opts: list[str]) -> bool:
    r = ssh_run(
        host,
        pw,
        opts,
        f'[ -f "{VPFIX_DYLIB}" ] && [ -f "{MEDIASERVERD_BIN}" ] && '
        f'grep -ao "libn71m_vpfix.dylib" "{MEDIASERVERD_BIN}" 2>/dev/null | head -n 1 | grep -q "libn71m_vpfix.dylib" && '
        f'(ls /Library/Audio/Tunings/N71/VPV4/d20-* >/dev/null 2>&1 || ls /Library/Audio/Tunings/N66/VPV4/d20-* >/dev/null 2>&1)',
        timeout=15,
    )
    return r.returncode == 0


def apply_vp_audio_fix_ssh(
    host: str, pw: str, opts: list[str], root_dir: Path, dylib_path: Path
) -> str:
    if not dylib_path.is_file():
        raise RuntimeError(f"Missing VoiceProcessorV4 fix dylib: {dylib_path}")
    ssh_run(host, pw, opts, "mount -uw / 2>/dev/null || true; mkdir -p /usr/lib /usr/local/share/backups", timeout=20)
    scp_put(host, pw, opts, dylib_path, f"{VPFIX_DYLIB}.new")
    r_lib = ssh_run(
        host,
        pw,
        opts,
        f'chmod 755 "{VPFIX_DYLIB}.new" && chown 0:0 "{VPFIX_DYLIB}.new" && mv -f "{VPFIX_DYLIB}.new" "{VPFIX_DYLIB}"',
        timeout=20,
    )
    if r_lib.returncode != 0:
        raise RuntimeError(f"Failed installing {VPFIX_DYLIB}: {r_lib.stderr.strip()}")

    r_ref = ssh_run(
        host,
        pw,
        opts,
        f'grep -Eao "libn71m_vp(fix|_test)\\.dylib" "{MEDIASERVERD_BIN}" 2>/dev/null | tr "\\n" " "',
        timeout=15,
    )
    refs = r_ref.stdout
    needs_inject = ("libn71m_vpfix.dylib" not in refs) or ("libn71m_vp_test.dylib" in refs)
    injected = False
    if needs_inject:
        ssh_run(
            host,
            pw,
            opts,
            f'[ -f "{MEDIASERVERD_BAK}" ] || cp -p "{MEDIASERVERD_BIN}" "{MEDIASERVERD_BAK}"',
            timeout=20,
        )
        with tempfile.TemporaryDirectory(prefix="yg_vp_") as td_s:
            td = Path(td_s)
            bin_in = td / "mediaserverd"
            bin_out = td / "mediaserverd.patched"
            scp_get(host, pw, opts, MEDIASERVERD_BAK, bin_in)
            inject_dylib(str(bin_in), VPFIX_DYLIB, str(bin_out), weak=True)
            _sign_injected_macho(root_dir, bin_in, bin_out, MEDIASERVERD_BID, td)
            scp_put(host, pw, opts, bin_out, f"{MEDIASERVERD_BIN}.new")
        r_mv = ssh_run(
            host,
            pw,
            opts,
            f'chmod 755 "{MEDIASERVERD_BIN}.new" && chown 0:0 "{MEDIASERVERD_BIN}.new" && mv -f "{MEDIASERVERD_BIN}.new" "{MEDIASERVERD_BIN}"',
            timeout=20,
        )
        if r_mv.returncode != 0:
            raise RuntimeError(f"Failed replacing mediaserverd: {r_mv.stderr.strip()}")
        injected = True

    d20_total = 0
    for tun_board, tun_low in (("N71", "n71"), ("N66", "n66")):
        r_has = ssh_run(host, pw, opts, f'[ -d "/Library/Audio/Tunings/{tun_board}" ] && [ ! -L "/Library/Audio/Tunings/{tun_board}" ]', timeout=15)
        if r_has.returncode != 0:
            continue
        with tempfile.TemporaryDirectory(prefix=f"yg_tun_{tun_low}_") as td_s:
            td = Path(td_s)
            src_tgz = td / "src.tgz"
            dst_tgz = td / "d20.tgz"
            r_pack = ssh_run(
                host,
                pw,
                opts,
                'rm -f /tmp/yg_tun_src.tgz && '
                f'tar -czf /tmp/yg_tun_src.tgz -C "/Library/Audio/Tunings/{tun_board}" VPV4 AU 2>/dev/null || '
                f'tar -czf /tmp/yg_tun_src.tgz -C "/Library/Audio/Tunings/{tun_board}" VPV4',
                timeout=30,
            )
            if r_pack.returncode == 0:
                scp_get(host, pw, opts, "/tmp/yg_tun_src.tgz", src_tgz)
                ssh_run(host, pw, opts, "rm -f /tmp/yg_tun_src.tgz", timeout=15)
                stage = td / tun_board
                stage.mkdir(parents=True, exist_ok=True)
                subprocess.run(["tar", "-xzf", str(src_tgz), "-C", str(stage)], check=True)
                for sub in ("VPV4", "AU"):
                    sd = stage / sub
                    if sd.is_dir():
                        for p in sd.glob("d20-*"):
                            p.unlink(missing_ok=True)
                cnt = generate_d20_tunings(stage, tun_low)
                if cnt > 0:
                    d20_stage = td / "d20_out"
                    for sub in ("VPV4", "AU"):
                        sd = stage / sub
                        if not sd.is_dir():
                            continue
                        out_sd = d20_stage / sub
                        for p in sd.glob("d20-*"):
                            out_sd.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(p, out_sd / p.name)
                    env = os.environ.copy()
                    env["COPYFILE_DISABLE"] = "1"
                    subprocess.run(["tar", "-czf", str(dst_tgz), "-C", str(d20_stage), "."], check=True, env=env)
                    scp_put(host, pw, opts, dst_tgz, "/tmp/yg_tun_d20.tgz")
                    ssh_run(
                        host,
                        pw,
                        opts,
                        f'rm -f "/Library/Audio/Tunings/{tun_board}/VPV4"/d20-* "/Library/Audio/Tunings/{tun_board}/AU"/d20-* 2>/dev/null || true; '
                        f'tar -xzf /tmp/yg_tun_d20.tgz -C "/Library/Audio/Tunings/{tun_board}" && '
                        'rm -f /tmp/yg_tun_d20.tgz && '
                        f'chown -R 0:0 "/Library/Audio/Tunings/{tun_board}/VPV4"/d20-* "/Library/Audio/Tunings/{tun_board}/AU"/d20-* 2>/dev/null || true; '
                        f'chmod 644 "/Library/Audio/Tunings/{tun_board}/VPV4"/d20-* "/Library/Audio/Tunings/{tun_board}/AU"/d20-* 2>/dev/null || true',
                        timeout=30,
                    )
                    d20_total += cnt

    ssh_run(host, pw, opts, "rm -f /usr/lib/libn71m_vp_test.dylib /tmp/n71_vp_test.log 2>/dev/null || true; killall -9 mediaserverd 2>/dev/null || true; sync", timeout=20)
    if injected:
        return f"Installed {VPFIX_DYLIB}, weak-injected mediaserverd & generated {d20_total} d20-* VPV4/AU binary plist(s)"
    return f"Updated {VPFIX_DYLIB} & refreshed {d20_total} d20-* VPV4/AU binary plist(s) (mediaserverd already weak-injected)"


def is_siri_mic_fix_installed_ssh(host: str, pw: str, opts: list[str], board: str = "") -> bool:
    r = ssh_run(
        host,
        pw,
        opts,
        f'dd if="{VIRTUALAUDIO_BIN}" bs=1 skip=1854376 count=4 2>/dev/null | od -An -tx1 | tr -d " \\n"',
        timeout=15,
    )
    if not (r.returncode == 0 and r.stdout.strip().lower() == "64015f7a"):
        return False
    if board.startswith("n66"):
        r2 = ssh_run(
            host,
            pw,
            opts,
            f'printf "%s:%s" '
            f'"$(dd if="{VIRTUALAUDIO_BIN}" bs=1 skip=4820164 count=2 2>/dev/null | od -An -tx1 | tr -d " \\n")" '
            f'"$(dd if="{VIRTUALAUDIO_BIN}" bs=1 skip=991436 count=4 2>/dev/null | od -An -tx1 | tr -d " \\n")"',
            timeout=15,
        )
        return r2.returncode == 0 and r2.stdout.strip().lower() == "f903:1fb00171"
    return True


def apply_siri_mic_fix_ssh(
    host: str, pw: str, opts: list[str], root_dir: Path, board: str = ""
) -> str:
    ssh_run(
        host,
        pw,
        opts,
        f'mount -uw / 2>/dev/null || true; mkdir -p /usr/local/share/backups; '
        f'[ -f "{VIRTUALAUDIO_BAK}" ] || cp -p "{VIRTUALAUDIO_BIN}" "{VIRTUALAUDIO_BAK}"',
        timeout=20,
    )
    with tempfile.TemporaryDirectory(prefix="yg_va_vspd_") as td_s:
        td = Path(td_s)
        va_orig = td / "VirtualAudio.orig"
        va_out = td / "VirtualAudio.patched"
        scp_get(host, pw, opts, VIRTUALAUDIO_BAK, va_orig)
        shutil.copy2(va_orig, va_out)
        changed = patch_virtualaudio_vspd(va_out)
        if board.startswith("n66"):
            changed = patch_virtualaudio_n66_audio(va_out) or changed
        _sign_injected_macho(root_dir, va_orig, va_out, VIRTUALAUDIO_BID, td)
        scp_put(host, pw, opts, va_out, f"{VIRTUALAUDIO_BIN}.new")
    r_mv = ssh_run(
        host,
        pw,
        opts,
        f'chmod 755 "{VIRTUALAUDIO_BIN}.new" && chown 0:0 "{VIRTUALAUDIO_BIN}.new" && '
        f'mv -f "{VIRTUALAUDIO_BIN}.new" "{VIRTUALAUDIO_BIN}" && '
        f'killall -9 mediaserverd 2>/dev/null || true; sync',
        timeout=25,
    )
    if r_mv.returncode != 0:
        raise RuntimeError(f"Failed replacing VirtualAudio: {r_mv.stderr.strip()}")
    if board.startswith("n66"):
        return "Patched VirtualAudio.plugin (vspd + N66 call audio, mic, routing, EANC & haptics) & restarted mediaserverd"
    if changed:
        return "Patched VirtualAudio.plugin (vspd CS42L71 mic power enabled) & restarted mediaserverd"
    return "Verified VirtualAudio.plugin vspd mic-power patch & restarted mediaserverd"


def apply_jetsam_stability_ssh(host: str, pw: str, opts: list[str]) -> str:
    ssh_run(host, pw, opts, "mount -uw / 2>/dev/null || true; mkdir -p /usr/local/share/backups", timeout=20)
    r_ls = ssh_run(
        host,
        pw,
        opts,
        'for m in N71 N71m N66 N66m; do '
        'p="/System/Library/LaunchDaemons/com.apple.jetsamproperties.${m}.plist"; '
        '[ -f "$p" ] && echo "$p"; done',
        timeout=15,
    )
    paths = [ln.strip() for ln in r_ls.stdout.splitlines() if ln.strip()]
    if not paths:
        return "No N71/N71m/N66/N66m jetsamproperties plists found on device"
    updated_files = 0
    total_fields = 0
    with tempfile.TemporaryDirectory(prefix="yg_jet_") as td_s:
        td = Path(td_s)
        for rp in paths:
            bn = Path(rp).name
            bak = f"/usr/local/share/backups/{bn}.orig"
            ssh_run(host, pw, opts, f'[ -f "{bak}" ] || cp -p "{rp}" "{bak}"', timeout=15)
            lp = td / bn
            scp_get(host, pw, opts, rp, lp)
            c = patch_jetsam_file(lp)
            if c > 0:
                scp_put(host, pw, opts, lp, f"{rp}.new")
                r_mv = ssh_run(
                    host,
                    pw,
                    opts,
                    f'chmod 644 "{rp}.new" && chown 0:0 "{rp}.new" && mv -f "{rp}.new" "{rp}"',
                    timeout=15,
                )
                if r_mv.returncode != 0:
                    raise RuntimeError(f"Failed replacing {rp}: {r_mv.stderr.strip()}")
                updated_files += 1
                total_fields += c
    ssh_run(host, pw, opts, "sync", timeout=15)
    if updated_files > 0:
        return f"Updated {total_fields} Jetsam limit(s) across {updated_files} plist(s) (applies cleanly on next reboot)"
    return f"All {len(paths)} Jetsam plist(s) already have v4.0 2 GB RAM stability limits"

def apply_camera_video_fix_ssh(host: str, pw: str, opts: list[str]) -> str:
    from patch_cmcapture_plist import patch_camera_setup_plist
    ssh_run(host, pw, opts, "mount -uw / 2>/dev/null || true; mkdir -p /usr/local/share/backups", timeout=20)
    r_ls = ssh_run(
        host,
        pw,
        opts,
        'for m in N71 N71m N66 N66m; do '
        'p="/System/Library/PrivateFrameworks/CMCapture.framework/${m}/CameraSetup.plist"; '
        '[ -f "$p" ] && echo "$p"; done',
        timeout=15,
    )
    paths = [ln.strip() for ln in r_ls.stdout.splitlines() if ln.strip()]
    if not paths:
        return "No N71/N71m/N66/N66m CameraSetup.plist found on device"
    updated_files = 0
    with tempfile.TemporaryDirectory(prefix="yg_camvis_") as td_s:
        td = Path(td_s)
        for rp in paths:
            model = Path(rp).parent.name
            bak = f"/usr/local/share/backups/{model}_CameraSetup.plist.orig"
            ssh_run(host, pw, opts, f'[ -f "{bak}" ] || cp -p "{rp}" "{bak}"', timeout=15)
            lp = td / f"{model}_CameraSetup.plist"
            scp_get(host, pw, opts, rp, lp)
            if patch_camera_setup_plist(lp):
                scp_put(host, pw, opts, lp, f"{rp}.new")
                r_mv = ssh_run(
                    host,
                    pw,
                    opts,
                    f'chmod 644 "{rp}.new" && chown 0:0 "{rp}.new" && mv -f "{rp}.new" "{rp}"',
                    timeout=15,
                )
                if r_mv.returncode != 0:
                    raise RuntimeError(f"Failed replacing {rp}: {r_mv.stderr.strip()}")
                updated_files += 1
    if updated_files > 0:
        ssh_run(host, pw, opts, "killall -9 Camera mediaserverd 2>/dev/null || true; sync", timeout=20)
        return f"Enabled VideoStabilization v2 across {updated_files} CameraSetup plist(s)"
    return f"All {len(paths)} CameraSetup plist(s) already have VideoStabilization v2"

def restore_photos_poster_fix_ssh(host: str, pw: str, opts: list[str]) -> bool:
    ssh_run(host, pw, opts, "mount -uw / 2>/dev/null || true", timeout=20)
    r = ssh_run(
        host,
        pw,
        opts,
        f'if [ -f "{PHOTOS_POSTER_BAK}" ]; then '
        f'cp -p "{PHOTOS_POSTER_BAK}" "{PHOTOS_POSTER_BIN}.rest" && '
        f'chmod 755 "{PHOTOS_POSTER_BIN}.rest" && chown 0:0 "{PHOTOS_POSTER_BIN}.rest" && '
        f'mv -f "{PHOTOS_POSTER_BIN}.rest" "{PHOTOS_POSTER_BIN}" && '
        f'rm -f "{PHOTOS_POSTER_DYLIB}" && '
        f'killall -9 PhotosPosterProvider PosterBoard 2>/dev/null || true; '
        f'sync; echo RESTORED; fi',
        timeout=25,
    )
    return "RESTORED" in r.stdout

def restore_posterboard_alpha_fix_ssh(host: str, pw: str, opts: list[str]) -> bool:
    ssh_run(host, pw, opts, "mount -uw / 2>/dev/null || true", timeout=20)
    r = ssh_run(
        host,
        pw,
        opts,
        f'if [ -f "{POSTERBOARD_BAK}" ]; then '
        f'cp -p "{POSTERBOARD_BAK}" "{POSTERBOARD_BIN}.rest" && '
        f'chmod 755 "{POSTERBOARD_BIN}.rest" && chown 0:0 "{POSTERBOARD_BIN}.rest" && '
        f'mv -f "{POSTERBOARD_BIN}.rest" "{POSTERBOARD_BIN}" && '
        f'rm -f "{POSTERBOARD_DYLIB}" && '
        f'killall -9 PosterBoard CollectionsPoster 2>/dev/null || true; '
        f'sync; echo RESTORED; fi',
        timeout=25,
    )
    return "RESTORED" in r.stdout

def _find_16716_ipsws(root_dir: Path, ipsw_dir_arg: str = "") -> tuple[Path | None, Path | None]:
    search_dirs: list[Path] = []
    if ipsw_dir_arg:
        search_dirs.append(Path(ipsw_dir_arg))
    search_dirs.append(root_dir / "ipsw")
    mac_app_support = Path.home() / "Library/Application Support/yigitzra1n/ipsw"
    if mac_app_support not in search_dirs:
        search_dirs.append(mac_app_support)

    ip8: Path | None = None
    ipad: Path | None = None
    for d in search_dirs:
        if not d.is_dir():
            continue
        if ip8 is None:
            cands = sorted(p for p in d.glob("iPhone_4.7_P3_16.7.16_*.ipsw") if p.is_file() and not p.name.endswith(".part"))
            if cands:
                ip8 = cands[0]
        if ipad is None:
            cands = sorted(p for p in d.glob("iPad_64bit_TouchID_ASTC_16.7.16_*.ipsw") if p.is_file() and not p.name.endswith(".part"))
            if cands:
                ipad = cands[0]
        if ip8 and ipad:
            break
    return ip8, ipad


def apply_health_support_ssh(
    host: str,
    pw: str,
    opts: list[str],
    root_dir: Path,
    ipsw_dir_arg: str = "",
) -> tuple[bool, str]:
    ver = PATCH_VERSIONS["health_support"]
    cache_tgz = root_dir / "build/health_support_payload.tgz"
    cache_stamp = root_dir / f"build/.health_support_v{ver}.stamp"

    have_cache = (
        cache_tgz.is_file()
        and cache_tgz.stat().st_size > 5_000_000
        and cache_stamp.is_file()
        and cache_stamp.read_text(encoding="utf-8", errors="ignore").strip() == ver
    )
    if not have_cache:
        ip8_ipsw, ipad_ipsw = _find_16716_ipsws(root_dir, ipsw_dir_arg)
        if not ip8_ipsw or not ipad_ipsw:
            return (
                False,
                "skipped (iPhone 8 & iPad 5 16.7.16 IPSWs not found in ipsw/; keep both IPSWs and re-run 'yigitzra1n patch' to install Health.app support)",
            )
        builder = root_dir / "scripts/build_health_support.py"
        if not builder.is_file():
            return False, f"skipped (missing builder script: {builder})"
        print("  [*] Building standalone Health.app support payload from local 16.7.16 IPSWs (one-time)...")
        r_bld = subprocess.run(
            [
                sys.executable,
                str(builder),
                "--ip8-ipsw",
                str(ip8_ipsw),
                "--ipad-ipsw",
                str(ipad_ipsw),
                "--out-tgz",
                str(cache_tgz),
            ],
            check=False,
        )
        if r_bld.returncode != 0 or not cache_tgz.is_file():
            return False, f"builder exited with code {r_bld.returncode}"
        cache_stamp.parent.mkdir(parents=True, exist_ok=True)
        cache_stamp.write_text(f"{ver}\n", encoding="utf-8")

    remote_tgz = "/tmp/yigitz_health_support.tgz"
    scp_put(host, pw, opts, cache_tgz, remote_tgz)
    inst_cmd = f"""
    set -e
    mount -uw / 2>/dev/null || true
    mkdir -p /Library/LaunchDaemons /System/Library/Health/FeedItemPlugins /System/Library/Health/Plugins /System/Library/Health/Assets
    tar -xzf "{remote_tgz}" -C /
    rm -f "{remote_tgz}"
    chown -R 0:0 /System/Library/Health/FeedItemPlugins /System/Library/Health/Plugins/HealthAppPlugin.bundle /System/Library/Health/Assets/ActivitySharingAssets.bundle /Applications/CarPlaySettings.app /Applications/CarPlaySplashScreen.app /Applications/CarPlayWallpaper.app /System/Library/CoreServices/CarPlay.app /System/Library/CoreServices/CarPlayTemplateUIHost.app /System/Library/PreferenceBundles/CarKitSettings.bundle /System/Library/PrivateFrameworks/DashBoard.framework /private/var/MobileAsset/PreinstalledAssetsV2/InstallWithOs/com_apple_MobileAsset_CarExperienceAssets 2>/dev/null || true
    for pl in com.apple.healthappd.plist com.apple.CarPlayApp.plist com.apple.carkitd.plist; do
        chmod 644 "/Library/LaunchDaemons/$pl" "/System/Library/LaunchDaemons/$pl" 2>/dev/null || true
        chown 0:0 "/Library/LaunchDaemons/$pl" "/System/Library/LaunchDaemons/$pl" 2>/dev/null || true
    done
    chmod 755 /System/Library/PrivateFrameworks/HealthPluginHost.framework/healthappd /System/Library/PrivateFrameworks/HealthRecordServices.framework/healthrecordsd 2>/dev/null || true
    for pl in com.apple.healthappd.plist com.apple.CarPlayApp.plist com.apple.carkitd.plist; do
        if [ -f "/Library/LaunchDaemons/$pl" ]; then
            launchctl unload "/Library/LaunchDaemons/$pl" 2>/dev/null || true
            launchctl load -w "/Library/LaunchDaemons/$pl" 2>/dev/null || launchctl bootstrap system "/Library/LaunchDaemons/$pl" 2>/dev/null || true
        fi
    done
    killall -9 Health healthappd healthd carkitd CarPlay Preferences 2>/dev/null || true
    sync
    """
    r_inst = ssh_run(host, pw, opts, inst_cmd, timeout=90)
    if r_inst.returncode != 0:
        raise RuntimeError(f"Failed installing Health/CarPlay support on device: {r_inst.stderr.strip()}")
    return True, "installed standalone Health & CarPlay support (dylibs, resources, DashBoard, CarPlay apps & daemons)"


def _kc_payload_bytes(raw: bytes) -> bytes:
    pyimg4 = _require_pyimg4()
    im4p = None
    try:
        img = pyimg4.IMG4(raw)
        if getattr(img, "im4p", None) is not None:
            im4p = img.im4p
    except Exception:
        im4p = None
    if im4p is None:
        im4p = pyimg4.IM4P(raw)
    payload = im4p.payload
    comp = getattr(payload, "compression", None)
    if comp is not None and comp != pyimg4.Compression.NONE:
        payload.decompress()
    else:
        try:
            payload.decompress()
        except Exception:
            pass
    return bytes(payload.data)


def fetch_preboot_kc_sn2400_ssh(host: str, pw: str, opts: list[str], uuid: str) -> tuple[bool | None, bytes | None]:
    """Fetch active Preboot kernelcache once and check for AppleSN2400Charger."""
    kc_dst = f"/private/preboot/{uuid}/System/Library/Caches/com.apple.kernelcaches/kernelcache"
    try:
        with tempfile.TemporaryDirectory(prefix="yg_sn2400_chk_") as td_s:
            kc_p = Path(td_s) / "kernelcache.img4"
            scp_get(host, pw, opts, kc_dst, kc_p)
            raw = kc_p.read_bytes()
    except Exception as exc:
        print(f"  [!] Could not read active Preboot kernelcache for SN2400 check: {exc}")
        return None, None
    try:
        dec = _kc_payload_bytes(raw)
        return (b"com.apple.driver.AppleSN2400Charger" in dec), raw
    except Exception as exc:
        print(f"  [!] Could not parse active Preboot kernelcache for SN2400 check: {exc}")
        return None, raw


def preboot_kc_has_sn2400_ssh(host: str, pw: str, opts: list[str], uuid: str) -> bool | None:
    has_sn, _raw = fetch_preboot_kc_sn2400_ssh(host, pw, opts, uuid)
    return has_sn


def check_device_needs_kernel(args: argparse.Namespace) -> int:
    try:
        with usb_ssh.open_usb_ssh(host=args.host, explicit_port=args.port, wait_tries=15) as (host, _port, pw, opts):
            manifest, exists = read_patch_manifest_ssh(host, pw, opts)
            if not exists:
                return 1
            need, cur, target = needs_patch(manifest, "pmu_kernel_dt", force=False)
            if need:
                print(f"[*] Device pmu_kernel_dt needs update ({cur or 'none'} -> v{target}).")
                return 1
            try:
                uuid, _board = detect_device_info(host, pw, opts)
                has_sn = preboot_kc_has_sn2400_ssh(host, pw, opts, uuid)
                if has_sn is False:
                    print("[*] Active Preboot kernelcache is missing AppleSN2400Charger — scheduling PMU kernel rebuild.")
                    return 1
                if has_sn is None:
                    print("[!] Could not verify AppleSN2400Charger in active Preboot kernelcache; proceeding with kernel check.")
                    return 1
            except Exception as exc:
                print(f"[!] SN2400 preflight check failed ({exc}); proceeding with kernel check.")
                return 1
            print(f"[=] Device patches.json already has pmu_kernel_dt v{cur} (target v{target}); skipping kernel/DT rebuild.")
            return 0
    except Exception:
        return 1

def apply_pmu_patch(args: argparse.Namespace) -> None:
    root_dir = Path(args.root_dir)
    backup_root = root_dir / "build/backups"
    launcher_path = Path(args.launcher) if args.launcher else (root_dir / "build/bin/ios16_sshd_launcher")
    photos_dylib_path = Path(args.photos_dylib) if args.photos_dylib else (root_dir / "build/bin/libn71m_photosposterfix.dylib")
    poster_dylib_path = Path(args.poster_dylib) if args.poster_dylib else (root_dir / "build/bin/libn71m_posterfix.dylib")
    notes_dylib_path = Path(args.notes_dylib) if args.notes_dylib else (root_dir / "build/bin/libn71m_notesfix.dylib")
    bbvoice_dylib_path = Path(args.bbvoice_dylib) if args.bbvoice_dylib else (root_dir / "build/bin/libn71m_bbvoice.dylib")
    vpfix_dylib_path = Path(args.vpfix_dylib) if args.vpfix_dylib else (root_dir / "build/bin/libn71m_vpfix.dylib")
    charger_path = Path(args.charger_daemon) if args.charger_daemon else (root_dir / "build/bin/sn2400_charger_daemon")

    if args.restore:
        print("[1/2] Connecting to booted iOS 16 device over USB SSH...")
        with usb_ssh.open_usb_ssh(host=args.host, explicit_port=args.port, wait_tries=25) as (host, port, pw, opts):
            print("[2/2] Restoring original Preboot kernelcache, DeviceTree, ThermalMonitor & PhotosPosterProvider...")
            restore_preboot(host, pw, opts, backup_root)
            if restore_thermal_ssh(host, pw, opts):
                print("  [+] Restored original ThermalMonitor plists.")
            if restore_photos_poster_fix_ssh(host, pw, opts):
                print("  [+] Restored original PhotosPosterProvider binary.")
            if restore_posterboard_alpha_fix_ssh(host, pw, opts):
                print("  [+] Restored original PosterBoard binary.")
            manifest, exists = read_patch_manifest_ssh(host, pw, opts)
            if exists:
                patches = manifest.get("patches", {})
                for k in ("pmu_kernel_dt", "thermal_relief", "photos_poster_fix", "posterboard_alpha_fix"):
                    patches.pop(k, None)
                manifest["patches"] = patches
                write_patch_manifest_ssh(host, pw, opts, manifest, root_dir)
                print(f"  [+] Updated {PATCH_MANIFEST_REMOTE}")
        return

    print("[1/3] Connecting to booted iOS 16 device over USB SSH & reading patch manifest...")
    with usb_ssh.open_usb_ssh(host=args.host, explicit_port=args.port, wait_tries=25) as (host, port, pw, opts):
        uuid, board = detect_device_info(host, pw, opts)
        manifest, manifest_exists = read_patch_manifest_ssh(host, pw, opts)
        print(f"  [+] Connected: board={board}, Preboot UUID={uuid}")
        if manifest_exists:
            print(f"  [+] Loaded device manifest: {PATCH_MANIFEST_REMOTE}")
        else:
            print(f"  [*] No {PATCH_MANIFEST_REMOTE} on device yet — will check/apply patches and initialize manifest.")

        plan: dict[str, tuple[bool, str, str]] = {}
        for name in PATCH_VERSIONS:
            plan[name] = needs_patch(manifest, name, force=args.force)

        cached_orig_kc_bytes: bytes | None = None
        if not plan["pmu_kernel_dt"][0]:
            has_sn, cached_orig_kc_bytes = fetch_preboot_kc_sn2400_ssh(host, pw, opts, uuid)
            if has_sn is False:
                print("  [!] Active Preboot kernelcache is missing AppleSN2400Charger — forcing pmu_kernel_dt update.")
                plan["pmu_kernel_dt"] = (True, plan["pmu_kernel_dt"][1], PATCH_VERSIONS["pmu_kernel_dt"])
            elif has_sn is None:
                print("  [!] Could not verify AppleSN2400Charger in active Preboot kernelcache — keeping existing plan.")
        if not plan["photos_poster_fix"][0] and not is_photos_poster_fix_installed_ssh(host, pw, opts):
            plan["photos_poster_fix"] = (True, plan["photos_poster_fix"][1], PATCH_VERSIONS["photos_poster_fix"])
        if not plan["posterboard_alpha_fix"][0] and not is_posterboard_alpha_fix_installed_ssh(host, pw, opts):
            plan["posterboard_alpha_fix"] = (True, plan["posterboard_alpha_fix"][1], PATCH_VERSIONS["posterboard_alpha_fix"])
        if not plan["sshd_launcher"][0]:
            r_l = ssh_run(host, pw, opts, "[ -x /usr/local/libexec/ios16_sshd_launcher ]", timeout=15)
            if r_l.returncode != 0:
                plan["sshd_launcher"] = (True, plan["sshd_launcher"][1], PATCH_VERSIONS["sshd_launcher"])
        if not plan["bbvoice_fix"][0] and not is_bbvoice_fix_installed_ssh(host, pw, opts, manifest=manifest, local_dylib=bbvoice_dylib_path):
            plan["bbvoice_fix"] = (True, plan["bbvoice_fix"][1], PATCH_VERSIONS["bbvoice_fix"])
        if not plan["vp_audio_fix"][0] and not is_vp_audio_fix_installed_ssh(host, pw, opts):
            plan["vp_audio_fix"] = (True, plan["vp_audio_fix"][1], PATCH_VERSIONS["vp_audio_fix"])
        if not plan["siri_mic_fix"][0] and not is_siri_mic_fix_installed_ssh(host, pw, opts, board=board):
            plan["siri_mic_fix"] = (True, plan["siri_mic_fix"][1], PATCH_VERSIONS["siri_mic_fix"])

        print("[2/3] Patch version plan:")
        for name, (need, cur, target) in plan.items():
            if need:
                print(f"  [*] {name}: {('v' + cur) if cur else 'not recorded'} -> v{target}")
            else:
                print(f"  [=] {name}: v{cur} up to date (skipping)")

        preboot_updated = False
        applied_names: list[str] = []
        skipped_names: list[str] = []
        manifest_dirty = not manifest_exists
        patches_map = manifest.setdefault("patches", {})
        mac_bak = backup_root / f"pmu_{uuid}"

        def record_patch(name: str, extra: dict[str, object] | None = None) -> None:
            nonlocal manifest_dirty
            entry: dict[str, object] = {"version": PATCH_VERSIONS[name], "updated_at": utc_now_iso()}
            if extra:
                entry.update(extra)
            patches_map[name] = entry
            manifest_dirty = True

        print("[3/3] Applying required patches...")

        if plan["pmu_kernel_dt"][0]:
            kc_im4p_path = Path(args.kc_im4p)
            dt_map = {
                "n71map": Path(args.dt_n71map),
                "n71ap": Path(args.dt_n71ap),
                "n66map": Path(args.dt_n66map),
                "n66ap": Path(args.dt_n66ap),
            }
            if board not in dt_map:
                raise RuntimeError(f"Unsupported board for DeviceTree map: {board}")
            dt_im4p_path = dt_map[board]
            if board.startswith("n66") and kc_im4p_path.name == "kernelcache.release.n71.im4p":
                cand_n66_kc = Path(args.root_dir) / "build/n66_ios16/kernelcache.release.n66.im4p"
                if cand_n66_kc.is_file():
                    kc_im4p_path = cand_n66_kc
            if not kc_im4p_path.is_file():
                raise RuntimeError(f"Missing kernelcache IM4P: {kc_im4p_path}")
            if not dt_im4p_path.is_file():
                raise RuntimeError(f"Missing DeviceTree for {board}: {dt_im4p_path}")

            print("  [*] Verifying local AppleD2255PMU + Site5 kernelcache & DeviceTree...")
            kc_im4p_bytes, kc_dec_sha = verify_v22_kernel_im4p(kc_im4p_path)
            dt_im4p_bytes, dt_dec_sha = verify_v22_dt_im4p(dt_im4p_path)
            print(f"      Kernelcache OK ({len(kc_im4p_bytes)} B, dec_sha256={kc_dec_sha[:16]})")
            print(f"      DeviceTree ({board}) OK ({len(dt_im4p_bytes)} B, dec_sha256={dt_dec_sha[:16]})")

            kc_dst = f"/private/preboot/{uuid}/System/Library/Caches/com.apple.kernelcaches/kernelcache"
            dt_dst = f"/private/preboot/{uuid}/usr/standalone/firmware/devicetree.img4"

            with tempfile.TemporaryDirectory(prefix="yg_pmu_") as td_s:
                td = Path(td_s)
                orig_kc_p = td / "kc_orig.img4"
                orig_dt_p = td / "dt_orig.img4"

                if cached_orig_kc_bytes is not None:
                    orig_kc_bytes = cached_orig_kc_bytes
                    orig_kc_p.write_bytes(orig_kc_bytes)
                else:
                    scp_get(host, pw, opts, kc_dst, orig_kc_p)
                    orig_kc_bytes = orig_kc_p.read_bytes()
                scp_get(host, pw, opts, dt_dst, orig_dt_p)
                orig_dt_bytes = orig_dt_p.read_bytes()

                mac_bak.mkdir(parents=True, exist_ok=True)
                if not (mac_bak / "kernelcache.orig.img4").exists():
                    (mac_bak / "kernelcache.orig.img4").write_bytes(orig_kc_bytes)
                if not (mac_bak / "devicetree.orig.img4").exists():
                    (mac_bak / "devicetree.orig.img4").write_bytes(orig_dt_bytes)

                r_bak = ssh_run(
                    host,
                    pw,
                    opts,
                    f"""
                    set -e
                    mkdir -p /var/root/preboot_bak_pmu
                    [ -f /var/root/preboot_bak_pmu/kernelcache.orig ] || cp -p {kc_dst} /var/root/preboot_bak_pmu/kernelcache.orig
                    [ -f /var/root/preboot_bak_pmu/devicetree.orig ] || cp -p {dt_dst} /var/root/preboot_bak_pmu/devicetree.orig
                    sync
                    """,
                    timeout=180,
                )
                if r_bak.returncode != 0:
                    raise RuntimeError(f"Failed to back up Preboot on device: {r_bak.stderr.strip()}")

                new_kc_bytes = pack_with_ticket(kc_im4p_bytes, orig_kc_bytes, "krnl")
                new_dt_bytes = pack_with_ticket(dt_im4p_bytes, orig_dt_bytes, "dtre")
                new_kc_sha = sha256_bytes(new_kc_bytes)
                new_dt_sha = sha256_bytes(new_dt_bytes)
                orig_kc_sha = sha256_bytes(orig_kc_bytes)
                orig_dt_sha = sha256_bytes(orig_dt_bytes)

                if new_kc_sha == orig_kc_sha and new_dt_sha == orig_dt_sha:
                    print(f"  [=] pmu_kernel_dt: Preboot kernelcache ({new_kc_sha[:16]}) & DeviceTree ({new_dt_sha[:16]}) already match v{PATCH_VERSIONS['pmu_kernel_dt']}.")
                    skipped_names.append("pmu_kernel_dt")
                else:
                    new_kc_p = td / "kc_new.img4"
                    new_dt_p = td / "dt_new.img4"
                    new_kc_p.write_bytes(new_kc_bytes)
                    new_dt_p.write_bytes(new_dt_bytes)

                    scp_put(host, pw, opts, new_kc_p, f"{kc_dst}.new")
                    scp_put(host, pw, opts, new_dt_p, f"{dt_dst}.new")

                    install_cmd = f"""
                    set -e
                    SHA_BIN=""
                    if [ -x /var/jb/usr/bin/sha256sum ]; then
                      SHA_BIN="/var/jb/usr/bin/sha256sum"
                    elif command -v sha256sum >/dev/null 2>&1; then
                      SHA_BIN="$(command -v sha256sum)"
                    else
                      echo "MISSING_SHA256SUM" >&2
                      rm -f {kc_dst}.new {dt_dst}.new
                      exit 1
                    fi
                    KL=$("$SHA_BIN" {kc_dst}.new)
                    DL=$("$SHA_BIN" {dt_dst}.new)
                    KG="${{KL%% *}}"
                    DG="${{DL%% *}}"
                    if [ "$KG" != "{new_kc_sha}" ] || [ "$DG" != "{new_dt_sha}" ]; then
                      echo "SHA_MISMATCH kc=$KG dt=$DG" >&2
                      rm -f {kc_dst}.new {dt_dst}.new
                      exit 1
                    fi
                    chmod 644 {kc_dst}.new {dt_dst}.new
                    chown 0:0 {kc_dst}.new {dt_dst}.new
                    mv -f {kc_dst}.new {kc_dst}
                    mv -f {dt_dst}.new {dt_dst}
                    FLK=$("$SHA_BIN" {kc_dst})
                    FLD=$("$SHA_BIN" {dt_dst})
                    echo "FINAL_KC=${{FLK%% *}}"
                    echo "FINAL_DT=${{FLD%% *}}"
                    sync
                    """
                    r_inst = ssh_run(host, pw, opts, install_cmd, timeout=45)
                    if r_inst.returncode != 0:
                        raise RuntimeError(f"Preboot atomic install failed:\n{r_inst.stderr.strip()}")
                    if f"FINAL_KC={new_kc_sha}" not in r_inst.stdout or f"FINAL_DT={new_dt_sha}" not in r_inst.stdout:
                        raise RuntimeError(f"Final SHA verification mismatch:\n{r_inst.stdout}")
                    preboot_updated = True
                    applied_names.append("pmu_kernel_dt")
                    print(f"  [+] pmu_kernel_dt v{PATCH_VERSIONS['pmu_kernel_dt']}: installed kernelcache ({new_kc_sha[:16]}) & DeviceTree ({new_dt_sha[:16]})")
            record_patch("pmu_kernel_dt")
            record_patch("usb_charger_dt_fix")
        else:
            skipped_names.append("pmu_kernel_dt")
            if plan.get("usb_charger_dt_fix", (False,))[0]:
                record_patch("usb_charger_dt_fix")

        # Existing thermal_relief 2.0 installations may still have the old opt-out.
        if plan["thermal_relief"][0] or plan["sn2400_charger"][0]:
            if restore_thermal_ssh(host, pw, opts):
                print(f"  [+] thermal_relief v{PATCH_VERSIONS['thermal_relief']}: restored stock ThermalMonitor defaults")
                applied_names.append("thermal_relief")
                record_patch("thermal_relief")
            else:
                print("  [=] thermal_relief: no .orig backup found, stock settings unverified")
                record_patch("thermal_relief")
        else:
            skipped_names.append("thermal_relief")

        if plan["sshd_launcher"][0]:
            if deploy_sshd_launcher_ssh(host, pw, opts, launcher_path):
                print(f"  [+] sshd_launcher v{PATCH_VERSIONS['sshd_launcher']}: updated /usr/local/libexec/ios16_sshd_launcher (gmr v7 + dpkg self-heal)")
                applied_names.append("sshd_launcher")
                record_patch("sshd_launcher")
            else:
                print(f"  [!] sshd_launcher: local binary missing or deploy failed ({launcher_path})")
        else:
            skipped_names.append("sshd_launcher")

        if plan["sileo_dpkg_krw0"][0]:
            dpkg_notes = repair_sileo_dpkg_ssh(host, pw, opts, root_dir, skip_download=args.skip_download)
            for note in dpkg_notes:
                print(f"  [+] sileo_dpkg_krw0: {note}")
            applied_names.append("sileo_dpkg_krw0")
            if not any("still reported pending items" in n for n in dpkg_notes):
                record_patch("sileo_dpkg_krw0")
        else:
            skipped_names.append("sileo_dpkg_krw0")

        if plan["photos_poster_fix"][0]:
            p_msg = apply_photos_poster_fix_ssh(host, pw, opts, root_dir, photos_dylib_path)
            print(f"  [+] photos_poster_fix v{PATCH_VERSIONS['photos_poster_fix']}: {p_msg}")
            applied_names.append("photos_poster_fix")
            record_patch("photos_poster_fix")
        else:
            skipped_names.append("photos_poster_fix")

        if plan["posterboard_alpha_fix"][0]:
            pb_msg = apply_posterboard_alpha_fix_ssh(host, pw, opts, root_dir, poster_dylib_path)
            print(f"  [+] posterboard_alpha_fix v{PATCH_VERSIONS['posterboard_alpha_fix']}: {pb_msg}")
            applied_names.append("posterboard_alpha_fix")
            record_patch("posterboard_alpha_fix")
        else:
            skipped_names.append("posterboard_alpha_fix")

        if plan["notes_fix"][0]:
            n_msg = apply_notes_fix_ssh(host, pw, opts, root_dir, notes_dylib_path)
            print(f"  [+] notes_fix v{PATCH_VERSIONS['notes_fix']}: {n_msg}")
            applied_names.append("notes_fix")
            record_patch("notes_fix")
        else:
            skipped_names.append("notes_fix")

        if plan["adhoc_sign_fix"][0]:
            a_msg = apply_adhoc_sign_fix_ssh(host, pw, opts, root_dir)
            print(f"  [+] adhoc_sign_fix v{PATCH_VERSIONS['adhoc_sign_fix']}: {a_msg}")
            applied_names.append("adhoc_sign_fix")
            record_patch("adhoc_sign_fix")
        else:
            skipped_names.append("adhoc_sign_fix")

        if plan["sn2400_charger"][0]:
            if deploy_sn2400_charger_ssh(host, pw, opts, charger_path):
                print(f"  [+] sn2400_charger v{PATCH_VERSIONS['sn2400_charger']}: updated /usr/local/libexec/sn2400_charger_daemon (thermal-aware + low-wakeup)")
                applied_names.append("sn2400_charger")
                record_patch("sn2400_charger")
            else:
                print(f"  [!] sn2400_charger: local binary missing or deploy failed ({charger_path})")
        else:
            skipped_names.append("sn2400_charger")

        if plan["health_support"][0]:
            h_ok, h_msg = apply_health_support_ssh(host, pw, opts, root_dir, ipsw_dir_arg=args.ipsw_dir)
            if h_ok:
                print(f"  [+] health_support v{PATCH_VERSIONS['health_support']}: {h_msg}")
                applied_names.append("health_support")
                record_patch("health_support")
            else:
                print(f"  [!] health_support: {h_msg}")
        else:
            skipped_names.append("health_support")

        if plan["bbvoice_fix"][0]:
            b_msg, b_meta = apply_bbvoice_fix_ssh(host, pw, opts, root_dir, bbvoice_dylib_path)
            print(f"  [+] bbvoice_fix v{PATCH_VERSIONS['bbvoice_fix']}: {b_msg}")
            applied_names.append("bbvoice_fix")
            record_patch("bbvoice_fix", extra=b_meta)
        else:
            skipped_names.append("bbvoice_fix")

        if plan["vp_audio_fix"][0]:
            v_msg = apply_vp_audio_fix_ssh(host, pw, opts, root_dir, vpfix_dylib_path)
            print(f"  [+] vp_audio_fix v{PATCH_VERSIONS['vp_audio_fix']}: {v_msg}")
            applied_names.append("vp_audio_fix")
            record_patch("vp_audio_fix")
        else:
            skipped_names.append("vp_audio_fix")

        if plan["siri_mic_fix"][0]:
            s_msg = apply_siri_mic_fix_ssh(host, pw, opts, root_dir, board=board)
            print(f"  [+] siri_mic_fix v{PATCH_VERSIONS['siri_mic_fix']}: {s_msg}")
            applied_names.append("siri_mic_fix")
            record_patch("siri_mic_fix")
        else:
            skipped_names.append("siri_mic_fix")

        if plan["jetsam_stability"][0]:
            j_msg = apply_jetsam_stability_ssh(host, pw, opts)
            print(f"  [+] jetsam_stability v{PATCH_VERSIONS['jetsam_stability']}: {j_msg}")
            applied_names.append("jetsam_stability")
            record_patch("jetsam_stability")
        else:
            skipped_names.append("jetsam_stability")

        if plan["camera_video_fix"][0]:
            c_msg = apply_camera_video_fix_ssh(host, pw, opts)
            print(f"  [+] camera_video_fix v{PATCH_VERSIONS['camera_video_fix']}: {c_msg}")
            applied_names.append("camera_video_fix")
            record_patch("camera_video_fix")
        else:
            skipped_names.append("camera_video_fix")

        if manifest_dirty:
            write_patch_manifest_ssh(host, pw, opts, manifest, root_dir)
            print(f"  [+] Saved versioned patch manifest: {PATCH_MANIFEST_REMOTE}")

        if applied_names or args.force:
            dev_date = sync_device_clock(host, pw, opts)
            print(f"  [+] Reset timed RTC cache & synced clock ({dev_date})")

        print("")
        if preboot_updated:
            print(f"[+] Updated {len(applied_names)} patch(es), skipped {len(skipped_names)} up-to-date patch(es).")
            print(f"    Preboot backups preserved on device (/var/root/preboot_bak_pmu/) and host ({mac_bak}).")
            print("    Power off your iPhone 6s, enter DFU mode, and run:")
            print("      yigitzra1n boot")
        elif applied_names:
            print(f"[+] Updated {len(applied_names)} patch(es) ({', '.join(applied_names)}); skipped {len(skipped_names)} up-to-date patch(es).")
            print("    Preboot was already up to date — no reboot required.")
        else:
            print(f"[+] All {len(PATCH_VERSIONS)} patches are already up to date (manifest: {PATCH_MANIFEST_REMOTE}).")
            print("    Pass --rebuild (or --force) to force re-applying all patches.")
        print("    To install or update yigitzra1n.app separately, run:")
        print("      yigitzra1n install-app")

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root-dir", default=str(SCRIPT_DIR.parent))
    ap.add_argument("--target-model", choices=["n71", "n66"], default="")
    ap.add_argument("--kc-im4p", default="")
    ap.add_argument("--dt-n71map", default="")
    ap.add_argument("--dt-n71ap", default="")
    ap.add_argument("--dt-n66map", default="")
    ap.add_argument("--dt-n66ap", default="")
    ap.add_argument("--launcher", default="")
    ap.add_argument("--photos-dylib", default="")
    ap.add_argument("--poster-dylib", default="")
    ap.add_argument("--notes-dylib", default="")
    ap.add_argument("--bbvoice-dylib", default="")
    ap.add_argument("--vpfix-dylib", default="")
    ap.add_argument("--charger-daemon", default="")
    ap.add_argument("--ipsw-dir", default="")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--restore", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--skip-download", action="store_true")
    ap.add_argument("--check-local", action="store_true")
    ap.add_argument("--check-device-needs-kernel", action="store_true")
    ap.add_argument("--write-initial-manifest", default="")
    args = ap.parse_args()

    root = Path(args.root_dir)
    if args.write_initial_manifest:
        out_p = Path(args.write_initial_manifest)
        write_initial_manifest_file(root, out_p)
        print(f"[+] Wrote initial patch manifest ({len(PATCH_VERSIONS)} patches) -> {out_p}")
        sys.exit(0)

    target_model = (args.target_model or os.environ.get("YIGITZRA1N_TARGET_MODEL", "n71")).strip().lower()
    is_n66_model = target_model == "n66"
    if not args.kc_im4p:
        args.kc_im4p = str(root / ("build/n66_ios16/kernelcache.release.n66.im4p" if is_n66_model else "build/kernelcache.release.n71.im4p"))
    if not args.dt_n71map:
        args.dt_n71map = str(root / "build/DeviceTree.n71map.im4p")
    if not args.dt_n71ap:
        args.dt_n71ap = str(root / "build/DeviceTree.n71ap.im4p")
    if not args.dt_n66map:
        args.dt_n66map = str(root / "build/n66_ios16/DeviceTree.n66map.im4p")
    if not args.dt_n66ap:
        args.dt_n66ap = str(root / "build/n66_ios16/DeviceTree.n66ap.im4p")

    if args.check_local:
        try:
            verify_v22_kernel_im4p(Path(args.kc_im4p))
            if is_n66_model:
                verify_v22_dt_im4p(Path(args.dt_n66map))
                verify_v22_dt_im4p(Path(args.dt_n66ap))
            else:
                verify_v22_dt_im4p(Path(args.dt_n71map))
                verify_v22_dt_im4p(Path(args.dt_n71ap))
            sys.exit(0)
        except Exception as exc:
            print(f"[*] Local PMU artifacts need rebuild: {exc}")
            sys.exit(1)

    if args.check_device_needs_kernel:
        sys.exit(check_device_needs_kernel(args))

    apply_pmu_patch(args)

if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""yigitzra1n iOS 26.7.5 (23H250) firmware asset fetcher & local IPSW extractor.

Reads official Apple IPSWs from --ipsw-dir / YIGITZRA1N_IPSW_DIR (defaulting to
<repo>/ipsw) and extracts tvOS 26.6.1 (23L781) AppleTV6,2 kernelcache + AVE
via `ipsw extract --remote`. Decrypts AEA1 DMGs exclusively via `ipsw fw aea`
(zero hardcoded third-party prebuilts).
"""
from __future__ import annotations

import argparse
import json
import os
import plistlib
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Iterable, Optional

REPO_ROOT = Path(__file__).resolve().parents[3]
TOOLS_18 = REPO_ROOT / "targets" / "d111_ios18" / "tools"
if str(TOOLS_18) not in sys.path:
    sys.path.insert(0, str(TOOLS_18))
import a10_host
import fetch_deps

DEPS_DIR = Path(os.environ.get("YIGITZRA1N_IOS26_DEPS", str(REPO_ROOT / "deps_ios26")))
RAW_DIR = DEPS_DIR / "raw"
IMG26_DIR = DEPS_DIR / "26images"
SE2_DIR = DEPS_DIR / "se2_26"
DONORS18_DIR = DEPS_DIR / "a10_18_donors"
TVOS26_AGX_DIR = DEPS_DIR / "tvos26_agx"

DEFAULT_IPSW_DIR = str(REPO_ROOT / "ipsw")
TVOS26_OTA_URL = (
    "https://updates.cdn-apple.com/2026SummerFCS/patches/142-24095/"
    "E65C6CD5-EE25-4E4E-B8A1-E92DA0C3CB1D/"
    "com_apple_MobileAsset_SoftwareUpdate/"
    "32e4fe649fd577bc935243b8a52f7eed18241530.zip"
)

LOCAL_IPSW_NAMES = {
    "ipad_pro_26.7.5": "iPad_Pro_A12X_26.7.5_23H250_Restore.ipsw",
    "se2_26.6.2": "iPhone12,8_26.6.2_23G90_Restore.ipsw",
    "ipad7_18.7.13": "iPad_10.2_18.7.13_22H401_Restore.ipsw",
    "ipad7_17.7": "iPad_10.2_17.7_21H16_Restore.ipsw",
    "ipadpro2_17.7": "iPad_Pro_HFR_17.7_21H16_Restore.ipsw",
    "ipadpro2_17.7.11": "iPad_Pro_HFR_17.7.11_21H461_Restore.ipsw",
    "iphone8_16.6": "iPhone_4.7_P3_16.6_20G75_Restore.ipsw",
    "iphone7p_15.8.8": "iPhone_5.5_P3_15.8.8_19H422_Restore.ipsw",
    "iphone7_15.8.8": "iPhone_4.7_P3_15.8.8_19H422_Restore.ipsw",
    "tvos26_ota": "AppleTV6,2_26.6.1_23L781_OTA.zip",
}

REMOTE_IPSW_URLS = {
    "ipad_pro_26.7.5": "https://updates.cdn-apple.com/2026FallFCS/f7289698-48a9-446b-83a1-0d6ee623307d/iPad_Pro_A12X_26.7.5_23H250_Restore.ipsw",
    "se2_26.6.2": "https://updates.cdn-apple.com/2026SummerFCS/bde08c8a-2ce6-444f-9d92-13962ab7eacc/iPhone12,8_26.6.2_23G90_Restore.ipsw",
    "ipad7_18.7.13": "https://updates.cdn-apple.com/2026WinterFCS/34ac9be4-8e8a-450f-800f-2a4d51a2deb4/iPad_10.2_18.7.13_22H401_Restore.ipsw",
    "ipad7_17.7": "https://updates.cdn-apple.com/2024FallFCS/fullrestores/062-78914/A081E8C4-D00A-4FC5-A650-A42EA1726236/iPad_10.2_17.7_21H16_Restore.ipsw",
    "ipadpro2_17.7": "https://updates.cdn-apple.com/2024FallFCS/fullrestores/062-79162/2BF98484-9B71-4DCA-9957-68C168DBF85D/iPad_Pro_HFR_17.7_21H16_Restore.ipsw",
    "ipadpro2_17.7.11": "https://updates.cdn-apple.com/2025SpringFCS/fullrestores/122-77166/DCA6CFE8-90E9-4B92-880D-3DE171798E40/iPad_Pro_HFR_17.7.11_21H461_Restore.ipsw",
    "iphone8_16.6": "https://updates.cdn-apple.com/2023SummerFCS/fullrestores/042-17993/4DBF8FAB-FDDB-4055-8F2E-D1C9245F38C7/iPhone_4.7_P3_16.6_20G75_Restore.ipsw",
    "iphone7p_15.8.8": "https://updates.cdn-apple.com/2025FallFCS/fullrestores/122-77525/29E86E57-1478-4ABD-BF2F-3CA41EF1CB7E/iPhone_5.5_P3_15.8.8_19H422_Restore.ipsw",
    "iphone7_15.8.8": "https://updates.cdn-apple.com/2025FallFCS/fullrestores/122-77496/774C7319-F63C-4C05-9C6C-49F5F0966540/iPhone_4.7_P3_15.8.8_19H422_Restore.ipsw",
    "tvos26_ota": TVOS26_OTA_URL,
}

_REMOTE_CD_CACHE: dict[str, dict] = {}


def _resolve_ipsw_bin() -> str:
    found = a10_host.find_host_bin("ipsw")
    if found:
        return found
    for cand in (
        DEPS_DIR / "boot_tools" / "bin" / "ipsw",
        Path("/opt/homebrew/bin/ipsw"),
    ):
        if cand.is_file() and os.access(str(cand), os.X_OK):
            return str(cand)
    return shutil.which("ipsw") or "ipsw"


IPSW_BIN = _resolve_ipsw_bin()


IPSW_EXPECT_SPECS: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "ipad_pro_26.7.5": (
        "26.7.5",
        "23H250",
        ("iPad8,1", "iPad8,2", "iPad8,3", "iPad8,4", "iPad8,5", "iPad8,6", "iPad8,7", "iPad8,8"),
    ),
    "se2_26.6.2": ("26.6.2", "23G90", ("iPhone12,8",)),
    "ipad7_18.7.13": ("18.7.13", "22H401", ("iPad7,11", "iPad7,12")),
    "ipad7_17.7": ("17.7", "21H16", ("iPad7,11", "iPad7,12")),
    "ipadpro2_17.7": ("17.7", "21H16", ("iPad7,1", "iPad7,2", "iPad7,3", "iPad7,4")),
    "ipadpro2_17.7.11": ("17.7.11", "21H461", ("iPad7,1", "iPad7,2", "iPad7,3", "iPad7,4")),
    "iphone8_16.6": ("16.6", "20G75", ("iPhone10,1", "iPhone10,4")),
    "iphone7p_15.8.8": ("15.8.8", "19H422", ("iPhone9,2", "iPhone9,4")),
    "iphone7_15.8.8": ("15.8.8", "19H422", ("iPhone9,1", "iPhone9,3")),
    "tvos26_ota": ("26.6.1", "23L781", ("AppleTV6,2",)),
}


def _validate_local_ipsw(path: Path, tag: str) -> None:
    if not path.is_file() or path.stat().st_size == 0:
        raise ValueError(f"Corrupt or empty local IPSW for {tag}: {path} (size=0)")
    if not zipfile.is_zipfile(path):
        raise ValueError(f"Invalid/corrupt ZIP archive for {tag}: {path}")
    expect = IPSW_EXPECT_SPECS.get(tag)
    if not expect:
        return
    exp_ver, exp_build, exp_products = expect
    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = set(zf.namelist())
            bm_name = "BuildManifest.plist" if "BuildManifest.plist" in names else None
            if bm_name is None:
                for n in names:
                    if n.endswith("/BuildManifest.plist") or n.endswith("AssetData/boot/BuildManifest.plist"):
                        bm_name = n
                        break
            if bm_name is None:
                raise ValueError(
                    f"Missing BuildManifest.plist inside {tag} archive: {path} "
                    f"(expected {exp_ver} {exp_build} for {exp_products})"
                )
            bm = plistlib.loads(zf.read(bm_name))
    except zipfile.BadZipFile as exc:
        raise ValueError(f"Corrupt ZIP archive for {tag}: {path} ({exc})") from exc
    actual_ver = str(bm.get("ProductVersion", ""))
    actual_build = str(bm.get("ProductBuildVersion", ""))
    actual_prods = [str(x) for x in bm.get("SupportedProductTypes", [])]
    if actual_ver != exp_ver or actual_build != exp_build:
        raise ValueError(
            f"Wrong IPSW version/build for {tag}: {path}\n"
            f"  actual:   ProductVersion={actual_ver!r} ProductBuildVersion={actual_build!r} Products={actual_prods}\n"
            f"  expected: ProductVersion={exp_ver!r} ProductBuildVersion={exp_build!r} Products={list(exp_products)}"
        )
    if exp_products and actual_prods and not any(ep in actual_prods for ep in exp_products):
        raise ValueError(
            f"Wrong IPSW device model for {tag}: {path}\n"
            f"  actual SupportedProductTypes={actual_prods}\n"
            f"  expected at least one of {list(exp_products)}"
        )


def _find_ipsw(ipsw_dir: Path, tag: str) -> Optional[Path]:
    name = LOCAL_IPSW_NAMES[tag]
    p = ipsw_dir / name
    if p.exists() or p.is_symlink():
        if not p.is_file():
            raise ValueError(f"Expected local IPSW file for {tag} is not a regular file: {p}")
        _validate_local_ipsw(p, tag)
        return p
    return None


def _get_remote_cd(tag: str) -> dict:
    if tag not in _REMOTE_CD_CACHE:
        url = REMOTE_IPSW_URLS[tag]
        print(f"CD   remote {tag} ({url.rsplit('/', 1)[-1]})...", flush=True)
        _REMOTE_CD_CACHE[tag] = fetch_deps.parse_zip_cd(url)
    return _REMOTE_CD_CACHE[tag]


def _prefix_matcher(prefixes: Iterable[str]):
    norm = tuple(p.strip("/") for p in prefixes if p.strip("/"))

    def _match(rel: str) -> bool:
        r = rel.lstrip("/")
        for p in norm:
            if r == p or r.startswith(p + "/"):
                return True
        return False

    return _match


def _open_ipsw_member_ctx(ipsw_dir: Path, tag: str):
    """Return (local_zf_or_None, remote_entries_or_None, url)."""
    local_p = _find_ipsw(ipsw_dir, tag)
    if local_p is not None:
        return zipfile.ZipFile(local_p), None, ""
    if tag not in REMOTE_IPSW_URLS:
        expected_name = LOCAL_IPSW_NAMES.get(tag, tag)
        extra_hint = ""
        if tag == "tvos26_ota":
            extra_hint = (
                f"\n  Expected filename: {expected_name}"
                f"\n  Provide it via --ipsw-dir <DIR> or YIGITZRA1N_IPSW_DIR=<DIR>."
                f"\n  Apple OTA URL: {TVOS26_OTA_URL}"
            )
        raise FileNotFoundError(
            f"Missing local archive for {tag} in {ipsw_dir} and no remote CD URL configured.{extra_hint}"
        )
    return None, _get_remote_cd(tag), REMOTE_IPSW_URLS[tag]


def _ipsw_extract_member(zf: Optional[zipfile.ZipFile], entries: Optional[dict], url: str, member: str, dst: Path) -> Path:
    if zf is not None:
        return _extract_member(zf, member, dst)
    assert entries is not None
    fetch_deps.fetch_member(url, entries, member, str(dst))
    return dst


def _ipsw_namelist(zf: Optional[zipfile.ZipFile], entries: Optional[dict]) -> list[str]:
    if zf is not None:
        return zf.namelist()
    assert entries is not None
    return list(entries.keys())


def _ensure_dirs() -> None:
    for d in (DEPS_DIR, RAW_DIR, IMG26_DIR, SE2_DIR, DONORS18_DIR):
        d.mkdir(parents=True, exist_ok=True)


def _extract_member(zf: zipfile.ZipFile, member: str, dst: Path) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.is_file() and dst.stat().st_size > 0:
        return dst
    tmp = dst.with_suffix(dst.suffix + ".tmp")
    try:
        with zf.open(member) as src, open(tmp, "wb") as out:
            shutil.copyfileobj(src, out, length=16 * 1024 * 1024)
        os.replace(tmp, dst)
    finally:
        if tmp.exists():
            tmp.unlink()
    return dst


def _pick_identity(bm: dict, target_keys: Iterable[str], behavior: str = "erase") -> Optional[dict]:
    ids = bm.get("BuildIdentities", [])
    keys = [k.lower() for k in target_keys]
    want = behavior.lower()
    for ident in ids:
        info = ident.get("Info", {})
        dc = str(info.get("DeviceClass", "")).lower()
        rc = str(info.get("RestoreBehavior", "")).lower()
        if dc in keys and rc == want:
            return ident
    for ident in ids:
        info = ident.get("Info", {})
        dc = str(info.get("DeviceClass", "")).lower()
        rc = str(info.get("RestoreBehavior", "")).lower()
        if dc in keys and rc in ("erase", ""):
            return ident
    for ident in ids:
        info = ident.get("Info", {})
        dc = str(info.get("DeviceClass", "")).lower()
        if dc in keys:
            return ident
    return ids[0] if ids else None


def _manifest_path(ident: dict, key: str) -> Optional[str]:
    m = ident.get("Manifest", {})
    node = m.get(key)
    if isinstance(node, dict):
        return node.get("Info", {}).get("Path")
    return None


def _verify_im4p_or_macho(path: Path) -> bool:
    if not path.is_file() or path.stat().st_size < 16:
        return False
    with open(path, "rb") as f:
        head = f.read(64)
    return (b"IM4P" in head[:32]) or head[:4] in (
        b"\xcf\xfa\xed\xfe",
        b"\xfe\xed\xfa\xcf",
        b"\xca\xfe\xba\xbe",
        b"IMG4",
    )


def _attach_dmg(dmg_path: Path) -> tuple[str, str]:
    if a10_host.IS_LINUX:
        raise RuntimeError("_attach_dmg (hdiutil) is macOS-only; use a10_host.extract_apfs_subset_linux on Linux")
    cmds = [
        [
            "hdiutil",
            "attach",
            "-readonly",
            "-nobrowse",
            "-plist",
            str(dmg_path),
        ],
        [
            "hdiutil",
            "attach",
            "-readonly",
            "-nobrowse",
            "-plist",
            "-imagekey",
            "diskimage-class=CRawDiskImage",
            str(dmg_path),
        ],
    ]
    last_err = None
    out = None
    for cmd in cmds:
        res = subprocess.run(cmd, capture_output=True)
        if res.returncode == 0:
            out = res.stdout
            break
        last_err = res.stderr.decode("utf-8", errors="replace").strip()
    if out is None:
        raise RuntimeError(f"Failed to attach DMG {dmg_path}: {last_err}")
    info = plistlib.loads(out)
    mount = None
    dev = None
    for ent in info.get("system-entities", []):
        if ent.get("mount-point"):
            mount = ent["mount-point"]
            dev = ent.get("dev-entry")
            break
    if not mount or not dev:
        raise RuntimeError(f"Failed to mount DMG: {dmg_path}")
    return dev, mount


def _detach_dmg(dev: str) -> None:
    subprocess.run(["hdiutil", "detach", "-force", dev], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _remove_aea_cache(aea_path: Path) -> None:
    for p_rm in (aea_path, aea_path.with_name(aea_path.name + ".part"), aea_path.with_name(aea_path.name + ".part.done"), aea_path.with_name(aea_path.name + ".tmp")):
        try:
            if p_rm.exists():
                p_rm.unlink()
        except OSError:
            pass


_FCS_KEY_NET_ERRORS = (
    "fcs-key",
    "failed to connect",
    "dial tcp",
    "no such host",
    "tls",
    "x509",
    "timeout",
    "timed out",
    "connection reset",
    "connection refused",
    "temporary failure",
    "network is unreachable",
    "context deadline",
    "eof",
    "http 5",
    "status 5",
    "server misbehaving",
)


def _is_transient_fcs_key_error(output: str) -> bool:
    low = (output or "").lower()
    return any(tok in low for tok in _FCS_KEY_NET_ERRORS)


def _decrypt_aea(aea_path: Path, out_dmg: Path, redownload_fn=None) -> Path:
    if out_dmg.is_file() and out_dmg.stat().st_size > 100 * 1024 * 1024:
        print(f"SKIP {out_dmg.name} (cached)", flush=True)
        return out_dmg
    tmp_dir = out_dmg.parent / f".aea_tmp_{out_dmg.stem}"
    ipsw_bin = _resolve_ipsw_bin()
    redownload_attempts = 2 if redownload_fn is not None else 1
    fcs_retries = 4
    fcs_backoffs = (2, 5, 10, 15)

    for dl_attempt in range(redownload_attempts):
        last_err_text = ""
        for fcs_try in range(fcs_retries):
            if tmp_dir.exists():
                shutil.rmtree(tmp_dir)
            tmp_dir.mkdir(parents=True, exist_ok=True)
            print(f"DEC  {aea_path.name} -> {out_dmg.name} via ipsw fw aea ({ipsw_bin})...", flush=True)
            try:
                res = subprocess.run(
                    [ipsw_bin, "fw", "aea", "-o", str(tmp_dir), str(aea_path)],
                    env=a10_host.tool_env(),
                    capture_output=True,
                    text=True,
                )
                if res.stdout:
                    print(res.stdout, end="", flush=True)
                if res.returncode != 0:
                    err_combined = ((res.stderr or "") + "\n" + (res.stdout or "")).strip()
                    last_err_text = err_combined or f"exit status {res.returncode}"
                    if _is_transient_fcs_key_error(last_err_text):
                        if fcs_try + 1 < fcs_retries:
                            wait_s = fcs_backoffs[min(fcs_try, len(fcs_backoffs) - 1)]
                            print(
                                f"[!] Transient fcs-key/HTTPS error while decrypting {aea_path.name} "
                                f"(attempt {fcs_try + 1}/{fcs_retries}); keeping intact .aea file and retrying in {wait_s}s...\n"
                                f"    {last_err_text.splitlines()[-1][:200]}",
                                flush=True,
                            )
                            time.sleep(wait_s)
                            continue
                        raise RuntimeError(
                            f"Transient fcs-key/HTTPS error decrypting {aea_path.name} after {fcs_retries} attempts "
                            f"(intact {aea_path.name} was preserved — NOT deleted): {last_err_text}"
                        )
                    raise subprocess.CalledProcessError(res.returncode, res.args, res.stdout, res.stderr)

                produced = [p for p in tmp_dir.iterdir() if p.is_file() and p.stat().st_size > 0]
                if not produced:
                    raise RuntimeError(f"ipsw fw aea produced no output for {aea_path}")
                produced.sort(key=lambda p: p.stat().st_size, reverse=True)
                os.replace(produced[0], out_dmg)
                print(f"OK   {out_dmg.name} ({out_dmg.stat().st_size / (1024**3):.2f} GiB)", flush=True)
                return out_dmg
            except (subprocess.CalledProcessError, RuntimeError, OSError) as exc:
                err_msg = last_err_text or str(exc)
                if _is_transient_fcs_key_error(err_msg):
                    # NEVER delete the intact 5-6 GB .aea cache on transient fcs-key/network errors.
                    raise RuntimeError(
                        f"AEA decryption failed for {aea_path.name} due to transient fcs-key/network error. "
                        f"The downloaded .aea file was preserved; check network/TLS connectivity and retry.\n{err_msg}"
                    ) from exc
                _remove_aea_cache(aea_path)
                if dl_attempt + 1 < redownload_attempts and redownload_fn is not None:
                    print(
                        f"[!] AEA decryption failed for {aea_path.name} ({err_msg}). "
                        "Deleted corrupt cache and re-downloading once...",
                        flush=True,
                    )
                    redownload_fn()
                    break
                raise RuntimeError(
                    f"AEA decryption failed for {aea_path.name} ({err_msg}). "
                    "Corrupt .aea cache was removed; check network stability, RAM, and free disk space, then retry prepare."
                ) from exc
            finally:
                shutil.rmtree(tmp_dir, ignore_errors=True)
    raise RuntimeError(f"AEA decryption failed for {aea_path.name}")


def _copy_tree_subset(src_root: Path, dst_root: Path, rel_paths: Iterable[str]) -> tuple[int, int]:
    files = 0
    links = 0
    for rel in rel_paths:
        src = src_root / rel.lstrip("/")
        if not os.path.lexists(src):
            continue
        dst = dst_root / rel.lstrip("/")
        if src.is_symlink():
            dst.parent.mkdir(parents=True, exist_ok=True)
            if dst.exists() or dst.is_symlink():
                dst.unlink()
            os.symlink(os.readlink(src), dst)
            links += 1
        elif src.is_dir():
            for cur, dnames, fnames in os.walk(src):
                cur_p = Path(cur)
                rel_cur = cur_p.relative_to(src_root)
                tgt_cur = dst_root / rel_cur
                tgt_cur.mkdir(parents=True, exist_ok=True)
                for dn in dnames:
                    sp = cur_p / dn
                    if sp.is_symlink():
                        dp = tgt_cur / dn
                        if dp.exists() or dp.is_symlink():
                            dp.unlink()
                        os.symlink(os.readlink(sp), dp)
                        links += 1
                for fn in fnames:
                    sp = cur_p / fn
                    dp = tgt_cur / fn
                    if sp.is_symlink():
                        if dp.exists() or dp.is_symlink():
                            dp.unlink()
                        os.symlink(os.readlink(sp), dp)
                        links += 1
                    elif sp.is_file():
                        if not dp.exists() or dp.stat().st_size != sp.stat().st_size:
                            shutil.copy2(sp, dp)
                        files += 1
        elif src.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            if not dst.exists() or dst.stat().st_size != src.stat().st_size:
                shutil.copy2(src, dst)
            files += 1
    return files, links


def cmd_tvos26() -> None:
    kc_dst = RAW_DIR / "kernelcache_tvos26.im4p"
    ave_dst = RAW_DIR / "AVE26.im4p"
    if _verify_im4p_or_macho(kc_dst) and _verify_im4p_or_macho(ave_dst):
        print("SKIP tvOS 26.6.1 kernelcache + AVE (cached)", flush=True)
        return
    # Check if already extracted by earlier step under RAW_DIR/tvos26
    existing_kc = list((RAW_DIR / "tvos26").rglob("kernelcache.release.j105a")) if (RAW_DIR / "tvos26").exists() else []
    existing_ave = list((RAW_DIR / "tvos26").rglob("AppleAVE2FW_H9.im4p")) if (RAW_DIR / "tvos26").exists() else []
    if existing_kc and existing_ave:
        shutil.copy2(existing_kc[0], kc_dst)
        shutil.copy2(existing_ave[0], ave_dst)
    else:
        tmp_out = RAW_DIR / "tvos26"
        tmp_out.mkdir(parents=True, exist_ok=True)
        subprocess.check_call(
            [
                _resolve_ipsw_bin(),
                "extract",
                "--remote",
                "--pattern",
                "kernelcache|AppleAVE2FW_H9",
                TVOS26_OTA_URL,
                "--output",
                str(tmp_out),
            ],
            env=a10_host.tool_env(),
        )
        existing_kc = list(tmp_out.rglob("kernelcache.release.j105a"))
        existing_ave = list(tmp_out.rglob("AppleAVE2FW_H9.im4p"))
        if not existing_kc or not existing_ave:
            raise RuntimeError("tvOS 26.6.1 remote extraction did not yield kernelcache + AVE")
        shutil.copy2(existing_kc[0], kc_dst)
        shutil.copy2(existing_ave[0], ave_dst)
    assert _verify_im4p_or_macho(kc_dst), f"Invalid kernelcache IM4P: {kc_dst}"
    assert _verify_im4p_or_macho(ave_dst), f"Invalid AVE IM4P: {ave_dst}"
    print(f"OK   tvOS 26.6.1 kernelcache ({kc_dst.stat().st_size} B) & AVE ({ave_dst.stat().st_size} B)", flush=True)


def _patch_macho_platform_to_ios(bin_path: Path) -> None:
    """Rewrite LC_BUILD_VERSION platform from tvOS (3) to iOS (2) in place."""
    buf = bytearray(bin_path.read_bytes())
    magic, _, _, _, ncmds, _, _, _ = struct.unpack_from("<IIIIIIII", buf, 0)
    if magic != 0xFEEDFACF:
        raise RuntimeError(f"Not 64-bit Mach-O: {bin_path}")
    off = 32
    patched = 0
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", buf, off)
        if cmd == 0x32:  # LC_BUILD_VERSION
            struct.pack_into("<I", buf, off + 8, 2)  # PLATFORM_IOS
            patched += 1
        off += cmdsize
    if not patched:
        raise RuntimeError(f"No LC_BUILD_VERSION found in {bin_path}")
    bin_path.write_bytes(buf)
    os.chmod(bin_path, 0o755)


def _adhoc_sign_binary(bin_path: Path, bundle_id: str) -> None:
    """Ad-hoc sign a Mach-O binary on macOS (codesign) or Linux (ldid)."""
    sign_env = a10_host.tool_env()
    if sys.platform == "darwin" and shutil.which("codesign"):
        subprocess.check_call(
            ["codesign", "-f", "-s", "-", "-i", bundle_id, str(bin_path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=sign_env,
        )
    else:
        ldid_bin = a10_host.find_host_bin("ldid") or shutil.which("ldid")
        if not ldid_bin:
            raise RuntimeError("Neither codesign nor ldid available to sign AGXMetalA10")
        subprocess.check_call(
            [ldid_bin, f"-I{bundle_id}", "-S", str(bin_path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=sign_env,
        )
    os.chmod(bin_path, 0o755)


def cmd_tvos26_agx(ipsw_dir: Path) -> None:
    """Dynamically extract iOS 26-compatible AGXMetalA10.bundle (Metal 373.7.0) from tvOS 26.6.1 OTA."""
    bundle_dst = TVOS26_AGX_DIR / "files" / "System" / "Library" / "Extensions" / "AGXMetalA10.bundle"
    bin_dst = bundle_dst / "AGXMetalA10"
    stamp = TVOS26_AGX_DIR / ".complete"
    version = "compute_dispatch=uniform-v1"
    if (stamp.is_file() and version in stamp.read_text().splitlines() and bin_dst.is_file()
            and (bundle_dst / "ds.g9g").is_file() and (bundle_dst / "metal_rt.metallib").is_file()):
        print("SKIP tvOS 26.6.1 AGXMetalA10.bundle (cached)", flush=True)
        return

    TVOS26_AGX_DIR.mkdir(parents=True, exist_ok=True)
    ipsw_bin = _resolve_ipsw_bin()
    sign_env = a10_host.tool_env()

    # Check if already extracted in build/d111_ios26/deps/tvos26_agx or local OTA zip
    pre_dir = REPO_ROOT / "build" / "d111_ios26" / "deps" / "tvos26_agx"
    pre_bundle = pre_dir / "23L781__AppleTV6,2" / "System" / "Library" / "Extensions" / "AGXMetalA10.bundle"
    pre_dsc = pre_dir / "dsc" / "23L781__AppleTV6,2" / "System" / "Library" / "Caches" / "com.apple.dyld" / "dyld_shared_cache_arm64"
    extractor_py = Path(__file__).resolve().parent / "ygr_extract_agx_runnable.py"

    work_dir = TVOS26_AGX_DIR / "_work"
    src_bundle: Optional[Path] = None
    src_bin: Optional[Path] = None
    if pre_bundle.is_dir() and pre_dsc.is_file():
        src_bundle = pre_bundle
        bin_out = work_dir / "bin"
        bin_out.mkdir(parents=True, exist_ok=True)
        src_bin = bin_out / "AGXMetalA10"
        print(f"EXT  runnable AGXMetalA10 from {pre_dsc.name} via ygr_extract_agx_runnable.py...", flush=True)
        subprocess.check_call([sys.executable, str(extractor_py), str(pre_dsc), str(src_bin)], env=sign_env)
    else:
        ota_local = _find_ipsw(ipsw_dir, "tvos26_ota")
        if ota_local is None and ipsw_dir.is_dir():
            cands = sorted(ipsw_dir.glob("*23L781*OTA*.zip")) + sorted(ipsw_dir.glob("AppleTV6,2*26.6.1*.zip"))
            if cands:
                ota_local = cands[0]
        if work_dir.exists():
            shutil.rmtree(work_dir)
        work_dir.mkdir(parents=True, exist_ok=True)
        if ota_local is None:
            ota_local = work_dir / "AppleTV6,2_26.6.1_23L781_OTA.zip"
            print(f"GET  tvOS 26.6.1 (23L781) OTA for AGXMetalA10...", flush=True)
            _scripts_dir = str(REPO_ROOT / "scripts")
            if _scripts_dir not in sys.path:
                sys.path.insert(0, _scripts_dir)
            try:
                import ygr_dl as _ygr_dl  # type: ignore
                _ygr_dl.download_file_fast(TVOS26_OTA_URL, ota_local, label="tvOS 26.6.1 OTA (AGXMetalA10)")
            except Exception:
                subprocess.check_call(["curl", "-fL", "--retry", "3", "-o", str(ota_local), TVOS26_OTA_URL])
        print(f"EXT  tvOS 26.6.1 AGXMetalA10.bundle from {ota_local.name}...", flush=True)
        subprocess.check_call(
            [ipsw_bin, "ota", "extract", str(ota_local), "--pattern", "AGXMetalA10", "--confirm", "--output", str(work_dir / "bundle")],
            env=sign_env,
        )
        print(f"EXT  tvOS 26.6.1 dyld_shared_cache_arm64 from {ota_local.name}...", flush=True)
        subprocess.check_call(
            [ipsw_bin, "ota", "extract", str(ota_local), "--dyld", "--confirm", "--output", str(work_dir / "dsc")],
            env=sign_env,
        )
        found_bundles = list((work_dir / "bundle").rglob("AGXMetalA10.bundle"))
        found_dscs = sorted(p for p in (work_dir / "dsc").rglob("dyld_shared_cache_arm64") if p.is_file())
        if not found_bundles or not found_dscs:
            raise RuntimeError("tvOS 26.6.1 OTA extraction did not yield AGXMetalA10.bundle + DSC")
        main_dscs = [p for p in found_dscs if "DriverKit" not in p.parts and "com.apple.dyld" in p.parts]
        if not main_dscs:
            main_dscs = [p for p in found_dscs if "DriverKit" not in p.parts]
        src_dsc = main_dscs[0] if main_dscs else found_dscs[0]
        src_bundle = found_bundles[0]
        bin_out = work_dir / "bin"
        bin_out.mkdir(parents=True, exist_ok=True)
        src_bin = bin_out / "AGXMetalA10"
        print(f"EXT  runnable AGXMetalA10 from {src_dsc} via ygr_extract_agx_runnable.py...", flush=True)
        subprocess.check_call([sys.executable, str(extractor_py), str(src_dsc), str(src_bin)], env=sign_env)
        if not src_bin.is_file():
            raise RuntimeError("ygr_extract_agx_runnable.py did not yield AGXMetalA10 binary")

    if bundle_dst.exists():
        shutil.rmtree(bundle_dst)
    bundle_dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src_bundle, bundle_dst, symlinks=True)

    # Remove stale tvOS _CodeSignature before modifying Info.plist and re-signing
    old_cs = bundle_dst / "_CodeSignature"
    if old_cs.exists():
        shutil.rmtree(old_cs)

    # Normalize Info.plist for iPhoneOS arm64 BEFORE signing so bundle hash matches
    info_p = bundle_dst / "Info.plist"
    if info_p.is_file():
        pl = plistlib.loads(info_p.read_bytes())
        pl["CFBundleSupportedPlatforms"] = ["iPhoneOS"]
        pl["DTPlatformName"] = "iphoneos"
        pl["DTPlatformVersion"] = "26.6.1"
        pl["DTSDKBuild"] = "23G73"
        pl["DTSDKName"] = "iphoneos26.6.internal"
        pl["UIDeviceFamily"] = [1]
        pl["UIRequiredDeviceCapabilities"] = ["arm64"]
        info_p.write_bytes(plistlib.dumps(pl, fmt=plistlib.FMT_BINARY))

    # Ensure ds.g9p exists alongside ds.g9g (byte-identical A10/A10X shader binary)
    g9g = bundle_dst / "ds.g9g"
    g9p = bundle_dst / "ds.g9p"
    if g9g.is_file() and not g9p.is_file():
        shutil.copy2(g9g, g9p)

    # Copy extracted Metal 373.7.0 AGXMetalA10 binary, ensure iOS platform, and ad-hoc sign LAST
    shutil.copy2(src_bin, bin_dst)
    _patch_macho_platform_to_ios(bin_dst)
    _adhoc_sign_binary(bin_dst, "com.apple.AGXMetalA10")

    # Clean work dir (keep cache small)
    if work_dir.exists():
        shutil.rmtree(work_dir, ignore_errors=True)

    n_files = sum(1 for p in bundle_dst.rglob("*") if p.is_file())
    stamp.write_text(f"files={n_files}\nbin_size={bin_dst.stat().st_size}\n{version}\n")
    print(f"OK   tvOS 26.6.1 AGXMetalA10.bundle ready ({n_files} files, AGXMetalA10={bin_dst.stat().st_size} B, platform=iOS)", flush=True)


def cmd_small(ipsw_dir: Path) -> None:
    specs = [
        ("ipad_pro_26.7.5", ["j317ap", "j317xap"], [("KernelCache", "kernelcache_26.7.5.im4p"), ("DeviceTree", "dt_26.7.5_j317ap.im4p"), ("StaticTrustCache", "tc_26.7.5.im4p")]),
        ("se2_26.6.2", ["d79ap"], [("KernelCache", "kernelcache_se2_26.6.2.im4p"), ("DeviceTree", "dt_se2_26.6.2.im4p")]),
        ("ipad7_18.7.13", ["j171ap"], [("KernelCache", "kernelcache_18.7.13.im4p"), ("DeviceTree", "dt_18.7.13_j171ap.im4p"), ("AVE", "AVE18.im4p"), ("SEP", "sep_18.7.13_j171ap.im4p")]),
        ("ipad7_17.7", ["j171ap"], [("KernelCache", "kernelcache_17.7_j171ap.im4p"), ("DeviceTree", "dt_17.7_j171ap.im4p"), ("RestoreRamDisk", "rd17_ipad7.dmg"), ("SEP", "sep_17.7_j171ap.im4p")]),
        ("ipadpro2_17.7", ["j121ap"], [("KernelCache", "kernelcache_17.7_j121ap.im4p"), ("SEP", "sep_17.7_j121ap.im4p")]),
        ("ipadpro2_17.7.11", ["j121ap"], [("KernelCache", "kernelcache_17.7.11_j121ap.im4p")]),
        ("iphone8_16.6", ["d20ap", "d201ap"], [("KernelCache", "kernelcache_16.6_d20.im4p")]),
        ("iphone7p_15.8.8", ["d111ap"], [("KernelCache", "kernelcache_15.8.8_d111ap.im4p"), ("DeviceTree", "dt_15.8.8_d111ap.im4p"), ("LLB", "LLB.d11.im4p"), ("AOP", "aop_d111ap.im4p"), ("iBEC", "iBEC.d11.im4p"), ("iBSS", "iBSS.d11.im4p"), ("RestoreRamDisk", "rd15_d111.dmg")]),
        ("iphone7p_15.8.8", ["d11ap"], [("KernelCache", "kernelcache_15.8.8_d11ap.im4p"), ("DeviceTree", "dt_15.8.8_d11ap.im4p"), ("LLB", "LLB.d11.im4p"), ("AOP", "aop_d11ap.im4p"), ("iBEC", "iBEC.d11.im4p"), ("iBSS", "iBSS.d11.im4p")]),
        ("iphone7_15.8.8", ["d101ap"], [("KernelCache", "kernelcache_15.8.8_d101ap.im4p"), ("DeviceTree", "dt_15.8.8_d101ap.im4p"), ("LLB", "LLB.d10.im4p"), ("AOP", "aop_d101ap.im4p"), ("iBEC", "iBEC.d10.im4p"), ("iBSS", "iBSS.d10.im4p"), ("RestoreRamDisk", "rd15_d101.dmg")]),
        ("iphone7_15.8.8", ["d10ap"], [("KernelCache", "kernelcache_15.8.8_d10ap.im4p"), ("DeviceTree", "dt_15.8.8_d10ap.im4p"), ("LLB", "LLB.d10.im4p"), ("AOP", "aop_d10ap.im4p"), ("iBEC", "iBEC.d10.im4p"), ("iBSS", "iBSS.d10.im4p")]),
    ]
    extracted = []
    for tag, dclasses, items in specs:
        zf, entries, url = _open_ipsw_member_ctx(ipsw_dir, tag)
        try:
            bm_dst = RAW_DIR / f"BuildManifest_{tag}.plist"
            _ipsw_extract_member(zf, entries, url, "BuildManifest.plist", bm_dst)
            bm = plistlib.loads(bm_dst.read_bytes())
            ident = _pick_identity(bm, dclasses)
            update_ident = _pick_identity(bm, dclasses, behavior="update")
            if not ident:
                raise RuntimeError(f"No BuildIdentity for {tag} ({dclasses})")
            names = _ipsw_namelist(zf, entries)
            for mkey, out_name in items:
                use_ident = update_ident if (mkey == "RestoreRamDisk" and update_ident) else ident
                mp = _manifest_path(use_ident, mkey)
                if not mp:
                    # Fallback for AVE path inside ipad7 18.7.13
                    if mkey == "AVE" and "Firmware/ave/AppleAVE2FW_H9.im4p" in names:
                        mp = "Firmware/ave/AppleAVE2FW_H9.im4p"
                    else:
                        print(f"WARN {tag}: missing manifest key {mkey}", flush=True)
                        continue
                dst = RAW_DIR / out_name
                _ipsw_extract_member(zf, entries, url, mp, dst)
                extracted.append(out_name)
            # Extract Cryptex metadata if present in 26.7.5 or 18.7.13
            if tag in ("ipad_pro_26.7.5", "ipad7_18.7.13"):
                for n in names:
                    if ("cryptex" in n.lower() or "trustcache" in n.lower() or "root_hash" in n.lower()) and n.endswith((".trustcache", ".root_hash", ".im4p")):
                        if "SystemOS" in n or "AppOS" in n or "StaticTrustCache" in n:
                            base = n.replace("/", "_")
                            _ipsw_extract_member(zf, entries, url, n, RAW_DIR / f"{tag}_{base}")
        finally:
            if zf is not None:
                zf.close()
    (RAW_DIR / ".small.complete").write_text("\n".join(extracted) + "\n")
    print(f"OK   small: {len(extracted)} firmware components ready in {RAW_DIR}", flush=True)


def cmd_images26(ipsw_dir: Path) -> None:
    zf, entries, url = _open_ipsw_member_ctx(ipsw_dir, "ipad_pro_26.7.5")
    bm_path = RAW_DIR / "BuildManifest_ipad_pro_26.7.5.plist"
    try:
        if not bm_path.is_file():
            _ipsw_extract_member(zf, entries, url, "BuildManifest.plist", bm_path)
        bm = plistlib.loads(bm_path.read_bytes())
        ident = _pick_identity(bm, ["j317ap", "j317xap"])
        if not ident:
            raise RuntimeError("No BuildIdentity in iPadOS 26.7.5 BuildManifest")
        targets = [
            ("OS", "root.dmg", 2 * 1024 ** 3),
            ("Cryptex1,SystemOS", "os.dmg", 1 * 1024 ** 3),
            ("Cryptex1,AppOS", "app.dmg", 10 * 1024 ** 2),
        ]
        for mkey, out_name, min_cached_bytes in targets:
            out_dmg = IMG26_DIR / out_name
            if out_dmg.is_file() and out_dmg.stat().st_size >= min_cached_bytes:
                print(f"SKIP 26images/{out_name} (cached)", flush=True)
                continue
            mp = _manifest_path(ident, mkey)
            if not mp:
                raise RuntimeError(f"Missing {mkey} in iPadOS 26.7.5 manifest")
            if mp.endswith(".aea"):
                tmp_aea = IMG26_DIR / Path(mp).name
                print(f"EXT  {mp} -> {tmp_aea.name}...", flush=True)
                try:
                    _ipsw_extract_member(zf, entries, url, mp, tmp_aea)
                    _decrypt_aea(
                        tmp_aea,
                        out_dmg,
                        redownload_fn=lambda _mp=mp, _a=tmp_aea: _ipsw_extract_member(zf, entries, url, _mp, _a),
                    )
                finally:
                    if tmp_aea.exists():
                        tmp_aea.unlink()
            else:
                print(f"EXT  {mp} -> {out_name}...", flush=True)
                _ipsw_extract_member(zf, entries, url, mp, out_dmg)
                print(f"OK   {out_name} ({out_dmg.stat().st_size / (1024**3):.2f} GiB)", flush=True)
        # Extract Cryptex1 root_hash and trustcache IM4Ps alongside the DMGs
        cx_meta_targets = [
            ("Cryptex1,AppVolume", "app.dmg.root_hash"),
            ("Cryptex1,AppTrustCache", "app.dmg.trustcache"),
            ("Cryptex1,SystemVolume", "os.dmg.root_hash"),
            ("Cryptex1,SystemTrustCache", "os.dmg.trustcache"),
        ]
        for mkey, out_name in cx_meta_targets:
            out_meta = IMG26_DIR / out_name
            if out_meta.is_file() and out_meta.stat().st_size > 0:
                print(f"SKIP 26images/{out_name} (cached)", flush=True)
                continue
            mp = _manifest_path(ident, mkey)
            if not mp:
                raise RuntimeError(f"Missing {mkey} in iPadOS 26.7.5 manifest")
            print(f"EXT  {mp} -> {out_name}...", flush=True)
            _ipsw_extract_member(zf, entries, url, mp, out_meta)
        meta = {}
        for mkey in (
            "Cryptex1,SystemOS",
            "Cryptex1,AppOS",
            "Cryptex1,SystemVolume",
            "Cryptex1,AppVolume",
            "Cryptex1,SystemTrustCache",
            "Cryptex1,AppTrustCache",
            "OS",
        ):
            mp = _manifest_path(ident, mkey)
            if mp:
                meta[mkey] = mp
        (IMG26_DIR / "manifest_map.json").write_text(json.dumps(meta, indent=2) + "\n")
    finally:
        if zf is not None:
            zf.close()
    (IMG26_DIR / ".complete").write_text("ok\n")
    print(f"OK   26images complete in {IMG26_DIR}", flush=True)


def _extract_donor_subset(tmp_dmg: Path, out_files: Path, subset: list[str], label: str) -> tuple[int, int]:
    out_files.mkdir(parents=True, exist_ok=True)
    if a10_host.IS_LINUX:
        print(f"APFS extracting {label} subset via apfs-tool (userspace)...", flush=True)
        return a10_host.extract_apfs_subset_linux(
            str(tmp_dmg),
            str(out_files),
            matcher=_prefix_matcher(subset),
        )
    dev = None
    try:
        dev, mnt = _attach_dmg(tmp_dmg)
        return _copy_tree_subset(Path(mnt), out_files, subset)
    finally:
        if dev:
            _detach_dmg(dev)


SE2_STAMP_VER = "se2-v2-bkdm1-staged-appsigs"
DONORS18_STAMP_VER = "donors18-v3-runnable18-cam-clean"


def _stamp_has(stamp: Path, marker: str) -> bool:
    return stamp.is_file() and marker in stamp.read_text(encoding="utf-8", errors="ignore").splitlines()


def cmd_se2_subset(ipsw_dir: Path) -> None:
    stamp = SE2_DIR / ".complete"
    bkdm_dst = SE2_DIR / "files" / "usr" / "lib" / "libBKDM1.dylib"
    if _stamp_has(stamp, SE2_STAMP_VER) and bkdm_dst.is_file() and bkdm_dst.stat().st_size > 100000:
        print("SKIP se2_26 (cached)", flush=True)
        return
    SE2_DIR.mkdir(parents=True, exist_ok=True)
    zf, entries, url = _open_ipsw_member_ctx(ipsw_dir, "se2_26.6.2")
    tmp_aea: Optional[Path] = None
    tmp_dmg = SE2_DIR / "_se2_root_tmp.dmg"
    try:
        bm_dst = RAW_DIR / "BuildManifest_se2_26.6.2.plist"
        if not bm_dst.is_file():
            _ipsw_extract_member(zf, entries, url, "BuildManifest.plist", bm_dst)
        bm = plistlib.loads(bm_dst.read_bytes())
        ident = _pick_identity(bm, ["d79ap"])
        os_path = _manifest_path(ident, "OS")
        if not os_path:
            raise RuntimeError("Missing OS DMG in SE 2 26.6.2 IPSW")
        tmp_aea = SE2_DIR / Path(os_path).name
        print(f"EXT  SE2 {os_path}...", flush=True)
        try:
            _ipsw_extract_member(zf, entries, url, os_path, tmp_aea)
            _decrypt_aea(
                tmp_aea,
                tmp_dmg,
                redownload_fn=lambda _mp=os_path, _a=tmp_aea: _ipsw_extract_member(zf, entries, url, _mp, _a),
            )
        finally:
            if tmp_aea is not None and tmp_aea.exists():
                tmp_aea.unlink()
        subset = [
            "Applications/Setup.app",
            "Applications/RemotePaymentPassActionsService.app",
            "Applications/MobilePhone.app",
            "Applications/MobileSMS.app",
            "Applications/Camera.app",
            "Applications/Compass.app",
            "Applications/Passbook.app",
            "Applications/SIMSetupUIService.app",
            "Library/Wallpaper",
            "private/var/staged_system_apps",
            "System/Library/AppSignatures",
            "System/Library/Carrier Bundles",
            "System/Library/CountryBundles/iPhone",
            "System/Library/Audio/Plug-Ins/HAL/CarPlayHalogen.driver",
            "System/Library/Frameworks/CoreTelephony.framework",
            "System/Library/PrivateFrameworks/CorePhoneNumbers.framework",
            "System/Library/PrivateFrameworks/TelephonyUtilities.framework",
            "System/Library/PrivateFrameworks/SettingsCellularUI.framework",
            "System/Library/PrivateFrameworks/PreferencesUI.framework",
            "System/Library/PrivateFrameworks/Preferences.framework",
            "System/Library/PrivateFrameworks/TelephonyUI.framework",
            "System/Library/PrivateFrameworks/SIMSetupSupport.framework",
            "System/Library/PrivateFrameworks/WirelessDiagnostics.framework",
            "System/Library/PrivateFrameworks/TelephonyPreferences.framework",
            "System/Library/PrivateFrameworks/TextInputUI.framework/KBLayouts_iPhone.dat",
            "System/Library/TextInput/KBLayouts_iPhone.dat",
            "System/Library/PreferenceBundles/CarrierSettings.bundle",
            "System/Library/PreferenceBundles/AirPortSettings.bundle",
            "System/Library/PreferenceBundles/VPNPreferences.bundle",
            "System/Library/PreferenceBundles/KeyboardSettings.bundle",
            "System/Library/PreferenceBundles/AccountSettings",
            "System/Library/PreferenceBundles/CallingLineIdRestrictionTelephonySettings.bundle",
            "System/Library/LocationBundles",
            "System/Library/SpringBoardPlugins",
            "System/Library/CoreServices/SpringBoard.app",
            "System/Library/CoreServices/AssistiveTouch.app",
            "System/Library/LaunchDaemons/com.apple.biometrickitd.mesa.plist",
            "System/Library/ThermalMonitor/D79AP-Info.plist",
            "System/Library/PrivateFrameworks/BiometricKitUI.framework/Enrollment-rings-alpha~iphone.mov",
            "usr/sbin/fairplayd.H2",
        ]
        n_files, n_links = _extract_donor_subset(tmp_dmg, SE2_DIR / "files", subset, "se2_26")

        # Dynamically extract standalone runnable arm64 libBKDM1.dylib from SE 2 26.6.2 SystemOS DSC.
        sys_os_path = _manifest_path(ident, "Cryptex1,SystemOS")
        if not sys_os_path:
            raise RuntimeError("Missing Cryptex1,SystemOS DMG in SE 2 26.6.2 IPSW for libBKDM1.dylib")
        tmp_sys_aea = SE2_DIR / Path(sys_os_path).name
        tmp_sys_dmg = SE2_DIR / "_se2_sysos_tmp.dmg"
        bkdm_extractor = Path(__file__).resolve().parent / "ygr_extract_bkdm1_runnable.py"
        try:
            print(f"EXT  SE2 SystemOS {sys_os_path} (for runnable libBKDM1.dylib)...", flush=True)
            _ipsw_extract_member(zf, entries, url, sys_os_path, tmp_sys_aea)
            _decrypt_aea(
                tmp_sys_aea,
                tmp_sys_dmg,
                redownload_fn=lambda _mp=sys_os_path, _a=tmp_sys_aea: _ipsw_extract_member(zf, entries, url, _mp, _a),
            )

            def _run_bkdm_extract(dsc_dir: Path) -> None:
                dsc_p = None
                for cname in ("dyld_shared_cache_arm64e", "dyld_shared_cache_arm64"):
                    cand = dsc_dir / cname
                    if cand.is_file():
                        dsc_p = cand
                        break
                if dsc_p is None:
                    raise RuntimeError(f"No dyld_shared_cache found in SE2 SystemOS under {dsc_dir}")
                print(f"EXT  runnable libBKDM1.dylib from {dsc_p.name} via ygr_extract_bkdm1_runnable.py...", flush=True)
                subprocess.check_call(
                    [sys.executable, str(bkdm_extractor), str(dsc_p), str(bkdm_dst)],
                    env=a10_host.tool_env(),
                )
                _adhoc_sign_binary(bkdm_dst, "com.apple.BiometricKit.BKDM1")

            if not a10_host.IS_LINUX:
                dev_s, mnt_s = _attach_dmg(tmp_sys_dmg)
                try:
                    _run_bkdm_extract(Path(mnt_s) / "System/Library/Caches/com.apple.dyld")
                finally:
                    _detach_dmg(dev_s)
            else:
                apfs_tool = a10_host.find_host_bin("apfs-tool")
                if not apfs_tool:
                    raise RuntimeError("Missing apfs-tool on Linux to extract SE 2 SystemOS DSC for libBKDM1.dylib")
                tmp_dsc_dir = SE2_DIR / "_tmp_se2_dsc_linux"
                if tmp_dsc_dir.exists():
                    shutil.rmtree(tmp_dsc_dir)
                tmp_dsc_dir.mkdir(parents=True)
                try:
                    subprocess.check_call(
                        [apfs_tool, str(tmp_sys_dmg), "-q", "extractall", "/System/Library/Caches/com.apple.dyld", str(tmp_dsc_dir)],
                        env=a10_host.tool_env(),
                    )
                    _run_bkdm_extract(tmp_dsc_dir)
                finally:
                    shutil.rmtree(tmp_dsc_dir, ignore_errors=True)
            n_files += 1
        finally:
            for p_clean in (tmp_sys_aea, tmp_sys_dmg):
                if p_clean.exists():
                    p_clean.unlink()

        stamp.write_text(f"files={n_files}\nlinks={n_links}\n{SE2_STAMP_VER}\n", encoding="utf-8")
        print(f"OK   se2_26 extracted {n_files} files, {n_links} links (+ runnable libBKDM1.dylib)", flush=True)
    finally:
        if zf is not None:
            zf.close()
        if tmp_aea is not None and tmp_aea.exists():
            tmp_aea.unlink()
        if tmp_dmg.exists():
            tmp_dmg.unlink()


def cmd_a10_18_donors(ipsw_dir: Path) -> None:
    stamp = DONORS18_DIR / ".complete"
    lib18_dir = DONORS18_DIR / "files" / "usr" / "lib" / "18"
    stray_bad = (
        DONORS18_DIR / "files" / "usr" / "lib" / "libTelephonyUtilDynamic.dylib",
        DONORS18_DIR / "files" / "usr" / "lib" / "libATCommandStudioDynamic.dylib",
    )
    if (
        _stamp_has(stamp, DONORS18_STAMP_VER)
        and lib18_dir.is_dir()
        and len(list(lib18_dir.glob("*.dylib"))) >= 20
        and not any(p.exists() for p in stray_bad)
    ):
        print("SKIP a10_18_donors (cached)", flush=True)
        return
    DONORS18_DIR.mkdir(parents=True, exist_ok=True)
    # Remove any legacy stray root usr/lib baseband dylibs extracted by older ipsw-dyld runs.
    for stale in stray_bad:
        if stale.exists() or stale.is_symlink():
            stale.unlink()

    zf, entries, url = _open_ipsw_member_ctx(ipsw_dir, "ipad7_18.7.13")
    tmp_aea: Optional[Path] = None
    tmp_dmg = DONORS18_DIR / "_ipad7_18_tmp.dmg"
    try:
        bm_dst = RAW_DIR / "BuildManifest_ipad7_18.7.13.plist"
        if not bm_dst.is_file():
            _ipsw_extract_member(zf, entries, url, "BuildManifest.plist", bm_dst)
        bm = plistlib.loads(bm_dst.read_bytes())
        ident = _pick_identity(bm, ["j171ap"])
        os_path = _manifest_path(ident, "OS")
        if not os_path:
            raise RuntimeError("Missing OS DMG in iPad 7 18.7.13 IPSW")
        tmp_aea = DONORS18_DIR / Path(os_path).name
        print(f"EXT  iPad7 18.7.13 {os_path}...", flush=True)
        try:
            _ipsw_extract_member(zf, entries, url, os_path, tmp_aea)
            _decrypt_aea(
                tmp_aea,
                tmp_dmg,
                redownload_fn=lambda _mp=os_path, _a=tmp_aea: _ipsw_extract_member(zf, entries, url, _mp, _a),
            )
        finally:
            if tmp_aea is not None and tmp_aea.exists():
                tmp_aea.unlink()
        subset = [
            "System/Library/Extensions/AGXMetalA10.bundle",
            "System/Library/PrivateFrameworks/H9ISPServices.framework",
            "System/Library/MediaCapture/H9ISP.mediacapture",
            "System/Library/VideoProcessors/GNR.videoprocessor",
            "System/Library/VideoProcessors/HDR.videoprocessor",
            "System/Library/PrivateFrameworks/CoreTelephony.framework",
        ]
        n_files, n_links = _extract_donor_subset(tmp_dmg, DONORS18_DIR / "files", subset, "a10_18_donors")

        # Extract arm64 ISP/VideoProcessor binaries + 20 runnable /usr/lib/18/*.dylib from 18.7.13 SystemOS DSC.
        sys_os_path = _manifest_path(ident, "Cryptex1,SystemOS")
        if sys_os_path:
            tmp_sys_aea = DONORS18_DIR / Path(sys_os_path).name
            tmp_sys_dmg = DONORS18_DIR / "_tmp_os18.dmg"
            bb18_extractor = Path(__file__).resolve().parent / "ygr_extract_18_baseband_runnable.py"
            try:
                print(f"EXT  iPad7 18.7.13 SystemOS {sys_os_path} (ISP + runnable 18 baseband stack)...", flush=True)
                _ipsw_extract_member(zf, entries, url, sys_os_path, tmp_sys_aea)
                _decrypt_aea(
                    tmp_sys_aea,
                    tmp_sys_dmg,
                    redownload_fn=lambda _mp=sys_os_path, _a=tmp_sys_aea: _ipsw_extract_member(zf, entries, url, _mp, _a),
                )
                cam_dst_rels = [
                    "System/Library/PrivateFrameworks/H9ISPServices.framework/H9ISPServices",
                    "System/Library/MediaCapture/H9ISP.mediacapture",
                    "System/Library/VideoProcessors/GNR.videoprocessor",
                    "System/Library/VideoProcessors/HDR.videoprocessor",
                ]

                def _extract_from_dsc_dir(dsc_dir: Path) -> int:
                    added = 0
                    dsc_p = dsc_dir / "dyld_shared_cache_arm64"
                    if not dsc_p.is_file():
                        return 0
                    sign_env = a10_host.tool_env()
                    files_root = DONORS18_DIR / "files"

                    # Extract 20 runnable /usr/lib/18/*.dylib + 4 runnable camera/ISP binaries
                    # in one pass via slide-v2 0x4000-fixed ygr_extract_18_baseband_runnable.py.
                    if lib18_dir.exists():
                        shutil.rmtree(lib18_dir)
                    lib18_dir.mkdir(parents=True, exist_ok=True)
                    print(
                        f"EXT  20 runnable /usr/lib/18/*.dylib + 4 camera/ISP binaries from {dsc_p.name} "
                        f"via ygr_extract_18_baseband_runnable.py...",
                        flush=True,
                    )
                    subprocess.check_call(
                        [
                            sys.executable,
                            str(bb18_extractor),
                            str(dsc_p),
                            str(lib18_dir),
                            "--include-camera",
                            "--files-root",
                            str(files_root),
                            "--no-sign",
                        ],
                        env=sign_env,
                    )
                    bb_dylibs = sorted(lib18_dir.glob("*.dylib"))
                    if len(bb_dylibs) != 20:
                        raise RuntimeError(f"Expected 20 runnable /usr/lib/18/*.dylib, got {len(bb_dylibs)}")
                    for dp in bb_dylibs:
                        _adhoc_sign_binary(dp, f"com.apple.telephony.18.{dp.stem}")
                        added += 1

                    for dst_rel in cam_dst_rels:
                        cam_p = files_root / dst_rel
                        if not cam_p.is_file() or cam_p.stat().st_size == 0:
                            raise RuntimeError(f"Missing extracted runnable camera binary: {cam_p}")
                        _adhoc_sign_binary(cam_p, f"com.apple.a10donor.{cam_p.stem}")
                        added += 1
                    return added

                if not a10_host.IS_LINUX:
                    dev_s, mnt_s = _attach_dmg(tmp_sys_dmg)
                    try:
                        n_files += _extract_from_dsc_dir(Path(mnt_s) / "System/Library/Caches/com.apple.dyld")
                    finally:
                        _detach_dmg(dev_s)
                else:
                    apfs_tool = a10_host.find_host_bin("apfs-tool")
                    if apfs_tool:
                        tmp_dsc_dir = DONORS18_DIR / "_tmp_dsc_linux"
                        if tmp_dsc_dir.exists():
                            shutil.rmtree(tmp_dsc_dir)
                        tmp_dsc_dir.mkdir(parents=True)
                        try:
                            subprocess.check_call(
                                [apfs_tool, str(tmp_sys_dmg), "-q", "extractall", "/System/Library/Caches/com.apple.dyld", str(tmp_dsc_dir)],
                                env=a10_host.tool_env(),
                            )
                            n_files += _extract_from_dsc_dir(tmp_dsc_dir)
                        finally:
                            shutil.rmtree(tmp_dsc_dir, ignore_errors=True)
            finally:
                for p_clean in (tmp_sys_aea, tmp_sys_dmg):
                    if p_clean.exists():
                        p_clean.unlink()

        stamp.write_text(f"files={n_files}\nlinks={n_links}\n{DONORS18_STAMP_VER}\n", encoding="utf-8")
        print(f"OK   a10_18_donors extracted {n_files} files, {n_links} links (20 runnable /usr/lib/18/*.dylib)", flush=True)
    finally:
        if zf is not None:
            zf.close()
        if tmp_aea is not None and tmp_aea.exists():
            tmp_aea.unlink()
        if tmp_dmg.exists():
            tmp_dmg.unlink()


def cmd_15files(ipsw_dir: Path, board: str) -> None:
    board = board.lower()
    sub_map = {
        "d111ap": ("iphone7p_15.8.8", "15files_d111"),
        "d11ap": ("iphone7p_15.8.8", "15files_d11"),
        "d101ap": ("iphone7_15.8.8", "15files_d101"),
        "d10ap": ("iphone7_15.8.8", "15files_d10"),
    }
    if board not in sub_map:
        raise ValueError(f"Unsupported board for 15files extraction: {board}")
    tag, sub = sub_map[board]
    out_dir = DEPS_DIR / sub
    stamp = out_dir / ".complete"
    if stamp.is_file():
        print(f"SKIP {sub} (cached)", flush=True)
        return
    out_dir.mkdir(parents=True, exist_ok=True)
    zf, entries, url = _open_ipsw_member_ctx(ipsw_dir, tag)
    tmp_dmg = out_dir / "_ios15_tmp.dmg"
    try:
        bm_dst = RAW_DIR / f"BuildManifest_{tag}.plist"
        if not bm_dst.is_file():
            _ipsw_extract_member(zf, entries, url, "BuildManifest.plist", bm_dst)
        bm = plistlib.loads(bm_dst.read_bytes())
        ident = _pick_identity(bm, [board])
        os_path = _manifest_path(ident, "OS")
        if not os_path:
            raise RuntimeError(f"Missing OS DMG in {tag}")
        print(f"EXT  {tag} {os_path}...", flush=True)
        _ipsw_extract_member(zf, entries, url, os_path, tmp_dmg)
        subset = [
            "Library/Audio",
            "usr/share/firmware",
            "usr/share/yigitzra1n/cellular",
            "System/Library/Carrier Bundles",
            "System/Library/Audio",
            "System/Library/CoreServices/ThermalMonitor",
            "System/Library/ThermalMonitor",
            "System/Library/Extensions/AGXMetalA10.bundle",
            "System/Library/PrivateFrameworks/CoreSpeech.framework",
            "System/Library/PrivateFrameworks/Celestial.framework",
            "System/Library/PrivateFrameworks/CMCapture.framework",
            "System/Library/PrivateFrameworks/SensorKitHelper.framework",
            "System/Library/Frameworks/CoreMotion.framework",
        ]
        n_files, n_links = _extract_donor_subset(tmp_dmg, out_dir / "files", subset, sub)
        stamp.write_text(f"files={n_files}\nlinks={n_links}\n")
        print(f"OK   {sub} extracted {n_files} files, {n_links} links", flush=True)
    finally:
        if zf is not None:
            zf.close()
        if tmp_dmg.exists():
            tmp_dmg.unlink()


def main() -> int:
    ap = argparse.ArgumentParser(description="Fetch/extract iOS 26.7.5 A10 dependencies dynamically.")
    ap.add_argument(
        "mode",
        nargs="?",
        default="all",
        choices=["all", "tvos26", "tvos26_agx", "small", "26images", "se2", "donors18", "15files"],
    )
    ap.add_argument("--ipsw-dir", default=os.environ.get("YIGITZRA1N_IPSW_DIR", DEFAULT_IPSW_DIR))
    ap.add_argument("--board", default="d111ap", choices=["d111ap", "d101ap", "d11ap", "d10ap"])
    args = ap.parse_args()

    _ensure_dirs()
    ipsw_dir = Path(args.ipsw_dir)
    if args.mode in ("all", "tvos26"):
        cmd_tvos26()
    if args.mode in ("all", "tvos26_agx"):
        cmd_tvos26_agx(ipsw_dir)
    if args.mode in ("all", "small"):
        cmd_small(ipsw_dir)
    if args.mode in ("all", "26images"):
        cmd_images26(ipsw_dir)
    if args.mode in ("all", "se2"):
        cmd_se2_subset(ipsw_dir)
    if args.mode in ("all", "donors18"):
        cmd_a10_18_donors(ipsw_dir)
    if args.mode in ("all", "15files"):
        cmd_15files(ipsw_dir, args.board)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

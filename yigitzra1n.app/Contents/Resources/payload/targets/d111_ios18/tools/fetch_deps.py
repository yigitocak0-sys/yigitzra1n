#!/usr/bin/env python3
from __future__ import annotations
import concurrent.futures
import os
import plistlib
import shutil
import struct
import subprocess
import sys
import threading
import time
import urllib.request
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import a10_host

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
V5_ROOT = os.path.dirname(os.path.dirname(BASE))
DEPS_DIR = os.environ.get("YIGITZRA1N_A10_DEPS") or os.path.join(V5_ROOT, "build", "d111_ios18", "deps")
RAW = os.path.join(DEPS_DIR, "raw")
IMG18 = os.path.join(DEPS_DIR, "18images")
RESEARCH = os.path.join(DEPS_DIR, "research")

URLS = {
    "ipad7_18.7.12": "https://updates.cdn-apple.com/2026WinterFCS/97c69315-c496-45a3-9112-dca545d5188f/iPad_10.2_18.7.12_22H390_Restore.ipsw",
    "ipad7_17.7":    "https://updates.cdn-apple.com/2024FallFCS/fullrestores/062-78914/A081E8C4-D00A-4FC5-A650-A42EA1726236/iPad_10.2_17.7_21H16_Restore.ipsw",
    "iphone7p_15.8.8": "https://updates.cdn-apple.com/2025FallFCS/fullrestores/122-77525/29E86E57-1478-4ABD-BF2F-3CA41EF1CB7E/iPhone_5.5_P3_15.8.8_19H422_Restore.ipsw",
    "iphone7_15.8.8":  "https://updates.cdn-apple.com/2025FallFCS/fullrestores/122-77496/774C7319-F63C-4C05-9C6C-49F5F0966540/iPhone_4.7_P3_15.8.8_19H422_Restore.ipsw",
    "ipadpro2_17.7": "https://updates.cdn-apple.com/2024FallFCS/fullrestores/062-79162/2BF98484-9B71-4DCA-9957-68C168DBF85D/iPad_Pro_HFR_17.7_21H16_Restore.ipsw",
    "iphone8_16.6":  "https://updates.cdn-apple.com/2023SummerFCS/fullrestores/042-17993/4DBF8FAB-FDDB-4055-8F2E-D1C9245F38C7/iPhone_4.7_P3_16.6_20G75_Restore.ipsw",
    "ipadpro2_17.7.11": "https://updates.cdn-apple.com/2025SpringFCS/fullrestores/122-77166/DCA6CFE8-90E9-4B92-880D-3DE171798E40/iPad_Pro_HFR_17.7.11_21H461_Restore.ipsw",
}

def curl_range_bytes(url: str, start: int, end: int) -> bytes:
    last_err = None
    for attempt in range(4):
        cmd = [
            "curl", "-fsSL", "--retry", "5", "--retry-delay", "1",
            "--retry-all-errors", "--retry-connrefused", "--connect-timeout", "20",
            "-r", f"{start}-{end}", url,
        ]
        if attempt % 2 == 0:
            cmd.insert(1, "--http1.1")
        if attempt >= 1:
            cmd.insert(1, "-4")
        try:
            return subprocess.check_output(cmd, stderr=subprocess.DEVNULL)
        except Exception as exc:
            last_err = exc
            time.sleep(min(6, 1 + attempt))
    raise RuntimeError(f"Range fetch failed ({start}-{end}): {last_err}")

def http_size(url: str) -> int:
    last_err = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, method="HEAD")
            with urllib.request.urlopen(req, timeout=20) as r:
                cl = r.headers.get("Content-Length")
                if cl and cl.isdigit():
                    return int(cl)
        except Exception as exc:
            last_err = exc
            time.sleep(1 + attempt)
    try:
        out = subprocess.check_output(
            ["curl", "--http1.1", "-fsSLI", "--retry", "3", "--connect-timeout", "20", url],
            stderr=subprocess.DEVNULL, text=True,
        )
        for line in reversed(out.splitlines()):
            if line.lower().startswith("content-length:"):
                val = line.split(":", 1)[1].strip()
                if val.isdigit():
                    return int(val)
    except Exception as exc:
        last_err = exc
    raise RuntimeError(f"HEAD Content-Length failed for {url}: {last_err}")

def parse_zip_cd(url: str) -> dict:
    size = http_size(url)
    tail_len = min(size, 131072)
    tail = curl_range_bytes(url, size - tail_len, size - 1)
    eocd_pos = tail.rfind(b"PK\x05\x06")
    _, _, _, _, _, cd_size, cd_off, _ = struct.unpack_from("<IHHHHIIH", tail, eocd_pos)
    if cd_off == 0xFFFFFFFF or cd_size == 0xFFFFFFFF:
        loc_pos = tail.rfind(b"PK\x06\x07", 0, eocd_pos)
        _, _, z64_off, _ = struct.unpack_from("<IIQI", tail, loc_pos)
        z64 = curl_range_bytes(url, z64_off, z64_off + 55)
        cd_size, cd_off = struct.unpack_from("<QQ", z64, 40)
    cd = curl_range_bytes(url, cd_off, cd_off + cd_size - 1)
    entries = {}
    p = 0
    while p < len(cd):
        if cd[p:p+4] != b"PK\x01\x02":
            break
        _, _, _, _, method, _, _, crc32_exp, csize, usize, nlen, xlen, clen, _, _, _, lhoff = struct.unpack_from("<IHHHHHHIIIHHHHHII", cd, p)
        name = cd[p+46:p+46+nlen].decode("utf-8", "replace")
        extra = cd[p+46+nlen:p+46+nlen+xlen]
        if csize == 0xFFFFFFFF or usize == 0xFFFFFFFF or lhoff == 0xFFFFFFFF:
            ep = 0
            while ep + 4 <= len(extra):
                eid, esz = struct.unpack_from("<HH", extra, ep)
                if eid == 0x0001:
                    off = ep + 4
                    if usize == 0xFFFFFFFF:
                        usize = struct.unpack_from("<Q", extra, off)[0]; off += 8
                    if csize == 0xFFFFFFFF:
                        csize = struct.unpack_from("<Q", extra, off)[0]; off += 8
                    if lhoff == 0xFFFFFFFF:
                        lhoff = struct.unpack_from("<Q", extra, off)[0]; off += 8
                    break
                ep += 4 + esz
        entries[name] = (method, csize, usize, lhoff, crc32_exp)
        p += 46 + nlen + xlen + clen
    return entries

def fetch_member(url: str, entries: dict, name: str, dst: str) -> None:
    method, csize, usize, lhoff, crc32_exp = entries[name]
    if os.path.exists(dst) and os.path.getsize(dst) == usize:
        print(f"SKIP {os.path.relpath(dst, BASE)} ({usize/1048576:.2f} MB)", flush=True)
        return
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    lh = curl_range_bytes(url, lhoff, lhoff + 29)
    _, _, _, _, _, _, _, _, _, nlen, xlen = struct.unpack_from("<IHHHHHIIIHH", lh, 0)
    data_off = lhoff + 30 + nlen + xlen
    tmp = dst + ".part"
    print(f"GET  {os.path.relpath(dst, BASE)} ({csize/1048576:.1f} MB, method={method})...", flush=True)
    _dl_label = os.path.basename(dst)
    _dl_t0 = time.monotonic()
    _scripts_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))), "scripts")
    if _scripts_dir not in sys.path:
        sys.path.insert(0, _scripts_dir)
    try:
        import ygr_dl as _ygr_dl  # type: ignore
    except Exception:
        _ygr_dl = None

    for dl_try in range(2):
        if csize > 32 * 1024 * 1024:
            chunk_sz = 32 * 1024 * 1024
            n_chunks = (csize + chunk_sz - 1) // chunk_sz
            done_log = tmp + ".done"
            meta_hdr = f"#meta|{url}|{data_off}|{csize}|{crc32_exp}"
            completed: set[int] = set()
            if os.path.exists(tmp) and os.path.getsize(tmp) == csize and os.path.exists(done_log):
                try:
                    with open(done_log, "r", encoding="utf-8") as _df:
                        lines = [ln.strip() for ln in _df if ln.strip()]
                    if lines and lines[0] == meta_hdr:
                        completed = {int(x) for x in lines[1:] if x.isdigit()}
                    else:
                        completed = set()
                except Exception:
                    completed = set()
            if not completed:
                with open(tmp, "wb") as f:
                    f.truncate(csize)
                    f.flush()
                    os.fsync(f.fileno())
                with open(done_log, "w", encoding="utf-8") as _df:
                    _df.write(meta_hdr + "\n")
                    _df.flush()
                    os.fsync(_df.fileno())
            done = [len(completed)]
            done_bytes = [sum(min(chunk_sz, csize - idx * chunk_sz) for idx in completed if 0 <= idx < n_chunks)]
            active_parts: dict[int, str] = {}
            lock = threading.Lock()
            stop_mon = threading.Event()
            if done[0] > 0:
                print(f"  [resume] {done[0]}/{n_chunks} chunks already saved in {os.path.basename(tmp)}", flush=True)
            if _ygr_dl is not None:
                _ygr_dl.emit_dl_progress(_dl_label, done_bytes[0], csize, _dl_t0, force=True)

            def _mon_chunks():
                if _ygr_dl is None:
                    return
                while not stop_mon.wait(0.6):
                    with lock:
                        inflight = 0
                        for pp in active_parts.values():
                            try:
                                inflight += os.path.getsize(pp)
                            except OSError:
                                pass
                        cur_b = min(csize, done_bytes[0] + inflight)
                    _ygr_dl.emit_dl_progress(_dl_label, cur_b, csize, _dl_t0)

            mon_thr = threading.Thread(target=_mon_chunks, daemon=True)
            mon_thr.start()

            def dl_chunk(idx: int):
                if idx in completed:
                    return
                rel_s = idx * chunk_sz
                rel_e = min(rel_s + chunk_sz - 1, csize - 1)
                part_file = f"{tmp}.c{idx:04d}"
                expected = rel_e - rel_s + 1
                with lock:
                    active_parts[idx] = part_file
                try:
                    if not (os.path.exists(part_file) and os.path.getsize(part_file) == expected):
                        for attempt in range(12):
                            cmd = [
                                "curl", "-fsSL", "--speed-limit", "4096", "--speed-time", "45",
                                "--connect-timeout", "25", "--retry", "2", "--retry-delay", "2",
                                "--retry-connrefused",
                                "-r", f"{data_off + rel_s}-{data_off + rel_e}",
                                "-w", "%{http_code}",
                                "-o", part_file, url,
                            ]
                            if attempt % 2 == 1:
                                cmd.insert(1, "--http1.1")
                            if attempt >= 2:
                                cmd.insert(1, "-4")
                            r_c = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
                            http_code = (r_c.stdout or "").strip()
                            if (
                                r_c.returncode == 0
                                and http_code == "206"
                                and os.path.exists(part_file)
                                and os.path.getsize(part_file) == expected
                            ):
                                break
                            if os.path.exists(part_file):
                                try:
                                    os.remove(part_file)
                                except OSError:
                                    pass
                            time.sleep(min(12, 2 + attempt))
                        else:
                            raise RuntimeError(f"Chunk {idx} failed after retries")
                    with lock:
                        try:
                            with open(part_file, "rb") as pf, open(tmp, "r+b") as out:
                                out.seek(rel_s)
                                while True:
                                    b = pf.read(4 * 1024 * 1024)
                                    if not b:
                                        break
                                    out.write(b)
                                out.flush()
                                os.fsync(out.fileno())
                        except OSError as exc:
                            raise RuntimeError(
                                f"Local disk I/O error writing {tmp} (errno={exc.errno}: {exc.strerror}). "
                                "Check free space and avoid NTFS/FAT or unstable external drives."
                            ) from exc
                        os.remove(part_file)
                        active_parts.pop(idx, None)
                        with open(done_log, "a", encoding="utf-8") as df:
                            df.write(f"{idx}\n")
                            df.flush()
                            os.fsync(df.fileno())
                        done[0] += 1
                        done_bytes[0] = min(csize, done_bytes[0] + expected)
                        if _ygr_dl is not None:
                            _ygr_dl.emit_dl_progress(_dl_label, done_bytes[0], csize, _dl_t0)
                        elif done[0] % 8 == 0 or done[0] == n_chunks:
                            print(f"  [{done[0]}/{n_chunks}] {min(done[0]*chunk_sz, csize)/1048576:.0f}/{csize/1048576:.0f} MB", flush=True)
                finally:
                    with lock:
                        active_parts.pop(idx, None)

            try:
                with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
                    futs = [ex.submit(dl_chunk, i) for i in range(n_chunks)]
                    for f in futs:
                        f.result()
            finally:
                stop_mon.set()
                mon_thr.join(timeout=1.5)
            if _ygr_dl is not None:
                _ygr_dl.emit_dl_progress(_dl_label, csize, csize, _dl_t0, done=True, force=True)
            if os.path.exists(done_log):
                os.remove(done_log)
        else:
            for attempt in range(5):
                cmd = [
                    "curl", "--http1.1", "-fsSL", "--retry", "5", "--retry-delay", "1",
                    "--retry-all-errors", "--retry-connrefused", "--connect-timeout", "25",
                    "-r", f"{data_off}-{data_off + csize - 1}",
                    "-w", "%{http_code}",
                    "-o", tmp, url,
                ]
                if attempt >= 1:
                    cmd.insert(1, "-4")
                r_s = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
                http_code = (r_s.stdout or "").strip()
                if r_s.returncode == 0 and http_code == "206" and os.path.exists(tmp) and os.path.getsize(tmp) == csize:
                    break
                time.sleep(min(8, 1 + attempt))
            else:
                raise RuntimeError(f"Download failed for {name}")
        if method == 0:
            calc_crc = 0
            calc_sz = 0
            with open(tmp, "rb") as fin:
                while True:
                    chunk = fin.read(4 * 1024 * 1024)
                    if not chunk:
                        break
                    calc_crc = zlib.crc32(chunk, calc_crc)
                    calc_sz += len(chunk)
            if calc_sz != usize or (crc32_exp and (calc_crc & 0xFFFFFFFF) != crc32_exp):
                for p_rm in (tmp, tmp + ".done"):
                    if os.path.exists(p_rm):
                        os.remove(p_rm)
                if dl_try == 0:
                    print(
                        f"  [!] Integrity check failed for {name} "
                        f"(size {calc_sz}/{usize}, crc {calc_crc & 0xFFFFFFFF:#x}/{crc32_exp:#x}) — cleaning and retrying once...",
                        flush=True,
                    )
                    continue
                raise RuntimeError(f"Integrity check failed for {name} (size {calc_sz}/{usize}, crc {calc_crc & 0xFFFFFFFF:#x}/{crc32_exp:#x})")
            os.replace(tmp, dst)
            break
        elif method == 8:
            dec_tmp = dst + ".dec"
            calc_crc = 0
            calc_sz = 0
            try:
                with open(tmp, "rb") as fin, open(dec_tmp, "wb") as fout:
                    dec = zlib.decompressobj(-15)
                    while True:
                        chunk = fin.read(4 * 1024 * 1024)
                        if not chunk:
                            break
                        out_b = dec.decompress(chunk)
                        if out_b:
                            fout.write(out_b)
                            calc_crc = zlib.crc32(out_b, calc_crc)
                            calc_sz += len(out_b)
                    tail_b = dec.flush()
                    if tail_b:
                        fout.write(tail_b)
                        calc_crc = zlib.crc32(tail_b, calc_crc)
                        calc_sz += len(tail_b)
                    if not dec.eof:
                        raise RuntimeError(f"Truncated deflate stream for {name}")
            except Exception:
                for p_rm in (tmp, tmp + ".done", dec_tmp):
                    if os.path.exists(p_rm):
                        os.remove(p_rm)
                if dl_try == 0:
                    print(f"  [!] Deflate stream error for {name} — cleaning and retrying once...", flush=True)
                    continue
                raise
            if calc_sz != usize or (crc32_exp and (calc_crc & 0xFFFFFFFF) != crc32_exp):
                for p_rm in (tmp, tmp + ".done", dec_tmp):
                    if os.path.exists(p_rm):
                        os.remove(p_rm)
                if dl_try == 0:
                    print(
                        f"  [!] Integrity check failed for {name} "
                        f"(size {calc_sz}/{usize}, crc {calc_crc & 0xFFFFFFFF:#x}/{crc32_exp:#x}) — cleaning and retrying once...",
                        flush=True,
                    )
                    continue
                raise RuntimeError(f"Integrity check failed for {name} (size {calc_sz}/{usize}, crc {calc_crc & 0xFFFFFFFF:#x}/{crc32_exp:#x})")
            os.remove(tmp)
            os.replace(dec_tmp, dst)
            break
        else:
            raise RuntimeError(f"Unsupported zip method {method}")
    print(f"OK   {os.path.relpath(dst, BASE)} ({os.path.getsize(dst)/1048576:.2f} MB)", flush=True)

def manifest_path(bm: dict, board: str, behavior: str, key: str):
    for bi in bm["BuildIdentities"]:
        info = bi.get("Info", {})
        if info.get("DeviceClass", "").lower() == board.lower() and info.get("RestoreBehavior", "") == behavior:
            m = bi["Manifest"].get(key)
            if m and "Info" in m and "Path" in m["Info"]:
                return m["Info"]["Path"]
    return None

def load_manifest(tag: str, entries: dict) -> dict:
    mp = os.path.join(RAW, f"BuildManifest_{tag}.plist")
    if not os.path.exists(mp):
        fetch_member(URLS[tag], entries, "BuildManifest.plist", mp)
    with open(mp, "rb") as f:
        return plistlib.load(f)

def cmd_small(board: str = "d111ap"):
    want_tags = ["ipad7_18.7.12", "ipad7_17.7", "iphone7p_15.8.8", "ipadpro2_17.7", "iphone8_16.6", "ipadpro2_17.7.11"]
    if board in ("d101ap", "d10ap"):
        want_tags.append("iphone7_15.8.8")
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(want_tags)) as _ex:
        entries = dict(_ex.map(lambda t: (t, parse_zip_cd(URLS[t])), want_tags))
        manifests = dict(_ex.map(lambda t: (t, load_manifest(t, entries[t])), want_tags))
    bm18 = manifests["ipad7_18.7.12"]
    bm17 = manifests["ipad7_17.7"]
    bm15 = manifests["iphone7p_15.8.8"]
    bmipp = manifests["ipadpro2_17.7"]
    bm8 = manifests["iphone8_16.6"]
    bmipp11 = manifests["ipadpro2_17.7.11"]

    jobs = [
        ("ipad7_18.7.12", manifest_path(bm18, "j171ap", "Erase", "KernelCache"), os.path.join(RAW, "kernelcache_ipad7_18.7.12.im4p")),
        ("ipad7_18.7.12", manifest_path(bm18, "j171ap", "Erase", "DeviceTree"),  os.path.join(RAW, "DeviceTree_j171ap_18.7.12.im4p")),
        ("ipad7_18.7.12", manifest_path(bm18, "j171ap", "Erase", "AVE"),         os.path.join(RAW, "AVE18.im4p")),
        ("ipad7_18.7.12", manifest_path(bm18, "j171ap", "Erase", "Cryptex1,AppOS"), os.path.join(IMG18, "app.dmg")),
        ("ipad7_18.7.12", manifest_path(bm18, "j171ap", "Erase", "Cryptex1,AppVolume"), os.path.join(IMG18, "app.dmg.root_hash")),
        ("ipad7_18.7.12", manifest_path(bm18, "j171ap", "Erase", "Cryptex1,AppTrustCache"), os.path.join(IMG18, "app.dmg.trustcache")),
        ("ipad7_18.7.12", manifest_path(bm18, "j171ap", "Erase", "Cryptex1,SystemVolume"), os.path.join(IMG18, "os.dmg.root_hash")),
        ("ipad7_18.7.12", manifest_path(bm18, "j171ap", "Erase", "Cryptex1,SystemTrustCache"), os.path.join(IMG18, "os.dmg.trustcache")),
        ("ipad7_17.7",    manifest_path(bm17, "j171ap", "Erase", "KernelCache"), os.path.join(RAW, "kernelcache_ipad7_17.7.im4p")),
        ("ipad7_17.7",    manifest_path(bm17, "j171ap", "Erase", "DeviceTree"),  os.path.join(RAW, "DeviceTree_j171ap_17.7.im4p")),
        ("ipad7_17.7",    manifest_path(bm17, "j171ap", "Erase", "SEP"),         os.path.join(RAW, "sep-firmware.j171ap.im4p")),
        ("ipad7_17.7",    manifest_path(bm17, "j171ap", "Update", "RestoreRamDisk"), os.path.join(RAW, "ramdisk17_update.im4p")),
        ("iphone7p_15.8.8", manifest_path(bm15, "d111ap", "Erase", "KernelCache"), os.path.join(RAW, "kernelcache_iphone7p_15.8.8.im4p")),
        ("iphone7p_15.8.8", manifest_path(bm15, "d111ap", "Erase", "DeviceTree"),  os.path.join(RAW, "DeviceTree_d111ap_15.8.8.im4p")),
        ("iphone7p_15.8.8", manifest_path(bm15, "d111ap", "Erase", "LLB"),         os.path.join(RAW, "LLB.d11.im4p")),
        ("iphone7p_15.8.8", manifest_path(bm15, "d111ap", "Erase", "AOP"),         os.path.join(RAW, "AOP.im4p")),
        ("iphone7p_15.8.8", manifest_path(bm15, "d111ap", "Update", "RestoreRamDisk"), os.path.join(RAW, "ramdisk15_update.im4p")),
        ("ipadpro2_17.7",   manifest_path(bmipp, "j121ap", "Erase", "SEP") or manifest_path(bmipp, "j120ap", "Erase", "SEP"), os.path.join(RAW, "sep-firmware.j121.im4p")),
        ("iphone8_16.6",    manifest_path(bm8, "d201ap", "Erase", "KernelCache") or manifest_path(bm8, "d20ap", "Erase", "KernelCache"), os.path.join(RAW, "kernelcache_iphone8_16.6.im4p")),
        ("ipadpro2_17.7.11", manifest_path(bmipp11, "j121ap", "Erase", "KernelCache") or manifest_path(bmipp11, "j120ap", "Erase", "KernelCache"), os.path.join(RAW, "kernelcache_ipadpro2_17.7.11.im4p")),
    ]
    if board == "d11ap":
        jobs.append(
            ("iphone7p_15.8.8", manifest_path(bm15, "d11ap", "Erase", "DeviceTree"), os.path.join(RAW, "DeviceTree_d11ap_15.8.8.im4p"))
        )
    if board in ("d101ap", "d10ap"):
        bm7 = load_manifest("iphone7_15.8.8", entries["iphone7_15.8.8"])
        jobs.extend([
            ("iphone7_15.8.8", manifest_path(bm7, board, "Erase", "DeviceTree"), os.path.join(RAW, f"DeviceTree_{board}_15.8.8.im4p")),
            ("iphone7_15.8.8", manifest_path(bm7, board, "Erase", "LLB"),        os.path.join(RAW, "LLB.d10.im4p")),
        ])
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        futs = [ex.submit(fetch_member, URLS[tag], entries[tag], p, dst) for tag, p, dst in jobs if p]
        for f in futs:
            f.result()

def _remove_aea_cache(aea_path: str) -> None:
    for p_rm in (aea_path, aea_path + ".part", aea_path + ".part.done"):
        try:
            if os.path.exists(p_rm):
                os.remove(p_rm)
        except OSError:
            pass


def _is_transient_fcs_key_err(msg: str) -> bool:
    low = (msg or "").lower()
    for tok in (
        "fcs-key",
        "dial tcp",
        "tls",
        "x509",
        "timeout",
        "timed out",
        "eof",
        "connection reset",
        "connection refused",
        "no such host",
        "temporary failure",
        "network is unreachable",
        "i/o timeout",
    ):
        if tok in low:
            return True
    return False


def _decrypt_aea_once(ipsw_bin: str, aea: str, out_dir: str, dst: str) -> None:
    shutil.rmtree(out_dir, ignore_errors=True)
    os.makedirs(out_dir, exist_ok=True)
    try:
        r = subprocess.run(
            [ipsw_bin, "fw", "aea", "-o", out_dir, aea],
            env=a10_host.tool_env(),
            capture_output=True,
            text=True,
        )
        if r.returncode != 0:
            detail = (r.stderr or r.stdout or "").strip()
            if detail:
                sys.stderr.write(detail + "\n")
            raise RuntimeError(f"ipsw fw aea exited {r.returncode}: {detail[-400:]}")
        found = []
        for root_d, _, fnames in os.walk(out_dir):
            for fn in fnames:
                if fn.startswith("."):
                    continue
                fp = os.path.join(root_d, fn)
                try:
                    sz = os.path.getsize(fp)
                except OSError:
                    continue
                if sz > 0:
                    found.append((sz, fp))
        if not found:
            raise RuntimeError(f"Unexpected AEA outputs: [] in {out_dir}")
        found.sort(reverse=True)
        os.replace(found[0][1], dst)
    finally:
        shutil.rmtree(out_dir, ignore_errors=True)


def _decrypt_aea_with_retry(ipsw_bin: str, aea: str, out_dir: str, dst: str, redownload_fn) -> None:
    for attempt in range(2):
        last_exc: Exception | None = None
        for fcs_try in range(4):
            print(f"DEC  {os.path.basename(aea)} via ipsw fw aea{'' if fcs_try == 0 else f' (fcs-key retry {fcs_try}/3)'}...", flush=True)
            try:
                _decrypt_aea_once(ipsw_bin, aea, out_dir, dst)
                _remove_aea_cache(aea)
                return
            except (subprocess.CalledProcessError, RuntimeError, OSError) as exc:
                last_exc = exc
                if _is_transient_fcs_key_err(str(exc)):
                    if fcs_try < 3:
                        wait_s = min(15, 3 * (fcs_try + 1))
                        print(
                            f"[!] Transient fcs-key/network error decrypting {os.path.basename(aea)} — keeping cached .aea and retrying in {wait_s}s...",
                            flush=True,
                        )
                        time.sleep(wait_s)
                        continue
                    raise RuntimeError(
                        f"AEA fcs-key fetch failed for {os.path.basename(aea)} after 4 attempts ({exc}). "
                        "Cached .aea archive was preserved — check internet/DNS/firewall and retry prepare."
                    ) from exc
                break
        _remove_aea_cache(aea)
        if attempt == 0:
            print(
                f"[!] AEA decryption failed for {os.path.basename(aea)} ({last_exc}). "
                "Deleted corrupt cache and re-downloading once...",
                flush=True,
            )
            redownload_fn()
        else:
            raise RuntimeError(
                f"AEA decryption failed for {os.path.basename(aea)} even after fresh re-download ({last_exc}). "
                "Corrupt .aea cache was removed; check network stability, RAM, and free disk space, then retry prepare."
            ) from last_exc


def cmd_18images():
    entries = parse_zip_cd(URLS["ipad7_18.7.12"])
    bm18 = load_manifest("ipad7_18.7.12", entries)
    for key, outname in [("Cryptex1,SystemOS", "os.dmg"), ("OS", "root.dmg")]:
        dst = os.path.join(IMG18, outname)
        if os.path.exists(dst) and os.path.getsize(dst) > 100 * 1024 * 1024:
            print(f"SKIP {outname} (already decrypted)", flush=True)
            continue
        p = manifest_path(bm18, "j171ap", "Erase", key)
        aea = dst + ".aea"
        fetch_member(URLS["ipad7_18.7.12"], entries, p, aea)
        out_dir = os.path.join(IMG18, "_aea_tmp")
        ipsw_bin = a10_host.find_host_bin("ipsw") or "ipsw"
        _decrypt_aea_with_retry(
            ipsw_bin,
            aea,
            out_dir,
            dst,
            lambda _p=p, _aea=aea: fetch_member(URLS["ipad7_18.7.12"], entries, _p, _aea),
        )
        with open(dst, "rb") as f:
            f.seek(32)
            magic = f.read(4)
        print(f"OK   {outname} ({os.path.getsize(dst)/1048576:.1f} MB, magic={magic})", flush=True)

def cmd_15files(board: str = "d111ap"):
    is_small = board in ("d101ap", "d10ap")
    tag = "iphone7_15.8.8" if is_small else "iphone7p_15.8.8"
    sub = "15files_d101" if is_small else "15files"
    out_dir = os.path.join(DEPS_DIR, sub)
    marker = os.path.join(out_dir, ".complete")
    if os.path.exists(marker):
        print(f"SKIP deps/{sub} (already extracted)", flush=True)
        return
    entries = parse_zip_cd(URLS[tag])
    bm15 = load_manifest(tag, entries)
    p = manifest_path(bm15, board, "Erase", "OS")
    import tempfile
    dmg = os.path.join(out_dir, "root15.dmg")
    mnt = tempfile.mkdtemp(prefix="ygr_mnt15_")
    files_dir = os.path.join(out_dir, "files")
    os.makedirs(files_dir, exist_ok=True)
    fetch_member(URLS[tag], entries, p, dmg)
    import re
    pat1 = re.compile(
        r"^(usr/share/firmware/multitouch/.*|"
        r"usr/share/firmware/wifi/C-4355__s-C0/.*|"
        r"System/Library/PrivateFrameworks/CMCapture\.framework/D1[01]1?/(AVCaptureSession|CameraSetup)\.plist|"
        r"Library/Audio/Plug-Ins/HAL/VirtualAudio\.plugin/.*|"
        r"Library/Audio/Tunings/D1[01]1?/.*|"
        r"System/Library/ThermalMonitor/D1[01]1?AP-Info\.plist|"
        r"(private/var/staged_system_apps|Applications)/Compass\.app/.*|"
        r"System/Library/PrivateFrameworks/ProgressUI\.framework/apple-logo[^/]*~iphone\.png)$"
    )
    pat2 = re.compile(
        r"^System/Library/Carrier Bundles/iPhone/("
        r"[^/]+\.bundle/(Info\.plist|overrides_(D101_D111|D10_D11)\.(der\.pri|plist)|signatures/overrides_(D101_D111|D10_D11)\.plist)|"
        r"Default\.bundle/(global_setting_[A-Z]\.gri|signatures/common\.plist))$"
    )
    if a10_host.IS_LINUX:
        print("APFS extracting 15.8.8 donor files via apfs-tool (userspace)...", flush=True)
        try:
            n_files, n_links = a10_host.extract_apfs_subset_linux(
                dmg, files_dir, matcher=lambda rel: bool(pat1.match(rel) or pat2.match(rel))
            )
            if n_files + n_links < 200:
                raise RuntimeError(f"Too few matched 15.8.8 files: {n_files + n_links}")
            print(f"OK   extracted {n_files} files + {n_links} symlinks to deps/15files/files", flush=True)
        finally:
            if os.path.isdir(mnt):
                shutil.rmtree(mnt, ignore_errors=True)
            if os.path.exists(dmg):
                os.remove(dmg)
        open(marker, "w").write("ok\n")
        return

    print("MNT  mounting root15.dmg read-only...", flush=True)
    subprocess.check_call(
        ["hdiutil", "attach", "-readonly", "-nobrowse", "-noautoopen", "-noverify", "-mountpoint", mnt, dmg],
        stdout=subprocess.DEVNULL,
    )
    try:
        matched = []
        for root, dirs, files in os.walk(mnt):
            rel_root = os.path.relpath(root, mnt)
            if rel_root == ".":
                rel_root = ""
            for fn in files:
                rel = os.path.join(rel_root, fn) if rel_root else fn
                if pat1.match(rel) or pat2.match(rel):
                    matched.append(rel)
            for dn in dirs:
                full = os.path.join(root, dn)
                if os.path.islink(full):
                    rel = os.path.join(rel_root, dn) if rel_root else dn
                    if pat1.match(rel):
                        matched.append(rel)
        if len(matched) < 200:
            raise RuntimeError(f"Too few matched 15.8.8 files: {len(matched)}")
        lst = os.path.join(out_dir, "list.txt")
        with open(lst, "w") as f:
            for m in matched:
                f.write(m + "\n")
        p1 = subprocess.Popen(["tar", "--no-mac-metadata", "-cf", "-", "-C", mnt, "-T", lst], stdout=subprocess.PIPE)
        subprocess.check_call(["tar", "-xf", "-", "-C", files_dir], stdin=p1.stdout)
        p1.wait()
        assert p1.returncode == 0
        os.remove(lst)
        print(f"OK   extracted {len(matched)} files to deps/15files/files", flush=True)
    finally:
        subprocess.call(["hdiutil", "detach", mnt, "-quiet"])
        if os.path.isdir(mnt):
            shutil.rmtree(mnt, ignore_errors=True)
        if os.path.exists(dmg):
            os.remove(dmg)
    open(marker, "w").write("ok\n")

if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", nargs="?", default="small", choices=["small", "18images", "15files"])
    ap.add_argument("--board", default="d111ap", choices=["d111ap", "d101ap", "d11ap", "d10ap"])
    args = ap.parse_args()
    if args.mode == "small":
        cmd_small(args.board)
    elif args.mode == "18images":
        cmd_18images()
    elif args.mode == "15files":
        cmd_15files(args.board)

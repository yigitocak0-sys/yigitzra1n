#!/usr/bin/env python3
"""Strict ARMv8.0-A (arm64 / Apple T8010) cleanliness verifier for Mach-O trees and DSC images.

Scans a directory tree (mounted root.dmg / os.dmg / app.dmg) or individual Mach-O / dyld_shared_cache
files and fails (exit code != 0) on ANY remaining:
1. `cpusubtype & 0xFF == 2` (`arm64e`) Mach-O header (standalone thin, FAT arm64 slice, or DSC-embedded).
2. `dyld_v1  arm64e` shared cache magic or `slideInfo` v3/v5 authenticated pointer (`bit 63 == 1`).
3. `LC_DYLD_CHAINED_FIXUPS` segment still encoded with an `arm64e` pointer format (`1, 7, 9, 12, 14`).
4. T8010-unsupported ARMv8.1/v8.2/v8.3 opcodes in executable text sections.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Optional

TOOLS_26_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_26_DIR.parents[2]
FAST_C_SRC = TOOLS_26_DIR / "ygr_arm64_fast.c"
FAST_H_SRC = TOOLS_26_DIR / "ygr_neon_fp16_lower.h"
HOST_TOOLS_DIR = REPO_ROOT / "build" / "d111_ios26" / "host_tools"
VERIFY_HOST_BIN = HOST_TOOLS_DIR / "ygr_arm64_verify"
if str(TOOLS_26_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_26_DIR))

import ygr_arm64_retarget_26 as rt26  # type: ignore
import ygr_dsc_retarget as dsc_rt  # type: ignore

MH_MAGIC_64 = rt26.MH_MAGIC_64
CPU_TYPE_ARM64 = rt26.CPU_TYPE_ARM64
LC_SEGMENT_64 = rt26.LC_SEGMENT_64
LC_DYLD_CHAINED_FIXUPS = rt26.LC_DYLD_CHAINED_FIXUPS
LC_DATA_IN_CODE = rt26.LC_DATA_IN_CODE
SECT_CODE_MASK = rt26.SECT_CODE_MASK

ARM64E_CHAINED_PTR_FORMATS = (1, 7, 9, 12, 14)


def ensure_verify_binary() -> Optional[Path]:
    """Compile ygr_arm64_fast.c into multi-threaded native verifier if a C compiler is available."""
    if not FAST_C_SRC.is_file():
        return None
    HOST_TOOLS_DIR.mkdir(parents=True, exist_ok=True)
    need_build = not VERIFY_HOST_BIN.is_file()
    if not need_build:
        bin_mt = VERIFY_HOST_BIN.stat().st_mtime
        if any(src.is_file() and src.stat().st_mtime > bin_mt for src in (FAST_C_SRC, FAST_H_SRC)):
            need_build = True
    if need_build:
        cc = "/usr/bin/clang" if Path("/usr/bin/clang").is_file() else (shutil.which("clang") or shutil.which("gcc") or shutil.which("cc"))
        if not cc:
            return None
        fd, tmp_out = tempfile.mkstemp(prefix=".ygr_v_bin_", dir=str(HOST_TOOLS_DIR))
        os.close(fd)
        try:
            subprocess.check_call(
                [cc, "-O3", "-pthread", "-Wall", "-Wextra", str(FAST_C_SRC), "-o", tmp_out],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            os.chmod(tmp_out, 0o755)
            os.replace(tmp_out, str(VERIFY_HOST_BIN))
            tmp_out = ""
        except Exception:
            return VERIFY_HOST_BIN if VERIFY_HOST_BIN.is_file() else None
        finally:
            if tmp_out and os.path.exists(tmp_out):
                os.unlink(tmp_out)
    return VERIFY_HOST_BIN if VERIFY_HOST_BIN.is_file() else None


def classify_unsupported_opcode(w: int) -> Optional[str]:
    if not rt26.is_t8010_unsupported_opcode(w):
        return None
    if (
        w in (0xD65F0BFF, 0xD65F0FFF, 0xD69F0BFF, 0xD69F0FFF)
        or (w & 0xFEDFF800) == 0xD61F0800
        or ((w & 0xFFFF0000) == 0xDAC10000 and ((w >> 10) & 0x3F) <= 0x11)
        or (w & 0xFFE0FC00) == 0x9AC03000
        or (w & 0xFF200400) == 0xF8200400
    ):
        return "pac"
    if (w & 0x3FFFFC00) == 0x38BFC000:
        return "lrcpc"
    if (w & 0x3F200C00) == 0x38200000 and ((w >> 12) & 0xF) <= 8:
        return "lse"
    if (w & 0x3FA07C00) == 0x08A07C00:
        return "cas"
    if (w & 0xBFA17C01) == 0x08207C00:
        return "casp"
    if (w & 0xFFFFFC00) == 0x1E7E0000:
        return "jscvt"
    if rt26._neon_v8x_unsupported(w):
        return "neon_v8x"
    return "fp16"


def _in_ranges(off: int, ranges: list[tuple[int, int]]) -> bool:
    lo, hi = 0, len(ranges) - 1
    while lo <= hi:
        mid = (lo + hi) // 2
        s0, s1 = ranges[mid]
        if off < s0:
            hi = mid - 1
        elif off >= s1:
            lo = mid + 1
        else:
            return True
    return False


def verify_thin_macho_bytes(raw: bytes, label: str) -> dict[str, Any]:
    res: dict[str, Any] = {
        "checked": False,
        "arm64e_headers": 0,
        "auth_fixups": 0,
        "opcodes": 0,
        "breakdown": {},
        "samples": [],
    }
    if len(raw) < 32:
        return res
    magic, cputype, cpusub, _, ncmds, sizeofcmds, _, _ = struct.unpack_from("<8I", raw, 0)
    if magic != MH_MAGIC_64 or cputype != CPU_TYPE_ARM64:
        return res

    res["checked"] = True
    if (cpusub & 0xFF) == 2:
        res["arm64e_headers"] += 1
        res["samples"].append(f"{label}: arm64e cpusubtype={hex(cpusub)}")

    if 32 + sizeofcmds > len(raw):
        res["arm64e_headers"] += 1
        res["samples"].append(f"{label}: truncated load commands")
        return res

    code_spans: list[tuple[int, int]] = []
    fixups_cmd: Optional[tuple[int, int]] = None
    dic_cmd: Optional[tuple[int, int]] = None

    cur = 32
    for _ in range(ncmds):
        if cur + 8 > 32 + sizeofcmds:
            break
        cmd, cmdsize = struct.unpack_from("<2I", raw, cur)
        if cmdsize < 8 or cur + cmdsize > 32 + sizeofcmds:
            break
        if cmd == LC_SEGMENT_64 and cmdsize >= 72:
            nsects = struct.unpack_from("<I", raw, cur + 64)[0]
            sc = cur + 72
            for _ in range(nsects):
                if sc + 80 > cur + cmdsize:
                    break
                s_sz = struct.unpack_from("<Q", raw, sc + 40)[0]
                s_off = struct.unpack_from("<I", raw, sc + 48)[0]
                if s_sz > 0 and s_off + s_sz <= len(raw) and rt26.is_code_section(raw, cur, sc):
                    code_spans.append((s_off, s_sz))
                sc += 80
        elif cmd == LC_DYLD_CHAINED_FIXUPS and cmdsize >= 16:
            fixups_cmd = struct.unpack_from("<2I", raw, cur + 8)
        elif cmd == LC_DATA_IN_CODE and cmdsize >= 16:
            dic_cmd = struct.unpack_from("<2I", raw, cur + 8)
        cur += cmdsize

    if fixups_cmd and fixups_cmd[1] >= 8 and fixups_cmd[0] + fixups_cmd[1] <= len(raw):
        doff = fixups_cmd[0]
        starts_rel = struct.unpack_from("<I", raw, doff + 4)[0]
        ib = doff + starts_rel
        if ib + 4 <= len(raw):
            seg_cnt = struct.unpack_from("<I", raw, ib)[0]
            for si in range(seg_cnt):
                if ib + 4 + (si + 1) * 4 > len(raw):
                    break
                rel = struct.unpack_from("<I", raw, ib + 4 + si * 4)[0]
                if rel and ib + rel + 8 <= len(raw):
                    fmt = struct.unpack_from("<H", raw, ib + rel + 6)[0]
                    if fmt in ARM64E_CHAINED_PTR_FORMATS:
                        res["auth_fixups"] += 1
                        if len(res["samples"]) < 8:
                            res["samples"].append(f"{label}: arm64e chained ptr_format={fmt} in seg {si}")

    skip_ranges: list[tuple[int, int]] = []
    if dic_cmd and dic_cmd[1] >= 8 and dic_cmd[0] + dic_cmd[1] <= len(raw):
        doff, dsz = dic_cmd
        for pos in range(doff, doff + dsz - 7, 8):
            r_off, r_len, _ = struct.unpack_from("<IHH", raw, pos)
            if r_len > 0:
                skip_ranges.append((r_off, r_off + r_len))
        skip_ranges.sort()

    bd: dict[str, int] = {}
    for s_off, s_sz in code_spans:
        end = s_off + s_sz - 3
        for off in range(s_off, end, 4):
            if skip_ranges and _in_ranges(off, skip_ranges):
                continue
            w = struct.unpack_from("<I", raw, off)[0]
            cat = classify_unsupported_opcode(w)
            if cat is not None and not rt26.is_in_data_in_code_window(raw, off, s_off, s_off + s_sz):
                res["opcodes"] += 1
                bd[cat] = bd.get(cat, 0) + 1
                if len(res["samples"]) < 8:
                    res["samples"].append(f"{label}: unsupported {cat} opcode {hex(w)} @ {hex(off)}")
    res["breakdown"] = bd
    return res


def _verify_one_macho_file(path: str) -> dict[str, Any]:
    try:
        with open(path, "rb") as fh:
            hdr = fh.read(32)
        if len(hdr) < 32 or hdr[:7] == b"dyld_v1":
            return {"checked": False}
        m_le = struct.unpack_from("<I", hdr, 0)[0]
        m_be = struct.unpack_from(">I", hdr, 0)[0]
        if m_le == MH_MAGIC_64:
            if struct.unpack_from("<I", hdr, 4)[0] != CPU_TYPE_ARM64:
                return {"checked": False}
            return verify_thin_macho_bytes(Path(path).read_bytes(), path)
        if m_be in (0xCAFEBABE, 0xCAFEBABF):
            raw = Path(path).read_bytes()
            nfat = struct.unpack_from(">I", raw, 4)[0]
            is64 = m_be == 0xCAFEBABF
            ent_sz = 32 if is64 else 20
            if 8 + nfat * ent_sz > len(raw):
                return {"checked": False}
            merged: dict[str, Any] = {
                "checked": False,
                "arm64e_headers": 0,
                "auth_fixups": 0,
                "opcodes": 0,
                "breakdown": {},
                "samples": [],
            }
            for i in range(nfat):
                eo = 8 + i * ent_sz
                if is64:
                    ct, _, off, sz, _ = struct.unpack_from(">IIQQI", raw, eo)
                else:
                    ct, _, off, sz, _ = struct.unpack_from(">5I", raw, eo)
                if ct == CPU_TYPE_ARM64 and off + sz <= len(raw):
                    sub = verify_thin_macho_bytes(raw[off : off + sz], f"{path}[slice {i}]")
                    if sub["checked"]:
                        merged["checked"] = True
                        merged["arm64e_headers"] += sub["arm64e_headers"]
                        merged["auth_fixups"] += sub["auth_fixups"]
                        merged["opcodes"] += sub["opcodes"]
                        for k, v in sub["breakdown"].items():
                            merged["breakdown"][k] = merged["breakdown"].get(k, 0) + v
                        merged["samples"].extend(sub["samples"][: 8 - len(merged["samples"])])
            return merged
    except Exception as exc:
        return {
            "checked": True,
            "arm64e_headers": 1,
            "auth_fixups": 0,
            "opcodes": 0,
            "breakdown": {},
            "samples": [f"{path}: read/parse error {type(exc).__name__}: {exc}"],
        }
    return {"checked": False}


def verify_dsc_file_python(path: Path) -> dict[str, Any]:
    """Pure-Python DSC verifier fallback matching ygr_dsc_retarget --verify-only."""
    raw = path.read_bytes()
    res: dict[str, Any] = {
        "dsc_magic": 1 if raw[:16] == b"dyld_v1  arm64e\x00" else 0,
        "cpusubtype_arm64e": 0,
        "slide_auth_pointers": 0,
        "unsupported_opcodes": 0,
        "samples": [],
    }
    if res["dsc_magic"]:
        res["samples"].append(f"{path}: dyld_v1  arm64e header magic")

    map_off, map_cnt = struct.unpack_from("<2I", raw, 0x10)
    sc_cnt = struct.unpack_from("<I", raw, 0x18C)[0] if map_off >= 0x190 else 0
    if map_off >= 0x140:
        mws_off, mws_cnt = struct.unpack_from("<2I", raw, 0x138)
        if mws_off and mws_cnt and mws_off + mws_cnt * 56 <= len(raw):
            for mi in range(mws_cnt):
                _, msz, foff, sioff, sisz, _, _, _ = struct.unpack_from("<6Q2I", raw, mws_off + mi * 56)
                if sioff == 0 or sisz < 24:
                    continue
                ver, page_sz, page_cnt = struct.unpack_from("<3I", raw, sioff)
                for pi in range(page_cnt):
                    ps = struct.unpack_from("<H", raw, sioff + 24 + pi * 2)[0]
                    if ps == 0xFFFF:
                        continue
                    pbase = foff + pi * page_sz
                    cur = pbase + ps
                    while True:
                        q = struct.unpack_from("<Q", raw, cur)[0]
                        if (q >> 63) & 1:
                            res["slide_auth_pointers"] += 1
                        delta = ((q >> 52) & 0x7FF) if ver == 5 else ((q >> 51) & 0x7FF)
                        if delta == 0:
                            break
                        cur += delta * 8

    for mi in range(map_cnt):
        vm, msz, foff, _, initp = struct.unpack_from("<3Q2I", raw, map_off + mi * 32)
        if not (initp & 4) or foff + msz > len(raw):
            continue
        machos = 0
        for p in range(foff, foff + msz - 32, 4096):
            m, ct, cs, _, nc, scz = struct.unpack_from("<6I", raw, p)
            if m != MH_MAGIC_64 or ct != CPU_TYPE_ARM64 or p + 32 + scz > foff + msz:
                continue
            machos += 1
            if (cs & 0xFF) == 2:
                res["cpusubtype_arm64e"] += 1
            lc = p + 32
            for _ in range(nc):
                cmd, cmdsz = struct.unpack_from("<2I", raw, lc)
                if cmd == LC_SEGMENT_64 and cmdsz >= 72:
                    ns = struct.unpack_from("<I", raw, lc + 64)[0]
                    sp = lc + 72
                    for _ in range(ns):
                        s_addr, s_sz = struct.unpack_from("<2Q", raw, sp + 32)
                        s_flg = struct.unpack_from("<I", raw, sp + 64)[0]
                        if (s_flg & SECT_CODE_MASK) and s_addr >= vm and (s_addr - vm) + s_sz <= msz:
                            soff = foff + (s_addr - vm)
                            for off in range(soff, soff + s_sz - 3, 4):
                                if rt26.is_t8010_unsupported_opcode(struct.unpack_from("<I", raw, off)[0]) and not rt26.is_in_data_in_code_window(raw, off, soff, soff + s_sz):
                                    res["unsupported_opcodes"] += 1
                        sp += 80
                lc += cmdsz
        if machos == 0 and sc_cnt == 0 and msz > 0x4000 and foff == 0:
            hi = msz
            while hi >= 0x4004 and struct.unpack_from("<I", raw, hi - 4)[0] == 0:
                hi -= 4
            for off in range(0x4000, hi - 3, 4):
                if rt26.is_t8010_unsupported_opcode(struct.unpack_from("<I", raw, off)[0]) and not rt26.is_in_data_in_code_window(raw, off, 0x4000, hi):
                    res["unsupported_opcodes"] += 1
    return res


def verify_targets(
    targets: list[Path],
    *,
    workers: int = 0,
    include_dsc: bool = True,
    report_path: Optional[Path] = None,
) -> dict[str, Any]:
    t0 = time.time()
    if workers <= 0:
        workers = min(16, max(1, os.cpu_count() or 4))

    for tgt in targets:
        if not tgt.exists():
            raise FileNotFoundError(f"Verification target does not exist: {tgt}")

    files_scanned = 0
    macho_checked = 0
    arm64e_header_violations = 0
    dsc_magic_violations = 0
    auth_fixup_violations = 0
    opcode_violations = 0
    breakdown: dict[str, int] = {}
    samples: list[str] = []
    dsc_files: list[Path] = []

    fast_bin = ensure_verify_binary() if os.environ.get("YGR_DISABLE_C_VERIFY") != "1" else None
    used_fast = False
    if fast_bin is not None:
        fd, rep_tmp = tempfile.mkstemp(prefix=".ygr_v_fast_", suffix=".json")
        os.close(fd)
        try:
            cmd = [
                str(fast_bin),
                "--threads", str(workers),
                "--include-dsc", "1" if include_dsc else "0",
                "--report", rep_tmp,
                *(str(t) for t in targets),
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True)
            if proc.returncode in (0, 1) and os.path.isfile(rep_tmp) and os.path.getsize(rep_tmp) > 0:
                frep = json.loads(Path(rep_tmp).read_text(encoding="utf-8"))
                files_scanned = int(frep.get("files_scanned", 0))
                macho_checked = int(frep.get("macho_checked", 0))
                arm64e_header_violations = int(frep.get("arm64e_header_violations", 0))
                auth_fixup_violations = int(frep.get("auth_fixup_violations", 0))
                opcode_violations = int(frep.get("opcode_violations", 0))
                for k, v in frep.get("opcode_violation_breakdown", {}).items():
                    breakdown[k] = breakdown.get(k, 0) + int(v)
                for s in frep.get("sample_violations", []):
                    if len(samples) < 25:
                        samples.append(str(s))
                if include_dsc:
                    dsc_files = [Path(p) for p in frep.get("dsc_files", [])]
                used_fast = True
        finally:
            if os.path.exists(rep_tmp):
                os.unlink(rep_tmp)

    if not used_fast:
        reg_files: list[str] = []
        for tgt in targets:
            if tgt.is_file() and not tgt.is_symlink():
                if dsc_rt.is_dsc_file(tgt):
                    if include_dsc:
                        dsc_files.append(tgt)
                else:
                    reg_files.append(str(tgt))
            elif tgt.is_dir():
                for dirpath, dirnames, filenames in os.walk(tgt):
                    dirnames[:] = sorted(
                        d for d in dirnames
                        if not (Path(dirpath) == tgt and d in (".vol", ".Spotlight-V100", ".fseventsd", ".DocumentRevisions-V100", ".TemporaryItems", ".Trashes"))
                    )
                    filenames.sort()
                    for fn in filenames:
                        if Path(dirpath) == tgt and fn in (".file",):
                            continue
                        fp = Path(dirpath) / fn
                        if fp.is_symlink() or not fp.is_file():
                            continue
                        if dsc_rt.is_dsc_file(fp):
                            if include_dsc:
                                dsc_files.append(fp)
                        else:
                            reg_files.append(str(fp))

        files_scanned = len(reg_files) + len(dsc_files)
        if reg_files:
            if workers == 1 or len(reg_files) <= 4:
                m_results = [_verify_one_macho_file(p) for p in reg_files]
            else:
                with concurrent.futures.ProcessPoolExecutor(max_workers=workers) as ex:
                    m_results = list(ex.map(_verify_one_macho_file, reg_files, chunksize=max(1, len(reg_files) // (workers * 4))))

            for r in m_results:
                if not r.get("checked"):
                    continue
                macho_checked += 1
                arm64e_header_violations += int(r["arm64e_headers"])
                auth_fixup_violations += int(r["auth_fixups"])
                opcode_violations += int(r["opcodes"])
                for k, v in r["breakdown"].items():
                    breakdown[k] = breakdown.get(k, 0) + int(v)
                for s in r["samples"]:
                    if len(samples) < 25:
                        samples.append(s)

    if dsc_files:
        try:
            host_bin = dsc_rt.ensure_host_binary()
        except Exception:
            host_bin = None

        if host_bin and host_bin.is_file():
            # Batch DSC files by directory for C-speed verification
            by_dir: dict[Path, list[Path]] = {}
            for df in dsc_files:
                by_dir.setdefault(df.parent, []).append(df)
            for cdir, members in sorted(by_dir.items(), key=lambda kv: str(kv[0])):
                fd, rep_tmp = tempfile.mkstemp(prefix=".ygr_v_dsc_", suffix=".json")
                os.close(fd)
                try:
                    cmd = [str(host_bin), "--verify-only", "--report", rep_tmp, *(str(m) for m in members)]
                    result = subprocess.run(cmd, capture_output=True, text=True)
                    if not os.path.getsize(rep_tmp):
                        raise RuntimeError(result.stderr.strip() or f"No DSC verification report for {cdir}")
                    drep = json.loads(Path(rep_tmp).read_text(encoding="utf-8"))
                    if result.returncode and drep.get("clean", False):
                        raise RuntimeError(result.stderr.strip() or f"DSC verification failed for {cdir}")
                    v = drep.get("violations", {})
                    dm = int(v.get("dsc_magic", 0))
                    dc = int(v.get("cpusubtype_arm64e", 0))
                    ds = int(v.get("slide_auth_pointers", 0))
                    do = int(v.get("unsupported_opcodes", 0))
                    dsc_magic_violations += dm
                    arm64e_header_violations += dc
                    auth_fixup_violations += ds
                    opcode_violations += do
                    if do:
                        breakdown["dsc_opcodes"] = breakdown.get("dsc_opcodes", 0) + do
                    if (dm or dc or ds or do) and len(samples) < 25:
                        samples.append(f"DSC({cdir}): magic={dm} cpusubtype={dc} slide_auth={ds} opcodes={do}")
                finally:
                    if os.path.exists(rep_tmp):
                        os.unlink(rep_tmp)
        else:
            for df in dsc_files:
                vr = verify_dsc_file_python(df)
                dsc_magic_violations += vr["dsc_magic"]
                arm64e_header_violations += vr["cpusubtype_arm64e"]
                auth_fixup_violations += vr["slide_auth_pointers"]
                opcode_violations += vr["unsupported_opcodes"]
                samples.extend(vr["samples"][: 25 - len(samples)])

    total_violations = arm64e_header_violations + dsc_magic_violations + auth_fixup_violations + opcode_violations
    clean = total_violations == 0

    report: dict[str, Any] = {
        "targets": [str(t) for t in targets],
        "clean": clean,
        "files_scanned": files_scanned,
        "macho_checked": macho_checked,
        "dsc_checked": len(dsc_files),
        "total_violations": total_violations,
        "arm64e_header_violations": arm64e_header_violations,
        "dsc_magic_violations": dsc_magic_violations,
        "auth_fixup_violations": auth_fixup_violations,
        "opcode_violations": opcode_violations,
        "opcode_violation_breakdown": breakdown,
        "sample_violations": samples,
        "elapsed_sec": round(time.time() - t0, 2),
    }

    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    status = "CLEAN" if clean else "VIOLATIONS_FOUND"
    print(
        f"[verify_arm64_clean] {status} files={report['files_scanned']} "
        f"macho={macho_checked} dsc={len(dsc_files)} violations={total_violations} "
        f"(hdr={arm64e_header_violations} dsc_magic={dsc_magic_violations} "
        f"fixup={auth_fixup_violations} opcodes={opcode_violations}) "
        f"elapsed={report['elapsed_sec']}s",
        flush=True,
    )
    return report


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Strict ARMv8.0-A (T8010) Mach-O & DSC cleanliness verifier")
    ap.add_argument("targets", nargs="+", help="Directory trees or individual Mach-O / DSC files to verify")
    ap.add_argument("--workers", type=int, default=0, help="Worker process count")
    ap.add_argument("--report", default=None, help="Output JSON report path")
    args = ap.parse_args(argv)

    rep_p = Path(args.report) if args.report else None
    report = verify_targets(
        [Path(t) for t in args.targets],
        workers=args.workers,
        include_dsc=True,
        report_path=rep_p,
    )
    return 0 if report["clean"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

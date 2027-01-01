#!/usr/bin/env python3
"""Inject one or more weak LC_LOAD_WEAK_DYLIB commands into SpringBoard's launcher Mach-O.

Calculates the minimum 0x40-aligned __TEXT forward shift required for all missing
weak dylib load commands (never clobbering __TEXT sections or colliding with
__LINKEDIT), and optionally re-signs while verifying 100% entitlement preservation
(including the >= 40 KB SpringBoard entitlement plist) and weak load commands.
"""
from __future__ import annotations

import argparse
import os
import plistlib
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set

TOOLS_DIR = Path(__file__).resolve().parent
IOS18_TOOLS = TOOLS_DIR.parents[1] / "d111_ios18" / "tools"
if IOS18_TOOLS.is_dir() and str(IOS18_TOOLS) not in sys.path:
    sys.path.insert(0, str(IOS18_TOOLS))

try:
    import macho_lc  # type: ignore
except ImportError:
    macho_lc = None

MH_MAGIC_64 = 0xFEEDFACF
LC_SEGMENT_64 = 0x19
LC_MAIN = 0x80000028
LC_FUNCTION_STARTS = 0x26
LC_LOAD_DYLIB = 0x0C
LC_LOAD_WEAK_DYLIB = 0x80000018
SHIFT_ALIGN = 0x40
DEFAULT_SB_DYLIBS = (
    "/usr/lib/libygr_ccfix.dylib",
    "/usr/lib/libyigitzra1n_sb.dylib",
)


def encode_uleb128(val: int) -> bytes:
    out = bytearray()
    while True:
        b = val & 0x7F
        val >>= 7
        if val:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def _dylib_cmdsize(dylib_path: str) -> int:
    raw_path = dylib_path.encode("utf-8") + b"\x00"
    return (24 + len(raw_path) + 7) & ~7


def _parse_dylib_commands(data: bytes) -> tuple:
    magic, _, _, _, ncmds, sizeofcmds, _, _ = struct.unpack_from("<IIIIIIII", data, 0)
    if magic != MH_MAGIC_64:
        raise ValueError("Not a 64-bit Mach-O")
    all_dylibs: Set[str] = set()
    weak_dylibs: Set[str] = set()
    off = 32
    for _ in range(ncmds):
        cmd, csz = struct.unpack_from("<II", data, off)
        if cmd in (LC_LOAD_DYLIB, LC_LOAD_WEAK_DYLIB):
            name_off = struct.unpack_from("<I", data, off + 8)[0]
            cur = data[off + name_off : off + csz].split(b"\x00", 1)[0].decode("utf-8", "ignore")
            all_dylibs.add(cur)
            if cmd == LC_LOAD_WEAK_DYLIB:
                weak_dylibs.add(cur)
        off += csz
    return all_dylibs, weak_dylibs, ncmds, sizeofcmds


def _ent_keys(plist_path: Path) -> List[str]:
    if not plist_path.is_file() or plist_path.stat().st_size == 0:
        return []
    with plist_path.open("rb") as fh:
        data = plistlib.load(fh)
    return sorted(data.keys()) if isinstance(data, dict) else []


def inject_springboard_weak_many(
    in_path: Path,
    dylib_paths: Sequence[str],
    out_path: Path,
    *,
    resign: bool = False,
    bundle_id: str = "com.apple.springboard",
    ent_source: Optional[Path] = None,
    min_ent_bytes: int = 0,
) -> Dict[str, object]:
    """Inject multiple weak dylibs in one calculated __TEXT shift and optionally re-sign."""
    requested = [str(p) for p in dylib_paths if str(p)]
    if not requested:
        raise ValueError("No dylib paths specified")

    if resign and macho_lc is None:
        raise RuntimeError("macho_lc unavailable for SpringBoard entitlement dump/resign")

    ent_ref = ent_source if ent_source is not None else in_path

    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        ent_before = td_p / "sb_before.ent.plist"
        ent_after = td_p / "sb_after.ent.plist"
        has_ent = False
        keys_before: List[str] = []
        ent_bytes_before = 0
        if resign:
            has_ent = bool(macho_lc.dump_entitlements(str(ent_ref), str(ent_before)))
            if has_ent and ent_before.is_file():
                ent_bytes_before = ent_before.stat().st_size
                keys_before = _ent_keys(ent_before)
            if min_ent_bytes > 0 and ent_bytes_before < min_ent_bytes:
                raise RuntimeError(
                    f"SpringBoard entitlement plist too small before resign: "
                    f"{ent_bytes_before} bytes < required {min_ent_bytes} bytes"
                )

        work_bin = td_p / "sb_work"
        shutil.copy2(in_path, work_bin)
        os.chmod(work_bin, 0o755)
        if resign:
            macho_lc.strip_sig(str(work_bin))

        data = bytearray(work_bin.read_bytes())
        all_dylibs, weak_dylibs, ncmds, sizeofcmds = _parse_dylib_commands(bytes(data))

        # Fail closed if a requested path is already present as a non-weak load command.
        missing: List[str] = []
        for dp in requested:
            if dp in weak_dylibs:
                continue
            if dp in all_dylibs:
                raise RuntimeError(f"{dp} already present as strong LC_LOAD_DYLIB in {in_path}")
            missing.append(dp)

        shift = 0
        if missing:
            end_cmds = 32 + sizeofcmds
            min_sec_off = len(data)
            max_text_end = 0
            text_seg_end = 0
            max_sec_align = SHIFT_ALIGN
            old_entry = None
            func_starts_off = None
            unwind_off = None
            unwind_sz = 0
            text_sec_sz = 0
            sec_patch_offsets: List[int] = []

            off = 32
            for _ in range(ncmds):
                cmd, csz = struct.unpack_from("<II", data, off)
                if cmd == LC_SEGMENT_64:
                    segname = data[off + 8 : off + 24].split(b"\x00", 1)[0].decode("ascii", "ignore")
                    nsects = struct.unpack_from("<I", data, off + 64)[0]
                    if segname == "__TEXT":
                        fileoff, filesize = struct.unpack_from("<QQ", data, off + 40)
                        text_seg_end = fileoff + filesize
                    for s in range(nsects):
                        soff = off + 72 + s * 80
                        sname = data[soff : soff + 16].split(b"\x00", 1)[0].decode("ascii", "ignore")
                        saddr, ssize, sfoff, salign = struct.unpack_from("<QQII", data, soff + 32)
                        if segname == "__TEXT" and sfoff > 0:
                            min_sec_off = min(min_sec_off, sfoff)
                            max_text_end = max(max_text_end, sfoff + ssize)
                            if 0 <= salign <= 10:
                                max_sec_align = max(max_sec_align, 1 << salign)
                            sec_patch_offsets.append(soff)
                            if sname == "__unwind_info":
                                unwind_off, unwind_sz = sfoff, ssize
                            elif sname == "__text":
                                text_sec_sz = ssize
                elif cmd == LC_MAIN:
                    old_entry = struct.unpack_from("<Q", data, off + 8)[0]
                elif cmd == LC_FUNCTION_STARTS:
                    func_starts_off, _ = struct.unpack_from("<II", data, off + 8)
                off += csz

            added_cmdsize = sum(_dylib_cmdsize(dp) for dp in missing)
            avail_room = min_sec_off - end_cmds
            if added_cmdsize > avail_room:
                step = max(SHIFT_ALIGN, max_sec_align)
                needed = added_cmdsize - avail_room
                shift = ((needed + step - 1) // step) * step

            if shift > 0:
                if max_text_end + shift > text_seg_end:
                    raise RuntimeError(
                        f"Insufficient space at end of __TEXT segment for +{hex(shift)} shift"
                    )
                if end_cmds + added_cmdsize > min_sec_off + shift:
                    raise RuntimeError(
                        f"Insufficient header room for {len(missing)} weak dylibs even after +{hex(shift)} shift"
                    )
                if any(data[max_text_end : max_text_end + shift]):
                    raise RuntimeError(
                        f"Non-zero bytes in __TEXT shift target [{hex(max_text_end)}:{hex(max_text_end + shift)}]"
                    )

                # Move __TEXT sections forward by shift.
                blob = bytes(data[min_sec_off:max_text_end])
                data[min_sec_off : min_sec_off + shift] = b"\x00" * shift
                data[min_sec_off + shift : max_text_end + shift] = blob

                # Patch section headers.
                for soff in sec_patch_offsets:
                    saddr, ssize, sfoff = struct.unpack_from("<QQI", data, soff + 32)
                    struct.pack_into("<QQI", data, soff + 32, saddr + shift, ssize, sfoff + shift)

                # Patch LC_MAIN entryoff.
                off = 32
                for _ in range(ncmds):
                    cmd, csz = struct.unpack_from("<II", data, off)
                    if cmd == LC_MAIN and old_entry is not None:
                        struct.pack_into("<Q", data, off + 8, old_entry + shift)
                    off += csz

                # Patch __unwind_info function offset entries referencing old_entry.
                if unwind_off is not None and old_entry is not None:
                    base = unwind_off + shift
                    entry_end_cands = {old_entry, old_entry + 4, old_entry + 0x14}
                    if text_sec_sz > 0:
                        entry_end_cands.add(old_entry + text_sec_sz)
                    for p in range(base, base + unwind_sz - 3, 4):
                        v = struct.unpack_from("<I", data, p)[0]
                        if v in entry_end_cands:
                            struct.pack_into("<I", data, p, v + shift)

                # Patch LC_FUNCTION_STARTS single-entry ULEB128 if it matches old_entry.
                if func_starts_off is not None and old_entry is not None:
                    old_u = encode_uleb128(old_entry)
                    new_u = encode_uleb128(old_entry + shift)
                    if (
                        len(old_u) == len(new_u)
                        and bytes(data[func_starts_off : func_starts_off + len(old_u)]) == old_u
                    ):
                        data[func_starts_off : func_starts_off + len(new_u)] = new_u
                    else:
                        raise RuntimeError("Unexpected LC_FUNCTION_STARTS encoding")

            # Write all missing LC_LOAD_WEAK_DYLIB commands sequentially.
            cursor = end_cmds
            for dp in missing:
                raw_path = dp.encode("utf-8") + b"\x00"
                csz = (24 + len(raw_path) + 7) & ~7
                lc = struct.pack("<IIIIII", LC_LOAD_WEAK_DYLIB, csz, 24, 2, 0x10000, 0x10000) + raw_path
                lc += b"\x00" * (csz - len(lc))
                data[cursor : cursor + csz] = lc
                cursor += csz
            struct.pack_into("<II", data, 16, ncmds + len(missing), sizeofcmds + added_cmdsize)

        out_path.parent.mkdir(parents=True, exist_ok=True)
        work_bin.write_bytes(data)

        if resign:
            macho_lc.resign(str(work_bin), bundle_id, str(ent_before) if has_ent else None)
            has_after = bool(macho_lc.dump_entitlements(str(work_bin), str(ent_after)))
            ent_bytes_after = ent_after.stat().st_size if (has_after and ent_after.is_file()) else 0
            keys_after = _ent_keys(ent_after) if has_after else []
            if keys_before != keys_after:
                raise RuntimeError(
                    f"SpringBoard entitlement key mismatch: {len(keys_before)} -> {len(keys_after)}"
                )
            if min_ent_bytes > 0 and ent_bytes_after < min_ent_bytes:
                raise RuntimeError(
                    f"SpringBoard entitlement plist too small after resign: "
                    f"{ent_bytes_after} bytes < required {min_ent_bytes} bytes"
                )
            if shutil.which("codesign"):
                subprocess.run(["codesign", "--verify", "--strict", str(work_bin)], check=True)
        else:
            ent_bytes_after = 0
            keys_after = []

        # Always verify all requested dylibs exist as LC_LOAD_WEAK_DYLIB.
        _, final_weak, final_ncmds, _ = _parse_dylib_commands(work_bin.read_bytes())
        still_missing = [dp for dp in requested if dp not in final_weak]
        if still_missing:
            raise RuntimeError(f"Post-inject weak dylib verification failed, missing: {still_missing}")

        shutil.copy2(work_bin, out_path)
        os.chmod(out_path, 0o755)
        result = {
            "binary": str(out_path),
            "injected": missing,
            "all_weak_dylibs": requested,
            "shift": hex(shift),
            "ncmds_before": ncmds,
            "ncmds_after": final_ncmds,
            "resigned": resign,
            "entitlement_bytes_before": ent_bytes_before,
            "entitlement_bytes_after": ent_bytes_after,
            "entitlement_keys": len(keys_after),
        }
        print(
            f"[+] SpringBoard shift={hex(shift)} injected={missing} "
            f"(ncmds {ncmds} -> {final_ncmds}, ents={len(keys_after)} keys / {ent_bytes_after} B)"
        )
        return result


def inject_springboard_weak(in_path: Path, dylib_path: str, out_path: Path) -> None:
    """Backward-compatible single-dylib wrapper."""
    inject_springboard_weak_many(in_path, [dylib_path], out_path, resign=False)


def _run_self_test() -> int:
    """Verify dynamic multi-dylib +0x80 shift math on a synthetic 64-bit Mach-O."""
    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        # Build minimal Mach-O: header(32) + LC_SEGMENT_64(__TEXT, 3 secs: 72+240=312)
        # + LC_MAIN(24) + LC_FUNCTION_STARTS(16) => sizeofcmds = 352, end_cmds = 384 (0x180).
        # Place __text at 0x190 (only 0x10 padding -> needs shift for 2 weak dylibs!).
        sizeofcmds = 312 + 24 + 16
        ncmds = 3
        text_foff = 0x190
        text_sz = 0x14
        stubs_foff = text_foff + text_sz
        stubs_sz = 0x10
        unwind_foff = stubs_foff + stubs_sz
        unwind_sz = 0x10
        func_starts_foff = 0x400
        total_sz = 0x500
        buf = bytearray(total_sz)
        # mach_header_64
        struct.pack_into("<8I", buf, 0, MH_MAGIC_64, 0x0100000C, 0, 2, ncmds, sizeofcmds, 0, 0)
        off = 32
        # LC_SEGMENT_64 __TEXT
        struct.pack_into("<II", buf, off, LC_SEGMENT_64, 312)
        buf[off + 8 : off + 14] = b"__TEXT"
        struct.pack_into("<QQQQIIII", buf, off + 24, 0x100000000, 0x400, 0, 0x400, 5, 5, 3, 0)
        # __text
        s0 = off + 72
        buf[s0 : s0 + 6] = b"__text"
        struct.pack_into("<QQII", buf, s0 + 32, 0x100000000 + text_foff, text_sz, text_foff, 2)
        # __auth_stubs
        s1 = s0 + 80
        buf[s1 : s1 + 12] = b"__auth_stubs"
        struct.pack_into("<QQII", buf, s1 + 32, 0x100000000 + stubs_foff, stubs_sz, stubs_foff, 2)
        # __unwind_info
        s2 = s1 + 80
        buf[s2 : s2 + 13] = b"__unwind_info"
        struct.pack_into("<QQII", buf, s2 + 32, 0x100000000 + unwind_foff, unwind_sz, unwind_foff, 2)
        off += 312
        # LC_MAIN
        struct.pack_into("<IIQQ", buf, off, LC_MAIN, 24, text_foff, 0)
        off += 24
        # LC_FUNCTION_STARTS
        struct.pack_into("<IIII", buf, off, LC_FUNCTION_STARTS, 16, func_starts_foff, 4)
        # Section sentinel bytes + unwind + function starts
        buf[text_foff : text_foff + 4] = b"\xC0\x03\x5F\xD6"
        struct.pack_into("<II", buf, unwind_foff, text_foff, text_foff + 0x14)
        old_u = encode_uleb128(text_foff)
        buf[func_starts_foff : func_starts_foff + len(old_u)] = old_u

        in_bin = td_p / "sb_in"
        out_bin = td_p / "sb_out"
        in_bin.write_bytes(buf)
        res = inject_springboard_weak_many(in_bin, DEFAULT_SB_DYLIBS, out_bin, resign=False)
        assert res["shift"] == "0x80", f"Expected 0x80 shift, got {res['shift']}"
        assert res["ncmds_after"] == 5, f"Expected 5 ncmds, got {res['ncmds_after']}"
        out_data = out_bin.read_bytes()
        assert out_data[text_foff + 0x80 : text_foff + 0x84] == b"\xC0\x03\x5F\xD6"
        # Re-running must be idempotent (0 injected, 0 shift).
        res2 = inject_springboard_weak_many(out_bin, DEFAULT_SB_DYLIBS, out_bin, resign=False)
        assert res2["injected"] == [] and res2["shift"] == "0x0", f"Not idempotent: {res2}"
        print("[+] inject_sb_ccfix self-test PASS")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    args_in = list(sys.argv[1:] if argv is None else argv)
    if args_in == ["--self-test"]:
        return _run_self_test()
    if len(args_in) == 3 and not args_in[0].startswith("-"):
        inject_springboard_weak(Path(args_in[0]), args_in[1], Path(args_in[2]))
        return 0

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--in", dest="in_path", required=True, type=Path)
    ap.add_argument("--out", dest="out_path", required=True, type=Path)
    ap.add_argument("--dylib", dest="dylibs", action="append", default=[])
    ap.add_argument("--resign", action="store_true")
    ap.add_argument("--bundle-id", default="com.apple.springboard")
    ap.add_argument("--min-ent-bytes", type=int, default=0)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args(args_in)
    if args.self_test:
        return _run_self_test()
    dylibs = args.dylibs if args.dylibs else list(DEFAULT_SB_DYLIBS)
    inject_springboard_weak_many(
        args.in_path,
        dylibs,
        args.out_path,
        resign=args.resign,
        bundle_id=args.bundle_id,
        min_ent_bytes=args.min_ent_bytes,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

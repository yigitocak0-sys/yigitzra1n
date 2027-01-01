#!/usr/bin/env python3
"""Dynamic Qualcomm A10 baseband relinker for iOS 26.7.5 (d11ap / d10ap).

Reuses the verified v6.2.1/v6.2.3 relinking engine from
targets/d111_ios18/tools/relink_qc_baseband_a10.py (including
_patch_scratch_map_extra1() and .qc_relink_v3 stamp semantics) while adding
iOS 26 IM4P handling (kc26.unpack / kc26.wrap_lzss), atomic .tmp writes, and
explicit verification of Qualcomm donor kexts (QCOM_DONOR_KEXTS) and Intel
removal kexts (INTEL_REMOVE_KEXTS).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import plistlib
import re
import struct
import sys
import tempfile
from pathlib import Path

TOOLS_26 = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_26.parents[2]
TOOLS_18 = REPO_ROOT / "targets" / "d111_ios18" / "tools"
for _p in (str(TOOLS_26), str(TOOLS_18)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import kc26  # noqa: E402
import relink_qc_baseband_a10 as rqc18  # noqa: E402

QC_STAMP_NAME = ".qc_relink_v3"
QCOM_DONOR_KEXTS = list(rqc18.QCOM_DONOR_KEXTS)
INTEL_REMOVE_KEXTS = list(rqc18.INTEL_REMOVE_KEXTS)


def _load_kc_raw(path: Path) -> bytes:
    data = path.read_bytes()
    if data[:4] in (b"\xcf\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xca\xfe\xba\xbe"):
        return kc26.thin(data)
    raw, _desc = kc26.unpack(data)
    return kc26.thin(raw)


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp_name, str(path))
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def _sign_extend(val: int, bits: int) -> int:
    sign = 1 << (bits - 1)
    return (val & (sign - 1)) - (val & sign)


def _find_extra1_trampoline(buf: bytes | bytearray) -> dict:
    segs = kc26.segments(bytes(buf))
    if "scratch" in segs:
        sc_vm, sc_vmsz, sc_foff, sc_fsz, _ = segs["scratch"]
        if sc_fsz < 0x50 or sc_vmsz < 0x50:
            raise RuntimeError(f"'scratch' segment too small for extra 1 mapping stub ({sc_fsz:#x} B)")
        bl_w, b_w = struct.unpack_from("<2I", buf, sc_foff + 0x20)
        if (bl_w & 0xFC000000) != 0x94000000 or (b_w & 0xFC000000) != 0x14000000:
            raise RuntimeError(
                f"Unexpected iOS 26 'scratch' stub tail at {sc_vm + 0x20:#x}: "
                f"bl={bl_w:#x} b={b_w:#x} (expected BL + B trampoline)"
            )
        return {
            "mode": "scratch",
            "tail_vm": sc_vm + 0x24,
            "tail_foff": sc_foff + 0x24,
            "prot_fn_va": (sc_vm + 0x20) + (_sign_extend(bl_w & 0x03FFFFFF, 26) << 2),
            "ret_va": (sc_vm + 0x24) + (_sign_extend(b_w & 0x03FFFFFF, 26) << 2),
        }
    if "__TEXT_EXEC" not in segs:
        raise RuntimeError("Base iOS 26.7.5 kernelcache is missing both 'scratch' and '__TEXT_EXEC' segments.")
    te_vm, te_vmsz, te_foff, te_fsz, _ = segs["__TEXT_EXEC"]
    nz = te_fsz
    while nz > 0 and buf[te_foff + nz - 1] == 0:
        nz -= 1
    tail_off = (nz - 1) & ~3
    if tail_off < 8 or (te_fsz - (tail_off + 4)) < 36:
        raise RuntimeError(
            f"Insufficient '__TEXT_EXEC' tail padding for extra 1 mapping stub (tail_off={tail_off:#x}, fsz={te_fsz:#x})"
        )
    bl_w, b_w = struct.unpack_from("<2I", buf, te_foff + tail_off - 4)
    if (bl_w & 0xFC000000) != 0x94000000 or (b_w & 0xFC000000) != 0x14000000:
        raise RuntimeError(
            f"Unexpected iOS 26 '__TEXT_EXEC' ext_vm stub tail at {te_vm + tail_off - 4:#x}: "
            f"bl={bl_w:#x} b={b_w:#x} (expected BL + B trampoline)"
        )
    if any(b != 0 for b in buf[te_foff + tail_off + 4 : te_foff + tail_off + 40]):
        raise RuntimeError("Expected zero padding after '__TEXT_EXEC' ext_vm stub tail")
    bl_va = te_vm + tail_off - 4
    tail_va = te_vm + tail_off
    return {
        "mode": "text_exec_tail",
        "tail_vm": tail_va,
        "tail_foff": te_foff + tail_off,
        "prot_fn_va": bl_va + (_sign_extend(bl_w & 0x03FFFFFF, 26) << 2),
        "ret_va": tail_va + (_sign_extend(b_w & 0x03FFFFFF, 26) << 2),
    }


def _check_scratch_stub_compat(buf: bytes) -> None:
    _find_extra1_trampoline(buf)


def _patch_map_extra1_ios26(out: bytearray, _segs, extra1_vm: int, extra1_sz: int) -> dict:
    tr = _find_extra1_trampoline(out)
    if tr["mode"] == "scratch":
        return _ORIG_PATCH_SCRATCH_MAP_EXTRA1(out, _segs, extra1_vm, extra1_sz)
    if (extra1_vm & 0xFFF) != 0 or (extra1_sz & 0xFFF) != 0:
        raise RuntimeError(f"Unaligned extra 1 range: vm={extra1_vm:#x} sz={extra1_sz:#x}")
    pages4k = extra1_sz >> 12
    if pages4k <= 0 or pages4k > 0xFFFF:
        raise RuntimeError(f"extra 1 size out of movz<<12 range: {extra1_sz:#x}")
    tail_vm = tr["tail_vm"]
    tail_foff = tr["tail_foff"]
    prot_fn_va = tr["prot_fn_va"]
    ret_va = tr["ret_va"]

    diff_pages = (extra1_vm - (tail_vm & ~0xFFF)) >> 12
    if not (-(1 << 20) <= diff_pages < (1 << 20)):
        raise RuntimeError(f"extra 1 ADRP page delta out of range: {diff_pages}")
    imm21 = diff_pages & 0x1FFFFF
    w_adrp = 0x90000000 | ((imm21 & 3) << 29) | ((imm21 >> 2) << 5) | 0
    w_mov_sz = 0xD2800001 | (pages4k << 5)
    w_lsl_sz = 0xD374CC21
    bl_off = (prot_fn_va - (tail_vm + 0x20)) >> 2
    b_off = (ret_va - (tail_vm + 0x24)) >> 2
    if not (-(1 << 25) <= bl_off < (1 << 25)) or not (-(1 << 25) <= b_off < (1 << 25)):
        raise RuntimeError(f"Branch delta out of range from __TEXT_EXEC tail: bl={bl_off}, b={b_off}")
    w_bl = 0x94000000 | (bl_off & 0x03FFFFFF)
    w_b = 0x14000000 | (b_off & 0x03FFFFFF)
    patch_words = (
        w_adrp,
        w_mov_sz,
        w_lsl_sz,
        0xD2800002,
        0xD2800003,
        0xD2800004,
        0xD2800005,
        0xD2800006,
        w_bl,
        w_b,
    )
    struct.pack_into("<10I", out, tail_foff, *patch_words)
    return {
        "mode": tr["mode"],
        "tail_vm": tail_vm,
        "prot_fn_va": prot_fn_va,
        "ret_va": ret_va,
    }


_ORIG_PATCH_SCRATCH_MAP_EXTRA1 = rqc18._patch_scratch_map_extra1
_ORIG_MATCH_SKYWALK_VTABLES = rqc18.match_skywalk_vtables


def _accessor_sig(buf: bytes, kc_segs, va: int) -> tuple[str, ...] | None:
    fo = rqc18.bka.va2f(kc_segs, va)
    if fo is None or fo + 32 > len(buf):
        return None
    words = struct.unpack_from("<8I", buf, fo)
    out: list[str] = []
    for w in words:
        if (w & 0xFFC003FF) == 0xF9400008:  # ldr x8, [x0, #imm] (mask object ivar offset)
            out.append("LDR_X8_OBJ")
        elif (w & 0xFF00001F) == 0xB4000008:  # cbz x8, #imm
            out.append("CBZ_X8")
        elif w == 0xF9400108:  # ldr x8, [x8]
            out.append("LDR_X8_DEREF")
        elif (w & 0xFF000000) in (0x14000000, 0x94000000):
            out.append("B" if (w >> 31) == 0 else "BL")
        else:
            out.append(f"{w:#x}")
        if w in (0xD65F03C0, 0xD65F0FFF):
            break
    return tuple(out)


def _match_skywalk_vtables_ios26(buf17, segs17, by17, buf26, segs26, by26):
    va_map = _ORIG_MATCH_SKYWALK_VTABLES(buf17, segs17, by17, buf26, segs26, by26)
    bid = "com.apple.iokit.IOSkywalkFamily"
    _, k17 = rqc18.parse_kext_macho(buf17, segs17, by17[bid]["_PrelinkExecutableLoadAddr"])
    _, k26 = rqc18.parse_kext_macho(buf26, segs26, by26[bid]["_PrelinkExecutableLoadAddr"])
    v17 = rqc18.extract_kext_vtables(buf17, segs17, k17)
    v26 = rqc18.extract_kext_vtables(buf26, segs26, k26)
    for cls, (_vt17, _mc17, e17) in v17.items():
        if cls not in v26:
            continue
        _vt26, _mc26, e26 = v26[cls]
        if len(e17) == len(e26):
            continue
        # Only map entries whose normalized accessor signature matches a single unique slot in iOS 26.
        sig_index: dict[tuple[str, ...], list[int]] = {}
        for a26 in e26:
            sig = _accessor_sig(buf26, segs26, a26)
            if sig is not None:
                sig_index.setdefault(sig, []).append(a26)
        for a17 in e17:
            if a17 in va_map:
                continue
            sig = _accessor_sig(buf17, segs17, a17)
            if sig is not None:
                hits = sig_index.get(sig, [])
                if len(hits) == 1:
                    va_map[a17] = hits[0]
    return va_map


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _strip_dict_key(dict_bytes: bytes, key: str) -> bytes:
    pat = re.compile(
        rf"<key>{re.escape(key)}</key>\s*<(?:integer|string)[^>]*>[^<]*</(?:integer|string)>\s*".encode("utf-8"),
        re.DOTALL,
    )
    return pat.sub(b"", dict_bytes)


def _fix_qc_nested_headers_and_xml(qc_raw: bytes) -> tuple[bytes, dict]:
    """Fix embedded kmod_info.address, nested Mach-O header-relative offsets,
    stale _PrelinkExecutableSourceAddr, and verify post-relink QC invariants."""
    out = bytearray(qc_raw)
    segs = kc26.segments(qc_raw)
    if "extra 1" not in segs or "__PRELINK_INFO" not in segs:
        raise RuntimeError("Relinked Qualcomm kernelcache missing 'extra 1' or '__PRELINK_INFO'")
    ex_vm, ex_vmsz, ex_foff, ex_fsz, _ = segs["extra 1"]
    pi_vm, pi_vmsz, pi_foff, pi_fsz, _ = segs["__PRELINK_INFO"]

    xml_end = out.find(b"\x00", pi_foff, pi_foff + pi_fsz)
    if xml_end < 0:
        xml_end = pi_foff + pi_fsz
    xml_bytes = bytes(out[pi_foff:xml_end])
    kc26.strict(xml_bytes)
    _, _, _, by_bid, _, _ = rqc18.bka.parse_kc(bytes(out))

    for bid in INTEL_REMOVE_KEXTS:
        if bid not in QCOM_DONOR_KEXTS and bid in by_bid:
            raise RuntimeError(f"Intel kext still present in Qualcomm kernelcache: {bid}")

    kmod_fixed = 0
    nested_segs_fixed = 0
    nested_sects_fixed = 0

    for bid in QCOM_DONOR_KEXTS:
        entry = by_bid.get(bid)
        if not entry:
            raise RuntimeError(f"Missing expected Qualcomm donor kext in __PRELINK_INFO: {bid}")
        new_la = int(entry["_PrelinkExecutableLoadAddr"])
        new_kmod = int(entry.get("_PrelinkKmodInfo", 0))
        if not (ex_vm <= new_la < ex_vm + ex_vmsz):
            raise RuntimeError(f"QC kext {bid} load addr {new_la:#x} outside extra 1 ({ex_vm:#x}+{ex_vmsz:#x})")

        # 1. Fix embedded kmod_info.address (+0x9c) inside extra 1.
        if new_kmod:
            kmod_foff = ex_foff + (new_kmod - ex_vm)
            if kmod_foff + 0xA4 > len(out):
                raise RuntimeError(f"kmod_info out of bounds for {bid}")
            struct.pack_into("<Q", out, kmod_foff + 0x9C, new_la)
            kmod_fixed += 1

        # 2. Normalize nested Mach-O LC_SEGMENT_64 fileoff & section_64 offset to kext-header-relative.
        k_foff = ex_foff + (new_la - ex_vm)
        magic, _, _, _, ncmds, sizeofcmds, _, _ = struct.unpack_from("<8I", out, k_foff)
        if magic != 0xFEEDFACF:
            raise RuntimeError(f"Invalid nested Mach-O magic {magic:#x} for {bid} at {new_la:#x}")
        lc_off = k_foff + 32
        lc_lim = lc_off + sizeofcmds
        for _ in range(ncmds):
            if lc_off + 8 > lc_lim:
                break
            cmd, cmdsize = struct.unpack_from("<2I", out, lc_off)
            if cmd == 0x19 and cmdsize >= 72:
                vmaddr, vmsize, fileoff, filesize = struct.unpack_from("<4Q", out, lc_off + 24)
                nsects = struct.unpack_from("<I", out, lc_off + 64)[0]
                if filesize > 0 and vmaddr >= new_la:
                    rel_foff = vmaddr - new_la
                    struct.pack_into("<Q", out, lc_off + 40, rel_foff)
                    nested_segs_fixed += 1
                sp = lc_off + 72
                for _si in range(nsects):
                    if sp + 80 > lc_off + cmdsize:
                        break
                    saddr, _ssize, soff = struct.unpack_from("<QQI", out, sp + 32)
                    if soff != 0 and saddr >= new_la:
                        struct.pack_into("<I", out, sp + 48, saddr - new_la)
                        nested_sects_fixed += 1
                    sp += 80
            lc_off += cmdsize

        # 3. Strip stale _PrelinkExecutableSourceAddr from copied QC kext dict in XML.
        bid_tag = f"<string>{bid}</string>".encode("utf-8")
        pos = xml_bytes.find(bid_tag)
        if pos >= 0:
            d_start = xml_bytes.rfind(b"<dict>", 0, pos)
            if d_start >= 0:
                d_end = rqc18.xml_elem_end(xml_bytes, d_start)
                old_d = xml_bytes[d_start:d_end]
                new_d = _strip_dict_key(old_d, "_PrelinkExecutableSourceAddr")
                if new_d != old_d:
                    xml_bytes = xml_bytes[:d_start] + new_d + xml_bytes[d_end:]

    # Rewrite cleaned XML back into __PRELINK_INFO (shrinks slightly; zero-pad tail).
    if len(xml_bytes) + 1 > pi_fsz:
        raise RuntimeError("Cleaned __PRELINK_INFO XML exceeded allocated segment size")
    out[pi_foff : pi_foff + pi_fsz] = b"\x00" * pi_fsz
    out[pi_foff : pi_foff + len(xml_bytes)] = xml_bytes

    # Verify OSUnserializeXML parses cleanly and kmod_info.address matches load_addr for all 4 QC kexts.
    kc26.strict(xml_bytes)
    _, _, _, by_chk, _, _ = rqc18.bka.parse_kc(bytes(out))
    for bid in QCOM_DONOR_KEXTS:
        ent = by_chk[bid]
        if "_PrelinkExecutableSourceAddr" in ent:
            raise RuntimeError(f"Stale _PrelinkExecutableSourceAddr remained for {bid}")
        new_la = int(ent["_PrelinkExecutableLoadAddr"])
        new_kmod = int(ent.get("_PrelinkKmodInfo", 0))
        if new_kmod:
            got_la = struct.unpack_from("<Q", out, ex_foff + (new_kmod - ex_vm) + 0x9C)[0]
            if got_la != new_la:
                raise RuntimeError(f"kmod_info.address mismatch for {bid}: {got_la:#x} != {new_la:#x}")

    return bytes(out), {
        "kmod_fixed": kmod_fixed,
        "nested_segs_fixed": nested_segs_fixed,
        "nested_sects_fixed": nested_sects_fixed,
    }


def _relinker_fingerprint() -> str:
    h = hashlib.sha256()
    for p in (
        Path(__file__).resolve(),
        TOOLS_18 / "relink_qc_baseband_a10.py",
        TOOLS_26 / "a10_vtable_upgrade_ios26.py",
    ):
        if p.is_file():
            h.update(p.name.encode("utf-8"))
            h.update(p.read_bytes())
    return h.hexdigest()


def verify_qc_stamp_manifest(
    stamp_path: Path,
    kc26_intel_path: Path,
    kc17_donor_path: Path,
    out_im4p_path: Path,
) -> bool:
    if not (stamp_path.is_file() and kc26_intel_path.is_file() and kc17_donor_path.is_file() and out_im4p_path.is_file()):
        return False
    try:
        meta = json.loads(stamp_path.read_text(encoding="utf-8"))
    except Exception:
        return False
    if not isinstance(meta, dict) or meta.get("format") != "qc_relink_v3_manifest":
        return False
    return (
        meta.get("intel_kc_sha256") == _sha256_file(kc26_intel_path)
        and meta.get("donor_kc_sha256") == _sha256_file(kc17_donor_path)
        and meta.get("relinker_sha256") == _relinker_fingerprint()
        and meta.get("out_im4p_sha256") == _sha256_file(out_im4p_path)
    )


def relink_qc_kernel_ios26(
    kc26_intel_path: str | Path,
    kc17_donor_path: str | Path,
    out_raw: str | Path,
    out_im4p: str | Path | None = None,
    stamp_path: str | Path | None = None,
) -> dict:
    kc26_p = Path(kc26_intel_path)
    kc17_p = Path(kc17_donor_path)
    out_raw_p = Path(out_raw)
    out_im4p_p = Path(out_im4p) if out_im4p else None

    if not kc26_p.is_file() or kc26_p.stat().st_size == 0:
        raise FileNotFoundError(f"Missing base Intel iOS 26 kernelcache: {kc26_p}")
    if not kc17_p.is_file() or kc17_p.stat().st_size == 0:
        raise FileNotFoundError(f"Missing Qualcomm donor kernelcache (ipadpro2 17.7.11): {kc17_p}")

    raw26 = _load_kc_raw(kc26_p)
    raw17 = _load_kc_raw(kc17_p)
    _check_scratch_stub_compat(raw26)

    with tempfile.TemporaryDirectory(prefix="ygr_qc26_") as td:
        td_p = Path(td)
        in26 = td_p / "kc26_intel.bin"
        in17 = td_p / "kc17_qc.bin"
        tmp_raw = td_p / "kc26_qc.bin"
        in26.write_bytes(raw26)
        in17.write_bytes(raw17)

        rqc18._patch_scratch_map_extra1 = _patch_map_extra1_ios26
        rqc18.match_skywalk_vtables = _match_skywalk_vtables_ios26
        try:
            res = rqc18.relink_qc_kernel(str(in26), str(in17), str(tmp_raw), out_im4p=None)
        finally:
            rqc18._patch_scratch_map_extra1 = _ORIG_PATCH_SCRATCH_MAP_EXTRA1
            rqc18.match_skywalk_vtables = _ORIG_MATCH_SKYWALK_VTABLES
        qc_raw = tmp_raw.read_bytes()

    qc_raw, post_stats = _fix_qc_nested_headers_and_xml(qc_raw)
    res.update(post_stats)

    _atomic_write(out_raw_p, qc_raw)
    if out_im4p_p is not None:
        wrapped = kc26.wrap_lzss(qc_raw, desc=b"yigitzra1n-a10-qc-26.7.5")
        _atomic_write(out_im4p_p, wrapped)

    if stamp_path is not None:
        st_p = Path(stamp_path)
    elif out_im4p_p is not None:
        st_p = out_im4p_p.parent / QC_STAMP_NAME
    else:
        st_p = out_raw_p.parent / QC_STAMP_NAME
    manifest = {
        "format": "qc_relink_v3_manifest",
        "extra1_vm": hex(res["extra1_vm"]),
        "extra1_sz": hex(res["extra1_sz"]),
        "total_size": hex(res["total_size"]),
        "kmod_fixed": post_stats["kmod_fixed"],
        "nested_segs_fixed": post_stats["nested_segs_fixed"],
        "nested_sects_fixed": post_stats["nested_sects_fixed"],
        "intel_kc_sha256": _sha256_file(kc26_p),
        "donor_kc_sha256": _sha256_file(kc17_p),
        "relinker_sha256": _relinker_fingerprint(),
        "out_raw_sha256": _sha256_file(out_raw_p),
        "out_im4p_sha256": _sha256_file(out_im4p_p) if out_im4p_p is not None else "",
    }
    _atomic_write(st_p, (json.dumps(manifest, indent=2) + "\n").encode("utf-8"))
    res["stamp"] = str(st_p)
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description="Relink Qualcomm baseband kexts into iOS 26.7.5 A10 kernelcache")
    ap.add_argument("--kc26", required=True, help="Base Intel iOS 26.7.5 kernelcache (.im4p or raw Mach-O)")
    ap.add_argument("--kc17", required=True, help="Qualcomm donor ipadpro2 17.7.11 kernelcache (.im4p or raw)")
    ap.add_argument("--out-raw", required=True, help="Output raw Qualcomm kernelcache path")
    ap.add_argument("--out-im4p", default="", help="Optional output LZSS IM4P path")
    ap.add_argument("--stamp", default="", help="Optional .qc_relink_v3 stamp path")
    args = ap.parse_args()
    res = relink_qc_kernel_ios26(
        args.kc26,
        args.kc17,
        args.out_raw,
        out_im4p=args.out_im4p or None,
        stamp_path=args.stamp or None,
    )
    print(
        f"[+] Built Qualcomm A10 iOS 26.7.5 kernelcache: "
        f"extra1={res['extra1_vm']:#x}+{res['extra1_sz']:#x}, "
        f"kaslr+={res['kaslr_added']}, resolved={res['resolved']}, "
        f"size={res['total_size']:#x}, stamp={res['stamp']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

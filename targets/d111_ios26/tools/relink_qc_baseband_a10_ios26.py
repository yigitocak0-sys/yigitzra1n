#!/usr/bin/env python3
"""Dynamic Qualcomm A10 baseband relinker for iOS 26.7.5 (d11ap / d10ap).

Relinks the 4 iPadOS 17.7.11 Qualcomm baseband kexts into the verified W^X
iOS 26.7.5 Intel base kernelcache with:
- Strict W^X segmentation:
    * `extra 1` (maxprot=3, initprot=3, RW non-exec): QC `__TEXT` headers,
      `__DATA_CONST`, `__DATA`, and migrated iOS 26 vtable pool.
    * `extra 2` (maxprot=5, initprot=5, RX non-write): QC `__TEXT_EXEC`.
  Both segments are mapped via `arm_vm_page_granular_prot` in the `__TEXT_EXEC`
  tail stub (zero RWX pages).
- iOS 26 IOKit vtable ABI migration (`a10_vtable_upgrade_ios26.QC_EXTRA_RULES`):
    * `IOSkywalkNetworkInterface` (213 -> 214, slot 182 insertion) for
      `AppleBasebandPCISkywalkInterfaceBase`, `AppleBasebandPCIPDPSkywalkInterface`,
      and `AppleBasebandPCIQCTunSkywalkInterface`.
    * `IOSkywalkPacketBufferPool` (31 -> 31, slots 5 & 10 refresh) for
      `AppleBasebandPCISkywalkPacketBufferPool`.
    * Virtual-call `LDR Xt, [Xvptr, #(slot*8)]` slot shift (>= 182 -> +1) and
      `ADRP+ADD` / data-pointer vtable repointing + KASLR slide updates.
    * `kalloc_type_view` `kt_size` & `OSMetaClass` `instanceSize` upgrade for
      expanded Skywalk subclasses (`+0x10` / `+0x08` computed dynamically from
      iOS 26 vs 17.7.11 parent `OSMetaClass` sizes).
- Embedded `kmod_info.address`, nested Mach-O header-relative offsets, and
  strict OSUnserializeXML validation.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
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

import a10_vtable_upgrade_ios26 as vt26  # noqa: E402
import kc26  # noqa: E402
import relink_qc_baseband_a10 as rqc18  # noqa: E402

QC_STAMP_NAME = ".qc_relink_v3"
QCOM_DONOR_KEXTS = list(rqc18.QCOM_DONOR_KEXTS)
INTEL_REMOVE_KEXTS = list(rqc18.INTEL_REMOVE_KEXTS)
PAGE_SIZE = kc26.PAGE


def _align_up(val: int, align: int) -> int:
    return (val + align - 1) & ~(align - 1)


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


def _enc_mov_imm64(val: int, rd: int = 1) -> list[int]:
    if not (0 <= val < (1 << 48)):
        raise RuntimeError(f"imm64 out of range: {val:#x}")
    chunks = [(shift, (val >> shift) & 0xFFFF) for shift in (0, 16, 32) if (val >> shift) & 0xFFFF]
    if not chunks:
        return [0xD2800000 | (rd & 0x1F)]
    insns: list[int] = []
    for idx, (shift, imm16) in enumerate(chunks):
        hw = shift // 16
        base_op = 0xD2800000 if idx == 0 else 0xF2800000
        insns.append(base_op | (hw << 21) | (imm16 << 5) | (rd & 0x1F))
    return insns


def _enc_adrp(pc: int, target: int, rd: int = 0) -> int:
    if (target & 0xFFF) != 0:
        raise RuntimeError(f"ADRP target unaligned: {target:#x}")
    diff_pages = (target - (pc & ~0xFFF)) >> 12
    if not (-(1 << 20) <= diff_pages < (1 << 20)):
        raise RuntimeError(f"ADRP page delta out of range: {diff_pages}")
    imm21 = diff_pages & 0x1FFFFF
    return 0x90000000 | ((imm21 & 3) << 29) | ((imm21 >> 2) << 5) | (rd & 0x1F)


def _enc_b(pc: int, target: int, link: bool = False) -> int:
    diff = target - pc
    if (diff & 3) != 0 or not (-(1 << 27) <= diff < (1 << 27)):
        raise RuntimeError(f"Branch delta out of range: {diff:#x}")
    return (0x94000000 if link else 0x14000000) | ((diff >> 2) & 0x03FFFFFF)


def _find_extra1_trampoline(buf: bytes | bytearray) -> dict:
    segs = kc26.segments(bytes(buf))
    if "scratch" in segs:
        sc_vm, sc_vmsz, sc_foff, sc_fsz, _ = segs["scratch"]
        if sc_fsz < 0x80 or sc_vmsz < 0x80:
            raise RuntimeError(f"'scratch' segment too small for extra W^X mapping stub ({sc_fsz:#x} B)")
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
            "avail_bytes": sc_fsz - 0x24,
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
    avail = te_fsz - tail_off
    if tail_off < 8 or avail < 96:
        raise RuntimeError(
            f"Insufficient '__TEXT_EXEC' tail padding for W^X extra mapping stub (tail_off={tail_off:#x}, fsz={te_fsz:#x})"
        )
    bl_w, b_w = struct.unpack_from("<2I", buf, te_foff + tail_off - 4)
    if (bl_w & 0xFC000000) != 0x94000000 or (b_w & 0xFC000000) != 0x14000000:
        raise RuntimeError(
            f"Unexpected iOS 26 '__TEXT_EXEC' ext_vm stub tail at {te_vm + tail_off - 4:#x}: "
            f"bl={bl_w:#x} b={b_w:#x} (expected BL + B trampoline)"
        )
    if any(b != 0 for b in buf[te_foff + tail_off + 4 : te_foff + tail_off + 96]):
        raise RuntimeError("Expected zero padding after '__TEXT_EXEC' ext_vm stub tail")
    bl_va = te_vm + tail_off - 4
    tail_va = te_vm + tail_off
    return {
        "mode": "text_exec_tail",
        "tail_vm": tail_va,
        "tail_foff": te_foff + tail_off,
        "avail_bytes": avail,
        "prot_fn_va": bl_va + (_sign_extend(bl_w & 0x03FFFFFF, 26) << 2),
        "ret_va": tail_va + (_sign_extend(b_w & 0x03FFFFFF, 26) << 2),
    }


def _check_scratch_stub_compat(buf: bytes) -> None:
    _find_extra1_trampoline(buf)


def _patch_map_extra_wx_ios26(
    out: bytearray,
    extra1_vm: int,
    extra1_sz: int,
    extra2_vm: int,
    extra2_sz: int,
) -> dict:
    """Map `extra 1` as strictly non-executable RW (pxn=1, ap=0, force_page=1, flags=0)
    and `extra 2` as strictly non-writable RX (pxn=0, ap=2, force_page=0, flags=1)
    matching build_kernel_a10_ios26.py's W^X PTE permissions."""
    tr = _find_extra1_trampoline(out)
    for label, vm, sz in (("extra 1", extra1_vm, extra1_sz), ("extra 2", extra2_vm, extra2_sz)):
        if (vm & 0xFFF) != 0 or (sz & 0xFFF) != 0 or sz <= 0:
            raise RuntimeError(f"Invalid {label} range: vm={vm:#x} sz={sz:#x}")

    cur_va = tr["tail_vm"]
    prot_fn_va = tr["prot_fn_va"]
    ret_va = tr["ret_va"]
    insns: list[int] = []

    # (seg_vm, seg_sz, pxn, ap, force_page, flags)
    map_specs = (
        (extra1_vm, extra1_sz, 1, 0, 1, 0),  # RW, non-executable (headers, __DATA_CONST, __DATA, vtable pool)
        (extra2_vm, extra2_sz, 0, 2, 0, 1),  # RX, non-writable (__TEXT_EXEC — strict W^X)
    )
    for seg_vm, seg_sz, pxn, ap, force_page, flags in map_specs:
        insns.append(_enc_adrp(cur_va, seg_vm, 0))
        cur_va += 4
        for mi in _enc_mov_imm64(seg_sz, 1):
            insns.append(mi)
            cur_va += 4
        insns.append(0xD2800002)                      # mov x2, #0
        cur_va += 4
        insns.append(0x52800003 | (pxn << 5))         # mov w3, #pxn
        cur_va += 4
        insns.append(0x52800004 | (ap << 5))          # mov w4, #ap
        cur_va += 4
        insns.append(0x52800005 | (force_page << 5))  # mov w5, #force_page
        cur_va += 4
        insns.append(0x52800006 | (flags << 5))       # mov w6, #flags
        cur_va += 4
        insns.append(_enc_b(cur_va, prot_fn_va, link=True))
        cur_va += 4
    insns.append(_enc_b(cur_va, ret_va, link=False))
    cur_va += 4

    if len(insns) * 4 > tr["avail_bytes"]:
        raise RuntimeError(f"Insufficient stub padding for W^X extra map ({len(insns)*4} > {tr['avail_bytes']})")
    struct.pack_into(f"<{len(insns)}I", out, tr["tail_foff"], *insns)
    return {
        "mode": tr["mode"],
        "tail_vm": tr["tail_vm"],
        "prot_fn_va": prot_fn_va,
        "ret_va": ret_va,
        "stub_insns": len(insns),
        "wx_clean": True,
    }


def _accessor_sig(buf: bytes, kc_segs, va: int) -> tuple[str, ...] | None:
    fo = rqc18.bka.va2f(kc_segs, va)
    if fo is None or fo + 32 > len(buf):
        return None
    words = struct.unpack_from("<8I", buf, fo)
    out: list[str] = []
    for w in words:
        if (w & 0xFFC003FF) == 0xF9400008:  # ldr x8, [x0, #imm]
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
    va_map = rqc18.match_skywalk_vtables(buf17, segs17, by17, buf26, segs26, by26)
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


def _find_metaclass_instance_sizes(
    buf: bytes | bytearray,
    kc_segs,
    kext_segs,
    target_names: set[str],
) -> dict[str, tuple[int, int]]:
    """Locate OSMetaClass::OSMetaClass(this, name, super, size) call sites inside a kext
    and return {class_name: (mov_w2_va, instance_size)}."""
    ex = next((s for s in kext_segs if s[0] == "__TEXT_EXEC"), None)
    if ex is None:
        return {}
    ex_vm, ex_sz = ex[1], ex[2]
    ex_fo = rqc18.bka.va2f(kc_segs, ex_vm)
    if ex_fo is None:
        return {}

    # Map cstring VA -> class_name for requested names.
    name_vas: dict[int, str] = {}
    for sn, svm, ssz, _, _, _, _ in kext_segs:
        if sn not in ("__TEXT", "__DATA_CONST", "__DATA"):
            continue
        sfo = rqc18.bka.va2f(kc_segs, svm)
        if sfo is None:
            continue
        seg_bytes = bytes(buf[sfo : sfo + ssz])
        for cname in target_names:
            needle = cname.encode("ascii") + b"\x00"
            pos = 0
            while True:
                idx = seg_bytes.find(needle, pos)
                if idx < 0:
                    break
                if idx == 0 or seg_bytes[idx - 1] == 0:
                    name_vas[svm + idx] = cname
                pos = idx + 1

    if not name_vas:
        return {}

    words = struct.unpack_from(f"<{ex_sz // 4}I", buf, ex_fo)
    found: dict[str, tuple[int, int]] = {}
    for i, w in enumerate(words):
        # adrp x1, #page
        if (w & 0x9F00001F) != 0x90000001:
            continue
        pc = ex_vm + i * 4
        page = vt26._page(pc, w)
        if i + 1 >= len(words):
            continue
        w_add = words[i + 1]
        # add x1, x1, #imm12
        if (w_add & 0xFFC003FF) != 0x91000021:
            continue
        str_va = page + ((w_add >> 10) & 0xFFF)
        cname = name_vas.get(str_va)
        if not cname or cname in found:
            continue
        # Search nearby window [-6, +8] for `mov w3, #size` (OSMetaClass ctor arg3 = classSize)
        # OSMetaClass::OSMetaClass(x0=this, x1=name, x2=super, w3=size)
        lo = max(0, i - 6)
        hi = min(len(words), i + 10)
        for j in range(lo, hi):
            wj = words[j]
            # movz w3, #imm16  -> 0x52800003 | (imm16 << 5)
            if (wj & 0xFFE0001F) == 0x52800003:
                sz_val = (wj >> 5) & 0xFFFF
                if 0x40 <= sz_val <= 0x4000:
                    found[cname] = (ex_vm + j * 4, sz_val)
                    break
    return found


def _upgrade_qc_skywalk_abi(
    extra1_blob: bytearray,
    extra1_vm: int,
    vtable_pool_rel: int,
    vtable_pool_sz: int,
    extra2_blob: bytearray,
    extra2_vm: int,
    seg_placement: dict,
    buf17: bytes,
    segs17,
    by17: dict,
    buf26: bytes,
    segs26,
    by26: dict,
    kaslr_set: set[int],
    pt26: int,
) -> dict:
    """Apply iOS 26 IOKit vtable migration (213->214 slot 182), virtual-call LDR shift,
    and kalloc_type_view / OSMetaClass instanceSize bumps to relinked Qualcomm kexts."""
    sky_bid = "com.apple.iokit.IOSkywalkFamily"
    _, k17_sky = rqc18.parse_kext_macho(buf17, segs17, by17[sky_bid]["_PrelinkExecutableLoadAddr"])
    _, k26_sky = rqc18.parse_kext_macho(buf26, segs26, by26[sky_bid]["_PrelinkExecutableLoadAddr"])
    v17_sky = rqc18.extract_kext_vtables(buf17, segs17, k17_sky)
    v26_sky = rqc18.extract_kext_vtables(buf26, segs26, k26_sky)

    if "IOSkywalkNetworkInterface" not in v26_sky or "IOSkywalkPacketBufferPool" not in v26_sky:
        raise RuntimeError("tvOS 26 IOSkywalkFamily missing expected parent vtables")
    _, _, net26_slots = v26_sky["IOSkywalkNetworkInterface"]
    _, _, pool26_slots = v26_sky["IOSkywalkPacketBufferPool"]
    if len(net26_slots) != 214:
        raise RuntimeError(f"Expected tvOS 26 IOSkywalkNetworkInterface 214 slots, got {len(net26_slots)}")
    if len(pool26_slots) != 31:
        raise RuntimeError(f"Expected tvOS 26 IOSkywalkPacketBufferPool 31 slots, got {len(pool26_slots)}")

    # Compute parent object size deltas dynamically (fallback to verified +0x10 / +0x08).
    p17_sizes = _find_metaclass_instance_sizes(
        buf17, segs17, k17_sky, {"IOSkywalkNetworkInterface", "IOSkywalkPacketBufferPool"}
    )
    p26_sizes = _find_metaclass_instance_sizes(
        buf26, segs26, k26_sky, {"IOSkywalkNetworkInterface", "IOSkywalkPacketBufferPool"}
    )
    net_delta = 0x10
    if "IOSkywalkNetworkInterface" in p17_sizes and "IOSkywalkNetworkInterface" in p26_sizes:
        d = p26_sizes["IOSkywalkNetworkInterface"][1] - p17_sizes["IOSkywalkNetworkInterface"][1]
        if 0 < d <= 0x100:
            net_delta = d
    pool_delta = 0x08
    if "IOSkywalkPacketBufferPool" in p17_sizes and "IOSkywalkPacketBufferPool" in p26_sizes:
        d = p26_sizes["IOSkywalkPacketBufferPool"][1] - p17_sizes["IOSkywalkPacketBufferPool"][1]
        if 0 < d <= 0x100:
            pool_delta = d

    # Build a combined synthetic segment view over extra1 + extra2 so extract_kext_vtables works directly.
    qc_map_segs = [
        ("extra 1", extra1_vm, len(extra1_blob), 0, len(extra1_blob), 0, 0),
        ("extra 2", extra2_vm, len(extra2_blob), len(extra1_blob), len(extra2_blob), 0, 0),
    ]
    combined_qc = bytes(extra1_blob) + bytes(extra2_blob)

    bid_by_short = {
        "AppleBasebandPCI": "com.apple.driver.AppleBasebandPCI",
        "AppleBasebandPCIMAVPDP": "com.apple.driver.AppleBasebandPCIMAVPDP",
    }

    cursor_rel = vtable_pool_rel
    pool_end_rel = vtable_pool_rel + vtable_pool_sz
    moves: dict[int, int] = {}
    retired_vas: set[int] = set()
    added_vas: set[int] = set()
    migrated_tables: dict[str, dict] = {}
    net_subclasses: set[str] = set()
    pool_subclasses: set[str] = set()

    for short_k, _prov, parent_cls, before_n, after_n, children, insert_slots, drop_slots, refresh_slots in vt26.QC_EXTRA_RULES:
        bid = bid_by_short.get(short_k)
        if not bid or (bid, "__TEXT") not in seg_placement:
            continue
        k_la = seg_placement[(bid, "__TEXT")][5]
        _, ksegs = rqc18.parse_kext_macho(combined_qc, qc_map_segs, k_la)
        kvts = rqc18.extract_kext_vtables(combined_qc, qc_map_segs, ksegs)
        parent_slots = net26_slots if parent_cls == "IOSkywalkNetworkInterface" else pool26_slots
        if len(parent_slots) != after_n or (after_n - before_n) != (len(insert_slots) - len(drop_slots)):
            raise RuntimeError(f"QC rule parent layout mismatch for {parent_cls}")

        for cname, expected_cnt in children.items():
            if cname not in kvts:
                continue
            old_vptr, _mc, old_slots = kvts[cname]
            if len(old_slots) < before_n:
                raise RuntimeError(f"QC {cname} vtable shorter than parent ({len(old_slots)} < {before_n})")
            if parent_cls == "IOSkywalkNetworkInterface":
                net_subclasses.add(cname)
            else:
                pool_subclasses.add(cname)

            # Build upgraded slot list.
            slots = [x for idx, x in enumerate(old_slots) if idx not in drop_slots]
            for ins_idx in insert_slots:
                slots.insert(ins_idx, parent_slots[ins_idx])
            for ref_idx in refresh_slots:
                slots[ref_idx] = parent_slots[ref_idx]

            need_bytes = 8 * (len(slots) + 2)
            if cursor_rel + need_bytes > pool_end_rel:
                raise RuntimeError("QC vtable migration pool overflow")
            new_hdr_va = extra1_vm + cursor_rel
            new_vptr_va = new_hdr_va + 16
            struct.pack_into(f"<{len(slots) + 2}Q", extra1_blob, cursor_rel, 0, 0, *slots)

            # Zero old vtable (including 2-word header) and retire its KASLR slides.
            old_hdr_va = old_vptr - 16
            old_rel = old_hdr_va - extra1_vm
            old_byte_len = 8 * (len(old_slots) + 2)
            if not (0 <= old_rel and old_rel + old_byte_len <= len(extra1_blob)):
                raise RuntimeError(f"QC {cname} old vtable {old_hdr_va:#x} outside extra 1")
            extra1_blob[old_rel : old_rel + old_byte_len] = b"\x00" * old_byte_len
            for off_q in range(0, old_byte_len, 8):
                retired_vas.add(old_hdr_va + off_q)
            for idx_s in range(len(slots)):
                added_vas.add(new_vptr_va + idx_s * 8)

            moves[old_hdr_va] = new_hdr_va
            moves[old_vptr] = new_vptr_va
            migrated_tables[cname] = {
                "old_vptr": hex(old_vptr),
                "new_vptr": hex(new_vptr_va),
                "old_slots": len(old_slots),
                "new_slots": len(slots),
            }
            cursor_rel += need_bytes

    if not migrated_tables:
        raise RuntimeError("No Qualcomm Skywalk vtables discovered for iOS 26 ABI upgrade")

    # 1. Repoint all ADRP + ADD code references in extra 2 (__TEXT_EXEC) to migrated vtables.
    code_pairs = 0
    for bid in QCOM_DONOR_KEXTS:
        if (bid, "__TEXT_EXEC") not in seg_placement:
            continue
        _, ex_vmsz, _, ex_fsz, ex_rel, ex_vm = seg_placement[(bid, "__TEXT_EXEC")]
        words = struct.unpack_from(f"<{ex_fsz // 4}I", extra2_blob, ex_rel)
        for i, j, old_va in vt26._references(words, ex_vm, moves):
            dst_va = moves[old_va]
            pc_adrp = ex_vm + i * 4
            new_adrp = _enc_adrp(pc_adrp, dst_va & ~0xFFF, words[i] & 31)
            new_add = (words[j] & ~(0xFFF << 10)) | ((dst_va & 0xFFF) << 10)
            struct.pack_into("<I", extra2_blob, ex_rel + i * 4, new_adrp)
            struct.pack_into("<I", extra2_blob, ex_rel + j * 4, new_add)
            code_pairs += 1

    # 2. Repoint any __DATA_CONST / __DATA pointer references to old vtables.
    data_refs = 0
    for bid in QCOM_DONOR_KEXTS:
        for sn in ("__DATA_CONST", "__DATA"):
            if (bid, sn) not in seg_placement:
                continue
            _, _, _, sfsz, srel, svm = seg_placement[(bid, sn)]
            for off_q in range(0, sfsz - 7, 8):
                val = struct.unpack_from("<Q", extra1_blob, srel + off_q)[0]
                if val in moves:
                    va = svm + off_q
                    if va in retired_vas:
                        continue
                    struct.pack_into("<Q", extra1_blob, srel + off_q, moves[val])
                    added_vas.add(va)
                    data_refs += 1

    # 3. Shift virtual-call LDR offsets for IOSkywalkNetworkInterface slots >= 182 (+1 slot = +8 bytes)
    #    in AppleBasebandPCI & AppleBasebandPCIMAVPDP __TEXT_EXEC.
    vcall_shifted = 0
    ivar_sites_verified = False
    for short_k, bid in bid_by_short.items():
        if (bid, "__TEXT_EXEC") not in seg_placement:
            continue
        _, _, _, ex_fsz, ex_rel, ex_vm = seg_placement[(bid, "__TEXT_EXEC")]
        ex_bytes = bytes(extra2_blob[ex_rel : ex_rel + ex_fsz])
        # If AppleBasebandPCI text matches the verified Intel 18.7.13 SHA-256 profile, apply exact verified sites.
        if short_k in vt26._SITES and hashlib.sha256(ex_bytes).hexdigest() == vt26._SITES[short_k][0]:
            _, fields = vt26._SITES[short_k]
            for bit, width, delta, sites in fields:
                mask = (1 << width) - 1
                for r in sites:
                    w = struct.unpack_from("<I", extra2_blob, ex_rel + r)[0]
                    val = ((w >> bit) & mask) + delta
                    if not (0 <= val <= mask):
                        raise RuntimeError(f"QC {short_k} verified site overflow at +{r:#x}")
                    nw = (w & ~(mask << bit)) | (val << bit)
                    struct.pack_into("<I", extra2_blob, ex_rel + r, nw)
                    vcall_shifted += 1
            ivar_sites_verified = True
            continue

        # Dynamic virtual-call vtable slot shift for 17.7.11 QC kext text:
        # Match `ldr xV, [xObj]` followed within 4 insns by `ldr xFn, [xV, #(slot*8)]` (182 <= slot < 228)
        # followed within 4 insns by `blr/br xFn` (without redefining xV/xFn in between).
        words = list(struct.unpack_from(f"<{ex_fsz // 4}I", extra2_blob, ex_rel))
        n_w = len(words)
        for i in range(n_w - 2):
            w0 = words[i]
            # 64-bit unsigned-offset LDR xV, [xObj, #0]: 0xF9400000 | (rn << 5) | rt, imm12 == 0
            if (w0 & 0xFFFFFC00) != 0xF9400000:
                continue
            xv = w0 & 31
            for j in range(i + 1, min(n_w - 1, i + 5)):
                wj = words[j]
                # 64-bit unsigned-offset LDR xFn, [xV, #imm12*8]
                if (wj & 0xFFC003E0) == (0xF9400000 | (xv << 5)):
                    slot_idx = (wj >> 10) & 0xFFF
                    xfn = wj & 31
                    if 182 <= slot_idx < 228:
                        # Confirm xFn is used as indirect call target (blr xFn or br xFn) nearby
                        is_vcall = False
                        for k in range(j + 1, min(n_w, j + 5)):
                            wk = words[k]
                            if wk in (0xD63F0000 | (xfn << 5), 0xD61F0000 | (xfn << 5)):
                                is_vcall = True
                                break
                        if is_vcall:
                            new_wj = (wj & ~(0xFFF << 10)) | ((slot_idx + 1) << 10)
                            struct.pack_into("<I", extra2_blob, ex_rel + j * 4, new_wj)
                            words[j] = new_wj
                            vcall_shifted += 1
                    break
                # Stop tracking if xV is overwritten
                if (wj & 31) == xv and (wj >> 24) not in (0xB9, 0xF9, 0x39, 0x79):
                    break

    # 4. Upgrade OSMetaClass instanceSize & kalloc_type_view kt_size (flags=0x61) for Skywalk subclasses.
    metaclass_bumped = 0
    kalloc_bumped = 0
    for short_k, bid in bid_by_short.items():
        if (bid, "__TEXT") not in seg_placement:
            continue
        k_la = seg_placement[(bid, "__TEXT")][5]
        _, ksegs = rqc18.parse_kext_macho(combined_qc, qc_map_segs, k_la)
        mc_targets = net_subclasses | pool_subclasses
        mc_found = _find_metaclass_instance_sizes(combined_qc, qc_map_segs, ksegs, mc_targets)
        size_deltas: dict[int, int] = {}
        for cname, (mov_va, old_sz) in mc_found.items():
            delta = net_delta if cname in net_subclasses else pool_delta
            new_sz = old_sz + delta
            # Patch `movz w3, #old_sz` -> `movz w3, #new_sz` in extra2_blob (__TEXT_EXEC)
            if extra2_vm <= mov_va < extra2_vm + len(extra2_blob):
                old_w = struct.unpack_from("<I", extra2_blob, mov_va - extra2_vm)[0]
                if (old_w & 0xFFE0001F) == 0x52800003 and ((old_w >> 5) & 0xFFFF) == old_sz:
                    new_w = (old_w & ~(0xFFFF << 5)) | (new_sz << 5)
                    struct.pack_into("<I", extra2_blob, mov_va - extra2_vm, new_w)
                    metaclass_bumped += 1
            size_deltas[old_sz] = new_sz

        # Scan kext's __DATA_CONST / __DATA for kalloc_type_view entries matching (old_sz << 32) | 0x61
        # in __kalloc_type / __data sections.
        if size_deltas:
            for sn in ("__DATA_CONST", "__DATA"):
                if (bid, sn) not in seg_placement:
                    continue
                _, _, _, sfsz, srel, _ = seg_placement[(bid, sn)]
                for off_q in range(0, sfsz - 7, 8):
                    q = struct.unpack_from("<Q", extra1_blob, srel + off_q)[0]
                    if (q & 0xFFFFFFFF) != 0x61:
                        continue
                    old_sz = q >> 32
                    if old_sz in size_deltas:
                        new_q = (size_deltas[old_sz] << 32) | 0x61
                        struct.pack_into("<Q", extra1_blob, srel + off_q, new_q)
                        kalloc_bumped += 1

    # Update KASLR slide set (retire old vtable slot slides, add new vtable slot & data-ref slides).
    for va in retired_vas:
        kaslr_set.discard(va - pt26)
    for va in added_vas:
        kaslr_set.add(va - pt26)

    return {
        "migrated_tables": migrated_tables,
        "code_pairs": code_pairs,
        "data_refs": data_refs,
        "vcall_shifted": vcall_shifted,
        "metaclass_bumped": metaclass_bumped,
        "kalloc_bumped": kalloc_bumped,
        "net_delta": net_delta,
        "pool_delta": pool_delta,
        "ivar_sites_verified": ivar_sites_verified,
    }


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
        bool(meta.get("wx_clean"))
        and bool(meta.get("vtable_upgrade"))
        and meta.get("intel_kc_sha256") == _sha256_file(kc26_intel_path)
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

    buf26 = _load_kc_raw(kc26_p)
    buf17 = _load_kc_raw(kc17_p)
    _check_scratch_stub_compat(buf26)

    segs26, v2s26, s2v26, by26, _, xml26 = rqc18.bka.parse_kc(buf26)
    segs17, v2s17, s2v17, by17, _, xml17 = rqc18.bka.parse_kc(buf17)
    r17 = rqc18.kext_ranges(buf17, segs17, by17)
    r26 = rqc18.kext_ranges(buf26, segs26, by26)

    pt17 = rqc18.prelink_text_base(segs17)
    pt26 = rqc18.prelink_text_base(segs26)
    koffs17 = rqc18.parse_kaslr_offsets(xml17)
    koffs26 = rqc18.parse_kaslr_offsets(xml26)

    donor_info: dict = {}
    donor_self_ranges: list[tuple[int, int, str, str]] = []
    for bid in QCOM_DONOR_KEXTS:
        la = by17[bid]["_PrelinkExecutableLoadAddr"]
        _, ksegs = rqc18.parse_kext_macho(buf17, segs17, la)
        donor_info[bid] = (la, ksegs)
        for sn, vm, vmsz, foff, fsz, _, _ in ksegs:
            if sn != "__LINKEDIT" and vm and vmsz:
                donor_self_ranges.append((vm, vm + vmsz, bid, sn))

    def is_donor_self(va: int):
        for a, b, bid, sn in donor_self_ranges:
            if a <= va < b:
                return bid, sn
        return None

    dyn_map: dict[int, int] = {}
    dyn_map.update(_match_skywalk_vtables_ios26(buf17, segs17, by17, buf26, segs26, by26))

    _, k17_n71 = rqc18.parse_kext_macho(buf17, segs17, by17["com.apple.driver.AppleBasebandN71"]["_PrelinkExecutableLoadAddr"])
    _, k26_d101 = rqc18.parse_kext_macho(buf26, segs26, by26["com.apple.driver.AppleBasebandD101"]["_PrelinkExecutableLoadAddr"])
    for k, v in rqc18.match_got_pair(buf17, segs17, v2s17, r17, k17_n71, buf26, segs26, v2s26, r26, k26_d101).items():
        dyn_map.setdefault(k, v)

    _, k17_pci = rqc18.parse_kext_macho(buf17, segs17, by17["com.apple.driver.AppleBasebandPCI"]["_PrelinkExecutableLoadAddr"])
    _, k26_pci = rqc18.parse_kext_macho(buf26, segs26, by26["com.apple.driver.AppleBasebandPCI"]["_PrelinkExecutableLoadAddr"])
    for k, v in rqc18.match_got_pair(buf17, segs17, v2s17, r17, k17_pci, buf26, segs26, v2s26, r26, k26_pci).items():
        dyn_map.setdefault(k, v)

    donor_koffs: list[tuple[int, str, str]] = []
    for o in koffs17:
        va = pt17 + o
        own = is_donor_self(va)
        if own is not None:
            donor_koffs.append((va, own[0], own[1]))

    still_missing_skywalk: set[int] = set()
    for loc_va, _, _ in donor_koffs:
        fo = rqc18.bka.va2f(segs17, loc_va)
        val = struct.unpack_from("<Q", buf17, fo)[0]
        if is_donor_self(val) is not None:
            continue
        sym = v2s17.get(val)
        if sym and sym in s2v26:
            continue
        if val in dyn_map:
            continue
        ow, sn = rqc18.find_owner(r17, val)
        if ow == "com.apple.iokit.IOSkywalkFamily" and sn == "__TEXT_EXEC":
            still_missing_skywalk.add(val)

    for k, v in rqc18.match_skywalk_exec_by_sig(
        buf17, segs17, v2s17, by17, buf26, segs26, v2s26, by26, still_missing_skywalk
    ).items():
        dyn_map.setdefault(k, v)

    pi_seg = next(s for s in segs26 if s[0] == "__PRELINK_INFO")
    pi_vm, pi_vmsz, pi_foff, pi_fsz, pi_lc_off = pi_seg[1], pi_seg[2], pi_seg[3], pi_seg[4], pi_seg[5]

    # Strict W^X placement:
    #   extra 1 (RW, non-exec): __TEXT headers, __DATA_CONST, __DATA, migrated QC vtable pool
    #   extra 2 (RX, non-write): __TEXT_EXEC for all 4 QC kexts
    extra1_vm = pi_vm
    extra1_foff = pi_foff
    cur1 = 0
    seg_placement: dict[tuple[str, str], tuple[int, int, int, int, int, int]] = {}
    kext_new_base: dict[str, int] = {}

    for bid in QCOM_DONOR_KEXTS:
        _, ksegs = donor_info[bid]
        for sn, vm, vmsz, foff, fsz, _, _ in ksegs:
            if sn in ("__LINKEDIT", "__TEXT_EXEC"):
                continue
            want_page_off = vm & 0xFFF
            cur1 = _align_up(cur1, 16)
            rem = (extra1_vm + cur1) & 0xFFF
            cur1 += (want_page_off - rem) if rem <= want_page_off else (0x1000 - rem + want_page_off)
            new_vm = extra1_vm + cur1
            if (new_vm - vm) & 0xFFF:
                raise RuntimeError(f"Page alignment drift on {bid}.{sn}")
            seg_placement[(bid, sn)] = (vm, vmsz, foff, fsz, cur1, new_vm)
            if sn == "__TEXT":
                kext_new_base[bid] = new_vm
            cur1 += max(vmsz, fsz)

    vtable_pool_rel = _align_up(cur1, PAGE_SIZE)
    vtable_pool_sz = PAGE_SIZE  # 16 KiB holds up to ~2000 vtable slots (>4x needed for 4 QC Skywalk classes)
    extra1_sz = _align_up(vtable_pool_rel + vtable_pool_sz, PAGE_SIZE)

    extra2_vm = extra1_vm + extra1_sz
    extra2_foff = extra1_foff + extra1_sz
    cur2 = 0
    for bid in QCOM_DONOR_KEXTS:
        _, ksegs = donor_info[bid]
        for sn, vm, vmsz, foff, fsz, _, _ in ksegs:
            if sn != "__TEXT_EXEC":
                continue
            want_page_off = vm & 0xFFF
            cur2 = _align_up(cur2, 16)
            rem = (extra2_vm + cur2) & 0xFFF
            cur2 += (want_page_off - rem) if rem <= want_page_off else (0x1000 - rem + want_page_off)
            new_vm = extra2_vm + cur2
            if (new_vm - vm) & 0xFFF:
                raise RuntimeError(f"Page alignment drift on {bid}.{sn}")
            seg_placement[(bid, sn)] = (vm, vmsz, foff, fsz, cur2, new_vm)
            cur2 += max(vmsz, fsz)
    extra2_sz = _align_up(cur2, PAGE_SIZE)

    extra1_blob = bytearray(extra1_sz)
    extra2_blob = bytearray(extra2_sz)

    def map_donor_internal(va: int) -> int | None:
        for (_bid, _sn), (old_vm, vmsz, _, _, _, new_vm) in seg_placement.items():
            if old_vm <= va < old_vm + vmsz:
                return new_vm + (va - old_vm)
        return None

    # Copy kext segments into their W^X pools and rewrite nested Mach-O headers (header-relative fileoff) & ADRP.
    nested_segs_fixed = 0
    nested_sects_fixed = 0
    for bid in QCOM_DONOR_KEXTS:
        _, ksegs = donor_info[bid]
        new_la = kext_new_base[bid]
        for sn, vm, vmsz, foff, fsz, _, _ in ksegs:
            if sn == "__LINKEDIT":
                continue
            _, _, _, _, rel_off, _ = seg_placement[(bid, sn)]
            src_fo = rqc18.bka.va2f(segs17, vm)
            target_blob = extra2_blob if sn == "__TEXT_EXEC" else extra1_blob
            target_blob[rel_off : rel_off + fsz] = buf17[src_fo : src_fo + fsz]

        _, _, _, _, hdr_rel, _ = seg_placement[(bid, "__TEXT")]
        ncmds = struct.unpack_from("<I", extra1_blob, hdr_rel + 16)[0]
        p = hdr_rel + 32
        for _ in range(ncmds):
            cmd, csz = struct.unpack_from("<2I", extra1_blob, p)
            if cmd == 0x19:
                sn = bytes(extra1_blob[p + 8 : p + 24]).split(b"\x00", 1)[0].decode("latin1")
                if sn == "__LINKEDIT":
                    struct.pack_into("<4Q", extra1_blob, p + 24, 0, 0, 0, 0)
                elif (bid, sn) in seg_placement:
                    old_vm, vmsz, _, fsz, _rel_off, new_vm = seg_placement[(bid, sn)]
                    delta = new_vm - old_vm
                    rel_foff = new_vm - new_la
                    struct.pack_into("<4Q", extra1_blob, p + 24, new_vm, vmsz, rel_foff, fsz)
                    nested_segs_fixed += 1
                    nsects = struct.unpack_from("<I", extra1_blob, p + 64)[0]
                    sp = p + 72
                    for _ in range(nsects):
                        sva, ssz, sfo = struct.unpack_from("<QQI", extra1_blob, sp + 32)
                        nsva = sva + delta
                        nsfo = (nsva - new_la) if sfo else 0
                        struct.pack_into("<QQI", extra1_blob, sp + 32, nsva, ssz, nsfo)
                        if sfo:
                            nested_sects_fixed += 1
                        sp += 80
            p += csz

        ex_old_vm, _, _, ex_fsz, ex_rel, ex_new_vm = seg_placement[(bid, "__TEXT_EXEC")]
        for off in range(0, ex_fsz, 4):
            w = struct.unpack_from("<I", extra2_blob, ex_rel + off)[0]
            if (w & 0x9F000000) == 0x90000000:
                rd = w & 31
                old_pc = ex_old_vm + off
                old_page = vt26._page(old_pc, w)
                new_page = None
                for (b2, _s2), (ov2, vs2, _, _, _, nv2) in seg_placement.items():
                    if b2 != bid:
                        continue
                    if (ov2 & ~0xFFF) <= old_page < _align_up(ov2 + vs2, 0x1000):
                        new_page = old_page + (nv2 - ov2)
                        break
                if new_page is not None:
                    new_pc = ex_new_vm + off
                    struct.pack_into("<I", extra2_blob, ex_rel + off, _enc_adrp(new_pc, new_page, rd))

    # Relocate all donor KASLR pointer sites.
    unresolved = []
    kaslr_set: set[int] = set(koffs26)
    new_kaslr_added = 0
    resolved_counts = {"internal": 0, "symtab": 0, "dynamic": 0}
    for loc_va, bid, sn in donor_koffs:
        old_vm, _, _, _, rel_off, new_vm = seg_placement[(bid, sn)]
        new_loc_va = new_vm + (loc_va - old_vm)
        blob_off = rel_off + (loc_va - old_vm)
        target_blob = extra2_blob if sn == "__TEXT_EXEC" else extra1_blob
        val = struct.unpack_from("<Q", target_blob, blob_off)[0]
        mapped = map_donor_internal(val)
        if mapped is not None:
            resolved_counts["internal"] += 1
        else:
            sym = v2s17.get(val)
            if sym and sym in s2v26:
                mapped = s2v26[sym]
                resolved_counts["symtab"] += 1
            elif val in dyn_map:
                mapped = dyn_map[val]
                resolved_counts["dynamic"] += 1
            else:
                ow, osn = rqc18.find_owner(r17, val)
                unresolved.append((bid, sn, loc_va, val, sym, ow, osn))
                continue
        struct.pack_into("<Q", target_blob, blob_off, mapped)
        koff = new_loc_va - pt26
        if koff not in kaslr_set:
            kaslr_set.add(koff)
            new_kaslr_added += 1

    if unresolved:
        sample = "\n".join(
            f"  {b}.{s} @{lv:#x} -> {v:#x} ({sym} in {ow}.{osn})"
            for b, s, lv, v, sym, ow, osn in unresolved[:15]
        )
        raise RuntimeError(f"Unresolved Qualcomm baseband pointers ({len(unresolved)}):\n{sample}")

    # Fix embedded kmod_info.address (+0x9c) for all 4 QC kexts inside extra 1.
    kmod_fixed = 0
    for bid in QCOM_DONOR_KEXTS:
        old_kmod = by17[bid].get("_PrelinkKmodInfo", 0)
        if old_kmod:
            new_kmod = map_donor_internal(old_kmod)
            if new_kmod is None:
                raise RuntimeError(f"Failed rebasing _PrelinkKmodInfo for {bid}")
            kmod_rel = new_kmod - extra1_vm
            if kmod_rel < 0 or kmod_rel + 0xA4 > len(extra1_blob):
                raise RuntimeError(f"kmod_info out of bounds in extra 1 for {bid}")
            struct.pack_into("<Q", extra1_blob, kmod_rel + 0x9C, kext_new_base[bid])
            kmod_fixed += 1

    # Apply iOS 26 Skywalk vtable migration, vcall shift, OSMetaClass & kalloc_type_view upgrades!
    vt_stats = _upgrade_qc_skywalk_abi(
        extra1_blob=extra1_blob,
        extra1_vm=extra1_vm,
        vtable_pool_rel=vtable_pool_rel,
        vtable_pool_sz=vtable_pool_sz,
        extra2_blob=extra2_blob,
        extra2_vm=extra2_vm,
        seg_placement=seg_placement,
        buf17=buf17,
        segs17=segs17,
        by17=by17,
        buf26=buf26,
        segs26=segs26,
        by26=by26,
        kaslr_set=kaslr_set,
        pt26=pt26,
    )

    # Update __PRELINK_INFO XML: remove Intel baseband kexts, insert cleaned QC dicts, rewrite KASLR slides.
    xml_bytes = xml26.encode("utf-8")
    for bid in INTEL_REMOVE_KEXTS:
        xml_bytes = rqc18.remove_kext_xml_preserving_ids(xml_bytes, bid)

    inserted_dicts: list[bytes] = []
    for bid in QCOM_DONOR_KEXTS:
        d_bytes = rqc18.resolve_xml_ids_in_dict(xml17, bid)
        d_bytes = _strip_dict_key(d_bytes, "_PrelinkExecutableSourceAddr")
        new_la = kext_new_base[bid]
        old_kmod = by17[bid].get("_PrelinkKmodInfo", 0)
        d_bytes = rqc18.update_dict_integer(d_bytes, "_PrelinkExecutableLoadAddr", new_la)
        if old_kmod:
            new_kmod = map_donor_internal(old_kmod)
            if new_kmod is None:
                raise RuntimeError(f"Failed rebasing _PrelinkKmodInfo for {bid}")
            d_bytes = rqc18.update_dict_integer(d_bytes, "_PrelinkKmodInfo", new_kmod)
        inserted_dicts.append(d_bytes)

    pid_key = xml_bytes.find(b"<key>_PrelinkInfoDictionary</key>")
    if pid_key < 0:
        raise RuntimeError("Missing _PrelinkInfoDictionary key")
    arr_start = xml_bytes.find(b"<array>", pid_key)
    if arr_start < 0:
        raise RuntimeError("Missing <array> for _PrelinkInfoDictionary")
    arr_end = rqc18.xml_elem_end(xml_bytes, arr_start) - len(b"</array>")
    xml_bytes = xml_bytes[:arr_end] + b"".join(inserted_dicts) + xml_bytes[arr_end:]

    merged_offs = sorted(kaslr_set)
    kaslr_bin = struct.pack("<I", len(merged_offs)) + struct.pack(f"<{len(merged_offs)}I", *merged_offs)
    kaslr_b64 = base64.b64encode(kaslr_bin)
    k_pat = re.compile(rb"(<key>_PrelinkLinkKASLROffsets</key>\s*<data>)([^<]+)(</data>)")
    xml_bytes, n_k = k_pat.subn(lambda m: m.group(1) + kaslr_b64 + m.group(3), xml_bytes, count=1)
    if n_k != 1:
        raise RuntimeError("Failed updating _PrelinkLinkKASLROffsets")

    kc26.strict(xml_bytes)

    new_pi_vm = extra2_vm + extra2_sz
    new_pi_foff = extra2_foff + extra2_sz
    new_pi_sz = _align_up(len(xml_bytes) + 1, PAGE_SIZE)
    pi_blob = bytearray(new_pi_sz)
    pi_blob[: len(xml_bytes)] = xml_bytes

    out = bytearray(buf26[:pi_foff])
    out.extend(extra1_blob)
    out.extend(extra2_blob)
    out.extend(pi_blob)
    wx_stub = _patch_map_extra_wx_ios26(out, extra1_vm, extra1_sz, extra2_vm, extra2_sz)

    _, _, _, _, ncmds, sizeofcmds, _, _ = struct.unpack_from("<8I", out, 0)
    lc_end = 32 + sizeofcmds
    struct.pack_into("<4Q", out, pi_lc_off + 24, new_pi_vm, new_pi_sz, new_pi_foff, new_pi_sz)
    nsects_pi = struct.unpack_from("<I", out, pi_lc_off + 64)[0]
    if nsects_pi >= 1:
        sp = pi_lc_off + 72
        struct.pack_into("<QQI", out, sp + 32, new_pi_vm, new_pi_sz, new_pi_foff)

    lc_extra1 = struct.pack(
        "<II16sQQQQIIII",
        0x19, 72, b"extra 1".ljust(16, b"\x00"),
        extra1_vm, extra1_sz, extra1_foff, extra1_sz,
        3, 3, 0, 0,  # RW, non-executable
    )
    lc_extra2 = struct.pack(
        "<II16sQQQQIIII",
        0x19, 72, b"extra 2".ljust(16, b"\x00"),
        extra2_vm, extra2_sz, extra2_foff, extra2_sz,
        5, 5, 0, 0,  # RX, non-writable (strict W^X)
    )
    if not all(b == 0 for b in out[lc_end : lc_end + 144]):
        raise RuntimeError("No Mach-O header padding space for W^X extra 1 + extra 2 LC_SEGMENT_64")
    out[lc_end : lc_end + 72] = lc_extra1
    out[lc_end + 72 : lc_end + 144] = lc_extra2
    struct.pack_into("<2I", out, 16, ncmds + 2, sizeofcmds + 144)

    qc_raw = bytes(out)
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
        "wx_clean": True,
        "extra1_vm": hex(extra1_vm),
        "extra1_sz": hex(extra1_sz),
        "extra2_vm": hex(extra2_vm),
        "extra2_sz": hex(extra2_sz),
        "total_size": hex(len(qc_raw)),
        "kmod_fixed": kmod_fixed,
        "nested_segs_fixed": nested_segs_fixed,
        "nested_sects_fixed": nested_sects_fixed,
        "vtable_upgrade": vt_stats,
        "wx_stub": wx_stub,
        "intel_kc_sha256": _sha256_file(kc26_p),
        "donor_kc_sha256": _sha256_file(kc17_p),
        "relinker_sha256": _relinker_fingerprint(),
        "out_raw_sha256": _sha256_file(out_raw_p),
        "out_im4p_sha256": _sha256_file(out_im4p_p) if out_im4p_p is not None else "",
    }
    _atomic_write(st_p, (json.dumps(manifest, indent=2) + "\n").encode("utf-8"))
    return {
        "extra1_vm": extra1_vm,
        "extra1_sz": extra1_sz,
        "extra2_vm": extra2_vm,
        "extra2_sz": extra2_sz,
        "total_size": len(qc_raw),
        "kaslr_added": new_kaslr_added,
        "resolved": resolved_counts,
        "kmod_fixed": kmod_fixed,
        "nested_segs_fixed": nested_segs_fixed,
        "nested_sects_fixed": nested_sects_fixed,
        "vtable_upgrade": vt_stats,
        "stamp": str(st_p),
    }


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
    vt = res["vtable_upgrade"]
    print(
        f"[+] Built Qualcomm A10 iOS 26.7.5 W^X kernelcache: "
        f"extra1(RW)={res['extra1_vm']:#x}+{res['extra1_sz']:#x}, "
        f"extra2(RX)={res['extra2_vm']:#x}+{res['extra2_sz']:#x}, "
        f"vtables={len(vt['migrated_tables'])}, vcalls={vt['vcall_shifted']}, "
        f"kalloc={vt['kalloc_bumped']}, mc={vt['metaclass_bumped']}, "
        f"kaslr+={res['kaslr_added']}, size={res['total_size']:#x}, stamp={res['stamp']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

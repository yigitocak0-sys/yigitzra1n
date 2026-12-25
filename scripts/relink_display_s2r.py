#!/usr/bin/env python3
from __future__ import annotations
import argparse
import base64
import collections
import json
import re
import struct
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import relink_cs42l71 as rl
import relink_baseband_mav13 as bb

NAMES = ("__TEXT", "__TEXT_EXEC", "__DATA", "__DATA_CONST")


def signed(val: int, bits: int) -> int:
    return val - (1 << bits) if (val & (1 << (bits - 1))) else val


def adrp_page(w: int, pc: int) -> int:
    imm = (((w >> 5) & 0x7FFFF) << 2) | ((w >> 29) & 3)
    return (pc & ~0xFFF) + (signed(imm, 21) << 12)


def encode_adrp(pc: int, target_page: int, rd: int) -> int:
    diff_pages = ((target_page & ~0xFFF) - (pc & ~0xFFF)) >> 12
    assert -(1 << 20) <= diff_pages < (1 << 20), f"ADRP out of range: 0x{pc:x} -> 0x{target_page:x}"
    imm21 = diff_pages & 0x1FFFFF
    return 0x90000000 | ((imm21 & 3) << 29) | ((imm21 >> 2) << 5) | (rd & 31)


def encode_b(pc: int, target: int) -> int:
    delta = (target - pc) >> 2
    assert -(1 << 25) <= delta < (1 << 25), f"B out of range: 0x{pc:x} -> 0x{target:x}"
    return 0x14000000 | (delta & 0x3FFFFFF)


def ensure_osbundle_required_root(xml_frag: bytes) -> bytes:
    if b"<key>OSBundleRequired</key>" in xml_frag:
        return xml_frag
    close_idx = xml_frag.rfind(b"</dict>")
    assert close_idx > 0
    return xml_frag[:close_idx] + b"<key>OSBundleRequired</key><string>Root</string>" + xml_frag[close_idx:]


def verify_bindings(b15: bytes, m15: dict, syms15: dict, v2s15: dict, b16: bytes, m16: dict, syms16: dict, prof: dict) -> dict[int, int]:
    priv = {int(a, 16): int(b, 16) for a, b in prof["bindings"].items()}

    # Verify AppleARMFunction / helper code target prologues
    for src_s in prof.get("verified_code_targets", []):
        src = int(src_s, 16)
        dst = priv[src]
        f15 = rl.va_to_off(m15["segs"], src)
        f16 = rl.va_to_off(m16["segs"], dst)
        assert f15 is not None and f16 is not None, f"Unmapped code target 0x{src:x} -> 0x{dst:x}"
        w15 = struct.unpack_from("<I", b15, f15)[0]
        w16 = struct.unpack_from("<I", b16, f16)[0]
        if (w15 & 0xFC000000) == 0x14000000 and (w16 & 0xFC000000) == 0x14000000:
            # Tail-call thunk pair (B imm26) — verify opcode class and following prologue
            w15_2 = struct.unpack_from("<I", b15, f15 + 4)[0]
            w16_2 = struct.unpack_from("<I", b16, f16 + 4)[0]
            assert (w15_2 & 0xFC000000) == (w16_2 & 0xFC000000) == 0x14000000, f"Branch thunk mismatch at 0x{src:x}"
        else:
            assert w15 == w16, f"Code prologue mismatch at 0x{src:x} -> 0x{dst:x}"

    # Verify superclass vtables (AppleARMIICDevice, AppleARMMIPIDSIDevice) slot-by-slot
    for vt in prof.get("verified_vtables", []):
        vt15 = int(vt["vtable15"], 16)
        vt16 = int(vt["vtable16"], 16)
        expected = vt["expected_slots"]
        f15 = rl.va_to_off(m15["segs"], vt15)
        f16 = rl.va_to_off(m16["segs"], vt16)
        assert b15[f15 : f15 + 16] == b16[f16 : f16 + 16] == bytes(16), f"Vtable header mismatch: {vt['name']}"
        for idx in range(2, expected):
            x = struct.unpack_from("<Q", b15, f15 + idx * 8)[0]
            y = struct.unpack_from("<Q", b16, f16 + idx * 8)[0]
            assert x != 0 and y != 0, f"Short vtable {vt['name']} at slot {idx}"
            if idx >= 170:
                fx = rl.va_to_off(m15["segs"], x)
                fy = rl.va_to_off(m16["segs"], y)
                assert fx is not None and fy is not None
                if idx != 172 or vt["name"] != "AppleARMIICDevice":
                    assert b15[fx : fx + 12] == b16[fy : fy + 12], f"Provider vtable mismatch {vt['name']} slot {idx}"
        assert struct.unpack_from("<Q", b15, f15 + expected * 8)[0] == 0
        assert struct.unpack_from("<Q", b16, f16 + expected * 8)[0] == 0

    # Verify IOService vtable layout matches between 15.8.8 and 16.7.16
    ztv15 = rl.va_to_off(m15["segs"], syms15["__ZTV9IOService"])
    ztv16 = rl.va_to_off(m16["segs"], syms16["__ZTV9IOService"])
    for i in range(171):
        a = struct.unpack_from("<Q", b15, ztv15 + i * 8)[0]
        b = struct.unpack_from("<Q", b16, ztv16 + i * 8)[0]
        if i == 2:
            f_a = rl.va_to_off(m15["segs"], a)
            f_b = rl.va_to_off(m16["segs"], b)
            assert b15[f_a : f_a + 12] == b16[f_b : f_b + 12] == bytes.fromhex("08008092080000f9c0035fd6"), "IOService dtor differs"
        else:
            assert a == b == 0 or b in {syms16[n] for n in v2s15.get(a, []) if n in syms16}, f"IOService vtable differs at slot {i}"

    return priv


def verify_output(buf: bytes, expected_len: int, pairs: list[tuple[str, str, int]]) -> None:
    assert len(buf) == expected_len, f"File size changed: {len(buf)} != {expected_len}"
    m = rl.parse_macho(buf)
    pl, raw_pl, _, _ = rl.load_prelink_info(buf, m["segs"])

    defined_ids = set(re.findall(rb'\bID="([^"]+)"', raw_pl))
    used_idrefs = set(re.findall(rb'\bIDREF="([^"]+)"', raw_pl))
    dangling = used_idrefs - defined_ids
    assert not dangling, f"Dangling XML IDREFs: {dangling}"

    by_bid = {it.get("CFBundleIdentifier"): it for it in pl["_PrelinkInfoDictionary"]}
    expected_heads = {}
    for donor_bid, slot_bid, head_va in pairs:
        assert donor_bid in by_bid, f"Missing {donor_bid} in output __PRELINK_INFO"
        assert slot_bid not in by_bid, f"{slot_bid} still in output __PRELINK_INFO"
        assert by_bid[donor_bid]["_PrelinkExecutableLoadAddr"] == head_va
        expected_heads[head_va] = donor_bid

    s_pt = [s for s in m["segs"] if s["segname"] == "__PRELINK_TEXT"][0]
    sec_pt = s_pt["sects"][0]
    cur = sec_pt["addr"]
    end = cur + sec_pt["size"]
    seen = set()
    while cur < end:
        fo = rl.va_to_off(m["segs"], cur)
        magic, _, _, ftype, ncmds, sizeofcmds = struct.unpack_from("<6I", buf, fo)
        if magic == 0:
            assert all(b == 0 for b in buf[fo : fo + (end - cur)]), f"Nonzero tail after header chain at 0x{cur:x}"
            break
        assert magic == 0xFEEDFACF and ftype == 11, f"Bad kext header at 0x{cur:x}"
        if cur in expected_heads:
            seen.add(cur)
        co = fo + 32
        t_sz = 0
        split = False
        for cmd_idx in range(ncmds):
            c, cs = struct.unpack_from("<2I", buf, co)
            if c == 0x1E:
                split = True
            elif c == 0x19:
                sn = buf[co + 8 : co + 24].split(b"\x00", 1)[0].decode("latin1")
                va, _, _, fsz = struct.unpack_from("<4Q", buf, co + 24)
                if cmd_idx == 0 and sn == "__LINKEDIT" and va == 0 and fsz == 0:
                    break
                if sn == "__TEXT":
                    t_sz = fsz
            co += cs
        assert not t_sz or split, f"Missing LC_SEGMENT_SPLIT_INFO at 0x{cur:x}"
        step = ((t_sz if t_sz else sizeofcmds) + 63) & ~63
        cur += step
    assert seen == set(expected_heads.keys()), f"Header walk missed donors: {set(expected_heads.keys()) - seen}"

    raw_k = base64.b64decode(pl["_PrelinkLinkKASLROffsets"])
    kcnt = struct.unpack_from("<I", raw_k, 0)[0]
    koffs = struct.unpack_from(f"<{kcnt}I", raw_k, 4)
    for o in koffs:
        va = s_pt["vmaddr"] + o
        fo = rl.va_to_off(m["segs"], va)
        assert fo is not None, f"Unmapped KASLR slot 0x{va:x}"
        ptr = struct.unpack_from("<Q", buf, fo)[0]
        assert any(s["vmaddr"] <= ptr < s["vmaddr"] + s["vmsize"] for s in m["segs"]) or ptr == 0, (
            f"Invalid target 0x{ptr:x} at KASLR slot 0x{va:x}"
        )


def relink_one(
    b15: bytes, m15: dict, pl15: dict, raw_pl15: bytes, v2s15: dict,
    out: bytearray, m16: dict, pl16: dict, syms16: dict,
    priv: dict[int, int], donor_bid: str, slot_bid: str,
    pt15: int, pt16: int, koffs15: tuple[int, ...],
    cur_xml: bytes, cur_koffs: list[int],
) -> tuple[bytes, list[int], int, str]:
    assert not any(it.get("CFBundleIdentifier") == donor_bid for it in pl16["_PrelinkInfoDictionary"]), (
        f"Destination already contains {donor_bid}"
    )
    for it in pl16["_PrelinkInfoDictionary"]:
        assert slot_bid not in (it.get("OSBundleLibraries") or {}), f"Kext {it.get('CFBundleIdentifier')} depends on {slot_bid}"

    dk = bb.get_kext_info(b15, m15, pl15, donor_bid)
    sk = bb.get_kext_info(bytes(out), m16, pl16, slot_bid)

    d_segs = dk["segs"]
    s_segs = sk["segs"]
    for n in NAMES:
        assert d_segs[n]["filesize"] <= s_segs[n]["filesize"] and d_segs[n]["vmsize"] <= s_segs[n]["vmsize"], (
            f"Donor {donor_bid} {n} does not fit slot {slot_bid}: {d_segs[n]['vmsize']} > {s_segs[n]['vmsize']}"
        )

    def inside_slot(va: int) -> bool:
        return any(s_segs[n]["va"] <= va < s_segs[n]["va"] + s_segs[n]["vmsize"] for n in NAMES)

    def local(va: int):
        for n in NAMES:
            seg = d_segs[n]
            if seg["va"] <= va < seg["va"] + seg["vmsize"]:
                return s_segs[n]["va"] + (va - seg["va"])
        return None

    def page_owner(page: int) -> str:
        hits = [
            n
            for n in NAMES
            if (d_segs[n]["va"] & ~0xFFF) <= page < ((d_segs[n]["va"] + d_segs[n]["vmsize"] + 0xFFF) & ~0xFFF)
        ]
        assert len(hits) == 1, f"Ambiguous donor ADRP page 0x{page:x}: {hits}"
        return hits[0]

    def write_va(va: int, data: bytes) -> None:
        assert any(
            s_segs[n]["va"] <= va and va + len(data) <= s_segs[n]["va"] + s_segs[n]["filesize"]
            for n in NAMES
        ), f"Write outside slot at 0x{va:x} (len={len(data)})"
        fo = rl.va_to_off(m16["segs"], va)
        out[fo : fo + len(data)] = data

    # Verify no external KASLR ref targets the replaced slot before overwriting
    kept_offs = []
    removed_cnt = 0
    for o in cur_koffs:
        slot_va = pt16 + o
        if inside_slot(slot_va):
            removed_cnt += 1
            continue
        tgt = struct.unpack_from("<Q", out, rl.va_to_off(m16["segs"], slot_va))[0]
        assert not inside_slot(tgt), f"External reference into replaced {slot_bid} at 0x{slot_va:x}"
        kept_offs.append(o)

    for n in NAMES:
        d_fo = rl.va_to_off(m15["segs"], d_segs[n]["va"])
        raw_seg = b15[d_fo : d_fo + d_segs[n]["filesize"]].ljust(s_segs[n]["filesize"], b"\x00")
        write_va(s_segs[n]["va"], raw_seg)

    added_offs = []
    n_int = n_sym = n_priv = 0
    for o in koffs15:
        src_slot = pt15 + o
        dst_slot = local(src_slot)
        if dst_slot is None:
            continue
        tgt = struct.unpack_from("<Q", b15, rl.va_to_off(m15["segs"], src_slot))[0]
        new_val = local(tgt)
        if new_val is not None:
            n_int += 1
        else:
            vals = {syms16[n] for n in v2s15.get(tgt, []) if n in syms16}
            if vals:
                assert len(vals) == 1, f"Conflicting export alias for 0x{tgt:x}"
                new_val = next(iter(vals))
                n_sym += 1
            else:
                assert tgt in priv, f"Unresolved private import 0x{tgt:x} in {donor_bid}"
                new_val = priv[tgt]
                n_priv += 1
        write_va(dst_slot, struct.pack("<Q", new_val))
        added_offs.append(dst_slot - pt16)

    dk_kmod = dk["kmod_addr"]
    assert (dk_kmod + 0x9C - pt15) not in set(koffs15), "kmod.address would slide twice"
    write_va(local(dk_kmod) + 0x9C, struct.pack("<Q", s_segs["__TEXT"]["va"]))

    d_te = d_segs["__TEXT_EXEC"]
    s_te = s_segs["__TEXT_EXEC"]
    raw_te_fo = rl.va_to_off(m15["segs"], d_te["va"])
    raw_te = b15[raw_te_fo : raw_te_fo + d_te["filesize"]]
    tail = s_te["va"] + ((d_te["filesize"] + 3) & ~3)
    stats = collections.Counter()

    for i in range(0, len(raw_te), 4):
        pc = d_te["va"] + i
        npc = local(pc)
        w = struct.unpack_from("<I", raw_te, i)[0]
        if (w & 0x9F000000) == 0x90000000:
            page = adrp_page(w, pc)
            owner = page_owner(page)
            reg = w & 31
            assert reg not in (30, 31), f"Unexpected ADRP LR/ZR at 0x{pc:x}"
            delta = s_segs[owner]["va"] - d_segs[owner]["va"]
            base = page + delta
            v = struct.unpack_from("<I", raw_te, i + 4)[0] if (i + 4) < len(raw_te) else 0
            if (base & 0xFFF) == 0:
                write_va(npc, struct.pack("<I", encode_adrp(npc, base, reg)))
                stats["aligned-page"] += 1
            elif (v & 0xFFC00000) == 0x91000000 and ((v >> 5) & 31) == reg and (v & 31) == reg:
                a = page + ((v >> 10) & 0xFFF)
                b = local(a)
                assert b is not None and b == a + delta, f"ADD target outside segment at 0x{pc:x}"
                nw = encode_adrp(npc, b & ~0xFFF, reg)
                nv = (v & ~(0xFFF << 10)) | ((b & 0xFFF) << 10)
                write_va(npc, struct.pack("<II", nw, nv))
                stats["destructive-ADD"] += 1
            elif (
                (v & 0x3B000000) == 0x39000000
                and not (v & (1 << 26))
                and (v & (1 << 22))
                and ((v >> 5) & 31) == reg
                and (v & 31) == reg
            ):
                scale = (v >> 30) & 3
                a = page + (((v >> 10) & 0xFFF) << scale)
                b = local(a)
                assert b is not None and b == a + delta and (b % (1 << scale)) == 0, f"LDR target mismatch at 0x{pc:x}"
                assert ((v >> 22) & 3) == 1, f"Unexpected signed LDR at 0x{pc:x}"
                nw = encode_adrp(npc, b & ~0xFFF, reg)
                nv = (v & ~(0xFFF << 10)) | (((b & 0xFFF) >> scale) << 10)
                write_va(npc, struct.pack("<II", nw, nv))
                stats["destructive-LDR"] += 1
            else:
                veneer = tail
                tail += 12
                nw = encode_adrp(veneer, base & ~0xFFF, reg)
                add_w = 0x91000000 | ((base & 0xFFF) << 10) | (reg << 5) | reg
                write_va(veneer, struct.pack("<III", nw, add_w, encode_b(veneer + 8, npc + 4)))
                write_va(npc, struct.pack("<I", encode_b(npc, veneer)))
                stats["page-value-veneer"] += 1
        elif (w & 0x7C000000) == 0x14000000:
            target = pc + signed(w & 0x3FFFFFF, 26) * 4
            assert d_te["va"] <= target < d_te["va"] + d_te["filesize"], f"External branch at 0x{pc:x} -> 0x{target:x}"
        elif (w & 0x9F000000) == 0x10000000:
            x = ((w >> 29) & 3) | (((w >> 5) & 0x7FFFF) << 2)
            off_s = signed(x, 21)
            assert local(pc + off_s) == npc + off_s, f"External ADR at 0x{pc:x}"
        elif (w & 0x3B000000) == 0x18000000:
            off_s = signed((w >> 5) & 0x7FFFF, 19) * 4
            assert local(pc + off_s) == npc + off_s, f"External literal load at 0x{pc:x}"

    assert tail <= s_te["va"] + s_te["filesize"], f"Veneers overflow __TEXT_EXEC slot: 0x{tail:x}"

    head = s_segs["__TEXT"]["va"]
    d_hdr_fo = rl.va_to_off(m15["segs"], d_segs["__TEXT"]["va"])
    d_ncmds, d_sizeofcmds = struct.unpack_from("<2I", b15, d_hdr_fo + 16)
    hdr_len = 32 + d_sizeofcmds
    head_fo = rl.va_to_off(m16["segs"], head)
    hdr = bytearray(out[head_fo : head_fo + hdr_len])
    co = 32
    for _ in range(d_ncmds):
        c, cs = struct.unpack_from("<2I", hdr, co)
        if c == 0x19:
            sn = hdr[co + 8 : co + 24].split(b"\x00", 1)[0].decode("latin1")
            if sn == "__LINKEDIT":
                assert d_segs[sn]["vmsize"] == 0, "Nonempty donor __LINKEDIT"
                struct.pack_into("<4Q", hdr, co + 24, s_segs[sn]["va"], 0, s_segs[sn]["va"] - head, 0)
            else:
                va = s_segs[sn]["va"]
                if sn == "__TEXT":
                    sz = s_segs[sn]["filesize"]
                    struct.pack_into("<4Q", hdr, co + 24, va, sz, 0, sz)
                elif sn == "__TEXT_EXEC":
                    sz = s_segs[sn]["filesize"]
                    struct.pack_into("<4Q", hdr, co + 24, va, sz, va - head, sz)
                else:
                    struct.pack_into("<Q", hdr, co + 24, va)
                    struct.pack_into("<Q", hdr, co + 40, va - head)
                nsects = struct.unpack_from("<I", hdr, co + 64)[0]
                for j in range(nsects):
                    so = co + 72 + j * 80
                    sa = struct.unpack_from("<Q", hdr, so + 32)[0]
                    nsa = local(sa)
                    assert nsa is not None, f"Unmapped donor section 0x{sa:x}"
                    struct.pack_into("<Q", hdr, so + 32, nsa)
                    if struct.unpack_from("<I", hdr, so + 48)[0]:
                        struct.pack_into("<I", hdr, so + 48, nsa - head)
        co += cs
    write_va(head, bytes(hdr))

    old_s, old_e = bb.extract_kext_xml_dict(cur_xml, slot_bid)
    old_frag = cur_xml[old_s:old_e]
    outside_xml = cur_xml[:old_s] + cur_xml[old_e:]
    old_ids = set(re.findall(rb'\bID="([^"]+)"', old_frag))
    ext_refs = {i for i in old_ids if (b'IDREF="' + i + b'"') in outside_xml}
    assert not ext_refs, f"Removed {slot_bid} XML defines externally referenced IDs: {ext_refs}"

    ds, de = bb.extract_kext_xml_dict(raw_pl15, donor_bid)
    expanded = bb.expand_xml_ids(raw_pl15[ds:de], raw_pl15)
    expanded = bb.set_xml_int_key(expanded, "_PrelinkExecutableLoadAddr", head)
    expanded = bb.set_xml_int_key(expanded, "_PrelinkExecutableSourceAddr", head)
    expanded = bb.set_xml_int_key(expanded, "_PrelinkKmodInfo", local(dk_kmod))
    expanded = ensure_osbundle_required_root(expanded)

    upd_xml = cur_xml[:old_s] + expanded + cur_xml[old_e:]
    merged_offs = sorted(set(kept_offs) | set(added_offs))
    assert len(merged_offs) == len(kept_offs) + len(added_offs), f"Duplicate KASLR offsets after {donor_bid} relink"

    veneer_b = tail - (s_te["va"] + ((d_te["filesize"] + 3) & ~3))
    msg = (
        f"  [+] Relinked {donor_bid} -> {slot_bid}: TEXT=0x{head:x} EXEC=0x{s_te['va']:x} "
        f"(relocs -{removed_cnt}/+{len(added_offs)} [int={n_int},sym={n_sym},priv={n_priv}], "
        f"adrp={dict(stats)}, veneers={veneer_b} B)"
    )
    return upd_xml, merged_offs, head, msg


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kc15", required=True, help="Decompressed iPhone 6s 15.8.8 kernelcache")
    ap.add_argument("--kc16", required=True, help="Input decompressed iPad 5 16.7.16 kernelcache")
    ap.add_argument("--out", required=True, help="Output Mach-O path")
    ap.add_argument("--bindings", default=str(SCRIPT_DIR / "display_s2r_bindings_20h392.json"), help="Bindings JSON path")
    args = ap.parse_args()

    prof = json.loads(Path(args.bindings).read_text())
    b15 = Path(args.kc15).read_bytes()
    b16 = Path(args.kc16).read_bytes()
    out = bytearray(b16)

    m15 = rl.parse_macho(b15)
    m16 = rl.parse_macho(b16)
    pl15, raw_pl15, _, _ = rl.load_prelink_info(b15, m15["segs"])
    pl16, raw_pl16, _, prelink_sec16 = rl.load_prelink_info(b16, m16["segs"])
    syms15, v2s15 = rl.load_symtab(b15, m15["symtab"])
    syms16, _ = rl.load_symtab(b16, m16["symtab"])

    priv = verify_bindings(b15, m15, syms15, v2s15, b16, m16, syms16, prof)

    pt15 = [s["vmaddr"] for s in m15["segs"] if s["segname"] == "__PRELINK_TEXT"][0]
    pt16 = [s["vmaddr"] for s in m16["segs"] if s["segname"] == "__PRELINK_TEXT"][0]

    rk15 = base64.b64decode(pl15["_PrelinkLinkKASLROffsets"])
    koffs15 = struct.unpack_from(f"<{struct.unpack_from('<I', rk15, 0)[0]}I", rk15, 4)
    rk16 = base64.b64decode(pl16["_PrelinkLinkKASLROffsets"])
    cur_koffs = list(struct.unpack_from(f"<{struct.unpack_from('<I', rk16, 0)[0]}I", rk16, 4))
    orig_kcnt = len(cur_koffs)

    cur_xml = raw_pl16
    pairs = []
    msgs = []
    for entry in prof["donors"]:
        donor_bid = entry["donor"]
        slot_bid = entry["slot"]
        cur_xml, cur_koffs, head_va, msg = relink_one(
            b15, m15, pl15, raw_pl15, v2s15,
            out, m16, pl16, syms16,
            priv, donor_bid, slot_bid,
            pt15, pt16, koffs15,
            cur_xml, cur_koffs,
        )
        pairs.append((donor_bid, slot_bid, head_va))
        msgs.append(msg)

    kaslr_k = cur_xml.find(b"<key>_PrelinkLinkKASLROffsets</key>")
    d_tag = cur_xml.find(b"<data", kaslr_k)
    d_gt = cur_xml.find(b">", d_tag) + 1
    d_close = cur_xml.find(b"</data>", d_gt)
    new_kblob = struct.pack("<I", len(cur_koffs)) + struct.pack(f"<{len(cur_koffs)}I", *cur_koffs)
    upd_xml = cur_xml[:d_gt] + base64.b64encode(new_kblob) + cur_xml[d_close:]

    sec_off = prelink_sec16["offset"]
    sec_sz = prelink_sec16["size"]
    if len(upd_xml) + 1 > sec_sz:
        parsed_before = rl.parse_iocf_xml(upd_xml)
        upd_xml = re.sub(
            rb"(</(?:key|string|integer|data|dict|array|real)>|/>|<dict[^>]*>|<array[^>]*>)\s+(?=<)",
            rb"\1",
            upd_xml,
        )
        assert rl.parse_iocf_xml(upd_xml) == parsed_before, "XML compaction altered plist semantics"
    assert len(upd_xml) + 1 <= sec_sz, f"__PRELINK_INFO overflow: {len(upd_xml) + 1} > {sec_sz}"
    out[sec_off : sec_off + sec_sz] = upd_xml + b"\x00" * (sec_sz - len(upd_xml))

    verify_output(bytes(out), len(b16), pairs)
    Path(args.out).write_bytes(out)
    for m in msgs:
        print(m)
    print(f"  [+] Display S2R relink verified (KASLR={orig_kcnt}->{len(cur_koffs)})")


if __name__ == "__main__":
    main()

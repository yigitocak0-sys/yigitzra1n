#!/usr/bin/env python3
from __future__ import annotations
import argparse
import base64
from collections import defaultdict
import difflib
import os
import re
import struct
import sys
import xml.etree.ElementTree as ET

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
import build_kernel_a10 as bka

QCOM_DONOR_KEXTS = [
    "com.apple.driver.AppleBasebandN71",
    "com.apple.driver.AppleBasebandPCI",
    "com.apple.driver.AppleBasebandPCIMAVControl",
    "com.apple.driver.AppleBasebandPCIMAVPDP",
]

INTEL_REMOVE_KEXTS = [
    "com.apple.driver.AppleBasebandD101",
    "com.apple.driver.AppleBasebandPCI",
    "com.apple.driver.AppleBasebandPCIICEControl",
    "com.apple.driver.AppleBasebandPCIICEPDP",
]

PAGE_SIZE = 0x4000


def align_up(v: int, a: int) -> int:
    return (v + a - 1) & ~(a - 1)


def parse_kext_macho(buf: bytes, kc_segs, load_addr: int):
    off = bka.va2f(kc_segs, load_addr)
    if off is None or off + 32 > len(buf):
        raise RuntimeError(f"Unmapped kext header VA {load_addr:#x}")
    magic = struct.unpack_from("<I", buf, off)[0]
    if magic != 0xFEEDFACF:
        raise RuntimeError(f"Bad Mach-O magic {magic:#x} at {load_addr:#x}")
    ncmds = struct.unpack_from("<I", buf, off + 16)[0]
    segs = []
    p = off + 32
    for _ in range(ncmds):
        cmd, csz = struct.unpack_from("<2I", buf, p)
        if cmd == 0x19:
            sn = buf[p + 8 : p + 24].split(b"\x00", 1)[0].decode("latin1")
            vm, vmsz, foff, fsz = struct.unpack_from("<4Q", buf, p + 24)
            nsects = struct.unpack_from("<I", buf, p + 64)[0]
            secs = []
            sp = p + 72
            for _ in range(nsects):
                secn = buf[sp : sp + 16].split(b"\x00", 1)[0].decode("latin1")
                segn = buf[sp + 16 : sp + 32].split(b"\x00", 1)[0].decode("latin1")
                sva, ssz, sfo = struct.unpack_from("<QQI", buf, sp + 32)
                secs.append((secn, segn, sva, ssz, sfo, sp))
                sp += 80
            segs.append((sn, vm, vmsz, foff, fsz, p, secs))
        p += csz
    return off, segs


def kext_ranges(buf: bytes, kc_segs, by_id):
    out = []
    for bid, info in by_id.items():
        la = info.get("_PrelinkExecutableLoadAddr", 0)
        if not la:
            continue
        off = bka.va2f(kc_segs, la)
        if off is None or off + 32 > len(buf):
            continue
        if struct.unpack_from("<I", buf, off)[0] != 0xFEEDFACF:
            continue
        _, ksegs = parse_kext_macho(buf, kc_segs, la)
        for sn, vm, vmsz, _, _, _, _ in ksegs:
            if vm and vmsz:
                out.append((vm, vm + vmsz, bid, sn))
    out.sort()
    return out


def find_owner(ranges, va: int):
    lo, hi = 0, len(ranges) - 1
    while lo <= hi:
        mid = (lo + hi) // 2
        a, b, bid, sn = ranges[mid]
        if va < a:
            hi = mid - 1
        elif va >= b:
            lo = mid + 1
        else:
            return bid, sn
    return "kernel", "?"


def parse_kaslr_offsets(xml_raw: str):
    return bka.parse_kaslr_offsets(xml_raw)


def prelink_text_base(kc_segs) -> int:
    for name, vm, _, _, _, _, _ in kc_segs:
        if name == "__PRELINK_TEXT":
            return vm
    raise RuntimeError("Missing __PRELINK_TEXT")


def decode_adrp_add_cstr(buf: bytes, kc_segs, fn_va: int, max_insns: int = 16):
    fo = bka.va2f(kc_segs, fn_va)
    if fo is None:
        return None
    pages = {}
    for i in range(max_insns):
        pc = fn_va + i * 4
        if fo + i * 4 + 4 > len(buf):
            break
        w = struct.unpack_from("<I", buf, fo + i * 4)[0]
        if (w & 0x9F000000) == 0x90000000:
            rd = w & 31
            immlo = (w >> 29) & 3
            immhi = (w >> 5) & 0x7FFFF
            imm = (immhi << 2) | immlo
            if imm & (1 << 20):
                imm -= 1 << 21
            pages[rd] = (pc & ~0xFFF) + (imm << 12)
        elif (w & 0xFFC00000) == 0x91000000:
            rd = w & 31
            rn = (w >> 5) & 31
            imm12 = (w >> 10) & 0xFFF
            if rn in pages:
                addr = pages[rn] + imm12
                pages[rd] = addr
        elif w in (0xD65F03C0, 0xD65F0FFF, 0xD65F0BFF):
            return pages.get(0)
    return pages.get(0)


def extract_cstr_at(buf: bytes, kc_segs, va: int):
    fo = bka.va2f(kc_segs, va)
    if fo is None:
        return None
    end = buf.find(b"\x00", fo, min(len(buf), fo + 128))
    if end <= fo:
        return None
    raw = buf[fo:end]
    if all(32 <= b < 127 for b in raw):
        return raw.decode("ascii")
    return None


def extract_metaclass_name_from_modinit(buf: bytes, kc_segs, ksegs):
    meta_to_name = {}
    exec_seg = next((s for s in ksegs if s[0] == "__TEXT_EXEC"), None)
    dc_seg = next((s for s in ksegs if s[0] == "__DATA_CONST"), None)
    if not exec_seg or not dc_seg:
        return meta_to_name
    init_fns = []
    for secn, _, sva, ssz, _, _ in dc_seg[6]:
        if secn == "__mod_init_func":
            fo = bka.va2f(kc_segs, sva)
            if fo is not None:
                for o in range(0, ssz, 8):
                    init_fns.append(struct.unpack_from("<Q", buf, fo + o)[0])
    for fn_va in init_fns:
        fo = bka.va2f(kc_segs, fn_va)
        if fo is None:
            continue
        regs = {}
        for i in range(64):
            pc = fn_va + i * 4
            if fo + i * 4 + 4 > len(buf):
                break
            w = struct.unpack_from("<I", buf, fo + i * 4)[0]
            if (w & 0x9F000000) == 0x90000000:
                rd = w & 31
                immlo = (w >> 29) & 3
                immhi = (w >> 5) & 0x7FFFF
                imm = (immhi << 2) | immlo
                if imm & (1 << 20):
                    imm -= 1 << 21
                regs[rd] = (pc & ~0xFFF) + (imm << 12)
            elif (w & 0xFFC00000) == 0x91000000:
                rd = w & 31
                rn = (w >> 5) & 31
                imm12 = (w >> 10) & 0xFFF
                if rn in regs:
                    regs[rd] = regs[rn] + imm12
            elif (w & 0xFC000000) == 0x94000000:
                x0 = regs.get(0)
                x1 = regs.get(1)
                if x0 and x1:
                    nm = extract_cstr_at(buf, kc_segs, x1)
                    if nm and nm[0].isalpha():
                        meta_to_name[x0] = nm
                regs.pop(0, None)
                regs.pop(1, None)
            elif w in (0xD65F03C0, 0xD65F0FFF, 0xD65F0BFF):
                break
    return meta_to_name


def extract_kext_vtables(buf: bytes, kc_segs, ksegs):
    meta_names = extract_metaclass_name_from_modinit(buf, kc_segs, ksegs)
    dc_seg = next((s for s in ksegs if s[0] == "__DATA_CONST"), None)
    if not dc_seg:
        return {}
    by_class = {}
    for secn, _, sva, ssz, _, _ in dc_seg[6]:
        if secn != "__const":
            continue
        fo = bka.va2f(kc_segs, sva)
        if fo is None:
            continue
        i = 0
        while i + 80 <= ssz:
            q0, q1 = struct.unpack_from("<2Q", buf, fo + i)
            if q0 == 0 and q1 == 0:
                entries = []
                n = 0
                while i + 16 + n * 8 < ssz:
                    val = struct.unpack_from("<Q", buf, fo + i + 16 + n * 8)[0]
                    if val < 0xFFFFFFF000000000:
                        break
                    entries.append(val)
                    n += 1
                if n >= 8:
                    vt_va = sva + i + 16
                    gmc_va = entries[7]
                    mc_obj = decode_adrp_add_cstr(buf, kc_segs, gmc_va, 16)
                    cls_name = meta_names.get(mc_obj) if mc_obj else None
                    if cls_name:
                        by_class[cls_name] = (vt_va, mc_obj, entries)
                    i += 16 + n * 8
                    continue
            i += 8
    return by_class


def match_skywalk_vtables(buf17, segs17, by17, buf18, segs18, by18):
    bid = "com.apple.iokit.IOSkywalkFamily"
    _, k17 = parse_kext_macho(buf17, segs17, by17[bid]["_PrelinkExecutableLoadAddr"])
    _, k18 = parse_kext_macho(buf18, segs18, by18[bid]["_PrelinkExecutableLoadAddr"])
    v17 = extract_kext_vtables(buf17, segs17, k17)
    v18 = extract_kext_vtables(buf18, segs18, k18)
    va_map = {}
    for cls, (vt17, mc17, e17) in v17.items():
        if cls not in v18:
            continue
        vt18, mc18, e18 = v18[cls]
        va_map[vt17] = vt18
        va_map[vt17 - 0x10] = vt18 - 0x10
        if cls == "IOSkywalkNetworkInterface":
            va_map[vt17 - 0x20] = vt18 - 0x20
        if mc17 and mc18:
            va_map[mc17] = mc18
        if len(e17) == len(e18):
            for a, b in zip(e17, e18):
                va_map.setdefault(a, b)
    m17 = extract_metaclass_name_from_modinit(buf17, segs17, k17)
    m18 = extract_metaclass_name_from_modinit(buf18, segs18, k18)
    rev18 = {nm: addr for addr, nm in m18.items()}
    for addr17, nm in m17.items():
        if nm in rev18:
            va_map.setdefault(addr17, rev18[nm])
    return va_map


def got_entries(buf, kc_segs, ksegs):
    out = []
    for sn, _, _, _, _, _, secs in ksegs:
        if sn != "__DATA_CONST":
            continue
        for secn, _, sva, ssz, _, _ in secs:
            if secn == "__got":
                fo = bka.va2f(kc_segs, sva)
                if fo is None:
                    continue
                for o in range(0, ssz, 8):
                    out.append(struct.unpack_from("<Q", buf, fo + o)[0])
    return out


def match_got_pair(buf17, segs17, v2s17, r17, ksegs17, buf18, segs18, v2s18, r18, ksegs18):
    g17 = got_entries(buf17, segs17, ksegs17)
    g18 = got_entries(buf18, segs18, ksegs18)
    def tok(val, v2s, ranges):
        s = v2s.get(val)
        if s:
            return "S:" + s
        ow, sn = find_owner(ranges, val)
        return f"U:{ow}:{sn}"
    t17 = [tok(v, v2s17, r17) for v in g17]
    t18 = [tok(v, v2s18, r18) for v in g18]
    sm = difflib.SequenceMatcher(None, t17, t18, autojunk=False)
    va_map = {}
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                va_map.setdefault(g17[i1 + k], g18[j1 + k])
        elif tag == "replace" and (i2 - i1) == (j2 - j1):
            for k in range(i2 - i1):
                o17 = find_owner(r17, g17[i1 + k])
                o18 = find_owner(r18, g18[j1 + k])
                if o17 == o18:
                    va_map.setdefault(g17[i1 + k], g18[j1 + k])
    return va_map


def scan_exec_function_sig(buf, kc_segs, v2s, fn_va: int, exec_end: int):
    fo = bka.va2f(kc_segs, fn_va)
    if fo is None:
        return (), (), 0
    callees = []
    opcodes = []
    max_insns = min(96, max(1, (exec_end - fn_va) // 4))
    for i in range(max_insns):
        pc = fn_va + i * 4
        if fo + i * 4 + 4 > len(buf):
            break
        w = struct.unpack_from("<I", buf, fo + i * 4)[0]
        if (w & 0xFC000000) in (0x94000000, 0x14000000):
            imm = w & 0x3FFFFFF
            if imm & (1 << 25):
                imm -= 1 << 26
            tgt = pc + (imm << 2)
            sym = v2s.get(tgt)
            if not sym:
                tfo = bka.va2f(kc_segs, tgt)
                if tfo is not None and tfo + 12 <= len(buf):
                    w0, w1, w2 = struct.unpack_from("<3I", buf, tfo)
                    if (w0 & 0x9F000000) == 0x90000000 and (w1 & 0xFFC00000) == 0xF9400000 and w2 == 0xD61F0200:
                        immlo = (w0 >> 29) & 3
                        immhi = (w0 >> 5) & 0x7FFFF
                        im = (immhi << 2) | immlo
                        if im & (1 << 20):
                            im -= 1 << 21
                        got_va = (tgt & ~0xFFF) + (im << 12) + (((w1 >> 10) & 0xFFF) << 3)
                        gfo = bka.va2f(kc_segs, got_va)
                        if gfo is not None:
                            sym = v2s.get(struct.unpack_from("<Q", buf, gfo)[0])
            if sym:
                callees.append(sym)
            opcodes.append(w & 0xFC000000)
            if (w & 0xFC000000) == 0x14000000 and i >= 2:
                return tuple(callees), tuple(opcodes), i + 1
        elif (w & 0x9F000000) == 0x90000000:
            opcodes.append(0x90000000 | (w & 31))
        elif (w & 0xFF000010) == 0x54000000 or (w & 0x7E000000) == 0x34000000:
            opcodes.append(w & 0xFF00001F)
        else:
            opcodes.append(w)
        if w in (0xD65F03C0, 0xD65F0FFF, 0xD65F0BFF):
            return tuple(callees), tuple(opcodes), i + 1
    return tuple(callees), tuple(opcodes), max_insns


def match_skywalk_exec_by_sig(buf17, segs17, v2s17, by17, buf18, segs18, v2s18, by18, missing_vas):
    if not missing_vas:
        return {}
    bid = "com.apple.iokit.IOSkywalkFamily"
    _, k17 = parse_kext_macho(buf17, segs17, by17[bid]["_PrelinkExecutableLoadAddr"])
    _, k18 = parse_kext_macho(buf18, segs18, by18[bid]["_PrelinkExecutableLoadAddr"])
    ex17 = next(s for s in k17 if s[0] == "__TEXT_EXEC")
    ex18 = next(s for s in k18 if s[0] == "__TEXT_EXEC")
    ex17_end = ex17[1] + ex17[2]
    ex18_va, ex18_sz = ex18[1], ex18[2]
    ex18_end = ex18_va + ex18_sz
    fo18 = bka.va2f(segs18, ex18_va)

    fn_starts18 = []
    prev_end = True
    for off in range(0, ex18_sz, 4):
        w = struct.unpack_from("<I", buf18, fo18 + off)[0]
        is_pro = (
            w in (0xD503237F, 0xD503233F)
            or (w & 0xFFC003E0) == 0xD10003E0
            or (w & 0xFF8003E0) == 0xA98003E0
            or (w & 0xFFC003E0) == 0xF80003E0
        )
        if prev_end and w != 0xD503201F and w != 0:
            fn_starts18.append(ex18_va + off)
            prev_end = False
        elif is_pro and off > 0:
            pw = struct.unpack_from("<I", buf18, fo18 + off - 4)[0]
            if pw in (0xD65F03C0, 0xD65F0FFF, 0xD65F0BFF, 0xD503201F) or (pw & 0xFC000000) == 0x14000000:
                fn_starts18.append(ex18_va + off)
        if w in (0xD65F03C0, 0xD65F0FFF, 0xD65F0BFF):
            prev_end = True
        elif (w & 0xFC000000) == 0x14000000:
            prev_end = True

    by_callees18 = defaultdict(list)
    for fva in sorted(set(fn_starts18)):
        c18, op18, ln18 = scan_exec_function_sig(buf18, segs18, v2s18, fva, ex18_end)
        if c18:
            by_callees18[c18].append((fva, op18, ln18))

    out = {}
    for va17 in sorted(missing_vas):
        c17, op17, ln17 = scan_exec_function_sig(buf17, segs17, v2s17, va17, ex17_end)
        cands = by_callees18.get(c17, [])
        if not cands:
            continue
        if len(cands) == 1:
            out[va17] = cands[0][0]
            continue
        best = None
        best_score = -1.0
        for fva, op18, ln18 in cands:
            ratio = difflib.SequenceMatcher(None, op17, op18, autojunk=False).ratio()
            len_pen = abs(ln17 - ln18) * 0.005
            score = ratio - len_pen
            if score > best_score:
                best_score = score
                best = fva
        if best is not None and best_score >= 0.70:
            out[va17] = best
    return out


def xml_elem_end(data: bytes, lt_pos: int) -> int:
    gt = data.find(b">", lt_pos)
    if data[gt - 1 : gt] == b"/":
        return gt + 1
    tag = data[lt_pos + 1 : gt].split(None, 1)[0]
    open_b = b"<" + tag
    close_b = b"</" + tag + b">"
    depth = 1
    p = gt + 1
    while depth > 0:
        ni = data.find(open_b, p)
        nc = data.find(close_b, p)
        if nc < 0:
            raise RuntimeError(f"Unclosed XML tag {tag!r}")
        if 0 <= ni < nc:
            nxt = data[ni + len(open_b) : ni + len(open_b) + 1]
            if nxt in (b">", b" ", b"/"):
                eg = data.find(b">", ni)
                if data[eg - 1 : eg] != b"/":
                    depth += 1
                p = eg + 1
                continue
            p = ni + len(open_b)
            continue
        depth -= 1
        p = nc + len(close_b)
    return p


def extract_kext_dict_span(plist_bytes: bytes, bid: str):
    needle = b"<string>" + bid.encode("ascii") + b"</string>"
    idx = plist_bytes.find(needle)
    if idx < 0:
        return None
    s = plist_bytes.rfind(b"<dict>", 0, idx)
    while s >= 0:
        e = xml_elem_end(plist_bytes, s)
        if e > idx and b"<key>CFBundleIdentifier</key>" in plist_bytes[s:e]:
            sub = plist_bytes[s:e]
            ki = sub.find(b"<key>CFBundleIdentifier</key>")
            si = sub.find(needle, ki)
            if 0 <= si - ki < 64:
                return s, e
        s = plist_bytes.rfind(b"<dict>", 0, s)
    return None


def remove_kext_xml_preserving_ids(plist_bytes: bytes, bid: str) -> bytes:
    span = extract_kext_dict_span(plist_bytes, bid)
    if span is None:
        return plist_bytes
    s, e = span
    removed = plist_bytes[s:e]
    before = plist_bytes[:s]
    after = plist_bytes[e:]
    for m in re.finditer(rb'\sID="([^"]+)"', removed):
        id_val = m.group(1)
        ref_pat = b'IDREF="' + id_val + b'"'
        if ref_pat not in before and ref_pat not in after:
            continue
        d_lt = removed.rfind(b"<", 0, m.start())
        d_end = xml_elem_end(removed, d_lt)
        def_elem = removed[d_lt:d_end]
        combined = before + after
        r_idx = combined.find(ref_pat)
        r_lt = combined.rfind(b"<", 0, r_idx)
        r_end = xml_elem_end(combined, r_lt)
        if r_lt < len(before):
            before = before[:r_lt] + def_elem + before[r_end:]
        else:
            off_a = r_lt - len(before)
            end_a = r_end - len(before)
            after = after[:off_a] + def_elem + after[end_a:]
    return before + after


def resolve_xml_ids_in_dict(xml_raw: str, bid: str) -> bytes:
    root = ET.fromstring(xml_raw)
    ch = list(root)
    arr = [ch[i + 1] for i in range(0, len(ch), 2) if ch[i].text == "_PrelinkInfoDictionary"][0]
    id_elems = {}
    target_d = None
    for d in arr:
        for el in d.iter():
            if "ID" in el.attrib:
                id_elems[el.attrib["ID"]] = el
        dk = list(d)
        for i in range(0, len(dk), 2):
            if dk[i].text == "CFBundleIdentifier" and dk[i + 1].text == bid:
                target_d = d
    if target_d is None:
        raise RuntimeError(f"Kext XML dict not found for {bid}")

    def clone_clean(el):
        if "IDREF" in el.attrib:
            ref = id_elems[el.attrib["IDREF"]]
            return clone_clean(ref)
        ne = ET.Element(el.tag)
        ne.text = el.text
        ne.tail = el.tail
        for sub in el:
            ne.append(clone_clean(sub))
        return ne

    clean_d = clone_clean(target_d)
    raw_d = (
        ET.tostring(clean_d, encoding="utf-8", short_empty_elements=True)
        .replace(b" />", b"/>")
        .replace(b"<dict/>", b"<dict></dict>")
        .replace(b"<array/>", b"<array></array>")
        .replace(b"<string/>", b"<string></string>")
    )
    return raw_d


def update_dict_integer(dict_bytes: bytes, key: str, new_val: int) -> bytes:
    pat = re.compile(
        rb"(<key>" + re.escape(key.encode("ascii")) + rb"</key>\s*<integer[^>]*>)([^<]+)(</integer>)"
    )
    def repl(m):
        return m.group(1) + f"0x{new_val:x}".encode("ascii") + m.group(3)
    out, n = pat.subn(repl, dict_bytes, count=1)
    if n != 1:
        raise RuntimeError(f"Failed updating XML integer key {key}")
    return out


def _sign_extend(val: int, bits: int) -> int:
    sign = 1 << (bits - 1)
    return (val & (sign - 1)) - (val & sign)


def _patch_scratch_map_extra1(out: bytearray, segs18, extra1_vm: int, extra1_sz: int) -> dict:
    sc_seg = next((s for s in segs18 if s[0] == "scratch"), None)
    if sc_seg is None:
        raise RuntimeError("Missing 'scratch' segment in base A10 kernelcache (required to map extra 1)")
    sc_vm, sc_vmsz, sc_foff, sc_fsz = sc_seg[1], sc_seg[2], sc_seg[3], sc_seg[4]
    if sc_fsz < 0x50 or sc_vmsz < 0x50:
        raise RuntimeError(f"'scratch' segment too small ({sc_fsz:#x} B)")
    if (extra1_vm & 0xFFF) != 0 or (extra1_sz & 0xFFF) != 0:
        raise RuntimeError(f"Unaligned extra 1 range: vm={extra1_vm:#x} sz={extra1_sz:#x}")
    pages4k = extra1_sz >> 12
    if pages4k <= 0 or pages4k > 0xFFFF:
        raise RuntimeError(f"extra 1 size out of movz<<12 range: {extra1_sz:#x}")

    bl_w, b_w = struct.unpack_from("<2I", out, sc_foff + 0x20)
    if (bl_w & 0xFC000000) != 0x94000000 or (b_w & 0xFC000000) != 0x14000000:
        raise RuntimeError(f"Unexpected scratch stub tail at +0x20/+0x24: {bl_w:#x}, {b_w:#x}")
    if any(b != 0 for b in out[sc_foff + 0x28 : sc_foff + 0x4C]):
        raise RuntimeError("Expected zero padding in scratch segment at +0x28..+0x4C")

    prot_fn_va = (sc_vm + 0x20) + (_sign_extend(bl_w & 0x03FFFFFF, 26) << 2)
    ret_va = (sc_vm + 0x24) + (_sign_extend(b_w & 0x03FFFFFF, 26) << 2)

    adrp_pc = sc_vm + 0x24
    diff_pages = (extra1_vm - (adrp_pc & ~0xFFF)) >> 12
    if not (-(1 << 20) <= diff_pages < (1 << 20)):
        raise RuntimeError(f"extra 1 ADRP page delta out of range: {diff_pages}")
    imm21 = diff_pages & 0x1FFFFF
    w_adrp = 0x90000000 | ((imm21 & 3) << 29) | ((imm21 >> 2) << 5) | 0
    w_mov_sz = 0xD2800001 | (pages4k << 5)
    w_lsl_sz = 0xD374CC21

    bl_off = (prot_fn_va - (sc_vm + 0x44)) >> 2
    b_off = (ret_va - (sc_vm + 0x48)) >> 2
    if not (-(1 << 25) <= bl_off < (1 << 25)) or not (-(1 << 25) <= b_off < (1 << 25)):
        raise RuntimeError(f"Branch delta out of range from scratch: bl={bl_off}, b={b_off}")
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
    struct.pack_into("<10I", out, sc_foff + 0x24, *patch_words)
    return {
        "scratch_vm": sc_vm,
        "prot_fn_va": prot_fn_va,
        "ret_va": ret_va,
    }


def relink_qc_kernel(kc18_path: str, kc17_path: str, out_raw: str, out_im4p: str | None = None) -> dict:
    buf18 = open(kc18_path, "rb").read()
    if kc17_path.endswith(".im4p"):
        buf17 = bka.decompress_im4p(kc17_path, kc17_path + ".decompressed.bin")
    else:
        buf17 = open(kc17_path, "rb").read()

    segs18, v2s18, s2v18, by18, _, xml18 = bka.parse_kc(buf18)
    segs17, v2s17, s2v17, by17, _, xml17 = bka.parse_kc(buf17)
    r17 = kext_ranges(buf17, segs17, by17)
    r18 = kext_ranges(buf18, segs18, by18)

    pt17 = prelink_text_base(segs17)
    pt18 = prelink_text_base(segs18)
    koffs17 = parse_kaslr_offsets(xml17)
    koffs18 = parse_kaslr_offsets(xml18)

    donor_info = {}
    donor_self_ranges = []
    for bid in QCOM_DONOR_KEXTS:
        la = by17[bid]["_PrelinkExecutableLoadAddr"]
        _, ksegs = parse_kext_macho(buf17, segs17, la)
        donor_info[bid] = (la, ksegs)
        for sn, vm, vmsz, foff, fsz, _, _ in ksegs:
            if sn != "__LINKEDIT" and vm and vmsz:
                donor_self_ranges.append((vm, vm + vmsz, bid, sn))

    def is_donor_self(va: int):
        for a, b, bid, sn in donor_self_ranges:
            if a <= va < b:
                return bid, sn
        return None

    dyn_map = {}
    dyn_map.update(match_skywalk_vtables(buf17, segs17, by17, buf18, segs18, by18))

    _, k17_n71 = parse_kext_macho(buf17, segs17, by17["com.apple.driver.AppleBasebandN71"]["_PrelinkExecutableLoadAddr"])
    _, k18_d101 = parse_kext_macho(buf18, segs18, by18["com.apple.driver.AppleBasebandD101"]["_PrelinkExecutableLoadAddr"])
    for k, v in match_got_pair(buf17, segs17, v2s17, r17, k17_n71, buf18, segs18, v2s18, r18, k18_d101).items():
        dyn_map.setdefault(k, v)

    _, k17_pci = parse_kext_macho(buf17, segs17, by17["com.apple.driver.AppleBasebandPCI"]["_PrelinkExecutableLoadAddr"])
    _, k18_pci = parse_kext_macho(buf18, segs18, by18["com.apple.driver.AppleBasebandPCI"]["_PrelinkExecutableLoadAddr"])
    for k, v in match_got_pair(buf17, segs17, v2s17, r17, k17_pci, buf18, segs18, v2s18, r18, k18_pci).items():
        dyn_map.setdefault(k, v)

    donor_koffs = []
    for o in koffs17:
        va = pt17 + o
        own = is_donor_self(va)
        if own is not None:
            donor_koffs.append((va, own[0], own[1]))

    still_missing_skywalk = set()
    for loc_va, _, _ in donor_koffs:
        fo = bka.va2f(segs17, loc_va)
        val = struct.unpack_from("<Q", buf17, fo)[0]
        if is_donor_self(val) is not None:
            continue
        sym = v2s17.get(val)
        if sym and sym in s2v18:
            continue
        if val in dyn_map:
            continue
        ow, sn = find_owner(r17, val)
        if ow == "com.apple.iokit.IOSkywalkFamily" and sn == "__TEXT_EXEC":
            still_missing_skywalk.add(val)

    for k, v in match_skywalk_exec_by_sig(buf17, segs17, v2s17, by17, buf18, segs18, v2s18, by18, still_missing_skywalk).items():
        dyn_map.setdefault(k, v)

    pi_seg = next(s for s in segs18 if s[0] == "__PRELINK_INFO")
    pi_vm, pi_vmsz, pi_foff, pi_fsz, pi_lc_off, _ = pi_seg[1], pi_seg[2], pi_seg[3], pi_seg[4], pi_seg[5], pi_seg[6]
    extra1_vm = pi_vm
    extra1_foff = pi_foff

    cur_off = 0
    seg_placement = {}
    kext_new_base = {}
    for bid in QCOM_DONOR_KEXTS:
        la, ksegs = donor_info[bid]
        for sn, vm, vmsz, foff, fsz, _, _ in ksegs:
            if sn == "__LINKEDIT":
                continue
            want_page_off = vm & 0xFFF
            cur_off = align_up(cur_off, 16)
            rem = (extra1_vm + cur_off) & 0xFFF
            if rem <= want_page_off:
                cur_off += want_page_off - rem
            else:
                cur_off += 0x1000 - rem + want_page_off
            new_vm = extra1_vm + cur_off
            assert (new_vm - vm) & 0xFFF == 0
            seg_placement[(bid, sn)] = (vm, vmsz, foff, fsz, cur_off, new_vm)
            if sn == "__TEXT":
                kext_new_base[bid] = new_vm
            cur_off += max(vmsz, fsz)

    extra1_sz = align_up(cur_off, PAGE_SIZE)
    extra1_blob = bytearray(extra1_sz)

    def map_donor_internal(va: int):
        for (bid, sn), (old_vm, vmsz, _, _, _, new_vm) in seg_placement.items():
            if old_vm <= va < old_vm + vmsz:
                return new_vm + (va - old_vm)
        return None

    for bid in QCOM_DONOR_KEXTS:
        la, ksegs = donor_info[bid]
        for sn, vm, vmsz, foff, fsz, _, _ in ksegs:
            if sn == "__LINKEDIT":
                continue
            _, _, _, _, rel_off, _ = seg_placement[(bid, sn)]
            src_fo = bka.va2f(segs17, vm)
            extra1_blob[rel_off : rel_off + fsz] = buf17[src_fo : src_fo + fsz]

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
                    old_vm, vmsz, _, fsz, rel_off, new_vm = seg_placement[(bid, sn)]
                    delta = new_vm - old_vm
                    new_foff = extra1_foff + rel_off
                    struct.pack_into("<4Q", extra1_blob, p + 24, new_vm, vmsz, new_foff, fsz)
                    nsects = struct.unpack_from("<I", extra1_blob, p + 64)[0]
                    sp = p + 72
                    for _ in range(nsects):
                        sva, ssz, sfo = struct.unpack_from("<QQI", extra1_blob, sp + 32)
                        nsva = sva + delta
                        nsfo = (new_foff + (sva - old_vm)) if sfo else 0
                        struct.pack_into("<QQI", extra1_blob, sp + 32, nsva, ssz, nsfo)
                        sp += 80
            p += csz

        _, _, _, _, ex_rel, ex_new_vm = seg_placement[(bid, "__TEXT_EXEC")]
        ex_old_vm, ex_vmsz, _, ex_fsz, _, _ = seg_placement[(bid, "__TEXT_EXEC")]
        for off in range(0, ex_fsz, 4):
            w = struct.unpack_from("<I", extra1_blob, ex_rel + off)[0]
            if (w & 0x9F000000) == 0x90000000:
                rd = w & 31
                immlo = (w >> 29) & 3
                immhi = (w >> 5) & 0x7FFFF
                imm = (immhi << 2) | immlo
                if imm & (1 << 20):
                    imm -= 1 << 21
                old_pc = ex_old_vm + off
                old_page = (old_pc & ~0xFFF) + (imm << 12)
                new_page = None
                for (b2, s2), (ov2, vs2, _, _, _, nv2) in seg_placement.items():
                    if b2 != bid:
                        continue
                    if (ov2 & ~0xFFF) <= old_page < align_up(ov2 + vs2, 0x1000):
                        new_page = old_page + (nv2 - ov2)
                        break
                if new_page is not None:
                    new_pc = ex_new_vm + off
                    diff_pages = (new_page - (new_pc & ~0xFFF)) >> 12
                    imm21 = diff_pages & 0x1FFFFF
                    nw = 0x90000000 | ((imm21 & 3) << 29) | ((imm21 >> 2) << 5) | rd
                    struct.pack_into("<I", extra1_blob, ex_rel + off, nw)

    unresolved = []
    new_kaslr_offs = []
    resolved_counts = {"internal": 0, "symtab": 0, "dynamic": 0}
    for loc_va, bid, sn in donor_koffs:
        old_vm, _, _, _, rel_off, new_vm = seg_placement[(bid, sn)]
        new_loc_va = new_vm + (loc_va - old_vm)
        blob_off = rel_off + (loc_va - old_vm)
        val = struct.unpack_from("<Q", extra1_blob, blob_off)[0]
        mapped = map_donor_internal(val)
        if mapped is not None:
            resolved_counts["internal"] += 1
        else:
            sym = v2s17.get(val)
            if sym and sym in s2v18:
                mapped = s2v18[sym]
                resolved_counts["symtab"] += 1
            elif val in dyn_map:
                mapped = dyn_map[val]
                resolved_counts["dynamic"] += 1
            else:
                ow, osn = find_owner(r17, val)
                unresolved.append((bid, sn, loc_va, val, sym, ow, osn))
                continue
        struct.pack_into("<Q", extra1_blob, blob_off, mapped)
        new_kaslr_offs.append(new_loc_va - pt18)

    if unresolved:
        sample = "\n".join(
            f"  {b}.{s} @{lv:#x} -> {v:#x} ({sym} in {ow}.{osn})"
            for b, s, lv, v, sym, ow, osn in unresolved[:15]
        )
        raise RuntimeError(f"Unresolved Qualcomm baseband pointers ({len(unresolved)}):\n{sample}")

    xml_bytes = xml18.encode("utf-8")
    for bid in INTEL_REMOVE_KEXTS:
        xml_bytes = remove_kext_xml_preserving_ids(xml_bytes, bid)

    inserted_dicts = []
    for bid in QCOM_DONOR_KEXTS:
        d_bytes = resolve_xml_ids_in_dict(xml17, bid)
        new_la = kext_new_base[bid]
        old_la = by17[bid]["_PrelinkExecutableLoadAddr"]
        old_kmod = by17[bid].get("_PrelinkKmodInfo", 0)
        d_bytes = update_dict_integer(d_bytes, "_PrelinkExecutableLoadAddr", new_la)
        if old_kmod:
            new_kmod = map_donor_internal(old_kmod)
            if new_kmod is None:
                raise RuntimeError(f"Failed rebasing _PrelinkKmodInfo for {bid}")
            d_bytes = update_dict_integer(d_bytes, "_PrelinkKmodInfo", new_kmod)
        inserted_dicts.append(d_bytes)

    pid_key = xml_bytes.find(b"<key>_PrelinkInfoDictionary</key>")
    if pid_key < 0:
        raise RuntimeError("Missing _PrelinkInfoDictionary key")
    arr_start = xml_bytes.find(b"<array>", pid_key)
    if arr_start < 0:
        raise RuntimeError("Missing <array> for _PrelinkInfoDictionary")
    arr_end = xml_elem_end(xml_bytes, arr_start) - len(b"</array>")
    xml_bytes = xml_bytes[:arr_end] + b"".join(inserted_dicts) + xml_bytes[arr_end:]

    existing_koffs = set(koffs18)
    merged_offs = list(koffs18) + sorted(o for o in set(new_kaslr_offs) if o not in existing_koffs)
    kaslr_bin = struct.pack("<I", len(merged_offs)) + struct.pack(f"<{len(merged_offs)}I", *merged_offs)
    kaslr_b64 = base64.b64encode(kaslr_bin)
    k_pat = re.compile(rb"(<key>_PrelinkLinkKASLROffsets</key>\s*<data>)([^<]+)(</data>)")
    xml_bytes, n_k = k_pat.subn(lambda m: m.group(1) + kaslr_b64 + m.group(3), xml_bytes, count=1)
    if n_k != 1:
        raise RuntimeError("Failed updating _PrelinkLinkKASLROffsets")

    if re.search(rb"<[a-zA-Z0-9_-]+\s+/>", xml_bytes):
        raise RuntimeError("Invalid space before '/>' in Qualcomm __PRELINK_INFO XML")
    if re.search(rb"<(dict|array|string)\s*/>", xml_bytes):
        raise RuntimeError("Invalid self-closing container tag in Qualcomm __PRELINK_INFO XML")
    _seen_ids = set()
    for _m in re.finditer(rb'(ID|IDREF)="(\d+)"', xml_bytes):
        _k, _v = _m.group(1), _m.group(2)
        if _k == b"ID":
            if _v in _seen_ids:
                raise RuntimeError(f"Duplicate XML ID {_v!r} in Qualcomm __PRELINK_INFO")
            _seen_ids.add(_v)
        elif _v not in _seen_ids:
            raise RuntimeError(f"Dangling or forward XML IDREF {_v!r} in Qualcomm __PRELINK_INFO")

    new_pi_vm = extra1_vm + extra1_sz
    new_pi_foff = extra1_foff + extra1_sz
    new_pi_sz = align_up(len(xml_bytes) + 1, PAGE_SIZE)
    pi_blob = bytearray(new_pi_sz)
    pi_blob[: len(xml_bytes)] = xml_bytes

    out = bytearray(buf18[:pi_foff])
    out.extend(extra1_blob)
    out.extend(pi_blob)
    _patch_scratch_map_extra1(out, segs18, extra1_vm, extra1_sz)

    _, _, _, _, ncmds, sizeofcmds, _, _ = struct.unpack_from("<8I", out, 0)
    lc_end = 32 + sizeofcmds
    struct.pack_into("<4Q", out, pi_lc_off + 24, new_pi_vm, new_pi_sz, new_pi_foff, new_pi_sz)
    nsects_pi = struct.unpack_from("<I", out, pi_lc_off + 64)[0]
    if nsects_pi >= 1:
        sp = pi_lc_off + 72
        struct.pack_into("<QQI", out, sp + 32, new_pi_vm, new_pi_sz, new_pi_foff)

    new_lc = struct.pack(
        "<II16sQQQQIIII",
        0x19,
        72,
        b"extra 1".ljust(16, b"\x00"),
        extra1_vm,
        extra1_sz,
        extra1_foff,
        extra1_sz,
        7,
        7,
        0,
        0,
    )
    if not all(b == 0 for b in out[lc_end : lc_end + 72]):
        raise RuntimeError("No header padding space for extra 1 LC_SEGMENT_64")
    out[lc_end : lc_end + 72] = new_lc
    struct.pack_into("<2I", out, 16, ncmds + 1, sizeofcmds + 72)

    os.makedirs(os.path.dirname(os.path.abspath(out_raw)), exist_ok=True)
    with open(out_raw, "wb") as f:
        f.write(out)

    if out_im4p:
        os.makedirs(os.path.dirname(os.path.abspath(out_im4p)), exist_ok=True)
        import pyimg4
        im4p = pyimg4.IM4P(fourcc="krnl", description="yigitzra1n-a10-qc-18.7.12", payload=bytes(out))
        im4p.payload.compress(pyimg4.Compression.LZSS)
        with open(out_im4p, "wb") as f:
            f.write(im4p.output())

    return {
        "extra1_vm": extra1_vm,
        "extra1_sz": extra1_sz,
        "total_size": len(out),
        "kaslr_added": len(new_kaslr_offs),
        "resolved": resolved_counts,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kc18", required=True)
    ap.add_argument("--kc17", required=True)
    ap.add_argument("--out-raw", required=True)
    ap.add_argument("--out-im4p", default="")
    args = ap.parse_args()
    res = relink_qc_kernel(args.kc18, args.kc17, args.out_raw, args.out_im4p or None)
    print(
        f"[+] Built Qualcomm A10 kernelcache dynamically (zero JSON): "
        f"extra1={res['extra1_vm']:#x}+{res['extra1_sz']:#x}, "
        f"kaslr+={res['kaslr_added']}, resolved={res['resolved']}, size={res['total_size']:#x}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

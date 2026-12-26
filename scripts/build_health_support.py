#!/usr/bin/env python3
"""General ARM64 dyld_shared_cache -> standalone relinked Mach-O dylib extractor."""
from __future__ import annotations
import argparse
import glob
import os
import platform
import shutil
import struct
import subprocess
import plistlib
import tarfile
import tempfile
import zipfile
import sys
from pathlib import Path

PAGE_SIZE = 0x4000
SEG_ALIGN = 0x4000

def align_up(v: int, a: int) -> int:
    return (v + a - 1) & ~(a - 1)

def uleb(buf: bytes, pos: int) -> tuple[int, int]:
    val, shift = 0, 0
    while True:
        b = buf[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            break
        shift += 7
    return val, pos

def enc_uleb(v: int) -> bytes:
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)

def dec_adrp_page(pc: int, insn: int) -> int:
    imm = (((insn >> 5) & 0x7FFFF) << 2) | ((insn >> 29) & 0x3)
    if imm & (1 << 20):
        imm -= (1 << 21)
    return (pc & ~0xFFF) + (imm << 12)

def enc_adrp(rd: int, pc: int, target_page: int) -> int:
    delta_pages = (target_page - (pc & ~0xFFF)) >> 12
    assert -(1 << 20) <= delta_pages < (1 << 20), f"ADRP out of range: {delta_pages}"
    imm = delta_pages & 0x1FFFFF
    immlo = imm & 0x3
    immhi = (imm >> 2) & 0x7FFFF
    return 0x90000000 | (immlo << 29) | (immhi << 5) | rd

def enc_add_imm12(rd: int, rn: int, imm12: int) -> int:
    assert 0 <= imm12 < 0x1000
    return 0x91000000 | (imm12 << 10) | (rn << 5) | rd

def enc_ldr_u64(rt: int, rn: int, byte_off: int) -> int:
    assert byte_off % 8 == 0 and 0 <= byte_off // 8 < 0x1000
    return 0xF9400000 | ((byte_off // 8) << 10) | (rn << 5) | rt

def enc_bl(pc: int, target: int) -> int:
    diff = target - pc
    assert diff % 4 == 0 and -(1 << 27) <= diff < (1 << 27), f"BL out of range: {hex(diff)}"
    return 0x94000000 | ((diff >> 2) & 0x3FFFFFF)

def enc_b(pc: int, target: int) -> int:
    diff = target - pc
    assert diff % 4 == 0 and -(1 << 27) <= diff < (1 << 27), f"B out of range: {hex(diff)}"
    return 0x14000000 | ((diff >> 2) & 0x3FFFFFF)

class DSCContext:
    def __init__(self, cdir: str, load_slides: bool = True):
        self.cdir = cdir
        self.files = sorted(
            fp for fp in glob.glob(os.path.join(cdir, "dyld_shared_cache_arm64*"))
            if not fp.endswith(".symbols")
        )
        self.fhs = {}
        self.vm_r = []
        self.le_f = []
        self.slide_maps = []
        for fp in self.files:
            fh = open(fp, "rb")
            self.fhs[fp] = fh
            h = fh.read(512)
            if not h.startswith(b"dyld_v1"):
                continue
            mo, mc = struct.unpack_from("<II", h, 0x10)
            fh.seek(mo)
            for _ in range(mc):
                a, sz, fo, _, _ = struct.unpack("<QQQII", fh.read(32))
                self.vm_r.append((a, a + sz, fo, fp))
                if "dyldlinkedit" in fp:
                    self.le_f.append((a, a + sz, fo, fp))
            if load_slides:
                mws_off, mws_cnt = struct.unpack_from("<II", h, 0x138)
                fh.seek(mws_off)
                for _ in range(mws_cnt):
                    addr, sz, foff, sioff, sisz, flags, maxp, initp = struct.unpack("<QQQQQQII", fh.read(56))
                    if sisz >= 40:
                        self.slide_maps.append((addr, addr + sz, foff, sioff, sisz, fp))
        self.vm_r.sort()

        mc_path = os.path.join(cdir, "dyld_shared_cache_arm64")
        fh = self.fhs[mc_path]
        fh.seek(0)
        h = fh.read(512)
        io, ic = struct.unpack_from("<II", h, 0x1C0)
        fh.seek(io)
        raw = fh.read(ic * 32)
        self.imgs: dict[str, int] = {}
        for i in range(ic):
            a, _mt, _ino, po, _pad = struct.unpack_from("<QQQII", raw, i * 32)
            fh.seek(po)
            s = b""
            while True:
                c = fh.read(64)
                nul = c.find(b"\x00")
                if nul != -1:
                    s += c[:nul]
                    break
                s += c
            self.imgs[s.decode("utf-8", "ignore")] = a

        self.addr_to_sym: dict[int, tuple[str, str]] = {}
        self.img_exports: dict[str, set[str]] = {}
        self.img_reexports: dict[str, list[str]] = {}
        for dp, base in self.imgs.items():
            dh = self.rvm(base, 32768)
            if len(dh) < 32:
                continue
            nc = struct.unpack_from("<I", dh, 16)[0]
            doff = 32
            le_vm = 0
            to = ts = 0
            reex = []
            for _ in range(nc):
                if doff + 8 > len(dh):
                    break
                c, cs = struct.unpack_from("<II", dh, doff)
                if c == 0x19 and dh[doff + 8 : doff + 24].split(b"\x00")[0] == b"__LINKEDIT":
                    le_vm = struct.unpack_from("<Q", dh, doff + 24)[0]
                elif c == 0x80000033:
                    to, ts = struct.unpack_from("<II", dh, doff + 8)
                elif c == 0x8000001F:
                    so = struct.unpack_from("<I", dh, doff + 8)[0]
                    reex.append(dh[doff + so : dh.find(b"\x00", doff + so)].decode("utf-8", "ignore"))
                doff += cs
            self.img_reexports[dp] = reex
            sset = set()
            if ts > 0:
                trie = self.rlinkedit(le_vm, to, ts)
                if trie:
                    def walk(pos, pref):
                        tsz, p = uleb(trie, pos)
                        if tsz > 0:
                            fl, p2 = uleb(trie, p)
                            sset.add(pref)
                            if not (fl & 0x08):
                                a, _ = uleb(trie, p2)
                                if (base + a) not in self.addr_to_sym:
                                    self.addr_to_sym[base + a] = (dp, pref)
                        cp = p + tsz
                        nch = trie[cp]
                        cp += 1
                        for _ in range(nch):
                            z = trie.find(b"\x00", cp)
                            edge = trie[cp:z].decode("utf-8", "ignore")
                            o2, cp = uleb(trie, z + 1)
                            walk(o2, pref + edge)
                    walk(0, "")
            self.img_exports[dp] = sset

        # Resolve ObjC relative method selector base, shared selector pool end & Protocol class address
        self.sel_base = 0
        self.sel_pool_end = 0
        self.protocol_cls_va = 0
        self.empty_cache_va = 0
        if "/usr/lib/libobjc.A.dylib" in self.imgs:
            libobjc = self.imgs["/usr/lib/libobjc.A.dylib"]
            lh = self.rvm(libobjc, 16384)
            nc = struct.unpack_from("<I", lh, 16)[0]
            off = 32
            for _ in range(nc):
                c, cs = struct.unpack_from("<II", lh, off)
                if c == 0x19:
                    ns = struct.unpack_from("<I", lh, off + 64)[0]
                    so = off + 72
                    for _s in range(ns):
                        secn = lh[so : so + 16].split(b"\x00")[0].decode("utf-8", "ignore")
                        sa, _ssz = struct.unpack_from("<QQ", lh, so + 32)
                        if secn == "__objc_opt_ro":
                            opt_raw = self.rvm(sa, 64)
                            rel_off = struct.unpack_from("<q", opt_raw, 40)[0]
                            self.sel_base = sa + rel_off
                        so += 80
                off += cs
            if self.sel_base:
                higher = [va for va in self.imgs.values() if va > self.sel_base]
                self.sel_pool_end = min(higher) if higher else (self.sel_base + 0x05000000)
            for va, (dp, sym) in self.addr_to_sym.items():
                if dp == "/usr/lib/libobjc.A.dylib":
                    if sym == "_OBJC_CLASS_$_Protocol":
                        self.protocol_cls_va = va
                    elif sym == "__objc_empty_cache":
                        self.empty_cache_va = va

    def is_shared_sel_addr(self, va: int) -> bool:
        return self.sel_base != 0 and (self.sel_base & ~0xFFF) <= va < self.sel_pool_end

    def rvm(self, va: int, ln: int) -> bytes:
        for s, e, fo, fp in self.vm_r:
            if s <= va < e:
                fh = self.fhs[fp]
                fh.seek(fo + (va - s))
                return fh.read(ln)
        return b""

    def rlinkedit(self, le_vm: int, file_off: int, ln: int) -> bytes:
        for s, e, fo, fp in self.le_f:
            if s <= le_vm < e:
                fh = self.fhs[fp]
                fh.seek(file_off)
                return fh.read(ln)
        return b""

    def read_cstr(self, va: int, max_len: int = 512) -> bytes:
        b = self.rvm(va, max_len)
        z = b.find(b"\x00")
        return b[:z] if z != -1 else b

    def has_sym_recursive(self, dp: str, sym: str, seen=None) -> bool:
        if seen is None:
            seen = set()
        if dp in seen:
            return False
        seen.add(dp)
        if sym in self.img_exports.get(dp, ()):
            return True
        for r in self.img_reexports.get(dp, ()):
            if self.has_sym_recursive(r, sym, seen):
                return True
        return False

    def get_slid_ptrs(self, seg_va: int, seg_sz: int) -> list[tuple[int, int, int]]:
        res = []
        for m_s, m_e, m_foff, sioff, sisz, fp in self.slide_maps:
            if not (m_s <= seg_va < m_e):
                continue
            fh = self.fhs[fp]
            fh.seek(sioff)
            ver, ps, pso, psc, peo, pec, dmask, vadd = struct.unpack("<IIIIIIQQ", fh.read(40))
            assert ver == 2, f"Unsupported slide_info version {ver}"
            val_mask = (~dmask) & 0xFFFFFFFFFFFFFFFF
            dshift = (dmask & -dmask).bit_length() - 1
            fh.seek(sioff + pso)
            starts = struct.unpack(f"<{psc}H", fh.read(psc * 2))
            fh.seek(sioff + peo)
            extras = struct.unpack(f"<{pec}H", fh.read(pec * 2)) if pec else ()
            p0 = (seg_va - m_s) // ps
            p1 = (seg_va + seg_sz - 1 - m_s) // ps
            for pi in range(p0, min(p1 + 1, psc)):
                st = starts[pi]
                if st == 0xFFFF or (st & 0x4000):
                    continue
                chains = []
                if st & 0x8000:
                    idx = st & 0x3FFF
                    while True:
                        e = extras[idx]
                        chains.append((e & 0x7FFF) * 4)
                        if e & 0x8000:
                            break
                        idx += 1
                else:
                    chains.append(st * 4)
                page_va = m_s + pi * ps
                fh.seek(m_foff + pi * ps)
                pbuf = fh.read(ps)
                for off in chains:
                    while True:
                        raw = struct.unpack_from("<Q", pbuf, off)[0]
                        va = page_va + off
                        if seg_va <= va < seg_va + seg_sz:
                            tgt = (raw & val_mask) + vadd
                            res.append((va, raw, tgt))
                        delta = ((raw & dmask) >> dshift) * 4
                        if delta == 0:
                            break
                        off += delta
        return res

    def resolve_branch_target(self, va: int) -> tuple[str, str] | None:
        cur = va
        for _ in range(4):
            if cur in self.addr_to_sym:
                return self.addr_to_sym[cur]
            code = self.rvm(cur, 12)
            if len(code) < 4:
                return None
            i0 = struct.unpack_from("<I", code, 0)[0]
            # Direct B imm26
            if (i0 & 0xFC000000) == 0x14000000:
                imm26 = i0 & 0x3FFFFFF
                if imm26 & (1 << 25):
                    imm26 -= (1 << 26)
                cur = cur + (imm26 << 2)
                continue
            # ADRP x16/x17 + ADD/LDR + BR
            if len(code) >= 12 and (i0 & 0x9F000000) == 0x90000000:
                i1, i2 = struct.unpack_from("<2I", code, 4)
                rd0 = i0 & 0x1F
                page = dec_adrp_page(cur, i0)
                if (i1 & 0xFF800000) == 0x91000000 and ((i1 >> 5) & 0x1F) == rd0:
                    off12 = (i1 >> 10) & 0xFFF
                    cur = page + off12
                    continue
                if (i1 & 0xFFC00000) == 0xF9400000 and ((i1 >> 5) & 0x1F) == rd0:
                    off12 = ((i1 >> 10) & 0xFFF) * 8
                    ptr = struct.unpack("<Q", self.rvm(page + off12, 8))[0] & 0x3FFFFFFFF
                    cur = ptr
                    continue
            break
        return self.addr_to_sym.get(cur)

def build_export_trie(symbols: list[tuple[str, int, int]]) -> bytes:
    root = {"children": {}, "term": None}
    for name, flags, addr in symbols:
        node = root
        for ch in name.encode("utf-8"):
            b = bytes([ch])
            if b not in node["children"]:
                node["children"][b] = {"children": {}, "term": None}
            node = node["children"][b]
        node["term"] = (flags, addr)

    def compress(node):
        new_ch = {}
        for edge, child in node["children"].items():
            while child["term"] is None and len(child["children"]) == 1:
                e2, c2 = next(iter(child["children"].items()))
                edge += e2
                child = c2
            compress(child)
            new_ch[edge] = child
        node["children"] = new_ch

    compress(root)
    nodes = []

    def collect(n):
        nodes.append(n)
        n["off"] = 0
        for e in sorted(n["children"].keys()):
            collect(n["children"][e])

    collect(root)

    def serialize_node(n):
        if n["term"] is not None:
            fl, ad = n["term"]
            tbytes = enc_uleb(fl) + enc_uleb(ad)
            out = bytearray(enc_uleb(len(tbytes)) + tbytes)
        else:
            out = bytearray(b"\x00")
        out.append(len(n["children"]))
        for edge in sorted(n["children"].keys()):
            out.extend(edge)
            out.append(0)
            out.extend(enc_uleb(n["children"][edge]["off"]))
        return bytes(out)

    for _ in range(32):
        changed = False
        cur = 0
        for n in nodes:
            if n["off"] != cur:
                n["off"] = cur
                changed = True
            cur += len(serialize_node(n))
        if not changed:
            break

    buf = bytearray()
    for n in nodes:
        buf.extend(serialize_node(n))
    while len(buf) % 8 != 0:
        buf.append(0)
    return bytes(buf)

def build_rebase_opcodes(offsets_by_seg: list[tuple[int, int]]) -> bytes:
    out = bytearray([0x11])  # SET_TYPE_POINTER
    by_seg: dict[int, list[int]] = {}
    for seg_idx, soff in set(offsets_by_seg):
        by_seg.setdefault(seg_idx, []).append(soff)
    for seg_idx in sorted(by_seg):
        offs = sorted(by_seg[seg_idx])
        i = 0
        while i < len(offs):
            start = offs[i]
            cnt = 1
            while i + cnt < len(offs) and offs[i + cnt] == start + cnt * 8:
                cnt += 1
            out.append(0x20 | seg_idx)
            out.extend(enc_uleb(start))
            if cnt < 16:
                out.append(0x50 | cnt)
            else:
                out.append(0x60)
                out.extend(enc_uleb(cnt))
            i += cnt
    out.append(0x00)
    while len(out) % 8 != 0:
        out.append(0x00)
    return bytes(out)

def enc_sleb(v: int) -> bytes:
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        if (v == 0 and (b & 0x40) == 0) or (v == -1 and (b & 0x40) != 0):
            out.append(b)
            break
        out.append(b | 0x80)
    return bytes(out)

def build_bind_opcodes(binds: list[tuple]) -> bytes:
    if not binds:
        return b""
    out = bytearray()
    cur_ord = -1
    cur_sym = None
    cur_weak = None
    cur_addend = 0
    cur_seg = -1
    cur_off = -1
    norm = [(b[0], b[1], b[2], b[3], b[4], b[5] if len(b) > 5 else 0) for b in binds]
    for seg_idx, soff, ord_idx, sym_name, is_weak, addend in sorted(norm, key=lambda x: (x[2], x[3], x[4], x[5], x[0], x[1])):
        if ord_idx != cur_ord:
            if ord_idx < 16:
                out.append(0x10 | ord_idx)
            else:
                out.append(0x20)
                out.extend(enc_uleb(ord_idx))
            cur_ord = ord_idx
        if sym_name != cur_sym or is_weak != cur_weak:
            out.append(0x40 | (0x01 if is_weak else 0x00))
            out.extend(sym_name.encode("utf-8") + b"\x00")
            out.append(0x51)  # SET_TYPE_POINTER
            cur_sym = sym_name
            cur_weak = is_weak
        if addend != cur_addend:
            out.append(0x60)  # BIND_OPCODE_SET_ADDEND_SLEB
            out.extend(enc_sleb(addend))
            cur_addend = addend
        if seg_idx != cur_seg or soff != cur_off:
            out.append(0x70 | seg_idx)
            out.extend(enc_uleb(soff))
            cur_seg = seg_idx
            cur_off = soff
        out.append(0x90)  # DO_BIND
        cur_off += 8
    out.append(0x00)
    while len(out) % 8 != 0:
        out.append(0x00)
    return bytes(out)

def is_printable_cstr(b: bytes) -> bool:
    return len(b) >= 1 and all(32 <= ch < 127 or ch in (9, 10, 13) for ch in b)

def extract_dylib(
    ip8: DSCContext,
    ipad: DSCContext,
    dp: str,
    out_path: str,
    extracted_set: set[str],
) -> None:
    base = ip8.imgs[dp]
    hdr_probe = ip8.rvm(base, 65536)
    magic, cputype, cpusub, filetype, ncmds, sizeofcmds, hdr_flags, _ = struct.unpack_from("<8I", hdr_probe, 0)
    assert magic == 0xFEEDFACF

    segs = []  # ordered non-LINKEDIT segments: (name, old_va, old_sz, old_fsize, maxp, initp, sflags, sections)
    dylibs = []  # (cmd, name, cv, cmpv)
    reexports = []  # (cmd, name, cv, cmpv)
    id_dylib = (0x0D, dp, 0x00010000, 0x00010000)
    le_vm = 0
    fs_do = fs_ds = 0
    exp_to = exp_ts = 0
    uuid_bytes = b""
    build_ver = b""
    src_ver = b""
    other_cmds = []

    off = 32
    for _ in range(ncmds):
        cmd, cs = struct.unpack_from("<II", hdr_probe, off)
        if cmd == 0x19:
            sn = hdr_probe[off + 8 : off + 24].split(b"\x00")[0].decode("utf-8", "ignore")
            va, vsz, foff, fsz, maxp, initp, nsects, sfl = struct.unpack_from("<QQQQIIII", hdr_probe, off + 24)
            if sn == "__LINKEDIT":
                le_vm = va
            else:
                sects = []
                so = off + 72
                for _s in range(nsects):
                    secn = hdr_probe[so : so + 16].split(b"\x00")[0].decode("utf-8", "ignore")
                    segn = hdr_probe[so + 16 : so + 32].split(b"\x00")[0].decode("utf-8", "ignore")
                    sa, ssz, soff_f, align, reloff, nreloc, secfl, r1, r2, r3 = struct.unpack_from("<QQIIIIIIII", hdr_probe, so + 32)
                    sects.append({
                        "sectname": secn, "segname": segn, "old_addr": sa, "size": ssz,
                        "old_off": soff_f, "align": align, "flags": secfl, "r1": r1, "r2": r2, "r3": r3,
                    })
                    so += 80
                segs.append({
                    "name": sn, "old_va": va, "old_sz": vsz, "old_fsize": fsz,
                    "maxp": maxp, "initp": initp, "flags": sfl, "sects": sects,
                })
        elif cmd == 0x0D:
            so, _ts, cv, cmpv = struct.unpack_from("<IIII", hdr_probe, off + 8)
            nm = hdr_probe[off + so : hdr_probe.find(b"\x00", off + so)].decode("utf-8", "ignore")
            id_dylib = (cmd, nm, cv, cmpv)
        elif cmd in (0x0C, 0x80000018, 0x80000023):
            so, _ts, cv, cmpv = struct.unpack_from("<IIII", hdr_probe, off + 8)
            nm = hdr_probe[off + so : hdr_probe.find(b"\x00", off + so)].decode("utf-8", "ignore")
            dylibs.append((cmd, nm, cv, cmpv))
        elif cmd == 0x8000001F:
            so, _ts, cv, cmpv = struct.unpack_from("<IIII", hdr_probe, off + 8)
            nm = hdr_probe[off + so : hdr_probe.find(b"\x00", off + so)].decode("utf-8", "ignore")
            reexports.append((cmd, nm, cv, cmpv))
            dylibs.append((cmd, nm, cv, cmpv))
        elif cmd == 0x26:
            fs_do, fs_ds = struct.unpack_from("<II", hdr_probe, off + 8)
        elif cmd == 0x80000033:
            exp_to, exp_ts = struct.unpack_from("<II", hdr_probe, off + 8)
        elif cmd == 0x1B:
            uuid_bytes = hdr_probe[off + 8 : off + 24]
        elif cmd == 0x32:
            build_ver = hdr_probe[off : off + cs]
        elif cmd == 0x2A:
            src_ver = hdr_probe[off : off + cs]
        elif cmd in (0x24, 0x25, 0x2F, 0x30):
            other_cmds.append(hdr_probe[off : off + cs])
        off += cs

    assert segs[0]["name"] == "__TEXT"
    text_seg = segs[0]
    first_sect_off = min(s["old_addr"] - text_seg["old_va"] for s in text_seg["sects"])

    # Determine headroom needed:
    # We'll place __TEXT first (with generous dynamic extension, then trim & layout DATA segments AFTER scanning!)
    # Wait: __TEXT code rewrites need DATA segment addresses! So compute exact/safe __TEXT size first:
    # Estimate: original __TEXT + max extra strings + max extra stubs.
    # Let's reserve generous __TEXT padding: align_up(old_text_sz + max(0x40000, old_text_sz // 2), SEG_ALIGN)
    text_extra_reserve = align_up(max(0x40000, text_seg["old_sz"] // 2), SEG_ALIGN)
    text_new_vmsize = align_up(text_seg["old_sz"], SEG_ALIGN) + text_extra_reserve

    # Layout segments with preserved 16KB page-offset!
    cur_va = 0
    for idx, seg in enumerate(segs):
        seg["idx"] = idx
        if idx == 0:
            seg["old_page_base"] = seg["old_va"]
            seg["new_va"] = 0
            seg["new_vmsize"] = text_new_vmsize
            seg["buf"] = bytearray(text_new_vmsize)
            raw_t = ip8.rvm(seg["old_va"], seg["old_sz"])
            seg["buf"][:len(raw_t)] = raw_t
            seg["buf"][:first_sect_off] = b"\x00" * first_sect_off
            cur_va = text_new_vmsize
        else:
            old_pb = seg["old_va"] & ~(SEG_ALIGN - 1)
            inner = seg["old_va"] - old_pb
            # Reserve extra room at end of __DATA_CONST (for __got_ext + __objc_bigml + __mod_init_func) and __DATA (for __objc_protoclone + __selrefs_ext)
            extra = 0
            if seg["name"] == "__DATA_CONST":
                extra = align_up(max(0x60000, seg["old_sz"] * 3), SEG_ALIGN)
            elif seg["name"] == "__DATA":
                extra = align_up(max(0x60000, seg["old_sz"] * 2 + 0x40000), SEG_ALIGN)
            orig_span = align_up(inner + seg["old_sz"], SEG_ALIGN)
            seg["old_page_base"] = old_pb
            seg["new_va"] = cur_va
            seg["orig_end_in_buf"] = inner + seg["old_sz"]
            seg["new_vmsize"] = orig_span + extra
            seg["buf"] = bytearray(seg["new_vmsize"])
            # Copy initialized data (zero-fill __bss/__common)
            raw_d = ip8.rvm(seg["old_va"], seg["old_sz"])
            seg["buf"][inner : inner + len(raw_d)] = raw_d
            # Zero out S_ZEROFILL sections cleanly
            for sc in seg["sects"]:
                if (sc["flags"] & 0xFF) == 0x01:
                    so = sc["old_addr"] - old_pb
                    seg["buf"][so : so + sc["size"]] = b"\x00" * sc["size"]
            cur_va += seg["new_vmsize"]

    seg_by_name = {s["name"]: s for s in segs}
    dc_seg = seg_by_name.get("__DATA_CONST")
    da_seg = seg_by_name.get("__DATA")
    if dc_seg is None:
        # Ensure we have a writable const segment for __got_ext
        dc_seg = {
            "name": "__DATA_CONST", "idx": len(segs), "old_va": 0, "old_sz": 0,
            "old_page_base": 0, "new_va": cur_va, "orig_end_in_buf": 0,
            "new_vmsize": 0x40000, "buf": bytearray(0x40000),
            "maxp": 3, "initp": 3, "flags": 0, "sects": [],
        }
        segs.append(dc_seg)
        seg_by_name["__DATA_CONST"] = dc_seg
        cur_va += dc_seg["new_vmsize"]
    if da_seg is None:
        da_seg = {
            "name": "__DATA", "idx": len(segs), "old_va": 0, "old_sz": 0,
            "old_page_base": 0, "new_va": cur_va, "orig_end_in_buf": 0,
            "new_vmsize": 0x20000, "buf": bytearray(0x20000),
            "maxp": 3, "initp": 3, "flags": 0, "sects": [],
        }
        segs.append(da_seg)
        seg_by_name["__DATA"] = da_seg
        cur_va += da_seg["new_vmsize"]

    def map_old_va(va: int) -> int | None:
        for s in segs:
            if s["old_sz"] > 0 and s["old_va"] <= va < s["old_va"] + s["old_sz"]:
                return s["new_va"] + (va - s["old_page_base"])
        return None

    def map_old_va_inclusive(va: int) -> int | None:
        for s in segs:
            if s["old_sz"] > 0 and s["old_va"] <= va <= s["old_va"] + s["old_sz"]:
                return s["new_va"] + (va - s["old_page_base"])
        return None

    def map_old_page(pg: int) -> int | None:
        for s in segs:
            if s["old_sz"] == 0:
                continue
            p0 = s["old_va"] & ~0xFFF
            p1 = (s["old_va"] + s["old_sz"] - 1) & ~0xFFF
            if p0 <= pg <= p1:
                return s["new_va"] + (pg - s["old_page_base"])
        return None

    def find_seg_for_old_va(va: int):
        for s in segs:
            if s["old_sz"] > 0 and s["old_va"] <= va < s["old_va"] + s["old_sz"]:
                return s
        return None

    def find_sect(seg_name: str, sect_name: str):
        s = seg_by_name.get(seg_name)
        if not s:
            return None
        for sc in s["sects"]:
            if sc["sectname"] == sect_name:
                return sc
        return None

    def has_sym_target(lib_dp: str, sym: str) -> bool:
        if lib_dp in extracted_set:
            return ip8.has_sym_recursive(lib_dp, sym)
        return ipad.has_sym_recursive(lib_dp, sym)

    def find_or_add_ordinal(orig_dp: str, sym: str) -> tuple[int, bool]:
        # 1. Exact library match in current dylibs
        for idx, (cmd, nm, _, _) in enumerate(dylibs, 1):
            if nm == orig_dp and has_sym_target(nm, sym):
                return idx, (cmd == 0x80000018)
        # 2. Any existing dylib that exports/reexports sym
        for idx, (cmd, nm, _, _) in enumerate(dylibs, 1):
            if has_sym_target(nm, sym):
                return idx, (cmd == 0x80000018)
        # 3. Dynamically add orig_dp if available on target (or extracted_set)
        if has_sym_target(orig_dp, sym):
            dylibs.append((0x0C, orig_dp, 0x00010000, 0x00010000))
            return len(dylibs), False
        # 4. Search all iPad cache images (in case symbol moved between umbrella libs)
        for cand_dp in ipad.imgs:
            if ipad.has_sym_recursive(cand_dp, sym):
                for idx, (cmd, nm, _, _) in enumerate(dylibs, 1):
                    if nm == cand_dp:
                        return idx, (cmd == 0x80000018)
                dylibs.append((0x0C, cand_dp, 0x00010000, 0x00010000))
                return len(dylibs), False
        raise RuntimeError(f"[{os.path.basename(dp)}] Cannot resolve symbol {orig_dp}:{sym} on target")

    rebases: list[tuple[int, int]] = []
    binds: list[tuple[int, int, int, str, bool]] = []

    # Dynamic allocators inside __TEXT (first half strings, second half stubs), __DATA_CONST, __DATA
    str_region_start = align_up(text_seg["old_sz"], 16)
    stub_region_start = align_up(str_region_start + (text_extra_reserve // 2), 16)
    str_cursor = str_region_start
    str_va_map: dict[bytes, int] = {}

    def intern_str(s_bytes: bytes) -> int:
        nonlocal str_cursor
        if s_bytes not in str_va_map:
            need = len(s_bytes) + 1
            assert str_cursor + need <= stub_region_start, f"__TEXT str overflow in {dp}"
            str_va_map[s_bytes] = text_seg["new_va"] + str_cursor
            text_seg["buf"][str_cursor : str_cursor + len(s_bytes)] = s_bytes
            text_seg["buf"][str_cursor + len(s_bytes)] = 0
            str_cursor += need
        return str_va_map[s_bytes]

    dc_ext_cursor = align_up(dc_seg["orig_end_in_buf"], 16)
    dc_got_start = dc_ext_cursor
    sym_to_got_va: dict[tuple[str, str], int] = {}

    def alloc_dc(sz: int, align: int = 8) -> int:
        nonlocal dc_ext_cursor
        dc_ext_cursor = align_up(dc_ext_cursor, align)
        off_b = dc_ext_cursor
        dc_ext_cursor += sz
        assert dc_ext_cursor <= dc_seg["new_vmsize"], f"__DATA_CONST overflow in {dp}"
        return off_b

    def get_or_add_got_for_sym(orig_dp: str, sym: str) -> int:
        key = (orig_dp, sym)
        if key in sym_to_got_va:
            return sym_to_got_va[key]
        ord_idx, is_weak = find_or_add_ordinal(orig_dp, sym)
        slot_off = alloc_dc(8, 8)
        struct.pack_into("<Q", dc_seg["buf"], slot_off, 0)
        binds.append((dc_seg["idx"], slot_off, ord_idx, sym, is_weak))
        va = dc_seg["new_va"] + slot_off
        sym_to_got_va[key] = va
        return va

    def alloc_got_group(items: list[tuple[str, str]]) -> tuple[int, list[int]]:
        nonlocal dc_ext_cursor
        # Ensure all unique items in this group land on the SAME 4KB page!
        uniq = []
        for k in items:
            if k not in uniq:
                uniq.append(k)
        # If single item and already in sym_to_got_va, reuse!
        if len(uniq) == 1 and uniq[0] in sym_to_got_va:
            va = sym_to_got_va[uniq[0]]
            return va & ~0xFFF, [va & 0xFFF] * len(items)
        need = len(uniq) * 8
        assert need <= 0x1000
        dc_ext_cursor = align_up(dc_ext_cursor, 8)
        cur_pg_rem = 0x1000 - (dc_ext_cursor & 0xFFF)
        if need > cur_pg_rem:
            dc_ext_cursor = align_up(dc_ext_cursor, 0x1000)
        pg_va = (dc_seg["new_va"] + dc_ext_cursor) & ~0xFFF
        k_to_off = {}
        for orig_dp, sym in uniq:
            ord_idx, is_weak = find_or_add_ordinal(orig_dp, sym)
            slot_off = alloc_dc(8, 8)
            struct.pack_into("<Q", dc_seg["buf"], slot_off, 0)
            binds.append((dc_seg["idx"], slot_off, ord_idx, sym, is_weak))
            va = dc_seg["new_va"] + slot_off
            if (orig_dp, sym) not in sym_to_got_va:
                sym_to_got_va[(orig_dp, sym)] = va
            k_to_off[(orig_dp, sym)] = va & 0xFFF
        return pg_va, [k_to_off[k] for k in items]

    da_ext_cursor = align_up(da_seg["orig_end_in_buf"], 16)

    def alloc_da(sz: int, align: int = 8) -> int:
        nonlocal da_ext_cursor
        da_ext_cursor = align_up(da_ext_cursor, align)
        off_b = da_ext_cursor
        da_ext_cursor += sz
        assert da_ext_cursor <= da_seg["new_vmsize"], f"__DATA overflow in {dp}"
        return off_b

    # Dedicated region at end of __DATA for dynamic selrefs registered at load via __mod_init_func
    # We'll place proto clones first, then allocate selrefs_ext in 4KB-safe blocks starting after proto clones!
    selrefs_ext_start_off: int | None = None
    selrefs_ext_end_off: int = 0
    selrefs_ext_slots: dict[bytes, int] = {}

    def alloc_selref_group(sels: list[bytes]) -> tuple[int, list[int]]:
        nonlocal selrefs_ext_start_off, selrefs_ext_end_off, da_ext_cursor
        uniq = []
        for s in sels:
            if s not in uniq:
                uniq.append(s)
        # Single selector already in __objc_selrefs (libobjc fixed up) -> reuse directly!
        if len(uniq) == 1 and uniq[0] in sel_str_to_selref_va:
            va = sel_str_to_selref_va[uniq[0]]
            return va & ~0xFFF, [va & 0xFFF] * len(sels)
        if len(uniq) == 1 and uniq[0] in selrefs_ext_slots:
            va = selrefs_ext_slots[uniq[0]]
            return va & ~0xFFF, [va & 0xFFF] * len(sels)
        need = len(uniq) * 8
        assert need <= 0x1000
        da_ext_cursor = align_up(da_ext_cursor, 8)
        if selrefs_ext_start_off is None:
            da_ext_cursor = align_up(da_ext_cursor, 0x1000)
            selrefs_ext_start_off = da_ext_cursor
        cur_pg_rem = 0x1000 - (da_ext_cursor & 0xFFF)
        if need > cur_pg_rem:
            da_ext_cursor = align_up(da_ext_cursor, 0x1000)
        pg_va = (da_seg["new_va"] + da_ext_cursor) & ~0xFFF
        s_to_off = {}
        for s in uniq:
            sva = intern_str(s)
            slot_off = alloc_da(8, 8)
            struct.pack_into("<Q", da_seg["buf"], slot_off, sva)
            rebases.append((da_seg["idx"], slot_off))
            va = da_seg["new_va"] + slot_off
            if s not in selrefs_ext_slots:
                selrefs_ext_slots[s] = va
            s_to_off[s] = va & 0xFFF
        selrefs_ext_end_off = da_ext_cursor
        return pg_va, [s_to_off[s] for s in sels]

    # Convert __TEXT,__objc_methlist (shared-cache small method lists) into standalone big method lists in __DATA_CONST!
    old_ml_to_new_va: dict[int, int] = {}
    ml_sect = find_sect("__TEXT", "__objc_methlist")
    if ml_sect and ml_sect["size"] > 0:
        ml_va = ml_sect["old_addr"]
        ml_end = ml_va + ml_sect["size"]
        pos = ml_va
        while pos + 8 <= ml_end:
            raw_hdr = ip8.rvm(pos, 8)
            ef, cnt = struct.unpack("<II", raw_hdr)
            is_small = (ef & 0x80000000) != 0
            is_direct_sel = (ef & 0x40000000) != 0
            entsize = ef & 0xFFFC
            if not is_small or entsize != 12 or cnt == 0 or cnt > 100000 or pos + 8 + cnt * entsize > ml_end:
                # Could be padding/alignment
                pos = align_up(pos + 4, 4)
                continue
            # Build standalone big method_list_t (entsize=24, flags=0)
            new_ml_off = alloc_dc(8 + cnt * 24, 8)
            new_ml_va = dc_seg["new_va"] + new_ml_off
            old_ml_to_new_va[pos] = new_ml_va
            struct.pack_into("<II", dc_seg["buf"], new_ml_off, 24, cnt)
            entries_raw = ip8.rvm(pos + 8, cnt * entsize)
            for k in range(cnt):
                e_va = pos + 8 + k * entsize
                n_o, t_o, i_o = struct.unpack_from("<iii", entries_raw, k * entsize)
                if is_direct_sel:
                    sel_str = ip8.read_cstr(ip8.sel_base + n_o)
                else:
                    selref_va = e_va + n_o
                    sel_ptr = struct.unpack("<Q", ip8.rvm(selref_va, 8))[0] & 0x3FFFFFFFF
                    sel_str = ip8.read_cstr(sel_ptr)
                new_sel_va = intern_str(sel_str)

                types_old_va = (e_va + 4) + t_o
                new_types_va = map_old_va(types_old_va)
                if new_types_va is None:
                    new_types_va = intern_str(ip8.read_cstr(types_old_va))

                imp_old_va = (e_va + 8) + i_o
                new_imp_va = map_old_va(imp_old_va)
                ent_off = new_ml_off + 8 + k * 24
                struct.pack_into("<Q", dc_seg["buf"], ent_off, new_sel_va)
                rebases.append((dc_seg["idx"], ent_off))
                struct.pack_into("<Q", dc_seg["buf"], ent_off + 8, new_types_va)
                rebases.append((dc_seg["idx"], ent_off + 8))
                if new_imp_va is not None:
                    struct.pack_into("<Q", dc_seg["buf"], ent_off + 16, new_imp_va)
                    rebases.append((dc_seg["idx"], ent_off + 16))
                else:
                    # External IMP (rare, e.g. inherited stub) -> bind!
                    sym_info = ip8.resolve_branch_target(imp_old_va)
                    assert sym_info is not None, f"Unresolved external IMP {hex(imp_old_va)} in {dp}"
                    ord_idx, is_weak = find_or_add_ordinal(sym_info[0], sym_info[1])
                    struct.pack_into("<Q", dc_seg["buf"], ent_off + 16, 0)
                    binds.append((dc_seg["idx"], ent_off + 16, ord_idx, sym_info[1], is_weak))
            pos = align_up(pos + 8 + cnt * entsize, 4)

    # Also collect all ObjC class_t addresses (in __DATA,__objc_data and __DATA_DIRTY,__objc_data)
    # so we know which slots at +0x10 are class_t.cache pointers (to reset to _objc_empty_cache)
    objc_class_cache_vas: set[int] = set()
    for sn in ("__DATA", "__DATA_DIRTY"):
        sc = find_sect(sn, "__objc_data")
        if not sc:
            continue
        # Walk __objc_classlist to find exact class_t & metaclass_t addresses!
    cl_sect = find_sect("__DATA_CONST", "__objc_classlist")
    if cl_sect and cl_sect["size"] > 0:
        for i in range(0, cl_sect["size"], 8):
            c_va = struct.unpack("<Q", ip8.rvm(cl_sect["old_addr"] + i, 8))[0] & 0x3FFFFFFFF
            if find_seg_for_old_va(c_va):
                objc_class_cache_vas.add(c_va + 0x10)
                meta_va = struct.unpack("<Q", ip8.rvm(c_va, 8))[0] & 0x3FFFFFFFF
                if find_seg_for_old_va(meta_va):
                    objc_class_cache_vas.add(meta_va + 0x10)
    # Also scan __objc_data sections for any Swift/ObjC class_t (40-byte records where +0x10 is a slid ptr to outside self)
    # Handled cleanly below when checking unk pointers!

    # Index dylib's own local protocols from __objc_protolist so shared protorefs reuse them directly!
    local_proto_by_name: dict[bytes, int] = {}
    orig_protolist_vas: list[int] = []
    pl_sect = find_sect("__DATA_CONST", "__objc_protolist") or find_sect("__DATA", "__objc_protolist")
    if pl_sect and pl_sect["size"] >= 8:
        for i in range(0, pl_sect["size"], 8):
            p_old = struct.unpack("<Q", ip8.rvm(pl_sect["old_addr"] + i, 8))[0] & 0x3FFFFFFFF
            p_local = map_old_va(p_old)
            if p_local is not None:
                q1 = struct.unpack("<Q", ip8.rvm(p_old + 8, 8))[0] & 0x3FFFFFFFF
                nm = ip8.read_cstr(q1)
                if nm and nm not in local_proto_by_name:
                    local_proto_by_name[nm] = p_local
                orig_protolist_vas.append(p_local)

    # Full protocol cloner for shared-cache canonical protocol_t (reuses local protocols; new clones added to __objc_protolist)
    proto_clone_map: dict[int, int] = {}
    cloned_proto_vas: list[int] = []

    def clone_proto_method_list(old_ml_va: int) -> tuple[int, int]:
        if old_ml_va == 0:
            return 0, 0
        raw_h = ip8.rvm(old_ml_va, 8)
        if len(raw_h) < 8:
            return 0, 0
        ef, cnt = struct.unpack("<II", raw_h)
        if cnt == 0 or cnt > 4096:
            return 0, 0
        is_small = (ef & 0x80000000) != 0
        is_direct_sel = (ef & 0x40000000) != 0
        entsize = ef & 0xFFFC
        new_ml_off = alloc_dc(8 + cnt * 24, 8)
        new_ml_va = dc_seg["new_va"] + new_ml_off
        struct.pack_into("<II", dc_seg["buf"], new_ml_off, 24, cnt)
        if is_small and entsize == 12:
            eb = ip8.rvm(old_ml_va + 8, cnt * 12)
            for k in range(cnt):
                e_va = old_ml_va + 8 + k * 12
                n_o, t_o, _i_o = struct.unpack_from("<iii", eb, k * 12)
                if is_direct_sel:
                    sel_s = ip8.read_cstr(ip8.sel_base + n_o)
                else:
                    sp = struct.unpack("<Q", ip8.rvm(e_va + n_o, 8))[0] & 0x3FFFFFFFF
                    sel_s = ip8.read_cstr(sp)
                typ_s = ip8.read_cstr((e_va + 4) + t_o)
                eo = new_ml_off + 8 + k * 24
                struct.pack_into("<Q", dc_seg["buf"], eo, intern_str(sel_s))
                rebases.append((dc_seg["idx"], eo))
                struct.pack_into("<Q", dc_seg["buf"], eo + 8, intern_str(typ_s))
                rebases.append((dc_seg["idx"], eo + 8))
                struct.pack_into("<Q", dc_seg["buf"], eo + 16, 0)
        elif not is_small and entsize == 24:
            eb = ip8.rvm(old_ml_va + 8, cnt * 24)
            for k in range(cnt):
                np, tp, _ip = struct.unpack_from("<3Q", eb, k * 24)
                sel_s = ip8.read_cstr(np & 0x3FFFFFFFF)
                typ_s = ip8.read_cstr(tp & 0x3FFFFFFFF)
                eo = new_ml_off + 8 + k * 24
                struct.pack_into("<Q", dc_seg["buf"], eo, intern_str(sel_s))
                rebases.append((dc_seg["idx"], eo))
                struct.pack_into("<Q", dc_seg["buf"], eo + 8, intern_str(typ_s))
                rebases.append((dc_seg["idx"], eo + 8))
                struct.pack_into("<Q", dc_seg["buf"], eo + 16, 0)
        else:
            return 0, 0
        return new_ml_va, cnt

    def clone_shared_protocol(old_proto_va: int) -> int:
        if old_proto_va in proto_clone_map:
            return proto_clone_map[old_proto_va]
        raw = ip8.rvm(old_proto_va, 96)
        q = struct.unpack_from("<12Q", raw, 0)
        name_bytes = ip8.read_cstr(q[1] & 0x3FFFFFFFF)
        if name_bytes in local_proto_by_name:
            proto_clone_map[old_proto_va] = local_proto_by_name[name_bytes]
            return local_proto_by_name[name_bytes]
        # Allocate 96-byte protocol_t in __DATA
        p_off = alloc_da(96, 8)
        p_va = da_seg["new_va"] + p_off
        proto_clone_map[old_proto_va] = p_va
        cloned_proto_vas.append(p_va)
        name_va = intern_str(name_bytes)
        struct.pack_into("<Q", da_seg["buf"], p_off + 0, 0)
        struct.pack_into("<Q", da_seg["buf"], p_off + 8, name_va)
        rebases.append((da_seg["idx"], p_off + 8))

        # +0x10: protocols (protocol_list_t *)
        old_plist = q[2] & 0x3FFFFFFFF
        if old_plist:
            pl_cnt = struct.unpack("<Q", ip8.rvm(old_plist, 8))[0]
            if 0 < pl_cnt <= 64:
                pl_raw = ip8.rvm(old_plist + 8, pl_cnt * 8)
                new_pl_off = alloc_da(8 + pl_cnt * 8, 8)
                new_pl_va = da_seg["new_va"] + new_pl_off
                struct.pack_into("<Q", da_seg["buf"], new_pl_off, pl_cnt)
                for k in range(pl_cnt):
                    sub_p = struct.unpack_from("<Q", pl_raw, k * 8)[0] & 0x3FFFFFFFF
                    sub_new = map_old_va(sub_p)
                    if sub_new is None:
                        sub_new = clone_shared_protocol(sub_p)
                    struct.pack_into("<Q", da_seg["buf"], new_pl_off + 8 + k * 8, sub_new)
                    rebases.append((da_seg["idx"], new_pl_off + 8 + k * 8))
                struct.pack_into("<Q", da_seg["buf"], p_off + 0x10, new_pl_va)
                rebases.append((da_seg["idx"], p_off + 0x10))

        # +0x18..+0x30: instanceMethods, classMethods, optionalInstanceMethods, optionalClassMethods
        total_methods = 0
        for idx_q, fld_off in ((3, 0x18), (4, 0x20), (5, 0x28), (6, 0x30)):
            old_ml = q[idx_q] & 0x3FFFFFFFF
            if old_ml:
                new_ml, mcnt = clone_proto_method_list(old_ml)
                total_methods += mcnt
                if new_ml:
                    struct.pack_into("<Q", da_seg["buf"], p_off + fld_off, new_ml)
                    rebases.append((da_seg["idx"], p_off + fld_off))

        # +0x40: size=96, +0x44: flags=0
        struct.pack_into("<II", da_seg["buf"], p_off + 0x40, 96, 0)

        # +0x48: extendedMethodTypes (const char ** of length total_methods)
        old_emt = q[9] & 0x3FFFFFFFF
        if old_emt and total_methods > 0:
            emt_raw = ip8.rvm(old_emt, total_methods * 8)
            new_emt_off = alloc_dc(total_methods * 8, 8)
            new_emt_va = dc_seg["new_va"] + new_emt_off
            for k in range(total_methods):
                tp = struct.unpack_from("<Q", emt_raw, k * 8)[0] & 0x3FFFFFFFF
                if tp:
                    ts = ip8.read_cstr(tp)
                    struct.pack_into("<Q", dc_seg["buf"], new_emt_off + k * 8, intern_str(ts))
                    rebases.append((dc_seg["idx"], new_emt_off + k * 8))
            struct.pack_into("<Q", da_seg["buf"], p_off + 0x48, new_emt_va)
            rebases.append((da_seg["idx"], p_off + 0x48))

        return p_va

    # Map existing __got entries for reuse in __TEXT stub rewriting
    got_sect = find_sect("__DATA_CONST", "__got")
    got_va_range = (got_sect["old_addr"], got_sect["old_addr"] + got_sect["size"]) if got_sect else (0, 0)

    # Process ALL slide_info2 pointers in every DATA segment!
    stats = {"local": 0, "bind": 0, "cstr": 0, "ml": 0, "proto": 0, "cache_reset": 0, "zeroed": 0}
    for seg in segs[1:]:
        if seg["old_sz"] == 0:
            continue
        slid_ptrs = ip8.get_slid_ptrs(seg["old_va"], seg["old_sz"])
        for va, raw, tgt in slid_ptrs:
            soff = va - seg["old_page_base"]
            high_tag = tgt & 0xFF00000000000000
            t34 = tgt & 0x3FFFFFFFF

            # Check if this slot is a class_t.cache pointer
            if va in objc_class_cache_vas:
                ord_idx, is_weak = find_or_add_ordinal("/usr/lib/libobjc.A.dylib", "__objc_empty_cache")
                struct.pack_into("<Q", seg["buf"], soff, 0)
                binds.append((seg["idx"], soff, ord_idx, "__objc_empty_cache", is_weak))
                # Also clear cache._occupiedAndFlags at +8 (class_t + 0x18)
                struct.pack_into("<Q", seg["buf"], soff + 8, 0)
                stats["cache_reset"] += 1
                continue

            # Check if pointing to a converted __objc_methlist
            if t34 in old_ml_to_new_va:
                struct.pack_into("<Q", seg["buf"], soff, old_ml_to_new_va[t34])
                rebases.append((seg["idx"], soff))
                stats["ml"] += 1
                continue

            # Check if pointing inside self
            local = map_old_va(t34)
            if local is not None:
                # Preserve high-byte tag bits (e.g. Swift immortal StringObject 0x8000000000000000)
                struct.pack_into("<Q", seg["buf"], soff, local | high_tag)
                rebases.append((seg["idx"], soff))
                stats["local"] += 1
                continue

            # Check if pointing to an exported symbol in iPhone 8 DSC
            if t34 in ip8.addr_to_sym:
                orig_dp, sym = ip8.addr_to_sym[t34]
                ord_idx, is_weak = find_or_add_ordinal(orig_dp, sym)
                struct.pack_into("<Q", seg["buf"], soff, 0)
                binds.append((seg["idx"], soff, ord_idx, sym, is_weak))
                if got_va_range[0] <= va < got_va_range[1]:
                    sym_to_got_va[(orig_dp, sym)] = seg["new_va"] + soff
                stats["bind"] += 1
                continue

            # Check if pointing to a shared canonical protocol_t
            p_raw = ip8.rvm(t34, 16)
            if len(p_raw) == 16:
                pq0 = struct.unpack_from("<Q", p_raw, 0)[0] & 0x3FFFFFFFF
                if ip8.protocol_cls_va and pq0 == ip8.protocol_cls_va:
                    new_p_va = clone_shared_protocol(t34)
                    struct.pack_into("<Q", seg["buf"], soff, new_p_va)
                    rebases.append((seg["idx"], soff))
                    stats["proto"] += 1
                    continue

            # Check if inside __objc_data (e.g. Swift/non-classlist ObjC class_t pre-filled method cache)
            in_objc_data = False
            for sc in seg["sects"]:
                if sc["sectname"] == "__objc_data" and sc["old_addr"] <= va < sc["old_addr"] + sc["size"]:
                    in_objc_data = True
                    break
            if in_objc_data:
                ord_idx, is_weak = find_or_add_ordinal("/usr/lib/libobjc.A.dylib", "__objc_empty_cache")
                struct.pack_into("<Q", seg["buf"], soff, 0)
                binds.append((seg["idx"], soff, ord_idx, "__objc_empty_cache", is_weak))
                struct.pack_into("<Q", seg["buf"], soff + 8, 0)
                stats["cache_reset"] += 1
                continue

            # Check if pointing to an ASCII C-string (shared selector / type encoding / cstring)
            cstr = ip8.read_cstr(t34, 512)
            if is_printable_cstr(cstr):
                new_sva = intern_str(cstr)
                struct.pack_into("<Q", seg["buf"], soff, new_sva | high_tag)
                rebases.append((seg["idx"], soff))
                stats["cstr"] += 1
                continue

            # Check for C++ vtable / symbol + small positive addend (e.g. _ZTV... + 16)
            matched_addend = False
            for addend in (16, 8, 24, 32):
                if (t34 - addend) in ip8.addr_to_sym:
                    orig_dp, sym = ip8.addr_to_sym[t34 - addend]
                    ord_idx, is_weak = find_or_add_ordinal(orig_dp, sym)
                    struct.pack_into("<Q", seg["buf"], soff, 0)
                    binds.append((seg["idx"], soff, ord_idx, sym, is_weak, addend))
                    stats["bind"] += 1
                    matched_addend = True
                    break
            if matched_addend:
                continue

            # Fallback: check if t34 is an unexported symbol / branch island / data inside another cache image
            sym_info = ip8.resolve_branch_target(t34)
            if sym_info is not None:
                ord_idx, is_weak = find_or_add_ordinal(sym_info[0], sym_info[1])
                struct.pack_into("<Q", seg["buf"], soff, 0)
                binds.append((seg["idx"], soff, ord_idx, sym_info[1], is_weak))
                stats["bind"] += 1
                continue

            raise RuntimeError(f"[{os.path.basename(dp)}] Unresolved slid ptr in {seg['name']} @ {hex(va)} -> {hex(t34)} (raw={hex(raw)})")

    # Clear ObjC shared-cache optimization flag (bit 3 = 0x08) in __objc_imageinfo
    imginfo = find_sect("__DATA_CONST", "__objc_imageinfo")
    if imginfo and imginfo["size"] >= 8:
        ii_off = imginfo["old_addr"] - dc_seg["old_page_base"]
        flags_v = struct.unpack_from("<I", dc_seg["buf"], ii_off + 4)[0]
        struct.pack_into("<I", dc_seg["buf"], ii_off + 4, flags_v & ~0x08)

    # Clear shared-cache fixedUp/sorted flags (0x03) on ALL big method_list_t headers (entsize=24) in __objc_const
    # referenced by protocols, classes, and categories so libobjc runs sel_registerName on every selector!
    objc_const_sect = find_sect("__DATA_CONST", "__objc_const")
    cleared_big_ml = 0
    if objc_const_sect and objc_const_sect["size"] >= 8:
        oc_lo = dc_seg["new_va"] + (objc_const_sect["old_addr"] - dc_seg["old_page_base"])
        oc_hi = oc_lo + objc_const_sect["size"]
        # Collect candidate big method_list_t VAs from protocols (__objc_protolist), classes (__objc_classlist), categories (__objc_catlist)
        ml_candidates: set[int] = set()
        def _clear_ml_va(va: int) -> None:
            nonlocal cleared_big_ml
            if not (oc_lo <= va < oc_hi - 8):
                return
            off_b = va - dc_seg["new_va"]
            ef, cnt = struct.unpack_from("<II", dc_seg["buf"], off_b)
            if (ef & 0x80000000) == 0 and (ef & 0xFFFC) == 24 and (ef & 0x03) != 0 and 0 < cnt <= 4096:
                struct.pack_into("<I", dc_seg["buf"], off_b, ef & ~0x03)
                cleared_big_ml += 1

        # From local protocols (fields +0x18, +0x20, +0x28, +0x30)
        for p_va in orig_protolist_vas:
            p_seg = next((s for s in segs[1:] if s["new_va"] <= p_va < s["new_va"] + s["new_vmsize"]), None)
            if p_seg:
                p_off = p_va - p_seg["new_va"]
                for fld in (0x18, 0x20, 0x28, 0x30):
                    ml_candidates.add(struct.unpack_from("<Q", p_seg["buf"], p_off + fld)[0])
        # From classes & metaclasses (class_t +0x20 -> class_ro_t, class_ro_t +0x20 -> baseMethods)
        if cl_sect and cl_sect["size"] >= 8:
            cl_off = cl_sect["old_addr"] - dc_seg["old_page_base"]
            for i in range(0, cl_sect["size"], 8):
                c_va = struct.unpack_from("<Q", dc_seg["buf"], cl_off + i)[0]
                for cur_c in (c_va,):
                    c_seg = next((s for s in segs[1:] if s["new_va"] <= cur_c < s["new_va"] + s["new_vmsize"]), None)
                    if not c_seg:
                        continue
                    meta_va = struct.unpack_from("<Q", c_seg["buf"], cur_c - c_seg["new_va"])[0]
                    for cc in (cur_c, meta_va):
                        cc_seg = next((s for s in segs[1:] if s["new_va"] <= cc < s["new_va"] + s["new_vmsize"]), None)
                        if not cc_seg:
                            continue
                        ro_va = struct.unpack_from("<Q", cc_seg["buf"], cc - cc_seg["new_va"] + 0x20)[0] & ~7
                        if oc_lo <= ro_va < oc_hi - 0x28:
                            ml_candidates.add(struct.unpack_from("<Q", dc_seg["buf"], ro_va - dc_seg["new_va"] + 0x20)[0])
        # From categories (category_t +0x10 instMethods, +0x18 clsMethods)
        for cat_sn in ("__objc_catlist", "__objc_catlist2"):
            cat_s = find_sect("__DATA_CONST", cat_sn) or find_sect("__DATA", cat_sn)
            if cat_s and cat_s["size"] >= 8:
                cseg = seg_by_name[cat_s["segname"]]
                coff = cat_s["old_addr"] - cseg["old_page_base"]
                for i in range(0, cat_s["size"], 8):
                    cat_va = struct.unpack_from("<Q", cseg["buf"], coff + i)[0]
                    if oc_lo <= cat_va < oc_hi - 0x20:
                        ml_candidates.add(struct.unpack_from("<Q", dc_seg["buf"], cat_va - dc_seg["new_va"] + 0x10)[0])
                        ml_candidates.add(struct.unpack_from("<Q", dc_seg["buf"], cat_va - dc_seg["new_va"] + 0x18)[0])
        for ml_va in ml_candidates:
            _clear_ml_va(ml_va)

    # Remap cross-segment rel32 pointers in Swift & const sections
    rel32_count = 0
    typeref_rel32_count = 0
    rel32_sects_by_seg = {
        "__TEXT": {
            "__const", "__swift5_types", "__swift5_proto", "__swift5_protos",
            "__swift5_fieldmd", "__swift5_assocty", "__swift5_builtin",
            "__swift5_capture", "__swift5_mpenum",
        },
        "__DATA_CONST": {"__const", "__objc_const"},
        "__DATA": {"__data", "__objc_data"},
        "__DATA_DIRTY": {"__data", "__objc_data"},
    }
    for seg in segs:
        allowed = rel32_sects_by_seg.get(seg["name"])
        if not allowed:
            continue
        buf = seg["buf"]
        slid_set = set()
        if seg["idx"] > 0 and seg["old_sz"] > 0:
            for va, _, _ in ip8.get_slid_ptrs(seg["old_va"], seg["old_sz"]):
                slid_set.add(va - seg["old_page_base"])
                slid_set.add(va - seg["old_page_base"] + 4)
        for sc in seg["sects"]:
            if sc["sectname"] not in allowed or sc["size"] < 4:
                continue
            s_off = sc["old_addr"] - seg["old_page_base"]
            for rel in range(0, sc["size"] - 3, 4):
                boff = s_off + rel
                if boff in slid_set:
                    continue
                old_val = struct.unpack_from("<i", buf, boff)[0]
                if old_val == 0:
                    continue
                old_va = sc["old_addr"] + rel
                raw_tgt = old_va + old_val
                flag_bits = raw_tgt & 3
                base_tgt = raw_tgt & ~3
                tgt_seg = find_seg_for_old_va(base_tgt)
                if tgt_seg is not None and tgt_seg["idx"] != seg["idx"]:
                    if base_tgt in old_ml_to_new_va:
                        new_tgt = old_ml_to_new_va[base_tgt]
                    else:
                        new_tgt = map_old_va(base_tgt)
                    assert new_tgt is not None
                    new_va = seg["new_va"] + boff
                    new_rel = (new_tgt | flag_bits) - new_va
                    assert -(1 << 31) <= new_rel < (1 << 31), f"rel32 overflow in {dp}"
                    struct.pack_into("<i", buf, boff, new_rel)
                    rel32_count += 1

    # Byte-by-byte unaligned Swift symbolic references (0x01, 0x02, 0x09, 0x0A + int32) in __TEXT,__swift5_typeref
    tr_sect = find_sect("__TEXT", "__swift5_typeref")
    if tr_sect and tr_sect["size"] >= 5:
        buf = text_seg["buf"]
        s_off = tr_sect["old_addr"] - text_seg["old_va"]
        i = 0
        tr_sz = tr_sect["size"]
        while i <= tr_sz - 5:
            b = buf[s_off + i]
            if b in (1, 2, 9, 10):
                old_rel = struct.unpack_from("<i", buf, s_off + i + 1)[0]
                old_pos_va = tr_sect["old_addr"] + i + 1
                tgt = old_pos_va + old_rel
                tgt_seg = find_seg_for_old_va(tgt)
                if tgt_seg is not None:
                    if tgt_seg["idx"] != 0:
                        new_tgt = map_old_va(tgt)
                        assert new_tgt is not None
                        new_pos_va = text_seg["new_va"] + s_off + i + 1
                        struct.pack_into("<i", buf, s_off + i + 1, new_tgt - new_pos_va)
                        typeref_rel32_count += 1
                    i += 5
                    continue
                if b in (1, 9) and tgt in ip8.addr_to_sym:
                    orig_dp, sym = ip8.addr_to_sym[tgt]
                    gva = get_or_add_got_for_sym(orig_dp, sym)
                    buf[s_off + i] = b + 1  # direct -> indirect via our __got_ext
                    new_pos_va = text_seg["new_va"] + s_off + i + 1
                    struct.pack_into("<i", buf, s_off + i + 1, gva - new_pos_va)
                    typeref_rel32_count += 1
                    i += 5
                    continue
            i += 1

    # Rewrite __TEXT,__stubs and __TEXT,__objc_stubs
    stubs_sect = find_sect("__TEXT", "__stubs")
    if stubs_sect and stubs_sect["size"] > 0:
        s_base = stubs_sect["old_addr"] - text_seg["old_va"]
        for i in range(0, stubs_sect["size"], 12):
            foff = s_base + i
            i0, i1, i2 = struct.unpack_from("<3I", text_seg["buf"], foff)
            if (i0 & 0x9F000000) == 0x90000000:
                rd = i0 & 0x1F
                old_pg = dec_adrp_page(text_seg["old_va"] + foff, i0)
                new_pg = map_old_page(old_pg)
                if new_pg is not None:
                    struct.pack_into("<I", text_seg["buf"], foff, enc_adrp(rd, text_seg["new_va"] + foff, new_pg))
                else:
                    # Shared cache coalesced GOT or direct jump in __stubs
                    if (i1 & 0xFFC00000) == 0xF9400000:
                        off12 = ((i1 >> 10) & 0xFFF) * 8
                        ptr_v = struct.unpack("<Q", ip8.rvm(old_pg + off12, 8))[0] & 0x3FFFFFFFF
                    elif (i1 & 0xFF800000) == 0x91000000:
                        off12 = (i1 >> 10) & 0xFFF
                        ptr_v = old_pg + off12
                    else:
                        raise RuntimeError(f"Unexpected __stubs insn1 {hex(i1)} @ {hex(text_seg['old_va']+foff)}")
                    sym_info = ip8.resolve_branch_target(ptr_v)
                    assert sym_info is not None, f"Unresolved external stub {hex(old_pg)} -> {hex(ptr_v)} in {dp}"
                    gva = get_or_add_got_for_sym(sym_info[0], sym_info[1])
                    struct.pack_into(
                        "<3I", text_seg["buf"], foff,
                        enc_adrp(rd, text_seg["new_va"] + foff, gva & ~0xFFF),
                        enc_ldr_u64(rd, rd, gva & 0xFFF),
                        0xD61F0000 | (rd << 5),
                    )

    objc_stubs_sect = find_sect("__TEXT", "__objc_stubs")
    if objc_stubs_sect and objc_stubs_sect["size"] > 0:
        s_base = objc_stubs_sect["old_addr"] - text_seg["old_va"]
        for i in range(0, objc_stubs_sect["size"], 4):
            foff = s_base + i
            insn = struct.unpack_from("<I", text_seg["buf"], foff)[0]
            if (insn & 0x9F000000) == 0x90000000:
                rd = insn & 0x1F
                old_pg = dec_adrp_page(text_seg["old_va"] + foff, insn)
                new_pg = map_old_page(old_pg)
                if new_pg is not None:
                    struct.pack_into("<I", text_seg["buf"], foff, enc_adrp(rd, text_seg["new_va"] + foff, new_pg))
                else:
                    # External ADRP inside __objc_stubs (e.g., direct selector or _objc_msgSend GOT in cache)
                    i1 = struct.unpack_from("<I", text_seg["buf"], foff + 4)[0]
                    if (i1 & 0xFFC00000) == 0xF9400000:  # LDR rt, [rd, #imm*8]
                        rt = i1 & 0x1F
                        off12 = ((i1 >> 10) & 0xFFF) * 8
                        tgt_slot = old_pg + off12
                        ptr_v = struct.unpack("<Q", ip8.rvm(tgt_slot, 8))[0] & 0x3FFFFFFFF
                        if ptr_v in ip8.addr_to_sym:
                            orig_dp, sym = ip8.addr_to_sym[ptr_v]
                            gva = get_or_add_got_for_sym(orig_dp, sym)
                            struct.pack_into("<I", text_seg["buf"], foff, enc_adrp(rd, text_seg["new_va"] + foff, gva & ~0xFFF))
                            struct.pack_into("<I", text_seg["buf"], foff + 4, enc_ldr_u64(rt, rd, gva & 0xFFF))
                        else:
                            raise RuntimeError(f"Unresolved __objc_stubs LDR @ {hex(text_seg['old_va']+foff)} -> {hex(tgt_slot)} ({hex(ptr_v)})")
                    elif (i1 & 0xFF800000) == 0x91000000:  # ADD rt, rd, #imm12
                        rt = i1 & 0x1F
                        off12 = (i1 >> 10) & 0xFFF
                        cstr = ip8.read_cstr(old_pg + off12)
                        assert is_printable_cstr(cstr), f"Unresolved __objc_stubs ADD @ {hex(text_seg['old_va']+foff)}"
                        sva = intern_str(cstr)
                        struct.pack_into("<I", text_seg["buf"], foff, enc_adrp(rd, text_seg["new_va"] + foff, sva & ~0xFFF))
                        struct.pack_into("<I", text_seg["buf"], foff + 4, enc_add_imm12(rt, rd, sva & 0xFFF))

    # Rewrite __TEXT,__text instructions (ADRP, external ADRP+ADD/LDR, external B/BL)
    stub_cursor = stub_region_start
    ext_branch_stubs: dict[int, int] = {}
    text_sect = find_sect("__TEXT", "__text")
    assert text_sect is not None
    t_start = text_sect["old_addr"] - text_seg["old_va"]
    t_end = t_start + text_sect["size"]
    old_text_lo = text_seg["old_va"]
    old_text_hi = text_seg["old_va"] + text_seg["old_sz"]

    # Map existing selref string -> selref VA for fast reuse
    selref_sect = find_sect("__DATA_CONST", "__objc_selrefs")
    sel_str_to_selref_va: dict[bytes, int] = {}
    if selref_sect:
        for i in range(0, selref_sect["size"], 8):
            old_sva = struct.unpack("<Q", ip8.rvm(selref_sect["old_addr"] + i, 8))[0] & 0x3FFFFFFFF
            s_b = ip8.read_cstr(old_sva)
            if s_b:
                sel_str_to_selref_va[s_b] = dc_seg["new_va"] + (selref_sect["old_addr"] - dc_seg["old_page_base"]) + i

    ext_b_count = 0
    ext_adrp_count = 0
    ext_adrp_unresolved = 0
    orig_text_buf = bytes(text_seg["buf"][:t_end])
    rewritten_consumers: dict[int, tuple[int, int]] = {}  # c_foff -> (old_pg, new_target_page)

    def collect_adrp_consumers(adrp_foff: int, rd: int, old_pg: int, allow_ldr: bool = True) -> list[tuple[int, str, int, int]]:
        """BFS along reachable CFG from adrp_foff+4 until rd is overwritten, returning all ADD/LDR consumers."""
        consumers = []
        seen_c = set()
        visited = set()
        queue = [adrp_foff + 4]
        steps = 0
        while queue and steps < 4096:
            c_foff = queue.pop(0)
            while t_start <= c_foff < t_end and c_foff not in visited and steps < 4096:
                visited.add(c_foff)
                steps += 1
                c_ins = struct.unpack_from("<I", orig_text_buf, c_foff)[0]
                # Unconditional B imm26
                if (c_ins & 0xFC000000) == 0x14000000:
                    b_imm = c_ins & 0x3FFFFFF
                    if b_imm & (1 << 25):
                        b_imm -= (1 << 26)
                    c_foff = c_foff + (b_imm << 2)
                    continue
                # RET / BR
                if c_ins == 0xD65F03C0 or (c_ins & 0xFFFFFC1F) == 0xD61F0000:
                    break
                # Conditional branches: B.cond, CBZ/CBNZ, TBZ/TBNZ -> enqueue branch target AND fall through
                if (c_ins & 0xFF000010) == 0x54000000 or (c_ins & 0x7E000000) == 0x34000000:
                    imm19 = (c_ins >> 5) & 0x7FFFF
                    if imm19 & (1 << 18):
                        imm19 -= (1 << 19)
                    bt = c_foff + (imm19 << 2)
                    if t_start <= bt < t_end and bt not in visited:
                        queue.append(bt)
                    c_foff += 4
                    continue
                if (c_ins & 0x7E000000) == 0x36000000:
                    imm14 = (c_ins >> 5) & 0x3FFF
                    if imm14 & (1 << 13):
                        imm14 -= (1 << 14)
                    bt = c_foff + (imm14 << 2)
                    if t_start <= bt < t_end and bt not in visited:
                        queue.append(bt)
                    c_foff += 4
                    continue
                # Consumer: ADD (imm12, 64-bit) with rn == rd
                if (c_ins & 0xFF800000) == 0x91000000 and ((c_ins >> 5) & 0x1F) == rd:
                    c_rd = c_ins & 0x1F
                    off12 = (c_ins >> 10) & 0xFFF
                    if (c_ins >> 22) & 1:
                        off12 <<= 12
                    if not allow_ldr and not is_printable_cstr(ip8.read_cstr(old_pg + off12)):
                        # False-positive integer ADD after rd was clobbered on another path
                        if c_rd == rd:
                            break
                        c_foff += 4
                        continue
                    if c_foff not in seen_c:
                        seen_c.add(c_foff)
                        consumers.append((c_foff, "ADD", c_rd, off12))
                    if c_rd == rd:
                        break
                    c_foff += 4
                    continue
                # Consumer: LDR (64-bit unsigned offset) with rn == rd (only when old_pg is NOT a text selector pool)
                if allow_ldr and (c_ins & 0xFFC00000) == 0xF9400000 and ((c_ins >> 5) & 0x1F) == rd:
                    c_rt = c_ins & 0x1F
                    off12 = ((c_ins >> 10) & 0xFFF) * 8
                    if c_foff not in seen_c:
                        seen_c.add(c_foff)
                        consumers.append((c_foff, "LDR", c_rt, off12))
                    if c_rt == rd:
                        break
                    c_foff += 4
                    continue
                # Caller-saved clobber on BL / BLR
                if (c_ins & 0xFC000000) == 0x94000000 or (c_ins & 0xFFFFFC1F) == 0xD63F0000:
                    if rd < 19:
                        break
                    c_foff += 4
                    continue
                # Any other instruction writing rd -> stop this path
                is_store = ((c_ins & 0x3B000000) == 0x39000000 and ((c_ins >> 22) & 3) == 0) or \
                           ((c_ins & 0x3A000000) == 0x28000000 and ((c_ins >> 22) & 1) == 0) or \
                           ((c_ins & 0x3B200C00) == 0x38000000 and ((c_ins >> 22) & 3) == 0)
                if not is_store:
                    if (c_ins & 0x1F) == rd:
                        break
                    if (c_ins & 0x3A400000) == 0x28400000 and ((c_ins >> 10) & 0x1F) == rd:
                        break
                c_foff += 4
        return consumers

    for foff in range(t_start, t_end, 4):
        insn = struct.unpack_from("<I", orig_text_buf, foff)[0]
        old_pc = text_seg["old_va"] + foff
        new_pc = text_seg["new_va"] + foff

        # ADRP
        if (insn & 0x9F000000) == 0x90000000:
            rd = insn & 0x1F
            old_pg = dec_adrp_page(old_pc, insn)
            new_pg = map_old_page(old_pg)
            if new_pg is not None:
                struct.pack_into("<I", text_seg["buf"], foff, enc_adrp(rd, new_pc, new_pg))
            else:
                ext_adrp_count += 1
                consumers = collect_adrp_consumers(foff, rd, old_pg, allow_ldr=not ip8.is_shared_sel_addr(old_pg))
                if not consumers:
                    ext_adrp_unresolved += 1
                    continue

                # If all consumers were already rewritten for this exact old_pg, just point ADRP to the same page!
                if all(c[0] in rewritten_consumers and rewritten_consumers[c[0]][0] == old_pg for c in consumers):
                    pg_set = {rewritten_consumers[c[0]][1] for c in consumers}
                    if len(pg_set) == 1:
                        struct.pack_into("<I", text_seg["buf"], foff, enc_adrp(rd, new_pc, next(iter(pg_set))))
                        continue

                # Classify every consumer in this ADRP group
                kinds = []  # ("SEL", cstr) | ("SYM", (orig_dp, sym)) | ("CSTR", cstr)
                for c_foff, op, c_dst, off12 in consumers:
                    tgt = old_pg + off12
                    if op == "ADD":
                        if tgt in ip8.addr_to_sym:
                            kinds.append(("SYM", ip8.addr_to_sym[tgt]))
                        else:
                            cstr = ip8.read_cstr(tgt)
                            if is_printable_cstr(cstr):
                                if ip8.is_shared_sel_addr(tgt) or c_dst == 1:
                                    kinds.append(("SEL", cstr))
                                else:
                                    kinds.append(("CSTR", cstr))
                            else:
                                sym_info = ip8.resolve_branch_target(tgt)
                                assert sym_info is not None, f"[{os.path.basename(dp)}] Unresolved ext ADRP+ADD @ {hex(old_pc)} -> {hex(tgt)}"
                                kinds.append(("SYM", sym_info))
                    else:  # LDR
                        ptr_v = struct.unpack("<Q", ip8.rvm(tgt, 8))[0] & 0x3FFFFFFFF
                        if ptr_v in ip8.addr_to_sym:
                            kinds.append(("SYM", ip8.addr_to_sym[ptr_v]))
                        else:
                            sym_info = ip8.resolve_branch_target(ptr_v)
                            if sym_info is not None:
                                kinds.append(("SYM", sym_info))
                            else:
                                cstr = ip8.read_cstr(ptr_v)
                                assert is_printable_cstr(cstr), f"[{os.path.basename(dp)}] Unresolved ext ADRP+LDR @ {hex(old_pc)} -> slot {hex(tgt)} val {hex(ptr_v)}"
                                kinds.append(("SEL", cstr))

                kind_types = {k[0] for k in kinds}
                if kind_types == {"SEL"}:
                    pg_va, offs = alloc_selref_group([k[1] for k in kinds])
                    struct.pack_into("<I", text_seg["buf"], foff, enc_adrp(rd, new_pc, pg_va))
                    for (c_foff, _op, c_dst, _off12), sl_off in zip(consumers, offs):
                        struct.pack_into("<I", text_seg["buf"], c_foff, enc_ldr_u64(c_dst, rd, sl_off))
                        rewritten_consumers[c_foff] = (old_pg, pg_va)
                elif kind_types == {"SYM"}:
                    pg_va, offs = alloc_got_group([k[1] for k in kinds])
                    struct.pack_into("<I", text_seg["buf"], foff, enc_adrp(rd, new_pc, pg_va))
                    for (c_foff, _op, c_dst, _off12), sl_off in zip(consumers, offs):
                        struct.pack_into("<I", text_seg["buf"], c_foff, enc_ldr_u64(c_dst, rd, sl_off))
                        rewritten_consumers[c_foff] = (old_pg, pg_va)
                elif kind_types == {"CSTR"} and len(consumers) == 1:
                    c_foff, _op, c_dst, _off12 = consumers[0]
                    sva = intern_str(kinds[0][1])
                    struct.pack_into("<I", text_seg["buf"], foff, enc_adrp(rd, new_pc, sva & ~0xFFF))
                    struct.pack_into("<I", text_seg["buf"], c_foff, enc_add_imm12(c_dst, rd, sva & 0xFFF))
                    rewritten_consumers[c_foff] = (old_pg, sva & ~0xFFF)
                else:
                    # Mixed CSTR + SEL or multi-CSTR: allocate all on one 4KB page in __DATA_CONST / __DATA as pointers -> LDR!
                    if kind_types <= {"SEL", "CSTR"}:
                        pg_va, offs = alloc_selref_group([k[1] for k in kinds])
                        struct.pack_into("<I", text_seg["buf"], foff, enc_adrp(rd, new_pc, pg_va))
                        for (c_foff, _op, c_dst, _off12), sl_off in zip(consumers, offs):
                            struct.pack_into("<I", text_seg["buf"], c_foff, enc_ldr_u64(c_dst, rd, sl_off))
                            rewritten_consumers[c_foff] = (old_pg, pg_va)
                    else:
                        raise RuntimeError(f"[{os.path.basename(dp)}] Mixed ADRP consumer kinds {kind_types} @ {hex(old_pc)}")
        # B / BL
        elif (insn & 0x7C000000) == 0x14000000:
            is_bl = (insn & 0x80000000) != 0
            imm26 = insn & 0x3FFFFFF
            if imm26 & (1 << 25):
                imm26 -= (1 << 26)
            old_tgt = old_pc + (imm26 << 2)
            if not (old_text_lo <= old_tgt < old_text_hi):
                if old_tgt not in ext_branch_stubs:
                    sym_info = ip8.resolve_branch_target(old_tgt)
                    assert sym_info is not None, f"[{os.path.basename(dp)}] Unresolved ext branch @ {hex(old_pc)} -> {hex(old_tgt)}"
                    gva = get_or_add_got_for_sym(sym_info[0], sym_info[1])
                    assert stub_cursor + 12 <= text_seg["new_vmsize"], f"__TEXT stub overflow in {dp}"
                    stub_va = text_seg["new_va"] + stub_cursor
                    struct.pack_into(
                        "<3I", text_seg["buf"], stub_cursor,
                        enc_adrp(16, stub_va, gva & ~0xFFF),
                        enc_ldr_u64(16, 16, gva & 0xFFF),
                        0xD61F0200,  # BR x16
                    )
                    ext_branch_stubs[old_tgt] = stub_va
                    stub_cursor += 12
                new_tgt = ext_branch_stubs[old_tgt]
                struct.pack_into("<I", text_seg["buf"], foff, enc_bl(new_pc, new_tgt) if is_bl else enc_b(new_pc, new_tgt))
                ext_b_count += 1

    # If we allocated any dynamic selrefs in __DATA, emit a tiny ARM64 __mod_init_func constructor
    # that registers every non-zero entry with _sel_registerName at dylib load time!
    new_mod_init_off = None
    new_mod_init_sz = 0
    if selrefs_ext_start_off is not None and selrefs_ext_end_off > selrefs_ext_start_off:
        sel_reg_got = get_or_add_got_for_sym("/usr/lib/libobjc.A.dylib", "_sel_registerName")
        stub_cursor = align_up(stub_cursor, 16)
        assert stub_cursor + 12 + 68 <= text_seg["new_vmsize"], f"__TEXT init stub overflow in {dp}"
        sel_reg_stub_va = text_seg["new_va"] + stub_cursor
        struct.pack_into(
            "<3I", text_seg["buf"], stub_cursor,
            enc_adrp(16, sel_reg_stub_va, sel_reg_got & ~0xFFF),
            enc_ldr_u64(16, 16, sel_reg_got & 0xFFF),
            0xD61F0200,
        )
        stub_cursor += 16
        init_fn_va = text_seg["new_va"] + stub_cursor
        st_va = da_seg["new_va"] + selrefs_ext_start_off
        en_va = da_seg["new_va"] + selrefs_ext_end_off
        init_code = [
            0xA9BE53F3,  # stp x19, x20, [sp, #-32]!
            0xA9017BFD,  # stp x29, x30, [sp, #16]
            enc_adrp(19, init_fn_va + 8, st_va & ~0xFFF),
            enc_add_imm12(19, 19, st_va & 0xFFF),
            enc_adrp(20, init_fn_va + 16, en_va & ~0xFFF),
            enc_add_imm12(20, 20, en_va & 0xFFF),
            0xEB14027F,  # loop: cmp x19, x20
            0x540000E2,  # b.hs done (+28)
            0xF9400260,  # ldr x0, [x19]
            0xB4000060,  # cbz x0, skip (+12)
            enc_bl(init_fn_va + 40, sel_reg_stub_va),
            0xF9000260,  # str x0, [x19]
            0x91002273,  # skip: add x19, x19, #8
            0x17FFFFF9,  # b loop (-28)
            0xA9417BFD,  # done: ldp x29, x30, [sp, #16]
            0xA8C253F3,  # ldp x19, x20, [sp], #32
            0xD65F03C0,  # ret
        ]
        struct.pack_into(f"<{len(init_code)}I", text_seg["buf"], stub_cursor, *init_code)
        stub_cursor += len(init_code) * 4

        # Collect any existing __mod_init_func entries (and demote old section so dyld runs ours first, then theirs)
        existing_inits = []
        for s_seg in segs[1:]:
            for sc in s_seg["sects"]:
                if (sc["flags"] & 0xFF) == 0x09 and sc["size"] >= 8:  # S_MOD_INIT_FUNC_POINTERS
                    sc_off = sc["old_addr"] - s_seg["old_page_base"]
                    for k in range(0, sc["size"], 8):
                        existing_inits.append(struct.unpack_from("<Q", s_seg["buf"], sc_off + k)[0])
                    sc["flags"] = sc["flags"] & ~0xFF  # demote old section to regular data
        all_inits = [init_fn_va] + existing_inits
        new_mod_init_off = alloc_dc(len(all_inits) * 8, 8)
        new_mod_init_sz = len(all_inits) * 8
        for k, fn_va in enumerate(all_inits):
            struct.pack_into("<Q", dc_seg["buf"], new_mod_init_off + k * 8, fn_va)
            rebases.append((dc_seg["idx"], new_mod_init_off + k * 8))

    # If we cloned any new protocol_t not already in __objc_protolist, emit a unified __DATA_CONST,__objc_protolist
    # so libobjc fixes up isa=Protocol and registers every method selector on load!
    new_protolist_off = None
    new_protolist_sz = 0
    if cloned_proto_vas:
        # Preserve original __objc_protolist pointers (already remapped in seg buf) + append new clones
        all_protos = []
        seen_p = set()
        if pl_sect and pl_sect["size"] >= 8:
            pl_seg = seg_by_name[pl_sect["segname"]]
            pl_off = pl_sect["old_addr"] - pl_seg["old_page_base"]
            for i in range(0, pl_sect["size"], 8):
                pv = struct.unpack_from("<Q", pl_seg["buf"], pl_off + i)[0]
                if pv and pv not in seen_p:
                    seen_p.add(pv)
                    all_protos.append(pv)
            pl_sect["sectname"] = "__objc_pl_old"  # demote old section so libobjc reads the unified one
        for pv in cloned_proto_vas:
            if pv not in seen_p:
                seen_p.add(pv)
                all_protos.append(pv)
        new_protolist_off = alloc_dc(len(all_protos) * 8, 8)
        new_protolist_sz = len(all_protos) * 8
        for k, pv in enumerate(all_protos):
            struct.pack_into("<Q", dc_seg["buf"], new_protolist_off + k * 8, pv)
            rebases.append((dc_seg["idx"], new_protolist_off + k * 8))

    # Verify str & stub regions stayed within bounds
    assert str_cursor <= stub_region_start and stub_cursor <= text_seg["new_vmsize"]

    # Rebuild Export Trie
    orig_trie = ip8.rlinkedit(le_vm, exp_to, exp_ts) if exp_ts else b""
    new_exports = []
    if orig_trie:
        def walk_orig(pos, pref):
            tsz, p = uleb(orig_trie, pos)
            if tsz > 0:
                fl, p2 = uleb(orig_trie, p)
                if fl & 0x08:
                    # Re-export: skip for now or preserve? Usually not needed for leaf frameworks
                    pass
                else:
                    ad, _ = uleb(orig_trie, p2)
                    nva = map_old_va(base + ad)
                    if nva is not None:
                        new_exports.append((pref, fl, nva - text_seg["new_va"]))
            cp = p + tsz
            nch = orig_trie[cp]
            cp += 1
            for _ in range(nch):
                z = orig_trie.find(b"\x00", cp)
                edge = orig_trie[cp:z].decode("utf-8", "ignore")
                o2, cp = uleb(orig_trie, z + 1)
                walk_orig(o2, pref + edge)
        walk_orig(0, "")
    new_trie = build_export_trie(new_exports) if new_exports else b""

    func_starts = ip8.rlinkedit(le_vm, fs_do, fs_ds) if fs_ds else b""
    rebase_ops = build_rebase_opcodes(rebases)
    bind_ops = build_bind_opcodes(binds)
    weak_ops = b""

    # Build minimal SYMTAB + DYSYMTAB
    strtab = bytearray(b"\x00")
    nlists = []
    unique_undefs = sorted({(b[2], b[3], b[4]) for b in binds}, key=lambda x: (x[1], x[0]))
    for ord_idx, sym, is_weak in unique_undefs:
        so = len(strtab)
        strtab.extend(sym.encode("utf-8") + b"\x00")
        desc = (ord_idx << 8) | (0x0040 if is_weak else 0x0000)
        nlists.append((so, 0x01, 0, desc, 0))
    while len(strtab) % 8 != 0:
        strtab.append(0)
    symtab_bytes = b"".join(struct.pack("<IBBHQ", *nl) for nl in nlists)

    # Assemble __LINKEDIT
    le_base = cur_va
    le_buf = bytearray()

    def append_le(b: bytes) -> tuple[int, int]:
        if not b:
            return 0, 0
        o = len(le_buf)
        le_buf.extend(b)
        while len(le_buf) % 8 != 0:
            le_buf.append(0)
        return le_base + o, len(b)

    rebase_off, rebase_sz = append_le(rebase_ops)
    bind_off, bind_sz = append_le(bind_ops)
    weak_off, weak_sz = append_le(weak_ops)
    exp_off, exp_sz = append_le(new_trie)
    fs_off, fs_sz = append_le(func_starts)
    sym_off, _ = append_le(symtab_bytes)
    str_off, _ = append_le(bytes(strtab))
    le_vmsize = align_up(max(len(le_buf), 1), PAGE_SIZE)
    le_filesize = len(le_buf)

    # Build Load Commands
    def lc_dylib(cmd, nm, cv, cmpv):
        sb = nm.encode("utf-8") + b"\x00"
        sz = (24 + len(sb) + 7) & ~7
        return struct.pack("<IIIIII", cmd, sz, 24, 2, cv, cmpv) + sb + b"\x00" * (sz - 24 - len(sb))

    def lc_sect(sname, segname, addr, sz, off_f, align, flags, r1=0, r2=0, r3=0):
        return struct.pack("<16s16sQQIIIIIIII", sname.encode(), segname.encode(), addr, sz, off_f, align, 0, 0, flags, r1, r2, r3)

    def lc_seg(segname, vmaddr, vmsize, fileoff, filesize, maxp, initp, sects_bytes, flags=0):
        nsects = len(sects_bytes) // 80
        cs = 72 + len(sects_bytes)
        return struct.pack("<II16sQQQQIIII", 0x19, cs, segname.encode(), vmaddr, vmsize, fileoff, filesize, maxp, initp, nsects, flags) + sects_bytes

    cmds = []
    for seg in segs:
        sbytes = bytearray()
        for sc in seg["sects"]:
            na = seg["new_va"] + (sc["old_addr"] - seg["old_page_base"])
            is_zf = (sc["flags"] & 0xFF) == 0x01
            nf = 0 if is_zf else na
            # Clear indirect symbol index on stubs/got since we don't emit indirect symtab
            sbytes.extend(lc_sect(sc["sectname"], sc["segname"], na, sc["size"], nf, sc["align"], sc["flags"], 0, sc["r2"], sc["r3"]))
        if seg["name"] == "__DATA_CONST" and dc_ext_cursor > dc_got_start:
            # Emit __got_ext (and optional __mod_init_func / __objc_protolist) cleanly without overlapping
            extra_regions = []
            if new_mod_init_off is not None and new_mod_init_sz > 0:
                extra_regions.append((new_mod_init_off, new_mod_init_sz, "__mod_init_func", 0x9))
            if new_protolist_off is not None and new_protolist_sz > 0:
                extra_regions.append((new_protolist_off, new_protolist_sz, "__objc_protolist", 0x0))
            extra_regions.sort()
            got_end = extra_regions[0][0] if extra_regions else dc_ext_cursor
            if got_end > dc_got_start:
                sbytes.extend(lc_sect("__got_ext", "__DATA_CONST", seg["new_va"] + dc_got_start, got_end - dc_got_start, seg["new_va"] + dc_got_start, 3, 0))
            for r_off, r_sz, r_nm, r_fl in extra_regions:
                sbytes.extend(lc_sect(r_nm, "__DATA_CONST", seg["new_va"] + r_off, r_sz, seg["new_va"] + r_off, 3, r_fl))
        if seg["name"] == "__DATA" and da_ext_cursor > align_up(da_seg["orig_end_in_buf"], 16):
            p_st = align_up(da_seg["orig_end_in_buf"], 16)
            sbytes.extend(lc_sect("__objc_pclone", "__DATA", seg["new_va"] + p_st, da_ext_cursor - p_st, seg["new_va"] + p_st, 3, 0))
        cmds.append(lc_seg(seg["name"], seg["new_va"], seg["new_vmsize"], seg["new_va"], seg["new_vmsize"], seg["maxp"], seg["initp"], bytes(sbytes), seg["flags"]))

    cmds.append(lc_seg("__LINKEDIT", le_base, le_vmsize, le_base, le_filesize, 1, 1, b""))
    cmds.append(lc_dylib(*id_dylib))
    cmds.append(struct.pack("<12I", 0x80000022, 48, rebase_off, rebase_sz, bind_off, bind_sz, weak_off, weak_sz, 0, 0, 0, 0))
    if exp_sz:
        cmds.append(struct.pack("<IIII", 0x80000033, 16, exp_off, exp_sz))
    cmds.append(struct.pack("<IIIIII", 0x02, 24, sym_off, len(nlists), str_off, len(strtab)))
    cmds.append(struct.pack("<20I", 0x0B, 80, 0, 0, 0, 0, 0, len(unique_undefs), 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0))
    if uuid_bytes:
        cmds.append(struct.pack("<II", 0x1B, 24) + uuid_bytes)
    if build_ver:
        cmds.append(build_ver)
    if src_ver:
        cmds.append(src_ver)
    for oc in other_cmds:
        cmds.append(oc)
    for d in dylibs:
        cmds.append(lc_dylib(*d))
    if fs_sz:
        cmds.append(struct.pack("<IIII", 0x26, 16, fs_off, fs_sz))

    cmds_blob = b"".join(cmds)
    assert 32 + len(cmds_blob) <= first_sect_off, f"Header overflow in {dp}: {32+len(cmds_blob)} > {first_sect_off}"
    # Clear MH_DYLIB_IN_CACHE (0x80000000)
    new_flags = hdr_flags & ~0x80000000
    mach_hdr = struct.pack("<8I", 0xFEEDFACF, cputype, cpusub, filetype, len(cmds), len(cmds_blob), new_flags, 0)
    text_seg["buf"][:32] = mach_hdr
    text_seg["buf"][32 : 32 + len(cmds_blob)] = cmds_blob

    out_dir = os.path.dirname(out_path)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    if os.path.islink(out_path) and not os.path.exists(out_path):
        os.unlink(out_path)
    with open(out_path, "wb") as f:
        for seg in segs:
            f.write(seg["buf"])
        f.write(le_buf)
    os.chmod(out_path, 0o755)

    ident = "com.apple." + os.path.basename(dp)
    if platform.system() == "Darwin":
        subprocess.run(["codesign", "-f", "-s", "-", "-i", ident, out_path], check=True, capture_output=True)
    else:
        bundled_ldid = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "tools/host_bin/linux-x86_64/ldid",
        )
        ldid_bin = bundled_ldid if os.path.isfile(bundled_ldid) else (shutil.which("ldid") or "ldid")
        subprocess.run([ldid_bin, "-Cadhoc", f"-I{ident}", "-S", "-Hsha256", out_path], check=True, capture_output=True)

    print(
        f"[+] {os.path.basename(dp)}: {os.path.getsize(out_path)//1024}KB | "
        f"ptrs(local={stats['local']} bind={stats['bind']} cstr={stats['cstr']} ml={stats['ml']} proto={stats['proto']} cache={stats['cache_reset']}) "
        f"rel32={rel32_count}+tr{typeref_rel32_count} ext_b={ext_b_count} ext_adrp={ext_adrp_count}(unres={ext_adrp_unresolved}) sel_init={len(selrefs_ext_slots)} exports={len(new_exports)}"
    )


HEALTH_BASE_FRAMEWORKS: tuple[str, ...] = (
    "/System/Library/PrivateFrameworks/HealthAppSupport.framework/HealthAppSupport",
    "/System/Library/PrivateFrameworks/HealthArticlesGeneration.framework/HealthArticlesGeneration",
    "/System/Library/PrivateFrameworks/HealthArticlesUI.framework/HealthArticlesUI",
    "/System/Library/PrivateFrameworks/HealthHearing.framework/HealthHearing",
    "/System/Library/PrivateFrameworks/HealthMedicationsExperience.framework/HealthMedicationsExperience",
    "/System/Library/PrivateFrameworks/HealthMedicationsUI.framework/HealthMedicationsUI",
    "/System/Library/PrivateFrameworks/HealthMedicationsVisionUI.framework/HealthMedicationsVisionUI",
    "/System/Library/PrivateFrameworks/HealthMedicationsWidgetUI.framework/HealthMedicationsWidgetUI",
    "/System/Library/PrivateFrameworks/HealthMobilityUI.framework/HealthMobilityUI",
    "/System/Library/PrivateFrameworks/HealthRecordsConceptsSupport.framework/HealthRecordsConceptsSupport",
    "/System/Library/PrivateFrameworks/HealthRecordsUI.framework/HealthRecordsUI",
    "/System/Library/PrivateFrameworks/HealthRecordsWalletSupport.framework/HealthRecordsWalletSupport",
    "/System/Library/PrivateFrameworks/HealthVisualization.framework/HealthVisualization",
    "/System/Library/PrivateFrameworks/RespiratoryHealthUI.framework/RespiratoryHealthUI",
    "/System/Library/Health/Plugins/HealthAppPlugin.bundle/HealthAppPlugin",
    "/System/Library/PrivateFrameworks/DashBoard.framework/DashBoard",
)

# PrivateFrameworks whose disk resources (HealthApp.momd, MLModels, Launch Screen.storyboardc, Assets.car, healthappd, etc.)
# are missing or emptied in iPadOS 16.7.16 RootFS.
HEALTH_RESOURCE_FRAMEWORKS: tuple[str, ...] = (
    "CompanionHealthDaemon.framework",
    "HealthAppSupport.framework",
    "HealthArticlesGeneration.framework",
    "HealthArticlesUI.framework",
    "HealthExperience.framework",
    "HealthHearing.framework",
    "HealthHearingDaemon.framework",
    "HealthMedicationsExperience.framework",
    "HealthMedicationsUI.framework",
    "HealthMedicationsVisionUI.framework",
    "HealthMedicationsWidgetUI.framework",
    "HealthMenstrualCyclesUI.framework",
    "HealthMobilityUI.framework",
    "HealthPlatformCore.framework",
    "HealthPluginHost.framework",
    "HealthRecordServices.framework",
    "HealthRecordsConceptsSupport.framework",
    "HealthRecordsDaemon.framework",
    "HealthRecordsExtraction.framework",
    "HealthRecordsUI.framework",
    "HealthRecordsWalletSupport.framework",
    "HealthToolbox.framework",
    "HealthVisualization.framework",
    "RespiratoryHealthUI.framework",
    "SleepDaemon.framework",
    "SleepWidgetUI.framework",
    "DashBoard.framework",
)

CARPLAY_IP8_RESOURCE_DIRS: tuple[str, ...] = (
    "Applications/CarPlaySettings.app",
    "Applications/CarPlaySplashScreen.app",
    "Applications/CarPlayWallpaper.app",
    "System/Library/CoreServices/CarPlay.app",
    "System/Library/CoreServices/CarPlayTemplateUIHost.app",
    "System/Library/PreferenceBundles/CarKitSettings.bundle",
    "private/var/MobileAsset/PreinstalledAssetsV2/InstallWithOs/com_apple_MobileAsset_CarExperienceAssets",
)

CARPLAY_IP8_LAUNCHDAEMONS: tuple[str, ...] = (
    "com.apple.CarPlayApp.plist",
    "com.apple.carkitd.plist",
)

HEALTH_IP8_RESOURCE_PREFIXES: tuple[str, ...] = (
    "System/Library/Health/FeedItemPlugins/",
    "System/Library/Health/Plugins/HealthAppPlugin.bundle/",
    "System/Library/Health/Assets/ActivitySharingAssets.bundle/",
    *(f"{d}/" for d in CARPLAY_IP8_RESOURCE_DIRS),
    *(f"System/Library/PrivateFrameworks/{fw}/" for fw in HEALTH_RESOURCE_FRAMEWORKS),
)

HEALTH_IP8_RESOURCE_EXACT: tuple[str, ...] = (
    "System/Library/LaunchDaemons/com.apple.healthappd.plist",
    *(f"System/Library/LaunchDaemons/{pl}" for pl in CARPLAY_IP8_LAUNCHDAEMONS),
)

def _copy_entry(src: Path, dst: Path, overwrite: bool = False) -> None:
    if not overwrite and (dst.exists() or dst.is_symlink()):
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.is_symlink():
        if dst.exists() or dst.is_symlink():
            dst.unlink()
        os.symlink(os.readlink(src), dst)
    elif src.is_dir():
        dst.mkdir(parents=True, exist_ok=True)
        for child in src.iterdir():
            _copy_entry(child, dst / child.name, overwrite=overwrite)
    else:
        if dst.exists() or dst.is_symlink():
            dst.unlink()
        shutil.copy2(src, dst)

def _ensure_macho_exec_bits(root_dir: Path) -> None:
    macho_magics = (b"\xcf\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca")
    for cur_root, _dirs, files in os.walk(root_dir):
        for fn in files:
            fp = Path(cur_root) / fn
            if fp.is_symlink():
                continue
            try:
                if fp.stat().st_size < 32:
                    continue
                with open(fp, "rb") as f:
                    hdr = f.read(4)
                if hdr in macho_magics:
                    os.chmod(fp, 0o755)
            except OSError:
                pass


def stage_health_resources(
    ip8_rootfs: Path,
    out_root: Path,
    ipad_rootfs: Path | None = None,
    ipad_existing_paths: set[str] | None = None,
) -> int:
    copied_groups = 0
    ipad_top_by_fw: dict[str, set[str]] = {}
    if ipad_existing_paths:
        pf_pref = "System/Library/PrivateFrameworks/"
        for p in ipad_existing_paths:
            if p.startswith(pf_pref):
                rest = p[len(pf_pref):]
                parts = rest.split("/", 2)
                if len(parts) >= 2 and parts[1]:
                    ipad_top_by_fw.setdefault(parts[0], set()).add(parts[1])

    # 1. Missing/emptied PrivateFrameworks resources
    ip8_pf = ip8_rootfs / "System/Library/PrivateFrameworks"
    ipad_pf = (ipad_rootfs / "System/Library/PrivateFrameworks") if ipad_rootfs else None
    out_pf = out_root / "System/Library/PrivateFrameworks"
    for fw in HEALTH_RESOURCE_FRAMEWORKS:
        s_dir = ip8_pf / fw
        if not s_dir.is_dir():
            continue
        d_ipad = (ipad_pf / fw) if ipad_pf else None
        existing_on_ipad = set(os.listdir(d_ipad)) if (d_ipad and d_ipad.is_dir()) else set()
        if fw in ipad_top_by_fw:
            existing_on_ipad |= ipad_top_by_fw[fw]
        dst_fw = out_pf / fw
        added_any = False
        for child in s_dir.iterdir():
            if child.name in existing_on_ipad:
                continue
            _copy_entry(child, dst_fw / child.name, overwrite=True)
            added_any = True
        if added_any:
            _ensure_macho_exec_bits(dst_fw)
            copied_groups += 1

    # 2. FeedItemPlugins, HealthAppPlugin.bundle, ActivitySharingAssets.bundle
    for rel in (
        "System/Library/Health/FeedItemPlugins",
        "System/Library/Health/Plugins/HealthAppPlugin.bundle",
        "System/Library/Health/Assets/ActivitySharingAssets.bundle",
    ):
        s_p = ip8_rootfs / rel
        if s_p.is_dir():
            dst_p = out_root / rel
            _copy_entry(s_p, dst_p, overwrite=True)
            _ensure_macho_exec_bits(dst_p)
            copied_groups += 1

    # 3. healthappd & CarPlay LaunchDaemons (install in both /System/Library/LaunchDaemons and
    #    /Library/LaunchDaemons so launchd loads them on boot and via live launchctl load)
    for pl_name in ("com.apple.healthappd.plist", *CARPLAY_IP8_LAUNCHDAEMONS):
        src_plist = ip8_rootfs / "System/Library/LaunchDaemons" / pl_name
        if src_plist.is_file():
            for dst_rel in (
                f"System/Library/LaunchDaemons/{pl_name}",
                f"Library/LaunchDaemons/{pl_name}",
            ):
                dst_p = out_root / dst_rel
                dst_p.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_plist, dst_p)
                os.chmod(dst_p, 0o644)
            copied_groups += 1

    # 4. CarPlay apps, preference bundle and MobileAsset payload
    for rel in CARPLAY_IP8_RESOURCE_DIRS:
        s_p = ip8_rootfs / rel
        if s_p.is_dir():
            dst_p = out_root / rel
            _copy_entry(s_p, dst_p, overwrite=True)
            _ensure_macho_exec_bits(dst_p)
            copied_groups += 1

    # Ensure executable bits on copied helper daemons
    for exec_rel in (
        "System/Library/PrivateFrameworks/HealthPluginHost.framework/healthappd",
        "System/Library/PrivateFrameworks/HealthRecordServices.framework/healthrecordsd",
    ):
        ep = out_root / exec_rel
        if ep.is_file():
            os.chmod(ep, 0o755)
    return copied_groups

def write_clean_tgz(stage_root: Path, out_tgz: Path) -> None:
    out_tgz.parent.mkdir(parents=True, exist_ok=True)
    tmp_tgz = out_tgz.with_suffix(out_tgz.suffix + ".tmp")

    def _norm(ti: tarfile.TarInfo) -> tarfile.TarInfo:
        ti.uid = 0
        ti.gid = 0
        ti.uname = "root"
        ti.gname = "wheel"
        ti.pax_headers = {}
        return ti

    with tarfile.open(tmp_tgz, "w:gz", compresslevel=6) as tf:
        for top in ("Applications", "System", "Library", "private"):
            tp = stage_root / top
            if tp.exists():
                tf.add(tp, arcname=top, filter=_norm)
    os.replace(tmp_tgz, out_tgz)

def build_from_dirs(
    ip8_rootfs: Path,
    ip8_cache_dir: Path,
    ipad_cache_dir: Path,
    out_root: Path,
    ipad_rootfs: Path | None = None,
    out_tgz: Path | None = None,
    ipad_existing_paths: set[str] | None = None,
) -> None:
    print("[*] Loading iPhone 8 & iPad 5 16.7.16 dyld_shared_cache tables for Health.app support...")
    ip8 = DSCContext(str(ip8_cache_dir), load_slides=True)
    ipad = DSCContext(str(ipad_cache_dir), load_slides=False)

    feed_plugins = sorted(p for p in ip8.imgs if p.startswith("/System/Library/Health/FeedItemPlugins/"))
    targets = sorted(set(HEALTH_BASE_FRAMEWORKS) | set(feed_plugins))
    targets = [t for t in targets if t in ip8.imgs and t not in ipad.imgs]
    tset = set(targets)

    # Stage disk resources first so our standalone dylibs overwrite any placeholder/stub cleanly
    res_cnt = stage_health_resources(
        ip8_rootfs,
        out_root,
        ipad_rootfs=ipad_rootfs,
        ipad_existing_paths=ipad_existing_paths,
    )
    print(f"[*] Staged {res_cnt} iPhone 8 Health resource/plugin groups into {out_root}")

    print(f"[*] Extracting & relinking {len(targets)} standalone Health dylibs...")
    for t in targets:
        out_p = out_root / t.lstrip("/")
        # Remove Apple's original _CodeSignature for frameworks whose main binary is replaced
        fw_dir = out_p.parent
        cs_dir = fw_dir / "_CodeSignature"
        if cs_dir.is_dir():
            shutil.rmtree(cs_dir, ignore_errors=True)
        extract_dylib(ip8, ipad, t, str(out_p), tset)

    if out_tgz is not None:
        write_clean_tgz(out_root, out_tgz)
        print(f"[+] Wrote Health support payload archive: {out_tgz} ({out_tgz.stat().st_size / 1048576:.1f} MB)")
    else:
        print(f"[+] Health.app support ({len(targets)} standalone dylibs + resources) ready in {out_root}")

def _resolve_ipsw_dmgs(ipsw_path: Path) -> tuple[str, str]:
    """Return (rootfs_dmg_name, cryptex_sys_os_dmg_name) from IPSW BuildManifest.plist."""
    with zipfile.ZipFile(ipsw_path, "r") as zf:
        bm_name = next((n for n in zf.namelist() if n.endswith("BuildManifest.plist")), None)
        if bm_name:
            bm = plistlib.loads(zf.read(bm_name))
            for bi in bm.get("BuildIdentities", []):
                man = bi.get("Manifest", {})
                os_path = man.get("OS", {}).get("Info", {}).get("Path", "")
                sys_path = man.get("Cryptex1,SystemOS", {}).get("Info", {}).get("Path", "")
                if os_path and sys_path:
                    return os_path, sys_path
        # Fallback by DMG size: largest = RootFS (~4+ GB), second largest = Cryptex SystemOS (~2.5 GB)
        dmgs = sorted(
            [(zi.file_size, zi.filename) for zi in zf.infolist() if zi.filename.endswith(".dmg")],
            reverse=True,
        )
        if len(dmgs) < 2:
            raise RuntimeError(f"Could not identify RootFS & Cryptex OS DMGs in {ipsw_path}")
        return dmgs[0][1], dmgs[1][1]

def _extract_zip_entry(ipsw_path: Path, entry: str, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(ipsw_path, "r") as zf:
        with zf.open(entry, "r") as src, open(dst, "wb") as out:
            shutil.copyfileobj(src, out, length=4 * 1024 * 1024)

def _linux_extract_apfs_dyld_cache(apfs_tool: str, dmg_path: Path, out_cache_dir: Path) -> None:
    out_cache_dir.mkdir(parents=True, exist_ok=True)
    r = subprocess.run([apfs_tool, str(dmg_path), "ls", "/System/Library/Caches/com.apple.dyld"], capture_output=True, text=True)
    extracted = 0
    for ln in r.stdout.splitlines():
        parts = ln.split(None, 6)
        if len(parts) == 7 and parts[0].isdigit():
            name = parts[6].strip().split(" -> ", 1)[0].rstrip("/")
            if name.startswith("dyld_shared_cache_arm64") and not name.endswith(".symbols"):
                subprocess.run(
                    [apfs_tool, str(dmg_path), "extract", f"/System/Library/Caches/com.apple.dyld/{name}", str(out_cache_dir / name)],
                    check=True,
                )
                extracted += 1
    if extracted == 0:
        subprocess.run([apfs_tool, str(dmg_path), "extractall", "/System/Library/Caches/com.apple.dyld", str(out_cache_dir)], check=True)

def _linux_extract_ip8_health_resources(apfs_tool: str, dmg_path: Path, out_rootfs: Path) -> None:
    for rel in (
        "System/Library/Health/FeedItemPlugins",
        "System/Library/Health/Plugins/HealthAppPlugin.bundle",
        "System/Library/Health/Assets/ActivitySharingAssets.bundle",
        *CARPLAY_IP8_RESOURCE_DIRS,
    ):
        dst = out_rootfs / rel
        dst.mkdir(parents=True, exist_ok=True)
        subprocess.run([apfs_tool, str(dmg_path), "extractall", f"/{rel}", str(dst)], check=False)
    for fw in HEALTH_RESOURCE_FRAMEWORKS:
        rel = f"System/Library/PrivateFrameworks/{fw}"
        dst = out_rootfs / rel
        dst.mkdir(parents=True, exist_ok=True)
        subprocess.run([apfs_tool, str(dmg_path), "extractall", f"/{rel}", str(dst)], check=False)
    for pl_name in ("com.apple.healthappd.plist", *CARPLAY_IP8_LAUNCHDAEMONS):
        pl_dst = out_rootfs / "System/Library/LaunchDaemons" / pl_name
        pl_dst.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([apfs_tool, str(dmg_path), "extract", f"/System/Library/LaunchDaemons/{pl_name}", str(pl_dst)], check=False)

def build_from_ipsws(ip8_ipsw: Path, ipad_ipsw: Path, out_tgz: Path, apfs_tool_arg: str = "") -> None:
    ip8_rfs_name, ip8_sys_name = _resolve_ipsw_dmgs(ip8_ipsw)
    ipad_rfs_name, ipad_sys_name = _resolve_ipsw_dmgs(ipad_ipsw)
    mounts: list[Path] = []
    with tempfile.TemporaryDirectory(prefix="yigitz_health_") as td_s:
        td = Path(td_s)
        stage_root = td / "stage_root"
        stage_root.mkdir()
        try:
            print(f"[*] Extracting iPhone 8 & iPad 5 16.7.16 DMGs for Health.app support (one-time)...")
            ip8_rfs_dmg = td / "ip8_rootfs.dmg"
            ip8_sys_dmg = td / "ip8_sys.dmg"
            ipad_sys_dmg = td / "ipad_sys.dmg"
            _extract_zip_entry(ip8_ipsw, ip8_rfs_name, ip8_rfs_dmg)
            _extract_zip_entry(ip8_ipsw, ip8_sys_name, ip8_sys_dmg)
            _extract_zip_entry(ipad_ipsw, ipad_sys_name, ipad_sys_dmg)

            if platform.system() == "Darwin":
                ipad_rfs_dmg = td / "ipad_rootfs.dmg"
                _extract_zip_entry(ipad_ipsw, ipad_rfs_name, ipad_rfs_dmg)
                mnt_ip8 = td / "mnt_ip8"
                mnt_ip8_sys = td / "mnt_ip8_sys"
                mnt_ipad = td / "mnt_ipad"
                mnt_ipad_sys = td / "mnt_ipad_sys"
                for dmg, mp in (
                    (ip8_rfs_dmg, mnt_ip8),
                    (ip8_sys_dmg, mnt_ip8_sys),
                    (ipad_rfs_dmg, mnt_ipad),
                    (ipad_sys_dmg, mnt_ipad_sys),
                ):
                    mp.mkdir()
                    subprocess.run(
                        ["hdiutil", "attach", "-readonly", "-noverify", "-noautoopen", "-nobrowse", "-mountpoint", str(mp), str(dmg)],
                        check=True,
                        stdout=subprocess.DEVNULL,
                    )
                    mounts.append(mp)
                build_from_dirs(
                    ip8_rootfs=mnt_ip8,
                    ip8_cache_dir=mnt_ip8_sys / "System/Library/Caches/com.apple.dyld",
                    ipad_cache_dir=mnt_ipad_sys / "System/Library/Caches/com.apple.dyld",
                    out_root=stage_root,
                    ipad_rootfs=mnt_ipad,
                    out_tgz=out_tgz,
                )
            else:
                bundled_apfs = os.path.join(
                    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                    "tools/host_bin/linux-x86_64/apfs-tool",
                )
                apfs_tool = apfs_tool_arg or (bundled_apfs if os.path.isfile(bundled_apfs) else (shutil.which("apfs-tool") or "apfs-tool"))
                ip8_cdir = td / "ip8_cache"
                ipad_cdir = td / "ipad_cache"
                ip8_rdir = td / "ip8_rootfs"
                ipad_rdir = td / "ipad_rootfs"
                _linux_extract_apfs_dyld_cache(apfs_tool, ip8_sys_dmg, ip8_cdir)
                ip8_sys_dmg.unlink(missing_ok=True)
                _linux_extract_apfs_dyld_cache(apfs_tool, ipad_sys_dmg, ipad_cdir)
                ipad_sys_dmg.unlink(missing_ok=True)
                _linux_extract_ip8_health_resources(apfs_tool, ip8_rfs_dmg, ip8_rdir)
                ip8_rfs_dmg.unlink(missing_ok=True)
                # Extract iPad 5 PrivateFrameworks inventory/existing files for clean diff
                ipad_rfs_dmg = td / "ipad_rootfs.dmg"
                _extract_zip_entry(ipad_ipsw, ipad_rfs_name, ipad_rfs_dmg)
                for fw in HEALTH_RESOURCE_FRAMEWORKS:
                    rel = f"System/Library/PrivateFrameworks/{fw}"
                    dst = ipad_rdir / rel
                    r_ls = subprocess.run([apfs_tool, str(ipad_rfs_dmg), "ls", f"/{rel}"], capture_output=True, text=True)
                    if r_ls.returncode == 0:
                        dst.mkdir(parents=True, exist_ok=True)
                        for ln in r_ls.stdout.splitlines():
                            parts = ln.split(None, 6)
                            if len(parts) == 7 and parts[0].isdigit():
                                nm = parts[6].strip().split(" -> ", 1)[0].rstrip("/")
                                if nm and nm not in (".", ".."):
                                    (dst / nm).touch()
                ipad_rfs_dmg.unlink(missing_ok=True)
                build_from_dirs(
                    ip8_rootfs=ip8_rdir,
                    ip8_cache_dir=ip8_cdir,
                    ipad_cache_dir=ipad_cdir,
                    out_root=stage_root,
                    ipad_rootfs=ipad_rdir,
                    out_tgz=out_tgz,
                )
        finally:
            for mp in reversed(mounts):
                subprocess.run(["hdiutil", "detach", "-force", str(mp)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

def main() -> None:
    ap = argparse.ArgumentParser(description="Build standalone iPhone 16.7.16 Health.app support for iPadOS 16.7.16 RootFS")
    ap.add_argument("--ip8-rootfs", default="", help="Mounted/extracted iPhone 8 16.7.16 RootFS directory")
    ap.add_argument("--ip8-cache-dir", default="", help="Directory containing iPhone 8 16.7.16 dyld_shared_cache_arm64*")
    ap.add_argument("--ipad-rootfs", default="", help="Mounted/extracted iPad 5 16.7.16 RootFS directory (optional)")
    ap.add_argument("--ipad-cache-dir", default="", help="Directory containing iPad 5 16.7.16 dyld_shared_cache_arm64*")
    ap.add_argument("--out-root", default="", help="Target RootFS directory to write Health support into")
    ap.add_argument("--ip8-ipsw", default="", help="iPhone 8 16.7.16 IPSW path (standalone archive mode)")
    ap.add_argument("--ipad-ipsw", default="", help="iPad 5 16.7.16 IPSW path (standalone archive mode)")
    ap.add_argument("--out-tgz", default="", help="Output .tgz archive path")
    ap.add_argument("--apfs-tool", default="", help="Optional path to Linux apfs-tool binary")
    args = ap.parse_args()

    if args.ip8_ipsw and args.ipad_ipsw:
        if not args.out_tgz:
            ap.error("--out-tgz is required with --ip8-ipsw / --ipad-ipsw")
        build_from_ipsws(Path(args.ip8_ipsw), Path(args.ipad_ipsw), Path(args.out_tgz), apfs_tool_arg=args.apfs_tool)
        return

    if args.ip8_rootfs and args.ip8_cache_dir and args.ipad_cache_dir and args.out_root:
        build_from_dirs(
            ip8_rootfs=Path(args.ip8_rootfs),
            ip8_cache_dir=Path(args.ip8_cache_dir),
            ipad_cache_dir=Path(args.ipad_cache_dir),
            out_root=Path(args.out_root),
            ipad_rootfs=Path(args.ipad_rootfs) if args.ipad_rootfs else None,
            out_tgz=Path(args.out_tgz) if args.out_tgz else None,
        )
        return

    ap.error("Provide either (--ip8-rootfs, --ip8-cache-dir, --ipad-cache-dir, --out-root) or (--ip8-ipsw, --ipad-ipsw, --out-tgz)")

if __name__ == "__main__":
    main()

#!/usr/bin/env python3
from __future__ import annotations
import argparse
import os
import struct
import subprocess
import sys

MH_MAGIC_64 = 0xFEEDFACF
CPU_ARM64 = 0x0100000C
LC_SEGMENT_64 = 0x19
LC_DYLD_CHAINED_FIXUPS = 0x80000034
S_ATTR_PURE_INSTRUCTIONS = 0x80000000
S_ATTR_SOME_INSTRUCTIONS = 0x00000400

NOP = 0xD503201F
RET = 0xD65F03C0
CLREX = 0xD5033F5F

def enc_b(src: int, dst: int) -> int:
    d = dst - src
    assert (d & 3) == 0 and -(1 << 27) <= d < (1 << 27), f"B out of range {hex(src)} -> {hex(dst)}"
    return 0x14000000 | ((d >> 2) & 0x03FFFFFF)

def enc_cbnz(reg: int, cur_idx: int, tgt_idx: int, is64: bool = False) -> int:
    imm = tgt_idx - cur_idx
    return (0xB5000000 if is64 else 0x35000000) | ((imm & 0x7FFFF) << 5) | (reg & 31)

def enc_b_ne(cur_idx: int, tgt_idx: int) -> int:
    imm = tgt_idx - cur_idx
    return 0x54000001 | ((imm & 0x7FFFF) << 5)

def pick_scratch(used: set[int], count: int) -> list[int]:
    out = [r for r in range(9, 18) if r not in used]
    assert len(out) >= count, f"Not enough scratch regs (used={used})"
    return out[:count]

def classify_lse(w: int):
    if (w & 0x3F200C00) != 0x38200000:
        return None
    opc = (w >> 12) & 0xF
    op_map = {0: "add", 1: "clr", 2: "eor", 3: "set", 8: "swp"}
    if opc not in op_map:
        return None
    sz = (w >> 30) & 3
    rs = (w >> 16) & 31
    rn = (w >> 5) & 31
    rt = w & 31
    if rn == 31:
        raise RuntimeError(f"Unsupported LSE atomic on [sp]: {hex(w)}")
    return (sz, op_map[opc], rs, rn, rt)

def classify_cas(w: int):
    if (w & 0x3FA07C00) != 0x08A07C00:
        return None
    sz = (w >> 30) & 3
    rs = (w >> 16) & 31
    rn = (w >> 5) & 31
    rt = w & 31
    if rn == 31:
        raise RuntimeError(f"Unsupported CAS on [sp]: {hex(w)}")
    return (sz, rs, rn, rt)

def build_lse_stub(site_off: int, stub_off: int, sz: int, op: str, rs: int, rn: int, rt: int) -> list[int]:
    a, b, c = pick_scratch({rs, rn, rt}, 3)
    is64 = (sz == 3)
    ins = [
        0xD10403FF,
        0xA90003E0 | (b << 10) | a,
        0xF9000BE0 | c,
    ]
    loop_idx = len(ins)
    ldaxr_op = {0: 0x085FFC00, 1: 0x485FFC00, 2: 0x885FFC00, 3: 0xC85FFC00}[sz]
    ins.append(ldaxr_op | (rn << 5) | a)
    sf = 0x80000000 if is64 else 0
    if op == "swp":
        ins.append((0xAA0003E0 if is64 else 0x2A0003E0) | (rs << 16) | b)
    elif op == "add":
        ins.append((sf | 0x0B000000) | (rs << 16) | (a << 5) | b)
    elif op == "clr":
        ins.append((sf | 0x0A200000) | (rs << 16) | (a << 5) | b)
    elif op == "eor":
        ins.append((sf | 0x4A000000) | (rs << 16) | (a << 5) | b)
    elif op == "set":
        ins.append((sf | 0x2A000000) | (rs << 16) | (a << 5) | b)
    stlxr_op = {0: 0x0800FC00, 1: 0x4800FC00, 2: 0x8800FC00, 3: 0xC800FC00}[sz]
    ins.append(stlxr_op | (c << 16) | (rn << 5) | b)
    ins.append(enc_cbnz(c, len(ins), loop_idx, False))
    if rt != 31:
        ins.append((0xAA0003E0 if is64 else 0x2A0003E0) | (a << 16) | rt)
    ins.extend([
        0xF9400BE0 | c,
        0xA94003E0 | (b << 10) | a,
        0x910403FF,
    ])
    ins.append(enc_b(stub_off + len(ins) * 4, site_off + 4))
    return ins

def build_cas_stub(site_off: int, stub_off: int, sz: int, rs: int, rn: int, rt: int) -> list[int]:
    st, old, cv, fl = pick_scratch({rs, rn, rt}, 4)
    is64 = (sz == 3)
    ins = [
        0xD10403FF,
        0xA90003E0 | (old << 10) | st,
        0xA90103E0 | (fl << 10) | cv,
        0xD53B4200 | fl,
    ]
    if sz == 0:
        ins.append(0x53001C00 | (rs << 5) | cv)
    elif sz == 1:
        ins.append(0x53003C00 | (rs << 5) | cv)
    elif sz == 2:
        ins.append(0x2A0003E0 | (rs << 16) | cv)
    else:
        ins.append(0xAA0003E0 | (rs << 16) | cv)

    loop_idx = len(ins)
    ldaxr_op = {0: 0x085FFC00, 1: 0x485FFC00, 2: 0x885FFC00, 3: 0xC85FFC00}[sz]
    ins.append(ldaxr_op | (rn << 5) | old)
    ins.append((0xEB00001F if is64 else 0x6B00001F) | (cv << 16) | (old << 5))
    bne_idx = len(ins)
    ins.append(0)
    stlxr_op = {0: 0x0800FC00, 1: 0x4800FC00, 2: 0x8800FC00, 3: 0xC800FC00}[sz]
    ins.append(stlxr_op | (st << 16) | (rn << 5) | rt)
    ins.append(enc_cbnz(st, len(ins), loop_idx, False))
    b_done_idx = len(ins)
    ins.append(0)
    fail_idx = len(ins)
    ins.append(CLREX)
    done_idx = len(ins)
    ins[bne_idx] = enc_b_ne(bne_idx, fail_idx)
    ins[b_done_idx] = enc_b(stub_off + b_done_idx * 4, stub_off + done_idx * 4)

    if rs != 31:
        ins.append((0xAA0003E0 if is64 else 0x2A0003E0) | (old << 16) | rs)
    ins.extend([
        0xD51B4200 | fl,
        0xA94103E0 | (fl << 10) | cv,
        0xA94003E0 | (old << 10) | st,
        0x910403FF,
    ])
    ins.append(enc_b(stub_off + len(ins) * 4, site_off + 4))
    return ins

def build_fcmp16_stub(site_off: int, stub_off: int, w: int) -> list[int]:
    rn = (w >> 5) & 31
    rm = (w >> 16) & 31
    opc = (w >> 3) & 3
    is_zero = bool(w & 8)
    is_e = bool(w & 16)
    free_fp = [r for r in (28, 29, 30, 31) if r != rn and (is_zero or r != rm)]
    a, c = free_fp[0], free_fp[1]
    ins = [
        0xD10083FF,
        0x6D0003E0 | (c << 10) | a,
        0x1EE24000 | (rn << 5) | a,
    ]
    if is_zero:
        ins.append((0x1E202018 if is_e else 0x1E202008) | (a << 5))
    else:
        ins.append(0x1EE24000 | (rm << 5) | c)
        ins.append((0x1E202010 if is_e else 0x1E202000) | (c << 16) | (a << 5))
    ins.extend([
        0x6D4003E0 | (c << 10) | a,
        0x910083FF,
    ])
    ins.append(enc_b(stub_off + len(ins) * 4, site_off + 4))
    return ins

def decode_fp16_imm8(imm8: int) -> int:
    sign = (imm8 >> 7) & 1
    exp = ((imm8 >> 4) & 7) ^ 4
    exp = (exp + 12) if (imm8 & 0x40) == 0 else (exp + 12)
    a = (imm8 >> 7) & 1
    b = (imm8 >> 6) & 1
    nb = 1 - b
    e5 = (nb << 4) | (b << 3) | (b << 2) | ((imm8 >> 4) & 3)
    m10 = (imm8 & 0xF) << 6
    return (a << 15) | (e5 << 10) | m10

def convert_chained_fixups(buf: bytearray, cf_off: int, cf_sz: int, base_vm: int) -> int:
    _, starts_off, _, _, _, _, _ = struct.unpack_from("<7I", buf, cf_off)
    st_base = cf_off + starts_off
    seg_count = struct.unpack_from("<I", buf, st_base)[0]
    converted = 0
    for si in range(seg_count):
        seg_rel = struct.unpack_from("<I", buf, st_base + 4 + si * 4)[0]
        if seg_rel == 0:
            continue
        sp = st_base + seg_rel
        _, page_size, ptr_fmt, seg_off, _, page_count = struct.unpack_from("<IHHQI H", buf, sp)
        if ptr_fmt == 6:
            continue
        if ptr_fmt not in (1, 9, 12):
            raise RuntimeError(f"Unsupported chained pointer format {ptr_fmt} in seg {si}")
        struct.pack_into("<H", buf, sp + 6, 6)
        for pi in range(page_count):
            start = struct.unpack_from("<H", buf, sp + 22 + pi * 2)[0]
            if start == 0xFFFF:
                continue
            if start & 0x8000:
                raise RuntimeError(f"Unsupported multi-start page {pi} in seg {si}")
            pos = seg_off + pi * page_size + start
            while True:
                v = struct.unpack_from("<Q", buf, pos)[0]
                is_auth = (v >> 63) & 1
                is_bind = (v >> 62) & 1
                nxt = (v >> 51) & 0x7FF
                new_nxt = nxt * 2
                assert new_nxt < 0x1000, f"Chain next stride overflow @ {hex(pos)}"
                if is_bind:
                    ord_mask = 0xFFFFFF if ptr_fmt == 12 else 0xFFFF
                    ordinal = v & ord_mask
                    if is_auth:
                        addend = 0
                    else:
                        addend = (v >> 32) & 0x7FFFF
                        if addend & 0x40000:
                            addend -= 0x80000
                        assert 0 <= addend <= 0xFF, f"Unsupported bind addend {addend} @ {hex(pos)}"
                    nv = ordinal | (addend << 24) | (1 << 63) | (new_nxt << 51)
                else:
                    if is_auth:
                        target = v & 0xFFFFFFFF
                        high8 = 0
                    else:
                        target = v & 0x7FFFFFFFFFF
                        high8 = (v >> 43) & 0xFF
                        if ptr_fmt == 1:
                            target -= base_vm
                    assert 0 <= target < (1 << 36), f"Rebase target overflow {hex(target)} @ {hex(pos)}"
                    nv = target | (high8 << 36) | (new_nxt << 51)
                struct.pack_into("<Q", buf, pos, nv)
                converted += 1
                if nxt == 0:
                    break
                pos += nxt * 8
    return converted

def retarget_binary(path: str, resign_ident: str | None = None, ent_plist: str | None = None) -> bool:
    buf = bytearray(open(path, "rb").read())
    if len(buf) < 32:
        return False
    magic, cputype, cpusub, _, ncmds, sizeofcmds, _, _ = struct.unpack_from("<8I", buf, 0)
    if magic != MH_MAGIC_64 or cputype != CPU_ARM64 or (cpusub & 0xFF) != 2:
        return False

    import macho_lc
    macho_lc.strip_sig(path)
    buf = bytearray(open(path, "rb").read())
    magic, cputype, cpusub, _, ncmds, sizeofcmds, _, _ = struct.unpack_from("<8I", buf, 0)

    struct.pack_into("<I", buf, 8, 0)

    off = 32
    text_seg = None
    code_sects = []
    min_code_off = len(buf)
    max_text_end = 0
    cf_loc = None
    for _ in range(ncmds):
        cmd, sz = struct.unpack_from("<2I", buf, off)
        if cmd == LC_SEGMENT_64:
            sname = buf[off+8:off+24].split(b"\x00", 1)[0].decode("latin1")
            vm, vmsz, foff, fsz, _, _, nsects, _ = struct.unpack_from("<4Q4I", buf, off+24)
            if sname == "__TEXT":
                text_seg = (vm, vmsz, foff, fsz)
            sp = off + 72
            for _ in range(nsects):
                s_off, s_sz, s_flags = struct.unpack_from("<I", buf, sp+48)[0], struct.unpack_from("<Q", buf, sp+40)[0], struct.unpack_from("<I", buf, sp+64)[0]
                if sname == "__TEXT":
                    if s_off > 0 and s_off < min_code_off:
                        min_code_off = s_off
                    if s_off + s_sz > max_text_end:
                        max_text_end = s_off + s_sz
                if s_flags & (S_ATTR_PURE_INSTRUCTIONS | S_ATTR_SOME_INSTRUCTIONS):
                    code_sects.append((s_off, s_sz))
                sp += 80
        elif cmd == LC_DYLD_CHAINED_FIXUPS:
            cf_loc = struct.unpack_from("<2I", buf, off+8)
        off += sz

    assert text_seg is not None and text_seg[2] == 0, f"Unexpected __TEXT layout in {path}"
    base_vm, _, _, text_fsz = text_seg

    hdr_lo = (32 + sizeofcmds + 256 + 3) & ~3
    hdr_hi = min_code_off & ~3
    tail_lo = (max_text_end + 15) & ~15
    tail_hi = text_fsz & ~3

    caves = []
    if hdr_hi > hdr_lo:
        caves.append([hdr_lo, hdr_hi])
    if tail_hi > tail_lo:
        caves.append([tail_lo, tail_hi])

    def alloc_stub(n_words: int) -> int:
        need = n_words * 4
        for cv in caves:
            if cv[1] - cv[0] >= need:
                pos = cv[1] - need
                if all(b == 0 for b in buf[pos : pos + need]):
                    cv[1] = pos
                    return pos
        raise RuntimeError(f"Out of zero cave space in {path} (need {need} B)")

    stats = {"pac": 0, "lse": 0, "cas": 0, "fp16": 0, "fixups": 0}
    for s_off, s_sz in code_sects:
        for pos in range(s_off, s_off + s_sz - 3, 4):
            w = struct.unpack_from("<I", buf, pos)[0]
            if w in (0xD65F0BFF, 0xD65F0FFF):
                struct.pack_into("<I", buf, pos, RET)
                stats["pac"] += 1
                continue
            if (w & 0xFEDFF800) == 0xD61F0800:
                struct.pack_into("<I", buf, pos, 0xD61F0000 | (w & 0x00200000) | (w & 0x3E0))
                stats["pac"] += 1
                continue
            if (w & 0xFFFF0000) == 0xDAC10000 and ((w >> 10) & 0x3F) <= 0x11:
                struct.pack_into("<I", buf, pos, NOP)
                stats["pac"] += 1
                continue
            lse = classify_lse(w)
            if lse:
                sz, op, rs, rn, rt = lse
                n_w = len(build_lse_stub(pos, pos, sz, op, rs, rn, rt))
                st_off = alloc_stub(n_w)
                code = build_lse_stub(pos, st_off, sz, op, rs, rn, rt)
                for i, ci in enumerate(code):
                    struct.pack_into("<I", buf, st_off + i * 4, ci)
                struct.pack_into("<I", buf, pos, enc_b(pos, st_off))
                stats["lse"] += 1
                continue
            cas = classify_cas(w)
            if cas:
                sz, rs, rn, rt = cas
                n_w = len(build_cas_stub(pos, pos, sz, rs, rn, rt))
                st_off = alloc_stub(n_w)
                code = build_cas_stub(pos, st_off, sz, rs, rn, rt)
                for i, ci in enumerate(code):
                    struct.pack_into("<I", buf, st_off + i * 4, ci)
                struct.pack_into("<I", buf, pos, enc_b(pos, st_off))
                stats["cas"] += 1
                continue
            if (w & 0xFFE00C00) == 0x1EE00C00:
                struct.pack_into("<I", buf, pos, w ^ 0x00C00000)
                stats["fp16"] += 1
                continue
            if (w & 0xFFFFFC00) in (0x1EE60000, 0x1EE70000):
                struct.pack_into("<I", buf, pos, w ^ 0x00C00000)
                stats["fp16"] += 1
                continue
            if (w & 0xFFE01FE0) == 0x1EE01000:
                imm8 = (w >> 13) & 0xFF
                h = decode_fp16_imm8(imm8)
                assert (h & 0xFF) == 0, f"Unsupported FP16 imm {hex(h)} @ {hex(pos)}"
                hi = (h >> 8) & 0xFF
                rd = w & 31
                a = (hi >> 7) & 1; b = (hi >> 6) & 1; c = (hi >> 5) & 1
                defgh = hi & 0x1F
                movi = 0x0F00A400 | (a << 18) | (b << 17) | (c << 16) | (defgh << 5) | rd
                struct.pack_into("<I", buf, pos, movi)
                stats["fp16"] += 1
                continue
            if (w & 0xFFE0FC07) == 0x1EE02000:
                is_zero = bool(w & 8)
                n_w = 7 if is_zero else 8
                st_off = alloc_stub(n_w)
                code = build_fcmp16_stub(pos, st_off, w)
                assert len(code) == n_w
                for i, ci in enumerate(code):
                    struct.pack_into("<I", buf, st_off + i * 4, ci)
                struct.pack_into("<I", buf, pos, enc_b(pos, st_off))
                stats["fp16"] += 1
                continue

    if cf_loc and cf_loc[1] > 0:
        stats["fixups"] = convert_chained_fixups(buf, cf_loc[0], cf_loc[1], base_vm)

    open(path, "wb").write(buf)
    if resign_ident:
        import a10_host
        a10_host.sign_macho(path, resign_ident, ent_plist=ent_plist, der=True)
    print(f"OK retargeted {os.path.basename(path)}: {stats}", flush=True)
    return True

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("binary")
    ap.add_argument("--ident", default=None)
    ap.add_argument("--ent", default=None)
    a = ap.parse_args()
    retarget_binary(a.binary, a.ident, a.ent)

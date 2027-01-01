#!/usr/bin/env python3
from __future__ import annotations
import argparse
import ctypes
import os
import shutil
import struct
import subprocess
import sys
import tempfile
from dataclasses import dataclass

_SCAN18_FN = False


def _load_c_scan18():
    global _SCAN18_FN
    if _SCAN18_FN is not False:
        return _SCAN18_FN
    if os.environ.get("YGR_DISABLE_C_SCAN") == "1":
        _SCAN18_FN = None
        return None
    try:
        repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
        c_src = os.path.join(repo_root, "targets", "d111_ios26", "tools", "ygr_arm64_fast.c")
        h_src = os.path.join(repo_root, "targets", "d111_ios26", "tools", "ygr_neon_fp16_lower.h")
        if not os.path.isfile(c_src):
            _SCAN18_FN = None
            return None
        ht_dir = os.path.join(repo_root, "build", "d111_ios26", "host_tools")
        os.makedirs(ht_dir, exist_ok=True)
        ext = ".dylib" if sys.platform == "darwin" else ".so"
        so_path = os.path.join(ht_dir, f"libygr_arm64_scan{ext}")
        need = not os.path.isfile(so_path)
        if not need:
            mt = os.path.getmtime(so_path)
            if os.path.getmtime(c_src) > mt or (os.path.isfile(h_src) and os.path.getmtime(h_src) > mt):
                need = True
        if need:
            cc = "/usr/bin/clang" if os.path.isfile("/usr/bin/clang") else (shutil.which("clang") or shutil.which("gcc") or shutil.which("cc"))
            if cc:
                fd, tmp_so = tempfile.mkstemp(prefix=".ygr_scan18_", suffix=ext, dir=ht_dir)
                os.close(fd)
                try:
                    subprocess.check_call(
                        [cc, "-O3", "-shared", "-fPIC", "-DYGR_ARM64_SHARED_LIB", "-Wall", "-Wextra", c_src, "-o", tmp_so],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    os.replace(tmp_so, so_path)
                    tmp_so = ""
                finally:
                    if tmp_so and os.path.exists(tmp_so):
                        os.unlink(tmp_so)
        if os.path.isfile(so_path):
            lib = ctypes.CDLL(so_path)
            fn = lib.ygr_scan_unsupported_offsets_18
            fn.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_uint32), ctypes.c_size_t]
            fn.restype = ctypes.c_size_t
            _SCAN18_FN = fn
            return fn
    except Exception:
        pass
    _SCAN18_FN = None
    return None

MH_MAGIC_64 = 0xFEEDFACF
CPU_TYPE_ARM64 = 0x0100000C
LC_SEGMENT_64 = 0x19
LC_DYLD_CHAINED_FIXUPS = 0x80000034
SECT_CODE_MASK = 0x80000400

INSN_NOP = 0xD503201F
INSN_RET = 0xD65F03C0
INSN_CLREX = 0xD5033F5F


def _encode_branch(pc: int, target: int) -> int:
    delta = target - pc
    if (delta & 3) != 0 or not (-(1 << 27) <= delta < (1 << 27)):
        raise ValueError(f"Branch delta out of range: {hex(pc)} -> {hex(target)}")
    return 0x14000000 | ((delta >> 2) & 0x03FFFFFF)


def _encode_cond_branch(idx: int, target_idx: int, cond: int) -> int:
    return 0x54000000 | (((target_idx - idx) & 0x7FFFF) << 5) | (cond & 0xF)


def _encode_cbnz32(reg: int, idx: int, target_idx: int) -> int:
    return 0x35000000 | (((target_idx - idx) & 0x7FFFF) << 5) | (reg & 31)


def _encode_mov(dst: int, src: int, wide: bool) -> int:
    base = 0xAA0003E0 if wide else 0x2A0003E0
    return base | ((src & 31) << 16) | (dst & 31)


def _encode_ldaxr(size_code: int, addr_reg: int, dst_reg: int) -> int:
    return (size_code << 30) | 0x085FFC00 | ((addr_reg & 31) << 5) | (dst_reg & 31)


def _encode_stlxr(size_code: int, status_reg: int, addr_reg: int, val_reg: int) -> int:
    return (size_code << 30) | 0x0800FC00 | ((status_reg & 31) << 16) | ((addr_reg & 31) << 5) | (val_reg & 31)


def _alloc_temps(avoid: set[int], count: int) -> list[int]:
    regs = [r for r in range(9, 18) if r not in avoid]
    if len(regs) < count:
        raise RuntimeError(f"Insufficient scratch registers for {avoid}")
    return regs[:count]


def _fp16_imm8_bits(imm8: int) -> int:
    sign = (imm8 >> 7) & 1
    b = (imm8 >> 6) & 1
    exp5 = ((1 - b) << 4) | (b << 3) | (b << 2) | ((imm8 >> 4) & 3)
    frac10 = (imm8 & 0xF) << 6
    return (sign << 15) | (exp5 << 10) | frac10


@dataclass
class SectionSpan:
    file_off: int
    size: int


class CaveArena:
    def __init__(self, buf: bytearray, spans: list[tuple[int, int]]):
        self._buf = buf
        self._spans = [[lo, hi] for lo, hi in spans if hi > lo]

    def reserve(self, word_count: int) -> int:
        byte_len = word_count * 4
        for span in self._spans:
            if span[1] - span[0] >= byte_len:
                pos = span[1] - byte_len
                if all(v == 0 for v in self._buf[pos : pos + byte_len]):
                    span[1] = pos
                    return pos
        raise RuntimeError(f"No zero code cave available for {byte_len} bytes")


class Arm64Translator:
    LSE_OPS = {0: "add", 1: "clr", 2: "eor", 3: "set", 8: "swp"}

    def __init__(self, buf: bytearray, caves: CaveArena):
        self.buf = buf
        self.caves = caves
        self.counts = {"pac": 0, "lse": 0, "cas": 0, "fp16": 0, "fixups": 0}

    def _emit_stub(self, site: int, words: list[int], stub_off: int) -> None:
        for idx, word in enumerate(words):
            struct.pack_into("<I", self.buf, stub_off + idx * 4, word)
        struct.pack_into("<I", self.buf, site, _encode_branch(site, stub_off))

    def _make_lse_llsc(self, site: int, stub_off: int, sz: int, kind: str, rs: int, rn: int, rt: int) -> list[int]:
        t_old, t_new, t_st = _alloc_temps({rs, rn, rt}, 3)
        wide = sz == 3
        sf = 0x80000000 if wide else 0
        seq = [
            0xD10403FF,
            0xA90003E0 | (t_new << 10) | t_old,
            0xF9000BE0 | t_st,
        ]
        loop_at = len(seq)
        seq.append(_encode_ldaxr(sz, rn, t_old))
        if kind == "swp":
            seq.append(_encode_mov(t_new, rs, wide))
        elif kind == "add":
            seq.append(sf | 0x0B000000 | (rs << 16) | (t_old << 5) | t_new)
        elif kind == "clr":
            seq.append(sf | 0x0A200000 | (rs << 16) | (t_old << 5) | t_new)
        elif kind == "eor":
            seq.append(sf | 0x4A000000 | (rs << 16) | (t_old << 5) | t_new)
        elif kind == "set":
            seq.append(sf | 0x2A000000 | (rs << 16) | (t_old << 5) | t_new)
        seq.append(_encode_stlxr(sz, t_st, rn, t_new))
        seq.append(_encode_cbnz32(t_st, len(seq), loop_at))
        if rt != 31:
            seq.append(_encode_mov(rt, t_old, wide))
        seq.extend([
            0xF9400BE0 | t_st,
            0xA94003E0 | (t_new << 10) | t_old,
            0x910403FF,
        ])
        seq.append(_encode_branch(stub_off + len(seq) * 4, site + 4))
        return seq

    def _make_cas_llsc(self, site: int, stub_off: int, sz: int, rs: int, rn: int, rt: int) -> list[int]:
        t_st, t_cur, t_exp, t_nzcv = _alloc_temps({rs, rn, rt}, 4)
        wide = sz == 3
        seq = [
            0xD10403FF,
            0xA90003E0 | (t_cur << 10) | t_st,
            0xA90103E0 | (t_nzcv << 10) | t_exp,
            0xD53B4200 | t_nzcv,
        ]
        if sz == 0:
            seq.append(0x53001C00 | (rs << 5) | t_exp)
        elif sz == 1:
            seq.append(0x53003C00 | (rs << 5) | t_exp)
        else:
            seq.append(_encode_mov(t_exp, rs, wide))

        loop_at = len(seq)
        seq.append(_encode_ldaxr(sz, rn, t_cur))
        seq.append((0xEB00001F if wide else 0x6B00001F) | (t_exp << 16) | (t_cur << 5))
        miss_br = len(seq)
        seq.append(0)
        seq.append(_encode_stlxr(sz, t_st, rn, rt))
        seq.append(_encode_cbnz32(t_st, len(seq), loop_at))
        done_br = len(seq)
        seq.append(0)
        miss_at = len(seq)
        seq.append(INSN_CLREX)
        done_at = len(seq)
        seq[miss_br] = _encode_cond_branch(miss_br, miss_at, 1)
        seq[done_br] = _encode_branch(stub_off + done_br * 4, stub_off + done_at * 4)

        if rs != 31:
            seq.append(_encode_mov(rs, t_cur, wide))
        seq.extend([
            0xD51B4200 | t_nzcv,
            0xA94103E0 | (t_nzcv << 10) | t_exp,
            0xA94003E0 | (t_cur << 10) | t_st,
            0x910403FF,
        ])
        seq.append(_encode_branch(stub_off + len(seq) * 4, site + 4))
        return seq

    def _make_fcmp16_stub(self, site: int, stub_off: int, insn: int) -> list[int]:
        rn = (insn >> 5) & 31
        rm = (insn >> 16) & 31
        vs_zero = bool(insn & 8)
        signaling = bool(insn & 16)
        fp_pool = [r for r in (28, 29, 30, 31) if r != rn and (vs_zero or r != rm)]
        fa, fb = fp_pool[0], fp_pool[1]
        seq = [
            0xD10083FF,
            0x6D0003E0 | (fb << 10) | fa,
            0x1EE24000 | (rn << 5) | fa,
        ]
        if vs_zero:
            seq.append((0x1E202018 if signaling else 0x1E202008) | (fa << 5))
        else:
            seq.append(0x1EE24000 | (rm << 5) | fb)
            seq.append((0x1E202010 if signaling else 0x1E202000) | (fb << 16) | (fa << 5))
        seq.extend([
            0x6D4003E0 | (fb << 10) | fa,
            0x910083FF,
        ])
        seq.append(_encode_branch(stub_off + len(seq) * 4, site + 4))
        return seq

    def rewrite_section(self, span: SectionSpan) -> None:
        end = span.file_off + span.size - 3
        fn = _load_c_scan18()
        if fn is not None and span.size >= 4:
            src_arr = (ctypes.c_uint8 * span.size).from_buffer(self.buf, span.file_off)
            cap = max(256, span.size // 64)
            out = (ctypes.c_uint32 * cap)()
            got = int(fn(ctypes.addressof(src_arr), span.size, out, cap))
            if got > cap:
                out = (ctypes.c_uint32 * got)()
                got = int(fn(ctypes.addressof(src_arr), span.size, out, got))
            iter_offsets = (span.file_off + int(out[i]) for i in range(got))
        else:
            iter_offsets = range(span.file_off, end, 4)
        for off in iter_offsets:
            w = struct.unpack_from("<I", self.buf, off)[0]

            if w in (0xD65F0BFF, 0xD65F0FFF):
                struct.pack_into("<I", self.buf, off, INSN_RET)
                self.counts["pac"] += 1
                continue
            if (w & 0xFEDFF800) == 0xD61F0800:
                struct.pack_into("<I", self.buf, off, 0xD61F0000 | (w & 0x00200000) | (w & 0x3E0))
                self.counts["pac"] += 1
                continue
            if (w & 0xFFFF0000) == 0xDAC10000 and ((w >> 10) & 0x3F) <= 0x11:
                struct.pack_into("<I", self.buf, off, INSN_NOP)
                self.counts["pac"] += 1
                continue

            if (w & 0x3F200C00) == 0x38200000:
                opc = (w >> 12) & 0xF
                kind = self.LSE_OPS.get(opc)
                if kind is not None:
                    sz = (w >> 30) & 3
                    rs = (w >> 16) & 31
                    rn = (w >> 5) & 31
                    rt = w & 31
                    if rn == 31:
                        raise RuntimeError(f"Unsupported LSE atomic on sp at {hex(off)}")
                    nwords = len(self._make_lse_llsc(off, off, sz, kind, rs, rn, rt))
                    stub_at = self.caves.reserve(nwords)
                    self._emit_stub(off, self._make_lse_llsc(off, stub_at, sz, kind, rs, rn, rt), stub_at)
                    self.counts["lse"] += 1
                    continue

            if (w & 0x3FA07C00) == 0x08A07C00:
                sz = (w >> 30) & 3
                rs = (w >> 16) & 31
                rn = (w >> 5) & 31
                rt = w & 31
                if rn == 31:
                    raise RuntimeError(f"Unsupported CAS on sp at {hex(off)}")
                nwords = len(self._make_cas_llsc(off, off, sz, rs, rn, rt))
                stub_at = self.caves.reserve(nwords)
                self._emit_stub(off, self._make_cas_llsc(off, stub_at, sz, rs, rn, rt), stub_at)
                self.counts["cas"] += 1
                continue

            if (w & 0xFFE00C00) == 0x1EE00C00 or (w & 0xFFFFFC00) in (0x1EE60000, 0x1EE70000):
                struct.pack_into("<I", self.buf, off, w ^ 0x00C00000)
                self.counts["fp16"] += 1
                continue
            if (w & 0xFFE01FE0) == 0x1EE01000:
                bits = _fp16_imm8_bits((w >> 13) & 0xFF)
                if bits & 0xFF:
                    raise RuntimeError(f"Unsupported FP16 immediate {hex(bits)} at {hex(off)}")
                hi = (bits >> 8) & 0xFF
                rd = w & 31
                movi = (
                    0x0F00A400
                    | (((hi >> 7) & 1) << 18)
                    | (((hi >> 6) & 1) << 17)
                    | (((hi >> 5) & 1) << 16)
                    | ((hi & 0x1F) << 5)
                    | rd
                )
                struct.pack_into("<I", self.buf, off, movi)
                self.counts["fp16"] += 1
                continue
            if (w & 0xFFE0FC07) == 0x1EE02000:
                nwords = 7 if (w & 8) else 8
                stub_at = self.caves.reserve(nwords)
                self._emit_stub(off, self._make_fcmp16_stub(off, stub_at, w), stub_at)
                self.counts["fp16"] += 1
                continue


def _rewrite_chained_fixups(buf: bytearray, data_off: int, base_vm: int) -> int:
    _, starts_rel = struct.unpack_from("<2I", buf, data_off)
    img_base = data_off + starts_rel
    seg_cnt = struct.unpack_from("<I", buf, img_base)[0]
    total = 0

    for idx in range(seg_cnt):
        rel = struct.unpack_from("<I", buf, img_base + 4 + idx * 4)[0]
        if rel == 0:
            continue
        seg_hdr = img_base + rel
        _, page_sz, fmt, seg_off, _, page_cnt = struct.unpack_from("<IHHQIH", buf, seg_hdr)
        if fmt == 6:
            continue
        if fmt not in (1, 9, 12):
            raise RuntimeError(f"Unsupported chained pointer format {fmt} in segment {idx}")
        struct.pack_into("<H", buf, seg_hdr + 6, 6)

        for p_idx in range(page_cnt):
            start = struct.unpack_from("<H", buf, seg_hdr + 22 + p_idx * 2)[0]
            if start == 0xFFFF:
                continue
            if start & 0x8000:
                raise RuntimeError(f"Multi-start chained page unsupported (seg {idx}, page {p_idx})")
            cur = seg_off + p_idx * page_sz + start
            while True:
                raw = struct.unpack_from("<Q", buf, cur)[0]
                auth = (raw >> 63) & 1
                bind = (raw >> 62) & 1
                step = (raw >> 51) & 0x7FF
                out_step = step * 2
                if out_step >= 0x1000:
                    raise RuntimeError(f"Chained stride overflow at {hex(cur)}")

                if bind:
                    ordinal = raw & (0xFFFFFF if fmt == 12 else 0xFFFF)
                    if auth:
                        addend = 0
                    else:
                        addend = (raw >> 32) & 0x7FFFF
                        if addend & 0x40000:
                            addend -= 0x80000
                        if not (0 <= addend <= 0xFF):
                            raise RuntimeError(f"Bind addend out of range ({addend}) at {hex(cur)}")
                    encoded = ordinal | (addend << 24) | (1 << 63) | (out_step << 51)
                else:
                    if auth:
                        target = raw & 0xFFFFFFFF
                        hi8 = 0
                    else:
                        target = raw & 0x7FFFFFFFFFF
                        hi8 = (raw >> 43) & 0xFF
                        if fmt == 1:
                            target -= base_vm
                    if not (0 <= target < (1 << 36)):
                        raise RuntimeError(f"Rebase target overflow ({hex(target)}) at {hex(cur)}")
                    encoded = target | (hi8 << 36) | (out_step << 51)

                struct.pack_into("<Q", buf, cur, encoded)
                total += 1
                if step == 0:
                    break
                cur += step * 8
    return total


def retarget_binary(path: str, resign_ident: str | None = None, ent_plist: str | None = None) -> bool:
    raw = open(path, "rb").read()
    if len(raw) < 32:
        return False
    magic, cputype, cpusub = struct.unpack_from("<3I", raw, 0)
    if magic != MH_MAGIC_64 or cputype != CPU_TYPE_ARM64 or (cpusub & 0xFF) != 2:
        return False

    import macho_lc
    macho_lc.strip_sig(path)
    buf = bytearray(open(path, "rb").read())
    _, _, _, _, ncmds, sizeofcmds, _, _ = struct.unpack_from("<8I", buf, 0)
    struct.pack_into("<I", buf, 8, 0)

    cursor = 32
    text_vm = None
    text_fsz = 0
    first_sect = len(buf)
    last_sect_end = 0
    code_spans: list[SectionSpan] = []
    fixups_cmd = None

    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<2I", buf, cursor)
        if cmd == LC_SEGMENT_64:
            segname = buf[cursor + 8 : cursor + 24].split(b"\x00", 1)[0].decode("latin1")
            vm, _, foff, fsz, _, _, nsects, _ = struct.unpack_from("<4Q4I", buf, cursor + 24)
            if segname == "__TEXT":
                if foff != 0:
                    raise RuntimeError(f"Unexpected __TEXT fileoff {foff} in {path}")
                text_vm = vm
                text_fsz = fsz
            sc = cursor + 72
            for _ in range(nsects):
                s_sz = struct.unpack_from("<Q", buf, sc + 40)[0]
                s_off = struct.unpack_from("<I", buf, sc + 48)[0]
                s_flags = struct.unpack_from("<I", buf, sc + 64)[0]
                if segname == "__TEXT":
                    if 0 < s_off < first_sect:
                        first_sect = s_off
                    if s_off + s_sz > last_sect_end:
                        last_sect_end = s_off + s_sz
                if s_flags & SECT_CODE_MASK:
                    code_spans.append(SectionSpan(s_off, s_sz))
                sc += 80
        elif cmd == LC_DYLD_CHAINED_FIXUPS:
            fixups_cmd = struct.unpack_from("<2I", buf, cursor + 8)
        cursor += cmdsize

    if text_vm is None:
        raise RuntimeError(f"Missing __TEXT segment in {path}")

    caves = CaveArena(
        buf,
        [
            ((32 + sizeofcmds + 256 + 3) & ~3, first_sect & ~3),
            ((last_sect_end + 15) & ~15, text_fsz & ~3),
        ],
    )
    translator = Arm64Translator(buf, caves)
    for span in code_spans:
        translator.rewrite_section(span)

    if fixups_cmd and fixups_cmd[1] > 0:
        translator.counts["fixups"] = _rewrite_chained_fixups(buf, fixups_cmd[0], text_vm)

    open(path, "wb").write(buf)
    if resign_ident:
        import a10_host
        a10_host.sign_macho(path, resign_ident, ent_plist=ent_plist, der=True)
    print(f"OK retargeted {os.path.basename(path)}: {translator.counts}", flush=True)
    return True


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("binary")
    ap.add_argument("--ident", default=None)
    ap.add_argument("--ent", default=None)
    ns = ap.parse_args()
    retarget_binary(ns.binary, ns.ident, ns.ent)

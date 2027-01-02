#!/usr/bin/env python3
"""Bulk multiprocessing Mach-O ARMv8.3-A (arm64e) -> ARMv8.0-A (arm64 / T8010) translator.

Extends targets/d111_ios18/tools/ygr_arm64_retarget.py for iOS 26.7.5 (23H250) mounted DMGs:
- Reuses Arm64Translator / CaveArena / _rewrite_chained_fixups and extends opcode coverage
  to PACGA, LDRAA/LDRAB, LDAPR*, LSE min/max, CASP, FJCVTZS, full scalar FP16, and fmt=7 fixups.
- CFG-proven x30-dead shared helper deduplication + automatic __YGR_STUBS R|X segment fallback
  when built-in __TEXT zero caves are smaller than required stub space.
- Detects and breaks hardlinks cleanly via same-directory atomic temp-write + os.replace.
- Preserves original CodeDirectory identifier and XML entitlements, rebuilding ad-hoc DER signatures
  via a10_host.sign_macho(..., der=True).
"""
from __future__ import annotations

import argparse
import concurrent.futures
import ctypes
import json
import os
import plistlib
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

TOOLS_26_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_26_DIR.parents[2]
TOOLS_18_DIR = REPO_ROOT / "targets" / "d111_ios18" / "tools"
SCRIPTS_DIR = REPO_ROOT / "scripts"
HOST_TOOLS_DIR = REPO_ROOT / "build" / "d111_ios26" / "host_tools"
FAST_C_SRC = TOOLS_26_DIR / "ygr_arm64_fast.c"
FAST_H_SRC = TOOLS_26_DIR / "ygr_neon_fp16_lower.h"
SCAN_LIB_PATH = HOST_TOOLS_DIR / ("libygr_arm64_scan.dylib" if sys.platform == "darwin" else "libygr_arm64_scan.so")
VERIFY_BIN_PATH = HOST_TOOLS_DIR / "ygr_arm64_verify"
_SCAN_LIB_CACHE: Any = False


def _load_c_scan_lib() -> Any:
    """Auto-compile and load libygr_arm64_scan for C-speed ARM64 opcode pre-scanning."""
    global _SCAN_LIB_CACHE
    if _SCAN_LIB_CACHE is not False:
        return _SCAN_LIB_CACHE
    if os.environ.get("YGR_DISABLE_C_SCAN") == "1" or not FAST_C_SRC.is_file():
        _SCAN_LIB_CACHE = None
        return None
    try:
        HOST_TOOLS_DIR.mkdir(parents=True, exist_ok=True)
        need_build = not SCAN_LIB_PATH.is_file()
        if not need_build:
            mt = SCAN_LIB_PATH.stat().st_mtime
            if any(src.is_file() and src.stat().st_mtime > mt for src in (FAST_C_SRC, FAST_H_SRC)):
                need_build = True
        if need_build:
            cc = "/usr/bin/clang" if Path("/usr/bin/clang").is_file() else (shutil.which("clang") or shutil.which("gcc") or shutil.which("cc"))
            if cc:
                fd, tmp_so = tempfile.mkstemp(prefix=".ygr_scan_", suffix=SCAN_LIB_PATH.suffix, dir=str(HOST_TOOLS_DIR))
                os.close(fd)
                try:
                    subprocess.check_call(
                        [cc, "-O3", "-shared", "-fPIC", "-DYGR_ARM64_SHARED_LIB", "-Wall", "-Wextra", str(FAST_C_SRC), "-o", tmp_so],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    os.replace(tmp_so, str(SCAN_LIB_PATH))
                    tmp_so = ""
                finally:
                    if tmp_so and os.path.exists(tmp_so):
                        os.unlink(tmp_so)
        if SCAN_LIB_PATH.is_file():
            lib = ctypes.CDLL(str(SCAN_LIB_PATH))
            fn = lib.ygr_scan_unsupported_offsets_26
            fn.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_uint32), ctypes.c_size_t]
            fn.restype = ctypes.c_size_t
            _SCAN_LIB_CACHE = fn
            return fn
    except Exception:
        pass
    _SCAN_LIB_CACHE = None
    return None


def _scan_unsupported_offsets_c(buf: bytearray) -> Optional[list[int]]:
    fn = _load_c_scan_lib()
    if fn is None:
        return None
    n = len(buf)
    if n < 4:
        return []
    src_arr = (ctypes.c_uint8 * n).from_buffer(buf)
    cap = max(256, n // 64)
    out = (ctypes.c_uint32 * cap)()
    got = int(fn(ctypes.addressof(src_arr), n, out, cap))
    if got > cap:
        out = (ctypes.c_uint32 * got)()
        got = int(fn(ctypes.addressof(src_arr), n, out, got))
    if got == 0:
        return []
    return list(out[:got])


def _ensure_list_arm64e_bin() -> Optional[Path]:
    if os.environ.get("YGR_DISABLE_C_SCAN") == "1" or not FAST_C_SRC.is_file():
        return None
    HOST_TOOLS_DIR.mkdir(parents=True, exist_ok=True)
    need_build = not VERIFY_BIN_PATH.is_file()
    if not need_build:
        mt = VERIFY_BIN_PATH.stat().st_mtime
        if any(src.is_file() and src.stat().st_mtime > mt for src in (FAST_C_SRC, FAST_H_SRC)):
            need_build = True
    if need_build:
        cc = "/usr/bin/clang" if Path("/usr/bin/clang").is_file() else (shutil.which("clang") or shutil.which("gcc") or shutil.which("cc"))
        if not cc:
            return None
        fd, tmp_bin = tempfile.mkstemp(prefix=".ygr_vbin_", dir=str(HOST_TOOLS_DIR))
        os.close(fd)
        try:
            subprocess.check_call(
                [cc, "-O3", "-pthread", "-Wall", "-Wextra", str(FAST_C_SRC), "-o", tmp_bin],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            os.chmod(tmp_bin, 0o755)
            os.replace(tmp_bin, str(VERIFY_BIN_PATH))
            tmp_bin = ""
        except Exception:
            return VERIFY_BIN_PATH if VERIFY_BIN_PATH.is_file() else None
        finally:
            if tmp_bin and os.path.exists(tmp_bin):
                os.unlink(tmp_bin)
    return VERIFY_BIN_PATH if VERIFY_BIN_PATH.is_file() else None

for _p in (str(TOOLS_26_DIR), str(TOOLS_18_DIR), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import a10_host  # type: ignore
import macho_lc  # type: ignore
import verify_macho_sig  # type: ignore
import ygr_arm64_retarget as base_rt  # type: ignore
import ygr_neon_fp16_lower as neon26  # type: ignore

MH_MAGIC_64 = base_rt.MH_MAGIC_64
CPU_TYPE_ARM64 = base_rt.CPU_TYPE_ARM64
LC_SEGMENT_64 = base_rt.LC_SEGMENT_64
LC_DYLD_CHAINED_FIXUPS = base_rt.LC_DYLD_CHAINED_FIXUPS
SECT_CODE_MASK = base_rt.SECT_CODE_MASK
INSN_NOP = base_rt.INSN_NOP
INSN_RET = base_rt.INSN_RET
INSN_CLREX = base_rt.INSN_CLREX
INSN_ERET = 0xD69F03E0

FAT_MAGICS_32 = (0xCAFEBABE, 0xBEBAFECA)
FAT_MAGICS_64 = (0xCAFEBABF, 0xBFBAFECA)
MH_DYLINKER = 0x7
MH_KEXT_BUNDLE = 0xB

LC_SYMTAB = 0x02
LC_DYSYMTAB = 0x0B
LC_TWOLEVEL_HINTS = 0x16
LC_CODE_SIGNATURE = 0x1D
LC_SEGMENT_SPLIT_INFO = 0x1E
LC_DYLD_INFO = 0x22
LC_DYLD_INFO_ONLY = 0x80000022
LC_FUNCTION_STARTS = 0x26
LC_DATA_IN_CODE = 0x29
LC_DYLIB_CODE_SIGN_DRS = 0x2B
LC_LINKER_OPTIMIZATION_HINT = 0x2E
LC_DYLD_EXPORTS_TRIE = 0x80000033

LINKEDIT_DATA_CMDS = (
    LC_CODE_SIGNATURE,
    LC_SEGMENT_SPLIT_INFO,
    LC_FUNCTION_STARTS,
    LC_DATA_IN_CODE,
    LC_DYLIB_CODE_SIGN_DRS,
    LC_LINKER_OPTIMIZATION_HINT,
    LC_DYLD_EXPORTS_TRIE,
    LC_DYLD_CHAINED_FIXUPS,
)


class CaveExhaustedError(RuntimeError):
    """Raised when built-in __TEXT zero caves cannot fit required stubs."""


@dataclass
class CodeSection26:
    file_off: int
    size: int
    vm_addr: int


def _can_branch(pc_vm: int, target_vm: int) -> bool:
    delta = target_vm - pc_vm
    return (delta & 3) == 0 and (-(1 << 27) <= delta < (1 << 27))


def _encode_bl(pc_vm: int, target_vm: int) -> int:
    return 0x80000000 | base_rt._encode_branch(pc_vm, target_vm)


def _is_fp16_1src_unsupported(w: int) -> bool:
    if (w & 0xFFE07C00) != 0x1EE04000:
        return False
    opc = (w >> 15) & 0x3F
    if opc in (4, 5):
        return False
    return opc <= 3 or (8 <= opc <= 12) or opc in (14, 15)


def _is_fp16_2src_unsupported(w: int) -> bool:
    return (w & 0xFFE00C00) == 0x1EE00800 and ((w >> 12) & 0xF) <= 8


def _is_fp16_gpr_conv_unsupported(w: int) -> bool:
    if (w & 0x7FE0FC00) != 0x1EE00000:
        return False
    rmode = (w >> 19) & 3
    opcode = (w >> 16) & 7
    if rmode == 0 and opcode in (6, 7):
        return True
    if rmode == 0 and opcode in (2, 3, 4, 5):
        return True
    if opcode in (0, 1):
        return True
    return False


def _is_fp16_fixpt_unsupported(w: int) -> bool:
    if (w & 0x7FE00000) != 0x1EC00000:
        return False
    sf = (w >> 31) & 1
    if ((w >> 29) & 1) != 0:
        return False
    if sf == 0 and ((w >> 15) & 1) == 0:
        return False
    rmode = (w >> 19) & 3
    opcode = (w >> 16) & 7
    return (rmode == 0 and opcode in (2, 3)) or (rmode == 3 and opcode in (0, 1))


def is_definitely_non_arm64e_code(w: int) -> bool:
    if w == 0:
        return False
    if w in (0xFFFFFFFF, 0x7FFFFFFF, 0x3FFFFFFF):
        return True
    if ((w >> 25) & 0xF) <= 3:
        return True
    if (w & 0xFE000000) == 0x54000000 and (w & 0x01000010) != 0:
        return True
    return False


def _is_code_boundary_insn(w: int) -> bool:
    if w in (0xD65F03C0, 0xD65F0BFF, 0xD65F0FFF, 0xD503237F, 0xD503233F):
        return True
    if (w & 0xFC000000) == 0x14000000:
        return True
    if (w & 0xFFFFFC1F) == 0xD61F0000 or (w & 0xFEDFF800) == 0xD61F0800:
        return True
    if (w & 0xFFFFFF3F) == 0xD503241F:
        return True
    if (w & 0xFF407FFF) == 0xA9007BFD:
        return True
    return False


def is_in_data_in_code_window(buf: bytes, off: int, span_lo: int, span_hi: int) -> bool:
    w0 = struct.unpack_from("<I", buf, off)[0]
    if w0 in (0xD65F0BFF, 0xD65F0FFF, 0xD69F0BFF, 0xD69F0FFF) or (w0 & 0xFEDFF800) == 0xD61F0800:
        return False
    if (w0 & 0xFFFF0000) == 0xDAC10000 and ((w0 >> 10) & 0x3F) <= 0x11:
        return False
    if off >= span_lo + 4 and off + 8 <= span_hi:
        pl = struct.unpack_from("<I", buf, off - 4)[0]
        pr = struct.unpack_from("<I", buf, off + 4)[0]
        if (pl == 0 and pr == 0) or (pl == 0xFFFFFFFF and pr == 0xFFFFFFFF):
            return True
    lo = off - 32 if off >= span_lo + 32 else span_lo
    hi = off + 36 if off + 36 <= span_hi else span_hi
    inv_l = 0
    inv_r = 0
    p = off
    while p > lo:
        p -= 4
        cw = struct.unpack_from("<I", buf, p)[0]
        if _is_code_boundary_insn(cw):
            break
        if is_definitely_non_arm64e_code(cw):
            inv_l += 1
    for p in range(off + 4, hi - 3, 4):
        cw = struct.unpack_from("<I", buf, p)[0]
        if _is_code_boundary_insn(cw):
            break
        if is_definitely_non_arm64e_code(cw):
            inv_r += 1
    return inv_l >= 1 and inv_r >= 1 and (inv_l + inv_r) >= 3


def is_t8010_unsupported_opcode(w: int) -> bool:
    if w in (0xD65F0BFF, 0xD65F0FFF, 0xD69F0BFF, 0xD69F0FFF):
        return True
    if (w & 0xFEDFF800) == 0xD61F0800:
        return True
    if (w & 0xFFFF0000) == 0xDAC10000 and ((w >> 10) & 0x3F) <= 0x11:
        return True
    if (w & 0xFFE0FC00) == 0x9AC03000:
        return True
    if (w & 0xFF200400) == 0xF8200400:
        return True
    if (w & 0x3FFFFC00) == 0x38BFC000:
        return True
    if (w & 0x3F200C00) == 0x38200000 and ((w >> 12) & 0xF) <= 8:
        return True
    if (w & 0x3FA07C00) == 0x08A07C00:
        return True
    if (w & 0xBFA17C01) == 0x08207C00:
        return True
    if (w & 0xFFFFFC00) == 0x1E7E0000:
        return True
    if (w & 0xFFE00C00) == 0x1EE00C00:
        return True
    if (w & 0xFFE01FE0) == 0x1EE01000:
        return True
    if (w & 0xFFE0FC07) == 0x1EE02000:
        return True
    if (w & 0xFFE00C00) == 0x1EE00400:
        return True
    if (w & 0xFFC00000) == 0x1FC00000:
        return True
    return (
        _is_fp16_1src_unsupported(w)
        or _is_fp16_2src_unsupported(w)
        or _is_fp16_gpr_conv_unsupported(w)
        or _is_fp16_fixpt_unsupported(w)
        or _neon_v8x_unsupported(w)
    )


def _neon_v8x_unsupported(w: int) -> bool:
    return neon26.is_neon_v8x_unsupported(w)


class MultiCaveArena(base_rt.CaveArena):
    """VM-aware zero-verified code cave allocator across __TEXT and optional __YGR_STUBS."""

    def __init__(self, buf: bytearray, vm_spans: list[tuple[int, int, int]]):
        super().__init__(buf, [])
        self._vm_spans: list[list[int]] = []
        for lo_off, hi_off, lo_vm in vm_spans:
            lo_a = (lo_off + 3) & ~3
            hi_a = hi_off & ~3
            if hi_a > lo_a:
                self._vm_spans.append([lo_a, hi_a, lo_vm + (lo_a - lo_off)])
        self.bytes_used = 0

    def reserve_near(self, word_count: int, near_vm: int) -> tuple[int, int]:
        byte_len = word_count * 4
        for span in self._vm_spans:
            lo_off, hi_off, lo_vm = span
            while hi_off - lo_off >= byte_len:
                pos_off = hi_off - byte_len
                pos_vm = lo_vm + (pos_off - lo_off)
                if not (_can_branch(near_vm, pos_vm) and _can_branch(pos_vm + byte_len, near_vm + 4)):
                    break
                chunk = self._buf[pos_off : pos_off + byte_len]
                if all(v == 0 for v in chunk):
                    span[1] = pos_off
                    self.bytes_used += byte_len
                    return pos_off, pos_vm
                # Step past non-zero trailing word
                hi_off -= 4
                span[1] = hi_off
        raise CaveExhaustedError(f"No zero code cave available for {byte_len} bytes near {hex(near_vm)}")


def _insn_kills_x30(w: int) -> bool:
    if (w & 0xFC000000) == 0x94000000:
        return True
    if (w & 0xFFFFFC1F) == 0xD63F0000 and ((w >> 5) & 31) != 30:
        return True
    if (w & 0xFEFFF800) == 0xD63F0800 and ((w >> 5) & 31) != 30 and (((w >> 24) & 1) == 0 or (w & 31) != 30):
        return True
    if (w & 0xFFE0001F) == 0xD4200000 or (w & 0xFFFF0000) == 0:
        return True
    if (w & 0xFFC00000) in (0xA9400000, 0xA8C00000, 0xA9C00000, 0xA8400000):
        if ((w & 31) == 30 or ((w >> 10) & 31) == 30) and ((w >> 5) & 31) != 30:
            return True
    if (w & 0xFFC00000) == 0xF9400000 and (w & 31) == 30 and ((w >> 5) & 31) != 30:
        return True
    if (w & 0xFFE00000) == 0xF8400000 and ((w >> 10) & 3) != 2 and (w & 31) == 30 and ((w >> 5) & 31) != 30:
        return True
    return False


def _insn_may_touch_x30(w: int) -> bool:
    top = (w >> 24) & 0xFF
    if 0xD4 <= top <= 0xD7:
        if w == 0xD503201F or (w & 0xFFFFF000) == 0xD5033000 or (w & 0xFFFFFF1F) == 0xD503241F:
            return False
        if (w & 0xFFD00000) == 0xD5100000:
            return (w & 31) == 30
        return True
    if (w & 0x1F000000) == 0x10000000 or (w & 0x1F800000) == 0x12800000:
        return (w & 31) == 30
    if (w & 0x1F000000) == 0x11000000 or (w & 0x1F800000) in (0x12000000, 0x13000000):
        return (w & 31) == 30 or ((w >> 5) & 31) == 30
    if (w & 0x1F800000) == 0x13800000:
        return (w & 31) == 30 or ((w >> 5) & 31) == 30 or ((w >> 16) & 31) == 30
    if (w & 0x3A000000) == 0x28000000:
        if (w >> 26) & 1:
            return ((w >> 5) & 31) == 30
        return (w & 31) == 30 or ((w >> 5) & 31) == 30 or ((w >> 10) & 31) == 30
    if (w & 0x3B000000) == 0x39000000 or ((w & 0x3B200000) == 0x38000000 and ((w >> 10) & 3) != 2):
        if (w >> 26) & 1:
            return ((w >> 5) & 31) == 30
        return (w & 31) == 30 or ((w >> 5) & 31) == 30
    if (w & 0x3B200C00) == 0x38200800:
        if (w >> 26) & 1:
            return ((w >> 5) & 31) == 30 or ((w >> 16) & 31) == 30
        return (w & 31) == 30 or ((w >> 5) & 31) == 30 or ((w >> 16) & 31) == 30
    if (w & 0x1F000000) in (0x0B000000, 0x0A000000):
        return (w & 31) == 30 or ((w >> 5) & 31) == 30 or ((w >> 16) & 31) == 30
    return (w & 31) == 30 or ((w >> 5) & 31) == 30 or ((w >> 10) & 31) == 30 or ((w >> 16) & 31) == 30


def _is_x30_dead_cfg(buf: bytearray, start_pc: int, sec_lo: int, sec_hi: int) -> bool:
    work = [start_pc]
    visited: set[int] = set()
    steps = 0
    while work:
        pc = work.pop()
        if pc in visited:
            continue
        if len(visited) >= 512:
            return False
        visited.add(pc)
        while pc + 4 <= sec_hi:
            steps += 1
            if steps > 2048:
                return False
            w = struct.unpack_from("<I", buf, pc)[0]
            if _insn_kills_x30(w):
                break
            if (w & 0xFC000000) == 0x14000000:
                imm = w & 0x03FFFFFF
                if imm & (1 << 25):
                    imm -= 1 << 26
                dst = pc + imm * 4
                if not (sec_lo <= dst < sec_hi):
                    return False
                if dst in visited:
                    break
                visited.add(dst)
                pc = dst
                continue
            if (w & 0xFF000000) == 0x54000000 or (w & 0x7E000000) == 0x34000000:
                if (w & 0x7E000000) == 0x34000000 and (w & 31) == 30:
                    return False
                imm = (w >> 5) & 0x7FFFF
                if imm & (1 << 18):
                    imm -= 1 << 19
                dst = pc + imm * 4
                if not (sec_lo <= dst < sec_hi) or pc + 4 >= sec_hi:
                    return False
                work.append(dst)
                work.append(pc + 4)
                break
            if (w & 0x7E000000) == 0x36000000:
                if (w & 31) == 30:
                    return False
                imm = (w >> 5) & 0x3FFF
                if imm & (1 << 13):
                    imm -= 1 << 14
                dst = pc + imm * 4
                if not (sec_lo <= dst < sec_hi) or pc + 4 >= sec_hi:
                    return False
                work.append(dst)
                work.append(pc + 4)
                break
            if _insn_may_touch_x30(w):
                return False
            pc += 4
        if pc + 4 > sec_hi:
            return False
    return True


def _insn_uses_gpr30(w: int) -> bool:
    if (w & 0xFF200400) == 0xF8200400:
        return ((w >> 5) & 31) == 30 or (w & 31) == 30
    if (w & 0x3F200C00) == 0x38200000 or (w & 0x3FA07C00) == 0x08A07C00:
        return ((w >> 16) & 31) == 30 or ((w >> 5) & 31) == 30 or (w & 31) == 30
    if (w & 0xBFA07C00) == 0x08207C00:
        rs, rn, rt = (w >> 16) & 31, (w >> 5) & 31, w & 31
        return 30 in (rs, rs + 1, rn, rt, rt + 1)
    if (w & 0xFFFFFC00) == 0x1E7E0000:
        return (w & 31) == 30
    if (w & 0x7FE0FC00) == 0x1EE00000 or (w & 0x7FE00000) == 0x1EC00000:
        return (w & 31) == 30 or ((w >> 5) & 31) == 30
    return False


def _pick_fp_temps(avoid: set[int], count: int) -> list[int]:
    out = [r for r in (28, 29, 30, 31) if r not in avoid]
    if len(out) < count:
        out.extend(r for r in range(16, 28) if r not in avoid)
    return out[:count]


class Arm64Translator26(base_rt.Arm64Translator):
    """ARMv8.3-A -> ARMv8.0-A (T8010) Mach-O translator extending Arm64Translator."""

    LSE_OPS = {
        0: "add",
        1: "clr",
        2: "eor",
        3: "set",
        4: "smax",
        5: "smin",
        6: "umax",
        7: "umin",
        8: "swp",
    }

    def __init__(self, buf: bytearray, caves: MultiCaveArena, skip_ranges: Optional[list[tuple[int, int]]] = None):
        super().__init__(buf, caves)
        self.mcaves = caves
        self.counts = {
            "pac": 0,
            "lrcpc": 0,
            "lse": 0,
            "cas": 0,
            "casp": 0,
            "jscvt": 0,
            "fp16": 0,
            "fixups": 0,
            "helpers": 0,
        }
        self._helpers: dict[tuple[int, int], int] = {}
        self._skip_ranges = sorted(skip_ranges or [])

    def _in_skip_range(self, off: int) -> bool:
        if not self._skip_ranges:
            return False
        lo, hi = 0, len(self._skip_ranges) - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            s0, s1 = self._skip_ranges[mid]
            if off < s0:
                hi = mid - 1
            elif off >= s1:
                lo = mid + 1
            else:
                return True
        return False

    def _canon_key(self, w: int) -> int:
        if (w & 0x3F200C00) == 0x38200000 and ((w >> 12) & 0xF) <= 8:
            return w & ~0x00C00000
        if (w & 0x3FA07C00) == 0x08A07C00 or (w & 0xBFA07C00) == 0x08207C00:
            return w & ~0x00408000
        return w

    def _build_lse_ret(self, w: int) -> list[int]:
        sz = (w >> 30) & 3
        opc = (w >> 12) & 0xF
        rs = (w >> 16) & 31
        rn = (w >> 5) & 31
        rt = w & 31
        wide = sz == 3
        sf = 0x80000000 if wide else 0

        if (opc <= 3 or opc == 8) and rn != 31 and rt != 31 and rt != rn and rt != rs:
            t_new, t_st = base_rt._alloc_temps({rs, rn, rt}, 2)
            seq = [0xD10243FF, 0xA90003E0 | (t_st << 10) | t_new]
            loop_at = len(seq)
            seq.append(base_rt._encode_ldaxr(sz, rn, rt))
            if opc == 8:
                seq.append(base_rt._encode_stlxr(sz, t_st, rn, rs))
            else:
                op_base = {0: 0x0B000000, 1: 0x0A200000, 2: 0x4A000000, 3: 0x2A000000}[opc]
                seq.append(sf | op_base | (rs << 16) | (rt << 5) | t_new)
                seq.append(base_rt._encode_stlxr(sz, t_st, rn, t_new))
            seq.append(base_rt._encode_cbnz32(t_st, len(seq), loop_at))
            seq.extend([0xA94003E0 | (t_st << 10) | t_new, 0x910243FF, INSN_RET])
            return seq

        if (opc <= 3 or opc == 8) and rn != 31 and rt == 31:
            t_tmp, t_st = base_rt._alloc_temps({rs, rn}, 2)
            seq = [0xD10243FF, 0xA90003E0 | (t_st << 10) | t_tmp]
            loop_at = len(seq)
            seq.append(base_rt._encode_ldaxr(sz, rn, t_tmp))
            if opc == 8:
                seq.append(base_rt._encode_stlxr(sz, t_st, rn, rs))
            else:
                op_base = {0: 0x0B000000, 1: 0x0A200000, 2: 0x4A000000, 3: 0x2A000000}[opc]
                seq.append(sf | op_base | (rs << 16) | (t_tmp << 5) | t_tmp)
                seq.append(base_rt._encode_stlxr(sz, t_st, rn, t_tmp))
            seq.append(base_rt._encode_cbnz32(t_st, len(seq), loop_at))
            seq.extend([0xA94003E0 | (t_st << 10) | t_tmp, 0x910243FF, INSN_RET])
            return seq

        is_minmax = 4 <= opc <= 7
        temps = base_rt._alloc_temps({rs, rn, rt}, 5 if is_minmax else (4 if rn == 31 else 3))
        t_old, t_new, t_st = temps[0], temps[1], temps[2]
        seq = []
        base_rn = rn
        if rn == 31:
            base_rn = temps[3]
            seq.append(0x910003E0 | base_rn)
        seq.append(0xD10403FF)
        seq.append(0xA90003E0 | (t_new << 10) | t_old)
        if is_minmax:
            t_rsext, t_nzcv = temps[3], temps[4]
            seq.extend([
                0xA90103E0 | (t_rsext << 10) | t_st,
                0xF90013E0 | t_nzcv,
                0xD53B4200 | t_nzcv,
            ])
            signed = opc in (4, 5)
            if sz == 0:
                seq.append((0x13001C00 if signed else 0x53001C00) | (rs << 5) | t_rsext)
            elif sz == 1:
                seq.append((0x13003C00 if signed else 0x53003C00) | (rs << 5) | t_rsext)
            else:
                seq.append(base_rt._encode_mov(t_rsext, rs, wide))
        else:
            seq.append(0xF9000BE0 | t_st)

        loop_at = len(seq)
        seq.append(base_rt._encode_ldaxr(sz, base_rn, t_old))
        if opc == 8:
            seq.append(base_rt._encode_mov(t_new, rs, wide))
        elif opc <= 3:
            op_base = {0: 0x0B000000, 1: 0x0A200000, 2: 0x4A000000, 3: 0x2A000000}[opc]
            seq.append(sf | op_base | (rs << 16) | (t_old << 5) | t_new)
        else:
            signed = opc in (4, 5)
            cond = {4: 12, 5: 11, 6: 8, 7: 3}[opc]
            if sz == 0 and signed:
                seq.append(0x13001C00 | (t_old << 5) | t_new)
            elif sz == 1 and signed:
                seq.append(0x13003C00 | (t_old << 5) | t_new)
            else:
                seq.append(base_rt._encode_mov(t_new, t_old, wide))
            seq.append((0xEB00001F if wide else 0x6B00001F) | (t_rsext << 16) | (t_new << 5))
            seq.append((0x9A800000 if wide else 0x1A800000) | (t_rsext << 16) | (cond << 12) | (t_new << 5) | t_new)
        seq.append(base_rt._encode_stlxr(sz, t_st, base_rn, t_new))
        seq.append(base_rt._encode_cbnz32(t_st, len(seq), loop_at))
        if rt != 31:
            seq.append(base_rt._encode_mov(rt, t_old, wide))
        if is_minmax:
            seq.extend([
                0xD51B4200 | t_nzcv,
                0xF94013E0 | t_nzcv,
                0xA94103E0 | (t_rsext << 10) | t_st,
            ])
        else:
            seq.append(0xF9400BE0 | t_st)
        seq.extend([0xA94003E0 | (t_new << 10) | t_old, 0x910403FF, INSN_RET])
        return seq

    def _build_cas_ret(self, w: int) -> list[int]:
        sz = (w >> 30) & 3
        rs = (w >> 16) & 31
        rn = (w >> 5) & 31
        rt = w & 31
        if rn == 31:
            raise RuntimeError("Unsupported CAS on sp")
        seq = self._make_cas_llsc(0, 0, sz, rs, rn, rt)
        seq[-1] = INSN_RET
        return seq

    def _build_casp_ret(self, w: int) -> list[int]:
        sz = (w >> 30) & 1
        rs = (w >> 16) & 31
        rn = (w >> 5) & 31
        rt = w & 31
        wide = sz == 1
        if rn == 31 or (rs & 1) or (rt & 1):
            raise RuntimeError(f"Invalid CASP operands in {hex(w)}")
        t_c0, t_c1, t_st, t_nzcv = base_rt._alloc_temps({rs, rs + 1, rn, rt, rt + 1}, 4)
        seq = [
            0xD10403FF,
            0xA90003E0 | (t_c1 << 10) | t_c0,
            0xA90103E0 | (t_nzcv << 10) | t_st,
            0xD53B4200 | t_nzcv,
        ]
        loop_at = len(seq)
        seq.append((0xC87F8000 if wide else 0x887F8000) | (t_c1 << 10) | (rn << 5) | t_c0)
        seq.append((0xEB00001F if wide else 0x6B00001F) | (rs << 16) | (t_c0 << 5))
        seq.append((0xFA400000 if wide else 0x7A400000) | ((rs + 1) << 16) | (t_c1 << 5))
        miss_br = len(seq)
        seq.append(0)
        seq.append((0xC8208000 if wide else 0x88208000) | (t_st << 16) | ((rt + 1) << 10) | (rn << 5) | rt)
        seq.append(base_rt._encode_cbnz32(t_st, len(seq), loop_at))
        done_br = len(seq)
        seq.append(0)
        miss_at = len(seq)
        seq.append(INSN_CLREX)
        done_at = len(seq)
        seq[miss_br] = base_rt._encode_cond_branch(miss_br, miss_at, 1)
        seq[done_br] = 0x14000000 | ((done_at - done_br) & 0x03FFFFFF)
        seq.extend([
            base_rt._encode_mov(rs, t_c0, wide),
            base_rt._encode_mov(rs + 1, t_c1, wide),
            0xD51B4200 | t_nzcv,
            0xA94103E0 | (t_nzcv << 10) | t_st,
            0xA94003E0 | (t_c1 << 10) | t_c0,
            0x910403FF,
            INSN_RET,
        ])
        return seq

    def _build_fjcvtzs_ret(self, w: int) -> list[int]:
        rd = w & 31
        rn = (w >> 5) & 31
        fa = 29 if rn == 28 else 28
        t_bits, t_exp, t_man = base_rt._alloc_temps({rd}, 3)
        seq = [
            0xD10303FF,
            0x3D8003E0 | fa,
            0xA90103E0 | (t_exp << 10) | t_bits,
            0xF90013E0 | t_man,
            0x1E780000 | (rn << 5) | t_man,
            0x1E620000 | (t_man << 5) | fa,
            0x9E660000 | (rn << 5) | t_bits,
            0x1E602000 | (fa << 16) | (rn << 5),
        ]
        slow_br1 = len(seq); seq.append(0)
        not_zero_br = len(seq); seq.append(0)
        neg_zero_br = len(seq); seq.append(0)
        exact_ok = len(seq)
        seq.extend([0xD2A80000 | t_exp, 0xD51B4200 | t_exp])
        finish_br1 = len(seq); seq.append(0)

        slow_at = len(seq)
        seq.extend([
            0xD374F800 | (t_bits << 5) | t_exp,
            0x710FFC00 | (t_exp << 5) | t_exp,
        ])
        zero_br1 = len(seq); seq.append(0)
        seq.append(0x7101501F | (t_exp << 5))
        zero_br2 = len(seq); seq.append(0)
        seq.extend([
            0x9240CC00 | (t_bits << 5) | t_man,
            0xB24C0000 | (t_man << 5) | t_man,
            0x7100D000 | (t_exp << 5) | t_exp,
        ])
        shl_br = len(seq); seq.append(0)
        seq.extend([
            0x4B0003E0 | (t_exp << 16) | t_exp,
            0x9AC02400 | (t_exp << 16) | (t_man << 5) | t_man,
        ])
        sign_br = len(seq); seq.append(0)
        shl_at = len(seq)
        seq.append(0x9AC02000 | (t_exp << 16) | (t_man << 5) | t_man)
        sign_at = len(seq)
        pos_br = len(seq); seq.append(0)
        seq.append(0x4B0003E0 | (t_man << 16) | t_man)
        set_z0_br = len(seq); seq.append(0)

        out_zero_at = len(seq)
        seq.append(0x52800000 | t_man)
        set_z0_at = len(seq)
        seq.append(0xD51B421F)

        finish_at = len(seq)
        if rd != 31:
            seq.append(base_rt._encode_mov(rd, t_man, False))
        seq.extend([
            0xF94013E0 | t_man,
            0xA94103E0 | (t_exp << 10) | t_bits,
            0x3DC003E0 | fa,
            0x910303FF,
            INSN_RET,
        ])

        seq[slow_br1] = base_rt._encode_cond_branch(slow_br1, slow_at, 1)
        seq[not_zero_br] = base_rt._encode_cbnz32(t_man, not_zero_br, exact_ok)
        seq[neg_zero_br] = 0xB7F80000 | (((out_zero_at - neg_zero_br) & 0x3FFF) << 5) | t_bits
        seq[finish_br1] = 0x14000000 | ((finish_at - finish_br1) & 0x03FFFFFF)
        seq[zero_br1] = base_rt._encode_cond_branch(zero_br1, out_zero_at, 11)
        seq[zero_br2] = base_rt._encode_cond_branch(zero_br2, out_zero_at, 10)
        seq[shl_br] = base_rt._encode_cond_branch(shl_br, shl_at, 12)
        seq[sign_br] = 0x14000000 | ((sign_at - sign_br) & 0x03FFFFFF)
        seq[pos_br] = 0xB6F80000 | (((set_z0_at - pos_br) & 0x3FFF) << 5) | t_bits
        seq[set_z0_br] = 0x14000000 | ((set_z0_at - set_z0_br) & 0x03FFFFFF)
        return seq

    def _build_ldra_ret(self, w: int) -> list[int]:
        s = (w >> 22) & 1
        imm9 = (w >> 12) & 0x1FF
        wb = (w >> 11) & 1
        rn = (w >> 5) & 31
        rt = w & 31
        simm10 = (s << 9) | imm9
        if s:
            simm10 -= 1024
        byte_off = simm10 * 8
        abs_off = abs(byte_off)
        if wb:
            op = 0xD1000000 if byte_off < 0 else 0x91000000
            return [op | (abs_off << 10) | (rn << 5) | rn, 0xF9400000 | (rn << 5) | rt, INSN_RET]
        if rt != 31 and rt != rn:
            return [0xD1000000 | (abs_off << 10) | (rn << 5) | rt, 0xF9400000 | (rt << 5) | rt, INSN_RET]
        t0 = base_rt._alloc_temps({rn, rt}, 1)[0]
        return [
            0xD10243FF,
            0xF90003E0 | t0,
            0xD1000000 | (abs_off << 10) | (rn << 5) | t0,
            0xF9400000 | (t0 << 5) | rt,
            0xF94003E0 | t0,
            0x910243FF,
            INSN_RET,
        ]

    def _build_fp16_ret(self, w: int) -> list[int]:
        if (w & 0xFFE0FC07) == 0x1EE02000:
            rn = (w >> 5) & 31
            rm = (w >> 16) & 31
            vs_zero = bool(w & 8)
            sig = bool(w & 16)
            fa, fb = _pick_fp_temps({rn} if vs_zero else {rn, rm}, 2)
            seq = [0xD102C3FF, 0xAD0003E0 | (fb << 10) | fa, 0x1EE24000 | (rn << 5) | fa]
            if vs_zero:
                seq.append((0x1E202018 if sig else 0x1E202008) | (fa << 5))
            else:
                seq.append(0x1EE24000 | (rm << 5) | fb)
                seq.append((0x1E202010 if sig else 0x1E202000) | (fb << 16) | (fa << 5))
            seq.extend([0xAD4003E0 | (fb << 10) | fa, 0x9102C3FF, INSN_RET])
            return seq

        if (w & 0xFFE00C00) == 0x1EE00400:
            rn, rm = (w >> 5) & 31, (w >> 16) & 31
            fa, fb = _pick_fp_temps({rn, rm}, 2)
            f32 = (w ^ 0x00C00000) & ~(0x1F << 16) & ~(0x1F << 5)
            return [
                0xD102C3FF,
                0xAD0003E0 | (fb << 10) | fa,
                0x1EE24000 | (rn << 5) | fa,
                0x1EE24000 | (rm << 5) | fb,
                f32 | (fb << 16) | (fa << 5),
                0xAD4003E0 | (fb << 10) | fa,
                0x9102C3FF,
                INSN_RET,
            ]

        if (w & 0xFFE01FE0) == 0x1EE01000:
            rd = w & 31
            bits = base_rt._fp16_imm8_bits((w >> 13) & 0xFF)
            return [
                0xD10243FF,
                0xF90003E9,
                0x52800009 | (bits << 5),
                0x1E270000 | (9 << 5) | rd,
                0xF94003E9,
                0x910243FF,
                INSN_RET,
            ]

        if (w & 0x7FFFFC00) == 0x1EE70000:
            rd, rn = w & 31, (w >> 5) & 31
            return [0x6F00E400 | rd, 0x4E021C00 | (rn << 5) | rd, INSN_RET]

        if _is_fp16_1src_unsupported(w):
            rd, rn = w & 31, (w >> 5) & 31
            fa = _pick_fp_temps({rd, rn}, 1)[0]
            f32 = (w ^ 0x00C00000) & ~0x3FF
            return [
                0xD10243FF,
                0x3D8003E0 | fa,
                0x1EE24000 | (rn << 5) | fa,
                f32 | (fa << 5) | fa,
                0x1E23C000 | (fa << 5) | rd,
                0x3DC003E0 | fa,
                0x910243FF,
                INSN_RET,
            ]

        if _is_fp16_2src_unsupported(w):
            rd, rn, rm = w & 31, (w >> 5) & 31, (w >> 16) & 31
            fa, fb = _pick_fp_temps({rd, rn, rm}, 2)
            f32 = (w ^ 0x00C00000) & ~(0x1F << 16) & ~0x3FF
            return [
                0xD102C3FF,
                0xAD0003E0 | (fb << 10) | fa,
                0x1EE24000 | (rn << 5) | fa,
                0x1EE24000 | (rm << 5) | fb,
                f32 | (fb << 16) | (fa << 5) | fa,
                0x1E23C000 | (fa << 5) | rd,
                0xAD4003E0 | (fb << 10) | fa,
                0x9102C3FF,
                INSN_RET,
            ]

        if (w & 0xFFC00000) == 0x1FC00000:
            rd, rn, ra, rm = w & 31, (w >> 5) & 31, (w >> 10) & 31, (w >> 16) & 31
            fa, fb, fc = _pick_fp_temps({rd, rn, rm, ra}, 3)
            f32 = (w ^ 0x00C00000) & ~(0x1F << 16) & ~(0x1F << 10) & ~0x3FF
            return [
                0xD102C3FF,
                0xAD0003E0 | (fb << 10) | fa,
                0x3D800BE0 | fc,
                0x1EE24000 | (rn << 5) | fa,
                0x1EE24000 | (rm << 5) | fb,
                0x1EE24000 | (ra << 5) | fc,
                f32 | (fb << 16) | (fc << 10) | (fa << 5) | fa,
                0x1E23C000 | (fa << 5) | rd,
                0x3DC00BE0 | fc,
                0xAD4003E0 | (fb << 10) | fa,
                0x9102C3FF,
                INSN_RET,
            ]

        if _is_fp16_gpr_conv_unsupported(w) or _is_fp16_fixpt_unsupported(w):
            rd, rn = w & 31, (w >> 5) & 31
            rmode, opcode = (w >> 19) & 3, (w >> 16) & 7
            int_to_fp = rmode == 0 and opcode in (2, 3)
            fa = _pick_fp_temps({rd if int_to_fp else rn}, 1)[0]
            seq = [0xD10243FF, 0x3D8003E0 | fa]
            if int_to_fp:
                seq.append(((w ^ 0x00C00000) & ~0x1F) | fa)
                seq.append(0x1E23C000 | (fa << 5) | rd)
            else:
                seq.append(0x1EE24000 | (rn << 5) | fa)
                seq.append(((w ^ 0x00C00000) & ~(0x1F << 5)) | (fa << 5))
            seq.extend([0x3DC003E0 | fa, 0x910243FF, INSN_RET])
            return seq

        raise RuntimeError(f"Unhandled FP16 opcode {hex(w)}")

    def _build_helper_words(self, canon_w: int) -> list[int]:
        if (canon_w & 0x3F200C00) == 0x38200000 and ((canon_w >> 12) & 0xF) <= 8:
            return self._build_lse_ret(canon_w)
        if (canon_w & 0x3FA07C00) == 0x08A07C00:
            return self._build_cas_ret(canon_w)
        if (canon_w & 0xBFA17C01) == 0x08207C00:
            return self._build_casp_ret(canon_w)
        if (canon_w & 0xFFFFFC00) == 0x1E7E0000:
            return self._build_fjcvtzs_ret(canon_w)
        if (canon_w & 0xFF200400) == 0xF8200400:
            return self._build_ldra_ret(canon_w)
        if neon26.is_neon_v8x_unsupported(canon_w):
            return neon26.build_neon_v8x_helper(canon_w)
        return self._build_fp16_ret(canon_w)

    def _get_or_emit_helper(self, site_vm: int, w: int) -> int:
        canon = self._canon_key(w)
        bucket = site_vm >> 26
        for cand_b in (bucket, bucket - 1, bucket + 1, bucket - 2, bucket + 2, bucket - 3, bucket + 3):
            hvm = self._helpers.get((canon, cand_b))
            if hvm is not None and _can_branch(site_vm, hvm):
                return hvm
        words = self._build_helper_words(canon)
        hoff, hvm = self.mcaves.reserve_near(len(words), site_vm)
        for idx, word in enumerate(words):
            struct.pack_into("<I", self.buf, hoff + idx * 4, word)
        self._helpers[(canon, hvm >> 26)] = hvm
        self.counts["helpers"] += 1
        return hvm

    def rewrite_code_section(self, span: CodeSection26) -> None:
        end = span.file_off + span.size - 3
        orig_sec = bytearray(self.buf[span.file_off : span.file_off + span.size])
        c_rels = _scan_unsupported_offsets_c(orig_sec)
        if c_rels is not None:
            iter_offsets = (span.file_off + rel for rel in c_rels)
        else:
            iter_offsets = range(span.file_off, end, 4)
        for off in iter_offsets:
            if self._in_skip_range(off):
                continue
            rel = off - span.file_off
            w = struct.unpack_from("<I", orig_sec, rel)[0]
            if c_rels is None and not is_t8010_unsupported_opcode(w):
                continue
            if is_in_data_in_code_window(orig_sec, rel, 0, span.size):
                continue

            if w in (0xD65F0BFF, 0xD65F0FFF):
                struct.pack_into("<I", self.buf, off, INSN_RET)
                self.counts["pac"] += 1
                continue
            if w in (0xD69F0BFF, 0xD69F0FFF):
                struct.pack_into("<I", self.buf, off, INSN_ERET)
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
            if (w & 0xFFE0FC00) == 0x9AC03000:
                struct.pack_into("<I", self.buf, off, 0xD2CB4B40 | (w & 31))
                self.counts["pac"] += 1
                continue
            if (w & 0xFF200400) == 0xF8200400:
                s = (w >> 22) & 1
                imm9 = (w >> 12) & 0x1FF
                wb = (w >> 11) & 1
                rn = (w >> 5) & 31
                rt = w & 31
                simm10 = (s << 9) | imm9
                if s:
                    simm10 -= 1024
                byte_off = simm10 * 8
                if not wb and byte_off >= 0:
                    struct.pack_into("<I", self.buf, off, 0xF9400000 | (imm9 << 10) | (rn << 5) | rt)
                    self.counts["pac"] += 1
                    continue
                if not wb and -256 <= byte_off <= 255:
                    struct.pack_into("<I", self.buf, off, 0xF8400000 | ((byte_off & 0x1FF) << 12) | (rn << 5) | rt)
                    self.counts["pac"] += 1
                    continue
                if wb and -256 <= byte_off <= 255:
                    struct.pack_into("<I", self.buf, off, 0xF8400C00 | ((byte_off & 0x1FF) << 12) | (rn << 5) | rt)
                    self.counts["pac"] += 1
                    continue
            if (w & 0x3FFFFC00) == 0x38BFC000:
                struct.pack_into("<I", self.buf, off, 0x08DFFC00 | (w & 0xC00003FF))
                self.counts["lrcpc"] += 1
                continue
            if (w & 0xFFE00C00) == 0x1EE00C00:
                struct.pack_into("<I", self.buf, off, w ^ 0x00C00000)
                self.counts["fp16"] += 1
                continue
            if (w & 0x7FFFFC00) == 0x1EE60000:
                struct.pack_into("<I", self.buf, off, 0x0E023C00 | (w & 0x3FF))
                self.counts["fp16"] += 1
                continue
            if (w & 0x7FFFFC00) == 0x1EE70000 and ((w >> 5) & 31) == 31:
                struct.pack_into("<I", self.buf, off, 0x1E2703E0 | (w & 31))
                self.counts["fp16"] += 1
                continue
            if (w & 0xFFE01FE0) == 0x1EE01000:
                bits = base_rt._fp16_imm8_bits((w >> 13) & 0xFF)
                if (bits & 0xFF) == 0:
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

            site_vm = span.vm_addr + (off - span.file_off)
            helper_vm = self._get_or_emit_helper(site_vm, w)

            if (w & 0x3F200C00) == 0x38200000 and ((w >> 12) & 0xF) <= 8:
                self.counts["lse"] += 1
            elif (w & 0x3FA07C00) == 0x08A07C00:
                self.counts["cas"] += 1
            elif (w & 0xBFA17C01) == 0x08207C00:
                self.counts["casp"] += 1
            elif (w & 0xFFFFFC00) == 0x1E7E0000:
                self.counts["jscvt"] += 1
            elif (w & 0xFF200400) == 0xF8200400:
                self.counts["pac"] += 1
            else:
                self.counts["fp16"] += 1

            if not _insn_uses_gpr30(w) and off + 4 < span.file_off + span.size:
                nxt = struct.unpack_from("<I", orig_sec, off + 4 - span.file_off)[0]
                if nxt in (0xD65F03C0, 0xD65F0BFF, 0xD65F0FFF):
                    struct.pack_into("<I", self.buf, off, base_rt._encode_branch(site_vm, helper_vm))
                    continue
                if _is_x30_dead_cfg(orig_sec, off + 4 - span.file_off, 0, span.size):
                    struct.pack_into("<I", self.buf, off, _encode_bl(site_vm, helper_vm))
                    continue

            toff, tvm = self.mcaves.reserve_near(6, site_vm)
            if _can_branch(tvm + 8, helper_vm):
                tramp = [
                    0xD10243FF,
                    0xF90003FE,
                    _encode_bl(tvm + 8, helper_vm),
                    0xF94003FE,
                    0x910243FF,
                    base_rt._encode_branch(tvm + 20, site_vm + 4),
                ]
                for idx, word in enumerate(tramp):
                    struct.pack_into("<I", self.buf, toff + idx * 4, word)
                struct.pack_into("<I", self.buf, off, base_rt._encode_branch(site_vm, tvm))
            else:
                words = self._build_helper_words(self._canon_key(w))
                ioff, ivm = self.mcaves.reserve_near(len(words), site_vm)
                words[-1] = base_rt._encode_branch(ivm + (len(words) - 1) * 4, site_vm + 4)
                for idx, word in enumerate(words):
                    struct.pack_into("<I", self.buf, ioff + idx * 4, word)
                struct.pack_into("<I", self.buf, off, base_rt._encode_branch(site_vm, ivm))


def _rewrite_chained_fixups_26(buf: bytearray, data_off: int, base_vm: int) -> int:
    _, starts_rel = struct.unpack_from("<2I", buf, data_off)
    img_base = data_off + starts_rel
    seg_cnt = struct.unpack_from("<I", buf, img_base)[0]

    has_fmt7 = False
    for idx in range(seg_cnt):
        rel = struct.unpack_from("<I", buf, img_base + 4 + idx * 4)[0]
        if rel:
            fmt = struct.unpack_from("<H", buf, img_base + rel + 6)[0]
            if fmt == 7:
                has_fmt7 = True
                break
    if not has_fmt7:
        return base_rt._rewrite_chained_fixups(buf, data_off, base_vm)

    total = 0
    for idx in range(seg_cnt):
        rel = struct.unpack_from("<I", buf, img_base + 4 + idx * 4)[0]
        if rel == 0:
            continue
        seg_hdr = img_base + rel
        _, page_sz, fmt, seg_off, _, page_cnt = struct.unpack_from("<IHHQIH", buf, seg_hdr)
        if fmt == 6:
            continue
        if fmt not in (1, 7, 9, 12):
            raise RuntimeError(f"Unsupported chained pointer format {fmt} in segment {idx}")
        struct.pack_into("<H", buf, seg_hdr + 6, 6)
        in_stride = 4 if fmt == 7 else 8
        step_mul = 1 if fmt == 7 else 2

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
                out_step = step * step_mul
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
                cur += step * in_stride
    return total


def _normalize_dyld_dsc_magic(buf: bytearray, text_foff: int, text_fsz: int) -> int:
    patched = 0
    end = min(len(buf), text_foff + text_fsz)
    pos = text_foff
    while True:
        idx = buf.find(b"dyld_v1  arm64e\x00", pos, end)
        if idx < 0:
            break
        buf[idx : idx + 16] = b"dyld_v1   arm64\x00"
        patched += 1
        pos = idx + 16

    for off in range(text_foff, end - 15, 4):
        w0, w1, w2, w3 = struct.unpack_from("<4I", buf, off)
        rd = w0 & 31
        if (
            w0 == (0xD28C2400 | rd)
            and w1 == (0xF2ADAE40 | rd)
            and w2 == (0xF2C686C0 | rd)
            and w3 == (0xF2E00CA0 | rd)
        ):
            struct.pack_into(
                "<4I",
                buf,
                off,
                0xD2840400 | rd,
                0xF2AE4C20 | rd,
                0xF2C6CDA0 | rd,
                0xF2E00680 | rd,
            )
            patched += 1
    return patched


def _insert_ygr_stubs_segment(buf: bytearray, extra_bytes: int) -> tuple[bytearray, tuple[int, int, int]]:
    """Insert a 16 KiB-aligned R|X __YGR_STUBS LC_SEGMENT_64 immediately before __LINKEDIT."""
    seg_sz = (max(extra_bytes, 0x4000) + 0x3FFF) & ~0x3FFF
    _, _, _, _, ncmds, sizeofcmds, _, _ = struct.unpack_from("<8I", buf, 0)

    cursor = 32
    le_cmd_off = -1
    le_foff = 0
    max_vm_end = 0
    first_sect = len(buf)

    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<2I", buf, cursor)
        if cmd == LC_SEGMENT_64:
            segname = buf[cursor + 8 : cursor + 24].split(b"\x00", 1)[0].decode("latin1")
            vm, vmsz, foff, _, _, _, nsects, _ = struct.unpack_from("<4Q4I", buf, cursor + 24)
            if vm + vmsz > max_vm_end:
                max_vm_end = vm + vmsz
            if segname == "__LINKEDIT":
                le_cmd_off = cursor
                le_foff = foff
            sc = cursor + 72
            for _ in range(nsects):
                s_sz = struct.unpack_from("<Q", buf, sc + 40)[0]
                s_off = struct.unpack_from("<I", buf, sc + 48)[0]
                if 0 < s_off < first_sect and s_sz > 0:
                    first_sect = s_off
                sc += 80
        cursor += cmdsize

    if le_cmd_off < 0:
        raise RuntimeError("Cannot insert __YGR_STUBS: missing __LINKEDIT segment")

    if first_sect - (32 + sizeofcmds) < 88:
        # Compact dispensable non-runtime metadata commands (same order as macho_lc.add_weak_dylib)
        for drop_set in ((0x2A, 0x29, 0x2E), (0x2A, 0x29, 0x2E, 0x26)):
            comp_cmds: list[bytes] = []
            c_off = 32
            new_le_off = -1
            cur_out_off = 32
            for _ in range(ncmds):
                c_id, c_sz = struct.unpack_from("<2I", buf, c_off)
                if c_id not in drop_set:
                    if c_off == le_cmd_off:
                        new_le_off = cur_out_off
                    comp_cmds.append(bytes(buf[c_off : c_off + c_sz]))
                    cur_out_off += c_sz
                c_off += c_sz
            packed_comp = b"".join(comp_cmds)
            if first_sect - (32 + len(packed_comp)) >= 88 and new_le_off >= 0:
                buf[32 : 32 + sizeofcmds] = b"\x00" * sizeofcmds
                buf[32 : 32 + len(packed_comp)] = packed_comp
                ncmds = len(comp_cmds)
                sizeofcmds = len(packed_comp)
                le_cmd_off = new_le_off
                struct.pack_into("<2I", buf, 16, ncmds, sizeofcmds)
                break

    if first_sect - (32 + sizeofcmds) < 88:
        raise RuntimeError("Cannot insert __YGR_STUBS: insufficient Mach-O header padding")

    stub_vm = (max_vm_end + 0x3FFF) & ~0x3FFF
    stub_foff = le_foff

    # Shift all load-command file offsets pointing into __LINKEDIT (>= le_foff)
    cursor = 32
    kept_cmds: list[bytes] = []
    stub_lc = struct.pack(
        "<2I16s4Q4I",
        LC_SEGMENT_64,
        72,
        b"__YGR_STUBS\x00\x00\x00\x00\x00",
        stub_vm,
        seg_sz,
        stub_foff,
        seg_sz,
        5,
        5,
        0,
        0,
    )

    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<2I", buf, cursor)
        raw_cmd = bytearray(buf[cursor : cursor + cmdsize])
        if cursor == le_cmd_off:
            kept_cmds.append(stub_lc)
            old_foff = struct.unpack_from("<Q", raw_cmd, 40)[0]
            struct.pack_into("<Q", raw_cmd, 40, old_foff + seg_sz)
        elif cmd in LINKEDIT_DATA_CMDS and cmdsize >= 16:
            doff = struct.unpack_from("<I", raw_cmd, 8)[0]
            if doff >= le_foff:
                struct.pack_into("<I", raw_cmd, 8, doff + seg_sz)
        elif cmd == LC_SYMTAB and cmdsize >= 24:
            symoff, _, stroff, _ = struct.unpack_from("<4I", raw_cmd, 8)
            if symoff >= le_foff:
                symoff += seg_sz
            if stroff >= le_foff:
                stroff += seg_sz
            struct.pack_into("<I", raw_cmd, 8, symoff)
            struct.pack_into("<I", raw_cmd, 16, stroff)
        elif cmd == LC_DYSYMTAB and cmdsize >= 80:
            for fld_off in (32, 40, 48, 56, 64, 72):
                val = struct.unpack_from("<I", raw_cmd, fld_off)[0]
                if val >= le_foff:
                    struct.pack_into("<I", raw_cmd, fld_off, val + seg_sz)
        elif cmd in (LC_DYLD_INFO, LC_DYLD_INFO_ONLY) and cmdsize >= 48:
            for fld_off in (8, 16, 24, 32, 40):
                val = struct.unpack_from("<I", raw_cmd, fld_off)[0]
                if val >= le_foff:
                    struct.pack_into("<I", raw_cmd, fld_off, val + seg_sz)
        elif cmd == LC_TWOLEVEL_HINTS and cmdsize >= 16:
            hoff = struct.unpack_from("<I", raw_cmd, 8)[0]
            if hoff >= le_foff:
                struct.pack_into("<I", raw_cmd, 8, hoff + seg_sz)
        kept_cmds.append(bytes(raw_cmd))
        cursor += cmdsize

    packed = b"".join(kept_cmds)
    out = bytearray(len(buf) + seg_sz)
    out[:stub_foff] = buf[:stub_foff]
    # Zeroed [stub_foff : stub_foff + seg_sz]
    out[stub_foff + seg_sz :] = buf[stub_foff:]
    out[32 : 32 + len(packed)] = packed
    struct.pack_into("<2I", out, 16, ncmds + 1, len(packed))
    return out, (stub_foff, stub_foff + seg_sz, stub_vm)


def _strip_sig_in_memory(raw: bytes) -> bytearray:
    buf = bytearray(raw)
    if len(buf) < 32:
        return buf
    magic, _, _, _, ncmds, sizeofcmds, _, _ = struct.unpack_from("<8I", buf, 0)
    if magic != MH_MAGIC_64:
        return buf
    off = 32
    kept: list[bytes] = []
    removed = False
    sig_off = sig_sz = 0
    le_idx = -1
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<2I", buf, off)
        if cmd == LC_CODE_SIGNATURE:
            sig_off, sig_sz = struct.unpack_from("<2I", buf, off + 8)
            removed = True
        else:
            if cmd == LC_SEGMENT_64 and buf[off + 8 : off + 18] == b"__LINKEDIT":
                le_idx = len(kept)
            kept.append(bytes(buf[off : off + cmdsize]))
        off += cmdsize
    if not removed:
        return buf
    packed = b"".join(kept)
    buf[32 : 32 + sizeofcmds] = b"\x00" * sizeofcmds
    buf[32 : 32 + len(packed)] = packed
    struct.pack_into("<2I", buf, 16, len(kept), len(packed))
    if sig_off > 0 and sig_off + sig_sz >= len(buf) - 16:
        if le_idx >= 0:
            lo = 32 + sum(len(x) for x in kept[:le_idx])
            foff, fsz = struct.unpack_from("<QQ", buf, lo + 40)
            if foff <= sig_off < foff + fsz:
                new_fsz = sig_off - foff
                struct.pack_into("<Q", buf, lo + 48, new_fsz)
                vmsz = (new_fsz + 0x3FFF) & ~0x3FFF
                struct.pack_into("<Q", buf, lo + 32, max(vmsz, 0x4000))
        del buf[sig_off:]
    return buf


def is_code_section(buf: bytes, segment: int, section: int) -> bool:
    """Identify code even when a custom section lacks S_ATTR_*_INSTRUCTIONS."""
    flags = struct.unpack_from("<I", buf, section + 64)[0]
    if flags & SECT_CODE_MASK:
        return True
    # The LMDB functions in MTLAssetUpgraderD are in __TEXT,text_env.
    # Other regular sections in the executable mapping include arbitrary data.
    if flags != 0 or buf[section:section + 16].rstrip(b"\0") != b"text_env":
        return False
    if buf[segment + 8:segment + 24].rstrip(b"\0") != b"__TEXT":
        return False
    initprot = struct.unpack_from("<I", buf, segment + 60)[0]
    addr, size, off = struct.unpack_from("<QQI", buf, section + 32)
    return bool(initprot & 4) and not ((addr | size | off) & 3) and off > 0 and off + size <= len(buf)


def _parse_macho_layout(
    buf: bytearray, path: str
) -> tuple[int, int, int, int, int, list[CodeSection26], Optional[tuple[int, int]], list[tuple[int, int]]]:
    _, _, _, filetype, ncmds, sizeofcmds, _, _ = struct.unpack_from("<8I", buf, 0)
    cursor = 32
    text_vm: Optional[int] = None
    text_foff = 0
    text_fsz = 0
    first_sect = len(buf)
    last_sect_end = 0
    code_spans: list[CodeSection26] = []
    fixups_cmd: Optional[tuple[int, int]] = None
    dic_cmd: Optional[tuple[int, int]] = None

    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<2I", buf, cursor)
        if cmd == LC_SEGMENT_64:
            segname = buf[cursor + 8 : cursor + 24].split(b"\x00", 1)[0].decode("latin1")
            vm, _, foff, fsz, _, _, nsects, _ = struct.unpack_from("<4Q4I", buf, cursor + 24)
            if segname == "__TEXT":
                text_vm = vm
                text_foff = foff
                text_fsz = fsz
            sc = cursor + 72
            for _ in range(nsects):
                s_addr, s_sz = struct.unpack_from("<2Q", buf, sc + 32)
                s_off = struct.unpack_from("<I", buf, sc + 48)[0]
                if segname == "__TEXT" and s_sz > 0:
                    if 0 < s_off < first_sect:
                        first_sect = s_off
                    if s_off + s_sz > last_sect_end:
                        last_sect_end = s_off + s_sz
                if s_sz > 0 and is_code_section(buf, cursor, sc):
                    code_spans.append(CodeSection26(s_off, s_sz, s_addr))
                sc += 80
        elif cmd == LC_DYLD_CHAINED_FIXUPS:
            fixups_cmd = struct.unpack_from("<2I", buf, cursor + 8)
        elif cmd == LC_DATA_IN_CODE:
            dic_cmd = struct.unpack_from("<2I", buf, cursor + 8)
        cursor += cmdsize

    if text_vm is None:
        raise RuntimeError(f"Missing __TEXT segment in {path}")

    skip_ranges: list[tuple[int, int]] = []
    if dic_cmd and dic_cmd[1] >= 8 and dic_cmd[0] + dic_cmd[1] <= len(buf):
        doff, dsz = dic_cmd
        for pos in range(doff, doff + dsz - 7, 8):
            r_off, r_len, _ = struct.unpack_from("<IHH", buf, pos)
            if r_len > 0:
                skip_ranges.append((r_off, r_off + r_len))

    return filetype, sizeofcmds, text_vm, text_foff, text_fsz, code_spans, fixups_cmd, skip_ranges


def _collect_exec_caves(buf: bytearray, reserve_hdr_bytes: int) -> list[tuple[int, int, int]]:
    """Collect zero-verified cave spans from all executable (initprot & 4) segments (__TEXT / __TEXT_EXEC)."""
    _, _, _, _, ncmds, sizeofcmds, _, _ = struct.unpack_from("<8I", buf, 0)
    hdr_guard_end = (32 + sizeofcmds + reserve_hdr_bytes + 3) & ~3
    spans: list[tuple[int, int, int]] = []
    cur = 32
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<2I", buf, cur)
        if cmd == LC_SEGMENT_64 and cmdsize >= 72:
            vm, _, foff, fsz, _, initprot, nsects, _ = struct.unpack_from("<4Q4I", buf, cur + 24)
            if (initprot & 4) and fsz > 0 and foff + fsz <= len(buf):
                occ: list[tuple[int, int]] = []
                if foff == 0:
                    occ.append((0, hdr_guard_end))
                sc = cur + 72
                for _ in range(nsects):
                    s_sz = struct.unpack_from("<Q", buf, sc + 40)[0]
                    s_off = struct.unpack_from("<I", buf, sc + 48)[0]
                    if s_sz > 0 and foff <= s_off < foff + fsz:
                        occ.append((s_off, min(foff + fsz, s_off + s_sz)))
                    sc += 80
                occ.sort()
                cur_end = foff
                seg_end = foff + fsz
                for s_lo, s_hi in occ:
                    if s_lo > cur_end + 8:
                        glo = (cur_end + 3) & ~3
                        ghi = s_lo & ~3
                        if ghi > glo:
                            spans.append((glo, ghi, vm + (glo - foff)))
                    if s_hi > cur_end:
                        cur_end = s_hi
                if seg_end > cur_end + 8:
                    glo = (cur_end + 15) & ~15 if cur_end > foff else ((cur_end + 3) & ~3)
                    ghi = seg_end & ~3
                    if ghi > glo:
                        spans.append((glo, ghi, vm + (glo - foff)))
        cur += cmdsize
    return spans


def retarget_macho_bytes(stripped_buf: bytearray, path: str) -> tuple[bytearray, dict[str, int], bool]:
    """Translate a signature-stripped 64-bit arm64e Mach-O buffer to arm64 in memory."""
    base_snapshot = bytes(stripped_buf)
    buf = bytearray(base_snapshot)
    struct.pack_into("<I", buf, 8, 0)  # CPU_SUBTYPE_ARM64_ALL

    filetype, _, text_vm, text_foff, text_fsz, code_spans, fixups_cmd, skip_ranges = _parse_macho_layout(
        buf, path
    )
    if text_foff != 0:
        raise RuntimeError(f"Unexpected __TEXT fileoff {text_foff} in {path}")

    fixup_cnt = 0
    if fixups_cmd and fixups_cmd[1] > 0:
        fixup_cnt = _rewrite_chained_fixups_26(buf, fixups_cmd[0], text_vm)

    if filetype == MH_DYLINKER:
        _normalize_dyld_dsc_magic(buf, text_foff, text_fsz)

    post_fixup_snapshot = bytes(buf)

    try:
        caves = MultiCaveArena(buf, _collect_exec_caves(buf, reserve_hdr_bytes=64))
        tr = Arm64Translator26(buf, caves, skip_ranges=skip_ranges)
        for sp in code_spans:
            tr.rewrite_code_section(sp)
        tr.counts["fixups"] = fixup_cnt
        return buf, tr.counts, False
    except CaveExhaustedError:
        est_sites = 0
        for sp in code_spans:
            sec_ba = bytearray(post_fixup_snapshot[sp.file_off : sp.file_off + sp.size])
            c_rels = _scan_unsupported_offsets_c(sec_ba)
            if c_rels is not None:
                for rel in c_rels:
                    w = struct.unpack_from("<I", sec_ba, rel)[0]
                    if (w & 0xFFFF0000) != 0xDAC10000 and (w & 0xFEDFF800) != 0xD61F0800:
                        est_sites += 1
            else:
                for off in range(sp.file_off, sp.file_off + sp.size - 3, 4):
                    w = struct.unpack_from("<I", post_fixup_snapshot, off)[0]
                    if is_t8010_unsupported_opcode(w) and (w & 0xFFFF0000) != 0xDAC10000 and (w & 0xFEDFF800) != 0xD61F0800:
                        est_sites += 1
        extra_sz = max(0x8000, est_sites * 32 + 0x4000)
        buf2, stub_span = _insert_ygr_stubs_segment(bytearray(post_fixup_snapshot), extra_sz)
        _, _, _, _, _, code_spans2, _, skip_ranges2 = _parse_macho_layout(buf2, path)
        exec_caves2 = [sp for sp in _collect_exec_caves(buf2, reserve_hdr_bytes=32) if sp != stub_span]
        exec_caves2.append(stub_span)
        caves2 = MultiCaveArena(buf2, exec_caves2)
        tr2 = Arm64Translator26(buf2, caves2, skip_ranges=skip_ranges2)
        for sp in code_spans2:
            tr2.rewrite_code_section(sp)
        tr2.counts["fixups"] = fixup_cnt
        return buf2, tr2.counts, True


def _extract_fat_arm64_slice(raw: bytes) -> Optional[tuple[bytes, int]]:
    """If FAT archive contains an ARM64 slice, prefer arm64 over arm64e and return (slice_bytes, cpusubtype)."""
    if len(raw) < 8:
        return None
    m_be = struct.unpack_from(">I", raw, 0)[0]
    if m_be not in (0xCAFEBABE, 0xCAFEBABF):
        return None
    nfat = struct.unpack_from(">I", raw, 4)[0]
    is64 = m_be == 0xCAFEBABF
    ent_sz = 32 if is64 else 20
    if 8 + nfat * ent_sz > len(raw):
        return None
    arm64_slices: list[tuple[int, int, int]] = []
    for i in range(nfat):
        eoff = 8 + i * ent_sz
        if is64:
            ct, cs, off, sz, _ = struct.unpack_from(">IIQQI", raw, eoff)
        else:
            ct, cs, off, sz, _ = struct.unpack_from(">5I", raw, eoff)
        if ct == CPU_TYPE_ARM64 and off + sz <= len(raw):
            arm64_slices.append((cs, off, sz))
    if not arm64_slices:
        return None
    # Prefer existing plain arm64 slice ((cs & 0xFF) == 0) over arm64e ((cs & 0xFF) == 2)
    arm64_slices.sort(key=lambda item: (0 if (item[0] & 0xFF) == 0 else 1, item[0] & 0xFF))
    cs, off, sz = arm64_slices[0]
    return raw[off : off + sz], cs


def _process_one_binary(task: tuple[str, bool, bool]) -> dict[str, Any]:
    path, dry_run, is_hardlink = task
    tmp_bin: Optional[str] = None
    tmp_ent: Optional[str] = None
    try:
        st = os.lstat(path)
        raw = Path(path).read_bytes()

        fat_res = _extract_fat_arm64_slice(raw)
        was_fat = False
        if fat_res is not None:
            raw, fat_cs = fat_res
            was_fat = True
            if (fat_cs & 0xFF) != 2 and not dry_run:
                # Thin directly to existing plain arm64 slice via atomic replace
                parent = os.path.dirname(path) or "."
                fd, tmp_bin = tempfile.mkstemp(prefix=".ygr_thin_", dir=parent)
                with os.fdopen(fd, "wb") as fh:
                    fh.write(raw)
                os.chmod(tmp_bin, st.st_mode & 0o7777)
                try:
                    os.chown(tmp_bin, st.st_uid, st.st_gid)
                except PermissionError:
                    pass
                os.replace(tmp_bin, path)
                tmp_bin = None
                return {
                    "status": "retargeted",
                    "path": path,
                    "hardlink_broken": is_hardlink,
                    "added_stubs_seg": False,
                    "counts": {"pac": 0, "lrcpc": 0, "lse": 0, "cas": 0, "casp": 0, "jscvt": 0, "fp16": 0, "fixups": 0, "helpers": 0},
                }

        magic, cputype, cpusub, filetype = struct.unpack_from("<4I", raw, 0)
        if magic != MH_MAGIC_64 or cputype != CPU_TYPE_ARM64:
            return {"status": "skipped", "path": path}
        if (cpusub & 0xFF) != 2:
            return {"status": "already_arm64", "path": path}

        cs_info = verify_macho_sig.parse_macho_cs_info(raw)
        ident = cs_info["identifier"] if (cs_info and cs_info.get("identifier")) else os.path.basename(path)
        ent_xml = cs_info["ent_xml_raw"] if (cs_info and cs_info.get("ent_xml_raw")) else b""

        if dry_run:
            stripped = _strip_sig_in_memory(raw)
            _, counts, added_seg = retarget_macho_bytes(stripped, path)
            return {
                "status": "retargeted",
                "path": path,
                "hardlink_broken": is_hardlink,
                "added_stubs_seg": added_seg,
                "counts": counts,
            }

        stripped_mem = _strip_sig_in_memory(raw)
        out_buf, counts, added_seg = retarget_macho_bytes(stripped_mem, path)

        parent = os.path.dirname(path) or "."
        fd, tmp_bin = tempfile.mkstemp(prefix=".ygr_rt26_", dir=parent)
        with os.fdopen(fd, "wb") as fh:
            fh.write(out_buf)

        resign_skipped = False
        if cs_info is not None or filetype in (2, 6, 7, 8, 9, 11) or was_fat:
            if ent_xml:
                try:
                    parsed_ent = plistlib.loads(ent_xml)
                except Exception:
                    parsed_ent = None
                if isinstance(parsed_ent, dict):
                    efd, tmp_ent = tempfile.mkstemp(prefix=".ygr_ent_", suffix=".plist", dir=a10_host.work_tmp_root())
                    with os.fdopen(efd, "wb") as efh:
                        efh.write(ent_xml if ent_xml.endswith(b"\n") else ent_xml + b"\n")
            try:
                a10_host.sign_macho(tmp_bin, ident, ent_plist=tmp_ent, der=bool(tmp_ent))
            except subprocess.CalledProcessError:
                if filetype == MH_KEXT_BUNDLE and not a10_host.IS_MACOS:
                    # Linux ldid rejects MH_KEXT_BUNDLE (filetype 11: "Unsupported Mach-O type").
                    # Keep the stripped, ARMv8.0-retargeted Mach-O untouched.
                    resign_skipped = True
                else:
                    raise

        os.chmod(tmp_bin, st.st_mode & 0o7777)
        try:
            os.chown(tmp_bin, st.st_uid, st.st_gid)
        except PermissionError:
            pass
        os.replace(tmp_bin, path)
        tmp_bin = None

        return {
            "status": "retargeted",
            "path": path,
            "hardlink_broken": is_hardlink,
            "added_stubs_seg": added_seg,
            "resign_skipped": resign_skipped,
            "counts": counts,
        }
    except Exception as exc:
        return {"status": "failed", "path": path, "error": f"{type(exc).__name__}: {exc}"}
    finally:
        for tp in (tmp_bin, tmp_ent):
            if tp and os.path.exists(tp):
                try:
                    os.unlink(tp)
                except OSError:
                    pass


def classify_file_fast(path: str) -> str:
    """Fast 32-byte header classification without reading entire non-Mach-O files."""
    try:
        with open(path, "rb") as fh:
            hdr = fh.read(64)
    except OSError:
        return "skipped"
    if len(hdr) < 32:
        return "skipped"
    if hdr[:7] == b"dyld_v1":
        return "skipped"
    magic, cputype, cpusub = struct.unpack_from("<3I", hdr, 0)
    if magic == MH_MAGIC_64:
        if cputype != CPU_TYPE_ARM64:
            return "skipped"
        return "arm64e" if (cpusub & 0xFF) == 2 else "already_arm64"
    m_be = struct.unpack_from(">I", hdr, 0)[0]
    if m_be in (0xCAFEBABE, 0xCAFEBABF):
        try:
            raw = Path(path).read_bytes()
        except OSError:
            return "skipped"
        sl = _extract_fat_arm64_slice(raw)
        if sl is None:
            return "skipped"
        return "arm64e"
    return "skipped"


def _detect_host_ram_gb() -> int:
    try:
        if sys.platform.startswith("linux") and os.path.isfile("/proc/meminfo"):
            with open("/proc/meminfo", "r", encoding="utf-8", errors="ignore") as fh:
                for ln in fh:
                    if ln.startswith("MemTotal:"):
                        kb = int(ln.split()[1])
                        return max(1, kb // (1024 * 1024))
        elif sys.platform == "darwin":
            out = subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True).strip()
            return max(1, int(out) // (1024 ** 3))
    except Exception:
        pass
    return 0


def retarget_tree(
    root_path: Path,
    *,
    workers: int = 0,
    dry_run: bool = False,
    report_path: Optional[Path] = None,
) -> dict[str, Any]:
    t0 = time.time()
    if workers <= 0:
        cpu_w = min(16, max(1, os.cpu_count() or 4))
        ram_gb = _detect_host_ram_gb()
        if ram_gb > 0:
            # Cap concurrent ProcessPoolExecutor workers on 7-8 GB hosts to avoid OOM
            ram_w = max(2, ram_gb // 2)
            workers = min(cpu_w, ram_w)
        else:
            workers = cpu_w

    # Pre-warm C scanner shared library once in parent process before spawning workers.
    _load_c_scan_lib()

    total = 0
    already_arm64 = 0
    skipped = 0
    tasks: list[tuple[str, bool, bool]] = []

    used_c_walk = False
    if root_path.is_dir():
        list_bin = _ensure_list_arm64e_bin()
        if list_bin is not None:
            fd, list_json = tempfile.mkstemp(prefix=".ygr_list_", suffix=".json")
            os.close(fd)
            try:
                proc = subprocess.run(
                    [str(list_bin), "--list-arm64e", "--threads", str(workers), "--report", list_json, str(root_path)],
                    capture_output=True,
                    text=True,
                )
                if proc.returncode == 0 and os.path.isfile(list_json) and os.path.getsize(list_json) > 0:
                    lrep = json.loads(Path(list_json).read_text(encoding="utf-8"))
                    total = int(lrep.get("total", 0))
                    already_arm64 = int(lrep.get("already_arm64", 0))
                    skipped = int(lrep.get("skipped", 0))
                    for fp, is_hl in lrep.get("arm64e", []):
                        tasks.append((str(fp), dry_run, bool(is_hl)))
                    used_c_walk = True
            finally:
                if os.path.exists(list_json):
                    os.unlink(list_json)

    if not used_c_walk:
        candidates: list[tuple[str, int, int, int]] = []
        if root_path.is_file() and not root_path.is_symlink():
            st = os.lstat(root_path)
            candidates.append((str(root_path), st.st_dev, st.st_ino, st.st_nlink))
        elif root_path.is_dir():
            for dirpath, dirnames, filenames in os.walk(root_path):
                dirnames.sort()
                filenames.sort()
                for fn in filenames:
                    if fn.startswith(".ygr_rt26_") or fn.startswith(".ygr_thin_"):
                        continue
                    fp = os.path.join(dirpath, fn)
                    try:
                        st = os.lstat(fp)
                    except OSError:
                        continue
                    if not os.path.isfile(fp) or os.path.islink(fp):
                        continue
                    candidates.append((fp, st.st_dev, st.st_ino, st.st_nlink))
        else:
            raise FileNotFoundError(f"Target path not found: {root_path}")

        inode_counts: dict[tuple[int, int], int] = {}
        for _, dev, ino, _ in candidates:
            key = (dev, ino)
            inode_counts[key] = inode_counts.get(key, 0) + 1

        total = len(candidates)
        for fp, dev, ino, nlink in candidates:
            kind = classify_file_fast(fp)
            if kind == "already_arm64":
                already_arm64 += 1
            elif kind == "arm64e":
                is_hl = nlink > 1 or inode_counts.get((dev, ino), 1) > 1
                tasks.append((fp, dry_run, is_hl))
            else:
                skipped += 1

    retargeted = 0
    failed = 0
    hardlinks_broken = 0
    stubs_segments_added = 0
    kext_resign_skipped = 0
    opcode_totals = {
        "pac": 0,
        "lrcpc": 0,
        "lse": 0,
        "cas": 0,
        "casp": 0,
        "jscvt": 0,
        "fp16": 0,
        "fixups": 0,
        "helpers": 0,
    }
    failures: list[dict[str, str]] = []

    if tasks:
        if workers == 1 or len(tasks) == 1:
            results = [_process_one_binary(t) for t in tasks]
        else:
            with concurrent.futures.ProcessPoolExecutor(max_workers=workers) as ex:
                results = list(ex.map(_process_one_binary, tasks, chunksize=max(1, len(tasks) // (workers * 4))))

        for res in results:
            status = res["status"]
            if status == "retargeted":
                retargeted += 1
                if res.get("hardlink_broken"):
                    hardlinks_broken += 1
                if res.get("added_stubs_seg"):
                    stubs_segments_added += 1
                if res.get("resign_skipped"):
                    kext_resign_skipped += 1
                for k, v in res.get("counts", {}).items():
                    opcode_totals[k] = opcode_totals.get(k, 0) + int(v)
            elif status == "already_arm64":
                already_arm64 += 1
            elif status == "skipped":
                skipped += 1
            else:
                failed += 1
                failures.append({"path": res["path"], "error": res.get("error", "unknown")})

    report: dict[str, Any] = {
        "root": str(root_path),
        "dry_run": dry_run,
        "workers": workers,
        "total": total,
        "retargeted": retargeted,
        "already_arm64": already_arm64,
        "skipped": skipped,
        "failed": failed,
        "hardlinks_broken": hardlinks_broken,
        "stubs_segments_added": stubs_segments_added,
        "kext_resign_skipped": kext_resign_skipped,
        "opcode_counts": opcode_totals,
        "elapsed_sec": round(time.time() - t0, 2),
        "failures": failures[:50],
    }

    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print(
        f"[ygr_arm64_retarget_26] root={root_path} dry_run={dry_run} "
        f"total={total} retargeted={retargeted} already_arm64={already_arm64} "
        f"skipped={skipped} failed={failed} hardlinks_broken={hardlinks_broken} "
        f"stubs_seg={stubs_segments_added} kext_resign_skipped={kext_resign_skipped} elapsed={report['elapsed_sec']}s",
        flush=True,
    )
    return report


def retarget_binary(path: str, resign_ident: Optional[str] = None, ent_plist: Optional[str] = None) -> bool:
    """Single-binary compatibility entry point matching ygr_arm64_retarget.retarget_binary."""
    p = Path(path)
    raw = p.read_bytes()
    if len(raw) < 32:
        return False
    magic, cputype, cpusub = struct.unpack_from("<3I", raw, 0)
    if magic != MH_MAGIC_64 or cputype != CPU_TYPE_ARM64 or (cpusub & 0xFF) != 2:
        return False
    st = os.lstat(path)
    parent = os.path.dirname(path) or "."
    fd, tmp_bin = tempfile.mkstemp(prefix=".ygr_rt26_", dir=parent)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
        macho_lc.strip_sig(tmp_bin)
        out_buf, counts, _ = retarget_macho_bytes(bytearray(Path(tmp_bin).read_bytes()), path)
        Path(tmp_bin).write_bytes(out_buf)
        if resign_ident:
            a10_host.sign_macho(tmp_bin, resign_ident, ent_plist=ent_plist, der=bool(ent_plist))
        os.chmod(tmp_bin, st.st_mode & 0o7777)
        os.replace(tmp_bin, path)
        tmp_bin = ""
        print(f"OK retargeted {p.name}: {counts}", flush=True)
        return True
    finally:
        if tmp_bin and os.path.exists(tmp_bin):
            os.unlink(tmp_bin)


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Bulk Mach-O ARMv8.3-A (arm64e) -> ARMv8.0-A (arm64) translator")
    ap.add_argument("root_dir", help="Mounted DMG root directory or single Mach-O binary")
    ap.add_argument("--workers", type=int, default=0, help="Worker process count (default: auto)")
    ap.add_argument("--dry-run", action="store_true", help="Translate in memory without modifying disk")
    ap.add_argument("--report", default=None, help="Output JSON report path")
    args = ap.parse_args(argv)

    rep_p = Path(args.report) if args.report else None
    report = retarget_tree(
        Path(args.root_dir),
        workers=args.workers,
        dry_run=args.dry_run,
        report_path=rep_p,
    )
    return 1 if report["failed"] > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())

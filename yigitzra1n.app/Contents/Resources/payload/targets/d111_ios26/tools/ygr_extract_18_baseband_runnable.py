#!/usr/bin/env python3
"""Recover runnable standalone arm64 /usr/lib/18/*.dylib baseband stack from an arm64 dyld_shared_cache.

Rewrites LC_ID_DYLIB and cross-library LC_LOAD*_DYLIB paths from /usr/lib/lib<Name>.dylib
to /usr/lib/18/<Name>.dylib (exact same byte length), rebuilds local GOT/stubs/branch-island
targets and DYLD_CHAINED_FIXUPS, and optionally applies the dynamic Intel A10 (D101/D111)
TelephonyUtilDynamic (+100 board model) and TelephonyCapabilities (programmerType=2, chipID=0x65)
overrides.
"""
import argparse
import bisect
import mmap
import os
import shutil
import struct
import subprocess
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Optional, Tuple

PAGE = 0x4000

BASEBAND_18_IMAGES: Tuple[Tuple[str, str], ...] = (
    ("/usr/lib/libARI.dylib", "ARI.dylib"),
    ("/usr/lib/libBBUpdaterDynamic.dylib", "BBUpdaterDynamic.dylib"),
    ("/usr/lib/libBasebandSharedServices.dylib", "BasebandSharedServices.dylib"),
    ("/usr/lib/libETLDLOADDynamic.dylib", "ETLDLOADDynamic.dylib"),
    ("/usr/lib/libETLDynamic.dylib", "ETLDynamic.dylib"),
    ("/usr/lib/libETLEFSDumpDynamic.dylib", "ETLEFSDumpDynamic.dylib"),
    ("/usr/lib/libETLSAHDynamic.dylib", "ETLSAHDynamic.dylib"),
    ("/usr/lib/libHDLCDynamic.dylib", "HDLCDynamic.dylib"),
    ("/usr/lib/libHSFilerDynamic.dylib", "HSFilerDynamic.dylib"),
    ("/usr/lib/libIOABP.dylib", "IOABP.dylib"),
    ("/usr/lib/libIOACIPC.dylib", "IOACIPC.dylib"),
    ("/usr/lib/libIOACIPCBB.dylib", "IOACIPCBB.dylib"),
    ("/usr/lib/libKTLDynamic.dylib", "KTLDynamic.dylib"),
    ("/usr/lib/libPCITransport.dylib", "PCITransport.dylib"),
    ("/usr/lib/libRemoteTelephonyTransport.dylib", "RemoteTelephonyTransport.dylib"),
    ("/usr/lib/libReverseProxyDevice.dylib", "ReverseProxyDevice.dylib"),
    ("/usr/lib/libTelephonyBasebandDynamic.dylib", "TelephonyBasebandDynamic.dylib"),
    ("/usr/lib/libTelephonyCapabilities.dylib", "TelephonyCapabilities.dylib"),
    ("/usr/lib/libTelephonyDebugDynamic.dylib", "TelephonyDebugDynamic.dylib"),
    ("/usr/lib/libTelephonyUtilDynamic.dylib", "TelephonyUtilDynamic.dylib"),
)

CAMERA_18_IMAGES: Tuple[Tuple[str, str], ...] = (
    ("/System/Library/PrivateFrameworks/H9ISPServices.framework/H9ISPServices",
     "System/Library/PrivateFrameworks/H9ISPServices.framework/H9ISPServices"),
    ("/System/Library/MediaCapture/H9ISP.mediacapture",
     "System/Library/MediaCapture/H9ISP.mediacapture"),
    ("/System/Library/VideoProcessors/GNR.videoprocessor",
     "System/Library/VideoProcessors/GNR.videoprocessor"),
    ("/System/Library/VideoProcessors/HDR.videoprocessor",
     "System/Library/VideoProcessors/HDR.videoprocessor"),
)

REMAP_18: Dict[str, str] = {
    src: f"/usr/lib/18/{dst}" for src, dst in BASEBAND_18_IMAGES
}

DYLIB_LOAD_CMDS = (12, 0x80000018, 0x8000001F, 32, 0x80000023)


def unpack(buf, off, fmt="I"):
    return struct.unpack_from("<" + fmt, buf, off)


def u32(buf, off):
    return unpack(buf, off)[0]


def string(buf, off=0):
    end = buf.find(b"\0", off)
    if end < 0:
        raise ValueError("unterminated string at %#x" % off)
    return buf[off:end]


def mapped(path):
    with open(path, "rb") as f:
        return mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)


def name(b, p):
    return bytes(b[p:p + 16]).split(b"\0")[0].decode("ascii", "replace")


def signed(x, bits):
    return (x ^ (1 << (bits - 1))) - (1 << (bits - 1))


def page_target(pc, w):
    return (pc & ~4095) + (signed(((w >> 29) & 3) | ((w >> 3) & 0x1FFFFC), 21) << 12)


def branch(pc, w):
    return pc + signed(w & 0x3FFFFFF, 26) * 4


def check(condition, message):
    if not condition:
        raise ValueError(message)


def align(n, page=PAGE):
    return (n + page - 1) & -page


def put(buf, off, value, fmt="I"):
    struct.pack_into("<" + fmt, buf, off, value)


def pack(fmt, *args):
    return struct.pack("<" + fmt, *args)


def adrp(pc, word, dest):
    delta = ((dest >> 12) - (pc >> 12)) & 0x1FFFFF
    return (word & 0x9F00001F) | ((delta & 3) << 29) | ((delta >> 2) << 5)


class Cache:
    def __init__(self, path: Path):
        main = mapped(path)
        if main[:16] != b"dyld_v1   arm64\0":
            raise ValueError("expected arm64 dyld_shared_cache")
        self.base = unpack(main, 224, "Q")[0]
        files = [main]
        off, count = unpack(main, 392, "II")
        for i in range(count):
            p = off + i * 56
            sub_sfx = string(main, p + 24).decode()
            m = mapped(str(path) + sub_sfx)
            if m[88:104] != main[p:p + 16]:
                raise ValueError(f"subcache UUID mismatch for {sub_sfx}")
            files.append(m)
        self.maps = {}
        for m in files:
            off, count = unpack(m, 312, "II")
            for i in range(count):
                a, size, pos, slide, length = unpack(m, off + i * 56, "5Q")
                self.maps[a] = (a + size, m, pos, slide, length)
        self.keys = sorted(self.maps)
        opt_off = unpack(main, 464, "Q")[0]
        self.selector_base = 0
        if opt_off:
            opt = self.base + opt_off
            self.selector_base = self.base + unpack(self.read(opt, 72), 48, "Q")[0]
        off, count = unpack(main, 448, "II")
        self.images: Dict[str, int] = {}
        for i in range(count):
            a, nm = unpack(main, off + i * 32, "Q16xI")
            self.images[string(main, nm).decode()] = a
        sym_path = Path(str(path) + ".symbols")
        self.symbols = mapped(sym_path) if sym_path.is_file() else None
        if self.symbols is not None and self.symbols[88:104] != main[400:416]:
            raise ValueError("symbols UUID mismatch")
        self._exports_cache: Dict[str, List[Tuple[bytes, int, int, int, bytes]]] = {}

    def locals_for(self, base):
        if self.symbols is None:
            return
        m = self.symbols
        h, = unpack(m, 72, "Q")
        syms, _, strings, _, entries, count = unpack(m, h, "6I")
        for i in range(count):
            offset, first, n = unpack(m, h + entries + 16 * i, "QII")
            if self.base + offset == base:
                for j in range(first, first + n):
                    idx, kind, sec, desc, value = unpack(m, h + syms + j * 16, "IBBHQ")
                    yield string(m, h + strings + idx), kind, sec, desc, value
                return

    def cstr(self, a):
        m, p = self.locate(a)
        return string(m, p)

    def locate(self, a):
        idx = bisect.bisect_right(self.keys, a) - 1
        if idx < 0:
            raise ValueError(hex(a))
        k = self.keys[idx]
        end, m, pos, _, _ = self.maps[k]
        if not k <= a < end:
            raise ValueError(hex(a))
        return m, pos + a - k

    def read(self, a, size):
        m, p = self.locate(a)
        return m[p:p + size]

    def commands(self, a):
        m, p = self.locate(a)
        n = u32(m, p + 16)
        p += 32
        for _ in range(n):
            cmd, size = unpack(m, p, "II")
            yield cmd, bytearray(m[p:p + size])
            p += size

    def pointers(self, start, size):
        idx = bisect.bisect_right(self.keys, start) - 1
        if idx < 0:
            return
        k = self.keys[idx]
        end, m, pos, slide, _ = self.maps[k]
        if not slide:
            return
        version, page, starts, count, extras, _, mask, add = unpack(m, slide, "6IQQ")
        if version != 2 or start + size > end:
            raise ValueError(f"unsupported slide v{version} at {hex(start)}")
        shift = (mask & -mask).bit_length() - 3

        def walk_chain(offset):
            while True:
                raw, = unpack(m, pos + offset, "Q")
                value = raw & ~mask
                if start <= k + offset < start + size and value:
                    yield k + offset, value + add
                delta = (raw & mask) >> shift
                if not delta:
                    break
                offset += delta

        p0 = (start - k) // page
        p1 = (start + size - k + page - 1) // page
        for i in range(p0, min(p1, count)):
            first = unpack(m, slide + starts + 2 * i, "H")[0]
            if first == 0xFFFF or (first & 0x4000):
                continue
            if first & 0x8000:
                ei = first & 0x3FFF
                while True:
                    ent = unpack(m, slide + extras + 2 * ei, "H")[0]
                    yield from walk_chain(page * i + (ent & 0x7FFF) * 4)
                    if ent & 0x8000:
                        break
                    ei += 1
            else:
                yield from walk_chain(page * i + first * 4)


def parse_exports_full(data, start, base):
    """Yield (sym, flags, target_or_ordinal, reexport_name) from LC_DYLD_EXPORTS_TRIE."""
    def leb(p):
        x = shift = 0
        while True:
            b = data[p]
            p += 1
            x |= (b & 127) << shift
            if b < 128:
                return x, p
            shift += 7

    def visit(p, prefix):
        size, p = leb(p)
        if size:
            flags, q = leb(p)
            if flags & 0x08:  # EXPORT_SYMBOL_FLAGS_REEXPORT
                dep_ord, q = leb(q)
                imp_name = string(data, q)
                yield prefix, flags, dep_ord, imp_name or prefix
            elif flags & 0x10:  # STUB_AND_RESOLVER
                stub_off, q = leb(q)
                res_off, q = leb(q)
                yield prefix, flags, base + stub_off, b""
            else:
                val, q = leb(q)
                yield prefix, flags, base + val, b""
            p += size
        count = data[p]
        p += 1
        for _ in range(count):
            edge = string(data, p)
            child, p = leb(p + len(edge) + 1)
            yield from visit(start + child, prefix + edge)

    yield from visit(start, b"")


class Bundle:
    def __init__(self, cache: Cache, image_path: str):
        self.cache = cache
        self.image_path = image_path
        self.base = cache.images[image_path]
        self.commands = list(cache.commands(self.base))
        self.lc = {t: b for t, b in self.commands}
        self.segments = {}
        self.sections = {}
        self.ptr = {}
        self.libs: List[str] = []
        for t, b in self.commands:
            if t in DYLIB_LOAD_CMDS:
                self.libs.append(string(b, 24).decode())
            if t != 25:
                continue
            v, size = unpack(b, 24, "QQ")
            seg_nm = name(b, 8)
            self.segments[seg_nm] = (v, size, b)
            for p in range(72, len(b), 80):
                sn = name(b, p)
                self.sections[sn] = unpack(b, p + 32, "QQ")
            if seg_nm.startswith("__DATA"):
                self.ptr.update(cache.pointers(v, size))
        self.link, pos = cache.locate(self.segments["__LINKEDIT"][0])
        check(pos == unpack(self.segments["__LINKEDIT"][2], 40, "Q")[0],
              f"unexpected linkedit mapping in {image_path}")
        sym, count, strings, _ = unpack(self.lc[2], 8, "4I")
        self.symbols = []
        for i in range(count):
            idx, kind, sec, desc, val = unpack(self.link, sym + i * 16, "IBBHQ")
            self.symbols.append((string(self.link, strings + idx), kind, sec, desc, val))
        off, n = unpack(self.lc[11], 56, "II")
        self.indirect = unpack(self.link, off, str(n) + "I") if n else ()


def import_map(z: Bundle):
    # Track needed undefined symbols -> ordinal (0 if flat/dynamic).
    needed: Dict[bytes, int] = {}
    for sym, kind, _, desc, _ in z.symbols:
        if (kind & 0x0E) == 0 and (kind & 0x01):  # N_UNDF | N_EXT
            needed[sym] = desc >> 8

    result = defaultdict(list)
    seen = set()

    def get_image_deps(path: str):
        base = z.cache.images[path]
        deps = []
        link = None
        bias = 0
        exp_off = exp_sz = 0
        for t, b in z.cache.commands(base):
            if t in DYLIB_LOAD_CMDS:
                deps.append((t, string(b, 24).decode()))
            elif t == 25 and name(b, 8) == "__LINKEDIT":
                link, pos = z.cache.locate(unpack(b, 24, "Q")[0])
                bias = pos - unpack(b, 40, "Q")[0]
            elif t == 0x80000033:
                exp_off, exp_sz = unpack(b, 8, "II")
        return base, deps, link, bias, exp_off, exp_sz

    def resolve_export(path: str, sym_name: bytes, depth=0) -> Optional[int]:
        if depth > 12 or path not in z.cache.images:
            return None
        base, deps, link, bias, exp_off, exp_sz = get_image_deps(path)
        if not exp_sz:
            return None
        for sym, flags, val, re_name in parse_exports_full(link, bias + exp_off, base):
            if sym == sym_name:
                if flags & 0x08:
                    if 1 <= val <= len(deps):
                        return resolve_export(deps[val - 1][1], re_name, depth + 1)
                    return None
                return val
        for t, dp in deps:
            if t == 0x8000001F:
                hit = resolve_export(dp, sym_name, depth + 1)
                if hit is not None:
                    return hit
        return None

    def scan(path: str, ordinal: int):
        if (path, ordinal) in seen or path not in z.cache.images:
            return
        seen.add((path, ordinal))
        base, deps, link, bias, exp_off, exp_sz = get_image_deps(path)
        for t, dp in deps:
            if t == 0x8000001F:
                scan(dp, ordinal)
        if exp_sz:
            for sym, flags, val, re_name in parse_exports_full(link, bias + exp_off, base):
                if needed.get(sym) == ordinal:
                    if flags & 0x08:
                        if 1 <= val <= len(deps):
                            tgt = resolve_export(deps[val - 1][1], re_name)
                            if tgt is not None and sym not in result[tgt]:
                                result[tgt].append(sym)
                    else:
                        if sym not in result[val]:
                            result[val].append(sym)

    for i, path in enumerate(z.libs):
        scan(path, i + 1)

    if "/usr/lib/libc++.1.dylib" in z.libs:
        scan("/usr/lib/libc++abi.dylib", z.libs.index("/usr/lib/libc++.1.dylib") + 1)

    if "/usr/lib/libSystem.B.dylib" in z.libs:
        sys_ord = z.libs.index("/usr/lib/libSystem.B.dylib") + 1
        for sub in ("libsystem_platform", "libsystem_pthread", "libsystem_c", "libsystem_malloc"):
            p = "/usr/lib/system/" + sub + ".dylib"
            if p not in z.cache.images:
                continue
            base, _, link, bias, exp_off, exp_sz = get_image_deps(p)
            if not exp_sz:
                continue
            for sym, flags, val, _ in parse_exports_full(link, bias + exp_off, base):
                if flags & 0x08:
                    continue
                public = None
                if sym.startswith(b"__platform_"):
                    public = sym[10:]
                elif sym == b"____chkstk_darwin":
                    public = sym[1:]
                if public and needed.get(public) == sys_ord:
                    if public not in result[val]:
                        result[val].append(public)
                    if public == b"_memmove" and b"_memcpy" in needed and b"_memcpy" not in result[val]:
                        result[val].insert(0, b"_memcpy")

    # Fallback: resolve any remaining needed symbols across all z.libs (including reexports)
    resolved_syms = {s for names in result.values() for s in names}
    missing = set(needed) - resolved_syms
    if missing:
        for sym in list(missing):
            ord_i = needed[sym]
            if 1 <= ord_i <= len(z.libs):
                tgt = resolve_export(z.libs[ord_i - 1], sym)
                if tgt is not None:
                    result[tgt].append(sym)
                    missing.discard(sym)
    if missing:
        # Also check all libs for objc / platform aliases
        for path in ("/usr/lib/libobjc.A.dylib", "/usr/lib/libSystem.B.dylib"):
            if path in z.cache.images and missing:
                for sym in list(missing):
                    tgt = resolve_export(path, sym)
                    if tgt is not None:
                        result[tgt].append(sym)
                        missing.discard(sym)
    check(not missing, f"unresolved imports in {z.image_path}: {sorted(missing)[:10]}")
    return result


def consumer(w):
    if w & 0xFFC00000 == 0x91000000:
        return (w >> 10) & 4095
    if w & 0x3B000000 == 0x39000000:
        scale = 4 if w & 0x04800000 == 0x04800000 else w >> 30
        return ((w >> 10) & 4095) << scale
    return None


def code(z: Bundle):
    for n in ("__text", "__stubs", "__objc_stubs"):
        if n not in z.sections:
            continue
        v, size = z.sections[n]
        for i, (w,) in enumerate(struct.iter_unpack("<I", z.cache.read(v, size))):
            yield v + 4 * i, w


def uses(buf, pc, limit):
    reg = u32(buf, pc) & 31
    todo = [pc + 4]
    visited = set()
    while todo:
        p = todo.pop()
        while 0 <= p < limit and p not in visited:
            visited.add(p)
            w = u32(buf, p)
            if w & 0xFC000000 == 0x14000000:
                p = branch(p, w)
                continue
            if w & 0xFF000010 == 0x54000000 or w & 0x7E000000 == 0x34000000:
                todo.append(p + signed((w >> 5) & 0x7FFFF, 19) * 4)
            elif w & 0x7E000000 == 0x36000000:
                todo.append(p + signed((w >> 5) & 0x3FFF, 14) * 4)
            elif w & 0xFFE0001F == 0xD4200000:
                break
            elif w & 0xFFFFFC1F in (0xD61F0000, 0xD65F0000):
                break
            elif w & 0xFC000000 == 0x94000000 or w & 0xFFFFFC1F == 0xD63F0000:
                if reg < 19 or reg == 30:
                    break
            elif w & 0x0A000000 == 0x08000000:
                if (w >> 5) & 31 == reg and consumer(w) is not None:
                    yield p
                if not w & 0x04000000 and (w & (1 << 22) or (w & 0x3B800000) == 0x39800000):
                    if w & 31 == reg or (w & 0x3A000000 == 0x28000000 and (w >> 10) & 31 == reg):
                        break
            elif w & 0x0E000000 != 0x0E000000 and w & 0xFF000000 != 0xD5000000:
                if (w >> 5) & 31 == reg and consumer(w) is not None:
                    yield p
                if w & 31 == reg:
                    break
            p += 4


class Recovery:
    def __init__(self, z: Bundle, remap: Dict[str, str], intel_patch: bool = False):
        self.z = z
        self.remap = remap
        self.intel_patch = intel_patch
        self.out = bytearray()
        self.pages: Dict[int, int] = {}
        self.fix: Dict[int, object] = {}
        self.names = import_map(z)
        self.pairs: Dict[Tuple[int, int], int] = {}
        self.branches: Dict[int, int] = {}
        self.selectors: Dict[int, int] = {}
        self.indirect: List[object] = []
        self.patches_applied: List[str] = []
        self.layout()
        self.metadata()
        self.instructions()
        self.rewrite_install_names()
        if intel_patch:
            self.apply_intel_a10_patches()

    def layout(self):
        for seg, (v, size, b) in self.z.segments.items():
            start = len(self.out)
            put(b, 24, start, "Q")
            put(b, 40, start, "Q")
            if seg == "__LINKEDIT":
                break
            pad = v & 4095
            length = align(pad + size)
            self.out.extend(bytes(length))
            self.out[start + pad:start + pad + size] = self.z.cache.read(v, size)
            for p in range(v - pad, v + size, 4096):
                self.pages[p] = start + p - v + pad
            put(b, 32, length, "Q")
            put(b, 48, length, "Q")
            if seg == "__DATA_CONST":
                put(b, 68, 16)
            for p in range(72, len(b), 80):
                addr = self.new(unpack(b, p + 32, "Q")[0])
                put(b, p + 32, addr, "Q")
                if u32(b, p + 48):
                    put(b, p + 48, addr)
                if name(b, p) == "__got":
                    put(b, p + 64, 6)

    def new(self, old):
        return self.pages[old & ~4095] + (old & 4095)

    def slots(self, section):
        if section not in self.z.sections:
            return range(0)
        v, size = self.z.sections[section]
        return range(v, v + size, 8)

    def metadata(self):
        z = self.z
        c = z.cache
        if "__objc_methname" in z.sections and "__objc_selrefs" in z.sections:
            meth, size = z.sections["__objc_methname"]
            strings = c.read(meth, size)
            for p in self.slots("__objc_selrefs"):
                target = z.ptr[p]
                s = c.cstr(target) + b"\0"
                off = strings.find(s)
                if off >= 0:
                    self.fix[self.new(p)] = self.new(meth + off)
                    self.selectors[target] = self.new(p)

        protocols = {}
        if "__objc_protolist" in z.sections:
            for p in self.slots("__objc_protolist"):
                pt = z.ptr[p]
                if pt + 8 in z.ptr:
                    protocols[c.cstr(z.ptr[pt + 8])] = pt

        caches = set()
        for _, _, b in z.segments.values():
            for j in range(72, len(b), 80):
                if name(b, j) == "__objc_data":
                    v, size = unpack(b, j + 32, "QQ")
                    caches.update(range(v + 24, v + size, 40))

        # Check local pointers (supporting high8 rebase tags like 0x80 C++ RTTI and bind addends like +16 vtable)
        import_keys = sorted(self.names)
        for p, target in z.ptr.items():
            q = self.new(p)
            if q in self.fix:
                continue
            if q in caches:
                put(self.out, q, 0, "Q")
                continue
            high8 = (target >> 56) & 0xFF
            lo_target = target & 0x00FFFFFFFFFFFFFF
            if (lo_target & ~4095) in self.pages:
                self.fix[q] = ("rebase", self.new(lo_target), high8)
            elif target in self.names:
                self.fix[q] = ("bind", self.names[target][0], 0)
            else:
                idx = bisect.bisect_right(import_keys, lo_target) - 1
                if high8 == 0 and idx >= 0 and 0 < lo_target - import_keys[idx] < 256:
                    base_sym_va = import_keys[idx]
                    self.fix[q] = ("bind", self.names[base_sym_va][0], lo_target - base_sym_va)
                    continue
                if lo_target in self.selectors:
                    self.fix[q] = self.fix[self.selectors[lo_target]]
                    continue
                if high8 == 0:
                    try:
                        ptrs = dict(c.pointers(lo_target, 16))
                        if lo_target + 8 in ptrs:
                            pname = c.cstr(ptrs[lo_target + 8])
                            if pname in protocols:
                                self.fix[q] = ("rebase", self.new(protocols[pname]), 0)
                                continue
                    except Exception:
                        pass
                if "__objc_methname" in z.sections and high8 == 0:
                    meth, msz = z.sections["__objc_methname"]
                    mbytes = c.read(meth, msz)
                    try:
                        cs = c.cstr(lo_target) + b"\0"
                        moff = mbytes.find(cs)
                        if moff >= 0:
                            self.fix[q] = ("rebase", self.new(meth + moff), 0)
                            continue
                    except Exception:
                        pass
                raise ValueError(f"unmapped pointer {hex(p)} -> {hex(target)} in {z.image_path}")

        if "__objc_imageinfo" in z.sections:
            image = self.new(z.sections["__objc_imageinfo"][0])
            put(self.out, image + 4, u32(self.out, image + 4) & ~9)

        if "__objc_methlist" in z.sections:
            v, size = z.sections["__objc_methlist"]
            p = self.new(v)
            end = p + size
            while p < end:
                flags, count = unpack(self.out, p, "II")
                if flags == 0xC000000F:
                    put(self.out, p, 0x8000000C)
                    for q in range(p + 8, p + 8 + 12 * count, 12):
                        dest = self.selectors[c.selector_base + u32(self.out, q)]
                        put(self.out, q, dest - q, "i")
                    p = align(p + 8 + 12 * count, 8)
                elif (flags & 0x80000000):
                    p = align(p + 8 + 12 * count, 8)
                else:
                    p = align(p + 8 + 24 * count, 8)

    def instructions(self):
        z = self.z
        c = z.cache
        shared = defaultdict(list)
        external = {}
        out = self.out
        text_lo = z.base
        text_hi = z.base + z.segments["__TEXT"][1]
        for old, w in code(z):
            pc = old - z.base
            if w & 0x7C000000 == 0x14000000:
                t = branch(old, w)
                if not text_lo <= t < text_hi:
                    external[pc] = t
            if w & 0x9F000000 != 0x90000000:
                continue
            page = page_target(old, w)
            if page in self.pages:
                put(out, pc, adrp(pc, w, self.new(page)))
                continue
            loads = list(uses(out, pc, len(out)))
            check(loads, f"unpaired ADRP at {hex(pc)} in {z.image_path}")
            for q in loads:
                u = u32(out, q)
                target = page + consumer(u)
                if target in self.selectors:
                    check(u >> 22 == 0x244 and q == pc + 4, f"unexpected selector ADD at {hex(pc)}")
                    self.pairs[pc, q] = self.selectors[target]
                else:
                    check(u >> 22 == 0x3E5, f"expected shared pointer LDR at {hex(q)} ({hex(u)}) in {z.image_path}")
                    shared[target].append((pc, q))

        personality_fields = {}
        if "__unwind_info" in z.sections:
            unwind = self.new(z.sections["__unwind_info"][0])
            personality, count = unpack(out, unwind + 12, "II")
            for idx in range(count):
                field = unwind + personality + 4 * idx
                pslot = z.base + u32(out, field)
                if pslot not in z.ptr and not (pslot & ~4095 in self.pages):
                    shared.setdefault(pslot, [])
                    personality_fields[pslot] = field

        free = [self.new(p) for p in self.slots("__got") if p not in z.ptr]
        check(len(free) >= len(shared),
              f"GOT slot shortfall in {z.image_path}: free={len(free)} shared={len(shared)}")
        seen = defaultdict(int)
        for target, slot in zip(sorted(shared), free):
            value = dict(c.pointers(target, 8))[target]
            names = self.names[value]
            self.fix[slot] = ("bind", names[min(seen[value], len(names) - 1)], 0)
            seen[value] += 1
            if target in personality_fields:
                put(out, personality_fields[target], slot)
            for pc, q in shared[target]:
                self.pairs[pc, q] = slot

        for (pc, q), slot in self.pairs.items():
            put(out, pc, adrp(pc, u32(out, pc), slot))
            put(out, q, 0xF9400000 | ((slot & 4095) << 7) | (u32(out, q) & 1023))

        for (pc, q), slot in self.pairs.items():
            check(page_target(pc, u32(out, pc)) + consumer(u32(out, q)) == slot,
                  f"conflicting page consumers at {hex(pc)}")

        def _sym_of(entry):
            if isinstance(entry, tuple) and entry[0] == "bind":
                return entry[1]
            return entry if isinstance(entry, bytes) else 0

        stubs = {}
        self.indirect = []
        if "__stubs" in z.sections:
            first, size = z.sections["__stubs"]
            for pc in range(first - z.base, first - z.base + size, 12):
                slot = page_target(pc, u32(out, pc)) + consumer(u32(out, pc + 4))
                sym = _sym_of(self.fix[slot])
                self.indirect.append(sym)
                stubs[sym] = pc
        if "__got" in z.sections:
            for p in self.slots("__got"):
                q = self.new(p)
                self.indirect.append(_sym_of(self.fix.get(q, 0)))

        check(len(self.indirect) == len(z.indirect),
              f"indirect table length mismatch in {z.image_path}: {len(self.indirect)} vs {len(z.indirect)}")

        # Collect inline literal-pool / lookup-table ranges in __text loaded via LDR literal or ADRP+ADD
        lit_ranges = []
        if "__text" in z.sections:
            tv, tsz = z.sections["__text"]
            t_lo = tv - z.base
            t_hi = t_lo + tsz
            for p_off in range(t_lo, t_hi, 4):
                iw = u32(out, p_off)
                if (iw & 0x3B000000) == 0x18000000:
                    disp = signed((iw >> 5) & 0x7FFFF, 19) * 4
                    dst_off = p_off + disp
                    if t_lo <= dst_off < t_hi:
                        is_simd = bool(iw & (1 << 26))
                        opc = (iw >> 30) & 3
                        lsz = (16 if opc == 2 else (8 if opc == 1 else 4)) if is_simd else (8 if opc in (1, 2) else 4)
                        lit_ranges.append((dst_off, dst_off + lsz))
                elif (iw & 0x9F000000) == 0x90000000:
                    pg = page_target(p_off, iw)
                    if t_lo <= pg < t_hi or (pg <= t_lo < pg + 4096):
                        reg = iw & 31
                        for q_off in range(p_off + 4, min(p_off + 32, t_hi), 4):
                            qw = u32(out, q_off)
                            if (qw & 0xFFC00000) == 0x91000000 and ((qw >> 5) & 31) == reg:
                                dst_off = pg + ((qw >> 10) & 4095)
                                if t_lo <= dst_off < t_hi:
                                    lit_ranges.append((dst_off, dst_off + 64))
                                break
                            if (qw & 0x3B000000) == 0x39000000 and ((qw >> 5) & 31) == reg:
                                dst_off = pg + consumer(qw)
                                if t_lo <= dst_off < t_hi:
                                    lit_ranges.append((dst_off, dst_off + 64))
                                break
                elif (iw & 0x9F000000) == 0x10000000:
                    imm = signed(((iw >> 29) & 3) | ((iw >> 3) & 0x1FFFFC), 21)
                    dst_off = p_off + imm
                    if t_lo <= dst_off < t_hi:
                        lit_ranges.append((dst_off, dst_off + 64))

        def in_lit_pool(off):
            return any(lo <= off < hi for lo, hi in lit_ranges)

        for pc, target in external.items():
            sym = None
            if target in self.names:
                sym = self.names[target][0]
            else:
                try:
                    w, u, br = unpack(c.read(target, 12), 0, "III")
                except Exception:
                    w = u = br = 0
                if w & 0x9F00001F == 0x90000010 and u >> 22 == 0x244 and br == 0xD61F0200:
                    real_t = page_target(target, w) + consumer(u)
                    if real_t in self.names:
                        sym = self.names[real_t][0]
            if sym is None and in_lit_pool(pc):
                continue
            check(sym is not None and sym in stubs,
                  f"cannot resolve external branch {hex(pc)} -> {hex(target)} (sym={sym}) in {z.image_path}")
            dest = stubs[sym]
            self.branches[pc] = dest
            put(out, pc, (u32(out, pc) & 0xFC000000) | (((dest - pc) // 4) & 0x3FFFFFF))

    def rewrite_install_names(self):
        for t, b in self.z.commands:
            if t == 13 or t in DYLIB_LOAD_CMDS:
                noff = u32(b, 8)
                old = string(b, noff).decode()
                if old in self.remap:
                    new = self.remap[old]
                    check(len(new) == len(old), f"length mismatch {old} -> {new}")
                    b[noff:noff + len(new)] = new.encode("ascii")

    def apply_intel_a10_patches(self):
        z = self.z
        # Resolve exported symbols of this dylib (relative to __TEXT start = 0)
        ex_map: Dict[bytes, int] = {}
        if 0x80000033 in z.lc:
            off, sz = unpack(z.lc[0x80000033], 8, "II")
            if sz:
                for sym, flags, val, _ in parse_exports_full(z.link, off, 0):
                    if not (flags & 0x08):
                        ex_map[sym] = val

        if z.image_path == "/usr/lib/libTelephonyUtilDynamic.dylib":
            fn = ex_map.get(b"_TelephonyUtilParseHardwareModel")
            check(fn is not None, "missing _TelephonyUtilParseHardwareModel")
            # Find unique `str w0, [x19]; bl __error; ldr w8, [x0]; cbz w8, +0x24` inside function
            hits = []
            for p in range(fn, min(fn + 0x400, len(self.out) - 16), 4):
                w0, w1, w2, w3 = unpack(self.out, p, "4I")
                if w0 == 0xB9000260 and (w1 >> 26) == 0x25 and w2 == 0xB9400008 and (w3 & 0xFF00001F) == 0x34000008:
                    hits.append(p)
            check(len(hits) == 1, f"expected 1 ParseHardwareModel strtoul store, found {len(hits)}")
            p = hits[0]
            # add w0, w0, #0x64 (D101->D201, D111->D211); str w0, [x19]; b +0x28
            put(self.out, p, 0x11019000)
            put(self.out, p + 4, 0xB9000260)
            put(self.out, p + 8, 0x1400000A)
            self.patches_applied.append(f"ParseHardwareModel+100@{hex(p)}")

        elif z.image_path == "/usr/lib/libTelephonyCapabilities.dylib":
            for sym, val in (
                (b"__ZN12capabilities7updater17getProgrammerTypeEv", 2),
                (b"__ZN12capabilities5radio6chipIDEv", 0x65),
            ):
                fn = ex_map.get(sym)
                check(fn is not None, f"missing {sym!r}")
                # mov w0, #val; ret
                put(self.out, fn, 0x52800000 | (val << 5))
                put(self.out, fn + 4, 0xD65F03C0)
                self.patches_applied.append(f"{sym.decode()}={hex(val)}@{hex(fn)}")


def chains(r: Recovery, imports):
    segments = r.z.segments
    starts = bytearray(pack("I", len(segments)) + bytes(4 * len(segments)))
    by_page = defaultdict(list)
    for p in sorted(r.fix):
        by_page[p // PAGE].append(p)
    indices = {sym: i for i, (sym, _, _) in enumerate(imports)}
    for i, (seg, (_, _, b)) in enumerate(segments.items()):
        if not seg.startswith("__DATA"):
            continue
        base, size = unpack(b, 24, "QQ")
        pages = [0xFFFF] * (size // PAGE)
        for p in range(base // PAGE, (base + size) // PAGE):
            entries = by_page.get(p)
            if not entries:
                continue
            pages[p - base // PAGE] = entries[0] - p * PAGE
            for j, a in enumerate(entries):
                delta = 0 if j + 1 == len(entries) else entries[j + 1] - a
                check(delta % 4 == 0 and delta // 4 < 4096, f"chain stride at {hex(a)}")
                v = r.fix[a]
                if isinstance(v, tuple) and v[0] == "bind":
                    _, sym, addend = v
                    check(0 <= addend < 256, f"bind addend out of range: {addend}")
                    word = (1 << 63) | ((delta // 4) << 51) | ((addend & 0xFF) << 24) | indices[sym]
                elif isinstance(v, tuple) and v[0] == "rebase":
                    _, off, high8 = v
                    word = ((delta // 4) << 51) | ((high8 & 0xFF) << 36) | (off & 0xFFFFFFFFF)
                elif isinstance(v, bytes):
                    word = (1 << 63) | ((delta // 4) << 51) | indices[v]
                else:
                    word = ((delta // 4) << 51) | (v & 0xFFFFFFFFF)
                put(r.out, a, word, "Q")
        put(starts, 4 + 4 * i, len(starts))
        starts.extend(pack("IHHQIH", 22 + 2 * len(pages), PAGE, 2, base, 0, len(pages)))
        starts.extend(pack("%dH" % len(pages), *pages))
        starts.extend(bytes(-len(starts) % 4))
    records = bytearray()
    names = bytearray(b"\0")
    for sym, ordinal, weak in imports:
        records.extend(pack("I", (ordinal & 0xFF) | ((1 if weak else 0) << 8) | (len(names) << 9)))
        names.extend(sym + b"\0")
    offset = 32 + len(starts)
    data = pack("8I", 0, 32, offset, offset + len(records), len(imports), 1, 0, 0)
    data += starts + records + names
    return data + bytes(-len(data) % 8)


def encode_uleb(val: int) -> bytes:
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


def build_exports_trie(entries: List[Tuple[bytes, bytes]]) -> bytes:
    """Serialize sorted (symbol_bytes, terminal_payload_bytes) into a valid Mach-O exports trie."""
    if not entries:
        return b""

    class Node:
        __slots__ = ("term", "children", "off", "size")
        def __init__(self):
            self.term: Optional[bytes] = None
            self.children: Dict[bytes, "Node"] = {}
            self.off = 0
            self.size = 0

    root = Node()
    for sym, payload in entries:
        cur = root
        rem = sym
        while True:
            matched = False
            for edge, child in list(cur.children.items()):
                # common prefix length
                k = 0
                lim = min(len(edge), len(rem))
                while k < lim and edge[k] == rem[k]:
                    k += 1
                if k == 0:
                    continue
                if k == len(edge):
                    cur = child
                    rem = rem[k:]
                    matched = True
                    break
                # Split edge
                mid = Node()
                mid.children[edge[k:]] = child
                del cur.children[edge]
                cur.children[edge[:k]] = mid
                cur = mid
                rem = rem[k:]
                matched = True
                break
            if not matched:
                if rem:
                    leaf = Node()
                    leaf.term = payload
                    cur.children[rem] = leaf
                else:
                    cur.term = payload
                break

    # Collect nodes in deterministic BFS/DFS order
    nodes: List[Node] = []
    def collect(n: Node):
        nodes.append(n)
        for edge in sorted(n.children):
            collect(n.children[edge])
    collect(root)

    # Fixed-point offset computation (uleb child offsets can grow)
    for _ in range(16):
        changed = False
        pos = 0
        for n in nodes:
            if n.off != pos:
                n.off = pos
                changed = True
            tlen = len(n.term) if n.term is not None else 0
            sz = (len(encode_uleb(tlen)) + tlen) if tlen else 1
            sz += 1  # child count
            for edge in sorted(n.children):
                sz += len(edge) + 1 + len(encode_uleb(n.children[edge].off))
            n.size = sz
            pos += sz
        if not changed:
            break

    blob = bytearray()
    for n in nodes:
        if n.term is not None and len(n.term) > 0:
            blob.extend(encode_uleb(len(n.term)))
            blob.extend(n.term)
        else:
            blob.append(0)
        edges = sorted(n.children)
        blob.append(len(edges))
        for edge in edges:
            blob.extend(edge)
            blob.append(0)
            blob.extend(encode_uleb(n.children[edge].off))
    blob.extend(bytes(-len(blob) % 8))
    return bytes(blob)


def relocate_exports_trie(r: Recovery) -> bytes:
    z = r.z
    if 0x80000033 not in z.lc:
        return b""
    off, sz = unpack(z.lc[0x80000033], 8, "II")
    if not sz:
        return b""
    entries: List[Tuple[bytes, bytes]] = []
    for sym, flags, val, re_name in parse_exports_full(z.link, off, z.base):
        if flags & 0x08:  # re-export
            payload = encode_uleb(flags) + encode_uleb(val) + (b"" if re_name == sym else re_name) + b"\0"
        elif flags & 0x10:  # stub + resolver
            # Re-parse raw resolver offset from trie if present; fall back to relocated stub
            new_val = r.new(val)
            payload = encode_uleb(flags & ~0x10) + encode_uleb(new_val)
        else:
            new_val = r.new(val)
            payload = encode_uleb(flags) + encode_uleb(new_val)
        entries.append((sym, payload))
    return build_exports_trie(entries)


def build(r: Recovery):
    z, out = r.z, r.out
    start = len(out)
    imports = [
        (sym, desc >> 8, bool(desc & 0x0040))
        for sym, kind, _, desc, _ in z.symbols
        if (kind & 0x0E) == 0 and (kind & 0x01)
    ]
    needed_set = set()
    for x in r.fix.values():
        if isinstance(x, tuple) and x[0] == "bind":
            needed_set.add(x[1])
        elif isinstance(x, bytes):
            needed_set.add(x)
    check(needed_set.issubset({s for s, _, _ in imports}),
          f"missing import symbol entry in {z.image_path}")
    blob = chains(r, imports)
    chained = pack("4I", 0x80000034, 16, start, len(blob))
    out.extend(blob)
    if 0x80000033 in z.lc:
        b = z.lc[0x80000033]
        new_trie = relocate_exports_trie(r)
        put(b, 8, len(out) if new_trie else 0)
        put(b, 12, len(new_trie))
        out.extend(new_trie)
    for t in (0x26, 0x29):
        if t not in z.lc:
            continue
        b = z.lc[t]
        off, size = unpack(b, 8, "II")
        put(b, 8, len(out) if size else 0)
        out.extend(z.link[off:off + size])
    strings = bytearray(b" \0")
    indices = {}
    symoff = len(out)
    for sym, kind, sec, desc, value in z.cache.locals_for(z.base):
        if kind == 0x0E and sec and value & ~4095 in r.pages:
            out.extend(pack("IBBHQ", len(strings), kind, sec, desc, r.new(value)))
            strings.extend(sym + b"\0")
    nlocal = (len(out) - symoff) // 16
    for sym, ordinal, weak in imports:
        indices[sym] = nlocal + len(indices)
        desc_v = (ordinal << 8) | (0x0040 if weak else 0)
        out.extend(pack("IBBHQ", len(strings), 1, 0, desc_v, 0))
        strings.extend(sym + b"\0")
    indirect = len(out)
    for item in r.indirect:
        out.extend(pack("I", indices[item] if isinstance(item, bytes) else 0x80000000))
    strings.extend(bytes(-len(strings) % 8))
    z.lc[2][8:] = pack("4I", symoff, nlocal + len(imports), len(out), len(strings))
    z.lc[11][8:] = pack(
        "18I", 0, nlocal, nlocal, 0, nlocal, len(imports),
        0, 0, 0, 0, 0, 0, indirect, len(r.indirect), 0, 0, 0, 0,
    )
    out.extend(strings)
    link = z.segments["__LINKEDIT"][2]
    put(link, 32, align(len(out) - start), "Q")
    put(link, 48, len(out) - start, "Q")
    commands = bytearray()
    inserted_chained = False
    for t, b in z.commands:
        if t == 0x80000033 and not inserted_chained:
            commands.extend(chained)
            inserted_chained = True
        commands.extend(b)
    if not inserted_chained:
        commands.extend(chained)
    first_text = z.sections["__text"][0] - z.base
    check(32 + len(commands) + 16 <= first_text, f"no header space in {z.image_path}")
    put(out, 16, len(z.commands) + 1)
    put(out, 20, len(commands))
    put(out, 24, u32(out, 24) & 0x7FFFFFFF)
    out[32:32 + len(commands)] = commands
    return out


def _adhoc_sign_path(out_p: Path) -> None:
    if shutil.which("codesign"):
        subprocess.check_call(["codesign", "-f", "-s", "-", str(out_p)],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return
    ldid = shutil.which("ldid")
    if not ldid:
        cand = Path(__file__).resolve().parents[3] / "tools" / "host_bin" / "linux-x86_64" / "ldid"
        if cand.is_file() and os.access(cand, os.X_OK):
            ldid = str(cand)
    if ldid:
        subprocess.check_call([ldid, "-S", str(out_p)],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return
    raise RuntimeError(f"Neither codesign nor ldid found to ad-hoc sign {out_p}")


def _extract_camera_with_cache(cache: Cache, files_root: Path, sign: bool = True):
    for src, dst_rel in CAMERA_18_IMAGES:
        b = Bundle(cache, src)
        r = Recovery(b, remap={}, intel_patch=False)
        data = build(r)
        out_p = files_root / dst_rel
        out_p.parent.mkdir(parents=True, exist_ok=True)
        tmp_p = out_p.with_suffix(out_p.suffix + ".tmp")
        try:
            tmp_p.write_bytes(data)
            os.chmod(tmp_p, 0o755)
            os.replace(tmp_p, out_p)
        finally:
            if tmp_p.exists():
                tmp_p.unlink()
        if sign:
            _adhoc_sign_path(out_p)
        print(f"OK CAM {out_p.name:28s} {len(data):8d}B fixups={len(r.fix):5d} br={len(r.branches):4d}", flush=True)


def extract_camera(cache_path: Path, files_root: Path, sign: bool = True):
    cache = Cache(cache_path)
    _extract_camera_with_cache(cache, files_root, sign=sign)


def extract_all(
    cache_path: Path,
    out_dir: Path,
    intel_patch: bool = True,
    sign: bool = True,
    include_camera: bool = False,
    files_root: Optional[Path] = None,
):
    cache = Cache(cache_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    for src, dst in BASEBAND_18_IMAGES:
        b = Bundle(cache, src)
        r = Recovery(b, REMAP_18, intel_patch=intel_patch)
        data = build(r)
        out_p = out_dir / dst
        tmp_p = out_p.with_suffix(out_p.suffix + ".tmp")
        try:
            tmp_p.write_bytes(data)
            os.chmod(tmp_p, 0o755)
            os.replace(tmp_p, out_p)
        finally:
            if tmp_p.exists():
                tmp_p.unlink()
        if sign:
            _adhoc_sign_path(out_p)
        pstr = (" patches=" + ",".join(r.patches_applied)) if r.patches_applied else ""
        print(f"OK {dst:34s} {len(data):8d}B fixups={len(r.fix):5d} br={len(r.branches):4d}{pstr}", flush=True)
    if include_camera:
        cam_root = files_root if files_root is not None else out_dir
        _extract_camera_with_cache(cache, cam_root, sign=sign)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("cache", type=Path)
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("--no-intel-patch", action="store_true")
    ap.add_argument("--no-sign", action="store_true")
    ap.add_argument("--include-camera", action="store_true",
                    help="Also extract runnable iOS 18 camera/ISP binaries (remap={}, no intel patch)")
    ap.add_argument("--camera-only", action="store_true",
                    help="Extract only the 4 runnable iOS 18 camera/ISP binaries")
    ap.add_argument("--files-root", type=Path, default=None,
                    help="Root directory for camera/ISP output paths (defaults to out_dir)")
    args = ap.parse_args()
    sign = not args.no_sign
    if args.camera_only:
        extract_camera(args.cache, args.files_root or args.out_dir, sign=sign)
    else:
        extract_all(
            args.cache,
            args.out_dir,
            intel_patch=not args.no_intel_patch,
            sign=sign,
            include_camera=args.include_camera,
            files_root=args.files_root,
        )


if __name__ == "__main__":
    main()

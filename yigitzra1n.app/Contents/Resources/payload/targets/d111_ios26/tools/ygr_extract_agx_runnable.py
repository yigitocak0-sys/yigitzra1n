#!/usr/bin/env python3
"""Recover the arm64 AGXMetalA10 dylib from the 23L781 multi-file cache.

Usage: python3 ygr_extract_agx_runnable.py CACHE OUTPUT
Keep the subcaches and .symbols next to CACHE. OUTPUT is unsigned. The
original MH_DYLIB type and install name are retained for bundle loading.
"""
import argparse
import bisect
import mmap
import struct
from collections import defaultdict
from pathlib import Path

IMAGE = '/System/Library/Extensions/AGXMetalA10.bundle/AGXMetalA10'
PAGE = 0x4000


def unpack(buf, off, fmt='I'):
    return struct.unpack_from('<' + fmt, buf, off)


def u32(buf, off):
    return unpack(buf, off)[0]


def string(buf, off=0):
    end = buf.find(b'\0', off)
    if end < 0:
        raise ValueError('unterminated string at %#x' % off)
    return buf[off:end]


def mapped(path):
    with open(path, 'rb') as f:
        return mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)


class Cache:
    def __init__(self, path):
        main = mapped(path)
        if main[:16] != b'dyld_v1   arm64\0':
            raise ValueError('expected arm64 dyld cache')
        if main[88:104].hex() != 'b9cc55d791963fef86188dcd8b597633':
            raise ValueError('this reconstruction is specific to AppleTV6,2 23L781')
        self.base = unpack(main, 224, 'Q')[0]
        files = [main]
        off, count = unpack(main, 392, 'II')
        for i in range(count):
            p = off + i * 56
            m = mapped(str(path) + string(main, p + 24).decode())
            if m[88:104] != main[p:p+16]:
                raise ValueError('subcache UUID mismatch')
            files.append(m)
        self.maps = {}
        for m in files:
            off, count = unpack(m, 312, 'II')
            for i in range(count):
                a, size, pos, slide, length = unpack(m, off + i*56, '5Q')
                self.maps[a] = (a+size, m, pos, slide, length)
        self.keys = sorted(self.maps)
        opt = self.base + unpack(main, 464, 'Q')[0]
        self.selector_base = self.base + unpack(self.read(opt, 72), 48, 'Q')[0]
        off, count = unpack(main, 448, 'II')
        self.images = {}
        for i in range(count):
            a, name = unpack(main, off + i*32, 'Q16xI')
            self.images[string(main, name).decode()] = a
        self.symbols = mapped(str(path) + '.symbols')
        if self.symbols[88:104] != main[400:416]:
            raise ValueError('symbols UUID mismatch')

    def locals_for(self, base):
        m = self.symbols
        h, = unpack(m, 72, 'Q')
        syms, _, strings, _, entries, count = unpack(m, h, '6I')
        for i in range(count):
            offset, first, n = unpack(m, h+entries+16*i, 'QII')
            if self.base+offset == base:
                for j in range(first, first+n):
                    idx, kind, sec, desc, value = unpack(m, h+syms+j*16, 'IBBHQ')
                    yield string(m, h+strings+idx), kind, sec, desc, value
                return

    def cstr(self, a):
        m, p = self.locate(a)
        return string(m, p)

    def locate(self, a):
        k = self.keys[bisect.bisect_right(self.keys, a)-1]
        end, m, pos, _, _ = self.maps[k]
        if not k <= a < end:
            raise ValueError(hex(a))
        return m, pos + a-k

    def read(self, a, size):
        m, p = self.locate(a)
        return m[p:p+size]

    def commands(self, a):
        m, p = self.locate(a)
        n = u32(m, p+16)
        p += 32
        for _ in range(n):
            cmd, size = unpack(m, p, 'II')
            yield cmd, bytearray(m[p:p+size])
            p += size

    def pointers(self, start, size):
        k = self.keys[bisect.bisect_right(self.keys, start)-1]
        end, m, pos, slide, _ = self.maps[k]
        version, page, starts, count, extras, _, mask, add = unpack(m, slide, '6IQQ')
        if version != 2 or start+size > end:
            raise ValueError(hex(start))
        shift = (mask & -mask).bit_length()-3
        for i in range((start-k)//page, (start+size-k+page-1)//page):
            first = unpack(m, slide+starts+2*i, 'H')[0]
            if first == 0xffff or (first & 0x4000):
                continue
            if first & 0x8000:
                raise ValueError('multi-start slide page')
            offset = page*i + first*4
            while True:
                raw, = unpack(m, pos+offset, 'Q')
                value = raw & ~mask
                if start <= k+offset < start+size and value:
                    yield k+offset, value+add
                delta = (raw & mask) >> shift
                if not delta:
                    break
                offset += delta


def name(b, p):
    return bytes(b[p:p+16]).split(b'\0')[0].decode()


class Bundle:
    def __init__(self, cache):
        self.cache = cache
        self.base = cache.images[IMAGE]
        self.commands = list(cache.commands(self.base))
        self.lc = dict(self.commands)
        self.segments = {}
        self.sections = {}
        self.ptr = {}
        self.libs = []
        for t, b in self.commands:
            if t == 12:
                self.libs.append(string(b, 24).decode())
            if t != 25:
                continue
            v, size = unpack(b, 24, 'QQ')
            self.segments[name(b, 8)] = (v, size, b)
            for p in range(72, len(b), 80):
                self.sections[name(b, p)] = unpack(b, p+32, 'QQ')
            if name(b, 8).startswith('__DATA'):
                self.ptr.update(cache.pointers(v, size))
        self.link, pos = cache.locate(self.segments['__LINKEDIT'][0])
        check(pos == unpack(self.segments['__LINKEDIT'][2], 40, 'Q')[0],
              'unexpected AGX linkedit mapping')
        sym, count, strings, _ = unpack(self.lc[2], 8, '4I')
        self.symbols = []
        for i in range(count):
            idx, kind, sec, desc, val = unpack(self.link, sym+i*16, 'IBBHQ')
            self.symbols.append((string(self.link, strings+idx), kind, sec, desc, val))
        off, n = unpack(self.lc[11], 56, 'II')
        # Cache optimization zeroed the import indices but kept local markers.
        self.indirect = unpack(self.link, off, str(n)+'I')


def signed(x, bits):
    return (x ^ (1 << (bits-1))) - (1 << (bits-1))


def page_target(pc, w):
    return (pc & ~4095) + (signed(((w >> 29) & 3) | ((w >> 3) & 0x1ffffc), 21) << 12)


def branch(pc, w):
    return pc + signed(w & 0x3ffffff, 26)*4


def exports(data, start, base):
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
            value, q = leb(q)
            if not flags & 8:
                yield prefix, base+value
            p += size
        count = data[p]
        p += 1
        for _ in range(count):
            edge = string(data, p)
            child, p = leb(p+len(edge)+1)
            yield from visit(start+child, prefix+edge)
    yield from visit(start, b'')


def import_map(z):
    needed = {s[0]: s[3] >> 8 for s in z.symbols if s[1] == 1}
    result = defaultdict(list)
    seen = set()

    def scan(path, ordinal):
        if (path, ordinal) in seen:
            return
        seen.add((path, ordinal))
        base = z.cache.images[path]
        for t, b in z.cache.commands(base):
            if t == 25 and name(b, 8) == '__LINKEDIT':
                link, pos = z.cache.locate(unpack(b, 24, 'Q')[0])
                bias = pos - unpack(b, 40, 'Q')[0]
            if t == 0x8000001f:
                scan(string(b, 24).decode(), ordinal)
            if t == 0x80000033 and u32(b, 12):
                for sym, target in exports(link, bias + u32(b, 8), base):
                    if needed.get(sym) == ordinal:
                        result[target].append(sym)
    for i, path in enumerate(z.libs):
        scan(path, i+1)
    # libc++ re-exports individual ABI symbols. libSystem resolves several
    # libc calls to their platform implementations under different names.
    scan('/usr/lib/libc++abi.dylib', z.libs.index('/usr/lib/libc++.1.dylib')+1)
    for path in ('libsystem_platform', 'libsystem_pthread'):
        base = z.cache.images['/usr/lib/system/' + path + '.dylib']
        for t, b in z.cache.commands(base):
            if t == 25 and name(b, 8) == '__LINKEDIT':
                link, pos = z.cache.locate(unpack(b, 24, 'Q')[0])
                bias = pos - unpack(b, 40, 'Q')[0]
            if t == 0x80000033:
                for sym, target in exports(link, bias+u32(b, 8), base):
                    if sym.startswith(b'__platform_'):
                        public = sym[10:]
                    elif sym == b'____chkstk_darwin':
                        public = sym[1:]
                    else:
                        continue
                    if public in needed:
                        result[target].append(public)
                        if public == b'_memmove':
                            result[target].insert(0, b'_memcpy')
    check(set(needed) == {s for names in result.values() for s in names},
          'incomplete dependency resolution')
    return result


def consumer(w):
    if w & 0xffc00000 == 0x91000000:
        return (w >> 10) & 4095
    if w & 0x3b000000 == 0x39000000:
        scale = 4 if w & 0x04800000 == 0x04800000 else w >> 30
        return ((w >> 10) & 4095) << scale


def code(z):
    for n in ('__text', '__stubs', '__objc_stubs'):
        v, size = z.sections[n]
        for i, (w,) in enumerate(struct.iter_unpack('<I', z.cache.read(v, size))):
            yield v+4*i, w


def check(condition, message):
    if not condition:
        raise ValueError(message)


def align(n, page=PAGE):
    return (n+page-1) & -page


def put(buf, off, value, fmt='I'):
    struct.pack_into('<'+fmt, buf, off, value)


def pack(fmt, *args):
    return struct.pack('<'+fmt, *args)


def adrp(pc, word, dest):
    delta = ((dest >> 12) - (pc >> 12)) & 0x1fffff
    return (word & 0x9f00001f) | ((delta & 3) << 29) | ((delta >> 2) << 5)



def uses(buf, pc, limit):
    """Follow a page register through direct control flow until it is killed."""
    reg = u32(buf, pc) & 31
    todo = [pc+4]
    visited = set()
    while todo:
        p = todo.pop()
        while 0 <= p < limit and p not in visited:
            visited.add(p)
            w = u32(buf, p)
            if w & 0xfc000000 == 0x14000000:
                p = branch(p, w)
                continue
            if w & 0xff000010 == 0x54000000 or w & 0x7e000000 == 0x34000000:
                todo.append(p+signed((w >> 5) & 0x7ffff, 19)*4)
            elif w & 0x7e000000 == 0x36000000:
                todo.append(p+signed((w >> 5) & 0x3fff, 14)*4)
            elif w & 0xffe0001f == 0xd4200000:
                break
            elif p == 0x57d34 and w == 0xd61f0140:
                # All arms of this jump table converge without writing x27/x28.
                p = 0x57d8c
                continue
            elif w & 0xfffffc1f in (0xd61f0000, 0xd65f0000):
                break
            elif w & 0xfc000000 == 0x94000000 or w & 0xfffffc1f == 0xd63f0000:
                if reg < 19 or reg == 30:
                    break
            elif w & 0x0a000000 == 0x08000000:  # load/store
                if (w >> 5) & 31 == reg and consumer(w) is not None:
                    yield p
                if not w & 0x04000000 and (w & (1 << 22) or (w & 0x3b800000) == 0x39800000):
                    if w & 31 == reg or (w & 0x3a000000 == 0x28000000 and
                                         (w >> 10) & 31 == reg):
                        break
            elif w & 0x0e000000 != 0x0e000000 and w & 0xff000000 != 0xd5000000:
                if (w >> 5) & 31 == reg and consumer(w) is not None:
                    yield p
                if w & 31 == reg:
                    break
            p += 4


def dispatch_bridge(pc, groups):
    """Encode the arm64 MTLSize adapter. Both 24-byte arguments are indirect.

    A10 has only uniform threadgroups. Round each grid dimension up without
    overflowing a 64-bit add. As with any padded dispatch, the kernel must
    check bounds for the trailing threads. Do not modify caller-owned sizes.
    """
    words = [0xd100c3ff, 0xa9027bfd, 0x910083fd]  # 48-byte frame, FP/LR at +32
    exits = []
    for axis in range(3):
        words.append(0xf9400000 | axis << 10 | 2 << 5 | 8)  # grid[axis]
        words.append(0xf9400000 | axis << 10 | 3 << 5 | 9)  # group[axis]
        exits.append(len(words))
        words.append(0)  # CBZ x9, restore
        words.extend([
            0x9ac00800 | 9 << 16 | 8 << 5 | 10,            # udiv x10,x8,x9
            0x9b008000 | 9 << 16 | 8 << 10 | 10 << 5 | 11, # msub x11,x10,x9,x8
            0xf100001f | 11 << 5,                           # cmp x11,0
            0x9a800400 | 10 << 16 | 10 << 5 | 10,           # cinc x10,x10,ne
            0xf9000000 | axis << 10 | 31 << 5 | 10,         # result[axis]
        ])
    words.append(0x910003e2)  # x2 = sp, x0, x1 and x3 still live
    delta = groups - (pc + 4*len(words))
    check(delta % 4 == 0 and -(1 << 27) <= delta < (1 << 27), 'dispatch BL range')
    words.append(0x94000000 | ((delta // 4) & 0x3ffffff))
    for i in exits:
        words[i] = 0xb4000000 | (len(words)-i) << 5 | 9
    words.extend([0xa9427bfd, 0x9100c3ff, 0xd65f03c0])
    return pack('%dI' % len(words), *words)


class Recovery:
    def __init__(self, z):
        self.z = z
        self.out = bytearray()
        self.pages = {}
        self.fix = {}
        self.names = import_map(z)
        self.pairs = {}
        self.branches = {}
        self.layout()
        self.metadata()
        self.instructions()
        self.ios_feature_profile()
        self.ios_compute_dispatch()

    def ios_compute_dispatch(self):
        # Resolve both IMPs from the same pinned cache's local symbol table.
        def imp(method):
            symbol = b'-[AGXA10FamilyComputeContext ' + method + b':threadsPerThreadgroup:]'
            sites = [self.new(a) for n, _, _, _, a in self.z.cache.locals_for(self.z.base)
                     if n == symbol]
            check(len(sites) == 1, 'missing or ambiguous %r' % symbol)
            return sites[0]

        threads, groups = imp(b'dispatchThreads'), imp(b'dispatchThreadgroups')
        first, size = self.z.sections['__text']
        first -= self.z.base
        check(all(first <= a <= first+size-48 and a % 4 == 0 for a in (threads, groups)),
              'compute IMP outside text')
        # Only replace the tvOS error stub. Leave real implementations untouched.
        check(unpack(self.out, threads, 'II') == (0xa9bf7bfd, 0x910003fd) and
              u32(self.out, threads+36) >> 26 == 0x25 and
              u32(self.out, threads+44) >> 26 == 5 and
              u32(self.out, groups) == 0xd10183ff, 'unexpected compute dispatch implementation')
        length = len(dispatch_bridge(threads, groups))
        start = (first - length) & -16
        header_end = 32 + sum(len(cmd) for _, cmd in self.z.commands) + 32
        check(header_end <= start and not any(self.out[start:first]), 'no free AGX header padding')
        bridge = dispatch_bridge(start, groups)
        self.out[start:start+length] = bridge
        check(0 < threads-start <= (1 << 27), 'dispatch B range')
        put(self.out, threads, 0x14000000 | (((start-threads)//4) & 0x3ffffff))
        self.dispatch = threads, start, groups, length

    def ios_feature_profile(self):
        # 23L781 Metal groups tvOS 30001 with iOS 4 in initLimits.
        # 23H250 Metal only computes A10 limits for the iOS value.
        # Resolve the instance method via the reconstructed class and
        # indirect relative selectors, before encoding chained pointers.
        data, fix = self.out, self.fix
        matches = []
        for slot in self.slots('__objc_classlist'):
            cls = fix[self.new(slot)]
            ro = fix[cls+32]
            if string(data, fix[ro+24]) != b'AGXA10FamilyDevice':
                continue
            check(fix[cls+8] == b'_OBJC_CLASS_$_IOGPUMetalDevice',
                  'unexpected AGXA10FamilyDevice superclass')
            methods = fix[ro+32]
            flags, count = unpack(data, methods, 'II')
            check(flags == 0x8000000c, 'expected indirect relative methods')
            for q in range(methods+8, methods+8+12*count, 12):
                sel, types, imp = unpack(data, q, 'iii')
                if string(data, fix[q+sel]) == b'featureProfile':
                    check(string(data, q+4+types) == b'Q16@0:8', 'unexpected profile ABI')
                    matches.append(q+8+imp)
        check(len(matches) == 1, 'expected one A10 featureProfile getter')
        pc = matches[0]
        symbols = [self.new(a) for n, _, _, _, a in self.z.cache.locals_for(self.z.base)
                   if n == b'-[AGXA10FamilyDevice featureProfile]']
        check(symbols == matches, 'profile IMP disagrees with cache symbol')
        mov_w0 = 0x52800000  # MOVZ W0, #imm16
        check(unpack(data, pc, 'II') == (mov_w0 | (30001 << 5), 0xd65f03c0),
              'unexpected tvOS featureProfile getter')
        put(data, pc, mov_w0 | (4 << 5))

    def layout(self):
        # Keep the low 12 bits even on 16K systems. An ADRP can feed
        # multiple accesses, including loads separated by control flow.
        for seg, (v, size, b) in self.z.segments.items():
            start = len(self.out)
            put(b, 24, start, 'Q')
            put(b, 40, start, 'Q')
            if seg == '__LINKEDIT':
                break
            pad = v & 4095
            length = align(pad+size)
            self.out.extend(bytes(length))
            self.out[start+pad:start+pad+size] = self.z.cache.read(v, size)
            for p in range(v-pad, v+size, 4096):
                self.pages[p] = start+p-v+pad
            put(b, 32, length, 'Q')
            put(b, 48, length, 'Q')
            if seg == '__DATA_CONST':
                put(b, 68, 16)
            for p in range(72, len(b), 80):
                addr = self.new(unpack(b, p+32, 'Q')[0])
                put(b, p+32, addr, 'Q')
                if u32(b, p+48):
                    put(b, p+48, addr)
                if name(b, p) == '__got':
                    put(b, p+64, 6)  # S_NON_LAZY_SYMBOL_POINTERS

    def new(self, old):
        return self.pages[old & ~4095] + (old & 4095)

    def slots(self, section):
        v, size = self.z.sections[section]
        return range(v, v+size, 8)

    def metadata(self):
        z = self.z
        c = z.cache
        meth, size = z.sections['__objc_methname']
        strings = c.read(meth, size)
        self.selectors = {}
        for p in self.slots('__objc_selrefs'):
            target = z.ptr[p]
            off = strings.index(c.cstr(target)+b'\0')
            self.fix[self.new(p)] = self.new(meth+off)
            self.selectors[target] = self.new(p)

        protocols = {c.cstr(z.ptr[z.ptr[p]+8]): z.ptr[p]
                     for p in self.slots('__objc_protolist')}
        # Cross-check the local protocol inventory. Dependency-local symbols
        # describe protocols, but cannot themselves be used as dyld imports.
        prefix = b'__OBJC_PROTOCOL_$_'
        dependency_protocols = {
            sym[len(prefix):] for path in z.libs
            for sym, _, _, _, _ in c.locals_for(c.images[path])
            if sym.startswith(prefix)
        }
        own_protocols = {
            sym[len(prefix):] for sym, _, _, _, _ in c.locals_for(z.base)
            if sym.startswith(prefix)
        }
        # Precomputed class caches occupy the fourth word of class_t.
        caches = set()
        for _, _, b in z.segments.values():
            for j in range(72, len(b), 80):
                if name(b, j) == '__objc_data':
                    v, size = unpack(b, j+32, 'QQ')
                    caches.update(range(v+24, v+size, 40))
        for p, target in z.ptr.items():
            q = self.new(p)
            if q in self.fix:
                continue
            if q in caches:
                put(self.out, q, 0, 'Q')
            elif target & ~4095 in self.pages:
                self.fix[q] = self.new(target)
            elif target in self.names:
                sym, = self.names[target]
                self.fix[q] = sym
            else:
                # The cache uniqued protocol references. Match the original
                # local definitions by their protocol_t::mangledName.
                ptr = dict(c.pointers(target, 16))[target+8]
                protocol = c.cstr(ptr)
                check(protocol in dependency_protocols or protocol in own_protocols,
                      'unknown protocol %r' % protocol)
                self.fix[q] = self.new(protocols[protocol])
        image = self.new(z.sections['__objc_imageinfo'][0])
        put(self.out, image+4, u32(self.out, image+4) & ~9)
        v, size = z.sections['__objc_methlist']
        p = self.new(v)
        end = p+size
        while p < end:
            flags, count = unpack(self.out, p, 'II')
            check(flags == 0xc000000f, 'unexpected method list')
            put(self.out, p, 0x8000000c)
            for q in range(p+8, p+8+12*count, 12):
                dest = self.selectors[c.selector_base+u32(self.out, q)]
                put(self.out, q, dest-q, 'i')
            p = align(p+8+12*count, 8)

    def instructions(self):
        z = self.z
        c = z.cache
        shared = defaultdict(list)
        external = {}
        out = self.out
        for old, w in code(z):
            pc = old-z.base
            if w & 0x7c000000 == 0x14000000:
                t = branch(old, w)
                if not z.base <= t < z.base+z.segments['__TEXT'][1]:
                    external[pc] = t
            if w & 0x9f000000 != 0x90000000:
                continue
            page = page_target(old, w)
            if page in self.pages:
                put(out, pc, adrp(pc, w, self.new(page)))
                continue
            loads = list(uses(out, pc, len(out)))
            check(loads, 'unpaired ADRP at %#x' % pc)
            for q in loads:
                u = u32(out, q)
                target = page+consumer(u)
                if target in self.selectors:
                    check(u >> 22 == 0x244 and q == pc+4, 'unexpected selector ADD')
                    self.pairs[pc, q] = self.selectors[target]
                else:
                    check(u >> 22 == 0x3e5, 'expected shared pointer LDR')
                    shared[target].append((pc, q))

        unwind = self.new(z.sections['__unwind_info'][0])
        personality, count = unpack(out, unwind+12, 'II')
        check(count == 1, 'unexpected compact unwind format')
        field = unwind+personality
        personality_slot = z.base+u32(out, field)
        shared.setdefault(personality_slot, [])
        free = [self.new(p) for p in self.slots('__got') if p not in z.ptr]
        check(len(free) == len(shared), 'GOT slot count mismatch')
        seen = defaultdict(int)
        for target, slot in zip(sorted(shared), free):
            value = dict(c.pointers(target, 8))[target]
            # The two sorted cache slots for memcpy and memmove point
            # to the same implementation. Stubs retain lexical order.
            names = self.names[value]
            self.fix[slot] = names[seen[value]]
            seen[value] += 1
            if target == personality_slot:
                put(out, field, slot)
            for pc, q in shared[target]:
                self.pairs[pc, q] = slot
        for (pc, q), slot in self.pairs.items():
            put(out, pc, adrp(pc, u32(out, pc), slot))
            put(out, q, 0xf9400000 | ((slot & 4095) << 7) | (u32(out, q) & 1023))

        for (pc, q), slot in self.pairs.items():
            check(page_target(pc, u32(out, pc))+consumer(u32(out, q)) == slot,
                  'conflicting page consumers')
        first, size = z.sections['__stubs']
        stubs = {}
        self.indirect = []
        for pc in range(first-z.base, first-z.base+size, 12):
            slot = page_target(pc, u32(out, pc))+consumer(u32(out, pc+4))
            sym = self.fix[slot]
            self.indirect.append(sym)
            stubs[sym] = pc
        check(self.indirect == sorted(stubs), 'stub binding order mismatch')
        self.indirect.extend(self.fix[self.new(p)] for p in self.slots('__got'))
        check(len(self.indirect) == len(z.indirect) and all(
            (index == 0x80000000) == isinstance(item, int)
            for index, item in zip(z.indirect, self.indirect)),
            'local indirect symbol markers changed')
        for pc, island in external.items():
            w, u, br = unpack(c.read(island, 12), 0, 'III')
            check(w & 0x9f00001f == 0x90000010 and u >> 22 == 0x244
                  and br == 0xd61f0200, 'unknown branch island')
            target = page_target(island, w)+consumer(u)
            sym, = self.names[target]
            dest = stubs[sym]
            self.branches[pc] = dest
            put(out, pc, (u32(out, pc) & 0xfc000000) | (((dest-pc)//4) & 0x3ffffff))


def chains(r, imports):
    """Build DYLD_CHAINED_PTR_64_OFFSET pages and DYLD_CHAINED_IMPORT records."""
    segments = r.z.segments
    starts = bytearray(pack('I', len(segments)) + bytes(4*len(segments)))
    by_page = defaultdict(list)
    for p in sorted(r.fix):
        by_page[p//PAGE].append(p)
    indices = {sym: i for i, (sym, _) in enumerate(imports)}
    for i, (seg, (_, _, b)) in enumerate(segments.items()):
        if not seg.startswith('__DATA'):
            continue
        start, size = unpack(b, 24, 'QQ')
        count = size//PAGE
        starts.extend(bytes(-len(starts) % 8))
        put(starts, 4+i*4, len(starts))
        starts.extend(pack('IHHQIH', 22+2*count, PAGE, 6, start, 0, count))
        for page in range(start//PAGE, (start+size)//PAGE):
            slots = by_page[page]
            starts.extend(pack('H', slots[0] % PAGE if slots else 0xffff))
            for j, p in enumerate(slots):
                target = r.fix[p]
                value = target if isinstance(target, int) else (1 << 63) | indices[target]
                if j+1 < len(slots):
                    value |= ((slots[j+1]-p)//4) << 51
                put(r.out, p, value, 'Q')
    starts.extend(bytes(-len(starts) % 4))
    records = bytearray()
    names = bytearray()
    for sym, ordinal in imports:
        records.extend(pack('I', ordinal | (len(names) << 9)))
        names.extend(sym+b'\0')
    offset = 32+len(starts)
    data = pack('8I', 0, 32, offset, offset+len(records), len(imports), 1, 0, 0)
    data += starts+records+names
    return data+bytes(-len(data) % 8)


def build(r):
    z, out = r.z, r.out
    start = len(out)
    imports = [(sym, desc >> 8) for sym, kind, _, desc, _ in z.symbols if kind == 1]
    check({s for s, _ in imports} == {x for x in r.fix.values() if isinstance(x, bytes)},
          'some imports were lost')
    blob = chains(r, imports)
    chained = pack('4I', 0x80000034, 16, start, len(blob))
    out.extend(blob)
    for t in (0x80000033, 0x26, 0x29):
        b = z.lc[t]
        off, size = unpack(b, 8, 'II')
        put(b, 8, len(out) if size else 0)
        out.extend(z.link[off:off+size])
    strings = bytearray(b' \0')
    indices = {}
    symoff = len(out)
    # Retain section-defined locals, using the unredacted .symbols sidecar.
    for sym, kind, sec, desc, value in z.cache.locals_for(z.base):
        if kind == 0xe and sec and value & ~4095 in r.pages:
            out.extend(pack('IBBHQ', len(strings), kind, sec, desc, r.new(value)))
            strings.extend(sym+b'\0')
    nlocal = (len(out)-symoff)//16
    for sym, ordinal in imports:
        indices[sym] = nlocal+len(indices)
        out.extend(pack('IBBHQ', len(strings), 1, 0, ordinal << 8, 0))
        strings.extend(sym+b'\0')
    indirect = len(out)
    for item in r.indirect:
        out.extend(pack('I', indices[item] if isinstance(item, bytes) else 0x80000000))
    strings.extend(bytes(-len(strings) % 8))
    z.lc[2][8:] = pack('4I', symoff, nlocal+len(imports), len(out), len(strings))
    z.lc[11][8:] = pack('18I', 0, nlocal, nlocal, 0, nlocal, len(imports),
                        0, 0, 0, 0, 0, 0, indirect, len(r.indirect), 0, 0, 0, 0)
    out.extend(strings)
    link = z.segments['__LINKEDIT'][2]
    put(link, 32, align(len(out)-start), 'Q')
    put(link, 48, len(out)-start, 'Q')
    z.lc[0x32][8:20] = pack('III', 2, 0x1a0600, 0x1a0600)
    commands = bytearray()
    for t, b in z.commands:
        if t == 0x80000033:
            commands.extend(chained)
        commands.extend(b)
    check(32+len(commands)+16 <= z.sections['__text'][0]-z.base, 'no header space')
    put(out, 16, len(z.commands)+1)
    put(out, 20, len(commands))
    put(out, 24, u32(out, 24) & 0x7fffffff)
    out[32:32+len(commands)] = commands
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('cache', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    recovery = Recovery(Bundle(Cache(args.cache)))
    data = build(recovery)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(data)
    print(f'{args.output}: {len(data)} bytes, {len(recovery.fix)} fixups')


if __name__ == '__main__':
    main()

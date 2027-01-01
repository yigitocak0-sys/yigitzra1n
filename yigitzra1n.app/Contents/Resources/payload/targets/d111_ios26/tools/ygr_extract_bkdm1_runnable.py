#!/usr/bin/env python3
"""Extract unsigned arm64 libBKDM1 from the SE2 23G90 cache.

Usage: python3 ygr_extract_bkdm1_runnable.py CACHE OUTPUT
Adapted from ygr_extract_agx_runnable.py. Supply the main cache path.
"""
import argparse
import bisect
import mmap
import struct
from collections import defaultdict
from pathlib import Path

IMAGE = '/usr/lib/libBKDM1.dylib'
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
        if main[:16] != b'dyld_v1  arm64e\0':
            raise ValueError('expected arm64e dyld cache')
        if main[88:104].hex() != 'c6d3ff8031313723bea2875b378569d4':
            raise ValueError('this reconstruction is specific to SE2 23G90')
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
        self.symbols = None
        if not Path(str(path) + '.symbols').exists():
            return
        self.symbols = mapped(str(path) + '.symbols')
        if self.symbols[88:104] != main[400:416]:
            raise ValueError('symbols UUID mismatch')

    def locals_for(self, base):
        m = self.symbols
        if m is None:
            return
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
        version, page, count, add = unpack(m, slide, 'III4xQ')
        check(version == 5 and page == PAGE and start+size <= end, hex(start))
        for i in range((start-k)//page, (start+size-k+page-1)//page):
            check(i < count, 'missing slide page')
            offset, = unpack(m, slide+24+2*i, 'H')
            if offset == 0xffff:
                continue
            while True:
                check(offset+8 <= page, 'slide chain outside page')
                p = i*page+offset
                raw, = unpack(m, pos+p, 'Q')
                if start <= k+p < start+size:
                    # v5 shares runtimeOffset and next across both variants.
                    # Only unauthenticated words carry a high byte.
                    high = 0 if raw >> 63 else (raw >> 34) & 255
                    yield k+p, (add+(raw & 0x3ffffffff)) | (high << 56)
                delta = (raw >> 52) & 0x7ff
                if not delta:
                    break
                offset += delta*8


def name(b, p):
    return bytes(b[p:p+16]).split(b'\0')[0].decode()


class Bundle:
    def __init__(self, cache):
        self.cache = cache
        self.base = cache.images[IMAGE]
        header = unpack(cache.read(self.base, 16), 0, '4I')
        check(header == (0xfeedfacf, 0x100000c, 0x80000002, 6), 'unexpected Mach-O header')
        self.commands = list(cache.commands(self.base))
        self.lc = dict(self.commands)
        check(string(self.lc[13], 24).decode() == IMAGE, 'unexpected install name')
        self.segments = {}
        self.sections = {}
        self.section_order = []
        self.ptr = {}
        self.libs = []
        for t, b in self.commands:
            if t in (12, 0x80000018):
                self.libs.append(string(b, 24).decode())
            if t != 25:
                continue
            v, size = unpack(b, 24, 'QQ')
            self.segments[name(b, 8)] = (v, size, b)
            for p in range(72, len(b), 80):
                label = name(b, p)
                bounds = unpack(b, p+32, 'QQ')
                self.section_order.append(bounds)
                # Use the first occurrence for duplicate names (__TEXT,__const).
                self.sections.setdefault(label, bounds)
            if name(b, 8) not in ('__TEXT', '__LINKEDIT'):
                self.ptr.update(cache.pointers(v, size))
        self.link, pos = cache.locate(self.segments['__LINKEDIT'][0])
        check(pos == unpack(self.segments['__LINKEDIT'][2], 40, 'Q')[0],
              'unexpected BKDM1 linkedit mapping')
        sym, count, strings, _ = unpack(self.lc[2], 8, '4I')
        self.symbols = []
        for i in range(count):
            idx, kind, sec, desc, val = unpack(self.link, sym+i*16, 'IBBHQ')
            self.symbols.append((string(self.link, strings+idx), kind, sec, desc, val))


def signed(x, bits):
    return (x ^ (1 << (bits-1))) - (1 << (bits-1))


def page_target(pc, w):
    return (pc & ~4095) + (signed(((w >> 29) & 3) | ((w >> 3) & 0x1ffffc), 21) << 12)


def branch(pc, w):
    return pc + signed(w & 0x3ffffff, 26)*4


def exports(data, start, base, relocate=None):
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
            field = q
            value, q = leb(q)
            if relocate:
                check(flags in (0, 4), 'unexpected export kind')
                offset = relocate(prefix, flags, base+value)
                # Preserve terminal sizes and all child offsets in the trie.
                for pos in range(field, q):
                    data[pos] = (offset & 127) | (128 if pos+1 < q else 0)
                    offset >>= 7
                check(not offset, 'export offset overflow')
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
    ordinals = dict(needed)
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
                    if needed.get(sym, ordinal) == ordinal:
                        result[target].append(sym)
                        ordinals.setdefault(sym, ordinal)
    for i, path in enumerate(z.libs):
        scan(path, i+1)
    # Some libSystem calls resolve to platform implementations.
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
    return result, ordinals


def consumer(w):
    if w & 0xffc00000 == 0x91000000:
        return (w >> 10) & 4095
    if w & 0x3b000000 == 0x39000000:
        scale = 4 if w & 0x04800000 == 0x04800000 else w >> 30
        return ((w >> 10) & 4095) << scale


def code(z):
    for n in ('__text', '__auth_stubs', '__objc_stubs'):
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


class Recovery:
    def __init__(self, z):
        self.z = z
        self.out = bytearray()
        self.pages = {}
        self.fix = {}
        self.names, self.ordinals = import_map(z)
        self.original = {s: d for s, k, _, d, _ in z.symbols if k == 1}
        self.layout()
        self.metadata()
        self.instructions()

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
                if name(b, p) in ('__got', '__auth_got'):
                    put(b, p+64, 6)  # S_NON_LAZY_SYMBOL_POINTERS

    def new(self, old):
        return self.pages[old & ~4095] + (old & 4095)

    def slots(self, section):
        v, size = self.z.sections[section]
        return range(v, v+size, 8)

    def binding(self, target, slot=None):
        choices = set(self.names[target])
        preferred = choices & self.original.keys()
        choices = preferred or choices
        if choices == {b'_memcpy', b'_memmove'}:
            # These two ordered stubs share the platform implementation.
            return b'_memcpy' if slot == 0x2b0ae9728 else b'_memmove'
        if len(choices) > 1:
            choices = {s for s in choices if s.startswith(b'_$s')}
        check(len(choices) == 1, 'ambiguous bind %#x: %r' % (target, choices))
        return choices.pop()

    def metadata(self):
        z, out = self.z, self.out
        c = z.cache
        meth, size = z.sections['__objc_methname']
        strings = c.read(meth, size)
        self.selectors = {}
        for p in self.slots('__objc_selrefs'):
            target = z.ptr[p]
            addr = self.new(meth+strings.index(c.cstr(target)+b'\0'))
            self.fix[self.new(p)] = addr
            self.selectors[target] = self.new(p)

        protocols = {c.cstr(z.ptr[z.ptr[p]+8]): z.ptr[p]
                     for p in self.slots('__objc_protolist')}
        caches = set()
        for p in self.slots('__objc_classlist'):
            cls = z.ptr[p]
            caches.update((cls+24, z.ptr[cls]+24))
        for p, target in z.ptr.items():
            q = self.new(p)
            if q in self.fix:
                continue
            if p in caches:
                put(out, q, 0, 'Q')
                continue
            addr = target & ((1 << 56)-1)
            if addr & ~4095 in self.pages:
                # DYLD_CHAINED_PTR_64_OFFSET stores high8 at bit 36.
                self.fix[q] = self.new(addr) | ((target >> 56) << 36)
            elif self.names[target]:
                self.fix[q] = self.binding(target)
            else:
                # Undo cache protocol uniquing by matching mangled names.
                ptr = dict(c.pointers(target, 16))[target+8]
                self.fix[q] = self.new(protocols[c.cstr(ptr)])

        image = self.new(z.sections['__objc_imageinfo'][0])
        put(out, image+4, u32(out, image+4) & ~9)
        v, size = z.sections['__objc_methlist']
        p = self.new(v)
        end = p+size
        while p < end:
            flags, count = unpack(out, p, 'II')
            check(flags == 0xc000000f, 'unexpected method list')
            put(out, p, 0x8000000c)
            for q in range(p+8, p+8+12*count, 12):
                dest = self.selectors[c.selector_base+u32(out, q)]
                put(out, q, dest-q, 'i')
            p = align(p+8+12*count, 8)

    def relatives(self):
        # 23G90 has cross-segment rel32 fields in Swift descriptors,
        # symbolic typerefs (unaligned after byte 2), and LSDA type tables.
        # Bit zero marks an indirect Swift relative pointer.
        z = self.z
        fields = {}
        local_count = 0
        for section in ('__const', '__constg_swiftt', '__swift5_typeref', '__gcc_except_tab'):
            start, size = z.sections[section]
            typeref = section == '__swift5_typeref'
            for p in range(start, start+size-3, 1 if typeref else 4):
                q = self.new(p)
                if typeref and self.out[q-1] != 2:
                    continue
                t = p+unpack(self.out, q, 'i')[0]
                if any(a <= t < a+n for seg, (a, n, _) in z.segments.items()
                       if seg not in ('__TEXT', '__LINKEDIT')):
                    local_count += 1
                    put(self.out, q, self.new(t)-q, 'i')
                elif t >> 20 in (0x2ac7, 0x2b0a):
                    check(t & 7 in (0, 1), 'invalid indirect relative pointer')
                    fields[q] = t
        check(local_count == 365 and len(fields) == 1050, 'unexpected relative pointer inventory')
        return fields

    def instructions(self):
        z, out = self.z, self.out
        c = z.cache
        shared = defaultdict(list)
        external = {}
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
                check(u >> 22 in (0x244, 0x3e5), 'unexpected shared reference')
                shared[page+consumer(u)].append((pc, q, u))

        fields = self.relatives()
        unwind = self.new(z.sections['__unwind_info'][0])
        personality, count = unpack(out, unwind+12, 'II')
        check(count == 1, 'unexpected compact unwind format')
        field = unwind+personality
        personality_slot = z.base+u32(out, field)
        references = (shared.keys()-self.selectors.keys()) | {t & ~7 for t in fields.values()}
        slots = {}
        values = {}
        for section, targets in (
            ('__got', {t for t in references if t >> 20 == 0x2ac7}),
            ('__auth_got', {t for t in shared if t >> 20 == 0x2b0a}),
            ('__auth_ptr', {t for t in references-shared.keys() if t >> 20 == 0x2b0a}
             | {personality_slot}),
        ):
            free = [self.new(p) for p in self.slots(section) if p not in z.ptr]
            check(len(targets) <= len(free), 'insufficient slots in '+section)
            for target, slot in zip(sorted(targets), free):
                value = dict(c.pointers(target, 8))[target]
                values[target] = value
                slots[target] = slot
                self.fix[slot] = self.binding(value, target)
        put(out, field, slots[personality_slot])
        for q, t in fields.items():
            put(out, q, slots[t & ~7]+(t & 7)-q, 'i')

        for t, pairs in shared.items():
            selector = t in self.selectors
            slot = self.selectors[t] if selector else slots[t]
            for pc, q, u in pairs:
                put(out, pc, adrp(pc, u32(out, pc), slot))
                if selector or u >> 22 == 0x3e5:
                    # Restore selector ADDs to indirect loads. Other ADDs
                    # compute the slot address for a subsequent LDR.
                    word = 0xf9400000 | ((slot & 4095) << 7)
                else:
                    word = 0x91000000 | ((slot & 4095) << 10)
                put(out, q, word | (u & 1023))
        for t, pairs in shared.items():
            for pc, q, _ in pairs:
                actual = page_target(pc, u32(out, pc))+consumer(u32(out, q))
                check(actual == slots.get(t, self.selectors.get(t)), 'conflicting ADRP uses')

        first, size = z.sections['__auth_stubs']
        stubs = {}
        direct = {}
        self.indirect = []
        for old in range(first, first+size, 16):
            w, u = unpack(c.read(old, 8), 0, 'II')
            t = page_target(old, w)+consumer(u)
            stubs[t] = old-z.base
            direct[values[t]] = old-z.base
            self.indirect.append(self.fix[slots[t]])
        check(self.indirect == sorted(set(self.indirect)), 'stub order mismatch')
        for section in ('__got', '__auth_got'):
            self.indirect.extend(self.fix[self.new(p)] for p in self.slots(section))
        for pc, island in external.items():
            w, u, br = unpack(c.read(island, 12), 0, 'III')
            target = page_target(island, w)+consumer(u)
            check(br in (0xf9400230, 0xd61f0200), 'unknown branch island')
            dest = stubs[target] if br == 0xf9400230 else direct[target]
            put(out, pc, (u32(out, pc) & 0xfc000000) | (((dest-pc)//4) & 0x3ffffff))

        # The only post-v8.0 instructions in this UUID are PAC operations.
        # Keep the branch register and link semantics of BRAA/BLRAA.
        for old, w in code(z):
            if w in (0xd65f0bff, 0xd65f0fff):
                word = 0xd65f03c0
            elif w & 0xfedff800 == 0xd61f0800:
                word = 0xd61f0000 | (w & 0x002003e0)
            elif w in (0xd503237f, 0xd50323ff) or w >> 16 == 0xdac1:
                word = 0xd503201f
            else:
                continue
            put(out, old-z.base, word)


def chains(r, imports):
    """Build DYLD_CHAINED_PTR_64_OFFSET pages and DYLD_CHAINED_IMPORT records."""
    segments = r.z.segments
    starts = bytearray(pack('I', len(segments)) + bytes(4*len(segments)))
    by_page = defaultdict(list)
    for p in sorted(r.fix):
        by_page[p//PAGE].append(p)
    indices = {sym: i for i, (sym, _) in enumerate(imports)}
    for i, (seg, (_, _, b)) in enumerate(segments.items()):
        if seg in ('__TEXT', '__LINKEDIT'):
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
        weak = bool(r.original.get(sym, 0) & 64)
        records.extend(pack('I', ordinal | (weak << 8) | (len(names) << 9)))
        names.extend(sym+b'\0')
    offset = 32+len(starts)
    data = pack('8I', 0, 32, offset, offset+len(records), len(imports), 1, 0, 0)
    data += starts+records+names
    return data+bytes(-len(data) % 8)


def build(r):
    z, out = r.z, r.out
    start = len(out)
    used = {x for x in r.fix.values() if isinstance(x, bytes)}
    # Absolute Swift refcount and weak force-load references have already
    # been folded by dyld. Only emit imports with actual bind sites.
    for sym in r.original.keys()-used:
        check(sym == b'__swiftImmortalRefCount' or sym.startswith(b'__swift_FORCE_LOAD_'),
              'lost import %r' % sym)
    imports = [(s, r.ordinals[s]) for s in sorted(used)]
    definitions = []

    def relocate(sym, flags, address):
        sections = [i for i, (a, n) in enumerate(z.section_order, 1)
                    if a <= address < a+n]
        check(len(sections) == 1, 'export outside sections')
        definitions.append((sym, sections[0], 0x80 if flags & 4 else 0, r.new(address)))
        return r.new(address)

    blob = chains(r, imports)
    chained = pack('4I', 0x80000034, 16, start, len(blob))
    out.extend(blob)
    for t in (0x80000033, 0x26, 0x29):
        b = z.lc[t]
        off, size = unpack(b, 8, 'II')
        put(b, 8, len(out) if size else 0)
        data = bytearray(z.link[off:off+size])
        if t == 0x80000033:
            list(exports(data, 0, z.base, relocate))
        out.extend(data)
    check({b'_BKDMInitialize', b'_BKDMTerminate'} <= {d[0] for d in definitions},
          'missing BKDM exports')
    strings = bytearray(b' \0')
    indices = {}
    symoff = len(out)
    # Retain section-defined locals, using the unredacted .symbols sidecar.
    for sym, kind, sec, desc, value in z.cache.locals_for(z.base):
        if kind == 0xe and sec and value & ~4095 in r.pages:
            out.extend(pack('IBBHQ', len(strings), kind, sec, desc, r.new(value)))
            strings.extend(sym+b'\0')
    nlocal = (len(out)-symoff)//16
    for sym, sec, desc, address in sorted(definitions):
        out.extend(pack('IBBHQ', len(strings), 15, sec, desc, address))
        strings.extend(sym+b'\0')
    undef = nlocal+len(definitions)
    for sym, ordinal in imports:
        indices[sym] = undef+len(indices)
        out.extend(pack('IBBHQ', len(strings), 1, 0, r.original.get(sym, ordinal << 8), 0))
        strings.extend(sym+b'\0')
    indirect = len(out)
    for item in r.indirect:
        out.extend(pack('I', indices[item] if isinstance(item, bytes) else 0x80000000))
    strings.extend(bytes(-len(strings) % 8))
    z.lc[2][8:] = pack('4I', symoff, undef+len(imports), len(out), len(strings))
    z.lc[11][8:] = pack('18I', 0, nlocal, nlocal, len(definitions), undef, len(imports),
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
    put(out, 8, 0)
    put(out, 16, len(z.commands)+1)
    put(out, 20, len(commands))
    # Clear MH_DYLIB_IN_CACHE and MH_NLIST_OUTOFSYNC_WITH_DYLDINFO.
    put(out, 24, u32(out, 24) & ~(0x80000000 | 0x04000000))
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

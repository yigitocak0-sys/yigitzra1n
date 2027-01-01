#!/usr/bin/env python3
"""Audit a signed or unsigned AGX extraction against its source cache."""
import argparse
from pathlib import Path

from ygr_extract_agx_runnable import (
    PAGE, Bundle, Cache, Recovery, branch, build, check, code, consumer,
    name, page_target, signed, string, u32, unpack, uses,
)


def decode(data, commands, segments, imports):
    base, size = unpack(commands[0x80000034], 8, 'II')
    blob = data[base:base+size]
    version, start, table, strings, count, fmt, compressed = unpack(blob, 0, '7I')
    check((version, fmt, compressed) == (0, 1, 0), 'unsupported chained imports')
    check(u32(blob, start) == len(segments), 'wrong segment count')
    names = []
    for i in range(count):
        entry = u32(blob, table+4*i)
        sym = string(blob, strings+(entry >> 9))
        check(imports.get(sym) == entry & 511, 'bad import %r' % sym)
        names.append(sym)
    check(set(names) == set(imports), 'missing imports')
    result = {}
    for i, b in enumerate(segments):
        offset = u32(blob, start+4+i*4)
        if not offset:
            continue
        p = start+offset
        length, page, fmt, addr, maxptr, n = unpack(blob, p, 'IHHQIH')
        check((page, fmt, maxptr) == (PAGE, 6, 0) and length == 22+2*n
              and (addr, n*PAGE) == unpack(b, 24, 'QQ'), 'bad chain header')
        for j in range(n):
            pos = unpack(blob, p+22+2*j, 'H')[0]
            if pos == 65535:
                continue
            while True:
                check(pos % 8 == 0 and pos < PAGE, 'chain escaped page')
                slot = addr+j*page+pos
                word, = unpack(data, slot, 'Q')
                payload = word & ((1 << 51)-1)
                if word >> 63:
                    check(payload < count, 'bad import index or addend')
                    result[slot] = names[payload]
                else:
                    check(payload < unpack(segments[-1], 24, 'Q')[0], 'bad rebase')
                    result[slot] = payload
                step = (word >> 51) & 4095
                if not step:
                    break
                pos += step*4
    return result


def audit(r, data):
    z = r.z
    expected = build(r)
    check(unpack(data, 0, '4I') == (0xfeedfacf, 0x100000c, 0, 6)
          and not u32(data, 24) & 0x80000000, 'bad Mach header')
    libs = []
    commands = {}
    segments = []
    sections = {}
    ranges = []
    end = 0
    pos = 32
    for _ in range(u32(data, 16)):
        t, size = unpack(data, pos, 'II')
        b = data[pos:pos+size]
        commands[t] = b
        pos += size
        if t != 25:
            if t == 12:
                libs.append(string(b, 24).decode())
            continue
        segments.append(b)
        addr, length, fileoff, filelen = unpack(b, 24, '4Q')
        check(addr == fileoff == end and not length % PAGE and fileoff+filelen <= len(data),
              'segment layout')
        end += length
        if name(b, 8) == '__DATA_CONST':
            check(u32(b, 68) & 16, 'missing SG_READ_ONLY')
        for j in range(72, size, 80):
            v, n, off = unpack(b, j+32, 'QQI')
            check(addr <= v <= v+n <= end and (off == v or u32(b, j+64) & 255 == 1),
                  'bad section layout')
            ranges.append(range(v, v+n))
            sections[name(b, j)] = ranges[-1]
    check(libs == z.libs and pos == 32+u32(data, 20), 'bad load commands')
    check(unpack(commands[0x32], 8, 'III') == (2, 0x1a0600, 0x1a0600), 'bad platform')
    imports = {sym: d >> 8 for sym, k, _, d, _ in z.symbols if k == 1}
    fix = decode(data, commands, segments, imports)
    check(fix == r.fix, 'fixups differ from cache reconstruction')
    for p in z.ptr:
        q = r.new(p)
        check(q in fix or unpack(data, q, 'Q')[0] == 0, 'missing cache pointer')
    for n in ('__objc_selrefs', '__objc_superrefs', '__objc_classrefs',
              '__objc_classlist', '__objc_catlist', '__objc_protolist', '__got'):
        for p in sections.get(n, ())[::8]:
            check(p in fix, 'missing fixup in '+n)
            if n == '__objc_selrefs':
                check(fix[p] in sections['__objc_methname'] and
                      string(data, fix[p]) == z.cache.cstr(z.ptr[z.sections[n][0]+p-sections[n].start]),
                      'selector mismatch')
    methods = sections['__objc_methlist']
    p = methods.start
    total = 0
    while p < methods.stop:
        flags, count = unpack(data, p, 'II')
        check(flags == 0x8000000c, 'optimized method list')
        for q in range(p+8, p+8+12*count, 12):
            sel, types, imp = unpack(data, q, 'iii')
            check(q+sel in sections['__objc_selrefs'] and q+sel in fix
                  and q+4+types in sections['__objc_methtype']
                  and (not imp or q+8+imp in sections['__text']), 'bad relative method')
        total += count
        p = (p+8+12*count+7) & -8

    def load(pc):
        w, u = unpack(data, pc, 'II')
        check(w & 0x9f000000 == 0x90000000 and u >> 22 == 0x3e5
              and w & 31 == (u >> 5) & 31, 'bad stub')
        return page_target(pc, w)+consumer(u)

    for n, stride in (('__stubs', 12), ('__objc_stubs', 32)):
        for p in sections[n][::stride]:
            if stride == 32:
                check(load(p) in sections['__objc_selrefs'], 'bad message selector')
                p += 8
            slot = load(p)
            check(slot in sections['__got'] and fix[slot] in imports
                  and u32(data, p+8) == 0xd61f0200, 'bad stub target')
            if stride == 32:
                check(fix[slot] == b'_objc_msgSend', 'bad message dispatcher')
    textsize = z.segments['__TEXT'][1]
    raw = z.cache.read(z.base, textsize)
    pairs = 0
    for old, w in code(z):
        pc = old-z.base
        new = u32(data, pc)
        if w & 0x9f000000 == 0x90000000:
            qs = list(uses(raw, pc, textsize))
            check(qs, 'unpaired ADRP at %#x' % pc)
            for q in qs:
                dest = page_target(pc, new)+consumer(u32(data, q))
                if (pc, q) in r.pairs:
                    check(dest == r.pairs[pc, q] and dest in fix, 'bad shared slot')
                else:
                    check(dest == r.new(page_target(old, w)+consumer(u32(raw, q))),
                          'bad local page delta')
                check(dest == 0 or any(dest in s for s in ranges), 'bad pair')
                pairs += 1
        elif w & 0x7c000000 == 0x14000000:
            check(branch(pc, new) == r.branches.get(pc, branch(pc, w))
                  and branch(pc, new) in range(textsize), 'bad branch')
        elif w & 0x9f000000 == 0x10000000:
            check(0 <= pc+page_target(0, new)//4096 < textsize, 'bad ADR')
        elif w & 0x3b000000 == 0x18000000:
            check(0 <= pc+signed((new >> 5) & 0x7ffff, 19)*4 < textsize, 'bad literal')
    # Signing can grow LINKEDIT and add a load command, but must leave the
    # complete section payload, fixups, symbols and indirect table untouched.
    start = sections['__text'].start
    threads, stub, groups, length = r.dispatch
    check(32+u32(data,20) <= stub and stub+length <= start, 'dispatch bridge overlaps header/text')
    check(data[stub:stub+length] == expected[stub:stub+length], 'dispatch bridge changed')
    check(branch(threads, u32(data,threads)) == stub, 'bad dispatch entry')
    call = stub+length-16
    check(u32(data,call) >> 26 == 0x25 and branch(call,u32(data,call)) == groups,
          'bad dispatch destination')
    check(data[start:len(expected)] == expected[start:], 'payload changed')
    print(f'{len(fix)} fixups, {len(imports)} imports, {total} methods, '
          f'{pairs} ADRP uses, {len(r.branches)} island branches verified')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('cache', type=Path)
    parser.add_argument('binary', type=Path)
    args = parser.parse_args()
    audit(Recovery(Bundle(Cache(args.cache))), args.binary.read_bytes())

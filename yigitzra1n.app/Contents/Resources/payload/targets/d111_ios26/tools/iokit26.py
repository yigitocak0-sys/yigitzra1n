"""Dynamic arm64 IOKit metaclass, vtable, CFG and cross-kext symbol recovery."""
from array import array
import bisect
from collections import Counter, defaultdict, deque
from difflib import SequenceMatcher
import re
import struct
from kc26 import LOAD, check, section_offsets


def address(w, add, pc, reg):
    if w & 0x9f00001f != 0x90000000+reg or add & 0xffc003ff != 0x91000000+33*reg:
        return None
    imm = ((w>>29)&3) | (((w>>5)&0x7ffff)<<2)
    return (pc&-4096) + ((imm-(imm>>20<<21))<<12) + ((add>>10)&4095)


def longest_increasing_pairs(pairs):
    if not pairs:
        return []
    tails = []
    tail_idx = []
    prev = [-1] * len(pairs)
    for idx, (il, ir) in enumerate(pairs):
        pos = bisect.bisect_left(tails, ir)
        if pos > 0 and pairs[tail_idx[pos - 1]][0] == il:
            continue
        if pos == len(tails):
            tails.append(ir)
            tail_idx.append(idx)
        else:
            tails[pos] = ir
            tail_idx[pos] = idx
        if pos > 0:
            prev[idx] = tail_idx[pos - 1]
    res = []
    cur = tail_idx[-1]
    while cur >= 0:
        res.append(pairs[cur])
        cur = prev[cur]
    res.reverse()
    return res


def is_pure_pic_leaf(b, off, count):
    if not (2 <= count <= 16):
        return False
    words = struct.unpack_from('<%dI' % count, b, off)
    if words[-1] != 0xd65f03c0:
        return False
    for w in words[:-1]:
        if ((w & 0x1f000000) == 0x10000000 or (w & 0x7c000000) == 0x14000000 or
                (w & 0x7e000000) in (0x34000000, 0x36000000) or
                (w & 0xff000000) == 0x54000000 or (w & 0x3b000000) == 0x18000000 or
                (w & 0xfe000000) == 0xd6000000):
            return False
    return True


def is_frame_prologue(b, off, limit):
    if off + 8 > limit:
        return False
    w0, = struct.unpack_from('<I', b, off)
    if w0 in (0xd503237f, 0xd503245f):
        return True
    if (w0 & 0xffc07fff) == 0xa9807bfd:
        return True
    if (w0 & 0xffc003ff) == 0xd10003ff or (w0 & 0xffc003e0) == 0xa98003e0:
        end = min(limit, off + 48)
        saw_fp_stp = False
        for p in range(off + 4, end, 4):
            u, = struct.unpack_from('<I', b, p)
            if (u & 0xffc07fff) == 0xa9007bfd:
                saw_fp_stp = True
            elif saw_fp_stp and (u & 0xffc003ff) == 0x910003fd:
                return True
            elif u == 0xd65f03c0 or (u & 0x7c000000) == 0x14000000:
                break
    return False


def get_code_ptrs(d):
    ex_ranges = [(v, v+z) for k, (v, z, *_) in d.seg.items() if 'TEXT_EXEC' in k and z]
    ptrs = set()
    for sname in ('__PLK_DATA_CONST', '__PRELINK_DATA', '__DATA_CONST', '__DATA', '__EXT_DATA_CONST', '__EXT_DATA'):
        if sname not in d.seg:
            continue
        a, z, f, n, _ = d.seg[sname]
        for (val,) in struct.iter_unpack('<Q', d.b[f:f + (n//8)*8]):
            for lo, hi in ex_ranges:
                if lo <= val < hi:
                    ptrs.add(val)
                    break
    return array('Q', sorted(ptrs))


def _read_cstr_any(d, va, local_bounds=None):
    b = d.b
    if local_bounds is not None:
        lo, hi = local_bounds
        if not (lo <= va < hi):
            return None
    try:
        pos = d.offset(va)
    except ValueError:
        return None
    raw = b[pos:min(pos + 256, len(b))].split(b'\0')[0]
    try:
        s = raw.decode('utf-8')
        if all(32 <= ord(ch) < 127 or ch in '\t\n\r' for ch in s):
            return s
    except UnicodeDecodeError:
        pass
    return None


def classes(d, bid):
    """Recover OSMetaClass -> (meta_va, vptr_va, slots_list) for bid."""
    parts = d.parts(bid)
    if not {'__DATA_CONST', '__TEXT_EXEC', '__DATA', '__TEXT'} <= parts.keys():
        return {}
    b = d.b
    ex, es = parts['__TEXT_EXEC'][:2]
    dc, dcs = parts['__DATA_CONST'][:2]
    data, ds = parts['__DATA'][:2]
    if not es or not dcs:
        return {}
    delta = d.offset(ex) - ex
    osmc_ctor = d.syms.get('__ZN11OSMetaClassC2EPKcPKS_j')
    stubs = {}
    for i in range(0, max(0, es - 12), 4):
        pc = ex + i
        w0, w1, w2 = struct.unpack_from('<3I', b, pc + delta)
        if (w0 & 0x9f00001f) == 0x90000010 and (w1 & 0xffc003ff) == 0xf9400210 and w2 == 0xd61f0200:
            imm = ((w0 >> 29) & 3) | (((w0 >> 5) & 0x7ffff) << 2)
            if imm & (1 << 20):
                imm -= 1 << 21
            gva = ((pc & -4096) + (imm << 12)) + (((w1 >> 10) & 0xfff) * 8)
            if dc <= gva < dc + dcs:
                stubs[pc] = struct.unpack_from('<Q', b, d.offset(gva))[0]

    def call_target(pc, w):
        if (w & 0x7c000000) != 0x14000000:
            return None
        imm = w & 0x3ffffff
        if imm & (1 << 25):
            imm -= 1 << 26
        dst = pc + 4 * imm
        return stubs.get(dst, dst)

    names = {}
    visited = set()

    def scan_init(start_pc, init_regs=None, depth=0):
        x0_in = (init_regs or {}).get(0)
        if (start_pc, x0_in) in visited:
            return
        visited.add((start_pc, x0_in))
        regs = dict(init_regs or {})
        stack = {}
        limit_pc = min(start_pc + 8192, ex + es)
        for loc in range(start_pc, limit_pc, 4):
            w, = struct.unpack_from('<I', b, loc + delta)
            if w == 0xd65f03c0 and depth > 0:
                break
            if (w & 0x9f000000) == 0x90000000:
                rd = w & 31
                imm = ((w >> 29) & 3) | (((w >> 5) & 0x7ffff) << 2)
                if imm & (1 << 20):
                    imm -= 1 << 21
                regs[rd] = (loc & -4096) + (imm << 12)
            elif (w & 0xff800000) == 0x91000000:
                rd, rn = w & 31, (w >> 5) & 31
                imm12 = ((w >> 10) & 0xfff) << (12 if ((w >> 22) & 1) else 0)
                if rn in regs and rd != 31:
                    regs[rd] = regs[rn] + imm12
            elif (w & 0xffe0ffe0) == 0xaa0003e0:
                rd, rm = w & 31, (w >> 16) & 31
                if rm in regs:
                    regs[rd] = regs[rm]
            elif (w & 0xffc00000) == 0xf9400000:
                rd, rn = w & 31, (w >> 5) & 31
                imm12 = ((w >> 10) & 0xfff) * 8
                if rn == 31 and imm12 in stack:
                    regs[rd] = stack[imm12]
                elif rn in regs and dc <= regs[rn] + imm12 < dc + dcs:
                    regs[rd] = struct.unpack_from('<Q', b, d.offset(regs[rn] + imm12))[0]
                else:
                    regs.pop(rd, None)
            elif (w & 0xffc00000) == 0xf9000000:
                rt, rn = w & 31, (w >> 5) & 31
                imm12 = ((w >> 10) & 0xfff) * 8
                if rn == 31 and rt in regs:
                    stack[imm12] = regs[rt]
            elif (w & 0x7c000000) == 0x14000000:
                is_bl = bool(w >> 31)
                dst = call_target(loc, w)
                x0, x1 = regs.get(0), regs.get(1)
                s1 = _read_cstr_any(d, x1) if x1 else None
                if (dst == osmc_ctor or osmc_ctor is None) and x0 and s1 and (data <= x0 < data + ds) and re.fullmatch(r'[A-Za-z_][\w:]*', s1):
                    names[x0] = s1
                elif depth < 2 and dst and (ex <= dst < ex + es) and dst not in stubs:
                    scan_init(dst, {0: regs[0]} if 0 in regs else {}, depth + 1)
                if is_bl:
                    regs = {k: v for k, v in regs.items() if 19 <= k <= 28}
                elif not (dst is not None and start_pc <= dst < limit_pc):
                    break

    for p in section_offsets(b, parts['__DATA_CONST'][4]):
        if b[p:p+16].rstrip(b'\0') == b'__mod_init_func':
            a, n = struct.unpack_from('<QQ', b, p+32)
            for off in range(d.offset(a), d.offset(a)+n, 8):
                pc, = struct.unpack_from('<Q', b, off)
                if ex <= pc < ex + es:
                    scan_init(pc)
    if not names:
        return {}
    f = d.offset(dc)
    words = [x[0] for x in struct.iter_unpack('<Q', b[f:f + (dcs//8)*8])]
    code = [(v, v+z) for k, (v, z, *_) in d.seg.items() if 'TEXT_EXEC' in k and z]

    def executable(x):
        return any(lo <= x < hi for lo, hi in code)

    tables = {}
    for i, func in enumerate(words):
        if not (ex <= func < ex + es):
            continue
        regs = {}
        meta = None
        for step in range(10):
            if func + 4*step >= ex + es:
                break
            w, = struct.unpack_from('<I', b, func + 4*step + delta)
            if w == 0xd65f03c0:
                meta = regs.get(0)
                break
            if (w & 0x9f000000) == 0x90000000:
                rd = w & 31
                imm = ((w >> 29) & 3) | (((w >> 5) & 0x7ffff) << 2)
                if imm & (1 << 20):
                    imm -= 1 << 21
                regs[rd] = ((func + 4*step) & -4096) + (imm << 12)
            elif (w & 0xff800000) == 0x91000000:
                rd, rn = w & 31, (w >> 5) & 31
                imm12 = ((w >> 10) & 0xfff) << (12 if ((w >> 22) & 1) else 0)
                if rn in regs and rd != 31:
                    regs[rd] = regs[rn] + imm12
        if meta not in names:
            continue
        lo, hi = i, i + 1
        while lo and executable(words[lo - 1]):
            lo -= 1
        while hi < len(words) and executable(words[hi]):
            hi += 1
        if i - lo == 7 and lo >= 2 and words[lo-2:lo] == [0, 0]:
            tables[names[meta]] = (meta, dc + 8*lo, words[lo:hi])
    return tables


def owners(d):
    spans = []
    for bid, info in d.info.items():
        if LOAD not in info or bid.startswith('com.apple.kpi.'):
            continue
        for name, (a, z, *_) in d.parts(bid).items():
            if z:
                spans.append((a, a+z, bid, name))
    return sorted(spans)


def analyze_kext(d, code_ptrs, bid):
    """Extract a self-contained, zero-Cache-reference summary of one kext."""
    raw_parts = d.parts(bid)
    parts = {k: tuple(v[:4]) for k, v in raw_parts.items()}
    b = d.b
    text, ts = parts.get('__TEXT', (0, 0))[:2]
    ex, es = parts.get('__TEXT_EXEC', (0, 0))[:2]
    dc, dcs = parts.get('__DATA_CONST', (0, 0))[:2]
    data, ds = parts.get('__DATA', (0, 0))[:2]
    delta = (d.offset(ex) - ex) if es else 0
    local_text = (text, text + ts)

    secs = {}
    for sname in ('__TEXT', '__TEXT_EXEC', '__DATA_CONST', '__DATA'):
        if sname not in raw_parts:
            continue
        for sp in section_offsets(b, raw_parts[sname][4]):
            sn = b[sp:sp+16].rstrip(b'\0').decode('latin1')
            sa, ssz = struct.unpack_from('<QQ', b, sp+32)
            secs[(sname, sn)] = (sa, ssz)

    stubs = {}
    for i in range(0, max(0, es - 12), 4):
        pc = ex + i
        w0, w1, w2 = struct.unpack_from('<3I', b, pc + delta)
        if (w0 & 0x9f00001f) == 0x90000010 and (w1 & 0xffc003ff) == 0xf9400210 and w2 == 0xd61f0200:
            imm = ((w0 >> 29) & 3) | (((w0 >> 5) & 0x7ffff) << 2)
            if imm & (1 << 20):
                imm -= 1 << 21
            got_va = ((pc & -4096) + (imm << 12)) + (((w1 >> 10) & 0xfff) * 8)
            if dc <= got_va < dc + dcs:
                stubs[pc] = struct.unpack_from('<Q', b, d.offset(got_va))[0]

    def call_target(pc, w):
        if (w & 0x7c000000) != 0x14000000:
            return None
        imm = w & 0x3ffffff
        if imm & (1 << 25):
            imm -= 1 << 26
        dst = pc + 4 * imm
        return stubs.get(dst, dst)

    def read_cstr(va):
        return _read_cstr_any(d, va, local_text)

    text_ex, text_esz = secs.get(('__TEXT_EXEC', '__text'), (ex, es))
    text_limit = d.offset(text_ex) + text_esz if text_esz else 0
    known_starts = set()
    if text_esz:
        known_starts.add(text_ex)
        lo_idx = bisect.bisect_left(code_ptrs, text_ex)
        hi_idx = bisect.bisect_left(code_ptrs, text_ex + text_esz)
        for idx_p in range(lo_idx, hi_idx):
            p = code_ptrs[idx_p]
            if (p - text_ex) % 4 == 0:
                known_starts.add(p)
        for i in range(0, text_esz, 4):
            pc = text_ex + i
            w, = struct.unpack_from('<I', b, pc + delta)
            if (w >> 26) == 0x25:
                imm = w & 0x3ffffff
                if imm & (1 << 25):
                    imm -= 1 << 26
                dst = pc + 4 * imm
                if text_ex <= dst < text_ex + text_esz:
                    known_starts.add(dst)
                callee = stubs.get(dst, dst)
                cnm = d.names.get(callee, '')
                if ('panic' in cnm or 'assert' in cnm or 'abort' in cnm) and pc + 4 < text_ex + text_esz:
                    known_starts.add(pc + 4)
            elif is_frame_prologue(b, pc + delta, text_limit) and i >= 4:
                pw, = struct.unpack_from('<I', b, pc - 4 + delta)
                if (pw in (0xd65f03c0, 0xd503201f, 0x0) or
                        (pw & 0x7c000000) == 0x14000000 or
                        (pw & 0xfffffc1f) == 0xd61f0000 or
                        (pw & 0xffe0001f) == 0xd4200000):
                    known_starts.add(pc)

        starts = set(known_starts)
        cur_fn = text_ex
        reach_max = text_ex
        prev_w = 0
        for i in range(0, text_esz, 4):
            pc = text_ex + i
            if pc in starts and pc > cur_fn:
                cur_fn = pc
                reach_max = pc
            w, = struct.unpack_from('<I', b, pc + delta)
            if (w & 0xff000010) == 0x54000000 or (w & 0x7e000000) == 0x34000000:
                imm = (w >> 5) & 0x7ffff
                if imm & (1 << 18):
                    imm -= 1 << 19
                dst = pc + 4 * imm
                if text_ex <= dst < text_ex + text_esz and 0 < dst - pc <= 0x1000 and dst not in known_starts and dst not in stubs:
                    reach_max = max(reach_max, dst)
            elif (w & 0x7e000000) == 0x36000000:
                imm = (w >> 5) & 0x3fff
                if imm & (1 << 13):
                    imm -= 1 << 14
                dst = pc + 4 * imm
                if text_ex <= dst < text_ex + text_esz and 0 < dst - pc <= 0x1000 and dst not in known_starts and dst not in stubs:
                    reach_max = max(reach_max, dst)
            elif (w & 0xfc000000) == 0x14000000:
                imm = w & 0x3ffffff
                if imm & (1 << 25):
                    imm -= 1 << 26
                dst = pc + 4 * imm
                if pc + 4 <= reach_max:
                    if text_ex <= dst < text_ex + text_esz and 0 < dst - pc <= 0x1000 and dst not in known_starts and dst not in stubs:
                        reach_max = max(reach_max, dst)
                else:
                    if dst in stubs or dst in known_starts or dst < cur_fn or not (text_ex <= dst < text_ex + text_esz) or (dst - pc) > 64:
                        nxt = pc + 4
                        while nxt < text_ex + text_esz:
                            nw, = struct.unpack_from('<I', b, nxt + delta)
                            if nw in (0xd503201f, 0x0) or (nw & 0xffe0001f) == 0xd4200000:
                                nxt += 4
                            else:
                                break
                        if nxt < text_ex + text_esz:
                            starts.add(nxt)
                            cur_fn = nxt
                            reach_max = nxt
            elif w == 0xd65f03c0 or (w & 0xffe0001f) == 0xd4200000 or ((w & 0xfffffc1f) == 0xd61f0000 and (prev_w & 0x7fe00000) != 0x0b200000 and (prev_w & 0x7f200000) != 0x0b000000):
                if pc + 4 > reach_max:
                    nxt = pc + 4
                    while nxt < text_ex + text_esz:
                        nw, = struct.unpack_from('<I', b, nxt + delta)
                        if nw in (0xd503201f, 0x0) or (nw & 0xffe0001f) == 0xd4200000:
                            nxt += 4
                        else:
                            break
                    if nxt < text_ex + text_esz:
                        starts.add(nxt)
                        cur_fn = nxt
                        reach_max = nxt
            prev_w = w
    else:
        starts = set()

    if text_esz:
        for i in range(0, text_esz - 12, 4):
            pc = text_ex + i
            w0, w1, w2 = struct.unpack_from('<3I', b, pc + delta)
            if w0 == 0xa9bf7bfd and w1 == 0x910003fd and (w2 >> 26) == 0x25:
                has_pop = False
                saw_ret = False
                for k in range(3, min(35, (text_esz - i) // 4)):
                    uk, = struct.unpack_from('<I', b, pc + 4 * k + delta)
                    if uk == 0xa8c17bfd or (uk & 0xffc003ff) == 0x910003ff or (uk & 0xffc07fff) == 0xa8c07bfd:
                        has_pop = True
                        break
                    if uk == 0xd65f03c0:
                        saw_ret = True
                        break
                if saw_ret and not has_pop:
                    starts.add(pc + 12)

    ordered_fns = sorted(starts)
    fn_bounds = {}
    for idx, fn in enumerate(ordered_fns):
        nxt = ordered_fns[idx + 1] if idx + 1 < len(ordered_fns) else (text_ex + text_esz)
        fn_bounds[fn] = min(nxt, fn + 8192)

    osmc_ctor = d.syms.get('__ZN11OSMetaClassC2EPKcPKS_j')
    names = {}
    supers = {}
    class_sizes = {}
    init_sites = {}
    init_funcs = []
    str_globals = defaultdict(set)
    visited_init = set()

    def run_init(start_pc, init_regs=None, depth=0):
        x0_in = (init_regs or {}).get(0)
        if (start_pc, x0_in) in visited_init:
            return
        visited_init.add((start_pc, x0_in))
        regs = dict(init_regs or {})
        reg_pcs = {}
        stack = {}
        last_call_info = None
        end_pc = fn_bounds.get(start_pc, min(start_pc + 8192, ex + es))
        for loc in range(start_pc, end_pc, 4):
            w, = struct.unpack_from('<I', b, loc + delta)
            if (w & 0x9f000000) == 0x90000000:
                rd = w & 31
                imm = ((w >> 29) & 3) | (((w >> 5) & 0x7ffff) << 2)
                if imm & (1 << 20):
                    imm -= 1 << 21
                regs[rd] = (loc & -4096) + (imm << 12)
                reg_pcs[rd] = [loc]
            elif (w & 0xff800000) == 0x91000000:
                rd, rn = w & 31, (w >> 5) & 31
                imm12 = ((w >> 10) & 0xfff) << (12 if ((w >> 22) & 1) else 0)
                if rn in regs and rd != 31:
                    regs[rd] = regs[rn] + imm12
                    reg_pcs[rd] = list(reg_pcs.get(rn, ())) + [loc]
            elif (w & 0xffe0ffe0) == 0xaa0003e0:
                rd, rm = w & 31, (w >> 16) & 31
                if rm in regs:
                    regs[rd] = regs[rm]
                    reg_pcs[rd] = list(reg_pcs.get(rm, ()))
            elif (w & 0x7f800000) == 0x52800000:
                rd = w & 31
                regs[rd] = ((w >> 5) & 0xffff) << (((w >> 21) & 3) * 16)
                reg_pcs[rd] = [loc]
            elif (w & 0xffc00000) == 0xf9400000:
                rd, rn = w & 31, (w >> 5) & 31
                imm12 = ((w >> 10) & 0xfff) * 8
                if rn == 31 and imm12 in stack:
                    regs[rd] = stack[imm12]
                elif rn in regs and dc <= regs[rn] + imm12 < dc + dcs:
                    regs[rd] = struct.unpack_from('<Q', b, d.offset(regs[rn] + imm12))[0]
                else:
                    regs.pop(rd, None)
            elif (w & 0xffc00000) == 0xf9000000:
                rt, rn = w & 31, (w >> 5) & 31
                imm12 = ((w >> 10) & 0xfff) * 8
                if rn == 31 and rt in regs:
                    stack[imm12] = regs[rt]
                elif rt == 0 and last_call_info and rn in regs:
                    gva = regs[rn] + imm12
                    if data <= gva < data + ds:
                        str_globals[last_call_info].add(gva)
            elif (w & 0x7c000000) == 0x14000000:
                is_bl = bool(w >> 31)
                dst = call_target(loc, w)
                if not is_bl and dst is not None and (start_pc <= dst < end_pc):
                    continue
                x0, x1 = regs.get(0), regs.get(1)
                s0 = read_cstr(x0) if x0 else None
                s1 = read_cstr(x1) if x1 else None
                if (dst == osmc_ctor or osmc_ctor is None) and x0 and s1 and (data <= x0 < data + ds) and re.fullmatch(r'[A-Za-z_][\w:]*', s1):
                    names[x0] = s1
                    supers[x0] = regs.get(2)
                    class_sizes[x0] = regs.get(3)
                    init_sites[s1] = dict(
                        name_pcs=reg_pcs.get(1, []),
                        super_pcs=reg_pcs.get(2, []),
                    )
                    last_call_info = None
                else:
                    sym = d.names.get(dst, '')
                    last_call_info = (sym, s0 or '', s1 or '') if (s0 or s1) else None
                    if depth < 2 and dst and (ex <= dst < ex + es) and dst not in stubs:
                        run_init(dst, {0: regs[0]} if 0 in regs else {}, depth + 1)
                if is_bl:
                    regs = {k: v for k, v in regs.items() if 19 <= k <= 28}

    if ('__DATA_CONST', '__mod_init_func') in secs:
        ia, isz = secs[('__DATA_CONST', '__mod_init_func')]
        for off in range(d.offset(ia), d.offset(ia) + isz, 8):
            pc, = struct.unpack_from('<Q', b, off)
            if ex <= pc < ex + es:
                init_funcs.append(pc)
                run_init(pc)

    term_funcs = []
    if ('__DATA_CONST', '__mod_term_func') in secs:
        ta, tsz = secs[('__DATA_CONST', '__mod_term_func')]
        for off in range(d.offset(ta), d.offset(ta) + tsz, 8):
            pc, = struct.unpack_from('<Q', b, off)
            if ex <= pc < ex + es:
                term_funcs.append(pc)

    code = [(v, v+z) for k, (v, z, *_) in d.seg.items() if 'TEXT_EXEC' in k and z]

    def is_code(x):
        return any(lo <= x < hi for lo, hi in code)

    tables = {}
    sec_vtables = defaultdict(dict)
    meta_vtables = {}
    cstr_ptrs = []
    const_func_tables = []
    vslot_syms = {}

    if dcs:
        f = d.offset(dc)
        words = [x[0] for x in struct.iter_unpack('<Q', b[f:f + (dcs//8)*8])]
        super_cells = set()
        vtable_word_ranges = set()
        for i, func in enumerate(words):
            if func in d.names:
                vslot_syms[func] = d.names[func]
            if not (ex <= func < ex + es):
                continue
            regs = {}
            meta = None
            for step in range(10):
                if func + 4*step >= ex + es:
                    break
                w, = struct.unpack_from('<I', b, func + 4*step + delta)
                if w == 0xd65f03c0:
                    meta = regs.get(0)
                    break
                if (w & 0x9f000000) == 0x90000000:
                    rd = w & 31
                    imm = ((w >> 29) & 3) | (((w >> 5) & 0x7ffff) << 2)
                    if imm & (1 << 20):
                        imm -= 1 << 21
                    regs[rd] = ((func + 4*step) & -4096) + (imm << 12)
                elif (w & 0xff800000) == 0x91000000:
                    rd, rn = w & 31, (w >> 5) & 31
                    imm12 = ((w >> 10) & 0xfff) << (12 if ((w >> 22) & 1) else 0)
                    if rn in regs and rd != 31:
                        regs[rd] = regs[rn] + imm12
            if meta not in names:
                continue
            lo, hi = i, i + 1
            while lo and is_code(words[lo - 1]):
                lo -= 1
            while hi < len(words) and is_code(words[hi]):
                hi += 1
            if i - lo == 7 and lo >= 2 and words[lo-2:lo] == [0, 0]:
                cname = names[meta]
                vptr = dc + 8*lo
                for wi in range(max(0, lo - 4), hi):
                    vtable_word_ranges.add(wi)
                if lo >= 3:
                    super_cells.add(dc + 8*(lo - 3))
                mc_ptr = (vptr - 32) if (lo >= 4 and words[lo - 4] == meta) else None
                tables[cname] = (meta, vptr, tuple(words[lo:hi]), mc_ptr, supers.get(meta))
                cur = hi
                while cur + 3 <= len(words) and words[cur] >= 0xffffffffffff0000 and words[cur + 1] == 0 and is_code(words[cur + 2]):
                    neg_top = words[cur] - (1 << 64)
                    shi = cur + 2
                    while shi < len(words) and is_code(words[shi]):
                        shi += 1
                    for wi in range(cur, shi):
                        vtable_word_ranges.add(wi)
                    sec_vtables[cname][neg_top] = (dc + 8*(cur + 2), tuple(words[cur + 2:shi]))
                    cur = shi
                if cur + 14 <= len(words) and words[cur:cur+2] == [0, 0] and is_code(words[cur+2]):
                    mhi = cur + 2
                    while mhi < len(words) and is_code(words[mhi]):
                        mhi += 1
                    for wi in range(cur, mhi):
                        vtable_word_ranges.add(wi)
                    meta_vtables[cname] = (dc + 8*(cur + 2), tuple(words[cur + 2:mhi]))

        non_super = defaultdict(list)
        for i, w in enumerate(words):
            cell = dc + 8*i
            if w in names and cell not in super_cells:
                non_super[w].append(cell)
            s = read_cstr(w)
            if s is not None:
                cstr_ptrs.append(('__DATA_CONST', cell, s))
            elif i not in vtable_word_ranges and (ex <= w < ex + es):
                ctx = []
                for k in range(max(0, i - 4), min(len(words), i + 5)):
                    if k == i:
                        ctx.append('SELF')
                    else:
                        wk = words[k]
                        sk = read_cstr(wk)
                        if sk is not None:
                            ctx.append(('s', sk))
                        elif wk < 0x100000000:
                            ctx.append(('int', wk))
                        elif text <= wk < text + ts:
                            ctx.append(('tbytes', bytes(b[d.offset(wk):d.offset(wk)+16])))
                        else:
                            ctx.append('PTR')
                const_func_tables.append((tuple(ctx), w))

        for meta, cname in names.items():
            if cname not in tables:
                mc_ptr = non_super[meta][0] if len(non_super[meta]) == 1 else None
                tables[cname] = (meta, None, (), mc_ptr, supers.get(meta))
            elif tables[cname][3] is None and len(non_super[meta]) == 1:
                m, vp, sl, _, sup = tables[cname]
                tables[cname] = (m, vp, sl, non_super[meta][0], sup)

    if ds:
        df = d.offset(data)
        for i, (w,) in enumerate(struct.iter_unpack('<Q', b[df:df + (ds//8)*8])):
            s = read_cstr(w)
            if s is not None:
                cstr_ptrs.append(('__DATA', data + 8*i, s))

    d2_dtors = {}
    pre_gmc_dtors = {}
    for cn, (_, vp, sl, _, _) in tables.items():
        if len(sl) >= 8 and (text_ex <= sl[1] < text_ex + text_esz):
            end1 = fn_bounds.get(sl[1], min(sl[1] + 64, text_ex + text_esz))
            for loc in range(sl[1], end1, 4):
                w, = struct.unpack_from('<I', b, loc + delta)
                if (w >> 26) == 0x25:
                    dst = call_target(loc, w)
                    if text_ex <= dst < text_ex + text_esz:
                        d2_dtors[cn] = dst
                        if dst not in fn_bounds:
                            fn_bounds[dst] = min(sl[0] if dst < sl[0] <= dst + 16 else dst + 64, text_ex + text_esz)
                    break
        if len(sl) >= 8 and (text_ex + 4 <= sl[7] < text_ex + text_esz):
            p = sl[7] - 4
            while p > text_ex:
                pw, = struct.unpack_from('<I', b, p + delta)
                if pw in (0xd503201f, 0x0) or (pw & 0xffe0001f) == 0xd4200000:
                    p -= 4
                else:
                    break
            pw, = struct.unpack_from('<I', b, p + delta)
            if (pw & 0xfc000000) == 0x14000000 and p != sl[0]:
                pre_gmc_dtors[cn] = p
                if p not in fn_bounds:
                    fn_bounds[p] = p + 4

    fn_ops = {}
    fn_refs = {}
    pic_leaves = {}
    fn_pic_bytes = {}
    vptr_set = {vp for _, vp, sl, _, _ in tables.values() if vp}
    vptr_to_cname = {vp: cn for cn, (_, vp, sl, _, _) in tables.items() if vp}
    alloc_fns = {sl[12] for _, sl in meta_vtables.values() if len(sl) > 12}
    c2_ctors = defaultdict(list)

    got_a, got_s = secs.get(('__DATA_CONST', '__got'), (0, 0))
    for fn in sorted(fn_bounds.keys()):
        end = fn_bounds[fn]
        cnt = (end - fn) // 4
        if is_pure_pic_leaf(b, fn + delta, cnt):
            raw_b = bytes(b[fn + delta:end + delta])
            fn_pic_bytes[fn] = raw_b
            if raw_b not in pic_leaves:
                pic_leaves[raw_b] = fn
        regs = {}
        ops = array('I')
        refs = []
        stores_vptr = None
        for idx_i, loc in enumerate(range(fn, end, 4)):
            w, = struct.unpack_from('<I', b, loc + delta)
            if (w & 0x9f000000) == 0x90000000:
                rd = w & 31
                imm = ((w >> 29) & 3) | (((w >> 5) & 0x7ffff) << 2)
                if imm & (1 << 20):
                    imm -= 1 << 21
                regs[rd] = (loc & -4096) + (imm << 12)
                ops.append(w & 0x9f00001f)
            elif (w & 0xff800000) == 0x91000000:
                rd, rn = w & 31, (w >> 5) & 31
                imm12 = ((w >> 10) & 0xfff) << (12 if ((w >> 22) & 1) else 0)
                t = (regs[rn] + imm12) if (rn in regs and rd != 31) else None
                if t is not None:
                    regs[rd] = t
                elif rd != 31:
                    regs.pop(rd, None)
                ops.append(w & 0xff8003ff)
                if t is not None:
                    sv = read_cstr(t)
                    if sv is not None:
                        refs.append((idx_i, 's', sv))
                    elif t in d.names:
                        refs.append((idx_i, 'as', d.names[t]))
                    else:
                        refs.append((idx_i, 'a', t))
            elif (w & 0xffc00000) == 0xf9400000:
                rd, rn = w & 31, (w >> 5) & 31
                imm12 = ((w >> 10) & 0xfff) * 8
                addr = (regs[rn] + imm12) if rn in regs else None
                ops.append(w & 0xffc003ff)
                if addr and (got_a <= addr < got_a + got_s):
                    t = struct.unpack_from('<Q', b, d.offset(addr))[0]
                    regs[rd] = t
                    refs.append((idx_i, 'gs', d.names[t]) if t in d.names else (idx_i, 'g', t))
                else:
                    regs.pop(rd, None)
                    if addr:
                        refs.append((idx_i, 'ms', d.names[addr]) if addr in d.names else (idx_i, 'm', addr))
            elif (w & 0xffc00000) == 0xf9000000:
                rt, rn = w & 31, (w >> 5) & 31
                imm12 = ((w >> 10) & 0xfff) * 8
                addr = (regs[rn] + imm12) if rn in regs else None
                if imm12 == 0 and rt in regs and regs[rt] in vptr_set:
                    stores_vptr = vptr_to_cname[regs[rt]]
                ops.append(w & 0xffc003ff)
                if addr:
                    refs.append((idx_i, 'ms', d.names[addr]) if addr in d.names else (idx_i, 'm', addr))
            elif (w & 0x7c000000) == 0x14000000:
                is_bl = bool(w >> 31)
                dst = call_target(loc, w)
                ops.append(w & 0xfc000000)
                if not (not is_bl and dst is not None and (fn <= dst < end)) and dst is not None:
                    refs.append((idx_i, 'cs', d.names[dst]) if dst in d.names else (idx_i, 'c', dst))
                if is_bl:
                    regs = {k: v for k, v in regs.items() if 19 <= k <= 28}
            else:
                if (w & 0xff000010) == 0x54000000:
                    nw = w & 0xff00001f
                elif (w & 0x7e000000) in (0x34000000, 0x36000000):
                    nw = w & 0x7e00001f
                else:
                    nw = w
                ops.append(nw)
        fn_ops[fn] = ops
        fn_refs[fn] = tuple(refs)
        if stores_vptr and fn not in alloc_fns and fn != d2_dtors.get(stores_vptr):
            c2_ctors[stores_vptr].append(fn)

    text_bytes = bytes(b[d.offset(text):d.offset(text) + parts['__TEXT'][3]]) if ts else b''
    return dict(
        vslot_syms=vslot_syms, parts=parts, secs=secs,
        tables=tables, sec_vtables=dict(sec_vtables), meta_vtables=meta_vtables,
        class_sizes={names[m]: sz for m, sz in class_sizes.items() if m in names and sz},
        init_sites=init_sites,
        init_funcs=init_funcs, term_funcs=term_funcs,
        str_globals={k: next(iter(v)) for k, v in str_globals.items() if len(v) == 1},
        cstr_ptrs=cstr_ptrs, const_func_tables=const_func_tables,
        ordered_fns=sorted(fn_ops.keys()), fn_ops=fn_ops, fn_refs=fn_refs,
        pic_leaves=pic_leaves, fn_pic_bytes=fn_pic_bytes, text_bytes=text_bytes,
        c2_ctors=dict(c2_ctors), d2_dtors=d2_dtors, pre_gmc_dtors=pre_gmc_dtors,
    )


def match_pair(L, R, wanted=None):
    """Dynamically compute a 1-to-1 cross-binary address map from kext summary L to R."""
    exl, esl = L['parts'].get('__TEXT_EXEC', (0, 0))[:2]
    exr, esr = R['parts'].get('__TEXT_EXEC', (0, 0))[:2]

    def is_own_exec_l(va):
        return exl <= va < exl + esl

    def is_own_exec_r(va):
        return exr <= va < exr + esr

    mapping = {}
    rev_map = {}
    worklist = deque()
    aligned_done = set()

    def bind(src, dst, why):
        if src is None or dst is None:
            return False
        if src in mapping:
            return mapping[src][0] == dst
        if dst in rev_map:
            return False
        mapping[src] = (dst, why)
        rev_map[dst] = src
        if src in L['fn_ops'] and dst in R['fn_ops'] and (src, dst) not in aligned_done:
            worklist.append((src, dst))
        return True

    def align_vtable_slots(sll, slr, tag_prefix):
        if not sll or not slr:
            return

        def fp(info, va, is_left):
            nm = info['vslot_syms'].get(va)
            if nm:
                return ('sym', nm)
            if is_left and va in mapping:
                return ('mapped', mapping[va][0])
            if not is_left and va in rev_map:
                return ('mapped', va)
            ops = info['fn_ops'].get(va)
            return tuple(ops[:16]) if ops is not None else (va & 0xfff,)

        fpl = [fp(L, x, True) for x in sll]
        fpr = [fp(R, x, False) for x in slr]
        blocks = [blk for blk in SequenceMatcher(None, fpl, fpr, autojunk=False).get_matching_blocks() if blk[2] > 0]
        if len(sll) == len(slr) and (not blocks or all(i == j for i, j, _ in blocks)):
            for k in range(len(sll)):
                if is_own_exec_l(sll[k]) and is_own_exec_r(slr[k]):
                    bind(sll[k], slr[k], tag_prefix + '_exact_len')
        else:
            prev = (0, 0)
            for i, j, n in blocks:
                if n < 2 and not (isinstance(fpl[i], tuple) and fpl[i][:1] in (('sym',), ('mapped',))):
                    continue
                a, b = prev
                start = a if (i - a == j - b) else i
                for k in range(start, i + n):
                    dst = slr[j + k - i]
                    if is_own_exec_l(sll[k]) and is_own_exec_r(dst):
                        bind(sll[k], dst, tag_prefix + '_aligned')
                prev = (i + n, j + n)
            a, b = prev
            if a > 0 and (len(sll) - a) == (len(slr) - b) and (len(sll) - a) <= 12:
                for k in range(a, len(sll)):
                    dst = slr[b + (k - a)]
                    if is_own_exec_l(sll[k]) and is_own_exec_r(dst):
                        bind(sll[k], dst, tag_prefix + '_tail')

    common_classes = sorted(L['tables'].keys() & R['tables'].keys())
    for cname in common_classes:
        ml, vpl, sll, mcl, _ = L['tables'][cname]
        mr, vpr, slr, mcr, _ = R['tables'][cname]
        bind(ml, mr, 'meta')
        if mcl and mcr:
            bind(mcl, mcr, 'metaclass_ptr')
        if vpl and vpr:
            bind(vpl, vpr, 'vptr')
            bind(vpl - 16, vpr - 16, 'vtable')
        if cname in L['d2_dtors'] and cname in R['d2_dtors']:
            bind(L['d2_dtors'][cname], R['d2_dtors'][cname], 'd2_dtor')
        if cname in L['pre_gmc_dtors'] and cname in R['pre_gmc_dtors']:
            bind(L['pre_gmc_dtors'][cname], R['pre_gmc_dtors'][cname], 'd2_pre_gmc')
        elif cname in L['pre_gmc_dtors'] and cname in R['d2_dtors']:
            bind(L['pre_gmc_dtors'][cname], R['d2_dtors'][cname], 'd2_pre_gmc')
        elif cname in L['d2_dtors'] and cname in R['pre_gmc_dtors']:
            bind(L['d2_dtors'][cname], R['pre_gmc_dtors'][cname], 'd2_pre_gmc')
        cl = L['c2_ctors'].get(cname, ())
        cr = R['c2_ctors'].get(cname, ())
        if len(cl) == len(cr) > 0:
            for fl, fr in zip(cl, cr):
                bind(fl, fr, 'c2_ctor')
        if cname in L['meta_vtables'] and cname in R['meta_vtables']:
            mvpl, msll = L['meta_vtables'][cname]
            mvpr, mslr = R['meta_vtables'][cname]
            bind(mvpl, mvpr, 'meta_vptr')
            bind(mvpl - 16, mvpr - 16, 'meta_vtable')
            align_vtable_slots(msll, mslr, 'meta_vslot')
        for neg_top in sorted(L['sec_vtables'].get(cname, {}).keys() & R['sec_vtables'].get(cname, {}).keys()):
            svpl, ssll = L['sec_vtables'][cname][neg_top]
            svpr, sslr = R['sec_vtables'][cname][neg_top]
            bind(svpl, svpr, 'sec_vptr')
            bind(svpl - 16, svpr - 16, 'sec_vtable')
            align_vtable_slots(ssll, sslr, 'sec_vslot')

    for segname in ('__DATA_CONST', '__DATA'):
        l_list = [(va, s) for sn, va, s in L['cstr_ptrs'] if sn == segname]
        r_list = [(va, s) for sn, va, s in R['cstr_ptrs'] if sn == segname]
        l_by_s, r_by_s = defaultdict(list), defaultdict(list)
        for idx, (va, s) in enumerate(l_list):
            l_by_s[s].append((va, l_list[idx-1][1] if idx > 0 else '', l_list[idx+1][1] if idx+1 < len(l_list) else ''))
        for idx, (va, s) in enumerate(r_list):
            r_by_s[s].append((va, r_list[idx-1][1] if idx > 0 else '', r_list[idx+1][1] if idx+1 < len(r_list) else ''))
        for s in sorted(l_by_s.keys() & r_by_s.keys()):
            if len(l_by_s[s]) == 1 and len(r_by_s[s]) == 1:
                bind(l_by_s[s][0][0], r_by_s[s][0][0], 'cstr_global')
            else:
                l_ctx, r_ctx = defaultdict(list), defaultdict(list)
                for va, p, n in l_by_s[s]:
                    l_ctx[(p, n)].append(va)
                for va, p, n in r_by_s[s]:
                    r_ctx[(p, n)].append(va)
                for ctx in sorted(l_ctx.keys() & r_ctx.keys()):
                    if len(l_ctx[ctx]) == 1 and len(r_ctx[ctx]) == 1:
                        bind(l_ctx[ctx][0], r_ctx[ctx][0], 'cstr_global_ctx')

    for k in sorted(L['str_globals'].keys() & R['str_globals'].keys()):
        bind(L['str_globals'][k], R['str_globals'][k], 'string_global')

    cft_l, cft_r = defaultdict(list), defaultdict(list)
    for ctx, fn in L['const_func_tables']:
        cft_l[ctx].append(fn)
    for ctx, fn in R['const_func_tables']:
        cft_r[ctx].append(fn)
    for ctx in cft_l.keys() & cft_r.keys():
        if len(set(cft_l[ctx])) == 1 and len(set(cft_r[ctx])) == 1:
            bind(cft_l[ctx][0], cft_r[ctx][0], 'const_ops_table')

    for cname in common_classes:
        _, vpl, sll, _, _ = L['tables'][cname]
        _, vpr, slr, _, _ = R['tables'][cname]
        align_vtable_slots(sll, slr, 'vslot')

    if len(L['init_funcs']) == len(R['init_funcs']):
        for fl, fr in zip(L['init_funcs'], R['init_funcs']):
            bind(fl, fr, 'mod_init')
    if len(L['term_funcs']) == len(R['term_funcs']):
        for fl, fr in zip(L['term_funcs'], R['term_funcs']):
            bind(fl, fr, 'mod_term')

    def match_text_slices():
        if not wanted:
            return
        ta_l = L['parts'].get('__TEXT', (0, 0))[0]
        tb_l = L['text_bytes']
        tb_r = R['text_bytes']
        if not tb_l or not tb_r:
            return
        ta_r = R['parts']['__TEXT'][0]
        for wva in wanted:
            if wva not in mapping and ta_l <= wva <= ta_l + len(tb_l) - 24:
                chunk = tb_l[wva - ta_l:wva - ta_l + 24]
                pos = tb_r.find(chunk)
                if pos >= 0 and tb_r.find(chunk, pos + 1) < 0:
                    mapping[wva] = (ta_r + pos, 'text_const_slice')

    match_text_slices()
    if wanted and wanted <= mapping.keys():
        return mapping

    def owns_va(info, va):
        for sn in ('__TEXT', '__TEXT_EXEC', '__DATA_CONST', '__DATA'):
            if sn in info['parts']:
                a, z = info['parts'][sn][:2]
                if a <= va < a + z:
                    return sn
        return None

    def feat_list(info, fn, is_left):
        res = []
        for _, kind, val in info['fn_refs'][fn]:
            if kind == 's' or len(kind) == 2:
                res.append((kind, val))
            elif is_left and val in mapping:
                res.append((kind + 'r', mapping[val][0]))
            elif not is_left and val in rev_map:
                res.append((kind + 'r', val))
        return tuple(res)

    def drain_worklist(why_label):
        added = 0
        while worklist:
            votes = defaultdict(Counter)
            rev_votes = defaultdict(Counter)
            while worklist:
                fn_l, fn_r = worklist.popleft()
                if (fn_l, fn_r) in aligned_done:
                    continue
                aligned_done.add((fn_l, fn_r))
                ref_l = {idx_i: (k, v) for idx_i, k, v in L['fn_refs'][fn_l] if len(k) == 1 and k != 's' and idx_i < 1024}
                ref_r = {idx_i: (k, v) for idx_i, k, v in R['fn_refs'][fn_r] if len(k) == 1 and k != 's' and idx_i < 1024}
                if not ref_l or not ref_r:
                    continue
                op_l = L['fn_ops'][fn_l][:1024]
                op_r = R['fn_ops'][fn_r][:1024]
                use_junk = len(op_l) > 350 or len(op_r) > 350
                for i, j, n in SequenceMatcher(None, op_l, op_r, autojunk=use_junk).get_matching_blocks():
                    if n < 2 and len(op_l) != len(op_r):
                        continue
                    for k in range(n):
                        rl = ref_l.get(i + k)
                        if not rl:
                            continue
                        rr = ref_r.get(j + k)
                        if not rr:
                            continue
                        kl, tl = rl
                        kr, tr = rr
                        if kl == kr and tl not in mapping and tr not in rev_map:
                            seg_l, seg_r = owns_va(L, tl), owns_va(R, tr)
                            if seg_l and seg_l == seg_r:
                                votes[tl][tr] += 1
                                rev_votes[tr][tl] += 1
            for tl, ctr in votes.items():
                if len(ctr) == 1:
                    tr, _ = next(iter(ctr.items()))
                    if len(rev_votes[tr]) == 1:
                        if bind(tl, tr, why_label):
                            added += 1
        return added

    for _ in range(6):
        added = drain_worklist('prop')
        if wanted and wanted <= mapping.keys():
            return mapping
        sig_l, sig_r = defaultdict(list), defaultdict(list)
        str_l, str_r = defaultdict(list), defaultdict(list)
        for fn in L['ordered_fns']:
            if fn in mapping:
                continue
            ops_b = L['fn_ops'][fn].tobytes()
            n_insns = len(L['fn_ops'][fn])
            feats = feat_list(L, fn, True)
            has_unmapped_ref = bool(L['fn_refs'][fn]) and not feats
            if feats or (n_insns >= 2 and not has_unmapped_ref) or n_insns >= 4:
                sig_l[(ops_b, feats)].append(fn)
                if feats:
                    sig_l[('fo', feats, n_insns >= 4)].append(fn)
            strs = tuple(f[1] for f in feats if f[0] == 's')
            if strs:
                str_l[('sf', strs, feats)].append(fn)
                str_l[('so', strs)].append(fn)
        for fn in R['ordered_fns']:
            if fn in rev_map:
                continue
            ops_b = R['fn_ops'][fn].tobytes()
            n_insns = len(R['fn_ops'][fn])
            feats = feat_list(R, fn, False)
            has_unmapped_ref = bool(R['fn_refs'][fn]) and not feats
            if feats or (n_insns >= 2 and not has_unmapped_ref) or n_insns >= 4:
                sig_r[(ops_b, feats)].append(fn)
                if feats:
                    sig_r[('fo', feats, n_insns >= 4)].append(fn)
            strs = tuple(f[1] for f in feats if f[0] == 's')
            if strs:
                str_r[('sf', strs, feats)].append(fn)
                str_r[('so', strs)].append(fn)

        for k in sig_l.keys() & sig_r.keys():
            if len(sig_l[k]) == 1 and len(sig_r[k]) == 1:
                if bind(sig_l[k][0], sig_r[k][0], 'fn_sig'):
                    added += 1
        for k in str_l.keys() & str_r.keys():
            if len(str_l[k]) == 1 and len(str_r[k]) == 1:
                if bind(str_l[k][0], str_r[k][0], 'fn_str'):
                    added += 1
        if (wanted and wanted <= mapping.keys()) or (not added and not worklist):
            break

    if wanted and wanted <= mapping.keys():
        return mapping

    idx_r = {fn: idx for idx, fn in enumerate(R['ordered_fns'])}
    for _ in range(6):
        anchors = [(il, idx_r[mapping[fl][0]]) for il, fl in enumerate(L['ordered_fns'])
                   if fl in mapping and mapping[fl][0] in idx_r]
        mono = longest_increasing_pairs(anchors)
        intervals = []
        if mono:
            if mono[0][0] <= 40 and mono[0][1] <= 40:
                intervals.append((-1, -1, mono[0][0], mono[0][1], False))
            for (al, ar), (bl, br) in zip(mono, mono[1:]):
                if 0 < (bl - al - 1) <= 80 and 0 <= (br - ar - 1) <= 80:
                    intervals.append((al, ar, bl, br, True))
            if (len(L['ordered_fns']) - 1 - mono[-1][0]) <= 40 and (len(R['ordered_fns']) - 1 - mono[-1][1]) <= 40:
                intervals.append((mono[-1][0], mono[-1][1], len(L['ordered_fns']), len(R['ordered_fns']), False))
        elif len(L['ordered_fns']) <= 80 and len(R['ordered_fns']) <= 80:
            intervals.append((-1, -1, len(L['ordered_fns']), len(R['ordered_fns']), False))

        win_added = 0
        for al, ar, bl, br, both_bounded in intervals:
            rem_l = [L['ordered_fns'][i] for i in range(al + 1, bl) if L['ordered_fns'][i] not in mapping]
            rem_r = [R['ordered_fns'][j] for j in range(ar + 1, br) if R['ordered_fns'][j] not in rev_map]
            if both_bounded and rem_l and not rem_r and ar >= 0 and len(rem_l) == 1:
                fn_al = L['ordered_fns'][al]
                fn_ar = R['ordered_fns'][ar]
                fn_l = rem_l[0]
                ops_ar = R['fn_ops'][fn_ar]
                ops_l = L['fn_ops'][fn_l]
                len_al = len(L['fn_ops'][fn_al])
                if len(ops_ar) >= len(ops_l) + max(1, len_al - 6):
                    est = len(ops_ar) - len(ops_l)
                    best_split = None
                    best_sc = 0.0
                    for sp_idx in range(max(1, est - 6), min(len(ops_ar), est + 7)):
                        prev_op = ops_ar[sp_idx - 1]
                        if prev_op in (0xd65f03c0, 0x14000000, 0x94000000) or (prev_op & 0xfffffc1f) == 0xd61f0000 or (prev_op & 0xffe0001f) == 0xd4200000:
                            tail_sk = [op >> 21 for op in ops_ar[sp_idx:]]
                            want_sk = [op >> 21 for op in ops_l]
                            sc = SequenceMatcher(None, want_sk, tail_sk, autojunk=False).ratio()
                            if sc > best_sc:
                                best_sc = sc
                                best_split = sp_idx
                    if best_split is not None and best_sc >= 0.70:
                        cand_va = fn_ar + 4 * best_split
                        if cand_va not in rev_map:
                            mapping[fn_l] = (cand_va, 'tu_tail_split')
                            rev_map[cand_va] = fn_l
                            win_added += 1
                continue
            if not rem_l or not rem_r:
                continue
            if both_bounded and len(rem_l) == 1 and len(rem_r) == 1 and (bl - al == 2) and (br - ar == 2):
                if bind(rem_l[0], rem_r[0], 'tu_sandwich_1to1'):
                    win_added += 1
                    continue
            w_sig_l, w_sig_r = defaultdict(list), defaultdict(list)
            for fn in rem_l:
                ops_b = L['fn_ops'][fn].tobytes()
                feats = feat_list(L, fn, True)
                w_sig_l[(ops_b, feats)].append(fn)
                if feats:
                    w_sig_l[('f', feats)].append(fn)
            for fn in rem_r:
                ops_b = R['fn_ops'][fn].tobytes()
                feats = feat_list(R, fn, False)
                w_sig_r[(ops_b, feats)].append(fn)
                if feats:
                    w_sig_r[('f', feats)].append(fn)
            for k in w_sig_l.keys() & w_sig_r.keys():
                if len(w_sig_l[k]) == len(w_sig_r[k]) and 1 <= len(w_sig_l[k]) <= 3 and (len(w_sig_l[k]) == 1 or both_bounded):
                    for fl, fr in zip(w_sig_l[k], w_sig_r[k]):
                        if bind(fl, fr, 'tu_window_exact'):
                            win_added += 1

            rem_l = [fn for fn in rem_l if fn not in mapping]
            rem_r = [fn for fn in rem_r if fn not in rev_map]
            if not rem_l or not rem_r or len(rem_l) * len(rem_r) > 900:
                continue

            if len(rem_l) == len(rem_r) <= (8 if both_bounded else 4):
                skels_ok = True
                for fl, fr in zip(rem_l, rem_r):
                    sk_l = [op >> 21 for op in L['fn_ops'][fl][:128]]
                    sk_r = [op >> 21 for op in R['fn_ops'][fr][:128]]
                    if SequenceMatcher(None, sk_l, sk_r, autojunk=False).ratio() < (0.25 if both_bounded else 0.45):
                        skels_ok = False
                        break
                if skels_ok:
                    for fl, fr in zip(rem_l, rem_r):
                        if bind(fl, fr, 'tu_window_ordered'):
                            win_added += 1
                    continue

            scores = {}
            nl, nr = len(rem_l), len(rem_r)
            for pi, fl in enumerate(rem_l):
                opl = list(L['fn_ops'][fl][:600])
                skl = [op >> 21 for op in opl]
                ftl = list(feat_list(L, fl, True))
                for pj, fr in enumerate(rem_r):
                    opr = list(R['fn_ops'][fr][:600])
                    ftr = list(feat_list(R, fr, False))
                    r_exact = SequenceMatcher(None, opl + ftl, opr + ftr, autojunk=True).ratio()
                    if r_exact < 0.68 and nl * nr <= 64:
                        skr = [op >> 21 for op in opr]
                        r_skel = SequenceMatcher(None, skl + ftl, skr + ftr, autojunk=True).ratio()
                    else:
                        r_skel = r_exact
                    pos_bonus = 0.005 * (1.0 - abs((pi + 0.5) / nl - (pj + 0.5) / nr))
                    scores[(fl, fr)] = max(r_exact, 0.92 * r_skel) + pos_bonus
            cand_pairs = []
            r_pos = {fr: pj for pj, fr in enumerate(rem_r)}
            for pi, fl in enumerate(rem_l):
                best_r = max(rem_r, key=lambda fr: scores[(fl, fr)])
                best_l = max(rem_l, key=lambda x: scores[(x, best_r)])
                sc = scores[(fl, best_r)]
                second_r = max((scores[(fl, fr)] for fr in rem_r if fr != best_r), default=0.0)
                dominant_bounded = both_bounded and sc >= 0.30 and sc >= 2.5 * max(second_r, 0.01) and (sc - second_r) >= 0.18
                min_thresh = 0.42 if (len(rem_l) == 1 and len(rem_r) == 1) else (0.55 if sc - second_r >= 0.10 else 0.68)
                if best_l == fl and (sc >= min_thresh or dominant_bounded):
                    cand_pairs.append((pi, r_pos[best_r]))
            for pi, pj in longest_increasing_pairs(cand_pairs):
                if bind(rem_l[pi], rem_r[pj], 'tu_window_sim'):
                    win_added += 1
        win_added += drain_worklist('prop_win')
        if (wanted and wanted <= mapping.keys()) or not win_added:
            break

    for fn in L['ordered_fns']:
        if fn in mapping:
            continue
        ops = L['fn_ops'][fn]
        refs = L['fn_refs'][fn]
        if len(ops) == 1 and len(refs) == 1 and refs[0][1] == 'c' and refs[0][2] in mapping:
            mapping[fn] = (mapping[refs[0][2]][0], 'alias_b_thunk')
            continue
        raw_bytes = L['fn_pic_bytes'].get(fn)
        if raw_bytes and raw_bytes in R['pic_leaves']:
            mapping[fn] = (R['pic_leaves'][raw_bytes], 'icf_pic_leaf')

    # Semantic match for indexed stride-0x60 plane field setters (e.g. IOSurface plane setters
    # where clang 16 emitted add #0x30 + mov #0x60 + umull while clang 26 emitted add-shift + lsl #5).
    def plane_setter_key(ops):
        if len(ops) not in (7, 8, 9):
            return None
        if ops[0] != 0x7100083f or (ops[1] & 0xff00001f) != 0x54000008 or ops[2] != 0xf9400008:
            return None
        if ops[-1] != 0xd65f03c0 or (ops[-2] & 0xffc0001f) != 0xb9000002:
            return None
        str_off = ((ops[-2] >> 10) & 0xfff) * 4
        mid = tuple(ops[3:-2])
        if mid == (0x91000108, 0x52800c09, 0x9ba97c29, 0x8b09010a):
            return 0x30 + str_off
        if mid == (0x0b010429, 0x531b6929, 0x8b090108):
            return str_off
        if len(mid) == 2 and mid[0] == 0x52800c09 and (mid[1] & 0xffe0fc00) == 0x9ba00000:
            return str_off
        return None

    r_plane = {}
    for fn in R['ordered_fns']:
        k = plane_setter_key(R['fn_ops'][fn])
        if k is not None:
            r_plane.setdefault(k, []).append(fn)
    for fn in L['ordered_fns']:
        if fn in mapping:
            continue
        k = plane_setter_key(L['fn_ops'][fn])
        if k is not None and len(r_plane.get(k, ())) == 1:
            bind(fn, r_plane[k][0], 'plane_setter_semantic')

    return mapping


def discover_button_plan(base_syms, base_b, base_offset_fn, sputv, hidtv, armtv, spu18, hid18, arm18, exec_vm, const_vm):
    """Derive all AppleSPUButtonDriver -> AppleSPUALSSealionAccessoryDriver ABI links dynamically."""
    mp_spu = match_pair(spu18, sputv)
    mp_hid = match_pair(hid18, hidtv)
    mp_arm = match_pair(arm18, armtv)

    p_meta, p_vptr, p_slots, _, _ = sputv['tables']['AppleSPUHIDDriver']
    s_meta, s_vptr, s_slots, _, _ = sputv['tables']['AppleSPUALSSealionAccessoryDriver']
    p_size = sputv['class_sizes']['AppleSPUHIDDriver']
    s_size = sputv['class_sizes']['AppleSPUALSSealionAccessoryDriver']
    check(len(p_slots) == 237 and len(s_slots) == 238, 'unexpected AppleSPU vtable slot counts')
    check(s_size >= p_size + 8, 'insufficient Sealion instance size for button state pointer')

    # Extract IOCommandGate field offset dynamically from tvos26 AppleSPUHIDDriver::setProperties (slot 44)
    set_props_va = p_slots[44]
    sp_off = base_offset_fn(set_props_va)
    gate_offset = None
    for k in range(24):
        w0, w1, w2, w3 = struct.unpack_from('<4I', base_b, sp_off + 4*k)
        # ldr x0, [x_this, #gate_off]; ...; ldr x8, [x0]; ldr x8, [x8, #0xe8]
        if (w0 & 0xffc0001f) == 0xf9400000:
            for m in range(1, 5):
                um, = struct.unpack_from('<I', base_b, sp_off + 4*(k + m))
                if (um & 0xffc003e0) == 0xf9400100 and ((um >> 10) & 0xfff) * 8 == 0xe8:
                    gate_offset = ((w0 >> 10) & 0xfff) * 8
                    break
        if gate_offset is not None:
            break
    check(gate_offset is not None, 'failed to extract IOCommandGate offset from AppleSPUHIDDriver::setProperties')

    btn18_slots = spu18['tables']['AppleSPUButtonDriver'][2]
    check(len(btn18_slots) == 238, 'unexpected 18.7.13 AppleSPUButtonDriver slot count')

    hid_ex, hid_es = hid18['parts']['__TEXT_EXEC'][:2]
    arm_ex, arm_es = arm18['parts']['__TEXT_EXEC'][:2]
    spu_ex, spu_es = spu18['parts']['__TEXT_EXEC'][:2]

    def unique_callee(fn18, lo, hi, mp_table):
        cands = sorted({mp_table[v][0] for _, k, v in spu18['fn_refs'][fn18]
                        if k == 'c' and isinstance(v, int) and lo <= v < hi and v in mp_table})
        check(len(cands) == 1, 'ambiguous button callee in %#x: %s' % (fn18, cands))
        return cands[0]

    fn_hid_report = unique_callee(btn18_slots[231], hid_ex, hid_ex + hid_es, mp_hid)
    fn_ev_biometric = unique_callee(btn18_slots[204], hid_ex, hid_ex + hid_es, mp_hid)
    fn_ev_key_press = unique_callee(btn18_slots[213], hid_ex, hid_ex + hid_es, mp_hid)
    fn_ev_key = unique_callee(btn18_slots[201], hid_ex, hid_ex + hid_es, mp_hid)
    fn_ev_with_type = unique_callee(btn18_slots[237], hid_ex, hid_ex + hid_es, mp_hid)
    fn_reg_parent = unique_callee(btn18_slots[168], arm_ex, arm_ex + arm_es, mp_arm)

    cb_maggie = [v for _, k, v in spu18['fn_refs'][btn18_slots[168]] if k == 'a' and spu_ex <= v < spu_ex + spu_es]
    check(len(cb_maggie) == 1, 'expected unique maggie notification callback')
    fn_spu_set_async = unique_callee(cb_maggie[0], spu_ex, spu_ex + spu_es, mp_spu)

    cb_config = [v for _, k, v in spu18['fn_refs'][btn18_slots[44]] if k == 'a' and spu_ex <= v < spu_ex + spu_es]
    check(len(cb_config) == 1, 'expected unique gated config callback')
    spu_near = sorted({mp_spu[v][0] for _, k, v in spu18['fn_refs'][cb_config[0]]
                       if k == 'c' and isinstance(v, int) and spu_ex <= v < spu_ex + spu_es
                       and v in mp_spu and abs(mp_spu[v][0] - fn_spu_set_async) < 0x400
                       and mp_spu[v][0] != fn_spu_set_async})
    check(len(spu_near) == 1, 'expected unique spuSet sibling near spuSetAsync: %s' % (spu_near,))
    fn_spu_set = spu_near[0]

    s_call_cands = [va for (_, s0, s1), va in armtv['str_globals'].items()
                    if 'callAppleARMFunction' in (s0, s1)]
    check(len(s_call_cands) == 1, 'expected unique callAppleARMFunction OSSymbol global')
    s_call_func = s_call_cands[0]

    sealion_init = sputv['init_sites']['AppleSPUALSSealionAccessoryDriver']
    check(len(sealion_init['name_pcs']) == 2 and len(sealion_init['super_pcs']) == 2,
          'unexpected Sealion __mod_init_func ADRP/ADD layout')
    check(p_size == 0x218 and gate_offset == 0xe0,
          'unexpected AppleSPUHIDDriver state/gate offsets (%#x, %#x) for ygr_spu_button.c' % (p_size, gate_offset))

    # 28 KASLR-slid pointer fields in exact ABI order:
    abi_ptrs = [
        p_vptr,
        hidtv['tables']['IOHIDInterface'][0],
        hidtv['tables']['IOHIDElement'][0],
        sputv['tables']['AppleSPUInterface'][0],
        base_syms['__ZN6OSData10gMetaClassE'],
        base_syms['__ZN12OSDictionary10gMetaClassE'],
        base_syms['__ZN8OSNumber10gMetaClassE'],
        base_syms['__ZN7OSArray10gMetaClassE'],
        base_syms['__ZN9OSBoolean10gMetaClassE'],
        base_syms['_gIOFirstPublishNotification'],
        s_call_func,
        base_syms['__ZN15OSMetaClassBase12safeMetaCastEPKS_PK11OSMetaClass'],
        base_syms['_IOMallocZero'],
        base_syms['_IOFree'],
        base_syms['__ZN7OSArray12withCapacityEj'],
        base_syms['_IOLog'],
        base_syms['_mach_absolute_time'],
        base_syms['_absolutetime_to_nanoseconds'],
        base_syms['__ZN9IOService15serviceMatchingEPKcP12OSDictionary'],
        base_syms['__ZN9IOService23addMatchingNotificationEPK8OSSymbolP12OSDictionaryPFbPvS5_PS_P10IONotifierES5_S5_i'],
        fn_reg_parent,
        fn_spu_set,
        fn_spu_set_async,
        fn_hid_report,
        fn_ev_biometric,
        fn_ev_key,
        fn_ev_key_press,
        fn_ev_with_type,
    ]

    return dict(
        classes=dict(
            AppleSPUHIDDriver=dict(meta=p_meta, vptr=p_vptr, slots=len(p_slots), size=p_size),
            AppleSPUALSSealionAccessoryDriver=dict(meta=s_meta, vptr=s_vptr, slots=len(s_slots), size=s_size),
        ),
        exec_vm=exec_vm,
        const_vm=const_vm,
        state_offset=p_size,
        gate_offset=gate_offset,
        abi_ptrs=abi_ptrs,
        sealion_init=dict(
            name_pcs=list(sealion_init['name_pcs']),
            super_pcs=list(sealion_init['super_pcs']),
        ),
        parent_slots=list(p_slots),
        sealion_slots_keep={0: s_slots[0], 1: s_slots[1], 7: s_slots[7]},
        override_slots={
            '14': '_ygr_spu_free',
            '44': '_ygr_spu_set_properties',
            '117': '_ygr_spu_call_platform_fn',
            '155': '_ygr_spu_power_noop',
            '168': '_ygr_spu_handle_start',
            '169': '_ygr_spu_handle_stop',
            '201': '_ygr_spu_copy_event',
            '204': '_ygr_spu_dispatch_biometric',
            '213': '_ygr_spu_dispatch_key',
            '231': '_ygr_spu_handle_report',
            '237': '_ygr_spu_dispatch_force',
        },
    )

#!/usr/bin/env python3
"""Compute an offline A10/Intel profile and relocation ledger from Apple IM4Ps."""
import bisect
from collections import Counter, defaultdict
from a10_vtable_upgrade_ios26 import estimate_vtable_upgrade_bytes
from iokit26 import (analyze_kext, discover_button_plan, get_code_ptrs,
                     match_pair, owners)
from kc26 import (CachePool, EXT_SEGS, KMOD, LOAD, PAGE, TAGS, UNRESOLVED,
                  align, check, entry, options, report, struct)

# Bundle selection policy only. Never import an address, binary or patch table.
EXCLUDE = set("""
AGXFirmwareKextG9PRTBuddy AGXFirmwareKextRTBuddy AGXG9P AppleBasebandN71
AppleBasebandPCIMAVControl AppleBasebandPCIMAVPDP AppleC26Charger AppleHomerDriver
AppleT8010PCIe AppleT8010PMGR AppleT8010SmartIO BCMWLANFirmware4355.Hashstore
LSKDIOKit LightweightVolumeManager ProvInfoIOKit usb.AppleUSBHostT7000
""".split())
SUPPLEMENT = set("""
AppleALSColorSensor AppleAOPAudio AppleAOPVoiceTrigger AppleAstrisGpioProbe
AppleCS42L83Audio AppleCS46L10Audio AppleD2355Charger AppleDPDisplay AppleHawkingAudio
AppleHighVoltageCharger AppleLockdownMode AppleMAX98357Amp AppleMAX98723Amp ApplePencilDriver
AppleT8011PDMAudio AppleTCA7408GPIOIC AppleUSBMassStorageInterfaceNub ExclavesAudioKext
IISAudioIsolatedStreamECProxy SCSIDeviceSpecifics driverkit.serial usb.cdc.acm usb.serial
""".split())
DROP_FROM_BASE = {
    'com.apple.driver.AppleT8011',
    'com.apple.driver.AppleATV6PMPFirmware',
    'com.apple.driver.AppleMobileDispH9G',
}
REPLACE_FROM_DONOR = {
    'com.apple.driver.AppleANXDPTX',
    'com.apple.iokit.IOMobileGraphicsFamily',
}
# Match 17.7 SEP firmware ABI for Touch ID / biometric stack
PIN_DONOR = {
    'com.apple.driver.AppleBiometricSensor': '17.7.11_j121ap',
    'com.apple.driver.AppleBiometricServices': '17.7.11_j121ap',
    'com.apple.driver.AppleMesaSEPDriver': '17.7.11_j121ap',
    'com.apple.iokit.AppleSEPGenericTransfer': '17.7.11_j121ap',
    'com.apple.iokit.IOBiometricFamily': '17.7.11_j121ap',
}
PREFIX = 'com.apple.driver.'


def extract_ios26_sandbox_blobs(raw_dir):
    """Dynamically locate and extract the two iOS 26.7.5 compiled Seatbelt policy blobs from kernelcache_26.7.5.im4p."""
    from kc26 import unpack
    k26_path = raw_dir / 'kernelcache_26.7.5.im4p'
    check(k26_path.is_file(), f'missing {k26_path}')
    k26 = unpack(k26_path.read_bytes())[0]
    if k26[:4] == b'\xca\xfe\xba\xbe':
        fo, fsz = struct.unpack_from('>II', k26, 16)
        k26 = k26[fo:fo + fsz]
    nc = struct.unpack_from('<I', k26, 16)[0]
    off = 32
    sb_fo = None
    for _ in range(nc):
        cmd, csz = struct.unpack_from('<II', k26, off)
        if cmd == 0x80000035:
            _, fo, str_off = struct.unpack_from('<QQI', k26, off + 8)
            eid = k26[off + str_off:off + csz].split(b'\x00', 1)[0].decode()
            if eid == 'com.apple.security.sandbox':
                sb_fo = fo
                break
        off += csz
    check(sb_fo is not None, 'com.apple.security.sandbox not found in kernelcache_26.7.5.im4p')
    knc = struct.unpack_from('<I', k26, sb_fo + 16)[0]
    koff = sb_fo + 32
    secs = {}
    for _ in range(knc):
        cmd, csz = struct.unpack_from('<II', k26, koff)
        if cmd == 0x19:
            sn = k26[koff + 8:koff + 24].split(b'\x00', 1)[0].decode()
            nsects = struct.unpack_from('<I', k26, koff + 64)[0]
            soff = koff + 72
            for _ in range(nsects):
                secn = k26[soff:soff + 16].split(b'\x00', 1)[0].decode()
                sv, ss, sfo = struct.unpack_from('<QQI', k26, soff + 32)
                secs[f'{sn}.{secn}'] = (sv, ss, sfo)
                soff += 80
        koff += csz
    t_vm, t_sz, t_fo = secs['__TEXT_EXEC.__text']
    c_vm, c_sz, c_fo = secs['__TEXT.__const']
    blobs = []
    for i in range(0, t_sz - 40, 4):
        w0, w1 = struct.unpack_from('<2I', k26, t_fo + i)
        if (w0 & 0x9f00001f) == 0x90000002 and (w1 & 0xffc003ff) == 0x91000042:
            pc = t_vm + i
            imm = ((w0 >> 29) & 3) | (((w0 >> 5) & 0x7ffff) << 2)
            if imm & (1 << 20):
                imm -= (1 << 21)
            target = ((pc & ~0xfff) + (imm << 12)) + ((w1 >> 10) & 0xfff)
            if c_vm <= target < c_vm + c_sz:
                for j in range(2, 10):
                    wj0, wj1 = struct.unpack_from('<2I', k26, t_fo + i + j * 4)
                    if (wj0 & 0xffe0001f) == 0x52800003 and (wj1 & 0xffe0001f) == 0x72a00003:
                        length = (((wj1 >> 5) & 0xffff) << 16) | ((wj0 >> 5) & 0xffff)
                        if 0x40000 < length < c_sz:
                            off_c = c_fo + (target - c_vm)
                            blobs.append(bytes(k26[off_c:off_c + length]))
                            break
    check(len(blobs) == 2, f'expected 2 iOS 26 sandbox policy blobs, found {len(blobs)}')
    return blobs[0], blobs[1]


def profile(caches):
    base = caches[TAGS[0]]
    phones = set()
    for t in TAGS[1:3]:
        phones.update(caches[t].info.keys())
    excluded = {bid for bid in phones if bid.removeprefix(PREFIX).removeprefix('com.apple.') in EXCLUDE}
    excluded.add('com.apple.iokit.EncryptedBlockStorage')
    required = (phones - excluded) | {PREFIX+s for s in SUPPLEMENT}
    return sorted(required), sorted(phones-base.info.keys()), sorted(excluded)


def signed(value, bits):
    return value - ((value >> (bits-1)) << bits)


def relative(word, pc):
    if word & 0x1f000000 == 0x10000000:
        imm = signed(((word>>29)&3) | (((word>>5)&0x7ffff)<<2), 21)
        if word >> 31:
            return (pc & -4096)+(imm<<12), 'adrp', 21, 12
        return pc+imm, 'adr', 21, 0
    if word & 0x7c000000 == 0x14000000:
        return pc+4*signed(word & 0x3ffffff, 26), 'branch', 26, 2
    if word & 0x7e000000 == 0x36000000:
        return pc+4*signed((word>>5)&16383, 14), 'test', 14, 2
    if (word & 0xff000010 == 0x54000000 or word & 0x7e000000 == 0x34000000 or
            word & 0x3b000000 == 0x18000000):
        return pc+4*signed((word>>5)&0x7ffff, 19), 'literal_or_cond', 19, 2
    return None


def encode(word, pc, dst, kind, bits, shift):
    delta = dst-(pc & -4096 if kind == 'adrp' else pc)
    imm = delta >> shift
    if imm << shift != delta or not -(1<<(bits-1)) <= imm < (1<<(bits-1)):
        return None
    imm &= (1<<bits)-1
    if bits == 21:
        return (word & 0x9f00001f) | ((imm&3)<<29) | ((imm>>2)<<5)
    pos = 0 if bits == 26 else 5
    return (word & ~(((1<<bits)-1)<<pos)) | (imm<<pos)


def layout(caches, required, sb_sizes=(0, 0)):
    """Assign each grafted segment into strict W^X outer pools (__EXT_TEXT/EXEC/CONST/DATA)."""
    base = caches[TAGS[0]]
    start = base.seg['__PRELINK_INFO'][0]
    additions = sorted((set(required) - base.info.keys()) | REPLACE_FROM_DONOR)

    # Stream donor tags once to record candidate availability and donor segment geometry.
    avail = defaultdict(list)
    geom = {}
    for tag in TAGS[1:-1]:
        d = caches[tag]
        if d.cpu != base.cpu:
            continue
        for bid in additions:
            if bid in d.info:
                avail[bid].append(tag)
                if LOAD in d.info[bid]:
                    parts = d.parts(bid)
                    check(all(not z or name in ('__TEXT', '__TEXT_EXEC', '__DATA_CONST', '__DATA')
                              for name, (_, z, *_) in parts.items()),
                          'unsupported donor segment ' + bid)
                    geom[(tag, bid)] = {name: parts[name][:4]
                                        for name in ('__TEXT', '__TEXT_EXEC', '__DATA_CONST', '__DATA')
                                        if name in parts}
                else:
                    geom[(tag, bid)] = {}

    entries = []
    for bid in additions:
        choices = avail[bid]
        check(choices, 'no arm64 donor for ' + bid)
        pinned = PIN_DONOR.get(bid)
        tag = pinned if (pinned and pinned in choices) else choices[-1]
        entries.append(dict(bundle_id=bid, donor=tag, candidates=choices, segments={}, _geom=geom[(tag, bid)]))

    cursor = start
    staging = {}
    btn_exec_vm = 0
    btn_const_vm = 0
    sb_plan = {}
    vt_const_sz, vt_exec_sz = estimate_vtable_upgrade_bytes()
    vt_exec_vm = 0
    vt_const_vm = 0
    for ext_name, inner_name, prot in EXT_SEGS:
        pool_start = cursor
        for obj in entries:
            g = obj['_geom']
            if inner_name not in g:
                continue
            a, z, _, n = g[inner_name]
            check(n <= z, 'bad donor size ' + obj['bundle_id'])
            new = cursor + (a & 4095)
            obj['segments'][inner_name] = [a, z, new, n]
            cursor = align(new + z)
        if inner_name == '__TEXT_EXEC':
            btn_exec_vm = cursor
            cursor += PAGE
            vt_exec_vm = cursor
            cursor = align(cursor + vt_exec_sz)
        elif inner_name == '__DATA_CONST':
            btn_const_vm = cursor
            cursor += PAGE
            if sb_sizes[0] and sb_sizes[1]:
                sb1_vm = cursor
                cursor = align(cursor + sb_sizes[0])
                sb2_vm = cursor
                cursor = align(cursor + sb_sizes[1])
                sb_plan = dict(sb1_vm=sb1_vm, sb1_size=sb_sizes[0], sb2_vm=sb2_vm, sb2_size=sb_sizes[1])
            vt_const_vm = cursor
            cursor = align(cursor + vt_const_sz)
        staging[ext_name] = [pool_start, cursor - pool_start, prot]

    vt_plan = dict(
        vtable_pool_vm=vt_const_vm,
        vtable_pool_size=vt_const_sz,
        shim_exec_vm=vt_exec_vm,
        shim_exec_size=vt_exec_sz,
    )
    for obj in entries:
        del obj['_geom']
    return entries, start, cursor - start, staging, btn_exec_vm, btn_const_vm, sb_plan, vt_plan


def analyze(obj, d, base, entries):
    bid = obj['bundle_id']
    own = list(obj['segments'].values())
    spans = sorted(s for e in entries if e['donor'] == obj['donor'] for s in e['segments'].values())
    starts = [s[0] for s in spans]
    counts = Counter()
    patches, gaps, slides = [], [], []
    symbols = {}

    def resolve(addr):
        i = bisect.bisect_right(starts, addr) - 1
        if i >= 0:
            a, z, new, _ = spans[i]
            if addr < a + z:
                return new + addr - a, 'graft'
        for delta in (0, 16):
            sym = d.names.get(addr - delta)
            if sym and sym in base.syms and (not delta or sym.startswith('__ZTV')):
                symbols[hex(addr)] = [sym, delta, base.syms[sym] + delta]
                return base.syms[sym] + delta, 'vtable' if sym.startswith('__ZTV') else 'symbol'
        return None, d.names.get(addr, 'unnamed')

    for name, (a, z, new, n) in obj['segments'].items():
        f = d.offset(a)
        locs = set(d.slides[bisect.bisect_left(d.slides, a):bisect.bisect_left(d.slides, a + n)])
        if name in ('__DATA', '__DATA_CONST'):
            for i, (val,) in enumerate(struct.iter_unpack('<Q', d.b[f:f + (n//8)*8])):
                if 0xfffffff000000000 <= val < 0xfffffff100000000:
                    locs.add(a + i*8)
        for loc in sorted(locs):
            old, = struct.unpack_from('<Q', d.b, f + loc - a)
            target, why = resolve(old)
            site = new + loc - a
            if target is None:
                gaps.append([site, 'ptr', old, why])
            else:
                patches.append([site, 8, old, target])
                slides.append(site)
                counts[why] += 1
        if name != '__TEXT_EXEC':
            continue
        for i, (word,) in enumerate(struct.iter_unpack('<I', d.b[f:f + (n//4)*4])):
            pc = a + i*4
            rel = relative(word, pc)
            if not rel:
                continue
            addr, kind, bits, shift = rel
            if kind == 'adrp':
                pages = {(v & -4096) + addr - (lo & -4096) for lo, size, v, _ in own
                         if lo & -4096 <= addr < lo + size}
                target = next(iter(pages)) if len(pages) == 1 else None
                why = 'ambiguous page' if pages else 'external page'
            else:
                if a <= addr < a + z:
                    continue
                target, why = resolve(addr)
            site = new + i*4
            val = None if target is None else encode(word, site, target, kind, bits, shift)
            if val is None:
                gaps.append([site, kind, addr, why if target is None else 'range'])
            elif val != word:
                patches.append([site, 4, word, val])
                counts[kind] += 1
    if own:
        km = int(d.info[bid].get(KMOD, '0'), 0)
        obj['kmod'] = resolve(km)[0] if km else 0
        check(obj['kmod'] is not None, 'unmapped kmod ' + bid)
    obj.update(patches=patches, unresolved=gaps, slides=slides, counts=dict(counts), symbols=symbols)


def recover(caches, entries, btn_exec_vm, btn_const_vm):
    """Resolve all cross-kext pointers streaming one donor kernelcache at a time."""
    base = caches[TAGS[0]]
    base_ptrs = get_code_ptrs(base)
    by_id = {e['bundle_id']: e for e in entries}

    # First pass grouped by donor: run intra-donor/symbol analysis and record unresolved owner spans.
    by_donor = defaultdict(list)
    for obj in entries:
        by_donor[obj['donor']].append(obj)

    needed_owners = defaultdict(set)  # cache_tag -> {owner_bid}
    donor_spans = {}
    for tag in sorted(by_donor.keys()):
        d = caches[tag]
        spans = owners(d)
        starts = [lo for lo, *_ in spans]
        donor_spans[tag] = (spans, starts)
        for obj in by_donor[tag]:
            analyze(obj, d, base, entries)
            for _, kind, old, _ in obj['unresolved']:
                j = bisect.bisect_right(starts, old) - 1
                if kind == 'ptr' and j >= 0 and old < spans[j][1]:
                    obid = spans[j][2]
                    needed_owners[tag].add(obid)
                    if obid in by_id and by_id[obid]['segments']:
                        needed_owners[by_id[obid]['donor']].add(obid)
                    elif obid in base.info and LOAD in base.info[obid]:
                        needed_owners[TAGS[0]].add(obid)
                    # Optional intermediate bridge summaries in 18.7.13 / 16.6_d20
                    needed_owners['18.7.13'].add(obid)
                    if tag == '15.8.8_d101ap':
                        needed_owners['16.6_d20'].add(obid)

    for b_bid in (PREFIX + 'AppleSPU', 'com.apple.iokit.IOHIDFamily', PREFIX + 'AppleARMPlatform'):
        needed_owners[TAGS[0]].add(b_bid)
        needed_owners['18.7.13'].add(b_bid)

    dest_summaries = {}
    for bid in sorted(needed_owners[TAGS[0]]):
        if bid in base.info and LOAD in base.info[bid]:
            dest_summaries[(TAGS[0], bid)] = analyze_kext(base, base_ptrs, bid)

    for mid_tag in ('18.7.13', '16.6_d20'):
        if not needed_owners[mid_tag]:
            continue
        md = caches[mid_tag]
        mptrs = get_code_ptrs(md)
        for bid in sorted(needed_owners[mid_tag]):
            if bid in md.info and LOAD in md.info[bid]:
                dest_summaries[(mid_tag, bid)] = analyze_kext(md, mptrs, bid)

    button = discover_button_plan(
        base.syms, base.b, base.offset,
        dest_summaries[(TAGS[0], PREFIX + 'AppleSPU')],
        dest_summaries[(TAGS[0], 'com.apple.iokit.IOHIDFamily')],
        dest_summaries[(TAGS[0], PREFIX + 'AppleARMPlatform')],
        dest_summaries[('18.7.13', PREFIX + 'AppleSPU')],
        dest_summaries[('18.7.13', 'com.apple.iokit.IOHIDFamily')],
        dest_summaries[('18.7.13', PREFIX + 'AppleARMPlatform')],
        btn_exec_vm, btn_const_vm,
    )

    method_totals = Counter()
    for tag in ('18.7.13', '17.7.11_j121ap', '16.6_d20', '15.8.8_d101ap', '15.8.8_d111ap', '17.7_j121ap', '17.7_j171ap'):
        if tag not in by_donor:
            continue
        spans, starts = donor_spans[tag]
        d = None
        d_ptrs = None
        wanted_by_dest = defaultdict(set)
        for obj in by_donor[tag]:
            for _, kind, old, _ in obj['unresolved']:
                j = bisect.bisect_right(starts, old) - 1
                if kind == 'ptr' and j >= 0 and old < spans[j][1]:
                    obid = spans[j][2]
                    if obid in by_id and by_id[obid]['segments']:
                        dtag = by_id[obid]['donor']
                    elif obid in base.info and LOAD in base.info[obid]:
                        dtag = TAGS[0]
                    else:
                        continue
                    wanted_by_dest[(dtag, obid)].add(old)

        resolved_maps = {}
        for (dtag, obid), wanted in sorted(wanted_by_dest.items()):
            if (tag, obid) in dest_summaries:
                L_info = dest_summaries[(tag, obid)]
            else:
                if d is None:
                    d = caches[tag]
                    d_ptrs = get_code_ptrs(d)
                L_info = analyze_kext(d, d_ptrs, obid)
            R_info = dest_summaries[(dtag, obid)]
            mp = match_pair(L_info, R_info, wanted=wanted)
            if not (wanted <= mp.keys()):
                for mid_tag in ('18.7.13', '16.6_d20'):
                    if mid_tag in (tag, dtag) or (mid_tag, obid) not in dest_summaries:
                        continue
                    M_info = dest_summaries[(mid_tag, obid)]
                    mp1 = match_pair(L_info, M_info)
                    mp2 = match_pair(M_info, R_info)
                    for wva in wanted:
                        if wva not in mp and wva in mp1 and mp1[wva][0] in mp2:
                            mp[wva] = (mp2[mp1[wva][0]][0], 'multihop_' + mp1[wva][1])
            if obid in by_id and by_id[obid]['segments']:
                dest_segs = list(by_id[obid]['segments'].values())

                def translate(va, segs=dest_segs):
                    for a, z, v, _ in segs:
                        if a <= va < a + z:
                            return v + va - a
                    return None
            else:
                translate = lambda va: va
            resolved_maps[obid] = {old: (translate(dst), why) for old, (dst, why) in mp.items()
                                   if translate(dst) is not None}

        for obj in by_donor[tag]:
            remaining = []
            obj['iokit'] = {}
            for site, kind, old, why in obj['unresolved']:
                j = bisect.bisect_right(starts, old) - 1
                if kind != 'ptr' or j < 0 or old >= spans[j][1]:
                    remaining.append([site, kind, old, why])
                    continue
                lo, _, obid, sn = spans[j]
                hit = resolved_maps.get(obid, {}).get(old)
                if hit is None:
                    remaining.append([site, kind, old, [obid, sn, old - lo]])
                    continue
                new, how = hit
                obj['iokit'][hex(old)] = [obid, sn, how, new]
                obj['patches'].append([site, 8, old, new])
                obj['slides'].append(site)
                obj['counts']['iokit'] = obj['counts'].get('iokit', 0) + 1
                method_totals[how] += 1
            obj['unresolved'] = remaining

    return button, dict(method_totals)


def generate(caches, raw_dir=None):
    base = caches[TAGS[0]]
    check(base.cpu == (0x100000c, 0) and '25.6.0' in base.version and
          base.version.endswith('_T8010'), 'unexpected tvOS kernel')
    required, missing, excluded = profile(caches)
    sb_sizes = (0, 0)
    if raw_dir is not None:
        sb1, sb2 = extract_ios26_sandbox_blobs(raw_dir)
        sb_sizes = (len(sb1), len(sb2))
    entries, start, size, staging, btn_exec_vm, btn_const_vm, sb_plan, vt_plan = layout(caches, required, sb_sizes=sb_sizes)
    button, methods = recover(caches, entries, btn_exec_vm, btn_const_vm)
    totals = Counter()
    gaps = Counter()
    for obj in entries:
        totals.update(obj['counts'])
        gaps.update(row[1] for row in obj['unresolved'])
    if isinstance(caches, CachePool):
        inventory = caches.inventory()
    else:
        inventory = {t: dict(sha256=d.digest, version=d.version, cpu=list(d.cpu),
                             bundles=sorted(d.info), symbols=len(d.syms), slides=len(d.slides))
                     for t, d in caches.items()}
    return dict(
        button=button,
        sandbox_blobs=sb_plan,
        vtable_upgrade=vt_plan,
        dropped_base=sorted(DROP_FROM_BASE),
        replaced_base=sorted(REPLACE_FROM_DONOR),
        inputs=inventory,
        required=required,
        phone_only=missing,
        excluded=excluded,
        extra_vm=start,
        extra_size=size,
        staging=staging,
        kexts=entries,
        counts=dict(totals),
        resolution_methods=methods,
        gaps=dict(gaps),
    )


def main():
    args = options('analyze')
    caches = CachePool(args.raw_dir)
    plan = generate(caches, raw_dir=args.raw_dir)
    report(args.out, plan)
    unres_sites = []
    by_seg = Counter()
    for obj in plan['kexts']:
        for site, kind, old, why in obj['unresolved']:
            if isinstance(why, list) and len(why) == 3:
                by_seg[why[1]] += 1
            unres_sites.append(dict(
                bundle=obj['bundle_id'],
                donor=obj['donor'],
                kind=kind,
                owner=why,
                site=hex(site),
                source=hex(old),
            ))
    report(UNRESOLVED, dict(by_segment=dict(by_seg), sites=unres_sites))
    print('inputs=%d phone-only=%d required=%d additions=%d extra=%#x' %
          (len(TAGS), len(plan['phone_only']), len(plan['required']), len(plan['kexts']), plan['extra_size']))
    print('relocations', plan['counts'], 'unresolved', plan['gaps'])
    print('dynamic methods', plan['resolution_methods'])
    print(args.out)
    if plan['gaps']:
        raise SystemExit(2)


if __name__ == '__main__':
    entry(main)

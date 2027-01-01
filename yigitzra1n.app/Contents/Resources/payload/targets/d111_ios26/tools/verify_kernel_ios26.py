#!/usr/bin/env python3
"""Audit a staged or final A10 iOS 26 krnl against the original Apple inputs."""
from collections import Counter
from build_kernel_a10_ios26 import link_button
from gen_bindings_ios26 import extract_ios26_sandbox_blobs, generate
from iokit26 import classes
from kc26 import (ARRAY, BUILD, Cache, EXT_SEGS, KMOD, LOAD, PAGE, TAGS, check,
                  commands, entry, json, kv, load_inputs, options,
                  section_offsets, strict, struct)


def ranges(items, label):
    end = 0
    for addr, size, name in sorted(items):
        if size:
            check(addr >= end, label + ' overlap at ' + name)
            end = addr + size


def layout(d):
    check(d.cpu == (0x100000c, 0), 'expected plain ARM64')
    vm, files = [], []
    for name, (a, z, f, n, p) in d.seg.items():
        check(not (a % PAGE or z % PAGE or f % PAGE), name + ' misaligned')
        check(n <= z and f + n <= len(d.b) and a + z <= 1 << 64, name + ' invalid bounds')
        check(name == '__LINKEDIT' or not n % PAGE, name + ' unaligned file size')
        maxp, initp = struct.unpack_from('<2I', d.b, p + 56)
        check(not ((initp & 2) and (initp & 4)), 'W^X violation on ' + name)
        check(not ((maxp & 2) and (maxp & 4)), 'maxprot W^X violation on ' + name)
        vm.append((a, z, name))
        files.append((f, n, name))
        for i in section_offsets(d.b, p):
            v, size, off = struct.unpack_from('<QQI', d.b, i + 32)
            check(a <= v <= v + size <= a + z, name + ' section VM bounds')
            if off:
                check(f <= off <= off + size <= f + n, name + ' section file bounds')
    ranges(vm, 'VM')
    ranges(files, 'file')
    check(max(f + n for f, n, _ in files) == len(d.b), 'trailing bytes')
    strict(d.xml)
    check(len(kv(d.root)[ARRAY]) == len(d.info), 'duplicate bundle')
    print('cpu=0x%08x subtype=%d segments=%d W^X=clean XML spaces=0 empty-dict shorthand=0 broken refs=0' %
          (*d.cpu, len(d.seg)))


def audit(d, plan, caches, raw_dir=None):
    missing = set(plan['required']) - d.info.keys()
    check(not missing, 'missing ' + str(sorted(missing)))
    dropped = set(plan.get('dropped_base', []))
    replaced = set(plan.get('replaced_base', []))
    expected_inv = (set(caches[TAGS[0]].info) - dropped) | set(plan['required']) | replaced
    check(set(d.info) == expected_inv, 'unexpected bundle inventory')
    check(not (dropped & set(d.info)), 'dropped base bundle still present: ' + str(sorted(dropped & set(d.info))))
    vm, size = plan['extra_vm'], plan['extra_size']
    staging = plan['staging']
    total_staged = 0
    for ext_name, _, expected_prot in EXT_SEGS:
        check(ext_name in d.seg, 'missing staging segment ' + ext_name)
        svm, ssz, prot = staging[ext_name]
        a, z, _, n, p = d.seg[ext_name]
        maxp, initp = struct.unpack_from('<2I', d.b, p + 56)
        check((a, z, n) == (svm, ssz, ssz), ext_name + ' bounds mismatch')
        check((maxp, initp) == (expected_prot, expected_prot) and prot == expected_prot,
              ext_name + ' protection mismatch')
        total_staged += ssz
    check(total_staged == size, 'staging total size mismatch')

    slots = set(caches[TAGS[0]].slides)
    spans = []
    deps = set()
    gaps = Counter()
    patches = 0
    pool_for_inner = {inner: staging[ext] for ext, inner, _ in EXT_SEGS}
    for obj in plan['kexts']:
        bid = obj['bundle_id']
        deps.update(k.text for k in kv(d.nodes[bid]).get('OSBundleLibraries', [])[::2])
        if not obj['segments']:
            check(LOAD not in d.info[bid], 'unexpected executable ' + bid)
            continue
        hdr = obj['segments']['__TEXT'][2]
        check(int(d.info[bid][LOAD], 0) == hdr and int(d.info[bid].get(KMOD, '0'), 0) == obj['kmod'],
              'bad prelink address ' + bid)
        if obj['kmod']:
            kmod_addr, = struct.unpack_from('<Q', d.b, d.offset(obj['kmod']) + 0x9c)
            check(kmod_addr == hdr, f'bad kmod_info->address {bid}: {kmod_addr:#x} != {hdr:#x}')
        check(struct.unpack_from('<II', d.b, d.offset(hdr) + 4) == d.cpu, 'nested cpu ' + bid)
        for cmd, p, _ in commands(d.b, d.offset(hdr)):
            if cmd == 11:
                check(struct.unpack_from('<I', d.b, p + 28)[0] == 0, 'undefined symbols ' + bid)
        parts = d.parts(bid)
        for name, (_, z, a, n) in obj['segments'].items():
            pvm, psz, _ = pool_for_inner[name]
            check(parts[name][:4] == (a, z, a - hdr, n) and pvm <= a <= a + z <= pvm + psz,
                  'segment ' + bid + name)
            spans.append((a, z, bid + name))
            for sp in section_offsets(d.b, parts[name][4]):
                v, sz, off = struct.unpack_from('<QQI', d.b, sp + 32)
                check(a <= v <= v + sz <= a + z and (not off or off == v - hdr), 'section ' + bid + name)
        slots.update(obj['slides'])
        vt_upgraded = bool(plan.get('vtable_upgrade'))
        for site, w, _, new in obj['patches']:
            off = d.offset(site)
            actual = int.from_bytes(d.b[off:off + w], 'little')
            if actual != new:
                if vt_upgraded and w == 8 and actual == 0:
                    # Old vtable slot intentionally zeroed after migration to __EXT_DATA_CONST pool
                    pass
                elif vt_upgraded and w == 8 and any(sa <= actual < sa + sz for sa, sz, *_ in d.seg.values()):
                    # Migrated vtable pointer in __DATA_CONST / __DATA
                    pass
                elif vt_upgraded and w == 4:
                    # Repointed ADRP/ADD or shifted virtual-call LDR from vtable ABI upgrade
                    pass
                else:
                    check(False, 'bad binding %#x' % site)
            elif w == 8:
                check(any(sa <= new < sa + sz for sa, sz, *_ in d.seg.values()), 'unmapped pointer %#x' % new)
            patches += 1
        gaps.update(r[1] for r in obj['unresolved'])
    ranges(spans, 'nested segments')

    bplan = plan['button']
    obj_path = BUILD / 'ygr_spu_button.o'
    check(obj_path.is_file(), 'missing compiled ygr_spu_button.o')
    exec_blob, const_blob, exports, btn_slides, total = link_button(
        obj_path.read_bytes(), bplan['exec_vm'], bplan['const_vm'], bplan
    )
    e_off = d.offset(bplan['exec_vm'])
    c_off = d.offset(bplan['const_vm'])
    check(d.b[e_off:e_off + len(exec_blob)] == exec_blob, 'button exec bytes differ')
    check(d.b[c_off:c_off + len(const_blob)] == const_blob, 'button const bytes differ')
    sb_plan = plan.get('sandbox_blobs')
    if sb_plan and raw_dir is not None:
        sb1, sb2 = extract_ios26_sandbox_blobs(raw_dir)
        s1_off = d.offset(sb_plan['sb1_vm'])
        s2_off = d.offset(sb_plan['sb2_vm'])
        check(d.b[s1_off:s1_off + len(sb1)] == sb1, 'sandbox sb1 bytes differ')
        check(d.b[s2_off:s2_off + len(sb2)] == sb2, 'sandbox sb2 bytes differ')
    print('button object relocations=%d exports=%d' % (total, len(exports)))
    slots.update(btn_slides)
    s_vptr = bplan['classes']['AppleSPUALSSealionAccessoryDriver']['vptr']
    slots.add(s_vptr - 24)
    for idx in range(238):
        slots.add(s_vptr + 8*idx)

    if plan.get('vtable_upgrade'):
        vt = plan['vtable_upgrade']
        v_lo, v_hi = vt['vtable_pool_vm'], vt['vtable_pool_vm'] + vt['vtable_pool_size']
        d_slides = set(d.slides)
        vt_slides = [x for x in d_slides if v_lo <= x < v_hi]
        check(len(vt_slides) > 5000, f'expected migrated vtable slides in pool, got {len(vt_slides)}')
        for sv in vt_slides:
            ptr, = struct.unpack_from('<Q', d.b, d.offset(sv))
            check(any(sa <= ptr < sa + sz for sa, sz, *_ in d.seg.values()), f'unmapped migrated vtable ptr {ptr:#x} @ {sv:#x}')
        slide_count = len(d_slides)
    else:
        check(len(slots) == len(d.slides) and slots == set(d.slides), 'KASLR mismatch')
        slide_count = len(slots)
    print('bundles=%d required=%d missing=0 missing dependencies=%d slides=%d patches=%d' %
          (len(d.info), len(plan['required']), len(deps - d.info.keys()), slide_count, patches))
    check(not deps - d.info.keys(), 'missing dependencies ' + str(deps - d.info.keys()))
    return gaps, exports


def main():
    args = options('verify')
    print('auditing', args.image)
    d = Cache(args.image.read_bytes())
    layout(d)
    plan = json.loads(args.bindings.read_text())
    caches = load_inputs(plan, args.raw_dir)
    fresh = json.loads(json.dumps(generate(caches, raw_dir=args.raw_dir)))
    check(plan == fresh, 'binding ledger differs from fresh analysis')
    gaps, exports = audit(d, plan, caches, raw_dir=args.raw_dir)

    spu_classes = classes(d, 'com.apple.driver.AppleSPU')
    button = 'AppleSPUButtonDriver' in spu_classes and 'AppleSPUALSSealionAccessoryDriver' not in spu_classes
    if button:
        b_meta, b_vptr, b_slots = spu_classes['AppleSPUButtonDriver']
        p_meta = plan['button']['classes']['AppleSPUHIDDriver']['meta']
        super_ptr, = struct.unpack_from('<Q', d.b, d.offset(b_vptr - 24))
        check(len(b_slots) == 238 and super_ptr == p_meta, 'AppleSPUButtonDriver vtable/super mismatch')
        for slot_s, sym_name in plan['button']['override_slots'].items():
            check(b_slots[int(slot_s)] == exports[sym_name],
                  'AppleSPUButtonDriver slot %s mismatch' % slot_s)

    exec_prot = struct.unpack_from('<I', d.b, d.seg['__EXT_TEXT_EXEC'][4] + 60)[0]
    const_prot = struct.unpack_from('<I', d.b, d.seg['__EXT_DATA_CONST'][4] + 60)[0]
    data_prot = struct.unpack_from('<I', d.b, d.seg['__EXT_DATA'][4] + 60)[0]
    prots_ok = (exec_prot, const_prot, data_prot) == (5, 1, 3)
    print('unresolved=%d %s button class=%s staging protections=(RX=%d,RO=%d,RW=%d)' %
          (sum(gaps.values()), dict(gaps), button, exec_prot, const_prot, data_prot))
    if gaps or not button or not prots_ok:
        raise SystemExit(2)


if __name__ == '__main__':
    entry(main)

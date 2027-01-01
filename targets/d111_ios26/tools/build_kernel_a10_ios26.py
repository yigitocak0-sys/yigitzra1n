#!/usr/bin/env python3
"""Stage and link a verified W^X prelinked kernelcache for A10 iOS 26."""
from collections import defaultdict
import copy
import os
import shutil
import subprocess
from a10_kext_patches_ios26 import apply_all_t8010_kext_patches
from a10_vtable_upgrade_ios26 import apply_vtable_upgrades
from gen_bindings_ios26 import encode, extract_ios26_sandbox_blobs, signed
from kc26 import (ARRAY, BUILD, EXT_SEGS, HOOK, KMOD, LOAD, PAGE, SLIDE, TAGS,
                  TARGET, align, base64, check, commands, entry, json, kv,
                  load_inputs, options, report, save, section_offsets,
                  segments, serialize, struct, unpack, wrap_lzss)


def link_button(b, exec_vm, const_vm, button_plan):
    """Link an arm64 MH_OBJECT split strictly across RX (__EXT_TEXT_EXEC) and RO (__EXT_DATA_CONST)."""
    a, z, f, n, p = segments(b)['']
    check(a == 0 and z == n and exec_vm % PAGE == 0 and const_vm % PAGE == 0,
          'unexpected button object layout')
    exec_buf = bytearray(PAGE)
    const_buf = bytearray(PAGE)
    exec_cur = 0
    const_cur = 0
    sec_info = {}  # 1-based sec_idx -> (is_exec, base_va, buf_off, size, foff, rel, num)
    for idx_s, sp in enumerate(section_offsets(b, p), 1):
        addr, size, fileoff, alignment, rel, num, flags = struct.unpack_from('<QQ5I', b, sp + 32)
        check(fileoff == f + addr and addr + size <= n, 'non-contiguous button object')
        step = 1 << min(alignment, 12)
        is_exec = bool(flags & 0x80000000)
        if is_exec:
            exec_cur = (exec_cur + step - 1) & -step
            check(exec_cur + size <= PAGE, 'button exec overflow')
            exec_buf[exec_cur:exec_cur + size] = b[fileoff:fileoff + size]
            sec_info[idx_s] = (True, exec_vm + exec_cur, exec_cur, size, fileoff, rel, num)
            exec_cur += size
        else:
            const_cur = (const_cur + step - 1) & -step
            check(const_cur + size <= PAGE, 'button const overflow')
            const_buf[const_cur:const_cur + size] = b[fileoff:fileoff + size]
            sec_info[idx_s] = (False, const_vm + const_cur, const_cur, size, fileoff, rel, num)
            const_cur += size

    slides = []
    abi_ptrs = button_plan['abi_ptrs']
    check(len(abi_ptrs) == 28, 'invalid button abi_ptrs count')

    # Emit class name string and 5 double-dereferenced OS* metaclass pointer slots in RO const_buf
    const_cur = (const_cur + 7) & -8
    cls_bytes = b'AppleSPUButtonDriver\0'
    check(const_cur + len(cls_bytes) + 64 <= PAGE, 'button const metadata overflow')
    cls_va = const_vm + const_cur
    const_buf[const_cur:const_cur + len(cls_bytes)] = cls_bytes
    const_cur = (const_cur + len(cls_bytes) + 7) & -8

    indir_syms = {}
    for sym_name, ptr_val in zip(
        ('_mOSData', '_mOSDictionary', '_mOSNumber', '_mOSArray', '_mOSBoolean'),
        abi_ptrs[4:9],
    ):
        slot_va = const_vm + const_cur
        struct.pack_into('<Q', const_buf, const_cur, ptr_val)
        slides.append(slot_va)
        indir_syms[sym_name] = slot_va
        const_cur += 8

    ext_syms = {
        '_parent_vtable': abi_ptrs[0],
        '_mIOHIDInterface': abi_ptrs[1],
        '_mIOHIDElement': abi_ptrs[2],
        '_mSPUHIDInterface': abi_ptrs[3],
        '_gIOFirstPublishNotification': abi_ptrs[9],
        '_sCallFunction': abi_ptrs[10],
        '_safeMetaCast': abi_ptrs[11],
        '_IOMallocZero_': abi_ptrs[12],
        '_IOFree_': abi_ptrs[13],
        '_OSArray_withCapacity': abi_ptrs[14],
        '_IOLog': abi_ptrs[15],
        '_mach_absolute_time': abi_ptrs[16],
        '_absolutetime_to_nanoseconds': abi_ptrs[17],
        '_serviceMatching': abi_ptrs[18],
        '_addMatchingNotification': abi_ptrs[19],
        '_registerFunctionParent': abi_ptrs[20],
        '_spuSet': abi_ptrs[21],
        '_spuSetAsync': abi_ptrs[22],
        '_driver_handleInterruptReport': abi_ptrs[23],
        '_biometricEvent': abi_ptrs[24],
        '_keyboardEvent': abi_ptrs[25],
        '_keyboardEventPress': abi_ptrs[26],
        '_eventWithType': abi_ptrs[27],
    }
    ext_syms.update(indir_syms)

    sym, = [pos for cmd, pos, _ in commands(b) if cmd == 2]
    off, count, strings, length = struct.unpack_from('<4I', b, sym + 8)
    exports = {'_ygr_spu_class': cls_va}
    values = []
    sec_list = list(section_offsets(b, p))
    for i in range(count):
        idx, t, sec, _, val = struct.unpack_from('<IBBHQ', b, off + i*16)
        name = b[strings + idx:b.index(b'\0', strings + idx, strings + length)].decode()
        if (t & 14) == 0:
            check(name in ext_syms, 'undefined button symbol ' + name)
            values.append(ext_syms[name])
            continue
        check(t & 14 == 14 and sec in sec_info, 'unexpected button symbol ' + name)
        sec_orig_addr = struct.unpack_from('<Q', b, sec_list[sec - 1] + 32)[0]
        check(val >= sec_orig_addr and val - sec_orig_addr <= sec_info[sec][3], 'bad button symbol offset ' + name)
        sym_va = sec_info[sec][1] + (val - sec_orig_addr)
        values.append(sym_va)
        if t & 1:
            exports[name] = sym_va

    if '_ygr_abi' in exports:
        abi_va = exports['_ygr_abi']
        abi_off = abi_va - const_vm
        check(0 <= abi_off <= PAGE - 240, 'invalid _ygr_abi bounds')
        for k, ptr_val in enumerate(abi_ptrs):
            struct.pack_into('<Q', const_buf, abi_off + 8*k, ptr_val)
            slides.append(abi_va + 8*k)
        struct.pack_into('<2Q', const_buf, abi_off + 8*28,
                         button_plan['state_offset'], button_plan['gate_offset'])

    total = 0
    for idx_s, (is_exec, sec_va, buf_off, size, _, rel, num) in sec_info.items():
        buf = exec_buf if is_exec else const_buf
        pending_addend = 0
        for j in range(num):
            loc, info = struct.unpack_from('<II', b, rel + 8*j)
            typ = info >> 28
            r_len = (info >> 25) & 3
            r_ext = (info >> 27) & 1
            r_idx = info & 0xffffff
            if typ == 10:
                pending_addend = signed(r_idx, 24)
                total += 1
                continue
            addend = pending_addend
            pending_addend = 0
            if r_ext:
                check(r_idx < count, 'bad relocation symbol index')
                target = values[r_idx] + addend
            else:
                check(r_idx in sec_info, 'bad relocation section index')
                orig_s_addr = struct.unpack_from('<Q', b, sec_list[r_idx - 1] + 32)[0]
                target = sec_info[r_idx][1] - orig_s_addr + addend

            site_off = buf_off + loc
            site_va = sec_va + loc
            if typ == 0 and r_len == 3:
                check(loc + 8 <= size, 'invalid 64-bit button relocation')
                orig_q, = struct.unpack_from('<Q', buf, site_off)
                struct.pack_into('<Q', buf, site_off, target + orig_q)
                slides.append(site_va)
                total += 1
                continue

            check(loc + 4 <= size and r_len == 2, 'invalid 32-bit button relocation')
            word, = struct.unpack_from('<I', buf, site_off)
            if typ == 2 and (word & 0x7c000000) == 0x14000000:
                new = encode(word, site_va, target, 'branch', 26, 2)
            elif typ == 3 and (word & 0x9f000000) == 0x90000000:
                new = encode(word, site_va, target & -4096, 'adrp', 21, 12)
            elif typ == 4 and (word & 0xff800000) == 0x91000000:
                new = (word & 0xffc003ff) | ((target & 4095) << 10)
            elif typ == 4 and (word & 0x3b000000) == 0x39000000:
                shift = word >> 30
                check((target & ((1 << shift) - 1)) == 0, 'unaligned scaled PAGEOFF12')
                new = (word & 0xffc003ff) | (((target & 4095) >> shift) << 10)
            else:
                raise ValueError('unsupported button relocation %d at %#x' % (typ, loc))
            check(new is not None, 'button relocation out of range')
            struct.pack_into('<I', buf, site_off, new)
            total += 1

    return bytes(exec_buf), bytes(const_buf), exports, sorted(set(slides)), total


def button(plan):
    compiler = shutil.which('clang')
    bplan = plan['button']
    status = dict(linked=False, classes=bplan['classes'], compiler=compiler)
    exec_blob = b''
    const_blob = b''
    btn_slides = []
    check(bool(compiler), 'clang not found in PATH for arm64-apple-none-macho')
    BUILD.mkdir(parents=True, exist_ok=True)
    obj = BUILD / 'ygr_spu_button.o'
    proc = subprocess.run(
        [compiler, '-target', 'arm64-apple-none-macho', '-ffreestanding',
         '-fno-stack-protector', '-fno-pic', '-Os', '-Wall', '-Wextra', '-Werror',
         '-DYGR_KERNEL_ADAPTER',
         '-c', str(TARGET / 'src/kernel/ygr_spu_button.c'), '-o', str(obj)],
        capture_output=True, text=True, env=dict(os.environ, TMPDIR=str(BUILD)),
    )
    status['exit'] = proc.returncode
    if proc.returncode:
        status['blocker'] = proc.stderr
        report(HOOK, status)
        raise ValueError('button compile failed: ' + proc.stderr)
    raw_obj = obj.read_bytes()
    check(struct.unpack_from('<4I', raw_obj) == (0xfeedfacf, 0x100000c, 0, 1),
          'wrong compiler output')
    exec_blob, const_blob, exports, btn_slides, total = link_button(
        raw_obj, bplan['exec_vm'], bplan['const_vm'], bplan
    )
    for req_sym in bplan['override_slots'].values():
        check(req_sym in exports, 'missing button vtable export ' + req_sym)
    check('_ygr_spu_class' in exports, 'missing _ygr_spu_class export')
    status.update(
        object=obj.name,
        exports=exports,
        object_relocations=total,
        object_linked=True,
        linked=True,
        slot_target='AppleSPUALSSealionAccessoryDriver',
        vtable_slots=238,
        parent_slots=237,
        state_offset=bplan['state_offset'],
        gate_offset=bplan['gate_offset'],
        blocker=None,
    )
    report(HOOK, status)
    return status, exec_blob, const_blob, btn_slides


def wire_button_into_base(out, base, bplan, exports, slides):
    """Repurpose tvOS 26 AppleSPUALSSealionAccessoryDriver into AppleSPUButtonDriver."""
    p_meta = bplan['classes']['AppleSPUHIDDriver']['meta']
    s_vptr = bplan['classes']['AppleSPUALSSealionAccessoryDriver']['vptr']

    def patch_adrp_add(pcs, target_va):
        pc_adrp, pc_add = pcs
        off_adrp = base.offset(pc_adrp)
        off_add = base.offset(pc_add)
        w_adrp, = struct.unpack_from('<I', out, off_adrp)
        w_add, = struct.unpack_from('<I', out, off_add)
        new_adrp = encode(w_adrp, pc_adrp, target_va & -4096, 'adrp', 21, 12)
        check(new_adrp is not None and (w_add & 0xff800000) == 0x91000000,
              'failed to patch Sealion __mod_init_func ADRP/ADD')
        new_add = (w_add & 0xffc003ff) | ((target_va & 4095) << 10)
        struct.pack_into('<I', out, off_adrp, new_adrp)
        struct.pack_into('<I', out, off_add, new_add)

    patch_adrp_add(bplan['sealion_init']['name_pcs'], exports['_ygr_spu_class'])
    patch_adrp_add(bplan['sealion_init']['super_pcs'], p_meta)

    # Update Sealion::superClass pointer at vptr - 24
    struct.pack_into('<Q', out, base.offset(s_vptr - 24), p_meta)
    slides.add(s_vptr - 24)

    # Populate all 238 vtable slots
    keep = {int(k): v for k, v in bplan['sealion_slots_keep'].items()}
    overrides = {int(k): exports[sym] for k, sym in bplan['override_slots'].items()}
    parent_slots = bplan['parent_slots']
    vptr_off = base.offset(s_vptr)
    for idx in range(238):
        if idx in overrides:
            fn_va = overrides[idx]
        elif idx in keep:
            fn_va = keep[idx]
        else:
            check(idx < len(parent_slots), 'unfilled vtable slot %d' % idx)
            fn_va = parent_slots[idx]
        struct.pack_into('<Q', out, vptr_off + 8*idx, fn_va)
        slides.add(s_vptr + 8*idx)


def graft(extra, origin, d, obj):
    segs = obj['segments']
    bid = obj['bundle_id']
    hdr = segs['__TEXT'][2]
    for name, (a, z, new, n) in segs.items():
        f = d.offset(a)
        check(n == 0 or d.offset(a + n - 1) == f + n - 1, 'noncontiguous segment ' + bid)
        extra[new - origin:new - origin + n] = d.b[f:f + n]
    for site, width, old, val in obj['patches']:
        fmt = '<Q' if width == 8 else '<I'
        check(struct.unpack_from(fmt, extra, site - origin)[0] == old, 'relocation mismatch ' + bid)
        struct.pack_into(fmt, extra, site - origin, val)
    parts = d.parts(bid)
    header = d.offset(parts['__TEXT'][0])
    for name, (a, z, f, n, p) in parts.items():
        cmd = hdr - origin + p - header
        if name == '__LINKEDIT' and not z:
            struct.pack_into('<4Q', extra, cmd + 24, 0, 0, 0, 0)
            continue
        dest = segs[name][2]
        struct.pack_into('<4Q', extra, cmd + 24, dest, z, dest - hdr, n)
        for sp in section_offsets(d.b, p):
            addr, sz, off = struct.unpack_from('<QQI', d.b, sp + 32)
            struct.pack_into('<QQI', extra, cmd + sp - p + 32, addr - a + dest, sz,
                             dest - hdr + addr - a if off else 0)
    kmod_va = obj.get('kmod', 0)
    if kmod_va:
        struct.pack_into('<Q', extra, kmod_va - origin + 0x9c, hdr)


def _enc_b(pc: int, target: int, link: bool = False) -> int:
    diff = target - pc
    check(diff % 4 == 0 and -(1 << 27) <= diff < (1 << 27), 'branch out of range')
    op = 0x94000000 if link else 0x14000000
    return op | ((diff >> 2) & 0x3ffffff)


def _enc_adrp(pc: int, target: int, rd: int = 0) -> int:
    check((target & 0xfff) == 0, 'adrp target must be 4K aligned')
    dp = (target >> 12) - (pc >> 12)
    check(-(1 << 20) <= dp < (1 << 20), 'adrp out of range')
    imm = dp & 0x1fffff
    return 0x90000000 | ((imm & 3) << 29) | (((imm >> 2) & 0x7ffff) << 5) | (rd & 0x1f)


def _enc_mov_imm64(val: int, rd: int = 1) -> list[int]:
    check(0 <= val < (1 << 48), 'imm64 out of range')
    chunks = [(shift, (val >> shift) & 0xffff) for shift in (0, 16, 32) if (val >> shift) & 0xffff]
    if not chunks:
        return [0xd2800000 | (rd & 0x1f)]
    insns = []
    for idx, (shift, imm16) in enumerate(chunks):
        hw = shift // 16
        base_op = 0xd2800000 if idx == 0 else 0xf2800000
        insns.append(base_op | (hw << 21) | (imm16 << 5) | (rd & 0x1f))
    return insns


def patch_xnu_t8010_and_ext_vm(out: bytearray, base, staging: dict) -> dict:
    """Dynamically patch XNU __TEXT_EXEC for T8010 (A10) and map W^X __EXT_* segments."""
    vm, sz, fo, _, _ = base.seg['__TEXT_EXEC']
    NOP = 0xd503201f

    # 1. NOP T8011-only msr s3_4_c15_c2_2, xN system register writes (2 sites)
    msr_sites = []
    for off in range(0, sz, 4):
        w, = struct.unpack_from('<I', out, fo + off)
        if (w & 0xffffffe0) == 0xd51cf240:
            struct.pack_into('<I', out, fo + off, NOP)
            msr_sites.append(vm + off)
    check(len(msr_sites) == 2, f'expected 2 msr s3_4_c15_c2_2 sites, found {len(msr_sites)}')

    # 2. NOP OSKext prelinked kext range-check tbnz w0, #0x1f (2 sites sharing helper)
    oskext_a = []
    for off in range(0, sz - 8, 4):
        w0, w1, w2 = struct.unpack_from('<3I', out, fo + off)
        if w0 == 0x910143e2 and (w1 & 0xfc000000) == 0x94000000 and (w2 & 0xfff8001f) == 0x37f80000:
            imm26 = w1 & 0x3ffffff
            if imm26 & (1 << 25):
                imm26 -= (1 << 26)
            helper_va = (vm + off + 4) + imm26 * 4
            oskext_a.append((off + 8, helper_va))
    check(len(oskext_a) == 1, f'expected 1 OSKext range-check A site, found {len(oskext_a)}')
    site_a, helper_va = oskext_a[0]
    oskext_b = []
    for off in range(max(0, site_a - 0x40), min(sz - 8, site_a + 0x100), 4):
        w0, w1, w2 = struct.unpack_from('<3I', out, fo + off)
        if w0 == 0xaa1403e0 and (w1 & 0xfc000000) == 0x94000000 and (w2 & 0xfff8001f) == 0x37f80000:
            imm26 = w1 & 0x3ffffff
            if imm26 & (1 << 25):
                imm26 -= (1 << 26)
            if (vm + off + 4) + imm26 * 4 == helper_va:
                oskext_b.append(off + 8)
    check(len(oskext_b) == 1, f'expected 1 OSKext range-check B site, found {len(oskext_b)}')
    struct.pack_into('<I', out, fo + site_a, NOP)
    struct.pack_into('<I', out, fo + oskext_b[0], NOP)

    # 3. Hook dead __PLK_LLVM_COV block in arm_vm_prot_init -> map all 4 W^X __EXT_* segments
    vm_prot_hits = []
    for off in range(0, sz - 44, 4):
        w = struct.unpack_from('<11I', out, fo + off)
        if (
            (w[0] & 0x9f00001f) == 0x90000008 and   # adrp x8, ...
            (w[1] & 0xffc003ff) == 0xf9400101 and   # ldr x1, [x8, #...]
            w[2] == 0xb4000121 and                  # cbz x1, +0x24
            (w[3] & 0x9f00001f) == 0x90000008 and   # adrp x8, ...
            (w[4] & 0xffc003ff) == 0xf9400100 and   # ldr x0, [x8, #...]
            w[5] == 0xd2800002 and                  # mov x2, #0
            w[6] == 0x52800023 and                  # mov w3, #1
            w[7] == 0x52800004 and                  # mov w4, #0
            w[8] == 0x52800025 and                  # mov w5, #1
            w[9] == 0x52800066 and                  # mov w6, #3
            (w[10] & 0xfc000000) == 0x94000000      # bl arm_vm_page_granular_prot
        ):
            imm26 = w[10] & 0x3ffffff
            if imm26 & (1 << 25):
                imm26 -= (1 << 26)
            prot_fn_va = (vm + off + 40) + imm26 * 4
            vm_prot_hits.append((off, prot_fn_va))
    check(len(vm_prot_hits) == 1, f'expected 1 arm_vm_prot_init hook site, found {len(vm_prot_hits)}')
    hook_off, prot_fn_va = vm_prot_hits[0]
    hook_va = vm + hook_off
    resume_va = hook_va + 44

    # Locate zero padding at tail of __TEXT_EXEC (already mapped RX by XNU)
    nz = sz
    while nz > 0 and out[fo + nz - 1] == 0:
        nz -= 1
    stub_off = (nz + 15) & ~15
    stub_va = vm + stub_off

    # ARM64 PTE args for arm_vm_page_granular_prot(x0=va, x1=sz, x2=0, w3=pxn, w4=ap, w5=force_page, w6=flags):
    #   __EXT_TEXT & __EXT_DATA_CONST (prot=1): pxn=1, ap=0(RW), force_page=1, flags=0
    #     (Matches Apple __PRELINK_TEXT/__PLK_DATA_CONST during arm_vm_prot_init so OSKext::slidePrelinkedExecutable
    #      can slide LC_SEGMENT_64/section_64 vmaddrs and OSMetaClass vtables in place; strictly non-executable.)
    #   __EXT_TEXT_EXEC (prot=5): pxn=0, ap=2(RO), force_page=0, flags=1 (RX — strict W^X)
    #   __EXT_DATA      (prot=3): pxn=1, ap=0(RW), force_page=1, flags=0 (RW, non-executable)
    prot_args = {
        1: (1, 0, 1, 0),
        5: (0, 2, 0, 1),
        3: (1, 0, 1, 0),
    }
    stub_insns = []
    cur_va = stub_va
    for ext_name, _, expected_prot in EXT_SEGS:
        seg_vm, seg_sz, prot = staging[ext_name]
        w3, w4, w5, w6 = prot_args[prot]
        stub_insns.append(_enc_adrp(cur_va, seg_vm, 0)); cur_va += 4
        for mi in _enc_mov_imm64(seg_sz, 1):
            stub_insns.append(mi); cur_va += 4
        stub_insns.append(0xd2800002); cur_va += 4                     # mov x2, #0
        stub_insns.append(0x52800003 | (w3 << 5)); cur_va += 4         # mov w3, #pxn
        stub_insns.append(0x52800004 | (w4 << 5)); cur_va += 4         # mov w4, #ap
        stub_insns.append(0x52800005 | (w5 << 5)); cur_va += 4         # mov w5, #force_page
        stub_insns.append(0x52800006 | (w6 << 5)); cur_va += 4         # mov w6, #flags
        stub_insns.append(_enc_b(cur_va, prot_fn_va, link=True)); cur_va += 4
    stub_insns.append(_enc_b(cur_va, resume_va, link=False)); cur_va += 4

    check(stub_off + len(stub_insns) * 4 <= sz, 'insufficient __TEXT_EXEC tail padding for ext_vm stub')
    for idx_i, insn in enumerate(stub_insns):
        struct.pack_into('<I', out, fo + stub_off + idx_i * 4, insn)
    struct.pack_into('<I', out, fo + hook_off, _enc_b(hook_va, stub_va, link=False))
    for k in range(1, 11):
        struct.pack_into('<I', out, fo + hook_off + k * 4, NOP)

    return {
        'msr_nops': [hex(x) for x in msr_sites],
        'oskext_nops': [hex(vm + site_a), hex(vm + oskext_b[0])],
        'vm_prot_hook': hex(hook_va),
        'vm_prot_stub': hex(stub_va),
        'vm_prot_fn': hex(prot_fn_va),
        'stub_insns': len(stub_insns),
    }


def patch_base_kexts_t8010(out: bytearray, base) -> dict:
    """Dynamically patch tvOS 26.6.1 base kexts for T8010 (A10) hardware/SEP/APFS compatibility."""
    applied = {}

    def patch_unique(bid: str, label: str, pat: tuple[int, ...], repl: tuple[int, ...]) -> str:
        a, z, _, _, _ = base.parts(bid)['__TEXT_EXEC']
        fo = base.offset(a)
        pat_b = struct.pack(f'<{len(pat)}I', *pat)
        hits = [i for i in range(0, z - len(pat_b) + 1, 4) if out[fo + i:fo + i + len(pat_b)] == pat_b]
        check(len(hits) == 1, f'{bid}:{label} expected 1 hit, found {len(hits)}')
        off = fo + hits[0]
        struct.pack_into(f'<{len(repl)}I', out, off, *repl)
        return hex(a + hits[0])

    # 1. AppleT8011SmartIO: mov w8, #0x8011 -> mov w8, #0x8010
    applied['smartio_t8010'] = patch_unique(
        'com.apple.driver.AppleT8011SmartIO', 'cpid',
        (0x52900228, 0xf90003e8, 0x90ff6280, 0x9126bc00),
        (0x52900208,),
    )
    # 2. AppleSEPManager: return 1 on T8011/iOS 26 SEP check (17.7 SEP compat)
    applied['sep_mgr'] = patch_unique(
        'com.apple.driver.AppleSEPManager', 'sep17',
        (0xd102c3ff, 0xa9075ff8, 0xa90857f6, 0xa9094ff4, 0xa90a7bfd, 0x910283fd, 0xaa0003f3, 0xf0005488, 0xf943d508, 0xf9400108),
        (0x52800020, 0xd65f03c0),
    )
    # 3. AppleImage4: return 0
    applied['image4'] = patch_unique(
        'com.apple.security.AppleImage4', 'im4m',
        (0xd10103ff, 0xa90157f6, 0xa9024ff4, 0xa9037bfd, 0x9100c3fd, 0x79442008, 0x34000388, 0xaa0203f3, 0xaa0003f4, 0xf9400828),
        (0xd2800000, 0xd65f03c0),
    )
    # 4. APFS: 3 mount/SSV compatibility sites
    applied['apfs_1'] = patch_unique(
        'com.apple.filesystems.apfs', 'apfs_1',
        (0x1a9f17f9, 0x14000002, 0x52800019, 0xf9003fff),
        (0x52800019,),
    )
    applied['apfs_2'] = patch_unique(
        'com.apple.filesystems.apfs', 'apfs_2',
        (0xa9bc5ff8, 0xa90157f6, 0xa9024ff4, 0xa9037bfd, 0x9100c3fd, 0xd110c3ff, 0xaa0103f3, 0xaa0003f4, 0xd0003ac8, 0xf943d508),
        (0xd2800000, 0xd65f03c0),
    )
    applied['apfs_3'] = patch_unique(
        'com.apple.filesystems.apfs', 'apfs_3',
        (0x34000100, 0x90ff6ea1, 0x9130e021, 0xaa1503e0),
        (0xd503201f,),
    )
    return applied


def patch_prelink_xml_t8010(root) -> dict:
    """Update tvOS 26.6.1 base kext IOKitPersonalities for T8010 (A10) safely without mutating shared IDs."""
    id_table = {}
    for el in root.iter():
        eid = el.get('ID')
        if eid:
            id_table[eid] = el

    def str_val(el) -> str:
        ref = el.get('IDREF')
        if ref and ref in id_table:
            return id_table[ref].text or ''
        return el.text or ''

    def set_str(el, new_val: str) -> None:
        if 'ID' in el.attrib:
            # Keep shared ID intact by cloning would be needed only if referenced; verify not referenced
            eid = el.attrib['ID']
            ref_cnt = sum(1 for x in root.iter() if x.get('IDREF') == eid)
            check(ref_cnt == 0, f'cannot mutate shared ID={eid} ({el.text!r})')
            del el.attrib['ID']
        el.attrib.pop('IDREF', None)
        el.text = new_val

    bundles = kv(root)[ARRAY]
    changes = []
    for node in bundles:
        props = kv(node)
        bid_el = props.get('CFBundleIdentifier')
        if bid_el is None:
            continue
        bid = str_val(bid_el)
        pers = props.get('IOKitPersonalities')
        if pers is None:
            continue

        if bid == 'com.apple.driver.AppleT8011PMGR':
            for _, pdict in kv(pers).items():
                if pdict.tag != 'dict':
                    continue
                pd = kv(pdict)
                if 'IOClass' in pd and str_val(pd['IOClass']) == 'AppleT8011PMGR':
                    set_str(pd['IOClass'], 'AppleT8010PMGR')
                    changes.append('PMGR:IOClass->AppleT8010PMGR')
                if 'IONameMatch' in pd and str_val(pd['IONameMatch']) == 'pmgr1,t8011':
                    set_str(pd['IONameMatch'], 'pmgr1,t8010')
                    changes.append('PMGR:IONameMatch->pmgr1,t8010')
        elif bid == 'com.apple.driver.AppleT8011PCIe':
            for _, pdict in kv(pers).items():
                if pdict.tag != 'dict':
                    continue
                pd = kv(pdict)
                nm = pd.get('IONameMatch')
                if nm is not None and nm.tag == 'string':
                    v = str_val(nm)
                    if v == 'apcie,t8011':
                        set_str(nm, 'apcie,t8010')
                        changes.append('PCIe:IONameMatch->apcie,t8010')
                    elif v == 'nvme-mmu,t8011':
                        set_str(nm, 'nvme-mmu,t8010')
                        changes.append('PCIe:IONameMatch->nvme-mmu,t8010')
        elif bid == 'com.apple.AGXG9G':
            for _, pdict in kv(pers).items():
                if pdict.tag != 'dict':
                    continue
                pd = kv(pdict)
                nm = pd.get('IONameMatch')
                if nm is not None:
                    items = list(nm) if nm.tag == 'array' else [nm]
                    for item in items:
                        if item.tag == 'string' and str_val(item) == 'gpu,t8011':
                            set_str(item, 'gpu,t8010')
                            changes.append('AGXG9G:IONameMatch->gpu,t8010')

    check(len(changes) == 5, f'expected 5 T8010 IOKitPersonalities updates, got {changes}')
    return {'xml_t8010_updates': changes}


def remove_prelink_bundles_safe(root, drop_bids: set) -> list:
    """Remove bundles from _PrelinkInfoDictionary while migrating any referenced XML IDs safely."""
    if not drop_bids:
        return []
    id_table = {el.get('ID'): el for el in root.iter() if el.get('ID')}

    def str_val(el) -> str:
        ref = el.get('IDREF')
        if ref and ref in id_table:
            return id_table[ref].text or ''
        return el.text or ''

    bundles = kv(root)[ARRAY]
    removed = []
    stolen_ids = {}
    to_remove = []
    for node in list(bundles):
        bid_el = kv(node).get('CFBundleIdentifier')
        if bid_el is None:
            continue
        bid = str_val(bid_el)
        if bid in drop_bids:
            for sub in node.iter():
                eid = sub.get('ID')
                if eid:
                    stolen_ids[eid] = copy.deepcopy(sub)
            to_remove.append(node)
            removed.append(bid)
    for node in to_remove:
        bundles.remove(node)

    if stolen_ids:
        parent_map = {child: parent for parent in root.iter() for child in parent}
        migrated = set()
        for el in list(root.iter()):
            ref = el.get('IDREF')
            if ref and ref in stolen_ids and ref not in migrated:
                parent = parent_map.get(el)
                if parent is not None:
                    idx = list(parent).index(el)
                    parent[idx] = stolen_ids[ref]
                    migrated.add(ref)
    return sorted(removed)


def patch_sandbox_ios26(out: bytearray, base, extra: bytearray, extra_vm: int, sb_plan: dict, sb1: bytes, sb2: bytes) -> dict:
    """Stage iOS 26.7.5 Seatbelt policy blobs into __EXT_DATA_CONST and repoint com.apple.security.sandbox."""
    sb1_vm = sb_plan['sb1_vm']
    sb2_vm = sb_plan['sb2_vm']
    check(len(sb1) == sb_plan['sb1_size'] and len(sb2) == sb_plan['sb2_size'], 'sandbox blob size mismatch')
    extra[sb1_vm - extra_vm:sb1_vm - extra_vm + len(sb1)] = sb1
    extra[sb2_vm - extra_vm:sb2_vm - extra_vm + len(sb2)] = sb2

    a, z, _, _, _ = base.parts('com.apple.security.sandbox')['__TEXT_EXEC']
    c_vm, c_sz, _, _, _ = base.parts('com.apple.security.sandbox')['__TEXT']
    fo = base.offset(a)

    sites = []
    for i in range(0, z - 40, 4):
        w0, w1 = struct.unpack_from('<2I', out, fo + i)
        if (w0 & 0x9f00001f) == 0x90000002 and (w1 & 0xffc003ff) == 0x91000042:
            pc = a + i
            imm = ((w0 >> 29) & 3) | (((w0 >> 5) & 0x7ffff) << 2)
            if imm & (1 << 20):
                imm -= (1 << 21)
            target = ((pc & ~0xfff) + (imm << 12)) + ((w1 >> 10) & 0xfff)
            if c_vm <= target < c_vm + c_sz:
                for j in range(2, 10):
                    wj0, wj1 = struct.unpack_from('<2I', out, fo + i + j * 4)
                    if (wj0 & 0xffe0001f) == 0x52800003 and (wj1 & 0xffe0001f) == 0x72a00003:
                        length = (((wj1 >> 5) & 0xffff) << 16) | ((wj0 >> 5) & 0xffff)
                        if 0x40000 < length < c_sz:
                            sites.append((i, j))
                            break
    check(len(sites) == 2, f'com.apple.security.sandbox expected 2 policy load sites, found {len(sites)}')

    patched_sites = []
    for (i, j), (target_vm, blob_len) in zip(sites, [(sb1_vm, len(sb1)), (sb2_vm, len(sb2))]):
        pc = a + i
        struct.pack_into('<I', out, fo + i, _enc_adrp(pc, target_vm, rd=2))
        struct.pack_into('<I', out, fo + i + 4, 0x91000042 | ((target_vm & 0xfff) << 10))
        lo = blob_len & 0xffff
        hi = (blob_len >> 16) & 0xffff
        struct.pack_into('<I', out, fo + i + j * 4, 0x52800003 | (lo << 5))
        struct.pack_into('<I', out, fo + i + (j + 1) * 4, 0x72a00003 | (hi << 5))
        patched_sites.append(hex(pc))

    cbz_hits = []
    for i in range(0, z - 28, 4):
        w = struct.unpack_from('<7I', out, fo + i)
        if (w[0] == 0x370000e0 and w[1] == 0xaa1703e0 and w[2] == 0xaa1803e1 and
                (w[3] & 0xfc000000) == 0x94000000 and w[4] == 0xb4000100 and
                (w[5] & 0xfc000000) == 0x94000000 and w[6] == 0x360800c0):
            cbz_hits.append(i + 16)
    check(len(cbz_hits) == 1, f'sandbox cbz site expected 1 hit, found {len(cbz_hits)}')
    struct.pack_into('<I', out, fo + cbz_hits[0], 0xb4000060)

    return {
        'sb1_vm': hex(sb1_vm), 'sb1_size': hex(len(sb1)),
        'sb2_vm': hex(sb2_vm), 'sb2_size': hex(len(sb2)),
        'policy_sites': patched_sites,
        'cbz_site': hex(a + cbz_hits[0]),
    }


def assemble(plan, caches, status, exec_blob, const_blob, btn_slides, raw_dir=None):
    base = caches[TAGS[0]]
    vm, size = plan['extra_vm'], plan['extra_size']
    a, z, f, n, p = base.seg['__PRELINK_INFO']
    check(a == vm and f + n == len(base.b), 'expected terminal prelink info')
    out = bytearray(base.b[:f])
    extra = bytearray(size)
    root = base.root
    fields = kv(root)
    slides = set(base.slides)

    drop_set = set(plan.get('dropped_base', [])) | set(plan.get('replaced_base', []))
    removed_bids = remove_prelink_bundles_safe(root, drop_set)
    print('removed_base_bundles:', removed_bids, flush=True)

    # Group grafted kexts by donor to minimize Cache decompressions (1 donor in RAM at a time),
    # while preserving plan['kexts'] order in _PrelinkInfoDictionary.
    by_donor = defaultdict(list)
    for obj in plan['kexts']:
        by_donor[obj['donor']].append(obj)
    nodes_by_bid = {}
    for tag, group in sorted(by_donor.items()):
        d = caches[tag]
        for obj in group:
            bid = obj['bundle_id']
            node = d.nodes[bid]
            if obj['segments']:
                graft(extra, vm, d, obj)
                props = kv(node)
                props[LOAD].text = hex(obj['segments']['__TEXT'][2])
                if KMOD in props:
                    props[KMOD].text = hex(obj['kmod'])
                for i in range(0, len(node), 2):
                    if node[i].text == '_PrelinkExecutableSourceAddr':
                        del node[i:i+2]
                        break
                slides.update(obj['slides'])
            nodes_by_bid[bid] = node

    for obj in plan['kexts']:
        fields[ARRAY].append(nodes_by_bid[obj['bundle_id']])

    xml_patch_info = patch_prelink_xml_t8010(root)
    print('xml_t8010:', xml_patch_info, flush=True)

    bplan = plan['button']
    exec_off = bplan['exec_vm'] - vm
    const_off = bplan['const_vm'] - vm
    extra[exec_off:exec_off + len(exec_blob)] = exec_blob
    extra[const_off:const_off + len(const_blob)] = const_blob
    slides.update(btn_slides)
    wire_button_into_base(out, base, bplan, status['exports'], slides)
    xnu_patch_info = patch_xnu_t8010_and_ext_vm(out, base, plan['staging'])
    print('xnu_t8010_vm:', xnu_patch_info, flush=True)
    kext_patch_info = patch_base_kexts_t8010(out, base)
    print('base_kexts_t8010:', kext_patch_info, flush=True)
    driver_patch_info = apply_all_t8010_kext_patches(out, base, caches['18.7.13'])
    print('driver_patches_t8010:', driver_patch_info, flush=True)
    sb_plan = plan.get('sandbox_blobs')
    if sb_plan and raw_dir is not None:
        sb1, sb2 = extract_ios26_sandbox_blobs(raw_dir)
        sb_info = patch_sandbox_ios26(out, base, extra, vm, sb_plan, sb1, sb2)
        print('sandbox_ios26:', sb_info, flush=True)
    vt_plan = plan.get('vtable_upgrade')
    if vt_plan:
        vt_info = apply_vtable_upgrades(
            out, extra, vm, plan, caches, slides,
            vt_plan['vtable_pool_vm'], vt_plan['vtable_pool_size'],
            vt_plan['shim_exec_vm'], vt_plan['shim_exec_size'],
        )
        print('vtable_upgrades:', vt_info, flush=True)

    rel = sorted(x - base.seg['__PRELINK_TEXT'][0] for x in slides)
    fields[SLIDE].text = base64.b64encode(struct.pack('<%dI' % (len(rel) + 1), len(rel), *rel)).decode()
    for i in range(0, len(root), 2):
        if root[i].text == '_PrelinkKCID':
            del root[i:i+2]
            break
    xml = serialize(root)
    length = align(len(xml))
    struct.pack_into('<4Q', out, p + 24, vm + size, length, f + size, length)
    struct.pack_into('<QQI', out, p + 72 + 32, vm + size, length, f + size)

    count, sz = struct.unpack_from('<II', out, 16)
    staging = plan['staging']
    for ext_name, _, expected_prot in EXT_SEGS:
        seg_vm, seg_sz, prot = staging[ext_name]
        check(prot == expected_prot and seg_sz > 0 and seg_sz % PAGE == 0, 'bad staging segment ' + ext_name)
        end = 32 + sz
        check(out[end:end + 72] == bytes(72), 'insufficient header padding for ' + ext_name)
        seg_foff = f + (seg_vm - vm)
        struct.pack_into('<II16s4Q4I', out, end, 25, 72, ext_name.encode(),
                         seg_vm, seg_sz, seg_foff, seg_sz, prot, prot, 0, 4)
        count += 1
        sz += 72
    out.extend(extra)
    struct.pack_into('<II', out, 16, count, sz)
    out.extend(xml.ljust(length, b'\0'))
    raw_kc = bytes(out)
    payload = wrap_lzss(raw_kc, b'yigitzra1n-a10-26.7.5')
    check(unpack(payload)[0] == raw_kc, 'compression round trip failed')
    return payload, len(slides)


def main():
    args = options('build')
    plan = json.loads(args.bindings.read_text())
    unresolved_count = sum(plan['gaps'].values())
    caches = load_inputs(plan, args.raw_dir)
    status, exec_blob, const_blob, btn_slides = button(plan)
    print('button:', status['object'], 'linked=%s' % status['linked'],
          'relocs=%d' % status['object_relocations'])
    data, count = assemble(plan, caches, status, exec_blob, const_blob, btn_slides, raw_dir=args.raw_dir)
    if unresolved_count or not status['linked']:
        draft = args.out.with_suffix('.partial.im4p')
        save(draft, data)
        print('staged %s bytes=%d slides=%d unresolved=%d' %
              (draft.name, len(data), count, unresolved_count))
        raise SystemExit(2)
    save(args.out, data)
    stale_draft = args.out.with_suffix('.partial.im4p')
    if stale_draft.is_file():
        stale_draft.unlink()
    print('built %s bytes=%d slides=%d unresolved=0' %
          (args.out, len(data), count))


if __name__ == '__main__':
    entry(main)

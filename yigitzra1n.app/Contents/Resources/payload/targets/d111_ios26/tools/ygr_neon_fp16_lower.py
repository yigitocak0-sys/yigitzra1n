#!/usr/bin/env python3
"""Exact ARMv8.1 RDMA, ARMv8.2 AdvSIMD FP16, and ARMv8.3 FCMA classifiers & ARMv8.0-A lowering.

100% parity mirror of targets/d111_ios26/tools/ygr_neon_fp16_lower.h.
"""
from __future__ import annotations

INSN_RET = 0xD65F03C0


def pick_vtemps(avoid: list[int], need: int) -> list[int]:
    av = set(avoid)
    out: list[int] = []
    for rng in (range(24, 32), range(16, 24), range(0, 16)):
        for r in rng:
            if r not in av:
                out.append(r)
                if len(out) == need:
                    return out
    return out


def _emit_vsave(seq: list[int], v: list[int]) -> None:
    seq.append(0xD10403FF)  # sub sp, sp, #0x100
    i = 0
    while i + 1 < len(v):
        seq.append(0xAD0003E0 | (i << 15) | (v[i + 1] << 10) | v[i])
        i += 2
    if i < len(v):
        seq.append(0x3D8003E0 | (i << 10) | v[i])


def _emit_vrestore(seq: list[int], v: list[int]) -> None:
    i = 0
    while i + 1 < len(v):
        seq.append(0xAD4003E0 | (i << 15) | (v[i + 1] << 10) | v[i])
        i += 2
    if i < len(v):
        seq.append(0x3DC003E0 | (i << 10) | v[i])
    seq.append(0x910403FF)  # add sp, sp, #0x100


def _enc_fcvtl(vd: int, vn: int, hi: int) -> int:
    return (0x4E217800 if hi else 0x0E217800) | (vn << 5) | vd


def _enc_fcvtn(vd: int, vn: int, hi: int) -> int:
    return (0x4E216800 if hi else 0x0E216800) | (vn << 5) | vd


def _enc_xtn_h(vd: int, vn: int, hi: int) -> int:
    return (0x4E612800 if hi else 0x0E612800) | (vn << 5) | vd


def _enc_sqxtn_h(vd: int, vn: int, hi: int) -> int:
    return (0x4E614800 if hi else 0x0E614800) | (vn << 5) | vd


def _enc_uqxtn_h(vd: int, vn: int, hi: int) -> int:
    return (0x6E614800 if hi else 0x2E614800) | (vn << 5) | vd


def _enc_sxtl_h(vd: int, vn: int, hi: int) -> int:
    return (0x4F10A400 if hi else 0x0F10A400) | (vn << 5) | vd


def _enc_uxtl_h(vd: int, vn: int, hi: int) -> int:
    return (0x6F10A400 if hi else 0x2F10A400) | (vn << 5) | vd


def _enc_vmov16(vd: int, vn: int) -> int:
    return 0x4EA01C00 | (vn << 16) | (vn << 5) | vd


def _enc_fcvt_s_h(sd: int, hn: int) -> int:
    return 0x1EE24000 | (hn << 5) | sd


def _enc_fcvt_h_s(hd: int, sn: int) -> int:
    return 0x1E23C000 | (sn << 5) | hd


def _fp16_imm8(imm8: int) -> int:
    sign = (imm8 >> 7) & 1
    b = (imm8 >> 6) & 1
    exp5 = ((1 - b) << 4) | (b << 3) | (b << 2) | ((imm8 >> 4) & 3)
    frac10 = (imm8 & 0xF) << 6
    return (sign << 15) | (exp5 << 10) | frac10


def is_advsimd_fp16_3same_vec(w: int) -> bool:
    if (w & 0x9F600400) != 0x0E400400:
        return False
    U = (w >> 29) & 1
    a = (w >> 23) & 1
    op = (w >> 11) & 0x1F
    if op > 7:
        return False
    if not U and not a:
        return op in (0, 1, 2, 3, 4, 6, 7)
    if not U and a:
        return op in (0, 1, 2, 6, 7)
    if U and not a:
        return op in (0, 2, 3, 4, 5, 6, 7)
    return op in (0, 2, 4, 5, 6)


def is_advsimd_fp16_3same_sc(w: int) -> bool:
    if (w & 0xDF600400) != 0x5E400400:
        return False
    U = (w >> 29) & 1
    a = (w >> 23) & 1
    op = (w >> 11) & 0x1F
    if op > 7:
        return False
    if not U and not a:
        return op in (3, 4, 7)
    if not U and a:
        return op == 7
    if U and not a:
        return op in (4, 5)
    return op in (2, 4, 5)


def is_advsimd_fp16_2misc_vec(w: int) -> bool:
    if (w & 0x9F7E0C00) != 0x0E780800:
        return False
    U = (w >> 29) & 1
    a = (w >> 23) & 1
    op = (w >> 12) & 0x1F
    if not a:
        return 0x18 <= op <= 0x1D
    if not U:
        return op in (0x0C, 0x0D, 0x0E, 0x0F, 0x18, 0x19, 0x1A, 0x1B, 0x1D)
    return op in (0x0C, 0x0D, 0x0F, 0x19, 0x1A, 0x1B, 0x1D, 0x1F)


def is_advsimd_fp16_2misc_sc(w: int) -> bool:
    if (w & 0xDF7E0C00) != 0x5E780800:
        return False
    U = (w >> 29) & 1
    a = (w >> 23) & 1
    op = (w >> 12) & 0x1F
    if not a:
        return op in (0x1A, 0x1B, 0x1C, 0x1D)
    if not U:
        return op in (0x0C, 0x0D, 0x0E, 0x1A, 0x1B, 0x1D, 0x1F)
    return op in (0x0C, 0x0D, 0x1A, 0x1B, 0x1D)


def is_advsimd_fp16_elem(w: int) -> bool:
    if (w & 0x9FC00400) != 0x0F000000 and (w & 0xDFC00400) != 0x5F000000:
        return False
    U = (w >> 29) & 1
    op = (w >> 12) & 0xF
    return (op in (1, 5, 9)) if not U else (op == 9)


def is_advsimd_fp16_across(w: int) -> bool:
    if (w & 0xBF7E0C00) != 0x0E300800:
        return False
    return ((w >> 12) & 0x1F) in (0x0C, 0x0F)


def is_advsimd_fp16_pair_sc(w: int) -> bool:
    if (w & 0xFF7E0C00) != 0x5E300800:
        return False
    a = (w >> 23) & 1
    op = (w >> 12) & 0x1F
    return (op in (0x0C, 0x0D, 0x0F)) if not a else (op in (0x0C, 0x0F))


def is_advsimd_fp16_shift(w: int) -> bool:
    if (w & 0x9FF00400) != 0x0F100400 and (w & 0xDFF00400) != 0x5F100400:
        return False
    return ((w >> 11) & 0x1F) in (0x1C, 0x1F)


def is_advsimd_fp16_fmov_imm(w: int) -> bool:
    return (w & 0xBFF8FC00) == 0x0F00FC00


def is_fcadd_vec(w: int) -> bool:
    if (w & 0xBF20EC00) != 0x2E00E400:
        return False
    sz = (w >> 22) & 3
    Q = (w >> 30) & 1
    if sz == 0 or (sz == 3 and not Q):
        return False
    return True


def is_fcmla_vec(w: int) -> bool:
    if (w & 0xBF20E400) != 0x2E00C400:
        return False
    sz = (w >> 22) & 3
    Q = (w >> 30) & 1
    if sz == 0 or (sz == 3 and not Q):
        return False
    return True


def is_fcmla_elem(w: int) -> bool:
    if (w & 0xBF009400) != 0x2F001000:
        return False
    sz = (w >> 22) & 3
    Q = (w >> 30) & 1
    if sz == 1:
        return True
    if sz == 2:
        return Q == 1 and ((w >> 21) & 1) == 0
    return False


def is_rdma_3same(w: int) -> bool:
    if (w & 0xBF20F400) != 0x2E008400 and (w & 0xFF20F400) != 0x7E008400:
        return False
    return ((w >> 22) & 3) in (1, 2)


def is_rdma_elem(w: int) -> bool:
    if (w & 0xBF00D400) != 0x2F00D000 and (w & 0xFF00D400) != 0x7F00D000:
        return False
    return ((w >> 22) & 3) in (1, 2)


def is_neon_v8x_unsupported(w: int) -> bool:
    return (
        is_advsimd_fp16_3same_vec(w)
        or is_advsimd_fp16_3same_sc(w)
        or is_advsimd_fp16_2misc_vec(w)
        or is_advsimd_fp16_2misc_sc(w)
        or is_advsimd_fp16_elem(w)
        or is_advsimd_fp16_across(w)
        or is_advsimd_fp16_pair_sc(w)
        or is_advsimd_fp16_shift(w)
        or is_advsimd_fp16_fmov_imm(w)
        or is_fcadd_vec(w)
        or is_fcmla_vec(w)
        or is_fcmla_elem(w)
        or is_rdma_3same(w)
        or is_rdma_elem(w)
    )


def _emit_merge_even_odd(
    seq: list[int], v_out: int, v_even: int, v_odd: int, s0: int, s1: int, Q: int, sz: int
) -> None:
    if sz == 3:
        if v_out != v_even:
            seq.append(_enc_vmov16(v_out, v_even))
        seq.append(0x6E184400 | (v_odd << 5) | v_out)
        return
    qbit = 0x40000000 if Q else 0
    seq.append(qbit | 0x0E801800 | (v_even << 16) | (v_even << 5) | s0)
    seq.append(qbit | 0x0E805800 | (v_odd << 16) | (v_odd << 5) | s1)
    seq.append(qbit | 0x0E803800 | (s1 << 16) | (s0 << 5) | v_out)


def _emit_swap_pairs(seq: list[int], dst: int, src: int, Q: int, sz: int) -> None:
    if sz == 3:
        seq.append(0x6E004000 | (src << 16) | (src << 5) | dst)
    else:
        seq.append((0x4EA00800 if Q else 0x0EA00800) | (src << 5) | dst)


def _emit_fcadd_core(
    seq: list[int], vd: int, vn: int, vm: int, rot270: bool, Q: int, sz: int,
    t0: int, t1: int, t2: int, s0: int, s1: int
) -> None:
    qbit = 0x40000000 if Q else 0
    szbit = 0x00400000 if sz == 3 else 0
    _emit_swap_pairs(seq, t0, vm, Q, sz)
    seq.append(qbit | szbit | 0x0EA0D400 | (t0 << 16) | (vn << 5) | t1)
    seq.append(qbit | szbit | 0x0E20D400 | (t0 << 16) | (vn << 5) | t2)
    if not rot270:
        _emit_merge_even_odd(seq, vd, t1, t2, s0, s1, Q, sz)
    else:
        _emit_merge_even_odd(seq, vd, t2, t1, s0, s1, Q, sz)


def _emit_fcmla_core(
    seq: list[int], vd: int, vn: int, vm: int, rot: int, Q: int, sz: int,
    t0: int, t1: int, t2: int, t3: int, s0: int, s1: int
) -> None:
    qbit = 0x40000000 if Q else 0
    szbit = 0x00400000 if sz == 3 else 0
    trn_sz = 0x00C00000 if sz == 3 else 0x00800000
    if rot in (0, 2):
        seq.append(qbit | trn_sz | 0x0E002800 | (vn << 16) | (vn << 5) | t0)
        base = 0x0E20CC00 if rot == 0 else 0x0EA0CC00
        seq.append(qbit | szbit | base | (vm << 16) | (t0 << 5) | vd)
        return
    seq.append(qbit | trn_sz | 0x0E006800 | (vn << 16) | (vn << 5) | t0)
    _emit_swap_pairs(seq, t1, vm, Q, sz)
    seq.append(_enc_vmov16(t2, vd))
    seq.append(_enc_vmov16(t3, vd))
    seq.append(qbit | szbit | 0x0EA0CC00 | (t1 << 16) | (t0 << 5) | t2)
    seq.append(qbit | szbit | 0x0E20CC00 | (t1 << 16) | (t0 << 5) | t3)
    if rot == 1:
        _emit_merge_even_odd(seq, vd, t2, t3, s0, s1, Q, sz)
    else:
        _emit_merge_even_odd(seq, vd, t3, t2, s0, s1, Q, sz)


def build_neon_v8x_helper(w: int) -> list[int]:
    seq: list[int] = []

    if is_advsimd_fp16_3same_vec(w):
        Q = (w >> 30) & 1
        U = (w >> 29) & 1
        a = (w >> 23) & 1
        rm = (w >> 16) & 31
        op = (w >> 11) & 0x1F
        rn = (w >> 5) & 31
        rd = w & 31
        is_acc = (not U and op == 1)
        is_cmp = (op == 4 or (U and op == 5))
        is_pair = (bool(U) and (op == 0 or (not a and op == 2) or op == 6))
        f32_base = (w & ~0x007FFFFF) | (a << 23) | 0x4020C000 | (op << 11) | 0x400
        nt = (4 if is_acc else 3) if Q else (3 if is_acc else 2)
        t = pick_vtemps([rd, rn, rm], nt)
        _emit_vsave(seq, t)
        if not Q:
            if is_acc:
                seq.append(_enc_fcvtl(t[2], rd, 0))
                seq.append(_enc_fcvtl(t[0], rn, 0))
                seq.append(_enc_fcvtl(t[1], rm, 0))
                seq.append(f32_base | (t[1] << 16) | (t[0] << 5) | t[2])
                seq.append(_enc_fcvtn(rd, t[2], 0))
            else:
                seq.append(_enc_fcvtl(t[0], rn, 0))
                seq.append(_enc_fcvtl(t[1], rm, 0))
                seq.append(f32_base | (t[1] << 16) | (t[0] << 5) | t[0])
                seq.append(_enc_xtn_h(rd, t[0], 0) if is_cmp else _enc_fcvtn(rd, t[0], 0))
        elif is_pair:
            seq.append(_enc_fcvtl(t[0], rn, 0))
            seq.append(_enc_fcvtl(t[1], rn, 1))
            seq.append(f32_base | (t[1] << 16) | (t[0] << 5) | t[0])
            seq.append(_enc_fcvtn(t[2], t[0], 0))
            seq.append(_enc_fcvtl(t[0], rm, 0))
            seq.append(_enc_fcvtl(t[1], rm, 1))
            seq.append(f32_base | (t[1] << 16) | (t[0] << 5) | t[0])
            seq.append(_enc_fcvtn(t[2], t[0], 1))
            seq.append(_enc_vmov16(rd, t[2]))
        elif is_acc:
            for half in (0, 1):
                seq.append(_enc_fcvtl(t[2], rd, half))
                seq.append(_enc_fcvtl(t[0], rn, half))
                seq.append(_enc_fcvtl(t[1], rm, half))
                seq.append(f32_base | (t[1] << 16) | (t[0] << 5) | t[2])
                seq.append(_enc_fcvtn(t[3], t[2], half))
            seq.append(_enc_vmov16(rd, t[3]))
        else:
            for half in (0, 1):
                seq.append(_enc_fcvtl(t[0], rn, half))
                seq.append(_enc_fcvtl(t[1], rm, half))
                seq.append(f32_base | (t[1] << 16) | (t[0] << 5) | t[0])
                seq.append(_enc_xtn_h(t[2], t[0], half) if is_cmp else _enc_fcvtn(t[2], t[0], half))
            seq.append(_enc_vmov16(rd, t[2]))
        _emit_vrestore(seq, t)
        seq.append(INSN_RET)
        return seq

    if is_advsimd_fp16_3same_sc(w):
        U = (w >> 29) & 1
        a = (w >> 23) & 1
        rm = (w >> 16) & 31
        op = (w >> 11) & 0x1F
        rn = (w >> 5) & 31
        rd = w & 31
        is_cmp = (op == 4 or (U and op == 5))
        f32_base = (w & ~0x007FFFFF) | (a << 23) | 0x0020C000 | (op << 11) | 0x400
        t = pick_vtemps([rd, rn, rm], 2)
        _emit_vsave(seq, t)
        seq.append(_enc_fcvt_s_h(t[0], rn))
        seq.append(_enc_fcvt_s_h(t[1], rm))
        seq.append(f32_base | (t[1] << 16) | (t[0] << 5) | t[0])
        if is_cmp:
            seq.append(_enc_xtn_h(t[0], t[0], 0))
            seq.append(0x6F00E400 | rd)
            seq.append(0x6E020400 | (t[0] << 5) | rd)
        else:
            seq.append(_enc_fcvt_h_s(rd, t[0]))
        _emit_vrestore(seq, t)
        seq.append(INSN_RET)
        return seq

    if is_advsimd_fp16_2misc_vec(w):
        Q = (w >> 30) & 1
        U = (w >> 29) & 1
        a = (w >> 23) & 1
        op = (w >> 12) & 0x1F
        rn = (w >> 5) & 31
        rd = w & 31
        if a and op == 0x0F:
            t = pick_vtemps([rd, rn], 1)
            _emit_vsave(seq, t)
            seq.append((0x4F04A400 if Q else 0x0F04A400) | t[0])
            if not U:
                seq.append((0x4E601C00 if Q else 0x0E601C00) | (t[0] << 16) | (rn << 5) | rd)
            else:
                seq.append((0x6E201C00 if Q else 0x2E201C00) | (t[0] << 16) | (rn << 5) | rd)
            _emit_vrestore(seq, t)
            seq.append(INSN_RET)
            return seq
        is_int_to_fp = (not a and op == 0x1D)
        is_fp_to_int = (op in (0x1A, 0x1B) or (not a and op == 0x1C))
        is_cmp0 = (bool(a) and op in (0x0C, 0x0D, 0x0E))
        f32_base = (w & ~0x007E03FF) | 0x40200000
        t = pick_vtemps([rd, rn], 2 if Q else 1)
        _emit_vsave(seq, t)
        for half in range(Q + 1):
            out_r = t[1] if Q else rd
            if is_int_to_fp:
                seq.append(_enc_uxtl_h(t[0], rn, half) if U else _enc_sxtl_h(t[0], rn, half))
            else:
                seq.append(_enc_fcvtl(t[0], rn, half))
            seq.append(f32_base | (t[0] << 5) | t[0])
            if is_cmp0:
                seq.append(_enc_xtn_h(out_r, t[0], half))
            elif is_fp_to_int:
                seq.append(_enc_uqxtn_h(out_r, t[0], half) if U else _enc_sqxtn_h(out_r, t[0], half))
            else:
                seq.append(_enc_fcvtn(out_r, t[0], half))
        if Q:
            seq.append(_enc_vmov16(rd, t[1]))
        _emit_vrestore(seq, t)
        seq.append(INSN_RET)
        return seq

    if is_advsimd_fp16_2misc_sc(w):
        U = (w >> 29) & 1
        a = (w >> 23) & 1
        op = (w >> 12) & 0x1F
        rn = (w >> 5) & 31
        rd = w & 31
        is_int_to_fp = (not a and op == 0x1D)
        is_fp_to_int = (op in (0x1A, 0x1B) or (not a and op == 0x1C))
        is_cmp0 = (bool(a) and op in (0x0C, 0x0D, 0x0E))
        f32_base = (w & ~0x007E03FF) | 0x00200000
        t = pick_vtemps([rd, rn], 1)
        _emit_vsave(seq, t)
        if is_int_to_fp:
            seq.append(_enc_uxtl_h(t[0], rn, 0) if U else _enc_sxtl_h(t[0], rn, 0))
            seq.append(f32_base | (t[0] << 5) | t[0])
            seq.append(_enc_fcvt_h_s(rd, t[0]))
        else:
            seq.append(_enc_fcvt_s_h(t[0], rn))
            seq.append(f32_base | (t[0] << 5) | t[0])
            if is_cmp0:
                seq.append(_enc_xtn_h(t[0], t[0], 0))
                seq.append(0x6F00E400 | rd)
                seq.append(0x6E020400 | (t[0] << 5) | rd)
            elif is_fp_to_int:
                seq.append((0x7E614800 if U else 0x5E614800) | (t[0] << 5) | rd)
            else:
                seq.append(_enc_fcvt_h_s(rd, t[0]))
        _emit_vrestore(seq, t)
        seq.append(INSN_RET)
        return seq

    if is_advsimd_fp16_elem(w):
        is_sc = bool((w >> 28) & 1)
        Q = (w >> 30) & 1
        U = (w >> 29) & 1
        L = (w >> 21) & 1
        M = (w >> 20) & 1
        rm = (w >> 16) & 0xF
        op = (w >> 12) & 0xF
        H = (w >> 11) & 1
        rn = (w >> 5) & 31
        rd = w & 31
        idx = (H << 2) | (L << 1) | M
        is_acc = (not U and op in (1, 5))
        if not U and op == 1:
            f32_op = 0x4E20CC00
        elif not U and op == 5:
            f32_op = 0x4EA0CC00
        elif not U and op == 9:
            f32_op = 0x6E20DC00
        else:
            f32_op = 0x4E20DC00
        nt = (3 if is_acc else 2) if is_sc else ((4 if is_acc else 3) if Q else (3 if is_acc else 2))
        t = pick_vtemps([rd, rn, rm], nt)
        _emit_vsave(seq, t)
        imm5 = (idx << 2) | 2
        seq.append(0x0E000400 | (imm5 << 16) | (rm << 5) | t[1])
        if is_sc:
            seq.append(_enc_fcvt_s_h(t[1], t[1]))
            seq.append(_enc_fcvt_s_h(t[0], rn))
            if is_acc:
                seq.append(_enc_fcvt_s_h(t[2], rd))
                base = 0x1F000000 if op == 1 else 0x1F008000
                seq.append(base | (t[1] << 16) | (t[2] << 10) | (t[0] << 5) | t[2])
                seq.append(_enc_fcvt_h_s(rd, t[2]))
            elif not U:
                seq.append(0x1E200800 | (t[1] << 16) | (t[0] << 5) | t[0])
                seq.append(_enc_fcvt_h_s(rd, t[0]))
            else:
                seq.append(0x5E20DC00 | (t[1] << 16) | (t[0] << 5) | t[0])
                seq.append(_enc_fcvt_h_s(rd, t[0]))
        else:
            seq.append(_enc_fcvtl(t[1], t[1], 0))
            for half in range(Q + 1):
                out_r = (t[3] if is_acc else t[2]) if Q else rd
                if is_acc:
                    seq.append(_enc_fcvtl(t[2], rd, half))
                    seq.append(_enc_fcvtl(t[0], rn, half))
                    seq.append(f32_op | (t[1] << 16) | (t[0] << 5) | t[2])
                    seq.append(_enc_fcvtn(out_r, t[2], half))
                else:
                    seq.append(_enc_fcvtl(t[0], rn, half))
                    seq.append(f32_op | (t[1] << 16) | (t[0] << 5) | t[0])
                    seq.append(_enc_fcvtn(out_r, t[0], half))
            if Q:
                seq.append(_enc_vmov16(rd, t[3] if is_acc else t[2]))
        _emit_vrestore(seq, t)
        seq.append(INSN_RET)
        return seq

    if is_advsimd_fp16_across(w):
        Q = (w >> 30) & 1
        a = (w >> 23) & 1
        op = (w >> 12) & 0x1F
        rn = (w >> 5) & 31
        rd = w & 31
        f32_v = 0x6E300800 | (a << 23) | (op << 12)
        f32_p = 0x7E300800 | (a << 23) | (op << 12)
        t = pick_vtemps([rd, rn], 2 if Q else 1)
        _emit_vsave(seq, t)
        seq.append(_enc_fcvtl(t[0], rn, 0))
        seq.append(f32_v | (t[0] << 5) | t[0])
        if Q:
            seq.append(_enc_fcvtl(t[1], rn, 1))
            seq.append(f32_v | (t[1] << 5) | t[1])
            seq.append(0x6E0C0400 | (t[1] << 5) | t[0])
            seq.append(f32_p | (t[0] << 5) | t[0])
        seq.append(_enc_fcvt_h_s(rd, t[0]))
        _emit_vrestore(seq, t)
        seq.append(INSN_RET)
        return seq

    if is_advsimd_fp16_pair_sc(w):
        rn = (w >> 5) & 31
        rd = w & 31
        f32_p = (w & ~0x3FF) | 0x20000000
        t = pick_vtemps([rd, rn], 1)
        _emit_vsave(seq, t)
        seq.append(_enc_fcvtl(t[0], rn, 0))
        seq.append(f32_p | (t[0] << 5) | t[0])
        seq.append(_enc_fcvt_h_s(rd, t[0]))
        _emit_vrestore(seq, t)
        seq.append(INSN_RET)
        return seq

    if is_advsimd_fp16_shift(w):
        is_sc = bool((w >> 28) & 1)
        Q = (w >> 30) & 1
        U = (w >> 29) & 1
        op = (w >> 11) & 0x1F
        rn = (w >> 5) & 31
        rd = w & 31
        fbits = 32 - ((w >> 16) & 0x1F)
        imm7_s = 64 - fbits
        is_int_to_fp = (op == 0x1C)
        f32_sh = (w & ~0x007F03FF) | (0 if is_sc else 0x40000000) | (imm7_s << 16)
        nt = 2 if (not is_sc and Q) else 1
        t = pick_vtemps([rd, rn], nt)
        _emit_vsave(seq, t)
        if is_sc:
            if is_int_to_fp:
                seq.append(_enc_uxtl_h(t[0], rn, 0) if U else _enc_sxtl_h(t[0], rn, 0))
                seq.append(f32_sh | (t[0] << 5) | t[0])
                seq.append(_enc_fcvt_h_s(rd, t[0]))
            else:
                seq.append(_enc_fcvt_s_h(t[0], rn))
                seq.append(f32_sh | (t[0] << 5) | t[0])
                seq.append((0x7E614800 if U else 0x5E614800) | (t[0] << 5) | rd)
        else:
            for half in range(Q + 1):
                out_r = t[1] if Q else rd
                if is_int_to_fp:
                    seq.append(_enc_uxtl_h(t[0], rn, half) if U else _enc_sxtl_h(t[0], rn, half))
                    seq.append(f32_sh | (t[0] << 5) | t[0])
                    seq.append(_enc_fcvtn(out_r, t[0], half))
                else:
                    seq.append(_enc_fcvtl(t[0], rn, half))
                    seq.append(f32_sh | (t[0] << 5) | t[0])
                    seq.append(_enc_uqxtn_h(out_r, t[0], half) if U else _enc_sqxtn_h(out_r, t[0], half))
            if Q:
                seq.append(_enc_vmov16(rd, t[1]))
        _emit_vrestore(seq, t)
        seq.append(INSN_RET)
        return seq

    if is_advsimd_fp16_fmov_imm(w):
        Q = (w >> 30) & 1
        rd = w & 31
        imm8 = (((w >> 16) & 7) << 5) | ((w >> 5) & 0x1F)
        bits16 = _fp16_imm8(imm8)
        seq.append(0xD10403FF)
        seq.append(0xF90003E9)
        seq.append(0x52800009 | (bits16 << 5))
        seq.append((0x4E020C00 if Q else 0x0E020C00) | (9 << 5) | rd)
        seq.append(0xF94003E9)
        seq.append(0x910403FF)
        seq.append(INSN_RET)
        return seq

    if is_fcadd_vec(w):
        Q = (w >> 30) & 1
        sz = (w >> 22) & 3
        rm = (w >> 16) & 31
        rot270 = bool((w >> 12) & 1)
        rn = (w >> 5) & 31
        rd = w & 31
        if sz == 1:
            nt = 8 if Q else 7
            t = pick_vtemps([rd, rn, rm], nt)
            _emit_vsave(seq, t)
            for half in range(Q + 1):
                out_r = t[7] if Q else rd
                seq.append(_enc_fcvtl(t[5], rn, half))
                seq.append(_enc_fcvtl(t[6], rm, half))
                _emit_fcadd_core(seq, t[5], t[5], t[6], rot270, 1, 2, t[0], t[1], t[2], t[3], t[4])
                seq.append(_enc_fcvtn(out_r, t[5], half))
            if Q:
                seq.append(_enc_vmov16(rd, t[7]))
            _emit_vrestore(seq, t)
        else:
            nt = 3 if sz == 3 else 5
            t = pick_vtemps([rd, rn, rm], nt)
            _emit_vsave(seq, t)
            _emit_fcadd_core(seq, rd, rn, rm, rot270, Q, sz, t[0], t[1], t[2], t[0] if sz == 3 else t[3], t[0] if sz == 3 else t[4])
            _emit_vrestore(seq, t)
        seq.append(INSN_RET)
        return seq

    if is_fcmla_vec(w) or is_fcmla_elem(w):
        is_elem = is_fcmla_elem(w)
        Q = (w >> 30) & 1
        sz = (w >> 22) & 3
        rn = (w >> 5) & 31
        rd = w & 31
        idx = 0
        if is_elem:
            L = (w >> 21) & 1
            M = (w >> 20) & 1
            H = (w >> 11) & 1
            rot = (w >> 13) & 3
            if sz == 2:
                rm = (M << 4) | ((w >> 16) & 0xF)
                idx = H
            else:
                rm = (w >> 16) & 0xF
                idx = (H << 1) | L
        else:
            rm = (w >> 16) & 31
            rot = (w >> 11) & 3
        if sz == 1:
            nt = 8 if Q else 7
            t = pick_vtemps([rd, rn, rm], nt)
            _emit_vsave(seq, t)
            if is_elem:
                imm5 = (idx << 3) | 4
                seq.append(0x0E000400 | (imm5 << 16) | (rm << 5) | t[5])
                seq.append(_enc_fcvtl(t[5], t[5], 0))
            for half in range(Q + 1):
                out_r = t[7] if Q else rd
                seq.append(_enc_fcvtl(t[6], rd, half))
                seq.append(_enc_fcvtl(t[4], rn, half))
                if not is_elem:
                    seq.append(_enc_fcvtl(t[5], rm, half))
                _emit_fcmla_core(seq, t[6], t[4], t[5], rot, 1, 2, t[0], t[1], t[2], t[3], t[0], t[1])
                seq.append(_enc_fcvtn(out_r, t[6], half))
            if Q:
                seq.append(_enc_vmov16(rd, t[7]))
            _emit_vrestore(seq, t)
        else:
            nt = 5 if is_elem else 4
            t = pick_vtemps([rd, rn, rm], nt)
            _emit_vsave(seq, t)
            vm_use = rm
            if is_elem:
                imm5 = (idx << 4) | 8
                seq.append(0x4E000400 | (imm5 << 16) | (rm << 5) | t[4])
                vm_use = t[4]
            _emit_fcmla_core(seq, rd, rn, vm_use, rot, Q, sz, t[0], t[1], t[2], t[3], t[0], t[1])
            _emit_vrestore(seq, t)
        seq.append(INSN_RET)
        return seq

    if is_rdma_3same(w) or is_rdma_elem(w):
        is_elem = is_rdma_elem(w)
        is_sc = bool((w >> 28) & 1)
        Q = (w >> 30) & 1
        sz = (w >> 22) & 3
        rn = (w >> 5) & 31
        rd = w & 31
        idx = 0
        if is_elem:
            is_sub = bool((w >> 13) & 1)
            L = (w >> 21) & 1
            M = (w >> 20) & 1
            H = (w >> 11) & 1
            if sz == 1:
                rm = (w >> 16) & 0xF
                idx = (H << 2) | (L << 1) | M
            else:
                rm = (M << 4) | ((w >> 16) & 0xF)
                idx = (H << 1) | L
        else:
            is_sub = bool((w >> 11) & 1)
            rm = (w >> 16) & 31
        t = pick_vtemps([rd, rn, rm], 4)
        _emit_vsave(seq, t)
        vm_use = rm
        if is_elem:
            imm5 = ((idx << 2) | 2) if sz == 1 else ((idx << 3) | 4)
            base_dup = 0x5E000400 if is_sc else (0x4E000400 if Q else 0x0E000400)
            seq.append(base_dup | (imm5 << 16) | (rm << 5) | t[3])
            vm_use = t[3]
        shll_op = 0x2E613800 if sz == 1 else 0x2EA13800
        dmull_op = 0x0E60D000 if sz == 1 else 0x0EA0D000
        acc_op = (0x4EA02C00 if is_sub else 0x4EA00C00) if sz == 1 else (0x4EE02C00 if is_sub else 0x4EE00C00)
        rshrn_op = 0x0F109C00 if sz == 1 else 0x0F209C00
        if is_sc:
            seq.append(shll_op | (rd << 5) | t[0])
            seq.append(dmull_op | (vm_use << 16) | (rn << 5) | t[1])
            seq.append(acc_op | (t[1] << 16) | (t[0] << 5) | t[0])
            seq.append(rshrn_op | (t[0] << 5) | t[2])
            seq.append(0x6F00E400 | rd)
            ins_imm5 = 2 if sz == 1 else 4
            seq.append(0x6E000400 | (ins_imm5 << 16) | (t[2] << 5) | rd)
        else:
            for half in range(Q + 1):
                hbit = 0x40000000 if half else 0
                out_r = t[2] if Q else rd
                seq.append(hbit | shll_op | (rd << 5) | t[0])
                seq.append(hbit | dmull_op | (vm_use << 16) | (rn << 5) | t[1])
                seq.append(acc_op | (t[1] << 16) | (t[0] << 5) | t[0])
                seq.append(hbit | rshrn_op | (t[0] << 5) | out_r)
            if Q:
                seq.append(_enc_vmov16(rd, t[2]))
        _emit_vrestore(seq, t)
        seq.append(INSN_RET)
        return seq

    raise ValueError(f"Unsupported NEON v8.x opcode: {w:#010x}")

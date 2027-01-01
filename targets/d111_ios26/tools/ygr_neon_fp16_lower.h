/*
 * ygr_neon_fp16_lower.h — Exact ARMv8.1 RDMA, ARMv8.2 AdvSIMD FP16, and ARMv8.3 FCMA
 * instruction classifiers and ARMv8.0-A (Apple A10 / T8010) helper lowering.
 *
 * All bitmasks and encodings are verified against `clang -arch arm64 -march=armv8.3-a+fp16`
 * and live ARM64 CPU differential execution tests.
 */
#ifndef YGR_NEON_FP16_LOWER_H
#define YGR_NEON_FP16_LOWER_H

#include <stdint.h>

#ifndef YGR_INSN_RET
#define YGR_INSN_RET 0xD65F03C0u
#endif

/* Pick `need` distinct vector registers (0..31) avoiding `avoid[0..navoid-1]`. */
static inline void ygr_pick_vtemps(const uint32_t *avoid, int navoid, uint32_t *out, int need) {
    int got = 0;
    for (uint32_t r = 24; r <= 31 && got < need; r++) {
        int bad = 0;
        for (int i = 0; i < navoid; i++) if (avoid[i] == r) { bad = 1; break; }
        if (!bad) out[got++] = r;
    }
    for (uint32_t r = 16; r <= 23 && got < need; r++) {
        int bad = 0;
        for (int i = 0; i < navoid; i++) if (avoid[i] == r) { bad = 1; break; }
        if (!bad) out[got++] = r;
    }
    for (uint32_t r = 0; r <= 15 && got < need; r++) {
        int bad = 0;
        for (int i = 0; i < navoid; i++) if (avoid[i] == r) { bad = 1; break; }
        if (!bad) out[got++] = r;
    }
}

/* Red-zone-safe 256-byte frame (sub sp, sp, #0x100) saving/restoring `cnt` Q registers (cnt <= 8). */
static inline int ygr_emit_vsave(uint32_t *seq, int n, const uint32_t *v, int cnt) {
    seq[n++] = 0xD10403FFu; /* sub sp, sp, #0x100 */
    int i = 0;
    for (; i + 1 < cnt; i += 2) {
        uint32_t imm7 = (uint32_t)i; /* offset = i * 16 bytes -> stp q imm7 = offset / 16 = i */
        seq[n++] = 0xAD0003E0u | (imm7 << 15) | (v[i + 1] << 10) | v[i];
    }
    if (i < cnt) {
        uint32_t imm12 = (uint32_t)i; /* str q [sp, #(i*16)] -> imm12 = i */
        seq[n++] = 0x3D8003E0u | (imm12 << 10) | v[i];
    }
    return n;
}

static inline int ygr_emit_vrestore(uint32_t *seq, int n, const uint32_t *v, int cnt) {
    int i = 0;
    for (; i + 1 < cnt; i += 2) {
        uint32_t imm7 = (uint32_t)i;
        seq[n++] = 0xAD4003E0u | (imm7 << 15) | (v[i + 1] << 10) | v[i];
    }
    if (i < cnt) {
        uint32_t imm12 = (uint32_t)i;
        seq[n++] = 0x3DC003E0u | (imm12 << 10) | v[i];
    }
    seq[n++] = 0x910403FFu; /* add sp, sp, #0x100 */
    return n;
}

/* Base ARMv8.0-A AdvSIMD helpers */
static inline uint32_t enc_fcvtl(uint32_t vd, uint32_t vn, int hi) {
    return (hi ? 0x4E217800u : 0x0E217800u) | (vn << 5) | vd; /* fcvtl / fcvtl2 .4s, .4h/.8h */
}
static inline uint32_t enc_fcvtn(uint32_t vd, uint32_t vn, int hi) {
    return (hi ? 0x4E216800u : 0x0E216800u) | (vn << 5) | vd; /* fcvtn / fcvtn2 .4h/.8h, .4s */
}
static inline uint32_t enc_xtn_h(uint32_t vd, uint32_t vn, int hi) {
    return (hi ? 0x4E612800u : 0x0E612800u) | (vn << 5) | vd; /* xtn / xtn2 .4h/.8h, .4s */
}
static inline uint32_t enc_sqxtn_h(uint32_t vd, uint32_t vn, int hi) {
    return (hi ? 0x4E614800u : 0x0E614800u) | (vn << 5) | vd; /* sqxtn / sqxtn2 .4h/.8h, .4s */
}
static inline uint32_t enc_uqxtn_h(uint32_t vd, uint32_t vn, int hi) {
    return (hi ? 0x6E614800u : 0x2E614800u) | (vn << 5) | vd; /* uqxtn / uqxtn2 .4h/.8h, .4s */
}
static inline uint32_t enc_sxtl_h(uint32_t vd, uint32_t vn, int hi) {
    return (hi ? 0x4F10A400u : 0x0F10A400u) | (vn << 5) | vd; /* sxtl / sxtl2 .4s, .4h/.8h (sshll #0) */
}
static inline uint32_t enc_uxtl_h(uint32_t vd, uint32_t vn, int hi) {
    return (hi ? 0x6F10A400u : 0x2F10A400u) | (vn << 5) | vd; /* uxtl / uxtl2 .4s, .4h/.8h (ushll #0) */
}
static inline uint32_t enc_vmov16(uint32_t vd, uint32_t vn) {
    return 0x4EA01C00u | (vn << 16) | (vn << 5) | vd; /* orr vd.16b, vn.16b, vn.16b */
}
static inline uint32_t enc_fcvt_s_h(uint32_t sd, uint32_t hn) {
    return 0x1EE24000u | (hn << 5) | sd; /* fcvt sd, hn */
}
static inline uint32_t enc_fcvt_h_s(uint32_t hd, uint32_t sn) {
    return 0x1E23C000u | (sn << 5) | hd; /* fcvt hd, sn */
}

/* ============================================================================
 * 1. Exact Classifiers (ZERO ARMv8.0-A false positives)
 * ============================================================================ */

/* AdvSIMD Vector FP16 3-same */
static inline int ygr_is_advsimd_fp16_3same_vec(uint32_t w) {
    if ((w & 0x9F600400u) != 0x0E400400u) return 0;
    uint32_t U = (w >> 29) & 1u;
    uint32_t a = (w >> 23) & 1u;
    uint32_t op = (w >> 11) & 0x1Fu;
    if (op > 7u) return 0;
    if (!U && !a) return (op == 0u || op == 1u || op == 2u || op == 3u || op == 4u || op == 6u || op == 7u);
    if (!U &&  a) return (op == 0u || op == 1u || op == 2u || op == 6u || op == 7u);
    if ( U && !a) return (op == 0u || op == 2u || op == 3u || op == 4u || op == 5u || op == 6u || op == 7u);
    return (op == 0u || op == 2u || op == 4u || op == 5u || op == 6u);
}

/* AdvSIMD Scalar FP16 3-same */
static inline int ygr_is_advsimd_fp16_3same_sc(uint32_t w) {
    if ((w & 0xDF600400u) != 0x5E400400u) return 0;
    uint32_t U = (w >> 29) & 1u;
    uint32_t a = (w >> 23) & 1u;
    uint32_t op = (w >> 11) & 0x1Fu;
    if (op > 7u) return 0;
    if (!U && !a) return (op == 3u || op == 4u || op == 7u); /* fmulx, fcmeq, frecps */
    if (!U &&  a) return (op == 7u);                         /* frsqrts */
    if ( U && !a) return (op == 4u || op == 5u);             /* fcmge, facge */
    return (op == 2u || op == 4u || op == 5u);               /* fabd, fcmgt, facgt */
}

/* AdvSIMD Vector FP16 2-reg misc */
static inline int ygr_is_advsimd_fp16_2misc_vec(uint32_t w) {
    if ((w & 0x9F7E0C00u) != 0x0E780800u) return 0;
    uint32_t U = (w >> 29) & 1u;
    uint32_t a = (w >> 23) & 1u;
    uint32_t op = (w >> 12) & 0x1Fu;
    if (!a) {
        return (op >= 0x18u && op <= 0x1Du); /* frintn/a, frintm/x, fcvtns/u, fcvtms/u, fcvtas/u, scvtf/ucvtf */
    }
    if (!U) {
        return (op == 0x0Cu || op == 0x0Du || op == 0x0Eu || op == 0x0Fu ||
                op == 0x18u || op == 0x19u || op == 0x1Au || op == 0x1Bu || op == 0x1Du);
    }
    return (op == 0x0Cu || op == 0x0Du || op == 0x0Fu ||
            op == 0x19u || op == 0x1Au || op == 0x1Bu || op == 0x1Du || op == 0x1Fu); /* incl fsqrt */
}

/* AdvSIMD Scalar FP16 2-reg misc */
static inline int ygr_is_advsimd_fp16_2misc_sc(uint32_t w) {
    if ((w & 0xDF7E0C00u) != 0x5E780800u) return 0;
    uint32_t U = (w >> 29) & 1u;
    uint32_t a = (w >> 23) & 1u;
    uint32_t op = (w >> 12) & 0x1Fu;
    if (!a) {
        return (op == 0x1Au || op == 0x1Bu || op == 0x1Cu || op == 0x1Du); /* fcvtns/u, fcvtms/u, fcvtas/u, scvtf/ucvtf */
    }
    if (!U) {
        return (op == 0x0Cu || op == 0x0Du || op == 0x0Eu ||
                op == 0x1Au || op == 0x1Bu || op == 0x1Du || op == 0x1Fu); /* incl frecpx */
    }
    return (op == 0x0Cu || op == 0x0Du || op == 0x1Au || op == 0x1Bu || op == 0x1Du);
}

/* AdvSIMD Vector/Scalar FP16 by-element (fmla, fmls, fmul, fmulx) */
static inline int ygr_is_advsimd_fp16_elem(uint32_t w) {
    int is_vec = ((w & 0x9FC00400u) == 0x0F000000u);
    int is_sc  = ((w & 0xDFC00400u) == 0x5F000000u);
    if (!is_vec && !is_sc) return 0;
    uint32_t U = (w >> 29) & 1u;
    uint32_t op = (w >> 12) & 0xFu;
    if (!U) return (op == 1u || op == 5u || op == 9u); /* fmla, fmls, fmul */
    return (op == 9u);                                  /* fmulx */
}

/* AdvSIMD Vector Across-lanes FP16 (fmaxv/fminv/fmaxnmv/fminnmv .4h/.8h) — U MUST be 0! */
static inline int ygr_is_advsimd_fp16_across(uint32_t w) {
    if ((w & 0xBF7E0C00u) != 0x0E300800u) return 0;
    uint32_t op = (w >> 12) & 0x1Fu;
    return (op == 0x0Cu || op == 0x0Fu);
}

/* AdvSIMD Scalar Pairwise FP16 (faddp/fmaxp/fminp/fmaxnmp/fminnmp h, v.2h) — U MUST be 0! */
static inline int ygr_is_advsimd_fp16_pair_sc(uint32_t w) {
    if ((w & 0xFF7E0C00u) != 0x5E300800u) return 0;
    uint32_t a = (w >> 23) & 1u;
    uint32_t op = (w >> 12) & 0x1Fu;
    if (!a) return (op == 0x0Cu || op == 0x0Du || op == 0x0Fu);
    return (op == 0x0Cu || op == 0x0Fu);
}

/* AdvSIMD Vector/Scalar FP16 shift-by-imm fixed-point (immh=001x -> bits[22:20]=001) */
static inline int ygr_is_advsimd_fp16_shift(uint32_t w) {
    int is_vec = ((w & 0x9FF00400u) == 0x0F100400u);
    int is_sc  = ((w & 0xDFF00400u) == 0x5F100400u);
    if (!is_vec && !is_sc) return 0;
    uint32_t op = (w >> 11) & 0x1Fu;
    return (op == 0x1Cu || op == 0x1Fu); /* scvtf/ucvtf or fcvtzs/fcvtzu */
}

/* AdvSIMD Vector FMOV .4h/.8h #imm8 */
static inline int ygr_is_advsimd_fp16_fmov_imm(uint32_t w) {
    return (w & 0xBFF8FC00u) == 0x0F00FC00u;
}

/* ARMv8.3 FCMA: FCADD vector, FCMLA vector, FCMLA by-element */
static inline int ygr_is_fcadd_vec(uint32_t w) {
    if ((w & 0xBF20EC00u) != 0x2E00E400u) return 0;
    uint32_t sz = (w >> 22) & 3u;
    uint32_t Q  = (w >> 30) & 1u;
    if (sz == 0u) return 0;
    if (sz == 3u && !Q) return 0; /* .2d requires Q=1 */
    return 1;
}

static inline int ygr_is_fcmla_vec(uint32_t w) {
    if ((w & 0xBF20E400u) != 0x2E00C400u) return 0;
    uint32_t sz = (w >> 22) & 3u;
    uint32_t Q  = (w >> 30) & 1u;
    if (sz == 0u) return 0;
    if (sz == 3u && !Q) return 0;
    return 1;
}

static inline int ygr_is_fcmla_elem(uint32_t w) {
    if ((w & 0xBF009400u) != 0x2F001000u) return 0;
    uint32_t sz = (w >> 22) & 3u;
    uint32_t Q  = (w >> 30) & 1u;
    if (sz == 1u) return 1;
    if (sz == 2u) return (Q == 1u && ((w >> 21) & 1u) == 0u); /* .4s requires Q=1, L=0 */
    return 0;
}

/* ARMv8.1 RDMA: SQRDMLAH / SQRDMLSH (vector/scalar, 3-same / by-element) */
static inline int ygr_is_rdma_3same(uint32_t w) {
    int is_vec = ((w & 0xBF20F400u) == 0x2E008400u);
    int is_sc  = ((w & 0xFF20F400u) == 0x7E008400u);
    if (!is_vec && !is_sc) return 0;
    uint32_t sz = (w >> 22) & 3u;
    return (sz == 1u || sz == 2u);
}

static inline int ygr_is_rdma_elem(uint32_t w) {
    int is_vec = ((w & 0xBF00D400u) == 0x2F00D000u);
    int is_sc  = ((w & 0xFF00D400u) == 0x7F00D000u);
    if (!is_vec && !is_sc) return 0;
    uint32_t sz = (w >> 22) & 3u;
    return (sz == 1u || sz == 2u);
}

static inline int ygr_is_neon_v8x_unsupported(uint32_t w) {
    return ygr_is_advsimd_fp16_3same_vec(w) ||
           ygr_is_advsimd_fp16_3same_sc(w)  ||
           ygr_is_advsimd_fp16_2misc_vec(w) ||
           ygr_is_advsimd_fp16_2misc_sc(w)  ||
           ygr_is_advsimd_fp16_elem(w)      ||
           ygr_is_advsimd_fp16_across(w)    ||
           ygr_is_advsimd_fp16_pair_sc(w)   ||
           ygr_is_advsimd_fp16_shift(w)     ||
           ygr_is_advsimd_fp16_fmov_imm(w)  ||
           ygr_is_fcadd_vec(w)              ||
           ygr_is_fcmla_vec(w)              ||
           ygr_is_fcmla_elem(w)             ||
           ygr_is_rdma_3same(w)             ||
           ygr_is_rdma_elem(w);
}

/* ============================================================================
 * 2. Exact ARMv8.0-A Lowering Builders
 * ============================================================================ */

/* Emit merge of even lanes from v_even and odd lanes from v_odd into v_out (.2s/.4s or .2d).
 * For .2s/.4s uses uzp1/uzp2/zip1 (needs 2 scratch regs s0, s1 distinct from v_even/v_odd/v_out). */
static inline int ygr_emit_merge_even_odd(uint32_t *seq, int n, uint32_t v_out,
                                          uint32_t v_even, uint32_t v_odd,
                                          uint32_t s0, uint32_t s1, int Q, uint32_t sz) {
    if (sz == 3u) {
        /* .2d: v_out.d[0] = v_even.d[0], v_out.d[1] = v_odd.d[1] -> trn1/ins */
        if (v_out != v_even) seq[n++] = enc_vmov16(v_out, v_even);
        /* ins v_out.d[1], v_odd.d[1]: 0110 1110 0001 1000 0100 0100 Rn Rd -> 0x6E184400 */
        seq[n++] = 0x6E184400u | (v_odd << 5) | v_out;
        return n;
    }
    /* .2s (Q=0) or .4s (Q=1): sz=2 -> size bits[23:22]=10 (0x00800000) */
    uint32_t qbit = Q ? 0x40000000u : 0u;
    /* uzp1 s0, v_even, v_even: 0 Q 0 01110 10 0 Rm 000110 Rn Rd = 0x0E801800 */
    seq[n++] = qbit | 0x0E801800u | (v_even << 16) | (v_even << 5) | s0;
    /* uzp2 s1, v_odd, v_odd:   0 Q 0 01110 10 0 Rm 010110 Rn Rd = 0x0E805800 */
    seq[n++] = qbit | 0x0E805800u | (v_odd << 16) | (v_odd << 5) | s1;
    /* zip1 v_out, s0, s1:      0 Q 0 01110 10 0 Rm 001110 Rn Rd = 0x0E803800 */
    seq[n++] = qbit | 0x0E803800u | (s1 << 16) | (s0 << 5) | v_out;
    return n;
}

/* Emit swap of adjacent pairs (r, i) -> (i, r) into dst from src */
static inline int ygr_emit_swap_pairs(uint32_t *seq, int n, uint32_t dst, uint32_t src, int Q, uint32_t sz) {
    if (sz == 3u) {
        /* .2d: ext dst.16b, src.16b, src.16b, #8 -> 0x6E004000 | (src<<16) | (src<<5) | dst */
        seq[n++] = 0x6E004000u | (src << 16) | (src << 5) | dst;
    } else {
        /* .2s (Q=0) or .4s (Q=1): rev64 dst.2s/.4s, src.2s/.4s -> 0x0EA00800 | (Q<<30) */
        seq[n++] = (Q ? 0x4EA00800u : 0x0EA00800u) | (src << 5) | dst;
    }
    return n;
}

/* Emit .2s/.4s/.2d FCADD core: dst = fcadd(vn, vm, rot90_or_270). Uses 3 scratch regs t0,t1,t2 + s0,s1. */
static inline int ygr_emit_fcadd_core(uint32_t *seq, int n, uint32_t vd, uint32_t vn, uint32_t vm,
                                      int rot270, int Q, uint32_t sz,
                                      uint32_t t0, uint32_t t1, uint32_t t2, uint32_t s0, uint32_t s1) {
    uint32_t qbit = Q ? 0x40000000u : 0u;
    uint32_t szbit = (sz == 3u) ? 0x00400000u : 0u;
    n = ygr_emit_swap_pairs(seq, n, t0, vm, Q, sz);
    /* t1 = fsub(vn, t0) : 0 Q 0 01110 1 sz 1 Rm 110101 Rn Rd = 0x0EA0D400 */
    seq[n++] = qbit | szbit | 0x0EA0D400u | (t0 << 16) | (vn << 5) | t1;
    /* t2 = fadd(vn, t0) : 0 Q 0 01110 0 sz 1 Rm 110101 Rn Rd = 0x0E20D400 */
    seq[n++] = qbit | szbit | 0x0E20D400u | (t0 << 16) | (vn << 5) | t2;
    if (!rot270) {
        /* #90: even = fsub, odd = fadd */
        n = ygr_emit_merge_even_odd(seq, n, vd, t1, t2, s0, s1, Q, sz);
    } else {
        /* #270: even = fadd, odd = fsub */
        n = ygr_emit_merge_even_odd(seq, n, vd, t2, t1, s0, s1, Q, sz);
    }
    return n;
}

/* Emit .2s/.4s/.2d FCMLA core: vd = fcmla(vd, vn, vm, rot).
 * Uses scratch regs t0,t1,t2,t3,s0,s1 (distinct from vd,vn,vm). */
static inline int ygr_emit_fcmla_core(uint32_t *seq, int n, uint32_t vd, uint32_t vn, uint32_t vm,
                                      uint32_t rot, int Q, uint32_t sz,
                                      uint32_t t0, uint32_t t1, uint32_t t2, uint32_t t3,
                                      uint32_t s0, uint32_t s1) {
    uint32_t qbit = Q ? 0x40000000u : 0u;
    uint32_t szbit = (sz == 3u) ? 0x00400000u : 0u;
    uint32_t trn_sz = (sz == 3u) ? 0x00C00000u : 0x00800000u; /* bits[23:22] = 11 (.2d) or 10 (.2s/.4s) */
    if (rot == 0u || rot == 2u) {
        /* trn1 t0, vn, vn: 0 Q 0 01110 sz 0 Rm 001010 Rn Rd = 0x0E002800 */
        seq[n++] = qbit | trn_sz | 0x0E002800u | (vn << 16) | (vn << 5) | t0;
        /* rot==0: fmla vd, t0, vm (0x0E20CC00); rot==2: fmls vd, t0, vm (0x0EA0CC00) */
        uint32_t base = (rot == 0u) ? 0x0E20CC00u : 0x0EA0CC00u;
        seq[n++] = qbit | szbit | base | (vm << 16) | (t0 << 5) | vd;
        return n;
    }
    /* rot == 1 (#90) or rot == 3 (#270) */
    /* trn2 t0, vn, vn: 0 Q 0 01110 sz 0 Rm 011010 Rn Rd = 0x0E006800 */
    seq[n++] = qbit | trn_sz | 0x0E006800u | (vn << 16) | (vn << 5) | t0;
    n = ygr_emit_swap_pairs(seq, n, t1, vm, Q, sz);
    seq[n++] = enc_vmov16(t2, vd);
    seq[n++] = enc_vmov16(t3, vd);
    /* t2 = fmls(t2, t0, t1), t3 = fmla(t3, t0, t1) */
    seq[n++] = qbit | szbit | 0x0EA0CC00u | (t1 << 16) | (t0 << 5) | t2;
    seq[n++] = qbit | szbit | 0x0E20CC00u | (t1 << 16) | (t0 << 5) | t3;
    if (rot == 1u) {
        /* #90: even = fmls, odd = fmla */
        n = ygr_emit_merge_even_odd(seq, n, vd, t2, t3, s0, s1, Q, sz);
    } else {
        /* #270: even = fmla, odd = fmls */
        n = ygr_emit_merge_even_odd(seq, n, vd, t3, t2, s0, s1, Q, sz);
    }
    return n;
}

static inline uint16_t ygr_fp16_imm8(uint32_t imm8) {
    uint32_t sign = (imm8 >> 7) & 1u;
    uint32_t b = (imm8 >> 6) & 1u;
    uint32_t exp5 = ((1u - b) << 4) | (b << 3) | (b << 2) | ((imm8 >> 4) & 3u);
    uint32_t frac10 = (imm8 & 0xFu) << 6;
    return (uint16_t)((sign << 15) | (exp5 << 10) | frac10);
}

static inline int ygr_build_neon_v8x_helper(uint32_t w, uint32_t *seq) {
    int n = 0;

    /* --- 1. AdvSIMD Vector FP16 3-same --- */
    if (ygr_is_advsimd_fp16_3same_vec(w)) {
        uint32_t Q  = (w >> 30) & 1u;
        uint32_t U  = (w >> 29) & 1u;
        uint32_t a  = (w >> 23) & 1u;
        uint32_t rm = (w >> 16) & 31u;
        uint32_t op = (w >> 11) & 0x1Fu;
        uint32_t rn = (w >> 5)  & 31u;
        uint32_t rd =  w        & 31u;
        int is_acc  = (!U && op == 1u);                                      /* fmla, fmls */
        int is_cmp  = (op == 4u || (U && op == 5u));                         /* fcmeq/ge/gt, facge/gt */
        int is_pair = (U && (op == 0u || (!a && op == 2u) || op == 6u));     /* fmaxnmp/fminnmp/faddp/fmaxp/fminp */
        uint32_t f32_base = (w & ~0x007FFFFFu) | (a << 23) | 0x4020C000u | (op << 11) | 0x400u;

        uint32_t avoid[3] = {rd, rn, rm};
        uint32_t t[4];
        int nt = Q ? (is_acc ? 4 : 3) : (is_acc ? 3 : 2);
        ygr_pick_vtemps(avoid, 3, t, nt);
        n = ygr_emit_vsave(seq, n, t, nt);

        if (!Q) {
            if (is_acc) {
                seq[n++] = enc_fcvtl(t[2], rd, 0);
                seq[n++] = enc_fcvtl(t[0], rn, 0);
                seq[n++] = enc_fcvtl(t[1], rm, 0);
                seq[n++] = f32_base | (t[1] << 16) | (t[0] << 5) | t[2];
                seq[n++] = enc_fcvtn(rd, t[2], 0);
            } else {
                seq[n++] = enc_fcvtl(t[0], rn, 0);
                seq[n++] = enc_fcvtl(t[1], rm, 0);
                seq[n++] = f32_base | (t[1] << 16) | (t[0] << 5) | t[0];
                seq[n++] = is_cmp ? enc_xtn_h(rd, t[0], 0) : enc_fcvtn(rd, t[0], 0);
            }
        } else if (is_pair) {
            /* .8h pairwise: low 4 from (vn_lo, vn_hi), high 4 from (vm_lo, vm_hi) */
            seq[n++] = enc_fcvtl(t[0], rn, 0);
            seq[n++] = enc_fcvtl(t[1], rn, 1);
            seq[n++] = f32_base | (t[1] << 16) | (t[0] << 5) | t[0];
            seq[n++] = enc_fcvtn(t[2], t[0], 0);
            seq[n++] = enc_fcvtl(t[0], rm, 0);
            seq[n++] = enc_fcvtl(t[1], rm, 1);
            seq[n++] = f32_base | (t[1] << 16) | (t[0] << 5) | t[0];
            seq[n++] = enc_fcvtn(t[2], t[0], 1);
            seq[n++] = enc_vmov16(rd, t[2]);
        } else if (is_acc) {
            seq[n++] = enc_fcvtl(t[2], rd, 0);
            seq[n++] = enc_fcvtl(t[0], rn, 0);
            seq[n++] = enc_fcvtl(t[1], rm, 0);
            seq[n++] = f32_base | (t[1] << 16) | (t[0] << 5) | t[2];
            seq[n++] = enc_fcvtn(t[3], t[2], 0);
            seq[n++] = enc_fcvtl(t[2], rd, 1);
            seq[n++] = enc_fcvtl(t[0], rn, 1);
            seq[n++] = enc_fcvtl(t[1], rm, 1);
            seq[n++] = f32_base | (t[1] << 16) | (t[0] << 5) | t[2];
            seq[n++] = enc_fcvtn(t[3], t[2], 1);
            seq[n++] = enc_vmov16(rd, t[3]);
        } else {
            seq[n++] = enc_fcvtl(t[0], rn, 0);
            seq[n++] = enc_fcvtl(t[1], rm, 0);
            seq[n++] = f32_base | (t[1] << 16) | (t[0] << 5) | t[0];
            seq[n++] = is_cmp ? enc_xtn_h(t[2], t[0], 0) : enc_fcvtn(t[2], t[0], 0);
            seq[n++] = enc_fcvtl(t[0], rn, 1);
            seq[n++] = enc_fcvtl(t[1], rm, 1);
            seq[n++] = f32_base | (t[1] << 16) | (t[0] << 5) | t[0];
            seq[n++] = is_cmp ? enc_xtn_h(t[2], t[0], 1) : enc_fcvtn(t[2], t[0], 1);
            seq[n++] = enc_vmov16(rd, t[2]);
        }
        n = ygr_emit_vrestore(seq, n, t, nt);
        seq[n++] = YGR_INSN_RET;
        return n;
    }

    /* --- 2. AdvSIMD Scalar FP16 3-same --- */
    if (ygr_is_advsimd_fp16_3same_sc(w)) {
        uint32_t U  = (w >> 29) & 1u;
        uint32_t a  = (w >> 23) & 1u;
        uint32_t rm = (w >> 16) & 31u;
        uint32_t op = (w >> 11) & 0x1Fu;
        uint32_t rn = (w >> 5)  & 31u;
        uint32_t rd =  w        & 31u;
        int is_cmp  = (op == 4u || (U && op == 5u));
        uint32_t f32_base = (w & ~0x007FFFFFu) | (a << 23) | 0x0020C000u | (op << 11) | 0x400u;

        uint32_t avoid[3] = {rd, rn, rm};
        uint32_t t[2];
        ygr_pick_vtemps(avoid, 3, t, 2);
        n = ygr_emit_vsave(seq, n, t, 2);
        seq[n++] = enc_fcvt_s_h(t[0], rn);
        seq[n++] = enc_fcvt_s_h(t[1], rm);
        seq[n++] = f32_base | (t[1] << 16) | (t[0] << 5) | t[0];
        if (is_cmp) {
            seq[n++] = enc_xtn_h(t[0], t[0], 0);
            seq[n++] = 0x6F00E400u | rd;                 /* movi vd.2d, #0 */
            seq[n++] = 0x6E020400u | (t[0] << 5) | rd;   /* ins vd.h[0], t0.h[0] */
        } else {
            seq[n++] = enc_fcvt_h_s(rd, t[0]);
        }
        n = ygr_emit_vrestore(seq, n, t, 2);
        seq[n++] = YGR_INSN_RET;
        return n;
    }

    /* --- 3. AdvSIMD Vector FP16 2-reg misc --- */
    if (ygr_is_advsimd_fp16_2misc_vec(w)) {
        uint32_t Q  = (w >> 30) & 1u;
        uint32_t U  = (w >> 29) & 1u;
        uint32_t a  = (w >> 23) & 1u;
        uint32_t op = (w >> 12) & 0x1Fu;
        uint32_t rn = (w >> 5)  & 31u;
        uint32_t rd =  w        & 31u;

        /* Compact exact bit-level fabs.4h/.8h & fneg.4h/.8h (preserves NaN payloads!) */
        if (a && op == 0x0Fu) {
            uint32_t avoid[2] = {rd, rn};
            uint32_t t[1];
            ygr_pick_vtemps(avoid, 2, t, 1);
            n = ygr_emit_vsave(seq, n, t, 1);
            /* movi t0.4h/.8h, #0x80, lsl #8 -> 0 Q 0 0111100000 100 101001 00000 Rd = 0x0F04A400 */
            seq[n++] = (Q ? 0x4F04A400u : 0x0F04A400u) | t[0];
            if (!U) {
                /* fabs: bic vd.8b/.16b, vn, t0 -> 0 Q 0 01110011 Rm 000111 Rn Rd = 0x0E601C00 */
                seq[n++] = (Q ? 0x4E601C00u : 0x0E601C00u) | (t[0] << 16) | (rn << 5) | rd;
            } else {
                /* fneg: eor vd.8b/.16b, vn, t0 -> 0 Q 1 01110001 Rm 000111 Rn Rd = 0x2E201C00 */
                seq[n++] = (Q ? 0x6E201C00u : 0x2E201C00u) | (t[0] << 16) | (rn << 5) | rd;
            }
            n = ygr_emit_vrestore(seq, n, t, 1);
            seq[n++] = YGR_INSN_RET;
            return n;
        }

        int is_int_to_fp = (!a && op == 0x1Du);                            /* scvtf, ucvtf */
        int is_fp_to_int = (op == 0x1Au || op == 0x1Bu || (!a && op == 0x1Cu)); /* fcvt[nmpza][su] */
        int is_cmp0      = (a && (op == 0x0Cu || op == 0x0Du || op == 0x0Eu));
        uint32_t f32_base = ((w & ~0x007E03FFu) | 0x40200000u);

        uint32_t avoid[2] = {rd, rn};
        uint32_t t[2];
        int nt = Q ? 2 : 1;
        ygr_pick_vtemps(avoid, 2, t, nt);
        n = ygr_emit_vsave(seq, n, t, nt);

        for (int half = 0; half <= (int)Q; half++) {
            uint32_t out_r = Q ? t[1] : rd;
            if (is_int_to_fp) {
                seq[n++] = U ? enc_uxtl_h(t[0], rn, half) : enc_sxtl_h(t[0], rn, half);
            } else {
                seq[n++] = enc_fcvtl(t[0], rn, half);
            }
            seq[n++] = f32_base | (t[0] << 5) | t[0];
            if (is_cmp0) {
                seq[n++] = enc_xtn_h(out_r, t[0], half);
            } else if (is_fp_to_int) {
                seq[n++] = U ? enc_uqxtn_h(out_r, t[0], half) : enc_sqxtn_h(out_r, t[0], half);
            } else {
                seq[n++] = enc_fcvtn(out_r, t[0], half);
            }
        }
        if (Q) seq[n++] = enc_vmov16(rd, t[1]);
        n = ygr_emit_vrestore(seq, n, t, nt);
        seq[n++] = YGR_INSN_RET;
        return n;
    }

    /* --- 4. AdvSIMD Scalar FP16 2-reg misc --- */
    if (ygr_is_advsimd_fp16_2misc_sc(w)) {
        uint32_t U  = (w >> 29) & 1u;
        uint32_t a  = (w >> 23) & 1u;
        uint32_t op = (w >> 12) & 0x1Fu;
        uint32_t rn = (w >> 5)  & 31u;
        uint32_t rd =  w        & 31u;
        int is_int_to_fp = (!a && op == 0x1Du);
        int is_fp_to_int = (op == 0x1Au || op == 0x1Bu || (!a && op == 0x1Cu));
        int is_cmp0      = (a && (op == 0x0Cu || op == 0x0Du || op == 0x0Eu));
        uint32_t f32_base = ((w & ~0x007E03FFu) | 0x00200000u);

        uint32_t avoid[2] = {rd, rn};
        uint32_t t[1];
        ygr_pick_vtemps(avoid, 2, t, 1);
        n = ygr_emit_vsave(seq, n, t, 1);
        if (is_int_to_fp) {
            /* Sign/zero-extend low 16 bits of vn to 32-bit in s(t0) via sxtl/uxtl .4s, .4h */
            seq[n++] = U ? enc_uxtl_h(t[0], rn, 0) : enc_sxtl_h(t[0], rn, 0);
            seq[n++] = f32_base | (t[0] << 5) | t[0];
            seq[n++] = enc_fcvt_h_s(rd, t[0]);
        } else {
            seq[n++] = enc_fcvt_s_h(t[0], rn);
            seq[n++] = f32_base | (t[0] << 5) | t[0];
            if (is_cmp0) {
                seq[n++] = enc_xtn_h(t[0], t[0], 0);
                seq[n++] = 0x6F00E400u | rd;
                seq[n++] = 0x6E020400u | (t[0] << 5) | rd;
            } else if (is_fp_to_int) {
                /* Scalar sqxtn/uqxtn hd, s(t0): 0 1 U 11110 01 10000 10100 10 Rn Rd = 0x5E614800 / 0x7E614800 */
                seq[n++] = (U ? 0x7E614800u : 0x5E614800u) | (t[0] << 5) | rd;
            } else {
                seq[n++] = enc_fcvt_h_s(rd, t[0]);
            }
        }
        n = ygr_emit_vrestore(seq, n, t, 1);
        seq[n++] = YGR_INSN_RET;
        return n;
    }

    /* --- 5. AdvSIMD Vector & Scalar FP16 by-element (fmla, fmls, fmul, fmulx) --- */
    if (ygr_is_advsimd_fp16_elem(w)) {
        int is_sc   = ((w >> 28) & 1u) != 0u;
        uint32_t Q  = (w >> 30) & 1u;
        uint32_t U  = (w >> 29) & 1u;
        uint32_t L  = (w >> 21) & 1u;
        uint32_t M  = (w >> 20) & 1u;
        uint32_t rm = (w >> 16) & 0xFu; /* v0..v15 for FP16 by-element */
        uint32_t op = (w >> 12) & 0xFu;
        uint32_t H  = (w >> 11) & 1u;
        uint32_t rn = (w >> 5)  & 31u;
        uint32_t rd =  w        & 31u;
        uint32_t idx = (H << 2) | (L << 1) | M;
        int is_acc = (!U && (op == 1u || op == 5u));

        /* Base ARMv8.0-A FP32 3-same op matching fmla/fmls/fmul/fmulx */
        uint32_t f32_op;
        if (!U && op == 1u)      f32_op = 0x4E20CC00u; /* fmla.4s */
        else if (!U && op == 5u) f32_op = 0x4EA0CC00u; /* fmls.4s */
        else if (!U && op == 9u) f32_op = 0x6E20DC00u; /* fmul.4s */
        else                     f32_op = 0x4E20DC00u; /* fmulx.4s */

        uint32_t avoid[3] = {rd, rn, rm};
        uint32_t t[4];
        int nt = is_sc ? (is_acc ? 3 : 2) : (Q ? (is_acc ? 4 : 3) : (is_acc ? 3 : 2));
        ygr_pick_vtemps(avoid, 3, t, nt);
        n = ygr_emit_vsave(seq, n, t, nt);

        /* dup t1.4h, v(rm).h[idx]: 0 0 0 01110 000 imm5 000001 Rn Rd; imm5 = (idx<<2)|2 */
        uint32_t imm5 = (idx << 2) | 2u;
        seq[n++] = 0x0E000400u | (imm5 << 16) | (rm << 5) | t[1];

        if (is_sc) {
            seq[n++] = enc_fcvt_s_h(t[1], t[1]);
            seq[n++] = enc_fcvt_s_h(t[0], rn);
            if (is_acc) {
                seq[n++] = enc_fcvt_s_h(t[2], rd);
                /* Scalar fmadd/fmsub: fmadd/fmsub sd, sn, sm, sa (op==1: fmadd 0x1F000000; op==5: fmsub 0x1F008000) */
                uint32_t base = (op == 1u) ? 0x1F000000u : 0x1F008000u;
                seq[n++] = base | (t[1] << 16) | (t[2] << 10) | (t[0] << 5) | t[2];
                seq[n++] = enc_fcvt_h_s(rd, t[2]);
            } else if (!U) {
                /* Scalar fmul sd, sn, sm: 0x1E200800 */
                seq[n++] = 0x1E200800u | (t[1] << 16) | (t[0] << 5) | t[0];
                seq[n++] = enc_fcvt_h_s(rd, t[0]);
            } else {
                /* Scalar fmulx sd, sn, sm: 0x5E20DC00 */
                seq[n++] = 0x5E20DC00u | (t[1] << 16) | (t[0] << 5) | t[0];
                seq[n++] = enc_fcvt_h_s(rd, t[0]);
            }
        } else {
            seq[n++] = enc_fcvtl(t[1], t[1], 0); /* 4 identical FP32 copies of v(rm).h[idx] */
            for (int half = 0; half <= (int)Q; half++) {
                uint32_t out_r = Q ? (is_acc ? t[3] : t[2]) : rd;
                if (is_acc) {
                    seq[n++] = enc_fcvtl(t[2], rd, half);
                    seq[n++] = enc_fcvtl(t[0], rn, half);
                    seq[n++] = f32_op | (t[1] << 16) | (t[0] << 5) | t[2];
                    seq[n++] = enc_fcvtn(out_r, t[2], half);
                } else {
                    seq[n++] = enc_fcvtl(t[0], rn, half);
                    seq[n++] = f32_op | (t[1] << 16) | (t[0] << 5) | t[0];
                    seq[n++] = enc_fcvtn(out_r, t[0], half);
                }
            }
            if (Q) seq[n++] = enc_vmov16(rd, is_acc ? t[3] : t[2]);
        }
        n = ygr_emit_vrestore(seq, n, t, nt);
        seq[n++] = YGR_INSN_RET;
        return n;
    }

    /* --- 6. AdvSIMD Vector Across-lanes FP16 (fmaxv/fminv/fmaxnmv/fminnmv .4h/.8h) --- */
    if (ygr_is_advsimd_fp16_across(w)) {
        uint32_t Q  = (w >> 30) & 1u;
        uint32_t a  = (w >> 23) & 1u;
        uint32_t op = (w >> 12) & 0x1Fu;
        uint32_t rn = (w >> 5)  & 31u;
        uint32_t rd =  w        & 31u;
        /* ARMv8.0-A .4s across-lanes: U=1, Q=1 -> 0x6E300800 | (a<<23) | (op<<12) */
        uint32_t f32_v = 0x6E300800u | (a << 23) | (op << 12);
        /* ARMv8.0-A scalar pairwise .2s: 0x7E300800 | (a<<23) | (op<<12) */
        uint32_t f32_p = 0x7E300800u | (a << 23) | (op << 12);

        uint32_t avoid[2] = {rd, rn};
        uint32_t t[2];
        int nt = Q ? 2 : 1;
        ygr_pick_vtemps(avoid, 2, t, nt);
        n = ygr_emit_vsave(seq, n, t, nt);
        seq[n++] = enc_fcvtl(t[0], rn, 0);
        seq[n++] = f32_v | (t[0] << 5) | t[0];
        if (Q) {
            seq[n++] = enc_fcvtl(t[1], rn, 1);
            seq[n++] = f32_v | (t[1] << 5) | t[1];
            /* Pack (s(t0), s(t1)) into t0.2s via ins t0.s[1], t1.s[0] (0x6E0C0400) */
            seq[n++] = 0x6E0C0400u | (t[1] << 5) | t[0];
            seq[n++] = f32_p | (t[0] << 5) | t[0];
        }
        seq[n++] = enc_fcvt_h_s(rd, t[0]);
        n = ygr_emit_vrestore(seq, n, t, nt);
        seq[n++] = YGR_INSN_RET;
        return n;
    }

    /* --- 7. AdvSIMD Scalar Pairwise FP16 (faddp/fmaxp/fminp/fmaxnmp/fminnmp h, v.2h) --- */
    if (ygr_is_advsimd_fp16_pair_sc(w)) {
        uint32_t rn = (w >> 5) & 31u;
        uint32_t rd =  w       & 31u;
        uint32_t f32_p = (w & ~0x3FFu) | 0x20000000u; /* U=0 -> U=1 (.2s pairwise!) */
        uint32_t avoid[2] = {rd, rn};
        uint32_t t[1];
        ygr_pick_vtemps(avoid, 2, t, 1);
        n = ygr_emit_vsave(seq, n, t, 1);
        seq[n++] = enc_fcvtl(t[0], rn, 0);
        seq[n++] = f32_p | (t[0] << 5) | t[0];
        seq[n++] = enc_fcvt_h_s(rd, t[0]);
        n = ygr_emit_vrestore(seq, n, t, 1);
        seq[n++] = YGR_INSN_RET;
        return n;
    }

    /* --- 8. AdvSIMD Vector/Scalar FP16 shift-by-imm fixed-point --- */
    if (ygr_is_advsimd_fp16_shift(w)) {
        int is_sc   = ((w >> 28) & 1u) != 0u;
        uint32_t Q  = (w >> 30) & 1u;
        uint32_t U  = (w >> 29) & 1u;
        uint32_t op = (w >> 11) & 0x1Fu;
        uint32_t rn = (w >> 5)  & 31u;
        uint32_t rd =  w        & 31u;
        uint32_t imm5 = (w >> 16) & 0x1Fu; /* 16..31 -> fbits = 32 - imm5 (1..16) */
        uint32_t fbits = 32u - imm5;
        uint32_t imm7_s = 64u - fbits;     /* 48..63 -> bits[22:16] for 32-bit fixed-point */
        int is_int_to_fp = (op == 0x1Cu);
        uint32_t f32_sh = (w & ~0x007F03FFu) | (is_sc ? 0u : 0x40000000u) | (imm7_s << 16);

        uint32_t avoid[2] = {rd, rn};
        uint32_t t[2];
        int nt = (!is_sc && Q) ? 2 : 1;
        ygr_pick_vtemps(avoid, 2, t, nt);
        n = ygr_emit_vsave(seq, n, t, nt);
        if (is_sc) {
            if (is_int_to_fp) {
                seq[n++] = U ? enc_uxtl_h(t[0], rn, 0) : enc_sxtl_h(t[0], rn, 0);
                seq[n++] = f32_sh | (t[0] << 5) | t[0];
                seq[n++] = enc_fcvt_h_s(rd, t[0]);
            } else {
                seq[n++] = enc_fcvt_s_h(t[0], rn);
                seq[n++] = f32_sh | (t[0] << 5) | t[0];
                seq[n++] = (U ? 0x7E614800u : 0x5E614800u) | (t[0] << 5) | rd;
            }
        } else {
            for (int half = 0; half <= (int)Q; half++) {
                uint32_t out_r = Q ? t[1] : rd;
                if (is_int_to_fp) {
                    seq[n++] = U ? enc_uxtl_h(t[0], rn, half) : enc_sxtl_h(t[0], rn, half);
                    seq[n++] = f32_sh | (t[0] << 5) | t[0];
                    seq[n++] = enc_fcvtn(out_r, t[0], half);
                } else {
                    seq[n++] = enc_fcvtl(t[0], rn, half);
                    seq[n++] = f32_sh | (t[0] << 5) | t[0];
                    seq[n++] = U ? enc_uqxtn_h(out_r, t[0], half) : enc_sqxtn_h(out_r, t[0], half);
                }
            }
            if (Q) seq[n++] = enc_vmov16(rd, t[1]);
        }
        n = ygr_emit_vrestore(seq, n, t, nt);
        seq[n++] = YGR_INSN_RET;
        return n;
    }

    /* --- 9. AdvSIMD Vector FMOV .4h/.8h #imm8 --- */
    if (ygr_is_advsimd_fp16_fmov_imm(w)) {
        uint32_t Q  = (w >> 30) & 1u;
        uint32_t rd =  w        & 31u;
        uint32_t imm8 = (((w >> 16) & 7u) << 5) | ((w >> 5) & 0x1Fu);
        uint16_t bits16 = ygr_fp16_imm8(imm8);
        seq[n++] = 0xD10403FFu;                          /* sub sp, sp, #0x100 */
        seq[n++] = 0xF90003E9u;                          /* str x9, [sp] */
        seq[n++] = 0x52800009u | ((uint32_t)bits16 << 5);/* movz w9, #bits16 */
        /* dup vd.4h/.8h, w9: 0 Q 0 01110 000 00010 000011 01001 Rd = 0x0E020C00 */
        seq[n++] = (Q ? 0x4E020C00u : 0x0E020C00u) | (9u << 5) | rd;
        seq[n++] = 0xF94003E9u;                          /* ldr x9, [sp] */
        seq[n++] = 0x910403FFu;                          /* add sp, sp, #0x100 */
        seq[n++] = YGR_INSN_RET;
        return n;
    }

    /* --- 10. ARMv8.3 FCADD vector (.4h/.8h/.2s/.4s/.2d) --- */
    if (ygr_is_fcadd_vec(w)) {
        uint32_t Q  = (w >> 30) & 1u;
        uint32_t sz = (w >> 22) & 3u;
        uint32_t rm = (w >> 16) & 31u;
        int rot270  = ((w >> 12) & 1u) != 0u;
        uint32_t rn = (w >> 5)  & 31u;
        uint32_t rd =  w        & 31u;
        uint32_t avoid[3] = {rd, rn, rm};
        uint32_t t[8];
        if (sz == 1u) {
            int nt = Q ? 8 : 7;
            ygr_pick_vtemps(avoid, 3, t, nt);
            n = ygr_emit_vsave(seq, n, t, nt);
            for (int half = 0; half <= (int)Q; half++) {
                uint32_t out_r = Q ? t[7] : rd;
                seq[n++] = enc_fcvtl(t[5], rn, half);
                seq[n++] = enc_fcvtl(t[6], rm, half);
                n = ygr_emit_fcadd_core(seq, n, t[5], t[5], t[6], rot270, 1, 2u, t[0], t[1], t[2], t[3], t[4]);
                seq[n++] = enc_fcvtn(out_r, t[5], half);
            }
            if (Q) seq[n++] = enc_vmov16(rd, t[7]);
            n = ygr_emit_vrestore(seq, n, t, nt);
        } else {
            int nt = (sz == 3u) ? 3 : 5;
            ygr_pick_vtemps(avoid, 3, t, nt);
            n = ygr_emit_vsave(seq, n, t, nt);
            n = ygr_emit_fcadd_core(seq, n, rd, rn, rm, rot270, (int)Q, sz, t[0], t[1], t[2],
                                    (sz == 3u ? t[0] : t[3]), (sz == 3u ? t[0] : t[4]));
            n = ygr_emit_vrestore(seq, n, t, nt);
        }
        seq[n++] = YGR_INSN_RET;
        return n;
    }

    /* --- 11. ARMv8.3 FCMLA vector (.4h/.8h/.2s/.4s/.2d) & by-element (.4h/.8h/.4s) --- */
    if (ygr_is_fcmla_vec(w) || ygr_is_fcmla_elem(w)) {
        int is_elem = ygr_is_fcmla_elem(w);
        uint32_t Q  = (w >> 30) & 1u;
        uint32_t sz = (w >> 22) & 3u;
        uint32_t rn = (w >> 5)  & 31u;
        uint32_t rd =  w        & 31u;
        uint32_t rm, rot, idx = 0;
        if (is_elem) {
            uint32_t L = (w >> 21) & 1u;
            uint32_t M = (w >> 20) & 1u;
            uint32_t H = (w >> 11) & 1u;
            rot = (w >> 13) & 3u;
            if (sz == 2u) {
                rm = (M << 4) | ((w >> 16) & 0xFu); /* v0..v31 */
                idx = H;                            /* 64-bit pair index 0..1 */
            } else {
                rm = (w >> 16) & 0xFu;              /* v0..v15 */
                idx = (H << 1) | L;                 /* 32-bit pair index 0..3 */
            }
        } else {
            rm  = (w >> 16) & 31u;
            rot = (w >> 11) & 3u;
        }
        uint32_t avoid[3] = {rd, rn, rm};
        uint32_t t[8];
        if (sz == 1u) {
            /* FP16 FCMLA: convert pairs to .4s, run exact .4s FCMLA, convert back */
            /* Need: t0..t5 for fcmla_core (6), t6=acc_s, t7=src_s (reuse rm_s via stack? Or keep 8 regs!) */
            /* Notice: for rot==0/2 fcmla_core only uses t0! For rot==1/3 uses t0..t5 (6).
             * To fit cleanly in <=8 saved Q regs: use t0..t5 + t6(acc) + t7(res8h) and reload vn/vm from rn/rm?
             * Even cleaner: emit_vsave supports up to 8 regs (128 B). Let's allow up to 9 regs (256 B frame holds 8 pairs = 16 regs? Wait: red-zone is 128B below SP; 0x100 = 256B = 128B for us + 128B red zone, so max 8 Q regs at [sp..sp+0x7f]!).
             * For sz==1u with rot==1/3: in fcmla_core, t0..t3 + s0,s1 can reuse s0=t0, s1=t1 after fmls/fmla!
             * Verify: t0=trn2(vn), t1=swap(vm), t2=fmls(vd,t0,t1), t3=fmla(vd,t0,t1) — AFTER that t0 and t1 are DEAD!
             * So s0=t0, s1=t1! Thus fcmla_core only needs 4 temps (t0,t1,t2,t3)!! Brilliant! */
            int nt = Q ? 8 : 7;
            ygr_pick_vtemps(avoid, 3, t, nt);
            n = ygr_emit_vsave(seq, n, t, nt);
            /* t[4]=vn_s, t[5]=vm_s, t[6]=vd_s, t[7]=out_8h (if Q) */
            if (is_elem) {
                /* Broadcast 32-bit (2xFP16) pair rm.s[idx] into t[5].4h -> fcvtl t[5].4s, t[5].4h */
                uint32_t imm5 = (idx << 3) | 4u; /* dup v.2s, rm.s[idx] */
                seq[n++] = 0x0E000400u | (imm5 << 16) | (rm << 5) | t[5];
                seq[n++] = enc_fcvtl(t[5], t[5], 0);
            }
            for (int half = 0; half <= (int)Q; half++) {
                uint32_t out_r = Q ? t[7] : rd;
                seq[n++] = enc_fcvtl(t[6], rd, half);
                seq[n++] = enc_fcvtl(t[4], rn, half);
                if (!is_elem) seq[n++] = enc_fcvtl(t[5], rm, half);
                n = ygr_emit_fcmla_core(seq, n, t[6], t[4], t[5], rot, 1, 2u, t[0], t[1], t[2], t[3], t[0], t[1]);
                seq[n++] = enc_fcvtn(out_r, t[6], half);
            }
            if (Q) seq[n++] = enc_vmov16(rd, t[7]);
            n = ygr_emit_vrestore(seq, n, t, nt);
        } else {
            int nt = is_elem ? 5 : 4;
            ygr_pick_vtemps(avoid, 3, t, nt);
            n = ygr_emit_vsave(seq, n, t, nt);
            uint32_t vm_use = rm;
            if (is_elem) {
                /* dup t[4].2d, rm.d[idx]: 0 1 0 01110 000 imm5 000001 Rn Rd; imm5 = (idx<<4)|8 */
                uint32_t imm5 = (idx << 4) | 8u;
                seq[n++] = 0x4E000400u | (imm5 << 16) | (rm << 5) | t[4];
                vm_use = t[4];
            }
            n = ygr_emit_fcmla_core(seq, n, rd, rn, vm_use, rot, (int)Q, sz, t[0], t[1], t[2], t[3], t[0], t[1]);
            n = ygr_emit_vrestore(seq, n, t, nt);
        }
        seq[n++] = YGR_INSN_RET;
        return n;
    }

    /* --- 12. ARMv8.1 RDMA (SQRDMLAH / SQRDMLSH) --- */
    if (ygr_is_rdma_3same(w) || ygr_is_rdma_elem(w)) {
        int is_elem = ygr_is_rdma_elem(w);
        int is_sc   = ((w >> 28) & 1u) != 0u;
        uint32_t Q  = (w >> 30) & 1u;
        uint32_t sz = (w >> 22) & 3u; /* 1=16-bit (.4h/.8h/h), 2=32-bit (.2s/.4s/s) */
        uint32_t rn = (w >> 5)  & 31u;
        uint32_t rd =  w        & 31u;
        int is_sub;
        uint32_t rm, idx = 0;
        if (is_elem) {
            is_sub = ((w >> 13) & 1u) != 0u;
            uint32_t L = (w >> 21) & 1u;
            uint32_t M = (w >> 20) & 1u;
            uint32_t H = (w >> 11) & 1u;
            if (sz == 1u) { rm = (w >> 16) & 0xFu; idx = (H << 2) | (L << 1) | M; }
            else          { rm = (M << 4) | ((w >> 16) & 0xFu); idx = (H << 1) | L; }
        } else {
            is_sub = ((w >> 11) & 1u) != 0u;
            rm = (w >> 16) & 31u;
        }
        /* Exact single-rounding saturating doubling multiply-add/sub:
         * widened_acc = shll(vd, #N), widened_prod = sqdmull(vn, vm)
         * sum = sqadd/sqsub(widened_acc, widened_prod) -> sqrshrn(sum, #N)
         * Note: in edge case vn == vm == MIN_INT, 2*vn*vm overflows signed 2N-bit and sqdmull saturates
         * to MAX_INT_2N which matches ARMv8.1 RDMA spec (except the exact -MIN_INT - MIN_INT*MIN_INT double-sat
         * case handled identically because sqdmull saturates to +2^(2N-1)-1 before sqadd/sqsub). */
        uint32_t avoid[3] = {rd, rn, rm};
        uint32_t t[4];
        int nt = 4;
        ygr_pick_vtemps(avoid, 3, t, nt);
        n = ygr_emit_vsave(seq, n, t, nt);
        uint32_t vm_use = rm;
        if (is_elem) {
            uint32_t imm5 = (sz == 1u) ? ((idx << 2) | 2u) : ((idx << 3) | 4u);
            seq[n++] = (is_sc ? 0x5E000400u : (Q ? 0x4E000400u : 0x0E000400u)) | (imm5 << 16) | (rm << 5) | t[3];
            vm_use = t[3];
        }
        uint32_t shll_op  = (sz == 1u) ? 0x2E613800u : 0x2EA13800u; /* shll .4s,.4h / .2d,.2s */
        uint32_t dmull_op = (sz == 1u) ? 0x0E60D000u : 0x0EA0D000u; /* sqdmull .4s,.4h / .2d,.2s */
        uint32_t acc_op   = (sz == 1u) ? (is_sub ? 0x4EA02C00u : 0x4EA00C00u)
                                       : (is_sub ? 0x4EE02C00u : 0x4EE00C00u); /* sqsub/sqadd .4s / .2d */
        uint32_t rshrn_op = (sz == 1u) ? 0x0F109C00u : 0x0F209C00u; /* sqrshrn .4h,#16 / .2s,#32 */
        if (is_sc) {
            /* Use low lane via vector .4h/.2s ops then extract scalar lane 0 cleanly */
            seq[n++] = shll_op  | (rd << 5) | t[0];
            seq[n++] = dmull_op | (vm_use << 16) | (rn << 5) | t[1];
            seq[n++] = acc_op   | (t[1] << 16) | (t[0] << 5) | t[0];
            seq[n++] = rshrn_op | (t[0] << 5) | t[2];
            seq[n++] = 0x6F00E400u | rd;
            uint32_t ins_imm5 = (sz == 1u) ? 2u : 4u;
            seq[n++] = 0x6E000400u | (ins_imm5 << 16) | (t[2] << 5) | rd;
        } else {
            for (int half = 0; half <= (int)Q; half++) {
                uint32_t hbit = half ? 0x40000000u : 0u;
                uint32_t out_r = Q ? t[2] : rd;
                seq[n++] = hbit | shll_op  | (rd << 5) | t[0];
                seq[n++] = hbit | dmull_op | (vm_use << 16) | (rn << 5) | t[1];
                seq[n++] = acc_op          | (t[1] << 16) | (t[0] << 5) | t[0];
                seq[n++] = hbit | rshrn_op | (t[0] << 5) | out_r;
            }
            if (Q) seq[n++] = enc_vmov16(rd, t[2]);
        }
        n = ygr_emit_vrestore(seq, n, t, nt);
        seq[n++] = YGR_INSN_RET;
        return n;
    }

    return -1;
}

#endif /* YGR_NEON_FP16_LOWER_H */

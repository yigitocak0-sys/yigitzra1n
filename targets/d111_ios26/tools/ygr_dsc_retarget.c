/*
 * ygr_dsc_retarget.c — High-speed dyld_shared_cache ARMv8.3-A (arm64e) -> ARMv8.0-A (arm64 / T8010)
 * subcache translator & verifier for yigitzra1n iOS 26.7.5 (23H250).
 *
 * Handles split subcache families (main + .01..NN + .dylddata/.dyldreadonly/.dyldlinkedit + .symbols)
 * and unified caches (DriverKit):
 *   1. Normalizes dyld_cache_header magic ("dyld_v1  arm64e\0" -> "dyld_v1   arm64\0")
 *      and all embedded Mach-O mach_header_64.cpusubtype (arm64e -> arm64), plus embedded dyld magic check.
 *   2. Rewrites slideInfo v3 and v5 authenticated pointers to non-auth plain pointers in-place.
 *   3. Lowers ARMv8.1/v8.2/v8.3 instructions unsupported on Apple T8010 (PAC, PACGA, LDRAA/LDRAB,
 *      LDAPR*, LSE atomics incl. min/max, CAS, CASP, FJCVTZS, and scalar FP16) using in-place rewrites,
 *      CFG-proven x30-dead shared helpers, and global +-128 MiB shared-region zero-verified code caves.
 *   4. Recomputes modified 16 KiB CodeDirectory SHA-256 page hashes in-place so file sizes stay invariant.
 */

#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <limits.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#include "ygr_neon_fp16_lower.h"

static double mono_sec(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec * 1e-9;
}

static void *xrealloc(void *ptr, size_t sz) {
    void *np = realloc(ptr, sz);
    if (!np && sz > 0) {
        fprintf(stderr, "[FATAL] Out of memory (realloc %zu bytes)\n", sz);
        exit(2);
    }
    return np;
}

static void release_file_pages(int fd, void *buf, size_t sz, int flush_dirty, int modified) {
    if (!buf || sz == 0) return;
    if (flush_dirty && modified) {
        (void)msync(buf, sz, MS_ASYNC);
    }
#if defined(__linux__) && defined(POSIX_FADV_DONTNEED)
    if (fd >= 0) {
        (void)posix_fadvise(fd, 0, 0, POSIX_FADV_DONTNEED);
    }
#else
    (void)fd;
    if (!modified) {
        (void)madvise(buf, sz, MADV_DONTNEED);
    }
#endif
}

#ifdef __APPLE__
#include <CommonCrypto/CommonDigest.h>
static void sha256_calc(const void *data, size_t len, uint8_t out[32]) {
    CC_SHA256(data, (CC_LONG)len, out);
}
#else
/* Portable SHA-256 fallback for non-macOS hosts */
static const uint32_t K256[64] = {
    0x428a2f98u,0x71374491u,0xb5c0fbcfu,0xe9b5dba5u,0x3956c25bu,0x59f111f1u,0x923f82a4u,0xab1c5ed5u,
    0xd807aa98u,0x12835b01u,0x243185beu,0x550c7dc3u,0x72be5d74u,0x80deb1feu,0x9bdc06a7u,0xc19bf174u,
    0xe49b69c1u,0xefbe4786u,0x0fc19dc6u,0x240ca1ccu,0x2de92c6fu,0x4a7484aau,0x5cb0a9dcu,0x76f988dau,
    0x983e5152u,0xa831c66du,0xb00327c8u,0xbf597fc7u,0xc6e00bf3u,0xd5a79147u,0x06ca6351u,0x14292967u,
    0x27b70a85u,0x2e1b2138u,0x4d2c6dfcu,0x53380d13u,0x650a7354u,0x766a0abbu,0x81c2c92eu,0x92722c85u,
    0xa2bfe8a1u,0xa81a664bu,0xc24b8b70u,0xc76c51a3u,0xd192e819u,0xd6990624u,0xf40e3585u,0x106aa070u,
    0x19a4c116u,0x1e376c08u,0x2748774cu,0x34b0bcb5u,0x391c0cb3u,0x4ed8aa4au,0x5b9cca4fu,0x682e6ff3u,
    0x748f82eeu,0x78a5636fu,0x84c87814u,0x8cc70208u,0x90befffau,0xa4506cebu,0xbef9a3f7u,0xc67178f2u
};
static uint32_t ror32(uint32_t x, int n) { return (x >> n) | (x << (32 - n)); }
static void sha256_block(uint32_t st[8], const uint8_t blk[64]) {
    uint32_t w[64];
    for (int i = 0; i < 16; i++) {
        w[i] = ((uint32_t)blk[i*4] << 24) | ((uint32_t)blk[i*4+1] << 16) |
               ((uint32_t)blk[i*4+2] << 8) | (uint32_t)blk[i*4+3];
    }
    for (int i = 16; i < 64; i++) {
        uint32_t s0 = ror32(w[i-15], 7) ^ ror32(w[i-15], 18) ^ (w[i-15] >> 3);
        uint32_t s1 = ror32(w[i-2], 17) ^ ror32(w[i-2], 19) ^ (w[i-2] >> 10);
        w[i] = w[i-16] + s0 + w[i-7] + s1;
    }
    uint32_t a=st[0],b=st[1],c=st[2],d=st[3],e=st[4],f=st[5],g=st[6],h=st[7];
    for (int i = 0; i < 64; i++) {
        uint32_t S1 = ror32(e, 6) ^ ror32(e, 11) ^ ror32(e, 25);
        uint32_t ch = (e & f) ^ ((~e) & g);
        uint32_t t1 = h + S1 + ch + K256[i] + w[i];
        uint32_t S0 = ror32(a, 2) ^ ror32(a, 13) ^ ror32(a, 22);
        uint32_t maj = (a & b) ^ (a & c) ^ (b & c);
        uint32_t t2 = S0 + maj;
        h=g; g=f; f=e; e=d+t1; d=c; c=b; b=a; a=t1+t2;
    }
    st[0]+=a; st[1]+=b; st[2]+=c; st[3]+=d; st[4]+=e; st[5]+=f; st[6]+=g; st[7]+=h;
}
static void sha256_calc(const void *data, size_t len, uint8_t out[32]) {
    uint32_t st[8] = {
        0x6a09e667u,0xbb67ae85u,0x3c6ef372u,0xa54ff53au,
        0x510e527fu,0x9b05688cu,0x1f83d9abu,0x5be0cd19u
    };
    const uint8_t *p = (const uint8_t *)data;
    size_t rem = len;
    while (rem >= 64) { sha256_block(st, p); p += 64; rem -= 64; }
    uint8_t tail[128];
    memset(tail, 0, sizeof(tail));
    memcpy(tail, p, rem);
    tail[rem] = 0x80u;
    size_t pad_len = (rem < 56) ? 64 : 128;
    uint64_t bits = (uint64_t)len * 8u;
    for (int i = 0; i < 8; i++) tail[pad_len - 1 - i] = (uint8_t)(bits >> (i * 8));
    sha256_block(st, tail);
    if (pad_len == 128) sha256_block(st, tail + 64);
    for (int i = 0; i < 8; i++) {
        out[i*4]   = (uint8_t)(st[i] >> 24);
        out[i*4+1] = (uint8_t)(st[i] >> 16);
        out[i*4+2] = (uint8_t)(st[i] >> 8);
        out[i*4+3] = (uint8_t)(st[i]);
    }
}
#endif

#define MH_MAGIC_64     0xFEEDFACFu
#define CPU_TYPE_ARM64  0x0100000Cu
#define MH_DYLINKER     0x7u
#define LC_SEGMENT_64   0x19u
#define SECT_CODE_MASK  0x80000400u

#define INSN_NOP        0xD503201Fu
#define INSN_RET        0xD65F03C0u
#define INSN_ERET       0xD69F03E0u
#define INSN_CLREX      0xD5033F5Fu

static uint16_t rd_u16(const uint8_t *p) { uint16_t v; memcpy(&v, p, 2); return v; }
static uint32_t rd_u32(const uint8_t *p) { uint32_t v; memcpy(&v, p, 4); return v; }
static uint64_t rd_u64(const uint8_t *p) { uint64_t v; memcpy(&v, p, 8); return v; }
static uint32_t rd_be32(const uint8_t *p) {
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) | ((uint32_t)p[2] << 8) | (uint32_t)p[3];
}
static uint64_t rd_be64(const uint8_t *p) {
    return ((uint64_t)rd_be32(p) << 32) | (uint64_t)rd_be32(p + 4);
}
static void wr_u32(uint8_t *p, uint32_t v) { memcpy(p, &v, 4); }
static void wr_u64(uint8_t *p, uint64_t v) { memcpy(p, &v, 8); }

typedef struct {
    char *path;
    int fd;
    uint8_t *buf;
    size_t size;
    uint8_t *dirty_pages; /* 1 byte per 16 KiB page (or dynamic page_size) */
    size_t num_pages;
    uint32_t cs_page_size;
    int modified;
} DscFile;

typedef struct {
    int file_idx;
    size_t file_off;
    size_t size;
    uint64_t vm_addr;
} CodeSpan;

typedef struct {
    int file_idx;
    size_t lo_off;
    size_t cur_hi_off;
    uint64_t lo_vm;
} CaveSpan;

typedef struct {
    uint64_t key;
    uint64_t vm_addr;
    int used;
} HelperEntry;

typedef struct {
    uint64_t headers_normalized;
    uint64_t embedded_machos_normalized;
    uint64_t dyld_magic_sites_patched;
    uint64_t quartzcore_profiles;
    uint64_t mobilegestalt_arm64e;
    uint64_t slide_v3_auth_converted;
    uint64_t slide_v5_auth_converted;
    uint64_t slide_plain_checked;
    uint64_t cs_pages_rehashed;
    uint64_t pac;
    uint64_t lrcpc;
    uint64_t lse;
    uint64_t cas;
    uint64_t casp;
    uint64_t jscvt;
    uint64_t fp16;
    uint64_t shared_helpers_emitted;
    uint64_t direct_helper_calls;
    uint64_t per_site_trampolines;
    uint64_t cave_bytes_avail;
    uint64_t cave_bytes_used;
    /* Verification violation counters */
    uint64_t viol_dsc_magic;
    uint64_t viol_cpusubtype;
    uint64_t viol_slide_auth;
    uint64_t viol_opcodes;
} Stats;

static void mark_dirty(DscFile *f, size_t off, size_t len) {
    if (!len || !f->dirty_pages) return;
    __atomic_store_n(&f->modified, 1, __ATOMIC_RELAXED);
    size_t p0 = off / f->cs_page_size;
    size_t p1 = (off + len - 1) / f->cs_page_size;
    if (p1 >= f->num_pages) p1 = f->num_pages - 1;
    for (size_t p = p0; p <= p1; p++) {
        __atomic_store_n(&f->dirty_pages[p], 1, __ATOMIC_RELAXED);
    }
}

static void write_u32_tracked(DscFile *f, size_t off, uint32_t v) {
    wr_u32(f->buf + off, v);
    mark_dirty(f, off, 4);
}

static void write_u64_tracked(DscFile *f, size_t off, uint64_t v) {
    wr_u64(f->buf + off, v);
    mark_dirty(f, off, 8);
}

#include "ygr_quartzcore_a10.h"
#include "ygr_mobilegestalt_arm64e.h"

/* ---------- ARM64 Instruction Encoders ---------- */

static int can_branch(uint64_t pc_vm, uint64_t target_vm) {
    int64_t delta = (int64_t)(target_vm - pc_vm);
    if ((delta & 3) != 0) return 0;
    return delta >= -((1LL << 27) - 256LL) && delta < ((1LL << 27) - 256LL);
}

static uint32_t encode_b(uint64_t pc_vm, uint64_t target_vm) {
    int64_t delta = (int64_t)(target_vm - pc_vm);
    if ((delta & 3) != 0 || delta < -(1LL << 27) || delta >= (1LL << 27)) {
        fprintf(stderr, "[FATAL] Branch out of +-128MiB range: %#" PRIx64 " -> %#" PRIx64 "\n", pc_vm, target_vm);
        exit(2);
    }
    return 0x14000000u | ((uint32_t)(delta >> 2) & 0x03FFFFFFu);
}

static uint32_t encode_bl(uint64_t pc_vm, uint64_t target_vm) {
    return 0x80000000u | encode_b(pc_vm, target_vm);
}

static uint32_t encode_cond_br(int idx, int target_idx, uint32_t cond) {
    return 0x54000000u | (((uint32_t)(target_idx - idx) & 0x7FFFFu) << 5) | (cond & 0xFu);
}

static uint32_t encode_cbnz(int wide, uint32_t reg, int idx, int target_idx) {
    uint32_t base = wide ? 0xB5000000u : 0x35000000u;
    return base | (((uint32_t)(target_idx - idx) & 0x7FFFFu) << 5) | (reg & 31u);
}

static uint32_t encode_cbz(int wide, uint32_t reg, int idx, int target_idx) {
    uint32_t base = wide ? 0xB4000000u : 0x34000000u;
    return base | (((uint32_t)(target_idx - idx) & 0x7FFFFu) << 5) | (reg & 31u);
}

static uint32_t encode_mov(uint32_t dst, uint32_t src, int wide) {
    uint32_t base = wide ? 0xAA0003E0u : 0x2A0003E0u;
    return base | ((src & 31u) << 16) | (dst & 31u);
}

static uint32_t encode_ldaxr(uint32_t sz, uint32_t rn, uint32_t rt) {
    return (sz << 30) | 0x085FFC00u | ((rn & 31u) << 5) | (rt & 31u);
}

static uint32_t encode_stlxr(uint32_t sz, uint32_t rs_st, uint32_t rn, uint32_t rt) {
    return (sz << 30) | 0x0800FC00u | ((rs_st & 31u) << 16) | ((rn & 31u) << 5) | (rt & 31u);
}

static int alloc_temps(const uint32_t *avoid, int navoid, uint32_t *out, int need) {
    int got = 0;
    for (uint32_t r = 9; r <= 17 && got < need; r++) {
        int bad = 0;
        for (int i = 0; i < navoid; i++) {
            if (avoid[i] == r) { bad = 1; break; }
        }
        if (!bad) out[got++] = r;
    }
    for (uint32_t r = 0; r <= 8 && got < need; r++) {
        int bad = 0;
        for (int i = 0; i < navoid; i++) {
            if (avoid[i] == r) { bad = 1; break; }
        }
        if (!bad) out[got++] = r;
    }
    return got == need;
}

static uint16_t fp16_imm8_bits(uint32_t imm8) {
    uint32_t sign = (imm8 >> 7) & 1u;
    uint32_t b = (imm8 >> 6) & 1u;
    uint32_t exp5 = ((1u - b) << 4) | (b << 3) | (b << 2) | ((imm8 >> 4) & 3u);
    uint32_t frac10 = (imm8 & 0xFu) << 6;
    return (uint16_t)((sign << 15) | (exp5 << 10) | frac10);
}

/* ---------- Strict T8010-Unsupported Opcode Classifier ---------- */

static int is_fp16_1src_unsupported(uint32_t w) {
    if ((w & 0xFFE07C00u) != 0x1EE04000u) return 0;
    uint32_t opc = (w >> 15) & 0x3Fu;
    /* opc 4 (fcvt s,h) and 5 (fcvt d,h) are base ARMv8.0-A */
    if (opc == 4u || opc == 5u) return 0;
    return (opc <= 3u) || (opc >= 8u && opc <= 12u) || opc == 14u || opc == 15u;
}

static int is_fp16_2src_unsupported(uint32_t w) {
    if ((w & 0xFFE00C00u) != 0x1EE00800u) return 0;
    uint32_t opc = (w >> 12) & 0xFu;
    return opc <= 8u;
}

static int is_fp16_gpr_conv_unsupported(uint32_t w) {
    if ((w & 0x7FE0FC00u) != 0x1EE00000u) return 0;
    uint32_t rmode = (w >> 19) & 3u;
    uint32_t opcode = (w >> 16) & 7u;
    if (rmode == 0u && (opcode == 6u || opcode == 7u)) return 1; /* FMOV GPR <-> H */
    if (rmode == 0u && (opcode == 2u || opcode == 3u)) return 1; /* SCVTF/UCVTF H, GPR */
    if (opcode == 0u || opcode == 1u) return 1;                  /* FCVTN/P/M/Z S/U GPR, H */
    if (rmode == 0u && (opcode == 4u || opcode == 5u)) return 1; /* FCVTAS/FCVTAU GPR, H */
    return 0;
}

static int is_fp16_fixpt_unsupported(uint32_t w) {
    if ((w & 0x7FE00000u) != 0x1EC00000u) return 0;
    uint32_t sf = (w >> 31) & 1u;
    uint32_t s_bit = (w >> 29) & 1u;
    if (s_bit != 0u) return 0;
    if (sf == 0u && ((w >> 15) & 1u) == 0u) return 0;
    uint32_t rmode = (w >> 19) & 3u;
    uint32_t opcode = (w >> 16) & 7u;
    if (rmode == 0u && (opcode == 2u || opcode == 3u)) return 1;
    if (rmode == 3u && (opcode == 0u || opcode == 1u)) return 1;
    return 0;
}

static int is_t8010_unsupported(uint32_t w) {
    /* PAC */
    if (w == 0xD65F0BFFu || w == 0xD65F0FFFu || w == 0xD69F0BFFu || w == 0xD69F0FFFu) return 1;
    if ((w & 0xFEDFF800u) == 0xD61F0800u) return 1;
    if ((w & 0xFFFF0000u) == 0xDAC10000u && ((w >> 10) & 0x3Fu) <= 0x11u) return 1;
    if ((w & 0xFFE0FC00u) == 0x9AC03000u) return 1; /* PACGA */
    if ((w & 0xFF200400u) == 0xF8200400u) return 1; /* LDRAA / LDRAB */
    /* LRCPC */
    if ((w & 0x3FFFFC00u) == 0x38BFC000u) return 1; /* LDAPR / LDAPRB / LDAPRH */
    /* LSE Atomics + CAS + CASP */
    if ((w & 0x3F200C00u) == 0x38200000u && ((w >> 12) & 0xFu) <= 8u) return 1;
    if ((w & 0x3FA07C00u) == 0x08A07C00u) return 1;
    if ((w & 0xBFA17C01u) == 0x08207C00u) return 1; /* CASP requires even Rs and even Rt */
    /* JSCVT */
    if ((w & 0xFFFFFC00u) == 0x1E7E0000u) return 1;
    /* Scalar FP16 */
    if ((w & 0xFFE00C00u) == 0x1EE00C00u) return 1; /* FCSEL H */
    if ((w & 0xFFE01FE0u) == 0x1EE01000u) return 1; /* FMOV H, #imm8 */
    if ((w & 0xFFE0FC07u) == 0x1EE02000u) return 1; /* FCMP / FCMPE H */
    if ((w & 0xFFE00C00u) == 0x1EE00400u) return 1; /* FCCMP / FCCMPE H */
    if ((w & 0xFFC00000u) == 0x1FC00000u) return 1; /* FMADD / FMSUB / FNMADD / FNMSUB H */
    if (is_fp16_1src_unsupported(w)) return 1;
    if (is_fp16_2src_unsupported(w)) return 1;
    if (is_fp16_gpr_conv_unsupported(w)) return 1;
    if (is_fp16_fixpt_unsupported(w)) return 1;
    if (ygr_is_neon_v8x_unsupported(w)) return 1;
    return 0;
}

/* ---------- Sound Bounded CFG x30 Deadness Analysis ---------- */

static int decode_branch_target(uint32_t w, size_t pc, size_t map_lo, size_t map_hi,
                                int *kind, size_t *t1, size_t *t2) {
    if ((w & 0xFC000000u) == 0x14000000u) {
        int32_t imm = (int32_t)(w & 0x03FFFFFFu);
        if (imm & (1 << 25)) imm -= (1 << 26);
        int64_t dst = (int64_t)pc + (int64_t)imm * 4;
        if (dst < (int64_t)map_lo || dst >= (int64_t)map_hi) { *kind = 3; return 1; }
        *kind = 1; *t1 = (size_t)dst; return 1;
    }
    if ((w & 0xFF000000u) == 0x54000000u) {
        int32_t imm = (int32_t)((w >> 5) & 0x7FFFFu);
        if (imm & (1 << 18)) imm -= (1 << 19);
        int64_t dst = (int64_t)pc + (int64_t)imm * 4;
        if (dst < (int64_t)map_lo || dst >= (int64_t)map_hi || pc + 4 >= map_hi) { *kind = 3; return 1; }
        *kind = 2; *t1 = (size_t)dst; *t2 = pc + 4; return 1;
    }
    if ((w & 0x7E000000u) == 0x34000000u) {
        if ((w & 31u) == 30u) { *kind = 3; return 1; }
        int32_t imm = (int32_t)((w >> 5) & 0x7FFFFu);
        if (imm & (1 << 18)) imm -= (1 << 19);
        int64_t dst = (int64_t)pc + (int64_t)imm * 4;
        if (dst < (int64_t)map_lo || dst >= (int64_t)map_hi || pc + 4 >= map_hi) { *kind = 3; return 1; }
        *kind = 2; *t1 = (size_t)dst; *t2 = pc + 4; return 1;
    }
    if ((w & 0x7E000000u) == 0x36000000u) {
        if ((w & 31u) == 30u) { *kind = 3; return 1; }
        int32_t imm = (int32_t)((w >> 5) & 0x3FFFu);
        if (imm & (1 << 13)) imm -= (1 << 14);
        int64_t dst = (int64_t)pc + (int64_t)imm * 4;
        if (dst < (int64_t)map_lo || dst >= (int64_t)map_hi || pc + 4 >= map_hi) { *kind = 3; return 1; }
        *kind = 2; *t1 = (size_t)dst; *t2 = pc + 4; return 1;
    }
    *kind = 0;
    return 0;
}

static int insn_kills_x30(uint32_t w) {
    if ((w & 0xFC000000u) == 0x94000000u) return 1; /* BL */
    if ((w & 0xFFFFFC1Fu) == 0xD63F0000u && ((w >> 5) & 31u) != 30u) return 1; /* BLR */
    if ((w & 0xFEFFF800u) == 0xD63F0800u && ((w >> 5) & 31u) != 30u &&
        (((w >> 24) & 1u) == 0u || (w & 31u) != 30u)) return 1; /* BLRAA* */
    if ((w & 0xFFE0001Fu) == 0xD4200000u || (w & 0xFFFF0000u) == 0x00000000u) return 1; /* BRK / UDF */
    /* LDP Wt/Xt (32-bit or 64-bit, signed/pre/post/non-temporal) overwriting x30 without reading x30 */
    if (((w & 0x7FC00000u) == 0x29400000u || (w & 0x7FC00000u) == 0x28C00000u ||
         (w & 0x7FC00000u) == 0x29C00000u || (w & 0x7FC00000u) == 0x28400000u)) {
        uint32_t rt1 = w & 31u, rt2 = (w >> 10) & 31u, rn = (w >> 5) & 31u;
        if ((rt1 == 30u || rt2 == 30u) && rn != 30u) return 1;
    }
    uint32_t rd = w & 31u;
    if (rd == 30u) {
        uint32_t rn = (w >> 5) & 31u;
        uint32_t rm = (w >> 16) & 31u;
        /* UMOV / SMOV w30/x30, Vn[i] (heavily used by clang when allocating w30 as SIMD scratch) */
        if ((w & 0xBFE0EC00u) == 0x0E002C00u) return 1;
        /* LDRB/LDRH/LDR Wt/Xt unsigned offset, or 32/64-bit unscaled/pre/post/reg-offset, or literal */
        if ((w & 0x3FC00000u) == 0x39400000u && rn != 30u) return 1;
        if ((w & 0xBFE00000u) == 0xB8400000u && ((w >> 10) & 3u) != 2u && rn != 30u) return 1;
        if ((w & 0xBFE00C00u) == 0xB8600800u && rn != 30u && rm != 30u) return 1;
        if ((w & 0x3F000000u) == 0x18000000u && ((w >> 30) & 3u) != 3u) return 1; /* LDR/LDRSW lit */
        /* ADR / ADRP x30, label */
        if ((w & 0x1F000000u) == 0x10000000u) return 1;
        /* MOVN / MOVZ w30/x30, #imm (excludes MOVK which reads rd) */
        if ((w & 0x7F800000u) == 0x12800000u || (w & 0x7F800000u) == 0x52800000u) return 1;
        /* ADD/ADDS/SUB/SUBS imm; AND/ORR/EOR/ANDS imm; SBFM/UBFM (excludes BFM) */
        if ((w & 0x1F800000u) == 0x11000000u && rn != 30u) return 1;
        if ((w & 0x1F800000u) == 0x12000000u && rn != 30u) return 1;
        if (((w & 0x7F800000u) == 0x13000000u || (w & 0x7F800000u) == 0x53000000u) && rn != 30u) return 1;
        /* ADD/SUB/logical shifted/extended reg; CSEL/CSINC/CSINV/CSNEG */
        if (((w & 0x1F000000u) == 0x0B000000u || (w & 0x1F000000u) == 0x0A000000u ||
             (w & 0x3FE00800u) == 0x1A800000u) && rn != 30u && rm != 30u) return 1;
    }
    return 0;
}

static int insn_may_touch_x30(uint32_t w) {
    uint32_t top = (w >> 24) & 0xFFu;
    if (top >= 0xD4u && top <= 0xD7u) {
        if (w == 0xD503201Fu || (w & 0xFFFFF000u) == 0xD5033000u) return 0;
        if ((w & 0xFFFFFF1Fu) == 0xD503241Fu) return 0; /* BTI */
        if ((w & 0xFFFFFF1Fu) == 0xD503211Fu) return 0; /* PACIA1716..AUTIB1716 only touch x16/x17 */
        if ((w & 0xFFD00000u) == 0xD5100000u) return (w & 31u) == 30u; /* MRS / MSR */
        return 1;
    }
    /* Pure AdvSIMD / FP data-processing instructions (bits[28:25] = x111) never touch GPR x30,
     * EXCEPT GPR<->SIMD copy/dup/umov/smov and FP<->GPR conversion/fmov/fjcvtzs. */
    if ((w & 0x0E000000u) == 0x0E000000u) {
        /* Exclude AdvSIMD GPR<->V copy (DUP/INS/SMOV/UMOV: bits[28:24]=01110, bits[23:21]=000, bit15=0, bit10=1, op4 in {1,3,5,7}) */
        int is_simd_gpr = ((w & 0xBFE0FC00u) == 0x0E000C00u) || /* DUP Vd, Rn */
                          ((w & 0xFFE0FC00u) == 0x4E001C00u) || /* INS Vd[i], Rn */
                          ((w & 0xBFE0EC00u) == 0x0E002C00u);   /* SMOV/UMOV Rd, Vn[i] */
        /* Exclude Scalar FP<->GPR (bits[28:24]=11110, bit21=0 or (bit21=1 && bits[11:10]==00 && bit15=0?)) */
        int is_fp_gpr   = ((w & 0x5F000000u) == 0x1E000000u) &&
                          (((w & 0x00200000u) == 0u) || ((w & 0x00000C00u) == 0u));
        if (!is_simd_gpr && !is_fp_gpr) return 0;
        return (w & 31u) == 30u || ((w >> 5) & 31u) == 30u;
    }
    if ((w & 0x1F000000u) == 0x10000000u) return (w & 31u) == 30u; /* ADR/ADRP */
    if ((w & 0x1F800000u) == 0x12800000u) return (w & 31u) == 30u; /* MOVN/Z/K */
    if ((w & 0x1F000000u) == 0x11000000u || (w & 0x1F800000u) == 0x12000000u || (w & 0x1F800000u) == 0x13000000u) {
        return (w & 31u) == 30u || ((w >> 5) & 31u) == 30u;
    }
    if ((w & 0x1F800000u) == 0x13800000u) {
        return (w & 31u) == 30u || ((w >> 5) & 31u) == 30u || ((w >> 16) & 31u) == 30u;
    }
    if ((w & 0x3F000000u) == 0x1C000000u) return 0; /* LDR Qt/Dt/St/Ht, label (SIMD literal) */
    if ((w & 0xBE000000u) == 0x0C000000u) {
        /* AdvSIMD load/store multiple/single structures: Rt is Vt, only Rn and (if post-idx reg) Rm are GPR */
        if (((w >> 5) & 31u) == 30u) return 1;
        if (((w >> 23) & 1u) && ((w >> 16) & 31u) == 30u) return 1;
        return 0;
    }
    if ((w & 0x3A000000u) == 0x28000000u) {
        int is_simd = ((w >> 26) & 1u) != 0u;
        if (is_simd) return ((w >> 5) & 31u) == 30u;
        return (w & 31u) == 30u || ((w >> 5) & 31u) == 30u || ((w >> 10) & 31u) == 30u;
    }
    if ((w & 0x3B000000u) == 0x39000000u) {
        int is_simd = ((w >> 26) & 1u) != 0u;
        if (is_simd) return ((w >> 5) & 31u) == 30u;
        return (w & 31u) == 30u || ((w >> 5) & 31u) == 30u;
    }
    if ((w & 0x3B200000u) == 0x38000000u && ((w >> 10) & 3u) != 2u) {
        int is_simd = ((w >> 26) & 1u) != 0u;
        if (is_simd) return ((w >> 5) & 31u) == 30u;
        return (w & 31u) == 30u || ((w >> 5) & 31u) == 30u;
    }
    if ((w & 0x3B200C00u) == 0x38200800u) {
        int is_simd = ((w >> 26) & 1u) != 0u;
        if (is_simd) return ((w >> 5) & 31u) == 30u || ((w >> 16) & 31u) == 30u;
        return (w & 31u) == 30u || ((w >> 5) & 31u) == 30u || ((w >> 16) & 31u) == 30u;
    }
    if ((w & 0x1F000000u) == 0x0B000000u || (w & 0x1F000000u) == 0x0A000000u) {
        return (w & 31u) == 30u || ((w >> 5) & 31u) == 30u || ((w >> 16) & 31u) == 30u;
    }
    if ((w & 31u) == 30u || ((w >> 5) & 31u) == 30u || ((w >> 10) & 31u) == 30u || ((w >> 16) & 31u) == 30u) {
        return 1;
    }
    return 0;
}

static int is_x30_dead_cfg(const uint8_t *buf, size_t start_pc, size_t map_lo, size_t map_hi) {
    size_t work[512];
    size_t visited[1536];
    int nw = 0, nv = 0;
    work[nw++] = start_pc;
    int steps = 0;
    while (nw > 0) {
        size_t pc = work[--nw];
        int seen = 0;
        for (int i = 0; i < nv; i++) {
            if (visited[i] == pc) { seen = 1; break; }
        }
        if (seen) continue;
        if (nv >= 1536) return 0;
        visited[nv++] = pc;
        while (pc + 4 <= map_hi) {
            if (++steps > 6144) return 0;
            uint32_t w = rd_u32(buf + pc);
            if (insn_kills_x30(w)) break;
            int bkind = 0;
            size_t t1 = 0, t2 = 0;
            if (decode_branch_target(w, pc, map_lo, map_hi, &bkind, &t1, &t2)) {
                if (bkind == 3) return 0;
                if (bkind == 1) {
                    int s1 = 0;
                    for (int i = 0; i < nv; i++) {
                        if (visited[i] == t1) { s1 = 1; break; }
                    }
                    if (s1) break;
                    if (nv >= 1536) return 0;
                    visited[nv++] = t1;
                    pc = t1;
                    continue;
                }
                if (bkind == 2) {
                    if (nw + 2 > 512) return 0;
                    work[nw++] = t1;
                    work[nw++] = t2;
                    break;
                }
            }
            if (insn_may_touch_x30(w)) return 0;
            pc += 4;
        }
        if (pc + 4 > map_hi) return 0;
    }
    return 1;
}

static int insn_uses_sp_base(uint32_t w) {
    if ((w & 0xFF200400u) == 0xF8200400u) return ((w >> 5) & 31u) == 31u; /* LDRAA/LDRAB */
    if ((w & 0x3F200C00u) == 0x38200000u && ((w >> 12) & 0xFu) <= 8u) return ((w >> 5) & 31u) == 31u; /* LSE */
    if ((w & 0x3FA07C00u) == 0x08A07C00u) return ((w >> 5) & 31u) == 31u; /* CAS */
    if ((w & 0xBFA17C01u) == 0x08207C00u) return ((w >> 5) & 31u) == 31u; /* CASP */
    return 0;
}

static int insn_uses_gpr30(uint32_t w) {
    if ((w & 0xFF200400u) == 0xF8200400u) { /* LDRAA/LDRAB */
        return ((w >> 5) & 31u) == 30u || (w & 31u) == 30u;
    }
    if ((w & 0x3F200C00u) == 0x38200000u || (w & 0x3FA07C00u) == 0x08A07C00u) { /* LSE / CAS */
        return ((w >> 16) & 31u) == 30u || ((w >> 5) & 31u) == 30u || (w & 31u) == 30u;
    }
    if ((w & 0xBFA07C00u) == 0x08207C00u) { /* CASP */
        uint32_t rs = (w >> 16) & 31u, rn = (w >> 5) & 31u, rt = w & 31u;
        return rs == 30u || rs + 1u == 30u || rn == 30u || rt == 30u || rt + 1u == 30u;
    }
    if ((w & 0xFFFFFC00u) == 0x1E7E0000u) { /* FJCVTZS Wd, Dn */
        return (w & 31u) == 30u;
    }
    if ((w & 0x7FE0FC00u) == 0x1EE00000u || (w & 0x7FE00000u) == 0x1EC00000u) {
        /* FP16 <-> GPR: check both Rd and Rn conservatively */
        return (w & 31u) == 30u || ((w >> 5) & 31u) == 30u;
    }
    return 0;
}

/* ---------- Shared Helper Body Generators (ending in RET) ---------- */

static int build_lse_helper(uint32_t w, uint32_t *seq) {
    uint32_t sz = (w >> 30) & 3u;
    uint32_t opc = (w >> 12) & 0xFu;
    uint32_t rs = (w >> 16) & 31u;
    uint32_t rn = (w >> 5) & 31u;
    uint32_t rt = w & 31u;
    int wide = (sz == 3u);
    uint32_t sf = wide ? 0x80000000u : 0u;
    int n = 0;

    /* Compact fast form when opc in {0,1,2,3,8}, rn != 31, and (rt == 31 || (rt != rn && rt != rs)) */
    if (opc <= 3u || opc == 8u) {
        if (rn != 31u && rt != 31u && rt != rn && rt != rs) {
            uint32_t avoid[3] = {rs, rn, rt};
            uint32_t t[2];
            if (!alloc_temps(avoid, 3, t, 2)) return -1;
            uint32_t t_new = t[0], t_st = t[1];
            seq[n++] = 0xD10243FFu; /* sub sp, sp, #0x90 */
            seq[n++] = 0xA90003E0u | (t_st << 10) | t_new;
            int loop_at = n;
            seq[n++] = encode_ldaxr(sz, rn, rt);
            if (opc == 8u) {
                seq[n++] = encode_stlxr(sz, t_st, rn, rs);
            } else {
                if (opc == 0u) seq[n++] = sf | 0x0B000000u | (rs << 16) | (rt << 5) | t_new;
                else if (opc == 1u) seq[n++] = sf | 0x0A200000u | (rs << 16) | (rt << 5) | t_new;
                else if (opc == 2u) seq[n++] = sf | 0x4A000000u | (rs << 16) | (rt << 5) | t_new;
                else seq[n++] = sf | 0x2A000000u | (rs << 16) | (rt << 5) | t_new;
                seq[n++] = encode_stlxr(sz, t_st, rn, t_new);
            }
            seq[n] = encode_cbnz(0, t_st, n, loop_at); n++;
            seq[n++] = 0xA94003E0u | (t_st << 10) | t_new;
            seq[n++] = 0x910243FFu; /* add sp, sp, #0x90 */
            seq[n++] = INSN_RET;
            return n;
        }
        if (rn != 31u && rt == 31u) {
            uint32_t avoid[2] = {rs, rn};
            uint32_t t[2];
            if (!alloc_temps(avoid, 2, t, 2)) return -1;
            uint32_t t_tmp = t[0], t_st = t[1];
            seq[n++] = 0xD10243FFu;
            seq[n++] = 0xA90003E0u | (t_st << 10) | t_tmp;
            int loop_at = n;
            seq[n++] = encode_ldaxr(sz, rn, t_tmp);
            if (opc == 8u) {
                seq[n++] = encode_stlxr(sz, t_st, rn, rs);
            } else {
                if (opc == 0u) seq[n++] = sf | 0x0B000000u | (rs << 16) | (t_tmp << 5) | t_tmp;
                else if (opc == 1u) seq[n++] = sf | 0x0A200000u | (rs << 16) | (t_tmp << 5) | t_tmp;
                else if (opc == 2u) seq[n++] = sf | 0x4A000000u | (rs << 16) | (t_tmp << 5) | t_tmp;
                else seq[n++] = sf | 0x2A000000u | (rs << 16) | (t_tmp << 5) | t_tmp;
                seq[n++] = encode_stlxr(sz, t_st, rn, t_tmp);
            }
            seq[n] = encode_cbnz(0, t_st, n, loop_at); n++;
            seq[n++] = 0xA94003E0u | (t_st << 10) | t_tmp;
            seq[n++] = 0x910243FFu;
            seq[n++] = INSN_RET;
            return n;
        }
    }

    /* General LSE form (including rt==rn/rs, rn==31, and smax/smin/umax/umin opc 4..7) */
    uint32_t avoid[3] = {rs, rn, rt};
    uint32_t t[6];
    int is_minmax = (opc >= 4u && opc <= 7u);
    int need_t = is_minmax ? (rn == 31u ? 6 : 5) : (rn == 31u ? 4 : 3);
    if (!alloc_temps(avoid, 3, t, need_t)) return -1;
    uint32_t t_old = t[0], t_new = t[1], t_st = t[2];
    uint32_t t_rsext = is_minmax ? t[3] : 0;
    uint32_t t_nzcv = is_minmax ? t[4] : 0;
    uint32_t base_rn = rn;
    seq[n++] = 0xD10403FFu; /* sub sp, sp, #0x100 */
    seq[n++] = 0xA90003E0u | (t_new << 10) | t_old;
    if (is_minmax) {
        seq[n++] = 0xA90103E0u | (t_rsext << 10) | t_st;
        if (rn == 31u) {
            base_rn = t[5];
            seq[n++] = 0xA90203E0u | (base_rn << 10) | t_nzcv;
            seq[n++] = 0x910403E0u | base_rn; /* add base_rn, sp, #0x100 */
        } else {
            seq[n++] = 0xF90013E0u | t_nzcv;
        }
        seq[n++] = 0xD53B4200u | t_nzcv; /* mrs t_nzcv, nzcv */
        int is_signed = (opc == 4u || opc == 5u);
        if (sz == 0u) seq[n++] = (is_signed ? 0x13001C00u : 0x53001C00u) | (rs << 5) | t_rsext;
        else if (sz == 1u) seq[n++] = (is_signed ? 0x13003C00u : 0x53003C00u) | (rs << 5) | t_rsext;
        else seq[n++] = encode_mov(t_rsext, rs, wide);
    } else if (rn == 31u) {
        base_rn = t[3];
        seq[n++] = 0xA90103E0u | (base_rn << 10) | t_st;
        seq[n++] = 0x910403E0u | base_rn; /* add base_rn, sp, #0x100 */
    } else {
        seq[n++] = 0xF9000BE0u | t_st;
    }

    int loop_at = n;
    seq[n++] = encode_ldaxr(sz, base_rn, t_old);
    if (opc == 8u) {
        seq[n++] = encode_mov(t_new, rs, wide);
    } else if (opc == 0u) {
        seq[n++] = sf | 0x0B000000u | (rs << 16) | (t_old << 5) | t_new;
    } else if (opc == 1u) {
        seq[n++] = sf | 0x0A200000u | (rs << 16) | (t_old << 5) | t_new;
    } else if (opc == 2u) {
        seq[n++] = sf | 0x4A000000u | (rs << 16) | (t_old << 5) | t_new;
    } else if (opc == 3u) {
        seq[n++] = sf | 0x2A000000u | (rs << 16) | (t_old << 5) | t_new;
    } else {
        /* smax(4): gt(12), smin(5): lt(11), umax(6): hi(8), umin(7): lo(3) */
        int is_signed = (opc == 4u || opc == 5u);
        uint32_t cond = (opc == 4u) ? 12u : (opc == 5u) ? 11u : (opc == 6u) ? 8u : 3u;
        if (sz == 0u && is_signed) seq[n++] = 0x13001C00u | (t_old << 5) | t_new;
        else if (sz == 1u && is_signed) seq[n++] = 0x13003C00u | (t_old << 5) | t_new;
        else seq[n++] = encode_mov(t_new, t_old, wide);
        seq[n++] = (wide ? 0xEB00001Fu : 0x6B00001Fu) | (t_rsext << 16) | (t_new << 5);
        seq[n++] = (wide ? 0x9A800000u : 0x1A800000u) | (t_rsext << 16) | (cond << 12) | (t_new << 5) | t_new;
    }
    seq[n++] = encode_stlxr(sz, t_st, base_rn, t_new);
    seq[n] = encode_cbnz(0, t_st, n, loop_at); n++;
    if (rt != 31u) seq[n++] = encode_mov(rt, t_old, wide);
    if (is_minmax) {
        seq[n++] = 0xD51B4200u | t_nzcv; /* msr nzcv, t_nzcv */
        if (rn == 31u) {
            seq[n++] = 0xA94203E0u | (base_rn << 10) | t_nzcv;
        } else {
            seq[n++] = 0xF94013E0u | t_nzcv;
        }
        seq[n++] = 0xA94103E0u | (t_rsext << 10) | t_st;
    } else if (rn == 31u) {
        seq[n++] = 0xA94103E0u | (base_rn << 10) | t_st;
    } else {
        seq[n++] = 0xF9400BE0u | t_st;
    }
    seq[n++] = 0xA94003E0u | (t_new << 10) | t_old;
    seq[n++] = 0x910403FFu;
    seq[n++] = INSN_RET;
    return n;
}

static int build_cas_helper(uint32_t w, uint32_t *seq) {
    uint32_t sz = (w >> 30) & 3u;
    uint32_t rs = (w >> 16) & 31u;
    uint32_t rn = (w >> 5) & 31u;
    uint32_t rt = w & 31u;
    int wide = (sz == 3u);
    uint32_t avoid[3] = {rs, rn, rt};
    uint32_t t[5];
    if (!alloc_temps(avoid, 3, t, rn == 31u ? 5 : 4)) return -1;
    uint32_t t_st = t[0], t_cur = t[1], t_exp = t[2], t_nzcv = t[3];
    uint32_t base_rn = rn;
    int n = 0;
    seq[n++] = 0xD10403FFu;
    seq[n++] = 0xA90003E0u | (t_cur << 10) | t_st;
    seq[n++] = 0xA90103E0u | (t_nzcv << 10) | t_exp;
    if (rn == 31u) {
        base_rn = t[4];
        seq[n++] = 0xF90013E0u | base_rn;
        seq[n++] = 0x910403E0u | base_rn; /* add base_rn, sp, #0x100 */
    }
    seq[n++] = 0xD53B4200u | t_nzcv;
    if (sz == 0u) seq[n++] = 0x53001C00u | (rs << 5) | t_exp;
    else if (sz == 1u) seq[n++] = 0x53003C00u | (rs << 5) | t_exp;
    else seq[n++] = encode_mov(t_exp, rs, wide);

    int loop_at = n;
    seq[n++] = encode_ldaxr(sz, base_rn, t_cur);
    seq[n++] = (wide ? 0xEB00001Fu : 0x6B00001Fu) | (t_exp << 16) | (t_cur << 5);
    int miss_br = n; seq[n++] = 0;
    seq[n++] = encode_stlxr(sz, t_st, base_rn, rt);
    seq[n] = encode_cbnz(0, t_st, n, loop_at); n++;
    int done_br = n; seq[n++] = 0;
    int miss_at = n;
    seq[n++] = INSN_CLREX;
    int done_at = n;
    seq[miss_br] = encode_cond_br(miss_br, miss_at, 1u); /* b.ne miss_at */
    seq[done_br] = 0x14000000u | ((uint32_t)(done_at - done_br) & 0x03FFFFFFu);

    if (rs != 31u) seq[n++] = encode_mov(rs, t_cur, wide);
    seq[n++] = 0xD51B4200u | t_nzcv;
    if (rn == 31u) seq[n++] = 0xF94013E0u | base_rn;
    seq[n++] = 0xA94103E0u | (t_nzcv << 10) | t_exp;
    seq[n++] = 0xA94003E0u | (t_cur << 10) | t_st;
    seq[n++] = 0x910403FFu;
    seq[n++] = INSN_RET;
    return n;
}

static int build_casp_helper(uint32_t w, uint32_t *seq) {
    uint32_t sz = (w >> 30) & 1u; /* 0 = 32-bit pair, 1 = 64-bit pair */
    uint32_t rs = (w >> 16) & 31u;
    uint32_t rn = (w >> 5) & 31u;
    uint32_t rt = w & 31u;
    int wide = (sz == 1u);
    if ((rs & 1u) || (rt & 1u)) return -1;
    uint32_t avoid[5] = {rs, rs + 1u, rn, rt, rt + 1u};
    uint32_t t[5];
    if (!alloc_temps(avoid, 5, t, rn == 31u ? 5 : 4)) return -1;
    uint32_t t_c0 = t[0], t_c1 = t[1], t_st = t[2], t_nzcv = t[3];
    uint32_t base_rn = rn;
    int n = 0;

    seq[n++] = 0xD10403FFu;
    seq[n++] = 0xA90003E0u | (t_c1 << 10) | t_c0;
    seq[n++] = 0xA90103E0u | (t_nzcv << 10) | t_st;
    if (rn == 31u) {
        base_rn = t[4];
        seq[n++] = 0xF90013E0u | base_rn;
        seq[n++] = 0x910403E0u | base_rn; /* add base_rn, sp, #0x100 (= original sp!) */
    }
    seq[n++] = 0xD53B4200u | t_nzcv;

    int loop_at = n;
    /* ldaxp t_c0, t_c1, [base_rn] */
    seq[n++] = (wide ? 0xC87F8000u : 0x887F8000u) | (t_c1 << 10) | (base_rn << 5) | t_c0;
    /* cmp t_c0, rs */
    seq[n++] = (wide ? 0xEB00001Fu : 0x6B00001Fu) | (rs << 16) | (t_c0 << 5);
    /* ccmp t_c1, rs+1, #0, eq */
    seq[n++] = (wide ? 0xFA400000u : 0x7A400000u) | ((rs + 1u) << 16) | (t_c1 << 5);
    int miss_br = n; seq[n++] = 0;
    /* stlxp w(t_st), rt, rt+1, [base_rn] */
    seq[n++] = (wide ? 0xC8208000u : 0x88208000u) | (t_st << 16) | ((rt + 1u) << 10) | (base_rn << 5) | rt;
    seq[n] = encode_cbnz(0, t_st, n, loop_at); n++;
    int done_br = n; seq[n++] = 0;
    int miss_at = n;
    seq[n++] = INSN_CLREX;
    int done_at = n;
    seq[miss_br] = encode_cond_br(miss_br, miss_at, 1u);
    seq[done_br] = 0x14000000u | ((uint32_t)(done_at - done_br) & 0x03FFFFFFu);

    if (rs != 30u) {
        if (rs != 31u) seq[n++] = encode_mov(rs, t_c0, wide);
        if (rs + 1u != 31u) seq[n++] = encode_mov(rs + 1u, t_c1, wide);
    }
    seq[n++] = 0xD51B4200u | t_nzcv;
    if (rn == 31u) seq[n++] = 0xF94013E0u | base_rn;
    seq[n++] = 0xA94103E0u | (t_nzcv << 10) | t_st;
    seq[n++] = 0xA94003E0u | (t_c1 << 10) | t_c0;
    seq[n++] = 0x910403FFu;
    seq[n++] = INSN_RET;
    return n;
}

static int build_fjcvtzs_helper(uint32_t w, uint32_t *seq) {
    uint32_t rd = w & 31u;
    uint32_t rn = (w >> 5) & 31u; /* Dn */
    uint32_t fa = (rn == 28u) ? 29u : 28u;
    uint32_t avoid[1] = {rd};
    uint32_t t[3];
    if (!alloc_temps(avoid, 1, t, 3)) return -1;
    uint32_t t_bits = t[0], t_exp = t[1], t_man = t[2];
    int n = 0;

    seq[n++] = 0xD10303FFu; /* sub sp, sp, #0xc0 */
    seq[n++] = 0x3D8003E0u | fa; /* str q(fa), [sp] */
    seq[n++] = 0xA90103E0u | (t_exp << 10) | t_bits;
    seq[n++] = 0xF90013E0u | t_man;

    /* Fast path: fcvtzs t_man(w), d(rn); scvtf d(fa), t_man(w); fcmp d(rn), d(fa) */
    seq[n++] = 0x1E780000u | (rn << 5) | t_man; /* fcvtzs w(t_man), d(rn) */
    seq[n++] = 0x1E620000u | (t_man << 5) | fa; /* scvtf d(fa), w(t_man) */
    seq[n++] = 0x9E660000u | (rn << 5) | t_bits; /* fmov x(t_bits), d(rn) */
    seq[n++] = 0x1E602000u | (fa << 16) | (rn << 5); /* fcmp d(rn), d(fa) */
    int slow_br1 = n; seq[n++] = 0; /* b.ne slow */
    /* Exclude -0.0 (t_bits == 0x8000000000000000): lsr t_exp, t_bits, #32; cmp w(t_exp), #0x80000000 */
    int not_zero_br = n; seq[n++] = 0; /* cbnz w(t_man), exact_ok */
    int neg_zero_br = n; seq[n++] = 0; /* tbnz x(t_bits), #63, zero_not_exact */
    int exact_ok = n;
    /* Set NZCV = 0b0100 (Z=1, N=0, C=0, V=0): movz t_exp, #0x4000, lsl #16; msr nzcv, t_exp */
    seq[n++] = 0xD2A80000u | t_exp;
    seq[n++] = 0xD51B4200u | t_exp;
    int finish_br1 = n; seq[n++] = 0;

    int slow_at = n;
    /* exp = ((t_bits >> 52) & 0x7FF) - 1023 */
    seq[n++] = 0xD374F800u | (t_bits << 5) | t_exp; /* ubfx x(t_exp), x(t_bits), #52, #11 */
    seq[n++] = 0x710FFC00u | (t_exp << 5) | t_exp;  /* subs w(t_exp), w(t_exp), #1023 */
    int zero_br1 = n; seq[n++] = 0;                 /* b.lt out_zero */
    seq[n++] = 0x7101501Fu | (t_exp << 5);          /* cmp w(t_exp), #84 */
    int zero_br2 = n; seq[n++] = 0;                 /* b.ge out_zero */
    /* mant = (t_bits & 0x000FFFFFFFFFFFFF) | (1ULL << 52) */
    seq[n++] = 0x9240CC00u | (t_bits << 5) | t_man; /* and x(t_man), x(t_bits), #0xfffffffffffff */
    seq[n++] = 0xB24C0000u | (t_man << 5) | t_man;  /* orr x(t_man), x(t_man), #0x10000000000000 */
    /* if exp <= 52: mag = mant >> (52 - exp); else mag = mant << (exp - 52) */
    seq[n++] = 0x7100D000u | (t_exp << 5) | t_exp;  /* subs w(t_exp), w(t_exp), #52 */
    int shl_br = n; seq[n++] = 0;                   /* b.gt do_shl */
    seq[n++] = 0x4B0003E0u | (t_exp << 16) | t_exp; /* neg w(t_exp), w(t_exp) */
    seq[n++] = 0x9AC02400u | (t_exp << 16) | (t_man << 5) | t_man; /* lsr x(t_man), x(t_man), x(t_exp) */
    int sign_br = n; seq[n++] = 0;
    int shl_at = n;
    seq[n++] = 0x9AC02000u | (t_exp << 16) | (t_man << 5) | t_man; /* lsl x(t_man), x(t_man), x(t_exp) */
    int sign_at = n;
    int pos_br = n; seq[n++] = 0; /* tbz x(t_bits), #63, set_z0 */
    seq[n++] = 0x4B0003E0u | (t_man << 16) | t_man; /* neg w(t_man), w(t_man) */
    int set_z0_br = n; seq[n++] = 0;

    int out_zero_at = n;
    seq[n++] = 0x52800000u | t_man; /* mov w(t_man), #0 */
    int set_z0_at = n;
    seq[n++] = 0xD51B421Fu; /* msr nzcv, xzr (Z=0, N=0, C=0, V=0) */

    int finish_at = n;
    if (rd != 31u) seq[n++] = encode_mov(rd, t_man, 0);
    seq[n++] = 0xF94013E0u | t_man;
    seq[n++] = 0xA94103E0u | (t_exp << 10) | t_bits;
    seq[n++] = 0x3DC003E0u | fa; /* ldr q(fa), [sp] */
    seq[n++] = 0x910303FFu;      /* add sp, sp, #0xc0 */
    seq[n++] = INSN_RET;

    seq[slow_br1] = encode_cond_br(slow_br1, slow_at, 1u); /* b.ne */
    seq[not_zero_br] = encode_cbnz(0, t_man, not_zero_br, exact_ok);
    /* tbnz x(t_bits), #63, out_zero_at */
    seq[neg_zero_br] = 0xB7F80000u | (((uint32_t)(out_zero_at - neg_zero_br) & 0x3FFFu) << 5) | t_bits;
    seq[finish_br1] = 0x14000000u | ((uint32_t)(finish_at - finish_br1) & 0x03FFFFFFu);
    seq[zero_br1] = encode_cond_br(zero_br1, out_zero_at, 11u); /* b.lt */
    seq[zero_br2] = encode_cond_br(zero_br2, out_zero_at, 10u); /* b.ge */
    seq[shl_br] = encode_cond_br(shl_br, shl_at, 12u);          /* b.gt */
    seq[sign_br] = 0x14000000u | ((uint32_t)(sign_at - sign_br) & 0x03FFFFFFu);
    /* tbz x(t_bits), #63, set_z0_at */
    seq[pos_br] = 0xB6F80000u | (((uint32_t)(set_z0_at - pos_br) & 0x3FFFu) << 5) | t_bits;
    seq[set_z0_br] = 0x14000000u | ((uint32_t)(set_z0_at - set_z0_br) & 0x03FFFFFFu);
    (void)encode_cbz;
    return n;
}

static void pick_fp_temps(const uint32_t *avoid, int navoid, uint32_t *out, int need) {
    int got = 0;
    for (uint32_t r = 28; r <= 31 && got < need; r++) {
        int bad = 0;
        for (int i = 0; i < navoid; i++) if (avoid[i] == r) { bad = 1; break; }
        if (!bad) out[got++] = r;
    }
    for (uint32_t r = 16; r <= 27 && got < need; r++) {
        int bad = 0;
        for (int i = 0; i < navoid; i++) if (avoid[i] == r) { bad = 1; break; }
        if (!bad) out[got++] = r;
    }
}

static int build_fp16_helper(uint32_t w, uint32_t *seq) {
    int n = 0;
    /* 1. FCMP / FCMPE Hn, Hm / #0.0 */
    if ((w & 0xFFE0FC07u) == 0x1EE02000u) {
        uint32_t rn = (w >> 5) & 31u;
        uint32_t rm = (w >> 16) & 31u;
        int vs_zero = (w & 8u) != 0u;
        int sig = (w & 16u) != 0u;
        uint32_t avoid[2] = {rn, vs_zero ? rn : rm};
        uint32_t fp[2];
        pick_fp_temps(avoid, 2, fp, 2);
        seq[n++] = 0xD102C3FFu; /* sub sp, sp, #0xb0 */
        seq[n++] = 0xAD0003E0u | (fp[1] << 10) | fp[0];
        seq[n++] = 0x1EE24000u | (rn << 5) | fp[0]; /* fcvt s(fp0), h(rn) */
        if (vs_zero) {
            seq[n++] = (sig ? 0x1E202018u : 0x1E202008u) | (fp[0] << 5);
        } else {
            seq[n++] = 0x1EE24000u | (rm << 5) | fp[1];
            seq[n++] = (sig ? 0x1E202010u : 0x1E202000u) | (fp[1] << 16) | (fp[0] << 5);
        }
        seq[n++] = 0xAD4003E0u | (fp[1] << 10) | fp[0];
        seq[n++] = 0x9102C3FFu;
        seq[n++] = INSN_RET;
        return n;
    }
    /* 2. FCCMP / FCCMPE Hn, Hm, #nzcv, cond */
    if ((w & 0xFFE00C00u) == 0x1EE00400u) {
        uint32_t rn = (w >> 5) & 31u, rm = (w >> 16) & 31u;
        uint32_t avoid[2] = {rn, rm};
        uint32_t fp[2];
        pick_fp_temps(avoid, 2, fp, 2);
        seq[n++] = 0xD102C3FFu;
        seq[n++] = 0xAD0003E0u | (fp[1] << 10) | fp[0];
        seq[n++] = 0x1EE24000u | (rn << 5) | fp[0];
        seq[n++] = 0x1EE24000u | (rm << 5) | fp[1];
        uint32_t f32 = (w ^ 0x00C00000u) & ~(0x1Fu << 16) & ~(0x1Fu << 5);
        seq[n++] = f32 | (fp[1] << 16) | (fp[0] << 5);
        seq[n++] = 0xAD4003E0u | (fp[1] << 10) | fp[0];
        seq[n++] = 0x9102C3FFu;
        seq[n++] = INSN_RET;
        return n;
    }
    /* 3. FMOV Hd, #imm8 (when lo8 != 0) */
    if ((w & 0xFFE01FE0u) == 0x1EE01000u) {
        uint32_t rd = w & 31u;
        uint16_t bits = fp16_imm8_bits((w >> 13) & 0xFFu);
        seq[n++] = 0xD10243FFu;
        seq[n++] = 0xF90003E9u; /* str x9, [sp] */
        seq[n++] = 0x52800009u | ((uint32_t)bits << 5); /* movz w9, #bits */
        seq[n++] = 0x1E270000u | (9u << 5) | rd;        /* fmov s(rd), w9 */
        seq[n++] = 0xF94003E9u;
        seq[n++] = 0x910243FFu;
        seq[n++] = INSN_RET;
        return n;
    }
    /* 4. FMOV Hd, Wn / Xn (when rn != 31) */
    if ((w & 0x7FFFFC00u) == 0x1EE70000u) {
        uint32_t rd = w & 31u, rn = (w >> 5) & 31u;
        seq[n++] = 0x6F00E400u | rd;                 /* movi v(rd).2d, #0 */
        seq[n++] = 0x4E021C00u | (rn << 5) | rd;     /* ins v(rd).h[0], w(rn) */
        seq[n++] = INSN_RET;
        return n;
    }
    /* 5. Scalar FP16 1-source */
    if (is_fp16_1src_unsupported(w)) {
        uint32_t rd = w & 31u, rn = (w >> 5) & 31u;
        uint32_t avoid[2] = {rd, rn};
        uint32_t fp[1];
        pick_fp_temps(avoid, 2, fp, 1);
        seq[n++] = 0xD10243FFu;
        seq[n++] = 0x3D8003E0u | fp[0];
        seq[n++] = 0x1EE24000u | (rn << 5) | fp[0];
        uint32_t f32 = (w ^ 0x00C00000u) & ~0x3FFu;
        seq[n++] = f32 | (fp[0] << 5) | fp[0];
        seq[n++] = 0x1E23C000u | (fp[0] << 5) | rd; /* fcvt h(rd), s(fp0) */
        seq[n++] = 0x3DC003E0u | fp[0];
        seq[n++] = 0x910243FFu;
        seq[n++] = INSN_RET;
        return n;
    }
    /* 6. Scalar FP16 2-source */
    if (is_fp16_2src_unsupported(w)) {
        uint32_t rd = w & 31u, rn = (w >> 5) & 31u, rm = (w >> 16) & 31u;
        uint32_t avoid[3] = {rd, rn, rm};
        uint32_t fp[2];
        pick_fp_temps(avoid, 3, fp, 2);
        seq[n++] = 0xD102C3FFu;
        seq[n++] = 0xAD0003E0u | (fp[1] << 10) | fp[0];
        seq[n++] = 0x1EE24000u | (rn << 5) | fp[0];
        seq[n++] = 0x1EE24000u | (rm << 5) | fp[1];
        uint32_t f32 = (w ^ 0x00C00000u) & ~(0x1Fu << 16) & ~0x3FFu;
        seq[n++] = f32 | (fp[1] << 16) | (fp[0] << 5) | fp[0];
        seq[n++] = 0x1E23C000u | (fp[0] << 5) | rd;
        seq[n++] = 0xAD4003E0u | (fp[1] << 10) | fp[0];
        seq[n++] = 0x9102C3FFu;
        seq[n++] = INSN_RET;
        return n;
    }
    /* 7. Scalar FP16 3-source (FMADD/FMSUB/FNMADD/FNMSUB Hd, Hn, Hm, Ha) */
    if ((w & 0xFFC00000u) == 0x1FC00000u) {
        uint32_t rd = w & 31u, rn = (w >> 5) & 31u, ra = (w >> 10) & 31u, rm = (w >> 16) & 31u;
        uint32_t avoid[4] = {rd, rn, rm, ra};
        uint32_t fp[3];
        pick_fp_temps(avoid, 4, fp, 3);
        seq[n++] = 0xD102C3FFu;
        seq[n++] = 0xAD0003E0u | (fp[1] << 10) | fp[0];
        seq[n++] = 0x3D800BE0u | fp[2]; /* str q(fp2), [sp, #0x20] */
        seq[n++] = 0x1EE24000u | (rn << 5) | fp[0];
        seq[n++] = 0x1EE24000u | (rm << 5) | fp[1];
        seq[n++] = 0x1EE24000u | (ra << 5) | fp[2];
        uint32_t f32 = (w ^ 0x00C00000u) & ~(0x1Fu << 16) & ~(0x1Fu << 10) & ~0x3FFu;
        seq[n++] = f32 | (fp[1] << 16) | (fp[2] << 10) | (fp[0] << 5) | fp[0];
        seq[n++] = 0x1E23C000u | (fp[0] << 5) | rd;
        seq[n++] = 0x3DC00BE0u | fp[2];
        seq[n++] = 0xAD4003E0u | (fp[1] << 10) | fp[0];
        seq[n++] = 0x9102C3FFu;
        seq[n++] = INSN_RET;
        return n;
    }
    /* 8. Scalar FP16 <-> Int GPR & Fixed-point */
    if (is_fp16_gpr_conv_unsupported(w) || is_fp16_fixpt_unsupported(w)) {
        uint32_t rd = w & 31u, rn = (w >> 5) & 31u;
        uint32_t rmode = (w >> 19) & 3u, opcode = (w >> 16) & 7u;
        int int_to_fp = (rmode == 0u && (opcode == 2u || opcode == 3u));
        uint32_t avoid[1] = {int_to_fp ? rd : rn};
        uint32_t fp[1];
        pick_fp_temps(avoid, 1, fp, 1);
        seq[n++] = 0xD10243FFu;
        seq[n++] = 0x3D8003E0u | fp[0];
        if (int_to_fp) {
            uint32_t f32 = (w ^ 0x00C00000u) & ~0x1Fu;
            seq[n++] = f32 | fp[0];
            seq[n++] = 0x1E23C000u | (fp[0] << 5) | rd;
        } else {
            seq[n++] = 0x1EE24000u | (rn << 5) | fp[0];
            uint32_t f32 = (w ^ 0x00C00000u) & ~(0x1Fu << 5);
            seq[n++] = f32 | (fp[0] << 5);
        }
        seq[n++] = 0x3DC003E0u | fp[0];
        seq[n++] = 0x910243FFu;
        seq[n++] = INSN_RET;
        return n;
    }
    return -1;
}

static int build_ldra_helper(uint32_t w, uint32_t *seq) {
    /* LDRAA/LDRAB large offset fallback (S=1 with off < -256 or W=1 with off outside [-256, 255]) */
    uint32_t s = (w >> 22) & 1u;
    uint32_t imm9 = (w >> 12) & 0x1FFu;
    uint32_t wb = (w >> 11) & 1u;
    uint32_t rn = (w >> 5) & 31u;
    uint32_t rt = w & 31u;
    int32_t simm10 = (int32_t)((s << 9) | imm9);
    if (s) simm10 -= 1024;
    int32_t byte_off = simm10 * 8;
    uint32_t abs_off = (uint32_t)(byte_off < 0 ? -byte_off : byte_off);
    uint32_t imm = (abs_off == 4096u) ? 0x00400400u : (abs_off << 10);
    int n = 0;

    if (wb) {
        /* Pre-index writeback: Rn = Rn +/- abs_off; Rt = [Rn] */
        seq[n++] = (byte_off < 0 ? 0xD1000000u : 0x91000000u) | imm | (rn << 5) | rn;
        seq[n++] = 0xF9400000u | (rn << 5) | rt;
        seq[n++] = INSN_RET;
        return n;
    }
    /* Signed negative offset < -256 without writeback */
    if (rt != 31u && rt != rn) {
        seq[n++] = 0xD1000000u | imm | (rn << 5) | rt;
        seq[n++] = 0xF9400000u | (rt << 5) | rt;
        seq[n++] = INSN_RET;
        return n;
    }
    uint32_t avoid[2] = {rn, rt};
    uint32_t t[1];
    if (!alloc_temps(avoid, 2, t, 1)) return -1;
    seq[n++] = 0xD10243FFu;
    seq[n++] = 0xF90003E0u | t[0];
    if (rn == 31u) {
        seq[n++] = 0x910243E0u | t[0]; /* add t[0], sp, #0x90 (original sp) */
        seq[n++] = 0xD1000000u | imm | (t[0] << 5) | t[0];
    } else {
        seq[n++] = 0xD1000000u | imm | (rn << 5) | t[0];
    }
    seq[n++] = 0xF9400000u | (t[0] << 5) | rt;
    seq[n++] = 0xF94003E0u | t[0];
    seq[n++] = 0x910243FFu;
    seq[n++] = INSN_RET;
    return n;
}

static int build_any_helper(uint32_t w, uint32_t *seq) {
    if ((w & 0x3F200C00u) == 0x38200000u && ((w >> 12) & 0xFu) <= 8u) return build_lse_helper(w, seq);
    if ((w & 0x3FA07C00u) == 0x08A07C00u) return build_cas_helper(w, seq);
    if ((w & 0xBFA17C01u) == 0x08207C00u) return build_casp_helper(w, seq);
    if ((w & 0xFFFFFC00u) == 0x1E7E0000u) return build_fjcvtzs_helper(w, seq);
    if ((w & 0xFF200400u) == 0xF8200400u) return build_ldra_helper(w, seq);
    if (ygr_is_neon_v8x_unsupported(w)) return ygr_build_neon_v8x_helper(w, seq);
    return build_fp16_helper(w, seq);
}

static uint32_t canonical_helper_insn(uint32_t w) {
    /* Since our LL/SC helpers always use sequentially-consistent LDAXR+STLXR, A/R/L ordering bits merge */
    if ((w & 0x3F200C00u) == 0x38200000u && ((w >> 12) & 0xFu) <= 8u) return w & ~0x00C00000u;
    if ((w & 0x3FA07C00u) == 0x08A07C00u) return w & ~0x00408000u;
    if ((w & 0xBFA17C01u) == 0x08207C00u) return w & ~0x00408000u;
    return w;
}

/* ---------- Proximity-Aware Global Shared-Region Cave Allocator ---------- */

#define ARENA_MAX_BUCKETS 2048

typedef struct {
    DscFile *files;
    int nfiles;
    CaveSpan *caves;
    size_t ncaves;
    size_t cap_caves;
    HelperEntry *htab;
    size_t htab_mask; /* power of 2 - 1 */
    size_t htab_count;
    uint64_t bkeys[ARENA_MAX_BUCKETS];
    uint64_t bfree[ARENA_MAX_BUCKETS];
    int nbuckets;
    pthread_mutex_t mu;
} Arena;

static void arena_bucket_add(Arena *ar, uint64_t b, int64_t delta) {
    for (int i = 0; i < ar->nbuckets; i++) {
        if (ar->bkeys[i] == b) {
            if (delta < 0 && (uint64_t)(-delta) > ar->bfree[i]) ar->bfree[i] = 0;
            else ar->bfree[i] = (uint64_t)((int64_t)ar->bfree[i] + delta);
            return;
        }
    }
    if (delta > 0 && ar->nbuckets < ARENA_MAX_BUCKETS) {
        ar->bkeys[ar->nbuckets] = b;
        ar->bfree[ar->nbuckets] = (uint64_t)delta;
        ar->nbuckets++;
    }
}

static void arena_add_cave(Arena *ar, int fidx, size_t lo_off, size_t hi_off, uint64_t lo_vm, Stats *st) {
    lo_off = (lo_off + 3u) & ~(size_t)3u;
    hi_off = hi_off & ~(size_t)3u;
    if (hi_off <= lo_off) return;
    const uint8_t *buf = ar->files[fidx].buf;
    /* Split into maximal zero-verified runs (>= 8 bytes) inside [lo_off, hi_off) */
    size_t p = lo_off;
    while (p + 4 <= hi_off) {
        if (rd_u32(buf + p) != 0u) { p += 4; continue; }
        size_t run_start = p;
        while (p + 4 <= hi_off && rd_u32(buf + p) == 0u) p += 4;
        size_t run_end = p;
        if (run_end - run_start >= 8u) {
            if (ar->ncaves == ar->cap_caves) {
                ar->cap_caves = ar->cap_caves ? ar->cap_caves * 2 : 1024;
                ar->caves = xrealloc(ar->caves, ar->cap_caves * sizeof(CaveSpan));
            }
            uint64_t cvm = lo_vm + (run_start - lo_off);
            size_t csz = run_end - run_start;
            ar->caves[ar->ncaves++] = (CaveSpan){
                .file_idx = fidx,
                .lo_off = run_start,
                .cur_hi_off = run_end,
                .lo_vm = cvm
            };
            arena_bucket_add(ar, cvm >> 26, (int64_t)csz);
            st->cave_bytes_avail += csz;
        }
    }
}

static void arena_add_reclaimed_cave(Arena *ar, int fidx, size_t lo_off, size_t hi_off, uint64_t lo_vm, Stats *st) {
    if (hi_off < lo_off + 8u) return;
    if (ar->ncaves == ar->cap_caves) {
        ar->cap_caves = ar->cap_caves ? ar->cap_caves * 2 : 1024;
        ar->caves = xrealloc(ar->caves, ar->cap_caves * sizeof(CaveSpan));
    }
    size_t csz = hi_off - lo_off;
    ar->caves[ar->ncaves++] = (CaveSpan){
        .file_idx = fidx,
        .lo_off = lo_off,
        .cur_hi_off = hi_off,
        .lo_vm = lo_vm
    };
    arena_bucket_add(ar, lo_vm >> 26, (int64_t)csz);
    st->cave_bytes_avail += csz;
}

static uint64_t arena_bucket_free(const Arena *ar, uint64_t b) {
    for (int i = 0; i < ar->nbuckets; i++) {
        if (ar->bkeys[i] == b) return ar->bfree[i];
    }
    return 0;
}

static void arena_dir_free_bytes(const Arena *ar, uint64_t center_vm, uint64_t *above, uint64_t *below) {
    uint64_t cb = center_vm >> 26;
    uint64_t a = 0, bl = 0;
    for (int i = 0; i < ar->nbuckets; i++) {
        if (ar->bkeys[i] > cb) a += ar->bfree[i];
        else if (ar->bkeys[i] < cb) bl += ar->bfree[i];
    }
    *above = a;
    *below = bl;
}

static void arena_unalloc_words(Arena *ar, size_t cave_idx, int nwords, Stats *st) {
    size_t bytes = (size_t)nwords * 4u;
    CaveSpan *c = &ar->caves[cave_idx];
    c->cur_hi_off += bytes;
    arena_bucket_add(ar, c->lo_vm >> 26, (int64_t)bytes);
    st->cave_bytes_used -= bytes;
}

/* dir_mode: 0 = closest to near_vm; +1 = strictly pos_vm > near_vm (furthest forward);
 *          -1 = strictly pos_vm < near_vm (furthest backward). */
static int arena_alloc_words(Arena *ar, int prefer_file_idx, uint64_t near_vm, uint64_t must_reach_vm,
                             uint64_t min_region_free, int dir_mode, int nwords,
                             int *out_fidx, size_t *out_off, uint64_t *out_vm,
                             size_t *out_cave_idx, Stats *st) {
    size_t bytes = (size_t)nwords * 4u;
    int start_pass = (prefer_file_idx < 0 || dir_mode != 0) ? 1 : 0;
    for (int pass = start_pass; pass < 2; pass++) {
        ssize_t best_i = -1;
        uint64_t best_metric = (dir_mode == 1) ? 0u : UINT64_MAX;
        for (size_t i = 0; i < ar->ncaves; i++) {
            CaveSpan *c = &ar->caves[i];
            if (pass == 0 && c->file_idx != prefer_file_idx) continue;
            if (pass == 1 && prefer_file_idx >= 0 && dir_mode == 0 && c->file_idx == prefer_file_idx) continue;
            if (c->cur_hi_off - c->lo_off < bytes) continue;
            size_t pos_off = c->cur_hi_off - bytes;
            uint64_t pos_vm = c->lo_vm + (pos_off - c->lo_off);
            if (dir_mode == 1 && pos_vm <= near_vm) continue;
            if (dir_mode == -1 && pos_vm >= near_vm) continue;
            if (!can_branch(near_vm, pos_vm) || !can_branch(pos_vm + bytes - 4u, near_vm + 4u)) continue;
            if (must_reach_vm != 0 && !can_branch(pos_vm + 8u, must_reach_vm)) continue;
            if (min_region_free > 0 && arena_bucket_free(ar, pos_vm >> 26) < min_region_free + bytes) continue;
            if (pass == 0 && dir_mode == 0) {
                best_i = (ssize_t)i;
                break;
            }
            if (dir_mode == 1) {
                if (pos_vm > best_metric) { best_metric = pos_vm; best_i = (ssize_t)i; }
            } else if (dir_mode == -1) {
                if (pos_vm < best_metric) { best_metric = pos_vm; best_i = (ssize_t)i; }
            } else {
                uint64_t dist = (pos_vm > near_vm) ? (pos_vm - near_vm) : (near_vm - pos_vm);
                if (dist < best_metric) { best_metric = dist; best_i = (ssize_t)i; }
            }
        }
        if (best_i >= 0) {
            CaveSpan *c = &ar->caves[best_i];
            size_t pos_off = c->cur_hi_off - bytes;
            uint64_t pos_vm = c->lo_vm + (pos_off - c->lo_off);
            c->cur_hi_off = pos_off;
            arena_bucket_add(ar, c->lo_vm >> 26, -(int64_t)bytes);
            *out_fidx = c->file_idx;
            *out_off = pos_off;
            *out_vm = pos_vm;
            if (out_cave_idx) *out_cave_idx = (size_t)best_i;
            st->cave_bytes_used += bytes;
            return 1;
        }
    }
    return 0;
}

#define RELAY_HOP_FLOOR_BYTES     (8u * 1024u)
#define LOCAL_RELAY_RESERVE_BYTES (48u * 1024u)
#define ABUNDANT_BUCKET_BYTES     (96u * 1024u)
#define MAX_RELAY_HOPS 24

static int can_adrp(uint64_t from_vm, uint64_t to_vm) {
    int64_t delta = (int64_t)(to_vm & ~0xFFFULL) - (int64_t)(from_vm & ~0xFFFULL);
    return (delta >= -(int64_t)0x100000000LL && delta <= (int64_t)0xFFFFF000LL);
}

static uint32_t encode_adrp(uint64_t pc, uint64_t target, uint32_t rd) {
    int64_t pages = ((int64_t)(target & ~0xFFFULL) - (int64_t)(pc & ~0xFFFULL)) / 4096LL;
    uint32_t imm = (uint32_t)pages & 0x1FFFFFu;
    return 0x90000000u | ((imm & 3u) << 29) | (((imm >> 2) & 0x7FFFFu) << 5) | (rd & 31u);
}

static uint32_t pick_scratch_gpr(uint32_t w) {
    if (ygr_is_neon_v8x_unsupported(w)) return 16u;
    uint32_t rd = w & 31u, rn = (w >> 5) & 31u, rs = (w >> 10) & 31u, rm = (w >> 16) & 31u;
    static const uint32_t cands[9] = { 16u, 17u, 15u, 14u, 13u, 12u, 11u, 10u, 9u };
    for (int i = 0; i < 9; i++) {
        uint32_t r = cands[i];
        if (r != rd && r != rn && r != rs && r != rm && r != (rd + 1u) && r != (rm + 1u)) return r;
    }
    return 16u;
}

static int arena_alloc_far_body(Arena *ar, uint64_t from_vm, int nwords,
                                int *out_fidx, size_t *out_off, uint64_t *out_vm, Stats *st) {
    size_t bytes = (size_t)nwords * 4u;
    ssize_t best_i = -1;
    uint64_t best_bfree = 0;
    uint64_t local_bfree = arena_bucket_free(ar, from_vm >> 26);
    for (size_t i = 0; i < ar->ncaves; i++) {
        CaveSpan *c = &ar->caves[i];
        if (c->cur_hi_off - c->lo_off < bytes) continue;
        size_t pos_off = c->cur_hi_off - bytes;
        uint64_t pos_vm = c->lo_vm + (pos_off - c->lo_off);
        if (!can_adrp(from_vm, pos_vm)) continue;
        uint64_t bf = arena_bucket_free(ar, pos_vm >> 26);
        if (bf > best_bfree) {
            best_bfree = bf;
            best_i = (ssize_t)i;
        }
    }
    if (best_i < 0 || best_bfree < ABUNDANT_BUCKET_BYTES || best_bfree <= local_bfree) return 0;
    CaveSpan *c = &ar->caves[best_i];
    size_t pos_off = c->cur_hi_off - bytes;
    uint64_t pos_vm = c->lo_vm + (pos_off - c->lo_off);
    c->cur_hi_off = pos_off;
    arena_bucket_add(ar, c->lo_vm >> 26, -(int64_t)bytes);
    *out_fidx = c->file_idx;
    *out_off = pos_off;
    *out_vm = pos_vm;
    st->cave_bytes_used += bytes;
    return 1;
}

static void arena_dump_nearby(const Arena *ar, uint64_t origin_vm, const Stats *st) {
    uint64_t cb = origin_vm >> 26;
    fprintf(stderr, "[DIAG] origin=%#" PRIx64 " (b=%#" PRIx64 ") used=%" PRIu64 "/%" PRIu64
            " helpers=%" PRIu64 " direct=%" PRIu64 " tramps=%" PRIu64 " buckets=%d\n",
            origin_vm, cb, st->cave_bytes_used, st->cave_bytes_avail,
            st->shared_helpers_emitted, st->direct_helper_calls, st->per_site_trampolines, ar->nbuckets);
    for (int i = 0; i < ar->nbuckets; i++) {
        if ((ar->bkeys[i] + 6u >= cb && ar->bkeys[i] <= cb + 6u) || ar->bfree[i] >= 128u * 1024u) {
            fprintf(stderr, "  b=%#" PRIx64 " free=%" PRIu64 " B\n", ar->bkeys[i], ar->bfree[i]);
        }
    }
}

static int arena_alloc_relayed(Arena *ar, int prefer_fidx, uint64_t origin_vm, int hop_words,
                               int body_words, int *out_hops, int *rf, size_t *ro, uint64_t *rvm,
                               int *out_bfidx, size_t *out_boff, uint64_t *out_bvm, Stats *st) {
    *out_hops = 0;
    /* Fast local placement into any directly reachable bucket keeping >= LOCAL_RELAY_RESERVE_BYTES */
    if (arena_alloc_words(ar, prefer_fidx, origin_vm, 0, LOCAL_RELAY_RESERVE_BYTES, 0, body_words,
                          out_bfidx, out_boff, out_bvm, NULL, st)) {
        return 1;
    }

    uint64_t above = 0, below = 0;
    arena_dir_free_bytes(ar, origin_vm, &above, &below);
    int dirs[2] = { (above >= below) ? 1 : -1, (above >= below) ? -1 : 1 };

    /* Pass 0: seek abundant bucket (>= 96 KB); Pass 1: seek >= 48 KB; Pass 2: preserve >= 8 KB relay-hop floor */
    const uint64_t pass_reqs[3] = { ABUNDANT_BUCKET_BYTES, LOCAL_RELAY_RESERVE_BYTES, RELAY_HOP_FLOOR_BYTES };
    for (int rpass = 0; rpass < 3; rpass++) {
        uint64_t req_free = pass_reqs[rpass];
        for (int di = 0; di < 2; di++) {
            int dir = dirs[di];
            size_t rcave[MAX_RELAY_HOPS];
            int hops = 0;
            uint64_t cur_vm = origin_vm;
            int placed = 0;
            for (int h = 0; h < MAX_RELAY_HOPS; h++) {
                if (!arena_alloc_words(ar, -1, cur_vm, 0, 0, dir, hop_words,
                                       &rf[h], &ro[h], &rvm[h], &rcave[h], st)) break;
                hops = h + 1;
                cur_vm = rvm[h];
                if (arena_alloc_words(ar, -1, cur_vm, 0, req_free, dir, body_words,
                                      out_bfidx, out_boff, out_bvm, NULL, st) ||
                    arena_alloc_words(ar, -1, cur_vm, 0, req_free, 0, body_words,
                                      out_bfidx, out_boff, out_bvm, NULL, st)) {
                    placed = 1;
                    break;
                }
            }
            if (placed) {
                *out_hops = hops;
                return 1;
            }
            for (int j = hops - 1; j >= 0; j--) {
                arena_unalloc_words(ar, rcave[j], hop_words, st);
            }
        }
    }

    /* Local placement while still protecting the 8 KiB relay-hop floor so adjacent buckets stay traversable */
    if (arena_alloc_words(ar, prefer_fidx, origin_vm, 0, RELAY_HOP_FLOOR_BYTES, 0, body_words,
                          out_bfidx, out_boff, out_bvm, NULL, st)) {
        *out_hops = 0;
        return 1;
    }

    /* Emergency final pass: allow relaying into any bucket even below the 8 KiB floor before local zero-drain */
    for (int di = 0; di < 2; di++) {
        int dir = dirs[di];
        size_t rcave[MAX_RELAY_HOPS];
        int hops = 0;
        uint64_t cur_vm = origin_vm;
        int placed = 0;
        for (int h = 0; h < MAX_RELAY_HOPS; h++) {
            if (!arena_alloc_words(ar, -1, cur_vm, 0, 0, dir, hop_words,
                                   &rf[h], &ro[h], &rvm[h], &rcave[h], st)) break;
            hops = h + 1;
            cur_vm = rvm[h];
            if (arena_alloc_words(ar, -1, cur_vm, 0, 0, dir, body_words,
                                  out_bfidx, out_boff, out_bvm, NULL, st) ||
                arena_alloc_words(ar, -1, cur_vm, 0, 0, 0, body_words,
                                  out_bfidx, out_boff, out_bvm, NULL, st)) {
                placed = 1;
                break;
            }
        }
        if (placed) {
            *out_hops = hops;
            return 1;
        }
        for (int j = hops - 1; j >= 0; j--) {
            arena_unalloc_words(ar, rcave[j], hop_words, st);
        }
    }

    if (arena_alloc_words(ar, prefer_fidx, origin_vm, 0, 0, 0, body_words,
                          out_bfidx, out_boff, out_bvm, NULL, st)) {
        *out_hops = 0;
        return 1;
    }
    arena_dump_nearby(ar, origin_vm, st);
    return 0;
}

static void arena_htab_insert_key(Arena *ar, uint32_t canon, uint32_t bucket_tag, uint64_t vm) {
    if (ar->htab_count * 4u >= (ar->htab_mask + 1u) * 3u) return;
    uint64_t key = ((uint64_t)canon << 32) | (uint64_t)bucket_tag;
    size_t h = (size_t)((key * 11400714819323198485ULL) >> 32) & ar->htab_mask;
    size_t probes = 0;
    while (ar->htab[h].used && ar->htab[h].key != key) {
        if (++probes > ar->htab_mask) return;
        h = (h + 1) & ar->htab_mask;
    }
    if (!ar->htab[h].used) ar->htab_count++;
    ar->htab[h] = (HelperEntry){ .key = key, .vm_addr = vm, .used = 1 };
}

static void arena_htab_insert(Arena *ar, uint32_t canon, uint64_t vm) {
    arena_htab_insert_key(ar, canon, (uint32_t)(vm >> 26), vm);
}

static uint64_t arena_find_near_helper(const Arena *ar, uint64_t site_vm, uint32_t canon) {
    uint64_t region_bucket = site_vm >> 26;
    for (int64_t db = 0; db <= 3; db++) {
        for (int sgn = -1; sgn <= 1; sgn += 2) {
            if (db == 0 && sgn == 1) continue;
            uint64_t b = (uint64_t)((int64_t)region_bucket + sgn * db);
            uint64_t key = ((uint64_t)canon << 32) | (b & 0xFFFFFFFFULL);
            size_t h = (size_t)((key * 11400714819323198485ULL) >> 32) & ar->htab_mask;
            while (ar->htab[h].used) {
                if (ar->htab[h].key == key && can_branch(site_vm, ar->htab[h].vm_addr)) {
                    return ar->htab[h].vm_addr;
                }
                h = (h + 1) & ar->htab_mask;
            }
        }
    }
    return 0;
}

/* Emit or reuse one global ADRP-reachable helper body in the richest bucket (e.g. Island 2).
 * Returns 0 if no abundant ADRP-reachable bucket exists (caller falls back to local emit). */
static uint64_t arena_get_or_emit_far_body(Arena *ar, uint64_t from_vm, uint32_t canon,
                                           const uint32_t *seq, int nwords, Stats *st) {
    uint64_t gkey = ((uint64_t)canon << 32) | 0xFFFFFFFFULL;
    size_t h = (size_t)((gkey * 11400714819323198485ULL) >> 32) & ar->htab_mask;
    while (ar->htab[h].used) {
        if (ar->htab[h].key == gkey && can_adrp(from_vm, ar->htab[h].vm_addr)) {
            return ar->htab[h].vm_addr;
        }
        h = (h + 1) & ar->htab_mask;
    }
    int bfidx = -1;
    size_t boff = 0;
    uint64_t bvm = 0;
    if (!arena_alloc_far_body(ar, from_vm, nwords, &bfidx, &boff, &bvm, st)) return 0;
    DscFile *bf = &ar->files[bfidx];
    for (int i = 0; i < nwords; i++) {
        wr_u32(bf->buf + boff + (size_t)i * 4u, seq[i]);
    }
    mark_dirty(bf, boff, (size_t)nwords * 4u);
    st->shared_helpers_emitted++;
    arena_htab_insert_key(ar, canon, 0xFFFFFFFFu, bvm);
    arena_htab_insert(ar, canon, bvm);
    return bvm;
}

static uint64_t arena_emit_helper_near(Arena *ar, int prefer_fidx, uint64_t near_vm,
                                       uint32_t canon, Stats *st) {
    uint32_t seq[160];
    int nwords = build_any_helper(canon, seq);
    if (nwords <= 0) {
        fprintf(stderr, "[FATAL] Failed to synthesize helper for insn %#010x near %#" PRIx64 "\n", canon, near_vm);
        exit(2);
    }

    /* If helper is large (> 8 words) and local bucket is below abundant threshold, place body in
     * an abundant ADRP-reachable bucket (Island 2, +-4 GiB) and emit only an 8-word local bridge! */
    if (nwords > 8 && arena_bucket_free(ar, near_vm >> 26) < ABUNDANT_BUCKET_BYTES) {
        uint64_t body_vm = arena_get_or_emit_far_body(ar, near_vm, canon, seq, nwords, st);
        if (body_vm != 0) {
            if (can_branch(near_vm, body_vm)) return body_vm;
            int rf[MAX_RELAY_HOPS];
            size_t ro[MAX_RELAY_HOPS];
            uint64_t rvm[MAX_RELAY_HOPS];
            int hops = 0;
            int brf = -1; size_t bro = 0; uint64_t brvm = 0;
            if (arena_alloc_relayed(ar, prefer_fidx, near_vm, 1, 8,
                                    &hops, rf, ro, rvm, &brf, &bro, &brvm, st)) {
                if (!can_adrp(brvm + 8u, body_vm)) {
                    uint64_t b2 = arena_get_or_emit_far_body(ar, brvm + 8u, canon, seq, nwords, st);
                    if (b2 != 0) body_vm = b2;
                }
                if (can_adrp(brvm + 8u, body_vm)) {
                    uint32_t s = pick_scratch_gpr(canon);
                    DscFile *bf = &ar->files[brf];
                    wr_u32(bf->buf + bro +  0u, 0xD10243FFu);
                    wr_u32(bf->buf + bro +  4u, 0xA9007BE0u | s);
                    wr_u32(bf->buf + bro +  8u, encode_adrp(brvm + 8u, body_vm, s));
                    wr_u32(bf->buf + bro + 12u, 0x91000000u | ((uint32_t)(body_vm & 0xFFFu) << 10) | (s << 5) | s);
                    wr_u32(bf->buf + bro + 16u, 0xD63F0000u | (s << 5));
                    wr_u32(bf->buf + bro + 20u, 0xA9407BE0u | s);
                    wr_u32(bf->buf + bro + 24u, 0x910243FFu);
                    wr_u32(bf->buf + bro + 28u, INSN_RET);
                    mark_dirty(bf, bro, 32u);
                    uint64_t entry_vm = brvm;
                    if (hops > 0) {
                        for (int h = 0; h + 1 < hops; h++) {
                            write_u32_tracked(&ar->files[rf[h]], ro[h], encode_b(rvm[h], rvm[h + 1]));
                        }
                        write_u32_tracked(&ar->files[rf[hops - 1]], ro[hops - 1], encode_b(rvm[hops - 1], brvm));
                        entry_vm = rvm[0];
                    }
                    arena_htab_insert(ar, canon, brvm);
                    for (int h = 0; h < hops; h++) arena_htab_insert(ar, canon, rvm[h]);
                    return entry_vm;
                }
            }
        }
    }

    int rf[MAX_RELAY_HOPS];
    size_t ro[MAX_RELAY_HOPS];
    uint64_t rvm[MAX_RELAY_HOPS];
    int hops = 0;
    int hfidx = -1;
    size_t hoff = 0;
    uint64_t hvm = 0;

    if (!arena_alloc_relayed(ar, prefer_fidx, near_vm, 1, nwords,
                             &hops, rf, ro, rvm, &hfidx, &hoff, &hvm, st)) {
        fprintf(stderr, "[FATAL] Exhausted %d-hop directional zero caves for helper (%d words) near %#" PRIx64
                " (used=%" PRIu64 "/%" PRIu64 ")\n",
                MAX_RELAY_HOPS, nwords, near_vm, st->cave_bytes_used, st->cave_bytes_avail);
        exit(2);
    }

    uint64_t entry_vm = hvm;
    if (hops > 0) {
        for (int h = 0; h + 1 < hops; h++) {
            write_u32_tracked(&ar->files[rf[h]], ro[h], encode_b(rvm[h], rvm[h + 1]));
        }
        write_u32_tracked(&ar->files[rf[hops - 1]], ro[hops - 1], encode_b(rvm[hops - 1], hvm));
        entry_vm = rvm[0];
    }

    DscFile *hf = &ar->files[hfidx];
    for (int i = 0; i < nwords; i++) {
        wr_u32(hf->buf + hoff + (size_t)i * 4u, seq[i]);
    }
    mark_dirty(hf, hoff, (size_t)nwords * 4u);
    st->shared_helpers_emitted++;

    /* Register body hvm and all relay hops so nearby sites in intermediate buckets reuse them */
    arena_htab_insert(ar, canon, hvm);
    for (int h = 0; h < hops; h++) {
        arena_htab_insert(ar, canon, rvm[h]);
    }
    return entry_vm;
}

static uint64_t arena_get_or_emit_helper(Arena *ar, int prefer_fidx, uint64_t site_vm,
                                         uint32_t insn_w, Stats *st) {
    uint32_t canon = canonical_helper_insn(insn_w);
    uint64_t found = arena_find_near_helper(ar, site_vm, canon);
    if (found != 0) return found;
    return arena_emit_helper_near(ar, prefer_fidx, site_vm, canon, st);
}

/* ---------- Embedded dyld ("dyld_v1  arm64e" -> "dyld_v1   arm64") Patcher ---------- */

static void normalize_embedded_dyld(DscFile *f, size_t mh_off, size_t map_end, Stats *st) {
    uint32_t ncmds = rd_u32(f->buf + mh_off + 16);
    uint32_t sizeofcmds = rd_u32(f->buf + mh_off + 20);
    if (mh_off + 32 + sizeofcmds > map_end) return;

    uint64_t map_vm = rd_u64(f->buf + rd_u32(f->buf + 0x10));
    uint64_t map_foff = rd_u64(f->buf + rd_u32(f->buf + 0x10) + 16);
    size_t lc = mh_off + 32;
    for (uint32_t ci = 0; ci < ncmds && lc + 8 <= mh_off + 32 + sizeofcmds; ci++) {
        uint32_t cmd = rd_u32(f->buf + lc);
        uint32_t cmdsz = rd_u32(f->buf + lc + 4);
        if (cmdsz < 8 || lc + cmdsz > mh_off + 32 + sizeofcmds) break;
        if (cmd == LC_SEGMENT_64 && cmdsz >= 72) {
            char segname[17] = {0};
            memcpy(segname, f->buf + lc + 8, 16);
            if (strcmp(segname, "__TEXT") == 0) {
                uint64_t svm = rd_u64(f->buf + lc + 24);
                uint64_t ssz = rd_u64(f->buf + lc + 32);
                if (svm >= map_vm && map_foff + (svm - map_vm) + ssz <= map_end) {
                    size_t s_off = (size_t)map_foff + (size_t)(svm - map_vm);
                    size_t s_end = s_off + (size_t)ssz;
                    /* 1. C-string literal "dyld_v1  arm64e\0" -> "dyld_v1   arm64\0" */
                    for (size_t p = s_off; p + 16 <= s_end; p++) {
                        if (memcmp(f->buf + p, "dyld_v1  arm64e\0", 16) == 0) {
                            memcpy(f->buf + p, "dyld_v1   arm64\0", 16);
                            mark_dirty(f, p, 16);
                            st->dyld_magic_sites_patched++;
                        }
                    }
                    /* 2. Inlined 4-insn movz/movk immediate " arm64e\0" (0x006534366d726120) */
                    for (size_t p = s_off; p + 16 <= s_end; p += 4) {
                        uint32_t w0 = rd_u32(f->buf + p);
                        uint32_t w1 = rd_u32(f->buf + p + 4);
                        uint32_t w2 = rd_u32(f->buf + p + 8);
                        uint32_t w3 = rd_u32(f->buf + p + 12);
                        uint32_t rd = w0 & 31u;
                        if (w0 == (0xD28C2400u | rd) && w1 == (0xF2ADAE40u | rd) &&
                            w2 == (0xF2C686C0u | rd) && w3 == (0xF2E00CA0u | rd)) {
                            write_u32_tracked(f, p,      0xD2840400u | rd); /* "  " */
                            write_u32_tracked(f, p + 4,  0xF2AE4C20u | rd); /* "ar" */
                            write_u32_tracked(f, p + 8,  0xF2C6CDA0u | rd); /* "m6" */
                            write_u32_tracked(f, p + 12, 0xF2E00680u | rd); /* "4\0" */
                            st->dyld_magic_sites_patched++;
                        }
                    }
                }
            }
        }
        lc += cmdsz;
    }
}

/* ---------- SlideInfo v3 & v5 Normalization / Verification ---------- */

static int process_slide_info(DscFile *f, int verify_only, Stats *st) {
    if (f->size < 0x140) return 0;
    uint32_t map_off = rd_u32(f->buf + 0x10);
    if (map_off < 0x140) return 0;
    uint32_t mws_off = rd_u32(f->buf + 0x138);
    uint32_t mws_cnt = rd_u32(f->buf + 0x13C);
    if (mws_off == 0 || mws_cnt == 0 || (size_t)mws_off + (size_t)mws_cnt * 56u > f->size) return 0;

    for (uint32_t mi = 0; mi < mws_cnt; mi++) {
        size_t e = (size_t)mws_off + (size_t)mi * 56u;
        uint64_t msz = rd_u64(f->buf + e + 8);
        uint64_t foff = rd_u64(f->buf + e + 16);
        uint64_t sioff = rd_u64(f->buf + e + 24);
        uint64_t sisz = rd_u64(f->buf + e + 32);
        if (sioff == 0 || sisz < 24u) continue;
        if (sioff + sisz > f->size || foff + msz > f->size) {
            fprintf(stderr, "[ERROR] %s: invalid slideInfo range at mapping %u\n", f->path, mi);
            return -1;
        }
        uint32_t ver = rd_u32(f->buf + sioff);
        uint32_t page_sz = rd_u32(f->buf + sioff + 4);
        uint32_t page_cnt = rd_u32(f->buf + sioff + 8);
        uint64_t val_add = rd_u64(f->buf + sioff + 16);
        if ((ver != 3u && ver != 5u) || page_sz == 0 || (size_t)sioff + 24u + (size_t)page_cnt * 2u > f->size) {
            fprintf(stderr, "[ERROR] %s: unsupported/corrupt slideInfo version=%u\n", f->path, ver);
            return -1;
        }

        for (uint32_t pi = 0; pi < page_cnt; pi++) {
            uint16_t pstart = rd_u16(f->buf + sioff + 24u + (size_t)pi * 2u);
            if (pstart == 0xFFFFu) continue;
            size_t pbase = (size_t)foff + (size_t)pi * (size_t)page_sz;
            if (pbase + page_sz > f->size || (size_t)pstart + 8u > page_sz) {
                fprintf(stderr, "[ERROR] %s: slideInfo page_start %#x out of bounds\n", f->path, pstart);
                return -1;
            }
            size_t cur = pbase + (size_t)pstart;
            while (1) {
                uint64_t raw = rd_u64(f->buf + cur);
                uint64_t auth = (raw >> 63) & 1ULL;
                uint64_t delta = (ver == 5u) ? ((raw >> 52) & 0x7FFULL) : ((raw >> 51) & 0x7FFULL);

                if (auth) {
                    if (verify_only) {
                        st->viol_slide_auth++;
                    } else if (ver == 5u) {
                        uint64_t runtime_off = raw & 0x3FFFFFFFFULL;
                        uint64_t plain = runtime_off | (delta << 52);
                        write_u64_tracked(f, cur, plain);
                        st->slide_v5_auth_converted++;
                    } else {
                        uint64_t off32 = raw & 0xFFFFFFFFULL;
                        uint64_t target_vm = (val_add + off32) & 0x7FFFFFFFFFFULL;
                        uint64_t plain = target_vm | (delta << 51);
                        write_u64_tracked(f, cur, plain);
                        st->slide_v3_auth_converted++;
                    }
                } else {
                    st->slide_plain_checked++;
                }

                if (delta == 0) break;
                cur += (size_t)delta * 8u;
                if (cur + 8u > pbase + page_sz) {
                    fprintf(stderr, "[ERROR] %s: slideInfo v%u chain stepped out of page at %#zx\n", f->path, ver, cur);
                    return -1;
                }
            }
        }
    }
    return 0;
}

/* ---------- Data-in-Code Guard (protects literal pools & crypto tables in __TEXT,__text) ---------- */

static inline int is_definitely_non_arm64e_code(uint32_t w) {
    if (w == 0u) return 0; /* padding / udf #0 */
    if (w == 0xFFFFFFFFu || w == 0x7FFFFFFFu || w == 0x3FFFFFFFu) return 1; /* unallocated all-ones / bitmask literals */
    uint32_t op0 = (w >> 25) & 0xFu;
    if (op0 <= 3u) return 1; /* Reserved / UDF / Unallocated / SVE (absent on Apple arm64e) */
    if ((w & 0xFE000000u) == 0x54000000u && (w & 0x01000010u) != 0u) return 1; /* invalid B.cond */
    return 0;
}

static inline int is_code_boundary_insn(uint32_t w) {
    /* Never cross function prologues/epilogues/tail-calls when scanning for surrounding data-in-code */
    if (w == 0xD65F03C0u || w == 0xD65F0BFFu || w == 0xD65F0FFFu) return 1; /* ret/retaa/retab */
    if ((w & 0xFC000000u) == 0x14000000u) return 1; /* unconditional B (tail call / Swift thunk end) */
    if ((w & 0xFFFFFC1Fu) == 0xD61F0000u || (w & 0xFEDFF800u) == 0xD61F0800u) return 1; /* br/braa/brab */
    if (w == 0xD503237Fu || w == 0xD503233Fu) return 1; /* pacibsp/paciasp */
    if ((w & 0xFFFFFF3Fu) == 0xD503241Fu) return 1; /* bti */
    if ((w & 0xFF407FFFu) == 0xA9007BFDu) return 1; /* stp/ldp x29, x30, [sp, ...] */
    return 0;
}

static inline int is_unambiguous_pac_ctrl(uint32_t w) {
    if (w == 0xD65F0BFFu || w == 0xD65F0FFFu || w == 0xD69F0BFFu || w == 0xD69F0FFFu) return 1;
    if ((w & 0xFEDFF800u) == 0xD61F0800u) return 1; /* braa/brab/blraa/blrab */
    if ((w & 0xFFFF0000u) == 0xDAC10000u && ((w >> 10) & 0x3Fu) <= 0x11u) return 1; /* pacia..xpacd (1-word NOP, e.g. Swift 6 thunks) */
    return 0;
}

static int is_in_data_in_code_window(const uint8_t *buf, size_t off, size_t span_lo, size_t span_hi) {
    /* Never skip unambiguous 1-word PAC return/indirect-branch/sign/auth instructions, and stop
     * scanning at function boundaries so adjacent switch jump tables never bleed into code. */
    if (is_unambiguous_pac_ctrl(rd_u32(buf + off))) return 0;
    /* Protect 64-bit embedded literal/bitmask tables (e.g. libcompression LZFSE 0x1fffffff tables)
     * whose upper 32-bit half-words are alternating 0x00000000 or 0xFFFFFFFF. */
    if (off >= span_lo + 4u && off + 8u <= span_hi) {
        uint32_t pl = rd_u32(buf + off - 4u);
        uint32_t pr = rd_u32(buf + off + 4u);
        if ((pl == 0u && pr == 0u) || (pl == 0xFFFFFFFFu && pr == 0xFFFFFFFFu)) return 1;
    }
    size_t lo = (off >= span_lo + 32u) ? (off - 32u) : span_lo;
    size_t hi = (off + 36u <= span_hi) ? (off + 36u) : span_hi;
    int inv_l = 0, inv_r = 0;
    for (size_t p = off; p > lo; ) {
        p -= 4u;
        uint32_t cw = rd_u32(buf + p);
        if (is_code_boundary_insn(cw)) break;
        if (is_definitely_non_arm64e_code(cw)) inv_l++;
    }
    for (size_t p = off + 4u; p + 4u <= hi; p += 4u) {
        uint32_t cw = rd_u32(buf + p);
        if (is_code_boundary_insn(cw)) break;
        if (is_definitely_non_arm64e_code(cw)) inv_r++;
    }
    return (inv_l >= 1 && inv_r >= 1 && (inv_l + inv_r) >= 3);
}

/* ---------- Code Span Instruction Lowering ---------- */

static void count_stat_for_insn(uint32_t w, Stats *st) {
    if ((w & 0x3F200C00u) == 0x38200000u && ((w >> 12) & 0xFu) <= 8u) st->lse++;
    else if ((w & 0x3FA07C00u) == 0x08A07C00u) st->cas++;
    else if ((w & 0xBFA17C01u) == 0x08207C00u) st->casp++;
    else if ((w & 0xFFFFFC00u) == 0x1E7E0000u) st->jscvt++;
    else if ((w & 0xFF200400u) == 0xF8200400u) st->pac++;
    else st->fp16++;
}

static inline void bt_set(uint8_t *bm, size_t fsize, int64_t off) {
    if (off >= 0 && (size_t)off < fsize) {
        size_t idx = (size_t)off >> 2;
        bm[idx >> 3] |= (uint8_t)(1u << (idx & 7u));
    }
}

static inline int bt_get(const uint8_t *bm, size_t off) {
    if (!bm) return 1;
    size_t idx = off >> 2;
    return (bm[idx >> 3] >> (idx & 7u)) & 1;
}

static uint8_t *build_branch_target_bitmap(const uint8_t *buf, size_t fsize) {
    uint8_t *bm = calloc((fsize >> 5) + 2u, 1);
    if (!bm) return NULL;
    uint32_t map_off = rd_u32(buf + 0x10);
    uint32_t map_cnt = rd_u32(buf + 0x14);
    for (uint32_t mi = 0; mi < map_cnt && (size_t)map_off + (size_t)(mi + 1u) * 32u <= fsize; mi++) {
        size_t me = (size_t)map_off + (size_t)mi * 32u;
        uint64_t msz = rd_u64(buf + me + 8);
        uint64_t foff = rd_u64(buf + me + 16);
        uint32_t initp = rd_u32(buf + me + 28);
        if ((initp & 4u) == 0u || msz < 4u || foff + msz > fsize) continue;
        size_t end = (size_t)(foff + msz) - 3u;
        for (size_t pc = (size_t)foff; pc < end; pc += 4u) {
            uint32_t w = rd_u32(buf + pc);
            if ((w & 0x7C000000u) == 0x14000000u) {
                int32_t imm = (int32_t)(w & 0x03FFFFFFu);
                if (imm & (1 << 25)) imm -= (1 << 26);
                bt_set(bm, fsize, (int64_t)pc + (int64_t)imm * 4LL);
            } else if ((w & 0xFF000010u) == 0x54000000u || (w & 0x7E000000u) == 0x34000000u) {
                int32_t imm = (int32_t)((w >> 5) & 0x7FFFFu);
                if (imm & (1 << 18)) imm -= (1 << 19);
                bt_set(bm, fsize, (int64_t)pc + (int64_t)imm * 4LL);
            } else if ((w & 0x7E000000u) == 0x36000000u) {
                int32_t imm = (int32_t)((w >> 5) & 0x3FFFu);
                if (imm & (1 << 13)) imm -= (1 << 14);
                bt_set(bm, fsize, (int64_t)pc + (int64_t)imm * 4LL);
            } else if ((w & 0x9F000000u) == 0x10000000u) {
                int32_t imm = (int32_t)((((w >> 5) & 0x7FFFFu) << 2) | ((w >> 29) & 3u));
                if (imm & (1 << 20)) imm -= (1 << 21);
                bt_set(bm, fsize, ((int64_t)pc + (int64_t)imm) & ~3LL);
            }
        }
    }
    return bm;
}

static void rewrite_code_span(Arena *ar, const CodeSpan *sp, const uint8_t *orig_file_buf,
                              const uint8_t *bt_map, size_t map_lo, size_t map_hi, Stats *st) {
    DscFile *f = &ar->files[sp->file_idx];
    if (sp->size < 4u) return;
    size_t end = sp->file_off + sp->size - 3u;

    for (size_t off = sp->file_off; off < end; off += 4u) {
        uint32_t w = rd_u32(orig_file_buf + off);

        /* Fast skip for common ARMv8.0 opcodes */
        if (!is_t8010_unsupported(w)) continue;

        /* Protect embedded data tables / literal pools (e.g. SHA-256 K256) in __TEXT,__text */
        if (is_in_data_in_code_window(orig_file_buf, off, sp->file_off, sp->file_off + sp->size)) {
            continue;
        }

        /* 1. In-place 1-word lowerings */
        if (w == 0xD65F0BFFu || w == 0xD65F0FFFu) {
            write_u32_tracked(f, off, INSN_RET);
            st->pac++;
            continue;
        }
        if (w == 0xD69F0BFFu || w == 0xD69F0FFFu) {
            write_u32_tracked(f, off, INSN_ERET);
            st->pac++;
            continue;
        }
        if ((w & 0xFEDFF800u) == 0xD61F0800u) {
            write_u32_tracked(f, off, 0xD61F0000u | (w & 0x00200000u) | (w & 0x3E0u));
            st->pac++;
            continue;
        }
        if ((w & 0xFFFF0000u) == 0xDAC10000u && ((w >> 10) & 0x3Fu) <= 0x11u) {
            write_u32_tracked(f, off, INSN_NOP);
            st->pac++;
            continue;
        }
        if ((w & 0xFFE0FC00u) == 0x9AC03000u) {
            /* PACGA Xd, Xn, Xm -> MOVZ Xd, #0x5a5a, LSL #32 */
            write_u32_tracked(f, off, 0xD2CB4B40u | (w & 31u));
            st->pac++;
            continue;
        }
        if ((w & 0xFF200400u) == 0xF8200400u) {
            /* LDRAA / LDRAB */
            uint32_t s = (w >> 22) & 1u;
            uint32_t imm9 = (w >> 12) & 0x1FFu;
            uint32_t wb = (w >> 11) & 1u;
            uint32_t rn = (w >> 5) & 31u;
            uint32_t rt = w & 31u;
            int32_t simm10 = (int32_t)((s << 9) | imm9);
            if (s) simm10 -= 1024;
            int32_t byte_off = simm10 * 8;
            if (!wb && byte_off >= 0) {
                write_u32_tracked(f, off, 0xF9400000u | (imm9 << 10) | (rn << 5) | rt);
                st->pac++;
                continue;
            }
            if (!wb && byte_off >= -256 && byte_off <= 255) {
                write_u32_tracked(f, off, 0xF8400000u | (((uint32_t)byte_off & 0x1FFu) << 12) | (rn << 5) | rt);
                st->pac++;
                continue;
            }
            if (wb && byte_off >= -256 && byte_off <= 255) {
                write_u32_tracked(f, off, 0xF8400C00u | (((uint32_t)byte_off & 0x1FFu) << 12) | (rn << 5) | rt);
                st->pac++;
                continue;
            }
            /* Else fall through to helper stub */
        }
        if ((w & 0x3FFFFC00u) == 0x38BFC000u) {
            /* LDAPR / LDAPRB / LDAPRH -> LDAR / LDARB / LDARH */
            write_u32_tracked(f, off, 0x08DFFC00u | (w & 0xC00003FFu));
            st->lrcpc++;
            continue;
        }
        if ((w & 0xFFE00C00u) == 0x1EE00C00u) {
            /* FCSEL Hd, Hn, Hm, cond -> FCSEL Sd, Sn, Sm, cond */
            write_u32_tracked(f, off, w ^ 0x00C00000u);
            st->fp16++;
            continue;
        }
        if ((w & 0x7FFFFC00u) == 0x1EE60000u) {
            /* FMOV Wd/Xd, Hn -> UMOV Wd, Vn.h[0] */
            write_u32_tracked(f, off, 0x0E023C00u | (w & 0x3FFu));
            st->fp16++;
            continue;
        }
        if ((w & 0x7FFFFC00u) == 0x1EE70000u && ((w >> 5) & 31u) == 31u) {
            /* FMOV Hd, Wzr/Xzr -> FMOV Sd, Wzr */
            write_u32_tracked(f, off, 0x1E2703E0u | (w & 31u));
            st->fp16++;
            continue;
        }
        if ((w & 0xFFE01FE0u) == 0x1EE01000u) {
            uint16_t bits = fp16_imm8_bits((w >> 13) & 0xFFu);
            if ((bits & 0xFFu) == 0u) {
                uint32_t hi = (bits >> 8) & 0xFFu;
                uint32_t rd = w & 31u;
                uint32_t movi = 0x0F00A400u | (((hi >> 7) & 1u) << 18) |
                                (((hi >> 6) & 1u) << 17) | (((hi >> 5) & 1u) << 16) |
                                ((hi & 0x1Fu) << 5) | rd;
                write_u32_tracked(f, off, movi);
                st->fp16++;
                continue;
            }
        }

        /* 2. Out-of-line helper: X30 or SP-base sites get a dedicated B-entered/B-returned body
         *    so neither X30 nor original SP is altered; all other sites share helpers. */
        uint64_t site_vm = sp->vm_addr + (off - sp->file_off);
        int uses30 = insn_uses_gpr30(w);
        int uses_sp = insn_uses_sp_base(w);
        if (uses30 || uses_sp) {
            uint32_t seq[160];
            int nwords = build_any_helper(w, seq);
            if (nwords <= 0 || seq[nwords - 1] != INSN_RET) {
                fprintf(stderr, "[FATAL] Failed to build dedicated helper for %#010x @ %#" PRIx64 "\n", w, site_vm);
                exit(2);
            }
            count_stat_for_insn(w, st);
            int rf[MAX_RELAY_HOPS];
            size_t ro[MAX_RELAY_HOPS];
            uint64_t rvm[MAX_RELAY_HOPS];
            int hops = 0;
            int dfidx = -1; size_t doff = 0; uint64_t dvm = 0;
            pthread_mutex_lock(&ar->mu);
            int alloc_ok = arena_alloc_relayed(ar, sp->file_idx, site_vm, 2, nwords,
                                               &hops, rf, ro, rvm, &dfidx, &doff, &dvm, st);
            pthread_mutex_unlock(&ar->mu);
            if (!alloc_ok) {
                fprintf(stderr, "[FATAL] Dedicated helper cave exhausted for %#010x @ %#" PRIx64 "\n", w, site_vm);
                exit(2);
            }
            uint64_t entry_vm = dvm, ret_vm = site_vm + 4u;
            if (hops > 0) {
                for (int h = 0; h < hops; h++) {
                    uint64_t fwd = (h + 1 < hops) ? rvm[h + 1] : dvm;
                    uint64_t bwd = (h == 0) ? (site_vm + 4u) : (rvm[h - 1] + 4u);
                    wr_u32(ar->files[rf[h]].buf + ro[h] + 0u, encode_b(rvm[h], fwd));
                    wr_u32(ar->files[rf[h]].buf + ro[h] + 4u, encode_b(rvm[h] + 4u, bwd));
                    mark_dirty(&ar->files[rf[h]], ro[h], 8u);
                }
                entry_vm = rvm[0];
                ret_vm = rvm[hops - 1] + 4u;
            }
            DscFile *df = &ar->files[dfidx];
            for (int wi = 0; wi < nwords - 1; wi++) {
                wr_u32(df->buf + doff + (size_t)wi * 4u, seq[wi]);
            }
            wr_u32(df->buf + doff + (size_t)(nwords - 1) * 4u, encode_b(dvm + (uint64_t)(nwords - 1) * 4u, ret_vm));
            mark_dirty(df, doff, (size_t)nwords * 4u);
            write_u32_tracked(f, off, encode_b(site_vm, entry_vm));
            st->per_site_trampolines++;
            continue;
        }

        count_stat_for_insn(w, st);

        int is_tail_ret = 0, is_dead = 0;
        if (off + 4u < sp->file_off + sp->size) {
            uint32_t nxt = rd_u32(orig_file_buf + off + 4u);
            if (nxt == 0xD65F03C0u || nxt == 0xD65F0BFFu || nxt == 0xD65F0FFFu) {
                is_tail_ret = 1;
            } else if (is_x30_dead_cfg(orig_file_buf, off + 4u, map_lo, map_hi)) {
                is_dead = 1;
            }
        }

        if (is_tail_ret || is_dead) {
            pthread_mutex_lock(&ar->mu);
            uint64_t helper_vm = arena_get_or_emit_helper(ar, sp->file_idx, site_vm, w, st);
            pthread_mutex_unlock(&ar->mu);
            write_u32_tracked(f, off, is_tail_ret ? encode_b(site_vm, helper_vm) : encode_bl(site_vm, helper_vm));
            st->direct_helper_calls++;
            continue;
        }

        /* Serialize arena cave/helper allocation for complex NEON batching & per-site trampolines */
        pthread_mutex_lock(&ar->mu);

        /* Consecutive pure-NEON (AdvSIMD v8.x) run batching for live-x30 leaf functions:
         * Merges K >= 2 non-branch-targeted pure-NEON instructions into ONE Island-2 batch thunk
         * (`str x30, [sp, #-16]!; bl h0..h{K-1}; ldr x30, [sp], #16; ret`).
         * - For K >= 7: emits the 7/8-word ADRP+ADD+BLR sequence DIRECTLY IN PLACE (0 Island-1 cave bytes!).
         * - For 2 <= K <= 6: emits ONE 8-word far trampoline for all K instructions (2x-6x cave savings). */
        if (ygr_is_neon_v8x_unsupported(w) && arena_bucket_free(ar, site_vm >> 26) < ABUNDANT_BUCKET_BYTES) {
            uint32_t run_w[32];
            run_w[0] = w;
            int run_k = 1;
            while (run_k < 32 && off + (size_t)run_k * 4u < end) {
                size_t noff = off + (size_t)run_k * 4u;
                if (bt_get(bt_map, noff)) break;
                uint32_t nw = rd_u32(orig_file_buf + noff);
                if (!ygr_is_neon_v8x_unsupported(nw)) break;
                if (is_in_data_in_code_window(orig_file_buf, noff, sp->file_off, sp->file_off + sp->size)) break;
                run_w[run_k++] = nw;
            }
            if (run_k >= 2) {
                int bfidx = -1; size_t boff = 0; uint64_t bvm = 0;
                int bwords = run_k + 3;
                if (arena_alloc_far_body(ar, site_vm, bwords, &bfidx, &boff, &bvm, st)) {
                    DscFile *bf = &ar->files[bfidx];
                    wr_u32(bf->buf + boff + 0u, 0xF81F0FFEu); /* str x30, [sp, #-16]! */
                    for (int j = 0; j < run_k; j++) {
                        uint64_t call_pc = bvm + (uint64_t)(j + 1) * 4u;
                        uint64_t hj = arena_get_or_emit_helper(ar, bfidx, call_pc, run_w[j], st);
                        wr_u32(bf->buf + boff + (size_t)(j + 1) * 4u, encode_bl(call_pc, hj));
                        if (j > 0) count_stat_for_insn(run_w[j], st);
                    }
                    wr_u32(bf->buf + boff + (size_t)(run_k + 1) * 4u, 0xF84107FEu); /* ldr x30, [sp], #16 */
                    wr_u32(bf->buf + boff + (size_t)(run_k + 2) * 4u, INSN_RET);
                    mark_dirty(bf, boff, (size_t)bwords * 4u);

                    if (run_k >= 7 && can_adrp(site_vm + 8u, bvm)) {
                        /* ZERO Island-1 cave bytes: emit 7-word ADRP+ADD+BLR inline! */
                        write_u32_tracked(f, off +  0u, 0xD10243FFu); /* sub sp, sp, #0x90 */
                        write_u32_tracked(f, off +  4u, 0xA9007BF0u); /* stp x16, x30, [sp] */
                        write_u32_tracked(f, off +  8u, encode_adrp(site_vm + 8u, bvm, 16u));
                        write_u32_tracked(f, off + 12u, 0x91000210u | ((uint32_t)(bvm & 0xFFFu) << 10));
                        write_u32_tracked(f, off + 16u, 0xD63F0200u); /* blr x16 */
                        write_u32_tracked(f, off + 20u, 0xA9407BF0u); /* ldp x16, x30, [sp] */
                        write_u32_tracked(f, off + 24u, 0x910243FFu); /* add sp, sp, #0x90 */
                        if (run_k > 7) {
                            write_u32_tracked(f, off + 28u, encode_b(site_vm + 28u, site_vm + (uint64_t)run_k * 4u));
                            for (int j = 8; j < run_k; j++) {
                                write_u32_tracked(f, off + (size_t)j * 4u, INSN_NOP);
                            }
                            if (run_k >= 10) {
                                arena_add_reclaimed_cave(ar, sp->file_idx, off + 32u, off + (size_t)run_k * 4u,
                                                         site_vm + 32u, st);
                            }
                        }
                        st->direct_helper_calls += (uint64_t)run_k;
                        pthread_mutex_unlock(&ar->mu);
                        off += (size_t)(run_k - 1) * 4u;
                        continue;
                    } else {
                        /* Reclaim unreachable tail [off+4 .. off+run_k*4) as local cave before allocating */
                        for (int j = 1; j < run_k; j++) {
                            write_u32_tracked(f, off + (size_t)j * 4u, INSN_NOP);
                        }
                        if (run_k >= 3) {
                            arena_add_reclaimed_cave(ar, sp->file_idx, off + 4u, off + (size_t)run_k * 4u,
                                                     site_vm + 4u, st);
                        }
                        int rf[MAX_RELAY_HOPS];
                        size_t ro[MAX_RELAY_HOPS];
                        uint64_t rvm[MAX_RELAY_HOPS];
                        int hops = 0;
                        int tfidx = -1; size_t toff = 0; uint64_t tvm = 0;
                        if (!arena_alloc_relayed(ar, sp->file_idx, site_vm, 2, 8,
                                                 &hops, rf, ro, rvm, &tfidx, &toff, &tvm, st)) {
                            pthread_mutex_unlock(&ar->mu);
                            fprintf(stderr, "[FATAL] Batch trampoline cave failed @ %#" PRIx64
                                    " (used=%" PRIu64 "/%" PRIu64 ")\n",
                                    site_vm, st->cave_bytes_used, st->cave_bytes_avail);
                            exit(2);
                        }
                        uint64_t entry_branch_vm = tvm;
                        uint64_t ret_branch_vm = site_vm + (uint64_t)run_k * 4u;
                        if (hops > 0) {
                            for (int h = 0; h < hops; h++) {
                                uint64_t fwd = (h + 1 < hops) ? rvm[h + 1] : tvm;
                                uint64_t bwd = (h == 0) ? (site_vm + (uint64_t)run_k * 4u) : (rvm[h - 1] + 4u);
                                wr_u32(ar->files[rf[h]].buf + ro[h] + 0u, encode_b(rvm[h], fwd));
                                wr_u32(ar->files[rf[h]].buf + ro[h] + 4u, encode_b(rvm[h] + 4u, bwd));
                                mark_dirty(&ar->files[rf[h]], ro[h], 8u);
                            }
                            entry_branch_vm = rvm[0];
                            ret_branch_vm = rvm[hops - 1] + 4u;
                        }
                        DscFile *tf = &ar->files[tfidx];
                        wr_u32(tf->buf + toff +  0u, 0xD10243FFu);
                        wr_u32(tf->buf + toff +  4u, 0xA9007BF0u);
                        wr_u32(tf->buf + toff +  8u, encode_adrp(tvm + 8u, bvm, 16u));
                        wr_u32(tf->buf + toff + 12u, 0x91000210u | ((uint32_t)(bvm & 0xFFFu) << 10));
                        wr_u32(tf->buf + toff + 16u, 0xD63F0200u);
                        wr_u32(tf->buf + toff + 20u, 0xA9407BF0u);
                        wr_u32(tf->buf + toff + 24u, 0x910243FFu);
                        wr_u32(tf->buf + toff + 28u, encode_b(tvm + 28u, ret_branch_vm));
                        mark_dirty(tf, toff, 32u);
                        write_u32_tracked(f, off, encode_b(site_vm, entry_branch_vm));
                        st->per_site_trampolines++;
                        pthread_mutex_unlock(&ar->mu);
                        off += (size_t)(run_k - 1) * 4u;
                        continue;
                    }
                }
            }
        }

        /* Signal-safe & red-zone-safe per-site trampoline preserving x30.
         * In cave-tight buckets (e.g. Island 1), when no local helper exists yet for a large
         * (>8 word) helper, place the helper body globally in Island 2 and emit a direct 8-word
         * ADRP+ADD+BLR trampoline (zero helper/bridge bytes consumed in Island 1!). */
        uint32_t canon_w = canonical_helper_insn(w);
        uint64_t near_h = arena_find_near_helper(ar, site_vm, canon_w);
        uint64_t far_body_vm = 0;
        if (near_h == 0 && arena_bucket_free(ar, site_vm >> 26) < ABUNDANT_BUCKET_BYTES) {
            uint32_t tmp_seq[160];
            int nw = build_any_helper(canon_w, tmp_seq);
            if (nw > 8) {
                far_body_vm = arena_get_or_emit_far_body(ar, site_vm, canon_w, tmp_seq, nw, st);
            }
        }
        int use_far_tramp = (far_body_vm != 0 && !can_branch(site_vm, far_body_vm));
        int tramp_words = use_far_tramp ? 8 : 6;

        int rf[MAX_RELAY_HOPS];
        size_t ro[MAX_RELAY_HOPS];
        uint64_t rvm[MAX_RELAY_HOPS];
        int hops = 0;
        int tfidx = -1;
        size_t toff = 0;
        uint64_t tvm = 0;

        if (!arena_alloc_relayed(ar, sp->file_idx, site_vm, 2, tramp_words,
                                 &hops, rf, ro, rvm, &tfidx, &toff, &tvm, st)) {
            pthread_mutex_unlock(&ar->mu);
            fprintf(stderr, "[FATAL] Cave allocation failed for site %#" PRIx64
                    " (used=%" PRIu64 "/%" PRIu64 ")\n",
                    site_vm, st->cave_bytes_used, st->cave_bytes_avail);
            exit(2);
        }
        uint64_t entry_branch_vm = tvm;
        uint64_t ret_branch_vm = site_vm + 4u;
        if (hops > 0) {
            for (int h = 0; h < hops; h++) {
                uint64_t fwd = (h + 1 < hops) ? rvm[h + 1] : tvm;
                uint64_t bwd = (h == 0) ? (site_vm + 4u) : (rvm[h - 1] + 4u);
                wr_u32(ar->files[rf[h]].buf + ro[h] + 0u, encode_b(rvm[h], fwd));
                wr_u32(ar->files[rf[h]].buf + ro[h] + 4u, encode_b(rvm[h] + 4u, bwd));
                mark_dirty(&ar->files[rf[h]], ro[h], 8u);
            }
            entry_branch_vm = rvm[0];
            ret_branch_vm = rvm[hops - 1] + 4u;
        }
        DscFile *tf = &ar->files[tfidx];
        if (use_far_tramp && can_adrp(tvm + 8u, far_body_vm)) {
            uint32_t s = pick_scratch_gpr(canon_w);
            wr_u32(tf->buf + toff +  0u, 0xD10243FFu); /* sub sp, sp, #0x90 */
            wr_u32(tf->buf + toff +  4u, 0xA9007BE0u | s); /* stp xS, x30, [sp] */
            wr_u32(tf->buf + toff +  8u, encode_adrp(tvm + 8u, far_body_vm, s));
            wr_u32(tf->buf + toff + 12u, 0x91000000u | ((uint32_t)(far_body_vm & 0xFFFu) << 10) | (s << 5) | s);
            wr_u32(tf->buf + toff + 16u, 0xD63F0000u | (s << 5)); /* blr xS */
            wr_u32(tf->buf + toff + 20u, 0xA9407BE0u | s); /* ldp xS, x30, [sp] */
            wr_u32(tf->buf + toff + 24u, 0x910243FFu); /* add sp, sp, #0x90 */
            wr_u32(tf->buf + toff + 28u, encode_b(tvm + 28u, ret_branch_vm));
            mark_dirty(tf, toff, 32u);
        } else {
            uint64_t helper_vm = arena_get_or_emit_helper(ar, tfidx, tvm + 8u, w, st);
            wr_u32(tf->buf + toff +  0u, 0xD10243FFu); /* sub sp, sp, #0x90 (protects 128B red zone) */
            wr_u32(tf->buf + toff +  4u, 0xF90003FEu); /* str x30, [sp] */
            wr_u32(tf->buf + toff +  8u, encode_bl(tvm + 8u, helper_vm));
            wr_u32(tf->buf + toff + 12u, 0xF94003FEu); /* ldr x30, [sp] */
            wr_u32(tf->buf + toff + 16u, 0x910243FFu); /* add sp, sp, #0x90 */
            wr_u32(tf->buf + toff + 20u, encode_b(tvm + 20u, ret_branch_vm));
            mark_dirty(tf, toff, 24u);
        }
        write_u32_tracked(f, off, encode_b(site_vm, entry_branch_vm));
        st->per_site_trampolines++;
        pthread_mutex_unlock(&ar->mu);
    }
}

/* ---------- CodeSignature SHA-256 Page Rehash ---------- */

static int rehash_dsc_codesig(DscFile *f, uint64_t *pages_out) {
    if (!f->modified) return 0;
    if (f->size < 0x40u) return 0;
    uint64_t cs_off = rd_u64(f->buf + 0x28);
    uint64_t cs_sz = rd_u64(f->buf + 0x30);
    if (cs_off == 0 || cs_sz < 12u || cs_off + cs_sz > f->size) return 0;

    const uint8_t *sb = f->buf + cs_off;
    uint32_t sb_magic = rd_be32(sb);
    uint32_t sb_len = rd_be32(sb + 4);
    uint32_t sb_cnt = rd_be32(sb + 8);
    if (sb_magic != 0xFADE0CC0u || sb_len > cs_sz || 12u + (uint64_t)sb_cnt * 8u > sb_len) {
        fprintf(stderr, "[ERROR] %s: malformed DSC SuperBlob\n", f->path);
        return -1;
    }

    uint64_t local_rehashed = 0;
    for (uint32_t i = 0; i < sb_cnt; i++) {
        uint32_t stype = rd_be32(sb + 12u + i * 8u);
        uint32_t soff = rd_be32(sb + 12u + i * 8u + 4u);
        if (stype != 0u) continue;
        if (soff + 44u > sb_len) return -1;
        uint8_t *cd = f->buf + cs_off + soff;
        uint32_t cd_magic = rd_be32(cd);
        uint32_t cd_len = rd_be32(cd + 4);
        if (cd_magic != 0xFADE0C02u || soff + cd_len > sb_len) return -1;

        uint32_t ver = rd_be32(cd + 8);
        uint32_t flags = rd_be32(cd + 12);
        uint32_t hash_off = rd_be32(cd + 16);
        uint32_t n_code = rd_be32(cd + 28);
        uint64_t code_limit = rd_be32(cd + 32);
        uint8_t hash_sz = cd[36];
        uint8_t hash_type = cd[37];
        uint8_t pg_log2 = cd[39];
        if (ver >= 0x20300u && cd_len >= 64u) {
            uint64_t cl64 = rd_be64(cd + 56);
            if (cl64 != 0) code_limit = cl64;
        }
        if (hash_type != 2u || hash_sz != 32u || pg_log2 == 0) {
            fprintf(stderr, "[ERROR] %s: unsupported DSC CodeDirectory hashType=%u\n", f->path, hash_type);
            return -1;
        }
        uint32_t pg_sz = 1u << pg_log2;
        if ((uint64_t)hash_off + (uint64_t)n_code * 32u > cd_len) return -1;

        /* Ensure CS_ADHOC (0x2) is set */
        if ((flags & 0x2u) == 0u) {
            uint32_t nf = flags | 0x2u;
            cd[12] = (uint8_t)(nf >> 24);
            cd[13] = (uint8_t)(nf >> 16);
            cd[14] = (uint8_t)(nf >> 8);
            cd[15] = (uint8_t)(nf);
        }

        for (uint32_t p = 0; p < n_code; p++) {
            /* Map CS page index to dirty_pages tracking */
            size_t p_start = (size_t)p * (size_t)pg_sz;
            if (p_start >= code_limit || p_start >= f->size) break;
            size_t p_end = p_start + (size_t)pg_sz;
            if (p_end > code_limit) p_end = (size_t)code_limit;
            if (p_end > f->size) p_end = f->size;

            size_t d0 = p_start / f->cs_page_size;
            size_t d1 = (p_end - 1) / f->cs_page_size;
            int dirty = 0;
            for (size_t d = d0; d <= d1 && d < f->num_pages; d++) {
                if (f->dirty_pages[d]) { dirty = 1; break; }
            }
            if (!dirty) continue;
            sha256_calc(f->buf + p_start, p_end - p_start, cd + hash_off + (size_t)p * 32u);
            local_rehashed++;
        }
        break;
    }
    if (pages_out) *pages_out = local_rehashed;
    return 0;
}

typedef struct {
    DscFile *files;
    const CodeSpan *spans;
    size_t nspans;
    size_t next_idx;
    int print_errors;
    uint64_t viol_opcodes;
    pthread_mutex_t mu;
} VerifyPoolCtx;

static void *verify_spans_worker(void *arg) {
    VerifyPoolCtx *ctx = (VerifyPoolCtx *)arg;
    for (;;) {
        pthread_mutex_lock(&ctx->mu);
        size_t s0 = ctx->next_idx;
        if (s0 >= ctx->nspans) {
            pthread_mutex_unlock(&ctx->mu);
            break;
        }
        size_t s1 = s0 + 16u;
        if (s1 > ctx->nspans) s1 = ctx->nspans;
        ctx->next_idx = s1;
        pthread_mutex_unlock(&ctx->mu);

        uint64_t loc_viol = 0;
        for (size_t i = s0; i < s1; i++) {
            DscFile *f = &ctx->files[ctx->spans[i].file_idx];
            if (ctx->spans[i].size < 4u) continue;
            size_t end = ctx->spans[i].file_off + ctx->spans[i].size - 3u;
            for (size_t off = ctx->spans[i].file_off; off < end; off += 4u) {
                uint32_t w = rd_u32(f->buf + off);
                if (is_t8010_unsupported(w) &&
                    !is_in_data_in_code_window(f->buf, off, ctx->spans[i].file_off, ctx->spans[i].file_off + ctx->spans[i].size)) {
                    loc_viol++;
                    if (ctx->print_errors) {
                        pthread_mutex_lock(&ctx->mu);
                        if (ctx->viol_opcodes + loc_viol <= 5u) {
                            fprintf(stderr, "[ERROR] Remaining unsupported opcode %#010x in %s @ %#zx\n",
                                    w, f->path, off);
                        }
                        pthread_mutex_unlock(&ctx->mu);
                    }
                }
            }
        }
        if (loc_viol) {
            pthread_mutex_lock(&ctx->mu);
            ctx->viol_opcodes += loc_viol;
            pthread_mutex_unlock(&ctx->mu);
        }
    }
    return NULL;
}

static uint64_t parallel_verify_spans(DscFile *files, const CodeSpan *spans, size_t nspans, int print_errors, int nthreads) {
    if (nspans == 0) return 0;
    VerifyPoolCtx ctx;
    memset(&ctx, 0, sizeof(ctx));
    ctx.files = files;
    ctx.spans = spans;
    ctx.nspans = nspans;
    ctx.print_errors = print_errors;
    pthread_mutex_init(&ctx.mu, NULL);
    if (nthreads <= 1 || nspans <= 16u) {
        verify_spans_worker(&ctx);
    } else {
        pthread_t *tids = calloc((size_t)nthreads, sizeof(pthread_t));
        for (int t = 0; t < nthreads; t++) pthread_create(&tids[t], NULL, verify_spans_worker, &ctx);
        for (int t = 0; t < nthreads; t++) pthread_join(tids[t], NULL);
        free(tids);
    }
    pthread_mutex_destroy(&ctx.mu);
    return ctx.viol_opcodes;
}

typedef struct {
    DscFile *files;
    int nfiles;
    int next_fi;
    int failed;
    uint64_t total_pages;
    pthread_mutex_t mu;
} RehashPoolCtx;

static void *rehash_files_worker(void *arg) {
    RehashPoolCtx *ctx = (RehashPoolCtx *)arg;
    for (;;) {
        pthread_mutex_lock(&ctx->mu);
        if (ctx->failed || ctx->next_fi >= ctx->nfiles) {
            pthread_mutex_unlock(&ctx->mu);
            break;
        }
        int fi = ctx->next_fi++;
        pthread_mutex_unlock(&ctx->mu);

        uint64_t pages = 0;
        if (rehash_dsc_codesig(&ctx->files[fi], &pages) != 0) {
            pthread_mutex_lock(&ctx->mu);
            ctx->failed = 1;
            pthread_mutex_unlock(&ctx->mu);
            break;
        }
        if (pages) {
            pthread_mutex_lock(&ctx->mu);
            ctx->total_pages += pages;
            pthread_mutex_unlock(&ctx->mu);
        }
    }
    return NULL;
}

static int parallel_rehash_files(DscFile *files, int nfiles, uint64_t *pages_out, int nthreads) {
    RehashPoolCtx ctx;
    memset(&ctx, 0, sizeof(ctx));
    ctx.files = files;
    ctx.nfiles = nfiles;
    pthread_mutex_init(&ctx.mu, NULL);
    if (nthreads <= 1 || nfiles <= 1) {
        rehash_files_worker(&ctx);
    } else {
        int nt = nthreads < nfiles ? nthreads : nfiles;
        pthread_t *tids = calloc((size_t)nt, sizeof(pthread_t));
        for (int t = 0; t < nt; t++) pthread_create(&tids[t], NULL, rehash_files_worker, &ctx);
        for (int t = 0; t < nt; t++) pthread_join(tids[t], NULL);
        free(tids);
    }
    pthread_mutex_destroy(&ctx.mu);
    if (pages_out) *pages_out += ctx.total_pages;
    return ctx.failed ? -1 : 0;
}

typedef struct {
    int fi;
    size_t s0;
    size_t s1;
} FileSpanRange;

typedef struct {
    Arena *ar;
    DscFile *files;
    const CodeSpan *spans;
    const FileSpanRange *ranges;
    int nranges;
    int next_r;
    Stats *global_st;
    uint64_t base_cave_avail;
    pthread_mutex_t sched_mu;
} Pass2PoolCtx;

static void merge_pass2_stats(Stats *dst, const Stats *src) {
    dst->pac += src->pac;
    dst->lrcpc += src->lrcpc;
    dst->lse += src->lse;
    dst->cas += src->cas;
    dst->casp += src->casp;
    dst->jscvt += src->jscvt;
    dst->fp16 += src->fp16;
    dst->shared_helpers_emitted += src->shared_helpers_emitted;
    dst->direct_helper_calls += src->direct_helper_calls;
    dst->per_site_trampolines += src->per_site_trampolines;
    dst->cave_bytes_avail += src->cave_bytes_avail;
    dst->cave_bytes_used += src->cave_bytes_used;
}

static void *pass2_worker(void *arg) {
    Pass2PoolCtx *ctx = (Pass2PoolCtx *)arg;
    Stats loc_st;
    memset(&loc_st, 0, sizeof(loc_st));
    /* Seed cave_bytes_avail from immutable snapshot so workers never race global_st. */
    uint64_t base_cave_avail = ctx->base_cave_avail;
    loc_st.cave_bytes_avail = base_cave_avail;

    for (;;) {
        pthread_mutex_lock(&ctx->sched_mu);
        if (ctx->next_r >= ctx->nranges) {
            pthread_mutex_unlock(&ctx->sched_mu);
            break;
        }
        FileSpanRange fr = ctx->ranges[ctx->next_r++];
        pthread_mutex_unlock(&ctx->sched_mu);

        DscFile *f = &ctx->files[fr.fi];
        uint8_t *orig_snap = malloc(f->size);
        if (!orig_snap) { fprintf(stderr, "[FATAL] OOM snapshot\n"); exit(2); }
        memcpy(orig_snap, f->buf, f->size);
        uint8_t *bt_map = build_branch_target_bitmap(orig_snap, f->size);

        uint32_t map_off = rd_u32(orig_snap + 0x10);
        uint32_t map_cnt = rd_u32(orig_snap + 0x14);
        for (size_t i = fr.s0; i < fr.s1; i++) {
            const CodeSpan *sp = &ctx->spans[i];
            size_t map_lo = sp->file_off, map_hi = sp->file_off + sp->size;
            for (uint32_t mi = 0; mi < map_cnt; mi++) {
                size_t me = (size_t)map_off + (size_t)mi * 32u;
                uint64_t msz = rd_u64(orig_snap + me + 8);
                uint64_t foff = rd_u64(orig_snap + me + 16);
                if (sp->file_off >= foff && sp->file_off + sp->size <= foff + msz) {
                    map_lo = (size_t)foff;
                    map_hi = (size_t)(foff + msz);
                    break;
                }
            }
            rewrite_code_span(ctx->ar, sp, orig_snap, bt_map, map_lo, map_hi, &loc_st);
        }
        free(orig_snap);
        free(bt_map);
        release_file_pages(f->fd, f->buf, f->size, 1, f->modified);
    }

    /* Merge only the incremental reclaimed cave bytes added by this worker. */
    loc_st.cave_bytes_avail = (loc_st.cave_bytes_avail >= base_cave_avail)
                                  ? (loc_st.cave_bytes_avail - base_cave_avail)
                                  : 0u;
    pthread_mutex_lock(&ctx->sched_mu);
    merge_pass2_stats(ctx->global_st, &loc_st);
    pthread_mutex_unlock(&ctx->sched_mu);
    return NULL;
}

static void parallel_pass2_rewrite(Arena *ar, DscFile *files, const CodeSpan *spans, size_t nspans, Stats *st, int nthreads) {
    if (nspans == 0) return;
    FileSpanRange *ranges = calloc(nspans, sizeof(FileSpanRange));
    int nranges = 0;
    size_t i = 0;
    while (i < nspans) {
        int fi = spans[i].file_idx;
        size_t j = i + 1u;
        while (j < nspans && spans[j].file_idx == fi) j++;
        ranges[nranges].fi = fi;
        ranges[nranges].s0 = i;
        ranges[nranges].s1 = j;
        nranges++;
        i = j;
    }

    Pass2PoolCtx ctx;
    memset(&ctx, 0, sizeof(ctx));
    ctx.ar = ar;
    ctx.files = files;
    ctx.spans = spans;
    ctx.ranges = ranges;
    ctx.nranges = nranges;
    ctx.global_st = st;
    ctx.base_cave_avail = st->cave_bytes_avail;
    pthread_mutex_init(&ctx.sched_mu, NULL);

    int nt = nthreads;
    if (nt > 6) nt = 6; /* cap peak orig_snap RAM (~330 MiB) */
    if (nt > nranges) nt = nranges;
    if (nt <= 1) {
        pass2_worker(&ctx);
    } else {
        pthread_t *tids = calloc((size_t)nt, sizeof(pthread_t));
        for (int t = 0; t < nt; t++) pthread_create(&tids[t], NULL, pass2_worker, &ctx);
        for (int t = 0; t < nt; t++) pthread_join(tids[t], NULL);
        free(tids);
    }
    pthread_mutex_destroy(&ctx.sched_mu);
    free(ranges);
}

/* ---------- Span Sorting Helpers ---------- */

typedef struct { size_t lo, hi; } OffSpan;

static int cmp_off_span(const void *a, const void *b) {
    const OffSpan *sa = (const OffSpan *)a, *sb = (const OffSpan *)b;
    return (sa->lo > sb->lo) - (sa->lo < sb->lo);
}

static int cmp_code_span(const void *a, const void *b) {
    const CodeSpan *ca = (const CodeSpan *)a, *cb = (const CodeSpan *)b;
    if (ca->file_idx != cb->file_idx) return (ca->file_idx > cb->file_idx) - (ca->file_idx < cb->file_idx);
    return (ca->file_off > cb->file_off) - (ca->file_off < cb->file_off);
}

static size_t dsc_page0_occupied_end(const uint8_t *buf, size_t fsz) {
    size_t lim = fsz < 0x4000u ? fsz : 0x4000u;
    size_t p = lim;
    while (p >= 4u) {
        if (rd_u32(buf + p - 4u) != 0u) break;
        p -= 4u;
    }
    size_t end = p + 64u;
    if (end < 0x300u) end = 0x300u;
    if (end > lim) end = lim;
    return end;
}

static int break_hardlink_if_needed(const char *path) {
    struct stat sb;
    if (lstat(path, &sb) != 0) return -1;
    if (sb.st_nlink <= 1) return 0;
    char tmp[PATH_MAX];
    snprintf(tmp, sizeof(tmp), "%s.ygr_tmp_%d", path, (int)getpid());
    int in_fd = open(path, O_RDONLY);
    if (in_fd < 0) return -1;
    int out_fd = open(tmp, O_CREAT | O_TRUNC | O_WRONLY, sb.st_mode & 07777);
    if (out_fd < 0) { close(in_fd); return -1; }
    uint8_t *buf = malloc(1024 * 1024);
    if (!buf) { close(in_fd); close(out_fd); unlink(tmp); return -1; }
    ssize_t nr;
    while ((nr = read(in_fd, buf, 1024 * 1024)) > 0) {
        ssize_t off = 0;
        while (off < nr) {
            ssize_t nw = write(out_fd, buf + off, (size_t)(nr - off));
            if (nw <= 0) { free(buf); close(in_fd); close(out_fd); unlink(tmp); return -1; }
            off += nw;
        }
    }
    free(buf);
    close(in_fd);
    if (nr < 0 || fsync(out_fd) != 0) { close(out_fd); unlink(tmp); return -1; }
    close(out_fd);
    if (rename(tmp, path) != 0) { unlink(tmp); return -1; }
    return 0;
}

static void write_json_report(const char *report_path, int dry_run, int verify_only,
                              int nfiles, int nmodified, const Stats *st) {
    if (!report_path) return;
    FILE *fp = fopen(report_path, "w");
    if (!fp) {
        fprintf(stderr, "[ERROR] Cannot open report path %s: %s\n", report_path, strerror(errno));
        return;
    }
    int clean = (st->viol_dsc_magic == 0 && st->viol_cpusubtype == 0 &&
                 st->viol_slide_auth == 0 && st->viol_opcodes == 0);
    fprintf(fp,
        "{\n"
        "  \"mode\": \"%s\",\n"
        "  \"clean\": %s,\n"
        "  \"files_total\": %d,\n"
        "  \"files_modified\": %d,\n"
        "  \"headers_normalized\": %" PRIu64 ",\n"
        "  \"embedded_machos_normalized\": %" PRIu64 ",\n"
        "  \"dyld_magic_sites_patched\": %" PRIu64 ",\n"
        "  \"quartzcore_a10_profiles\": %" PRIu64 ",\n"
        "  \"mobilegestalt_arm64e\": %" PRIu64 ",\n"
        "  \"slide_v3_auth_converted\": %" PRIu64 ",\n"
        "  \"slide_v5_auth_converted\": %" PRIu64 ",\n"
        "  \"slide_plain_checked\": %" PRIu64 ",\n"
        "  \"cs_pages_rehashed\": %" PRIu64 ",\n"
        "  \"shared_helpers_emitted\": %" PRIu64 ",\n"
        "  \"direct_helper_calls\": %" PRIu64 ",\n"
        "  \"per_site_trampolines\": %" PRIu64 ",\n"
        "  \"cave_bytes_avail\": %" PRIu64 ",\n"
        "  \"cave_bytes_used\": %" PRIu64 ",\n"
        "  \"opcode_counts\": {\n"
        "    \"pac\": %" PRIu64 ",\n"
        "    \"lrcpc\": %" PRIu64 ",\n"
        "    \"lse\": %" PRIu64 ",\n"
        "    \"cas\": %" PRIu64 ",\n"
        "    \"casp\": %" PRIu64 ",\n"
        "    \"jscvt\": %" PRIu64 ",\n"
        "    \"fp16\": %" PRIu64 "\n"
        "  },\n"
        "  \"violations\": {\n"
        "    \"dsc_magic\": %" PRIu64 ",\n"
        "    \"cpusubtype_arm64e\": %" PRIu64 ",\n"
        "    \"slide_auth_pointers\": %" PRIu64 ",\n"
        "    \"unsupported_opcodes\": %" PRIu64 "\n"
        "  }\n"
        "}\n",
        verify_only ? "verify_only" : (dry_run ? "dry_run" : "retarget"),
        clean ? "true" : "false",
        nfiles, nmodified,
        st->headers_normalized, st->embedded_machos_normalized, st->dyld_magic_sites_patched,
        st->quartzcore_profiles,
        st->mobilegestalt_arm64e,
        st->slide_v3_auth_converted, st->slide_v5_auth_converted, st->slide_plain_checked,
        st->cs_pages_rehashed, st->shared_helpers_emitted, st->direct_helper_calls,
        st->per_site_trampolines, st->cave_bytes_avail, st->cave_bytes_used,
        st->pac, st->lrcpc, st->lse, st->cas, st->casp, st->jscvt, st->fp16,
        st->viol_dsc_magic, st->viol_cpusubtype, st->viol_slide_auth, st->viol_opcodes);
    fclose(fp);
}

int main(int argc, char **argv) {
    int dry_run = 0;
    int verify_only = 0;
    const char *report_path = NULL;
    char **file_args = calloc((size_t)argc, sizeof(char *));
    int nfiles = 0;

    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--dry-run") == 0) dry_run = 1;
        else if (strcmp(argv[i], "--verify-only") == 0) verify_only = 1;
        else if (strcmp(argv[i], "--report") == 0 && i + 1 < argc) report_path = argv[++i];
        else if (argv[i][0] == '-') {
            fprintf(stderr, "Usage: %s [--dry-run] [--verify-only] [--report <json>] <dsc_file...>\n", argv[0]);
            free(file_args);
            return 2;
        } else {
            file_args[nfiles++] = argv[i];
        }
    }
    if (nfiles == 0) {
        fprintf(stderr, "Usage: %s [--dry-run] [--verify-only] [--report <json>] <dsc_file...>\n", argv[0]);
        free(file_args);
        return 2;
    }

    DscFile *files = calloc((size_t)nfiles, sizeof(DscFile));
    Stats st;
    memset(&st, 0, sizeof(st));

    for (int i = 0; i < nfiles; i++) {
        if (!dry_run && !verify_only) {
            if (break_hardlink_if_needed(file_args[i]) != 0) {
                fprintf(stderr, "[ERROR] Failed hardlink break on %s\n", file_args[i]);
                return 1;
            }
        }
        struct stat sb;
        if (stat(file_args[i], &sb) != 0 || sb.st_size < 0x200) {
            fprintf(stderr, "[ERROR] Invalid DSC file: %s\n", file_args[i]);
            return 1;
        }
        int oflags = (dry_run || verify_only) ? O_RDONLY : O_RDWR;
        int prot = verify_only ? PROT_READ : (PROT_READ | PROT_WRITE);
        int mflags = (dry_run || verify_only) ? MAP_PRIVATE : MAP_SHARED;
        int fd = open(file_args[i], oflags);
        if (fd < 0) {
            fprintf(stderr, "[ERROR] open(%s): %s\n", file_args[i], strerror(errno));
            return 1;
        }
        uint8_t *buf = mmap(NULL, (size_t)sb.st_size, prot, mflags, fd, 0);
        if (buf == MAP_FAILED) {
            fprintf(stderr, "[ERROR] mmap(%s): %s\n", file_args[i], strerror(errno));
            close(fd);
            return 1;
        }
        if (memcmp(buf, "dyld_v1", 7) != 0) {
            fprintf(stderr, "[ERROR] %s: missing dyld_v1 magic\n", file_args[i]);
            munmap(buf, (size_t)sb.st_size);
            close(fd);
            return 1;
        }
        files[i].path = file_args[i];
        files[i].fd = fd;
        files[i].buf = buf;
        files[i].size = (size_t)sb.st_size;
        files[i].cs_page_size = 4096u; /* 4K granularity covers both 4K and 16K CS pages */
        files[i].num_pages = ((size_t)sb.st_size + 4095u) / 4096u;
        files[i].dirty_pages = calloc(files[i].num_pages, 1);
    }

    Arena ar;
    memset(&ar, 0, sizeof(ar));
    pthread_mutex_init(&ar.mu, NULL);
    ar.files = files;
    ar.nfiles = nfiles;
    ar.htab_mask = (1u << 20) - 1u; /* 1048576 slots */
    ar.htab = calloc(ar.htab_mask + 1u, sizeof(HelperEntry));

    CodeSpan *spans = NULL;
    size_t nspans = 0, cap_spans = 0;

    /* Pass 1: Header normalization, SlideInfo v3/v5 normalization, CodeSpan & Cave discovery */
    for (int fi = 0; fi < nfiles; fi++) {
        DscFile *f = &files[fi];

        if (memcmp(f->buf, "dyld_v1  arm64e\0", 16) == 0) {
            if (verify_only) {
                st.viol_dsc_magic++;
            } else {
                memcpy(f->buf, "dyld_v1   arm64\0", 16);
                mark_dirty(f, 0, 16);
                st.headers_normalized++;
            }
        }

        if (process_slide_info(f, verify_only, &st) != 0) return 1;

        uint32_t map_off = rd_u32(f->buf + 0x10);
        uint32_t map_cnt = rd_u32(f->buf + 0x14);
        uint32_t sc_cnt = (map_off >= 0x190u) ? rd_u32(f->buf + 0x18C) : 0u;

        for (uint32_t mi = 0; mi < map_cnt && (size_t)map_off + (size_t)(mi + 1u) * 32u <= f->size; mi++) {
            size_t me = (size_t)map_off + (size_t)mi * 32u;
            uint64_t vm = rd_u64(f->buf + me);
            uint64_t msz = rd_u64(f->buf + me + 8);
            uint64_t foff = rd_u64(f->buf + me + 16);
            uint32_t initp = rd_u32(f->buf + me + 28);
            if ((initp & 4u) == 0u || msz == 0 || foff + msz > f->size) continue;

            size_t m_lo = (size_t)foff;
            size_t m_hi = (size_t)(foff + msz);

            OffSpan *occ = NULL;
            size_t nocc = 0, cap_occ = 0;
            #define PUSH_OCC(lo_, hi_) do { \
                if (nocc == cap_occ) { \
                    cap_occ = cap_occ ? cap_occ * 2 : 256; \
                    occ = xrealloc(occ, cap_occ * sizeof(OffSpan)); \
                } \
                occ[nocc++] = (OffSpan){ (lo_), (hi_) }; \
            } while (0)

            if (m_lo == 0) {
                PUSH_OCC(0, dsc_page0_occupied_end(f->buf, f->size));
            }

            size_t machos_in_map = 0;
            for (size_t p = m_lo; p + 32u <= m_hi; p += 4096u) {
                if (rd_u32(f->buf + p) != MH_MAGIC_64) continue;
                uint32_t ct = rd_u32(f->buf + p + 4);
                uint32_t cs = rd_u32(f->buf + p + 8);
                uint32_t ft = rd_u32(f->buf + p + 12);
                uint32_t nc = rd_u32(f->buf + p + 16);
                uint32_t scz = rd_u32(f->buf + p + 20);
                if (ct != CPU_TYPE_ARM64 || scz > 0x40000u || p + 32u + scz > m_hi) continue;

                machos_in_map++;
                PUSH_OCC(p, p + 32u + (size_t)scz + 16u);

                if ((cs & 0xFFu) == 2u) {
                    if (verify_only) {
                        st.viol_cpusubtype++;
                    } else {
                        write_u32_tracked(f, p + 8u, 0u);
                        st.embedded_machos_normalized++;
                    }
                }
                if (!verify_only && ft == MH_DYLINKER) {
                    normalize_embedded_dyld(f, p, m_hi, &st);
                }

                size_t lc = p + 32u;
                int quartzcore = 0;
                int mobilegestalt = 0;
                size_t qc_text = 0, qc_len = 0, qc_const = 0, qc_clen = 0;
                uint64_t mg_vm = 0;
                size_t mg_text = 0, mg_len = 0;
                for (uint32_t ci = 0; ci < nc && lc + 8u <= p + 32u + scz; ci++) {
                    uint32_t cmd = rd_u32(f->buf + lc);
                    uint32_t cmdsz = rd_u32(f->buf + lc + 4);
                    if (cmdsz < 8u || lc + cmdsz > p + 32u + scz) break;
                    if (cmd == 0xdu && cmdsz >= 24u) { /* LC_ID_DYLIB */
                        static const char name[] = "/System/Library/Frameworks/QuartzCore.framework/QuartzCore";
                        static const char mg_name[] = "/usr/lib/libMobileGestalt.dylib";
                        uint32_t noff = rd_u32(f->buf + lc + 8);
                        quartzcore = noff >= 24 && noff <= cmdsz && sizeof(name) <= cmdsz-noff &&
                                      !memcmp(f->buf + lc + noff, name, sizeof(name));
                        mobilegestalt = noff >= 24 && noff <= cmdsz && sizeof(mg_name) <= cmdsz-noff &&
                                        !memcmp(f->buf + lc + noff, mg_name, sizeof(mg_name));
                    }
                    if (cmd == LC_SEGMENT_64 && cmdsz >= 72u) {
                        uint32_t nsects = rd_u32(f->buf + lc + 64);
                        size_t sp = lc + 72u;
                        for (uint32_t si = 0; si < nsects && sp + 80u <= lc + cmdsz; si++, sp += 80u) {
                            uint64_t s_addr = rd_u64(f->buf + sp + 32);
                            uint64_t s_sz = rd_u64(f->buf + sp + 40);
                            uint32_t s_flg = rd_u32(f->buf + sp + 64);
                            if (s_sz > 0 && s_addr >= vm && (s_addr - vm) + s_sz <= msz) {
                                size_t soff = m_lo + (size_t)(s_addr - vm);
                                PUSH_OCC(soff, soff + (size_t)s_sz);
                                if (!memcmp(f->buf+lc+8, "__TEXT", 7)) {
                                    if (!memcmp(f->buf+sp, "__text", 7)) {
                                        qc_text = soff;
                                        qc_len = (size_t)s_sz;
                                        mg_vm = s_addr;
                                        mg_text = soff;
                                        mg_len = (size_t)s_sz;
                                    } else if (!memcmp(f->buf+sp, "__const", 8)) {
                                        qc_const = soff;
                                        qc_clen = (size_t)s_sz;
                                    }
                                }
                                if (s_flg & SECT_CODE_MASK) {
                                    if (nspans == cap_spans) {
                                        cap_spans = cap_spans ? cap_spans * 2 : 4096;
                                        spans = xrealloc(spans, cap_spans * sizeof(CodeSpan));
                                    }
                                    spans[nspans++] = (CodeSpan){
                                        .file_idx = fi,
                                        .file_off = soff,
                                        .size = (size_t)s_sz,
                                        .vm_addr = s_addr
                                    };
                                }
                            }
                        }
                    }
                    lc += cmdsz;
                }
                if (quartzcore) {
                    if (st.quartzcore_profiles ||
                        qc_display_profile(f, qc_text, qc_len, qc_const, qc_clen, verify_only)) {
                        fprintf(stderr, "[ERROR] Unexpected QuartzCore A10 display profile in %s\n", f->path);
                        return 1;
                    }
                    st.quartzcore_profiles++;
                }
                if (mobilegestalt) {
                    if (st.mobilegestalt_arm64e ||
                        ygr_patch_mobilegestalt_arm64e(files, nfiles, f, mg_vm, mg_text, mg_len, verify_only)) {
                        fprintf(stderr, "[ERROR] Unexpected libMobileGestalt arm64e capability site in %s\n", f->path);
                        return 1;
                    }
                    st.mobilegestalt_arm64e++;
                }
            }

            /* Dedicated stub-island subcaches (.02, .04, ..., .80): sc_cnt == 0, machos == 0, msz > 0x4000 */
            if (machos_in_map == 0 && sc_cnt == 0 && msz > 0x4000u && m_lo == 0) {
                size_t stub_lo = 0x4000u;
                size_t stub_hi = m_hi;
                while (stub_hi >= stub_lo + 4u && rd_u32(f->buf + stub_hi - 4u) == 0u) stub_hi -= 4u;
                if (stub_hi > stub_lo) {
                    PUSH_OCC(stub_lo, stub_hi + (stub_hi + 16u <= m_hi ? 16u : 0u));
                    if (nspans == cap_spans) {
                        cap_spans = cap_spans ? cap_spans * 2 : 4096;
                        spans = xrealloc(spans, cap_spans * sizeof(CodeSpan));
                    }
                    spans[nspans++] = (CodeSpan){
                        .file_idx = fi,
                        .file_off = stub_lo,
                        .size = stub_hi - stub_lo,
                        .vm_addr = vm + stub_lo
                    };
                }
            }

            /* Collect zero-verified caves in all unoccupied gaps of R|X mapping */
            if (!verify_only && (machos_in_map > 0 || sc_cnt == 0)) {
                /* For metadata/linkedit/symbols subcaches (msz == 0x4000), only page 0 after header is R|X;
                 * for main split header (sc_cnt > 0 && machos == 0), skip because tables fill [0..msz). */
                qsort(occ, nocc, sizeof(OffSpan), cmp_off_span);
                size_t cur_end = m_lo;
                for (size_t i = 0; i <= nocc; i++) {
                    size_t next_lo = (i < nocc) ? occ[i].lo : m_hi;
                    if (next_lo > cur_end + 4u) {
                        size_t glo = (cur_end + 3u) & ~(size_t)3u;
                        size_t ghi = next_lo & ~(size_t)3u;
                        if (ghi > glo) {
                            arena_add_cave(&ar, fi, glo, ghi, vm + (glo - m_lo), &st);
                        }
                    }
                    if (i < nocc && occ[i].hi > cur_end) cur_end = occ[i].hi;
                }
            }
            free(occ);
            #undef PUSH_OCC
        }
        release_file_pages(f->fd, f->buf, f->size, !verify_only && !dry_run, f->modified);
    }

    /* Deduplicate/merge overlapping CodeSpans */
    if (nspans > 1) {
        qsort(spans, nspans, sizeof(CodeSpan), cmp_code_span);
        size_t out_n = 0;
        for (size_t i = 0; i < nspans; i++) {
            if (out_n > 0 && spans[out_n - 1].file_idx == spans[i].file_idx &&
                spans[i].file_off < spans[out_n - 1].file_off + spans[out_n - 1].size) {
                size_t end_prev = spans[out_n - 1].file_off + spans[out_n - 1].size;
                size_t end_cur = spans[i].file_off + spans[i].size;
                if (end_cur > end_prev) spans[out_n - 1].size = end_cur - spans[out_n - 1].file_off;
            } else {
                spans[out_n++] = spans[i];
            }
        }
        nspans = out_n;
    }

    long ncpu = sysconf(_SC_NPROCESSORS_ONLN);
    int nthreads = (ncpu > 0) ? (int)ncpu : 4;
    if (nthreads > 16) nthreads = 16;
#ifdef _SC_PHYS_PAGES
    {
        long phys_pages = sysconf(_SC_PHYS_PAGES);
        long page_sz = sysconf(_SC_PAGESIZE);
        if (phys_pages > 0 && page_sz > 0) {
            uint64_t ram_bytes = (uint64_t)phys_pages * (uint64_t)page_sz;
            if (ram_bytes <= (uint64_t)10ULL * 1024ULL * 1024ULL * 1024ULL && nthreads > 4) {
                nthreads = 4;
            }
        }
    }
#endif

    double t_p2 = 0.0, t_p3 = 0.0, t_p4 = 0.0;
    if (verify_only) {
        double t0 = mono_sec();
        st.viol_opcodes += parallel_verify_spans(files, spans, nspans, 0, nthreads);
        t_p3 = mono_sec() - t0;
    } else {
        /* Pass 2: Deterministic sorted rewrite (prevents Island 1 cave-order exhaustion & dirty_pages races). */
        double t0 = mono_sec();
        parallel_pass2_rewrite(&ar, files, spans, nspans, &st, 1);
        t_p2 = mono_sec() - t0;

        /* Pass 3: Parallel post-translation self-verification across all code spans */
        t0 = mono_sec();
        st.viol_opcodes += parallel_verify_spans(files, spans, nspans, 1, nthreads);
        t_p3 = mono_sec() - t0;

        /* Pass 4: Parallel CodeDirectory SHA-256 page rehash across all modified subcaches */
        t0 = mono_sec();
        if (parallel_rehash_files(files, nfiles, &st.cs_pages_rehashed, nthreads) != 0) return 1;
        t_p4 = mono_sec() - t0;
    }

    int nmodified = 0;
    for (int fi = 0; fi < nfiles; fi++) {
        if (files[fi].modified) nmodified++;
        munmap(files[fi].buf, files[fi].size);
        close(files[fi].fd);
        free(files[fi].dirty_pages);
    }

    write_json_report(report_path, dry_run, verify_only, nfiles, nmodified, &st);

    int clean = (st.viol_dsc_magic == 0 && st.viol_cpusubtype == 0 &&
                 st.viol_slide_auth == 0 && st.viol_opcodes == 0);
    printf("[ygr_dsc_retarget] mode=%s files=%d mod=%d hdrs=%" PRIu64 " machos=%" PRIu64
           " slide5_auth=%" PRIu64 " slide3_auth=%" PRIu64
           " pac=%" PRIu64 " lrcpc=%" PRIu64 " lse=%" PRIu64 " cas=%" PRIu64
           " casp=%" PRIu64 " jscvt=%" PRIu64 " fp16=%" PRIu64
           " helpers=%" PRIu64 " caves=%" PRIu64 "/%" PRIu64 " cs_pages=%" PRIu64
           " p2=%.1fs p3=%.1fs p4=%.1fs clean=%d\n",
           verify_only ? "verify" : (dry_run ? "dry-run" : "retarget"),
           nfiles, nmodified, st.headers_normalized, st.embedded_machos_normalized,
           st.slide_v5_auth_converted, st.slide_v3_auth_converted,
           st.pac, st.lrcpc, st.lse, st.cas, st.casp, st.jscvt, st.fp16,
           st.shared_helpers_emitted, st.cave_bytes_used, st.cave_bytes_avail,
           st.cs_pages_rehashed, t_p2, t_p3, t_p4, clean);

    pthread_mutex_destroy(&ar.mu);
    free(spans);
    free(ar.caves);
    free(ar.htab);
    free(files);
    free(file_args);
    return clean ? 0 : 1;
}

/*
 * ygr_arm64_fast.c — High-speed multi-threaded ARMv8.0-A (Apple T8010) Mach-O
 * verifier, arm64e tree scanner, and ctypes opcode pre-scanner for yigitzra1n.
 *
 * Build modes:
 *   1. CLI verifier & scanner (`ygr_arm64_verify`):
 *        cc -O3 -pthread -Wall -Wextra ygr_arm64_fast.c -o ygr_arm64_verify
 *      Usage:
 *        ygr_arm64_verify [--threads N] [--report out.json] [--include-dsc 0|1] <target...>
 *        ygr_arm64_verify --list-arm64e [--threads N] [--report out.json] <target>
 *   2. Shared library (`libygr_arm64_scan.{so,dylib}`):
 *        cc -O3 -shared -fPIC -DYGR_ARM64_SHARED_LIB -Wall -Wextra ygr_arm64_fast.c -o libygr_arm64_scan.so
 *      Exports:
 *        ygr_scan_unsupported_offsets_26(buf, len, out_offsets, max_out)
 *        ygr_scan_unsupported_offsets_18(buf, len, out_offsets, max_out)
 */

#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include "ygr_neon_fp16_lower.h"

static inline uint32_t rd_u32(const uint8_t *p) {
    uint32_t v;
    memcpy(&v, p, 4);
    return v;
}

#ifndef YGR_ARM64_SHARED_LIB
static inline uint16_t rd_u16(const uint8_t *p) {
    uint16_t v;
    memcpy(&v, p, 2);
    return v;
}

static inline uint64_t rd_u64(const uint8_t *p) {
    uint64_t v;
    memcpy(&v, p, 8);
    return v;
}

static inline uint32_t rd_be32(const uint8_t *p) {
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) |
           ((uint32_t)p[2] << 8) | (uint32_t)p[3];
}

static inline uint64_t rd_be64(const uint8_t *p) {
    return ((uint64_t)rd_be32(p) << 32) | (uint64_t)rd_be32(p + 4);
}
#endif

/* ---------- Exact T8010-Unsupported Classifiers (matching ygr_arm64_retarget_26.py) ---------- */

static inline int is_fp16_1src_unsupported(uint32_t w) {
    if ((w & 0xFFE07C00u) != 0x1EE04000u) return 0;
    uint32_t opc = (w >> 15) & 0x3Fu;
    if (opc == 4u || opc == 5u) return 0;
    return (opc <= 3u) || (opc >= 8u && opc <= 12u) || opc == 14u || opc == 15u;
}

static inline int is_fp16_2src_unsupported(uint32_t w) {
    return ((w & 0xFFE00C00u) == 0x1EE00800u) && (((w >> 12) & 0xFu) <= 8u);
}

static inline int is_fp16_gpr_conv_unsupported(uint32_t w) {
    if ((w & 0x7FE0FC00u) != 0x1EE00000u) return 0;
    uint32_t rmode = (w >> 19) & 3u;
    uint32_t opcode = (w >> 16) & 7u;
    if (rmode == 0u && (opcode == 6u || opcode == 7u)) return 1;
    if (rmode == 0u && (opcode == 2u || opcode == 3u || opcode == 4u || opcode == 5u)) return 1;
    if (opcode == 0u || opcode == 1u) return 1;
    return 0;
}

static inline int is_fp16_fixpt_unsupported(uint32_t w) {
    if ((w & 0x7FE00000u) != 0x1EC00000u) return 0;
    uint32_t sf = (w >> 31) & 1u;
    if (((w >> 29) & 1u) != 0u) return 0;
    if (sf == 0u && ((w >> 15) & 1u) == 0u) return 0;
    uint32_t rmode = (w >> 19) & 3u;
    uint32_t opcode = (w >> 16) & 7u;
    return (rmode == 0u && (opcode == 2u || opcode == 3u)) ||
           (rmode == 3u && (opcode == 0u || opcode == 1u));
}

static inline int is_t8010_unsupported_26(uint32_t w) {
    if (w == 0xD65F0BFFu || w == 0xD65F0FFFu || w == 0xD69F0BFFu || w == 0xD69F0FFFu) return 1;
    if ((w & 0xFEDFF800u) == 0xD61F0800u) return 1;
    if ((w & 0xFFFF0000u) == 0xDAC10000u && ((w >> 10) & 0x3Fu) <= 0x11u) return 1;
    if ((w & 0xFFE0FC00u) == 0x9AC03000u) return 1;
    if ((w & 0xFF200400u) == 0xF8200400u) return 1;
    if ((w & 0x3FFFFC00u) == 0x38BFC000u) return 1;
    if ((w & 0x3F200C00u) == 0x38200000u && ((w >> 12) & 0xFu) <= 8u) return 1;
    if ((w & 0x3FA07C00u) == 0x08A07C00u) return 1;
    if ((w & 0xBFA17C01u) == 0x08207C00u) return 1;
    if ((w & 0xFFFFFC00u) == 0x1E7E0000u) return 1;
    if ((w & 0xFFE00C00u) == 0x1EE00C00u) return 1;
    if ((w & 0xFFE01FE0u) == 0x1EE01000u) return 1;
    if ((w & 0xFFE0FC07u) == 0x1EE02000u) return 1;
    if ((w & 0xFFE00C00u) == 0x1EE00400u) return 1;
    if ((w & 0xFFC00000u) == 0x1FC00000u) return 1;
    if (is_fp16_1src_unsupported(w)) return 1;
    if (is_fp16_2src_unsupported(w)) return 1;
    if (is_fp16_gpr_conv_unsupported(w)) return 1;
    if (is_fp16_fixpt_unsupported(w)) return 1;
    if (ygr_is_neon_v8x_unsupported(w)) return 1;
    return 0;
}

#ifdef YGR_ARM64_SHARED_LIB

/* Exact iOS 18 retarget predicate (matching targets/d111_ios18/tools/ygr_arm64_retarget.py) */
static inline int is_t8010_unsupported_18(uint32_t w) {
    if (w == 0xD65F0BFFu || w == 0xD65F0FFFu) return 1;
    if ((w & 0xFEDFF800u) == 0xD61F0800u) return 1;
    if ((w & 0xFFFF0000u) == 0xDAC10000u && ((w >> 10) & 0x3Fu) <= 0x11u) return 1;
    if ((w & 0x3F200C00u) == 0x38200000u) {
        uint32_t opc = (w >> 12) & 0xFu;
        if (opc == 0u || opc == 1u || opc == 2u || opc == 3u || opc == 8u) return 1;
    }
    if ((w & 0x3FA07C00u) == 0x08A07C00u) return 1;
    if ((w & 0xFFE00C00u) == 0x1EE00C00u) return 1;
    if ((w & 0xFFFFFC00u) == 0x1EE60000u || (w & 0xFFFFFC00u) == 0x1EE70000u) return 1;
    if ((w & 0xFFE01FE0u) == 0x1EE01000u) return 1;
    if ((w & 0xFFE0FC07u) == 0x1EE02000u) return 1;
    return 0;
}

size_t ygr_scan_unsupported_offsets_26(const uint8_t *buf, size_t len, uint32_t *out_offsets, size_t max_out) {
    size_t count = 0;
    if (!buf || len < 4u) return 0;
    size_t end = len - 3u;
    for (size_t off = 0; off < end; off += 4u) {
        uint32_t w = rd_u32(buf + off);
        if (is_t8010_unsupported_26(w)) {
            if (count < max_out && out_offsets) {
                out_offsets[count] = (uint32_t)off;
            }
            count++;
        }
    }
    return count;
}

size_t ygr_scan_unsupported_offsets_18(const uint8_t *buf, size_t len, uint32_t *out_offsets, size_t max_out) {
    size_t count = 0;
    if (!buf || len < 4u) return 0;
    size_t end = len - 3u;
    for (size_t off = 0; off < end; off += 4u) {
        uint32_t w = rd_u32(buf + off);
        if (is_t8010_unsupported_18(w)) {
            if (count < max_out && out_offsets) {
                out_offsets[count] = (uint32_t)off;
            }
            count++;
        }
    }
    return count;
}

#else /* CLI executable mode */

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <limits.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

#define MH_MAGIC_64            0xFEEDFACFu
#define CPU_TYPE_ARM64         0x0100000Cu
#define LC_SEGMENT_64          0x19u
#define LC_DATA_IN_CODE        0x29u
#define LC_DYLD_CHAINED_FIXUPS 0x80000034u
#define SECT_CODE_MASK         0x80000400u

enum {
    CAT_NONE = 0,
    CAT_PAC,
    CAT_LRCPC,
    CAT_LSE,
    CAT_CAS,
    CAT_CASP,
    CAT_JSCVT,
    CAT_NEON_V8X,
    CAT_FP16,
    CAT_COUNT
};

static const char *CAT_NAMES[CAT_COUNT] = {
    "none", "pac", "lrcpc", "lse", "cas", "casp", "jscvt", "neon_v8x", "fp16"
};

static inline int classify_unsupported(uint32_t w) {
    if (!is_t8010_unsupported_26(w)) return CAT_NONE;
    if (w == 0xD65F0BFFu || w == 0xD65F0FFFu || w == 0xD69F0BFFu || w == 0xD69F0FFFu ||
        (w & 0xFEDFF800u) == 0xD61F0800u ||
        ((w & 0xFFFF0000u) == 0xDAC10000u && ((w >> 10) & 0x3Fu) <= 0x11u) ||
        (w & 0xFFE0FC00u) == 0x9AC03000u ||
        (w & 0xFF200400u) == 0xF8200400u) {
        return CAT_PAC;
    }
    if ((w & 0x3FFFFC00u) == 0x38BFC000u) return CAT_LRCPC;
    if ((w & 0x3F200C00u) == 0x38200000u && ((w >> 12) & 0xFu) <= 8u) return CAT_LSE;
    if ((w & 0x3FA07C00u) == 0x08A07C00u) return CAT_CAS;
    if ((w & 0xBFA17C01u) == 0x08207C00u) return CAT_CASP;
    if ((w & 0xFFFFFC00u) == 0x1E7E0000u) return CAT_JSCVT;
    if (ygr_is_neon_v8x_unsupported(w)) return CAT_NEON_V8X;
    return CAT_FP16;
}

static inline int is_definitely_non_arm64e_code(uint32_t w) {
    if (w == 0u) return 0;
    if (w == 0xFFFFFFFFu || w == 0x7FFFFFFFu || w == 0x3FFFFFFFu) return 1;
    if (((w >> 25) & 0xFu) <= 3u) return 1;
    if ((w & 0xFE000000u) == 0x54000000u && (w & 0x01000010u) != 0u) return 1;
    return 0;
}

static inline int is_code_boundary_insn(uint32_t w) {
    if (w == 0xD65F03C0u || w == 0xD65F0BFFu || w == 0xD65F0FFFu ||
        w == 0xD503237Fu || w == 0xD503233Fu) return 1;
    if ((w & 0xFC000000u) == 0x14000000u) return 1;
    if ((w & 0xFFFFFC1Fu) == 0xD61F0000u || (w & 0xFEDFF800u) == 0xD61F0800u) return 1;
    if ((w & 0xFFFFFF3Fu) == 0xD503241Fu) return 1;
    if ((w & 0xFF407FFFu) == 0xA9007BFDu) return 1;
    return 0;
}

static int is_in_data_in_code_window(const uint8_t *buf, size_t off, size_t span_lo, size_t span_hi) {
    uint32_t w0 = rd_u32(buf + off);
    if (w0 == 0xD65F0BFFu || w0 == 0xD65F0FFFu || w0 == 0xD69F0BFFu || w0 == 0xD69F0FFFu ||
        (w0 & 0xFEDFF800u) == 0xD61F0800u) return 0;
    if ((w0 & 0xFFFF0000u) == 0xDAC10000u && ((w0 >> 10) & 0x3Fu) <= 0x11u) return 0;
    if (off >= span_lo + 4u && off + 8u <= span_hi) {
        uint32_t pl = rd_u32(buf + off - 4u);
        uint32_t pr = rd_u32(buf + off + 4u);
        if ((pl == 0u && pr == 0u) || (pl == 0xFFFFFFFFu && pr == 0xFFFFFFFFu)) return 1;
    }
    size_t lo = (off >= span_lo + 32u) ? (off - 32u) : span_lo;
    size_t hi = (off + 36u <= span_hi) ? (off + 36u) : span_hi;
    int inv_l = 0, inv_r = 0;
    size_t p = off;
    while (p > lo) {
        p -= 4u;
        uint32_t cw = rd_u32(buf + p);
        if (is_code_boundary_insn(cw)) break;
        if (is_definitely_non_arm64e_code(cw)) inv_l++;
    }
    for (p = off + 4u; p + 4u <= hi; p += 4u) {
        uint32_t cw = rd_u32(buf + p);
        if (is_code_boundary_insn(cw)) break;
        if (is_definitely_non_arm64e_code(cw)) inv_r++;
    }
    return (inv_l >= 1 && inv_r >= 1 && (inv_l + inv_r) >= 3);
}

static int is_code_section(const uint8_t *raw, size_t raw_len, size_t seg, size_t sect) {
    uint32_t flags = rd_u32(raw + sect + 64u);
    if (flags & SECT_CODE_MASK) return 1;
    if (flags != 0u) return 0;
    if (strncmp((const char *)(raw + sect), "text_env", 16) != 0) return 0;
    if (strncmp((const char *)(raw + seg + 8u), "__TEXT", 16) != 0) return 0;
    uint32_t initprot = rd_u32(raw + seg + 60u);
    uint64_t addr = rd_u64(raw + sect + 32u);
    uint64_t size = rd_u64(raw + sect + 40u);
    uint32_t off = rd_u32(raw + sect + 48u);
    return ((initprot & 4u) != 0u) && (((addr | size | (uint64_t)off) & 3u) == 0u) &&
           off > 0u && ((uint64_t)off + size <= raw_len);
}

typedef struct {
    uint32_t s0;
    uint32_t s1;
} RangeU32;

static int cmp_range_u32(const void *a, const void *b) {
    const RangeU32 *ra = (const RangeU32 *)a;
    const RangeU32 *rb = (const RangeU32 *)b;
    if (ra->s0 != rb->s0) return (ra->s0 > rb->s0) - (ra->s0 < rb->s0);
    return (ra->s1 > rb->s1) - (ra->s1 < rb->s1);
}

static inline int in_ranges_u32(uint32_t off, const RangeU32 *ranges, size_t n) {
    size_t lo = 0, hi = n;
    while (lo < hi) {
        size_t mid = lo + (hi - lo) / 2u;
        if (off < ranges[mid].s0) hi = mid;
        else if (off >= ranges[mid].s1) lo = mid + 1u;
        else return 1;
    }
    return 0;
}

typedef struct {
    char *path;
    dev_t dev;
    ino_t ino;
    nlink_t nlink;
    off_t size;
} FileItem;

typedef struct {
    FileItem *items;
    size_t len;
    size_t cap;
} FileList;

static void file_list_push(FileList *fl, const char *path, dev_t dev, ino_t ino, nlink_t nlink, off_t size) {
    if (fl->len == fl->cap) {
        size_t ncap = fl->cap ? fl->cap * 2u : 4096u;
        FileItem *ni = realloc(fl->items, ncap * sizeof(FileItem));
        if (!ni) { fprintf(stderr, "[FATAL] OOM file_list\n"); exit(2); }
        fl->items = ni;
        fl->cap = ncap;
    }
    fl->items[fl->len].path = strdup(path);
    fl->items[fl->len].dev = dev;
    fl->items[fl->len].ino = ino;
    fl->items[fl->len].nlink = nlink;
    fl->items[fl->len].size = size;
    fl->len++;
}

static int is_ignored_root_dir(const char *name) {
    return strcmp(name, ".vol") == 0 ||
           strcmp(name, ".Spotlight-V100") == 0 ||
           strcmp(name, ".fseventsd") == 0 ||
           strcmp(name, ".DocumentRevisions-V100") == 0 ||
           strcmp(name, ".TemporaryItems") == 0 ||
           strcmp(name, ".Trashes") == 0;
}

static void walk_dir(const char *dir_path, int is_root, int list_mode, FileList *fl) {
    DIR *d = opendir(dir_path);
    if (!d) return;
    struct dirent *ent;
    char full[PATH_MAX];
    while ((ent = readdir(d)) != NULL) {
        const char *name = ent->d_name;
        if (name[0] == '.' && (name[1] == '\0' || (name[1] == '.' && name[2] == '\0'))) continue;
        if (list_mode && (strncmp(name, ".ygr_rt26_", 10) == 0 || strncmp(name, ".ygr_thin_", 10) == 0)) continue;
        if (!list_mode && is_root && strcmp(name, ".file") == 0) continue;
        if (!list_mode && is_root && is_ignored_root_dir(name)) continue;

        int n = snprintf(full, sizeof(full), "%s/%s", dir_path, name);
        if (n < 0 || (size_t)n >= sizeof(full)) continue;

#ifdef DT_LNK
        if (ent->d_type == DT_LNK) continue;
        if (ent->d_type == DT_DIR) {
            walk_dir(full, 0, list_mode, fl);
            continue;
        }
        if (ent->d_type == DT_REG) {
            if (list_mode) {
                struct stat st;
                if (lstat(full, &st) == 0 && S_ISREG(st.st_mode)) {
                    file_list_push(fl, full, st.st_dev, st.st_ino, st.st_nlink, st.st_size);
                }
            } else {
                file_list_push(fl, full, 0, 0, 1, -1);
            }
            continue;
        }
#endif
        struct stat st;
        if (lstat(full, &st) != 0) continue;
        if (S_ISLNK(st.st_mode)) continue;
        if (S_ISDIR(st.st_mode)) {
            walk_dir(full, 0, list_mode, fl);
        } else if (S_ISREG(st.st_mode)) {
            file_list_push(fl, full, st.st_dev, st.st_ino, st.st_nlink, st.st_size);
        }
    }
    closedir(d);
}

#define MAX_SAMPLES 25

typedef struct {
    int checked;
    uint64_t arm64e_headers;
    uint64_t auth_fixups;
    uint64_t opcodes;
    uint64_t breakdown[CAT_COUNT];
    char *samples[8];
    int nsamples;
} ThinRes;

static void thin_add_sample(ThinRes *res, const char *msg) {
    if (res->nsamples < 8) {
        res->samples[res->nsamples++] = strdup(msg);
    }
}

static void verify_thin_macho(const uint8_t *raw, size_t len, const char *label, ThinRes *res) {
    if (len < 32u) return;
    uint32_t magic = rd_u32(raw);
    uint32_t cputype = rd_u32(raw + 4u);
    if (magic != MH_MAGIC_64 || cputype != CPU_TYPE_ARM64) return;

    res->checked = 1;
    uint32_t cpusub = rd_u32(raw + 8u);
    uint32_t ncmds = rd_u32(raw + 16u);
    uint32_t sizeofcmds = rd_u32(raw + 20u);
    char msg[512];

    if ((cpusub & 0xFFu) == 2u) {
        res->arm64e_headers++;
        snprintf(msg, sizeof(msg), "%s: arm64e cpusubtype=%#x", label, cpusub);
        thin_add_sample(res, msg);
    }

    if (32u + (size_t)sizeofcmds > len) {
        res->arm64e_headers++;
        snprintf(msg, sizeof(msg), "%s: truncated load commands", label);
        thin_add_sample(res, msg);
        return;
    }

    typedef struct { size_t off; size_t sz; } Span;
    Span stack_spans[32];
    Span *code_spans = stack_spans;
    size_t n_spans = 0, cap_spans = 32;

    uint32_t fix_off = 0, fix_sz = 0;
    uint32_t dic_off = 0, dic_sz = 0;

    size_t cur = 32u;
    size_t lim = 32u + (size_t)sizeofcmds;
    for (uint32_t i = 0; i < ncmds; i++) {
        if (cur + 8u > lim) break;
        uint32_t cmd = rd_u32(raw + cur);
        uint32_t cmdsize = rd_u32(raw + cur + 4u);
        if (cmdsize < 8u || cur + (size_t)cmdsize > lim) break;

        if (cmd == LC_SEGMENT_64 && cmdsize >= 72u) {
            uint32_t nsects = rd_u32(raw + cur + 64u);
            size_t sc = cur + 72u;
            for (uint32_t si = 0; si < nsects; si++) {
                if (sc + 80u > cur + (size_t)cmdsize) break;
                uint64_t s_sz = rd_u64(raw + sc + 40u);
                uint32_t s_off = rd_u32(raw + sc + 48u);
                if (s_sz > 0u && (uint64_t)s_off + s_sz <= len && is_code_section(raw, len, cur, sc)) {
                    if (n_spans == cap_spans) {
                        size_t ncap = cap_spans * 2u;
                        Span *ns = malloc(ncap * sizeof(Span));
                        if (!ns) { fprintf(stderr, "[FATAL] OOM spans\n"); exit(2); }
                        memcpy(ns, code_spans, n_spans * sizeof(Span));
                        if (code_spans != stack_spans) free(code_spans);
                        code_spans = ns;
                        cap_spans = ncap;
                    }
                    code_spans[n_spans].off = (size_t)s_off;
                    code_spans[n_spans].sz = (size_t)s_sz;
                    n_spans++;
                }
                sc += 80u;
            }
        } else if (cmd == LC_DYLD_CHAINED_FIXUPS && cmdsize >= 16u) {
            fix_off = rd_u32(raw + cur + 8u);
            fix_sz = rd_u32(raw + cur + 12u);
        } else if (cmd == LC_DATA_IN_CODE && cmdsize >= 16u) {
            dic_off = rd_u32(raw + cur + 8u);
            dic_sz = rd_u32(raw + cur + 12u);
        }
        cur += (size_t)cmdsize;
    }

    if (fix_sz >= 8u && (uint64_t)fix_off + (uint64_t)fix_sz <= len) {
        uint32_t starts_rel = rd_u32(raw + fix_off + 4u);
        uint64_t ib = (uint64_t)fix_off + (uint64_t)starts_rel;
        if (ib + 4u <= len) {
            uint32_t seg_cnt = rd_u32(raw + ib);
            for (uint32_t si = 0; si < seg_cnt; si++) {
                if (ib + 4u + (uint64_t)(si + 1u) * 4u > len) break;
                uint32_t rel = rd_u32(raw + ib + 4u + (size_t)si * 4u);
                if (rel && ib + (uint64_t)rel + 8u <= len) {
                    uint16_t fmt = rd_u16(raw + ib + rel + 6u);
                    if (fmt == 1u || fmt == 7u || fmt == 9u || fmt == 12u || fmt == 14u) {
                        res->auth_fixups++;
                        snprintf(msg, sizeof(msg), "%s: arm64e chained ptr_format=%u in seg %u", label, fmt, si);
                        thin_add_sample(res, msg);
                    }
                }
            }
        }
    }

    RangeU32 *skip_ranges = NULL;
    size_t n_skip = 0;
    if (dic_sz >= 8u && (uint64_t)dic_off + (uint64_t)dic_sz <= len) {
        size_t max_r = dic_sz / 8u;
        skip_ranges = malloc(max_r * sizeof(RangeU32));
        if (skip_ranges) {
            for (size_t pos = dic_off; pos + 8u <= (size_t)dic_off + (size_t)dic_sz; pos += 8u) {
                uint32_t r_off = rd_u32(raw + pos);
                uint16_t r_len = rd_u16(raw + pos + 4u);
                if (r_len > 0u) {
                    skip_ranges[n_skip].s0 = r_off;
                    skip_ranges[n_skip].s1 = r_off + (uint32_t)r_len;
                    n_skip++;
                }
            }
            if (n_skip > 1u) qsort(skip_ranges, n_skip, sizeof(RangeU32), cmp_range_u32);
        }
    }

    for (size_t si = 0; si < n_spans; si++) {
        size_t s_off = code_spans[si].off;
        size_t s_sz = code_spans[si].sz;
        if (s_sz < 4u) continue;
        size_t end = s_off + s_sz - 3u;
        for (size_t off = s_off; off < end; off += 4u) {
            uint32_t w = rd_u32(raw + off);
            if (!is_t8010_unsupported_26(w)) continue;
            if (n_skip && in_ranges_u32((uint32_t)off, skip_ranges, n_skip)) continue;
            if (!is_in_data_in_code_window(raw, off, s_off, s_off + s_sz)) {
                int cat = classify_unsupported(w);
                res->opcodes++;
                if (cat > 0 && cat < CAT_COUNT) res->breakdown[cat]++;
                snprintf(msg, sizeof(msg), "%s: unsupported %s opcode %#x @ %#zx",
                         label, CAT_NAMES[cat], w, off);
                thin_add_sample(res, msg);
            }
        }
    }

    free(skip_ranges);
    if (code_spans != stack_spans) free(code_spans);
}

typedef struct {
    const FileList *fl;
    int list_mode;
    int include_dsc;
    size_t next_idx;
    pthread_mutex_t mu;

    /* Verify aggregates */
    uint64_t macho_checked;
    uint64_t arm64e_headers;
    uint64_t auth_fixups;
    uint64_t opcodes;
    uint64_t breakdown[CAT_COUNT];
    char *samples[MAX_SAMPLES];
    int nsamples;

    /* DSC paths collected during verify */
    char **dsc_paths;
    size_t dsc_len;
    size_t dsc_cap;

    /* List-arm64e aggregates */
    uint64_t already_arm64;
    uint64_t skipped;
    size_t *arm64e_indices;
    size_t arm64e_len;
    size_t arm64e_cap;
} WorkCtx;

static void ctx_push_dsc(WorkCtx *ctx, const char *path) {
    if (ctx->dsc_len == ctx->dsc_cap) {
        size_t ncap = ctx->dsc_cap ? ctx->dsc_cap * 2u : 128u;
        char **np = realloc(ctx->dsc_paths, ncap * sizeof(char *));
        if (!np) { fprintf(stderr, "[FATAL] OOM dsc_paths\n"); exit(2); }
        ctx->dsc_paths = np;
        ctx->dsc_cap = ncap;
    }
    ctx->dsc_paths[ctx->dsc_len++] = strdup(path);
}

static void ctx_push_arm64e(WorkCtx *ctx, size_t idx) {
    if (ctx->arm64e_len == ctx->arm64e_cap) {
        size_t ncap = ctx->arm64e_cap ? ctx->arm64e_cap * 2u : 4096u;
        size_t *ni = realloc(ctx->arm64e_indices, ncap * sizeof(size_t));
        if (!ni) { fprintf(stderr, "[FATAL] OOM arm64e_indices\n"); exit(2); }
        ctx->arm64e_indices = ni;
        ctx->arm64e_cap = ncap;
    }
    ctx->arm64e_indices[ctx->arm64e_len++] = idx;
}

static void process_verify_item(WorkCtx *ctx, const char *path) {
    int fd = open(path, O_RDONLY);
    if (fd < 0) return;

    uint8_t hdr[32];
    ssize_t nr = read(fd, hdr, sizeof(hdr));
    if (nr < 32) {
        close(fd);
        return;
    }
    if (memcmp(hdr, "dyld_v1", 7) == 0) {
        close(fd);
        if (ctx->include_dsc) {
            pthread_mutex_lock(&ctx->mu);
            ctx_push_dsc(ctx, path);
            pthread_mutex_unlock(&ctx->mu);
        }
        return;
    }

    uint32_t m_le = rd_u32(hdr);
    uint32_t m_be = rd_be32(hdr);
    int is_thin = (m_le == MH_MAGIC_64 && rd_u32(hdr + 4u) == CPU_TYPE_ARM64);
    int is_fat = (m_be == 0xCAFEBABEu || m_be == 0xCAFEBABFu);
    if (!is_thin && !is_fat) {
        close(fd);
        return;
    }

    struct stat st;
    if (fstat(fd, &st) != 0 || st.st_size < 32) {
        close(fd);
        return;
    }
    size_t fsz = (size_t)st.st_size;
    uint8_t *map = mmap(NULL, fsz, PROT_READ, MAP_PRIVATE, fd, 0);
    close(fd);
    if (map == MAP_FAILED) return;

    ThinRes tr;
    memset(&tr, 0, sizeof(tr));
    if (is_thin) {
        verify_thin_macho(map, fsz, path, &tr);
    } else {
        uint32_t nfat = rd_be32(map + 4u);
        int is64 = (m_be == 0xCAFEBABFu);
        size_t ent_sz = is64 ? 32u : 20u;
        if (nfat <= 64u && 8u + (size_t)nfat * ent_sz <= fsz) {
            for (uint32_t i = 0; i < nfat; i++) {
                size_t eo = 8u + (size_t)i * ent_sz;
                uint32_t ct = rd_be32(map + eo);
                uint64_t off, sz;
                if (is64) {
                    off = rd_be64(map + eo + 8u);
                    sz = rd_be64(map + eo + 16u);
                } else {
                    off = rd_be32(map + eo + 8u);
                    sz = rd_be32(map + eo + 12u);
                }
                if (ct == CPU_TYPE_ARM64 && off + sz <= fsz && sz >= 32u) {
                    char slabel[PATH_MAX + 32];
                    snprintf(slabel, sizeof(slabel), "%s[slice %u]", path, i);
                    verify_thin_macho(map + off, (size_t)sz, slabel, &tr);
                }
            }
        }
    }
    munmap(map, fsz);

    if (tr.checked) {
        pthread_mutex_lock(&ctx->mu);
        ctx->macho_checked++;
        ctx->arm64e_headers += tr.arm64e_headers;
        ctx->auth_fixups += tr.auth_fixups;
        ctx->opcodes += tr.opcodes;
        for (int c = 1; c < CAT_COUNT; c++) ctx->breakdown[c] += tr.breakdown[c];
        for (int s = 0; s < tr.nsamples; s++) {
            if (ctx->nsamples < MAX_SAMPLES) {
                ctx->samples[ctx->nsamples++] = tr.samples[s];
            } else {
                free(tr.samples[s]);
            }
        }
        pthread_mutex_unlock(&ctx->mu);
    } else {
        for (int s = 0; s < tr.nsamples; s++) free(tr.samples[s]);
    }
}

static int classify_item_list_mode(const FileItem *it) {
    /* 0 = skipped, 1 = already_arm64, 2 = arm64e */
    if (it->size >= 0 && it->size < 32) return 0;
    int fd = open(it->path, O_RDONLY);
    if (fd < 0) return 0;
    uint8_t hdr[64];
    ssize_t nr = read(fd, hdr, sizeof(hdr));
    if (nr < 32) {
        close(fd);
        return 0;
    }
    if (memcmp(hdr, "dyld_v1", 7) == 0) {
        close(fd);
        return 0;
    }
    uint32_t m_le = rd_u32(hdr);
    if (m_le == MH_MAGIC_64) {
        close(fd);
        if (rd_u32(hdr + 4u) != CPU_TYPE_ARM64) return 0;
        return ((rd_u32(hdr + 8u) & 0xFFu) == 2u) ? 2 : 1;
    }
    uint32_t m_be = rd_be32(hdr);
    if (m_be == 0xCAFEBABEu || m_be == 0xCAFEBABFu) {
        struct stat st;
        size_t fsz = (it->size >= 0) ? (size_t)it->size : 0u;
        if (fsz == 0u && fstat(fd, &st) == 0) fsz = (size_t)st.st_size;
        uint32_t nfat = rd_be32(hdr + 4u);
        int is64 = (m_be == 0xCAFEBABFu);
        size_t ent_sz = is64 ? 32u : 20u;
        int found = 0;
        if (nfat > 0u && nfat <= 64u && 8u + (size_t)nfat * ent_sz <= fsz) {
            size_t need = 8u + (size_t)nfat * ent_sz;
            uint8_t stack_buf[8 + 64 * 32];
            const uint8_t *fbuf = hdr;
            if (need > (size_t)nr) {
                if (pread(fd, stack_buf, need, 0) == (ssize_t)need) {
                    fbuf = stack_buf;
                } else {
                    fbuf = NULL;
                }
            }
            if (fbuf) {
                for (uint32_t i = 0; i < nfat; i++) {
                    size_t eo = 8u + (size_t)i * ent_sz;
                    uint32_t ct = rd_be32(fbuf + eo);
                    uint64_t off, sz;
                    if (is64) {
                        off = rd_be64(fbuf + eo + 8u);
                        sz = rd_be64(fbuf + eo + 16u);
                    } else {
                        off = rd_be32(fbuf + eo + 8u);
                        sz = rd_be32(fbuf + eo + 12u);
                    }
                    if (ct == CPU_TYPE_ARM64 && off + sz <= fsz) {
                        found = 1;
                        break;
                    }
                }
            }
        }
        close(fd);
        return found ? 2 : 0;
    }
    close(fd);
    return 0;
}

static void *worker_fn(void *arg) {
    WorkCtx *ctx = (WorkCtx *)arg;
    const size_t BATCH = 64u;
    for (;;) {
        pthread_mutex_lock(&ctx->mu);
        size_t start = ctx->next_idx;
        if (start >= ctx->fl->len) {
            pthread_mutex_unlock(&ctx->mu);
            break;
        }
        size_t end = start + BATCH;
        if (end > ctx->fl->len) end = ctx->fl->len;
        ctx->next_idx = end;
        pthread_mutex_unlock(&ctx->mu);

        if (ctx->list_mode) {
            uint64_t loc_arm64 = 0, loc_skip = 0;
            size_t loc_idx[64];
            size_t loc_n = 0;
            for (size_t i = start; i < end; i++) {
                int cls = classify_item_list_mode(&ctx->fl->items[i]);
                if (cls == 1) loc_arm64++;
                else if (cls == 2) loc_idx[loc_n++] = i;
                else loc_skip++;
            }
            pthread_mutex_lock(&ctx->mu);
            ctx->already_arm64 += loc_arm64;
            ctx->skipped += loc_skip;
            for (size_t k = 0; k < loc_n; k++) ctx_push_arm64e(ctx, loc_idx[k]);
            pthread_mutex_unlock(&ctx->mu);
        } else {
            for (size_t i = start; i < end; i++) {
                process_verify_item(ctx, ctx->fl->items[i].path);
            }
        }
    }
    return NULL;
}

static void json_write_str(FILE *fp, const char *s) {
    fputc('"', fp);
    for (const unsigned char *p = (const unsigned char *)s; *p; p++) {
        switch (*p) {
            case '"':  fputs("\\\"", fp); break;
            case '\\': fputs("\\\\", fp); break;
            case '\b': fputs("\\b", fp); break;
            case '\f': fputs("\\f", fp); break;
            case '\n': fputs("\\n", fp); break;
            case '\r': fputs("\\r", fp); break;
            case '\t': fputs("\\t", fp); break;
            default:
                if (*p < 0x20u) fprintf(fp, "\\u%04x", (unsigned)*p);
                else fputc((int)*p, fp);
        }
    }
    fputc('"', fp);
}

typedef struct {
    dev_t dev;
    ino_t ino;
} DevIno;

static int cmp_dev_ino(const void *a, const void *b) {
    const DevIno *da = (const DevIno *)a;
    const DevIno *db = (const DevIno *)b;
    if (da->dev != db->dev) return (da->dev > db->dev) - (da->dev < db->dev);
    return (da->ino > db->ino) - (da->ino < db->ino);
}

static int has_dup_inode(const DevIno *sorted, size_t n, dev_t dev, ino_t ino) {
    size_t lo = 0, hi = n;
    while (lo < hi) {
        size_t mid = lo + (hi - lo) / 2u;
        if (sorted[mid].dev < dev || (sorted[mid].dev == dev && sorted[mid].ino < ino)) {
            lo = mid + 1u;
        } else {
            hi = mid;
        }
    }
    if (lo < n && sorted[lo].dev == dev && sorted[lo].ino == ino) {
        if (lo + 1u < n && sorted[lo + 1u].dev == dev && sorted[lo + 1u].ino == ino) return 1;
    }
    return 0;
}

static int cmp_size_t(const void *a, const void *b) {
    size_t sa = *(const size_t *)a, sb = *(const size_t *)b;
    return (sa > sb) - (sa < sb);
}

static int cmp_cstr_ptr(const void *a, const void *b) {
    const char *sa = *(const char *const *)a;
    const char *sb = *(const char *const *)b;
    return strcmp(sa, sb);
}

int main(int argc, char **argv) {
    int threads = 0;
    int list_mode = 0;
    int include_dsc = 1;
    const char *report_path = NULL;
    const char **targets = calloc((size_t)argc, sizeof(char *));
    int ntargets = 0;

    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--list-arm64e") == 0) list_mode = 1;
        else if (strcmp(argv[i], "--threads") == 0 && i + 1 < argc) threads = atoi(argv[++i]);
        else if (strcmp(argv[i], "--include-dsc") == 0 && i + 1 < argc) include_dsc = atoi(argv[++i]);
        else if (strcmp(argv[i], "--report") == 0 && i + 1 < argc) report_path = argv[++i];
        else if (argv[i][0] == '-') {
            fprintf(stderr, "Usage: %s [--list-arm64e] [--threads N] [--include-dsc 0|1] [--report json] <target...>\n", argv[0]);
            free(targets);
            return 2;
        } else {
            targets[ntargets++] = argv[i];
        }
    }
    if (ntargets == 0) {
        fprintf(stderr, "No targets specified\n");
        free(targets);
        return 2;
    }

    if (threads <= 0) {
        long ncpu = sysconf(_SC_NPROCESSORS_ONLN);
        threads = (ncpu > 0) ? (int)ncpu : 4;
        if (threads > 16) threads = 16;
    }

    FileList fl;
    memset(&fl, 0, sizeof(fl));

    for (int i = 0; i < ntargets; i++) {
        struct stat st;
        if (lstat(targets[i], &st) != 0) {
            fprintf(stderr, "Target does not exist: %s\n", targets[i]);
            return 2;
        }
        if (S_ISDIR(st.st_mode)) {
            walk_dir(targets[i], 1, list_mode, &fl);
        } else if (S_ISREG(st.st_mode)) {
            file_list_push(&fl, targets[i], st.st_dev, st.st_ino, st.st_nlink, st.st_size);
        }
    }

    WorkCtx ctx;
    memset(&ctx, 0, sizeof(ctx));
    ctx.fl = &fl;
    ctx.list_mode = list_mode;
    ctx.include_dsc = include_dsc;
    pthread_mutex_init(&ctx.mu, NULL);

    if (fl.len > 0) {
        if (threads == 1 || fl.len <= 64u) {
            worker_fn(&ctx);
        } else {
            pthread_t *tids = calloc((size_t)threads, sizeof(pthread_t));
            for (int t = 0; t < threads; t++) pthread_create(&tids[t], NULL, worker_fn, &ctx);
            for (int t = 0; t < threads; t++) pthread_join(tids[t], NULL);
            free(tids);
        }
    }
    pthread_mutex_destroy(&ctx.mu);

    FILE *out = stdout;
    if (report_path) {
        out = fopen(report_path, "w");
        if (!out) {
            fprintf(stderr, "Cannot open report %s: %s\n", report_path, strerror(errno));
            return 2;
        }
    }

    if (list_mode) {
        DevIno *dis = NULL;
        if (fl.len > 0) {
            dis = malloc(fl.len * sizeof(DevIno));
            for (size_t i = 0; i < fl.len; i++) {
                dis[i].dev = fl.items[i].dev;
                dis[i].ino = fl.items[i].ino;
            }
            qsort(dis, fl.len, sizeof(DevIno), cmp_dev_ino);
        }
        if (ctx.arm64e_len > 1u) {
            qsort(ctx.arm64e_indices, ctx.arm64e_len, sizeof(size_t), cmp_size_t);
        }
        fprintf(out, "{\"total\":%zu,\"already_arm64\":%" PRIu64 ",\"skipped\":%" PRIu64 ",\"arm64e\":[",
                fl.len, ctx.already_arm64, ctx.skipped);
        for (size_t i = 0; i < ctx.arm64e_len; i++) {
            const FileItem *it = &fl.items[ctx.arm64e_indices[i]];
            int is_hl = (it->nlink > 1) || (dis && has_dup_inode(dis, fl.len, it->dev, it->ino));
            if (i > 0) fputc(',', out);
            fputc('[', out);
            json_write_str(out, it->path);
            fprintf(out, ",%s]", is_hl ? "true" : "false");
        }
        fprintf(out, "]}\n");
        free(dis);
    } else {
        if (ctx.dsc_len > 1u) qsort(ctx.dsc_paths, ctx.dsc_len, sizeof(char *), cmp_cstr_ptr);
        fprintf(out, "{\n");
        fprintf(out, "  \"files_scanned\": %zu,\n", fl.len);
        fprintf(out, "  \"macho_checked\": %" PRIu64 ",\n", ctx.macho_checked);
        fprintf(out, "  \"arm64e_header_violations\": %" PRIu64 ",\n", ctx.arm64e_headers);
        fprintf(out, "  \"auth_fixup_violations\": %" PRIu64 ",\n", ctx.auth_fixups);
        fprintf(out, "  \"opcode_violations\": %" PRIu64 ",\n", ctx.opcodes);
        fprintf(out, "  \"opcode_violation_breakdown\": {");
        int first = 1;
        for (int c = 1; c < CAT_COUNT; c++) {
            if (ctx.breakdown[c] > 0) {
                if (!first) fputs(", ", out);
                fprintf(out, "\"%s\": %" PRIu64, CAT_NAMES[c], ctx.breakdown[c]);
                first = 0;
            }
        }
        fprintf(out, "},\n");
        fprintf(out, "  \"sample_violations\": [");
        for (int s = 0; s < ctx.nsamples; s++) {
            if (s > 0) fputs(", ", out);
            json_write_str(out, ctx.samples[s]);
        }
        fprintf(out, "],\n");
        fprintf(out, "  \"dsc_files\": [");
        for (size_t d = 0; d < ctx.dsc_len; d++) {
            if (d > 0) fputs(", ", out);
            json_write_str(out, ctx.dsc_paths[d]);
        }
        fprintf(out, "]\n}\n");
    }

    if (report_path && out) fclose(out);

    int rc = 0;
    if (!list_mode && (ctx.arm64e_headers || ctx.auth_fixups || ctx.opcodes)) rc = 1;

    for (size_t i = 0; i < fl.len; i++) free(fl.items[i].path);
    free(fl.items);
    for (int s = 0; s < ctx.nsamples; s++) free(ctx.samples[s]);
    for (size_t d = 0; d < ctx.dsc_len; d++) free(ctx.dsc_paths[d]);
    free(ctx.dsc_paths);
    free(ctx.arm64e_indices);
    free(targets);
    return rc;
}

#endif /* YGR_ARM64_SHARED_LIB */

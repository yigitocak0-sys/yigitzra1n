#include <dlfcn.h>
#include <fcntl.h>
#include <libkern/OSCacheControl.h>
#include <mach-o/dyld.h>
#include <mach-o/loader.h>
#include <mach/mach.h>
#include <os/log.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/sysctl.h>
#include <sys/time.h>
#include <syslog.h>
#include <time.h>
#include <unistd.h>

extern kern_return_t mach_vm_protect(vm_map_t, mach_vm_address_t, mach_vm_size_t, boolean_t, vm_prot_t);

#define YGR_CELL_DIR_PRIMARY  "/usr/share/yigitzra1n/cellular"
#define YGR_CELL_DIR_FALLBACK "/usr/share/yigitzra1n/cellular_legacy"
#define YGR_CC_GUARD_PATH     "/tmp/yigitzra1n_commcenter_guard.bin"
#define YGR_CC_GUARD_MAGIC    0x59474331u
#define YGR_CC_GUARD_MAX      4u
#define YGR_CC_GUARD_WIN_SEC  120LL
#define YGR_UTF8              0x08000100u

struct ygr_cc_guard_rec {
    uint32_t magic;
    uint32_t strikes;
    int64_t boot_sec;
    int64_t last_ts;
};

typedef void *(*ygr_cf_make_t)(void *, const char *, unsigned);
typedef void (*ygr_cf_rel_t)(const void *);
typedef int (*ygr_cf_cstr_t)(const void *, char *, long, unsigned);
typedef void *(*ygr_str_set_t)(void *, const char *);

typedef struct {
    ygr_cf_make_t cf_make;
    ygr_cf_rel_t cf_rel;
    ygr_cf_cstr_t cf_cstr;
    ygr_str_set_t str_set;
} ygr_syms_t;

typedef struct {
    const struct mach_header_64 *mh;
    intptr_t slide;
    const uint8_t *text_ptr;
    size_t text_len;
} ygr_img_t;

typedef struct {
    void **ver_cf;
    void **file_cf;
    void *dir_str;
    uint8_t *kind_ptr;
} ygr_pri_out_t;

typedef struct {
    uint64_t a;
    uint64_t b;
    uint64_t c;
} ygr_cpp_str_t;

typedef struct {
    uint32_t *addr;
    uint32_t orig[4];
    size_t nwords;
    bool active;
} ygr_patch_backup_t;

static ygr_syms_t g_syms;
static char g_board_short[24];
static const char *g_target_radio = NULL;
static bool g_kcd_done = false;
static void (*g_vec_push_fn)(void *, void *) = NULL;
static os_log_t g_cell_log = NULL;

static int (*g_orig_set_hw)(const char *) = NULL;
static int (*g_orig_parse_hw)(const char *, void *) = NULL;
static int (*g_orig_pri)(ygr_pri_out_t *, void *, void *, uint64_t, void *, void *) = NULL;
static int (*g_orig_gri)(void *, void *, void *, int, int, void *) = NULL;
static ygr_cpp_str_t (*g_orig_lnk1)(int, int) = NULL;
static ygr_cpp_str_t (*g_orig_lnk2)(int, int) = NULL;

static void cell_status_note(const char *msg, long val) {
    if (!g_cell_log) g_cell_log = os_log_create("com.yigitzra1n.cellular", "ios26");
    if (g_cell_log) {
        os_log_with_type(g_cell_log, OS_LOG_TYPE_DEFAULT, "%{public}s (%ld)", msg, val);
    }
    syslog(LOG_NOTICE, "libygr_cellular_26: %s (%ld)", msg, val);
}

static void cell_log_warn(const char *msg, const char *a, const char *b) {
    if (!g_cell_log) g_cell_log = os_log_create("com.yigitzra1n.cellular", "bundle");
    if (g_cell_log) {
        os_log_with_type(g_cell_log, OS_LOG_TYPE_ERROR, "%{public}s path=%{public}s fallback=%{public}s",
                         msg, a ? a : "", b ? b : "");
    }
    syslog(LOG_WARNING, "libygr_cellular_26: %s path=%s fallback=%s", msg, a ? a : "", b ? b : "");
}

static void cell_log_info(const char *msg, const char *a, const char *b) {
    if (!g_cell_log) g_cell_log = os_log_create("com.yigitzra1n.cellular", "bundle");
    if (g_cell_log) {
        os_log_with_type(g_cell_log, OS_LOG_TYPE_DEFAULT, "%{public}s src=%{public}s resolved=%{public}s",
                         msg, a ? a : "", b ? b : "");
    }
}

static int64_t query_boot_epoch(void) {
    struct timeval tv = {0, 0};
    size_t sz = sizeof(tv);
    if (sysctlbyname("kern.boottime", &tv, &sz, NULL, 0) != 0) return 0;
    return (int64_t)tv.tv_sec;
}

static bool init_guard_and_check_allowed(void) {
    if (access("/var/yigitzra1n/cellular_off", F_OK) == 0) {
        cell_status_note("disabled via manual switch", 0);
        return false;
    }

    int64_t boot_sec = query_boot_epoch();
    int64_t now_sec = (int64_t)time(NULL);
    if (boot_sec <= 0 || now_sec <= 0) {
        cell_status_note("clock unavailable, skipping crash guard", 0);
        return true;
    }

    struct ygr_cc_guard_rec rec;
    memset(&rec, 0, sizeof(rec));
    bool have_prev = false;

    int rfd = open(YGR_CC_GUARD_PATH, O_RDONLY | O_NOFOLLOW);
    if (rfd >= 0) {
        ssize_t n = read(rfd, &rec, sizeof(rec));
        close(rfd);
        if (n == (ssize_t)sizeof(rec) && rec.magic == YGR_CC_GUARD_MAGIC) {
            have_prev = true;
        }
    }

    if (!have_prev || rec.boot_sec != boot_sec) {
        rec.magic = YGR_CC_GUARD_MAGIC;
        rec.strikes = 1u;
        rec.boot_sec = boot_sec;
        rec.last_ts = now_sec;
    } else if (now_sec >= rec.last_ts && (now_sec - rec.last_ts) <= YGR_CC_GUARD_WIN_SEC) {
        rec.strikes++;
        rec.last_ts = now_sec;
    } else {
        rec.strikes = 1u;
        rec.last_ts = now_sec;
    }

    int wfd = open(YGR_CC_GUARD_PATH, O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW, 0600);
    if (wfd >= 0) {
        (void)write(wfd, &rec, sizeof(rec));
        (void)fsync(wfd);
        close(wfd);
    } else {
        cell_status_note("unable to write guard record, allowing boot", (long)rec.strikes);
        return true;
    }

    if (rec.strikes > YGR_CC_GUARD_MAX) {
        cell_status_note("tripped safe-off after rapid same-boot restarts", (long)rec.strikes);
        return false;
    }
    return true;
}

static void strip_trailing_slashes(char *buf) {
    size_t len = strlen(buf);
    while (len > 1 && buf[len - 1] == '/') {
        buf[--len] = '\0';
    }
}

static void ensure_syms(void) {
    if (!g_syms.cf_make) g_syms.cf_make = (ygr_cf_make_t)dlsym(RTLD_DEFAULT, "CFStringCreateWithCString");
    if (!g_syms.cf_rel) g_syms.cf_rel = (ygr_cf_rel_t)dlsym(RTLD_DEFAULT, "CFRelease");
    if (!g_syms.cf_cstr) g_syms.cf_cstr = (ygr_cf_cstr_t)dlsym(RTLD_DEFAULT, "CFStringGetCString");
    if (!g_syms.str_set) g_syms.str_set = (ygr_str_set_t)dlsym(RTLD_DEFAULT, "_ZNSt3__112basic_stringIcNS_11char_traitsIcEENS_9allocatorIcEEE6assignEPKc");
}

static bool find_image_info(const char *suffix, ygr_img_t *out) {
    memset(out, 0, sizeof(*out));
    size_t slen = strlen(suffix);
    uint32_t cnt = _dyld_image_count();
    for (uint32_t i = 0; i < cnt; i++) {
        const char *name = _dyld_get_image_name(i);
        if (!name) continue;
        size_t nlen = strlen(name);
        if (nlen < slen || strcmp(name + nlen - slen, suffix) != 0) continue;
        const struct mach_header_64 *mh = (const struct mach_header_64 *)_dyld_get_image_header(i);
        if (!mh || mh->magic != MH_MAGIC_64) return false;
        intptr_t slide = _dyld_get_image_vmaddr_slide(i);
        out->mh = mh;
        out->slide = slide;
        const uint8_t *p = (const uint8_t *)(mh + 1);
        for (uint32_t c = 0; c < mh->ncmds; c++) {
            const struct load_command *lc = (const struct load_command *)p;
            if (lc->cmd == LC_SEGMENT_64) {
                const struct segment_command_64 *sg = (const struct segment_command_64 *)lc;
                if (strncmp(sg->segname, "__TEXT", 16) == 0) {
                    const struct section_64 *sc = (const struct section_64 *)(sg + 1);
                    for (uint32_t s = 0; s < sg->nsects; s++) {
                        if (strncmp(sc[s].sectname, "__text", 16) == 0) {
                            out->text_ptr = (const uint8_t *)((uintptr_t)sc[s].addr + (uintptr_t)slide);
                            out->text_len = (size_t)sc[s].size;
                            return true;
                        }
                    }
                }
            }
            p += lc->cmdsize;
        }
        return true;
    }
    return false;
}

static inline bool is_pac_or_nop_prologue(uint32_t w) {
    return w == 0xd503237fu || w == 0xd503233fu || w == 0xd503201fu;
}

static uint32_t *scan_u32_pattern(const uint8_t *base, size_t len, const uint32_t *pat, size_t nwords) {
    if (!base || len < nwords * 4) return NULL;
    const uint32_t *w = (const uint32_t *)base;
    size_t total = len / 4;
    uint32_t *hit = NULL;
    for (size_t i = 0; i + nwords <= total; i++) {
        bool eq = true;
        for (size_t k = 0; k < nwords; k++) {
            if (w[i + k] != pat[k]) {
                eq = false;
                break;
            }
        }
        if (eq) {
            if (hit) return NULL;
            hit = (uint32_t *)&w[i];
        }
    }
    return hit;
}

static uint32_t *resolve_cc_fn(const ygr_img_t *cc, size_t known_off, const uint32_t *body_pat, size_t body_n) {
    if (!cc || !cc->mh || !cc->text_ptr || body_n < 3) return NULL;
    const uint8_t *img_base = (const uint8_t *)cc->mh;
    const uint8_t *text_lo = cc->text_ptr;
    const uint8_t *text_hi = cc->text_ptr + cc->text_len;

    if (known_off > 0) {
        const uint8_t *cand = img_base + known_off;
        if (cand >= text_lo && cand + (body_n + 1) * 4 <= text_hi) {
            const uint32_t *cw = (const uint32_t *)cand;
            if (is_pac_or_nop_prologue(cw[0]) && memcmp(cw + 1, body_pat, body_n * 4) == 0) {
                return (uint32_t *)cand;
            }
            if (memcmp(cw, body_pat, body_n * 4) == 0) {
                return (uint32_t *)cand;
            }
        }
    }

    uint32_t *hit = scan_u32_pattern(cc->text_ptr, cc->text_len, body_pat, body_n);
    if (!hit) return NULL;
    if ((const uint8_t *)hit >= text_lo + 4 && is_pac_or_nop_prologue(*(hit - 1))) {
        return hit - 1;
    }
    return hit;
}

static bool insn_is_pc_rel(uint32_t op) {
    if ((op & 0x1f000000u) == 0x10000000u) return true;
    if ((op & 0x7c000000u) == 0x14000000u) return true;
    if ((op & 0x7e000000u) == 0x34000000u) return true;
    if ((op & 0x7e000000u) == 0x36000000u) return true;
    if ((op & 0xff000010u) == 0x54000000u) return true;
    if ((op & 0x3b000000u) == 0x18000000u) return true;
    return false;
}

static int patch_words(uint32_t *dst, const uint32_t *src, size_t cnt) {
    size_t bytes = cnt * sizeof(uint32_t);
    uint64_t lo = (uint64_t)dst & ~0x3fffULL;
    uint64_t hi = (((uint64_t)dst + bytes + 0x3fffULL) & ~0x3fffULL);
    if (mach_vm_protect(mach_task_self(), lo, hi - lo, 0, VM_PROT_READ | VM_PROT_WRITE | VM_PROT_COPY) != KERN_SUCCESS) {
        return -1;
    }
    memcpy(dst, src, bytes);
    if (mach_vm_protect(mach_task_self(), lo, hi - lo, 0, VM_PROT_READ | VM_PROT_EXECUTE) != KERN_SUCCESS) {
        return -1;
    }
    sys_icache_invalidate(dst, bytes);
    return 0;
}

static void encode_far_jump(uint32_t out[4], const void *target) {
    uint64_t va = (uint64_t)target;
    out[0] = 0x58000050u;
    out[1] = 0xd61f0200u;
    out[2] = (uint32_t)(va & 0xffffffffu);
    out[3] = (uint32_t)(va >> 32);
}

static int hook_function_tracked(uint32_t *fn, void *repl, void **orig_out, ygr_patch_backup_t *bk) {
    if (!fn) return -1;
    while ((fn[0] & 0xfc000000u) == 0x14000000u) {
        fn += ((int32_t)(fn[0] << 6)) >> 6;
    }
    for (int i = 0; i < 4; i++) {
        if (insn_is_pc_rel(fn[i])) return -1;
    }
    uint32_t *tramp = (uint32_t *)mmap(NULL, 0x4000, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON, -1, 0);
    if (tramp == MAP_FAILED) return -2;
    memcpy(tramp, fn, 16);
    encode_far_jump(tramp + 4, fn + 4);
    if (mprotect(tramp, 0x4000, PROT_READ | PROT_EXEC) != 0) {
        munmap(tramp, 0x4000);
        return -3;
    }
    sys_icache_invalidate(tramp, 32);

    if (bk) {
        bk->addr = fn;
        memcpy(bk->orig, fn, 16);
        bk->nwords = 4;
        bk->active = false;
    }

    uint32_t jmp[4];
    encode_far_jump(jmp, repl);
    int rc = patch_words(fn, jmp, 4);
    if (rc == 0) {
        *orig_out = tramp;
        if (bk) bk->active = true;
    } else {
        munmap(tramp, 0x4000);
    }
    return rc;
}

static void rollback_patches(ygr_patch_backup_t *list, size_t count) {
    for (size_t i = 0; i < count; i++) {
        if (list[i].active && list[i].addr && list[i].nwords > 0) {
            (void)patch_words(list[i].addr, list[i].orig, list[i].nwords);
            list[i].active = false;
        }
    }
}

static int replace_function(uint32_t *fn, void *repl) {
    if (!fn) return -1;
    uint32_t jmp[4];
    encode_far_jump(jmp, repl);
    return patch_words(fn, jmp, 4);
}

static uint64_t read_uleb(const uint8_t **cur, const uint8_t *end) {
    uint64_t val = 0;
    unsigned shift = 0;
    while (*cur < end) {
        uint8_t b = *(*cur)++;
        if (shift < 64) val |= (uint64_t)(b & 0x7fu) << shift;
        if ((b & 0x80u) == 0) break;
        shift += 7;
    }
    return val;
}

static bool probe_once_getter(uint32_t *code, uint64_t *slot_out, bool *wide_out) {
    if (!code) return false;
    if (is_pac_or_nop_prologue(code[0])) {
        code++;
    }
    if (code[0] != 0xa9be4ff4u || code[1] != 0xa9017bfdu) return false;
    if ((code[3] & 0x9f000000u) != 0x90000000u) return false;
    if (code[5] != 0x08dffd08u && code[5] != 0xc8dffd08u && code[5] != 0x38bfc108u) return false;
    if ((code[6] & 0x7f00001fu) != 0x36000008u || (code[7] & 0x9f000000u) != 0x90000000u) return false;

    uint32_t ldr = code[8];
    if ((ldr & 0xffc0001fu) == 0xb9400000u) *wide_out = true;
    else if ((ldr & 0xffc0001fu) == 0x39400000u) *wide_out = false;
    else return false;

    uint32_t adrp = code[7];
    int64_t rel = ((int64_t)((((adrp >> 5) & 0x7ffffu) << 2) | ((adrp >> 29) & 3u)) << 43) >> 31;
    uint64_t page = ((uint64_t)&code[7]) & ~0xfffULL;
    uint64_t off = ((ldr >> 10) & 0xfffu) * (*wide_out ? 4ULL : 1ULL);
    *slot_out = page + (uint64_t)rel + off;
    return true;
}

static void invoke_if_getter(uint32_t *fn) {
    uint64_t slot = 0;
    bool wide = false;
    if (probe_once_getter(fn, &slot, &wide)) {
        (void)((int (*)(void))fn)();
    }
}

static void set_cap_override(void *lib_tc, const char *sym, int val) {
    uint32_t *fn = (uint32_t *)dlsym(lib_tc, sym);
    uint64_t slot = 0;
    bool wide = false;
    if (!probe_once_getter(fn, &slot, &wide)) return;
    (void)((int (*)(void))fn)();
    if (wide) *(volatile int *)slot = val;
    else *(volatile uint8_t *)slot = (uint8_t)val;
}

static void zero_if_getter(uint32_t *fn) {
    uint64_t slot = 0;
    bool wide = false;
    if (!probe_once_getter(fn, &slot, &wide)) return;
    (void)((int (*)(void))fn)();
    if (wide) *(volatile int *)slot = 0;
    else *(volatile uint8_t *)slot = 0;
}

typedef struct {
    const uint8_t *trie;
    const uint8_t *trie_end;
    uintptr_t img_base;
    const char *want_prefix;
    size_t want_len;
    bool zero_5g;
    char name_buf[256];
} ygr_trie_ctx_t;

static void walk_trie_node(ygr_trie_ctx_t *ctx, size_t off, size_t depth) {
    if (off >= (size_t)(ctx->trie_end - ctx->trie)) return;
    const uint8_t *p = ctx->trie + off;
    uint64_t term_sz = read_uleb(&p, ctx->trie_end);
    if (p + term_sz > ctx->trie_end) return;

    if (term_sz > 0 && depth >= ctx->want_len + 2) {
        if (memcmp(ctx->name_buf, ctx->want_prefix, ctx->want_len) == 0 &&
            ctx->name_buf[depth - 2] == 'E' && ctx->name_buf[depth - 1] == 'v') {
            ctx->name_buf[depth] = '\0';
            const uint8_t *tp = p;
            const uint8_t *tend = p + term_sz;
            uint64_t flags = read_uleb(&tp, tend);
            if ((flags & 0x18u) == 0) {
                uint64_t sym_off = read_uleb(&tp, tend);
                uint32_t *fn = (uint32_t *)(ctx->img_base + (uintptr_t)sym_off);
                if (ctx->zero_5g && (strstr(ctx->name_buf, "5G") != NULL || strstr(ctx->name_buf, "NR") != NULL)) {
                    zero_if_getter(fn);
                } else {
                    invoke_if_getter(fn);
                }
            }
        }
    }

    const uint8_t *ch = p + term_sz;
    if (ch >= ctx->trie_end) return;
    uint8_t nchildren = *ch++;
    for (uint8_t i = 0; i < nchildren && ch < ctx->trie_end; i++) {
        size_t pos = depth;
        bool match = true;
        while (ch < ctx->trie_end && *ch != '\0') {
            char c = (char)*ch++;
            if (pos + 1 < sizeof(ctx->name_buf)) {
                ctx->name_buf[pos] = c;
            } else {
                match = false;
            }
            if (pos < ctx->want_len && c != ctx->want_prefix[pos]) {
                match = false;
            }
            pos++;
        }
        if (ch >= ctx->trie_end) break;
        ch++;
        uint64_t next_off = read_uleb(&ch, ctx->trie_end);
        if (match && next_off > off && pos < sizeof(ctx->name_buf)) {
            ctx->name_buf[pos] = '\0';
            walk_trie_node(ctx, (size_t)next_off, pos);
        }
    }
}

static void prime_exported_prefix(const ygr_img_t *tc_img, const char *prefix, bool zero_5g) {
    if (!tc_img->mh) return;
    uint64_t le_vm = 0, le_foff = 0;
    uint32_t exp_off = 0, exp_sz = 0;
    const uint8_t *p = (const uint8_t *)(tc_img->mh + 1);
    for (uint32_t i = 0; i < tc_img->mh->ncmds; i++) {
        const struct load_command *lc = (const struct load_command *)p;
        if (lc->cmd == LC_SEGMENT_64) {
            const struct segment_command_64 *sg = (const struct segment_command_64 *)lc;
            if (strncmp(sg->segname, "__LINKEDIT", 16) == 0) {
                le_vm = sg->vmaddr;
                le_foff = sg->fileoff;
            }
        } else if (lc->cmd == LC_DYLD_EXPORTS_TRIE) {
            const struct linkedit_data_command *dc = (const struct linkedit_data_command *)lc;
            exp_off = dc->dataoff;
            exp_sz = dc->datasize;
        } else if ((lc->cmd == LC_DYLD_INFO || lc->cmd == LC_DYLD_INFO_ONLY) && exp_sz == 0) {
            const struct dyld_info_command *di = (const struct dyld_info_command *)lc;
            exp_off = di->export_off;
            exp_sz = di->export_size;
        }
        p += lc->cmdsize;
    }
    if (!le_vm || !exp_sz) return;

    uintptr_t le_base = (uintptr_t)tc_img->slide + (uintptr_t)le_vm - (uintptr_t)le_foff;
    ygr_trie_ctx_t ctx;
    memset(&ctx, 0, sizeof(ctx));
    ctx.trie = (const uint8_t *)(le_base + exp_off);
    ctx.trie_end = ctx.trie + exp_sz;
    ctx.img_base = (uintptr_t)tc_img->mh;
    ctx.want_prefix = prefix;
    ctx.want_len = strlen(prefix);
    ctx.zero_5g = zero_5g;
    walk_trie_node(&ctx, 0, 0);
}

typedef struct { char raw[24]; } ygr_sso24_t;

static ygr_sso24_t ygr_hw_cfg_str(void) {
    ygr_sso24_t s;
    memset(&s, 0, sizeof(s));
    size_t n = strlen(g_board_short);
    if (n > 22) n = 22;
    memcpy(s.raw, g_board_short, n);
    s.raw[23] = (char)n;
    return s;
}

static int ygr_pdp_count(void) { return 5; }

static int ygr_set_hw_model(const char *hw) {
    if (hw && (strcmp(hw, "D101AP") == 0 || strcmp(hw, "D111AP") == 0 ||
               strcmp(hw, "D10AP") == 0 || strcmp(hw, "D11AP") == 0) && g_target_radio) {
        hw = g_target_radio;
    }
    return g_orig_set_hw(hw);
}

static int ygr_parse_hw_model(const char *hw, void *out) {
    if (hw && g_target_radio &&
        (strcmp(hw, "D101AP") == 0 || strcmp(hw, "D111AP") == 0 ||
         strcmp(hw, "D10AP") == 0 || strcmp(hw, "D11AP") == 0)) {
        hw = g_target_radio;
    }
    return g_orig_parse_hw(hw, out);
}

static uint32_t encode_adrp_x(uint64_t pc, uint64_t target, uint32_t rd) {
    int64_t delta = (int64_t)(target >> 12) - (int64_t)(pc >> 12);
    uint32_t u = (uint32_t)delta & 0x1fffffu;
    return 0x90000000u | ((u & 3u) << 29) | ((u >> 2) << 5) | (rd & 31u);
}

static int encode_b26(uint64_t pc, uint64_t target, uint32_t *out_word) {
    int64_t delta = (int64_t)target - (int64_t)pc;
    if ((delta & 3) != 0 || delta < -(1LL << 27) || delta >= (1LL << 27)) {
        return -1;
    }
    *out_word = 0x14000000u | (((uint32_t)(delta >> 2)) & 0x03ffffffu);
    return 0;
}

static size_t find_func_size_from_starts(const ygr_img_t *img, uintptr_t func_va) {
    if (!img || !img->mh || !img->text_ptr) return 0;
    uintptr_t text_base = (uintptr_t)img->mh;
    const uint8_t *le_base = NULL;
    uint64_t le_fileoff = 0;
    uint32_t fs_off = 0, fs_sz = 0;

    const uint8_t *p = (const uint8_t *)(img->mh + 1);
    for (uint32_t c = 0; c < img->mh->ncmds; c++) {
        const struct load_command *lc = (const struct load_command *)p;
        if (lc->cmd == LC_SEGMENT_64) {
            const struct segment_command_64 *sg = (const struct segment_command_64 *)lc;
            if (strncmp(sg->segname, "__LINKEDIT", 16) == 0) {
                le_base = (const uint8_t *)((uintptr_t)sg->vmaddr + (uintptr_t)img->slide);
                le_fileoff = sg->fileoff;
            }
        } else if (lc->cmd == LC_FUNCTION_STARTS) {
            const struct linkedit_data_command *ldc = (const struct linkedit_data_command *)lc;
            fs_off = ldc->dataoff;
            fs_sz = ldc->datasize;
        }
        p += lc->cmdsize;
    }
    if (!le_base || fs_sz == 0 || fs_off < le_fileoff) return 0;

    const uint8_t *cur = le_base + (fs_off - le_fileoff);
    const uint8_t *end = cur + fs_sz;
    uintptr_t addr = text_base;
    bool found = false;
    while (cur < end) {
        uint64_t delta = 0;
        unsigned shift = 0;
        while (cur < end) {
            uint8_t byte = *cur++;
            delta |= (uint64_t)(byte & 0x7fu) << shift;
            if ((byte & 0x80u) == 0) break;
            shift += 7;
            if (shift >= 64) return 0;
        }
        if (delta == 0 && found) break;
        addr += (uintptr_t)delta;
        if (found) {
            return (addr > func_va) ? (size_t)(addr - func_va) : 0;
        }
        if (addr == func_va) {
            found = true;
        } else if (addr > func_va) {
            /* func_va did not match an exact LC_FUNCTION_STARTS entry. */
            return 0;
        }
    }
    if (found) {
        uintptr_t text_end = (uintptr_t)img->text_ptr + img->text_len;
        if (text_end > func_va) {
            return (size_t)(text_end - func_va);
        }
    }
    return 0;
}

static void patch_bbupdater_26_and_bridge(bool is_qc) {
    (void)is_qc;
    void *bbu26 = dlopen("/usr/lib/libBBUpdaterDynamic.dylib", RTLD_NOW);
    void *bbu18 = dlopen("/usr/lib/18/BBUpdaterDynamic.dylib", RTLD_NOW | RTLD_LOCAL);
    if (!bbu26 || !bbu18) {
        const char *err = dlerror();
        cell_log_warn("BBUpdater18 bridge dlopen failed", err ? err : "unknown", "/usr/lib/18/BBUpdaterDynamic.dylib");
        cell_status_note("BBUpdater18 dlopen failed", bbu18 ? 1 : 0);
        return;
    }

    ygr_img_t img;
    if (!find_image_info("/libBBUpdaterDynamic.dylib", &img) || !img.mh || !img.text_ptr) {
        cell_status_note("BBUpdater26 image lookup failed", 0);
        return;
    }

    static const char *const kAllBbuSyms[] = {
        "BBUpdaterExtremeCreate",
        "BBUpdaterExtremeCreateWithError",
        "BBUpdaterExtremeCreateWithParams",
        "BBUpdaterExtremeCreateWithParamsWithError",
        "BBUpdaterExecCommand",
        "BBUpdaterParametersInit",
        "BBUpdaterRegisterGlobalLogSink",
        "BBUpdaterRegisterLogSink",
        "BBUpdaterSetOptions",
        "BasebandUpdaterCreate",
        "BasebandUpdaterExecCommand",
        "BasebandUpdaterIsDone",
        "BasebandUpdaterRegisterGlobalLogSink",
        "BasebandUpdaterRegisterLogSink",
        "BasebandUpdaterSetOptions",
        "BBUFSServerCopyDefaultDestination",
        "BBUFSServerCreate",
        "BBUFSServerFlush",
        "BBUFSServerFlushInProgress",
        "BBUFSServerParametersInit",
        "BBUFSServerPrepare",
        "BBUFSServerRelease",
        "BBUFSServerSetConfig",
        "BBUFSServerSetConfigDefaults",
        "BBUFSServerStart",
        "BBUFSServerStop",
        NULL,
    };

    uint32_t *pool_base = (uint32_t *)dlsym(bbu26, "BBUpdaterExtremeCreate");
    void *pool_dst = dlsym(bbu18, "BBUpdaterExtremeCreate");
    if (!pool_base || !pool_dst || pool_base == pool_dst) {
        cell_status_note("BBUpdaterExtremeCreate anchor missing", 0);
        return;
    }

    /* Strictly verify BBUpdaterExtremeCreate's exact body size from LC_FUNCTION_STARTS
     * and verify no neighboring exported symbol falls inside the carved trampoline range. */
    size_t anchor_size = find_func_size_from_starts(&img, (uintptr_t)pool_base);
    if (anchor_size < 16) {
        cell_status_note("BBUpdaterExtremeCreate LC_FUNCTION_STARTS bounds unverified", (long)anchor_size);
        return;
    }
    uintptr_t pool_lo = (uintptr_t)pool_base;
    uintptr_t pool_limit = pool_lo + anchor_size;
    for (int i = 1; kAllBbuSyms[i]; i++) {
        uintptr_t s_va = (uintptr_t)dlsym(bbu26, kAllBbuSyms[i]);
        if (s_va > pool_lo && s_va < pool_limit) {
            pool_limit = s_va;
        }
    }
    size_t safe_body_bytes = (pool_limit > pool_lo) ? (size_t)(pool_limit - pool_lo) : 0;
    size_t max_inbody_slots = (safe_body_bytes >= 16) ? ((safe_body_bytes - 16) / 16) : 0;

    if (replace_function(pool_base, pool_dst) != 0) {
        cell_status_note("BBUpdaterExtremeCreate root redirect failed", -1);
        return;
    }

    long bridged = 1;
    size_t used_slots = 0;
    uint32_t *slot = pool_base + 4; /* 16 bytes past BBUpdaterExtremeCreate entry */
    for (int i = 1; kAllBbuSyms[i]; i++) {
        uint32_t *src = (uint32_t *)dlsym(bbu26, kAllBbuSyms[i]);
        void *dst = dlsym(bbu18, kAllBbuSyms[i]);
        if (!src || !dst || (void *)src == dst) continue;

        /* Skip if src somehow overlaps the anchor trampoline pool itself. */
        if ((uintptr_t)src >= pool_lo && (uintptr_t)src < pool_limit) continue;

        if (used_slots < max_inbody_slots) {
            uint32_t jmp[4];
            encode_far_jump(jmp, dst);
            uint32_t bword = 0;
            if (encode_b26((uint64_t)(uintptr_t)src, (uint64_t)(uintptr_t)slot, &bword) == 0 &&
                patch_words(slot, jmp, 4) == 0 &&
                patch_words(src, &bword, 1) == 0) {
                slot += 4;
                used_slots++;
                bridged++;
                continue;
            }
        }
        /* Safe fallback: only inline-replace src directly if its own verified function size >= 16 B. */
        if (find_func_size_from_starts(&img, (uintptr_t)src) >= 16 &&
            replace_function(src, dst) == 0) {
            bridged++;
        }
    }
    cell_status_note("BBUpdater18 functions bridged", bridged);

    /* Redirect BBUPartitionManager::getPartitionRoot(2) + "/bbfs/" to "/var/wireless/baseband_data/bbfs/". */
    const char *want = "/var/wireless/baseband_data/bbfs/";
    size_t want_len = strlen(want);
    const uint8_t *str_va = NULL;
    const uint8_t *p = (const uint8_t *)(img.mh + 1);
    for (uint32_t c = 0; c < img.mh->ncmds && !str_va; c++) {
        const struct load_command *lc = (const struct load_command *)p;
        if (lc->cmd == LC_SEGMENT_64) {
            const struct segment_command_64 *sg = (const struct segment_command_64 *)lc;
            if (strncmp(sg->segname, "__TEXT", 16) == 0) {
                const uint8_t *seg_lo = (const uint8_t *)((uintptr_t)sg->vmaddr + (uintptr_t)img.slide);
                str_va = (const uint8_t *)memmem(seg_lo, (size_t)sg->vmsize, want, want_len + 1);
            }
        }
        p += lc->cmdsize;
    }
    if (!str_va) {
        cell_status_note("BBUpdater26 bbfs literal not found", 0);
        return;
    }

    const uint32_t *w = (const uint32_t *)img.text_ptr;
    size_t n = img.text_len / 4;
    for (size_t i = 0; i + 6 < n; i++) {
        if (w[i] == 0x52800041u &&
            (w[i + 1] >> 26) == 0x25u &&
            (w[i + 2] & 0x9f00001fu) == 0x90000001u &&
            (w[i + 3] & 0xffc003ffu) == 0x91000021u &&
            w[i + 4] == 0x910023e0u &&
            w[i + 5] == 0x528000c2u) {
            uint64_t adrp_pc = (uint64_t)(uintptr_t)&w[i + 2];
            uint64_t tgt_va = (uint64_t)(uintptr_t)str_va;
            uint32_t repl[6];
            repl[0] = 0xa9007d1fu; /* stp xzr, xzr, [x8] */
            repl[1] = 0xf900091fu; /* str xzr, [x8, #0x10] */
            repl[2] = encode_adrp_x(adrp_pc, tgt_va, 1);
            repl[3] = 0x91000021u | (((uint32_t)tgt_va & 0xfffu) << 10); /* add x1, x1, #pageoff */
            repl[4] = 0x910023e0u; /* add x0, sp, #8 */
            repl[5] = 0x52800002u | ((uint32_t)want_len << 5); /* mov w2, #33 */
            if (patch_words((uint32_t *)&w[i], repl, 6) == 0) {
                cell_status_note("BBUpdater26 bbfs path redirected", 1);
            }
            break;
        }
    }
}

static void on_image_added(const struct mach_header *mh, intptr_t slide) {
    (void)slide;
    if (g_kcd_done) return;
    ygr_img_t kcd;
    if (!find_image_info("/libCommCenterKCommandDrivers.dylib", &kcd)) return;
    if ((const void *)kcd.mh != (const void *)mh || !kcd.text_ptr) return;
    g_kcd_done = true;

    const uint32_t *w = (const uint32_t *)kcd.text_ptr;
    size_t n = kcd.text_len / 4;
    uint32_t lte_repl = 0x110006c0u;
    for (size_t i = 1; i + 1 < n; i++) {
        if (w[i - 1] == 0x36000088u && w[i] == 0x12003ec0u && (w[i + 1] >> 26) == 0x25u) {
            (void)patch_words((uint32_t *)&w[i], &lte_repl, 1);
        }
    }

    if (access("/var/yigitzra1n/novolte", F_OK) == 0) {
        uint32_t nv_repl = 0x52800008u;
        for (size_t i = 1; i + 1 < n; i++) {
            if (w[i - 1] == 0x71000abfu && w[i] == 0x52800068u && w[i + 1] == 0x1a9f0108u) {
                (void)patch_words((uint32_t *)&w[i], &nv_repl, 1);
            }
        }
    }
}

static bool cf_equals(void *cf, const char *lit) {
    ensure_syms();
    if (!cf || !g_syms.cf_cstr) return false;
    char buf[64];
    return g_syms.cf_cstr(cf, buf, sizeof(buf), YGR_UTF8) && strcmp(buf, lit) == 0;
}

static char *ygr_trim_line(char *line) {
    while (*line == ' ' || *line == '\t' || *line == '\r') line++;
    size_t len = strlen(line);
    while (len > 0 && (line[len - 1] == ' ' || line[len - 1] == '\t' || line[len - 1] == '\r')) {
        line[--len] = '\0';
    }
    return line;
}

static bool ygr_read_carrier_meta(const char *path,
                                  char *name_out, size_t name_sz,
                                  char *ver_out, size_t ver_sz) {
    if (!path || !name_out || !ver_out || name_sz == 0 || ver_sz == 0) return false;

    int fd = open(path, O_RDONLY);
    if (fd < 0) return false;

    char raw[512];
    ssize_t nread = read(fd, raw, sizeof(raw) - 1);
    close(fd);
    if (nread <= 0) return false;
    raw[nread] = '\0';

    char *saveptr = NULL;
    char *fields[2] = { NULL, NULL };
    int found = 0;

    for (char *tok = strtok_r(raw, "\n", &saveptr);
         tok != NULL && found < 2;
         tok = strtok_r(NULL, "\n", &saveptr)) {
        char *clean = ygr_trim_line(tok);
        if (!clean[0] || clean[0] == '#') continue;
        fields[found++] = clean;
    }

    if (found < 2) return false;
    snprintf(name_out, name_sz, "%s", fields[0]);
    snprintf(ver_out, ver_sz, "%s", fields[1]);
    return name_out[0] != '\0' && ver_out[0] != '\0';
}

static bool resolve_pri_record(const char *leaf, char *sdir_out, size_t sdir_sz,
                               char *pname, size_t pname_sz, char *pver, size_t pver_sz) {
    static const char *const kCellRoots[] = { YGR_CELL_DIR_PRIMARY, YGR_CELL_DIR_FALLBACK, NULL };
    for (int i = 0; kCellRoots[i]; i++) {
        char mpath[320];
        snprintf(sdir_out, sdir_sz, "%s/pri/%s", kCellRoots[i], leaf);
        snprintf(mpath, sizeof(mpath), "%s/pri", sdir_out);
        if (ygr_read_carrier_meta(mpath, pname, pname_sz, pver, pver_sz)) {
            return true;
        }
    }
    return false;
}

static bool resolve_gri_record(char *gname, size_t gname_sz, char *gver, size_t gver_sz) {
    static const char *const kCellRoots[] = { YGR_CELL_DIR_PRIMARY, YGR_CELL_DIR_FALLBACK, NULL };
    for (int i = 0; kCellRoots[i]; i++) {
        char gpath[256];
        snprintf(gpath, sizeof(gpath), "%s/gri", kCellRoots[i]);
        if (ygr_read_carrier_meta(gpath, gname, gname_sz, gver, gver_sz)) {
            return true;
        }
    }
    return false;
}

static int ygr_pri_hook(ygr_pri_out_t *out, void *k_name, void *k_ver, uint64_t kind, void *dir_s, void *cb) {
    int rc = g_orig_pri(out, k_name, k_ver, kind, dir_s, cb);
    if ((rc & 1) || !out || !out->file_cf || !out->ver_cf || !out->dir_str || !out->kind_ptr ||
        !dir_s || !cf_equals(k_name, "DerPriFileName")) {
        return rc;
    }

    const uint8_t *raw = (const uint8_t *)dir_s;
    const char *dir_c = (raw[23] & 0x80) ? *(const char *const *)dir_s : (const char *)dir_s;
    if (!dir_c || !dir_c[0]) return rc;

    char canon[1024];
    const char *p = realpath(dir_c, canon) ? canon : dir_c;
    char pclean[1024];
    snprintf(pclean, sizeof(pclean), "%s", p);
    strip_trailing_slashes(pclean);
    const char *leaf = strrchr(pclean, '/');
    leaf = (leaf && leaf[1]) ? leaf + 1 : pclean;

    char sdir[256], pname[128], pver[128];
    if (!resolve_pri_record(leaf, sdir, sizeof(sdir), pname, sizeof(pname), pver, sizeof(pver))) {
        cell_log_warn("pri lookup missing, keeping bundle default", pclean, YGR_CELL_DIR_PRIMARY);
        return rc;
    }

    ensure_syms();
    if (!g_syms.cf_make || !g_syms.cf_rel || !g_syms.str_set) return rc;

    if (*out->file_cf) g_syms.cf_rel(*out->file_cf);
    if (*out->ver_cf) g_syms.cf_rel(*out->ver_cf);
    *out->file_cf = g_syms.cf_make(NULL, pname, YGR_UTF8);
    *out->ver_cf = g_syms.cf_make(NULL, pver, YGR_UTF8);
    g_syms.str_set(out->dir_str, sdir);
    *out->kind_ptr = (uint8_t)kind;
    cell_log_info("pri loaded", leaf, pname);
    return 1;
}

static int ygr_gri_hook(void *ctx, void *k1, void *k2, int kind, int fmt, void *vec) {
    int rc = g_orig_gri(ctx, k1, k2, kind, fmt, vec);
    if ((rc & 1) || kind != 4 || fmt != 1 || !g_vec_push_fn) return rc;

    char gname[128], gver[128];
    if (!resolve_gri_record(gname, sizeof(gname), gver, sizeof(gver))) {
        cell_log_warn("gri lookup missing", YGR_CELL_DIR_PRIMARY "/gri", "none");
        return rc;
    }

    ensure_syms();
    if (!g_syms.cf_make || !g_syms.cf_rel) return rc;

    struct { void *name; void *ver; uint8_t fmt_id; } rec = {
        g_syms.cf_make(NULL, gname, YGR_UTF8),
        g_syms.cf_make(NULL, gver, YGR_UTF8),
        (uint8_t)fmt,
    };
    g_vec_push_fn(vec, &rec);
    if (rec.name) g_syms.cf_rel(rec.name);
    if (rec.ver) g_syms.cf_rel(rec.ver);
    cell_log_info("gri loaded", gname, gver);
    return 1;
}

static bool probe_bundle_alt(const char *orig, char *out_path, size_t out_sz) {
    if (!orig || !orig[0]) return false;
    char cleaned[1024];
    snprintf(cleaned, sizeof(cleaned), "%s", orig);
    strip_trailing_slashes(cleaned);

    const char *leaf = strrchr(cleaned, '/');
    leaf = (leaf && leaf[1]) ? leaf + 1 : cleaned;
    if (!leaf[0]) return false;

    const char *sp_hit = strstr(cleaned, "/Carrier Bundles/iPhone/");
    if (sp_hit) {
        size_t pre = (size_t)(sp_hit - cleaned);
        snprintf(out_path, out_sz, "%.*s/CarrierBundles/iPhone/%s",
                 (int)pre, cleaned, sp_hit + strlen("/Carrier Bundles/iPhone/"));
        if (access(out_path, F_OK) == 0) return true;
    }
    const char *ns_hit = strstr(cleaned, "/CarrierBundles/iPhone/");
    if (ns_hit) {
        size_t pre = (size_t)(ns_hit - cleaned);
        snprintf(out_path, out_sz, "%.*s/Carrier Bundles/iPhone/%s",
                 (int)pre, cleaned, ns_hit + strlen("/CarrierBundles/iPhone/"));
        if (access(out_path, F_OK) == 0) return true;
    }

    static const char *const kSearchRoots[] = {
        "/System/Library/Carrier Bundles/iPhone",
        "/System/Library/CarrierBundles/iPhone",
        "/System/Library/CountryBundles/iPhone",
        "/System/Library/Country Bundles/iPhone",
        NULL,
    };
    for (int i = 0; kSearchRoots[i]; i++) {
        snprintf(out_path, out_sz, "%s/%s", kSearchRoots[i], leaf);
        if (access(out_path, F_OK) == 0) return true;
    }
    return false;
}

static ygr_cpp_str_t ensure_bundle_exists(ygr_cpp_str_t s, int kind) {
    if (kind != 4) return s;
    const char *p = ((int8_t)(s.c >> 56) < 0) ? (const char *)s.a : (const char *)&s;
    if (p && p[0] && access(p, F_OK) == 0) return s;

    ensure_syms();
    if (!g_syms.str_set) return s;

    char alt[1024];
    if (probe_bundle_alt(p, alt, sizeof(alt))) {
        g_syms.str_set(&s, alt);
        cell_log_info("bundle path resolved via alternate root", p, alt);
        return s;
    }

    static const char *kDefSpaced = "/System/Library/Carrier Bundles/iPhone/Default.bundle";
    static const char *kDefCompact = "/System/Library/CarrierBundles/iPhone/Default.bundle";
    const char *def_path = (access(kDefSpaced, F_OK) == 0)
        ? kDefSpaced
        : ((access(kDefCompact, F_OK) == 0) ? kDefCompact : kDefSpaced);
    cell_log_warn("carrier bundle missing, falling back to Default.bundle", p, def_path);
    g_syms.str_set(&s, def_path);
    return s;
}

static ygr_cpp_str_t ygr_lnk1_hook(int kind, int slot) { return ensure_bundle_exists(g_orig_lnk1(kind, slot), kind); }
static ygr_cpp_str_t ygr_lnk2_hook(int kind, int slot) { return ensure_bundle_exists(g_orig_lnk2(kind, slot), kind); }

static const char *const kSingleSimOverrides[] = {
    "_ZN12capabilities2ct14supportsGeminiEv",
    "_ZN12capabilities2ct18defaultVinylSlotIDEv",
    "_ZN12capabilities2ct23defaultDebugVinylSlotIDEv",
    "_ZN12capabilities2ct26defaultVinylCardTypeToGSMAEv",
    "_ZN12capabilities2ct26supportsLocalCellularPlanSignupEv",
    "_ZN12capabilities2ct26supportsRemoteCellularPlanEv",
    "_ZN12capabilities2ct27supportsVinylFirmwareUpdateEv",
    "_ZN12capabilities2ct28firmwarePreflightVinylSlotIDEv",
    "_ZN12capabilities2ct33supportsBundleUpdateFromVinylInfoEv",
    "_ZN12capabilities2ct33supportsSIMProvisioningAsSignupSourceEv",
    "_ZN12capabilities2ct35defaultMobileEquipmentInfoCSNSlotIDEv",
    "_ZN12capabilities2ct40cellularPlanDeleteSupportedOnVinylSlotIDEv",
    NULL,
};

static bool hook_commcenter_26_sites(void) {
    ygr_img_t cc;
    if (!find_image_info("/CommCenter", &cc) || !cc.mh || !cc.text_ptr) {
        cell_status_note("CommCenter image not found", 0);
        return false;
    }

    static const uint32_t kPriBody26[3]  = { 0xd10143ffu, 0xa9015ff8u, 0xa90257f6u };
    static const uint32_t kGriBody26[3]  = { 0xd10283ffu, 0xa9046ffcu, 0xa90567fau };
    static const uint32_t kGriBody18[5]  = { 0xd10203ffu, 0xa9045ff8u, 0xa90557f6u, 0xa9064ff4u, 0xa9077bfdu };
    static const uint32_t kLnk1Body26[3] = { 0xd10183ffu, 0xa9044ff4u, 0xa9057bfdu };
    static const uint32_t kLnk2Body26[3] = { 0xd10203ffu, 0xa9064ff4u, 0xa9077bfdu };
    static const uint32_t kVecBody26[6]  = {
        0xd100c3ffu, 0xa9014ff4u, 0xa9027bfdu, 0x910083fdu, 0xaa0103f4u, 0xaa0003f3u,
    };
    static const uint32_t kBandPatLegacy[4] = { 0xd10103a2u, 0x52800041u, 0xd63f0100u, 0xf85c83a1u };

    uint32_t *pri = resolve_cc_fn(&cc, 0x6e2644u, kPriBody26, 3);
    uint32_t *gri = resolve_cc_fn(&cc, 0x6e7c48u, kGriBody26, 3);
    if (!gri) gri = resolve_cc_fn(&cc, 0, kGriBody18, 5);
    uint32_t *lnk1 = resolve_cc_fn(&cc, 0x7da5c0u, kLnk1Body26, 3);
    uint32_t *lnk2 = resolve_cc_fn(&cc, 0x06255cu, kLnk2Body26, 3);

    uint32_t *vec = NULL;
    const uint8_t *img_base = (const uint8_t *)cc.mh;
    const uint8_t *text_lo = cc.text_ptr;
    const uint8_t *text_hi = cc.text_ptr + cc.text_len;
    if (img_base + 0x6e9accu + 8 <= text_hi && img_base + 0x6e9accu >= text_lo) {
        const uint32_t *vw = (const uint32_t *)(img_base + 0x6e9accu);
        if (is_pac_or_nop_prologue(vw[0]) && vw[1] == 0xd100c3ffu) {
            vec = (uint32_t *)vw;
        }
    }
    if (!vec) {
        vec = resolve_cc_fn(&cc, 0, kVecBody26, 6);
    }

    uint32_t *band_blr = NULL;
    if (access("/var/yigitzra1n/sendbands", F_OK) != 0) {
        bool exact_23h250 = (pri == (uint32_t *)(img_base + 0x6e2644u) &&
                             gri == (uint32_t *)(img_base + 0x6e7c48u) &&
                             lnk1 == (uint32_t *)(img_base + 0x7da5c0u) &&
                             lnk2 == (uint32_t *)(img_base + 0x06255cu));
        if (exact_23h250 && img_base + 0x279be8u + 4 <= text_hi) {
            uint32_t *cand_blr = (uint32_t *)(img_base + 0x279be8u);
            if (*cand_blr == 0xd63f0100u) {
                band_blr = cand_blr;
            }
        }
        if (!band_blr) {
            uint32_t *legacy_band = scan_u32_pattern(cc.text_ptr, cc.text_len, kBandPatLegacy, 4);
            if (legacy_band) band_blr = legacy_band + 2;
        }
    }

    if (!pri || !gri || !vec || !lnk1 || !lnk2) {
        cell_status_note("CommCenter 26 verification mismatch, refusing blind patch",
                         (long)((pri != NULL) | ((gri != NULL) << 1) | ((vec != NULL) << 2) |
                                ((lnk1 != NULL) << 3) | ((lnk2 != NULL) << 4)));
        return false;
    }

    ygr_patch_backup_t backups[5];
    memset(backups, 0, sizeof(backups));

    g_vec_push_fn = (void (*)(void *, void *))vec;
    if (hook_function_tracked(pri, (void *)ygr_pri_hook, (void **)&g_orig_pri, &backups[0]) != 0 ||
        hook_function_tracked(gri, (void *)ygr_gri_hook, (void **)&g_orig_gri, &backups[1]) != 0 ||
        hook_function_tracked(lnk1, (void *)ygr_lnk1_hook, (void **)&g_orig_lnk1, &backups[2]) != 0 ||
        hook_function_tracked(lnk2, (void *)ygr_lnk2_hook, (void **)&g_orig_lnk2, &backups[3]) != 0) {
        rollback_patches(backups, 5);
        cell_status_note("CommCenter 26 hook installation failed, rolled back", -1);
        return false;
    }

    if (band_blr) {
        backups[4].addr = band_blr;
        backups[4].orig[0] = *band_blr;
        backups[4].nwords = 1;
        uint32_t nop = 0xd503201fu;
        if (patch_words(band_blr, &nop, 1) != 0) {
            rollback_patches(backups, 5);
            cell_status_note("CommCenter 26 LTE band suppression failed, rolled back", -2);
            return false;
        }
        backups[4].active = true;
    }

    cell_status_note("CommCenter 26 PRI/GRI/Default.bundle hooks active", band_blr ? 5 : 4);
    return true;
}

__attribute__((constructor))
static void ygr_cellular_26_init(void) {
    const char *prog = getprogname();
    if (!prog || strcmp(prog, "CommCenter") != 0) return;

    char hw[32] = {0};
    size_t hwsz = sizeof(hw);
    if (sysctlbyname("hw.model", hw, &hwsz, NULL, 0) != 0) return;

    bool is_qc = false;
    if (strcmp(hw, "D101AP") == 0) g_target_radio = "D201AP";
    else if (strcmp(hw, "D111AP") == 0) g_target_radio = "D211AP";
    else if (strcmp(hw, "D10AP") == 0 || strcmp(hw, "D11AP") == 0) {
        g_target_radio = "J208AP";
        is_qc = true;
    } else {
        return;
    }

    if (!init_guard_and_check_allowed()) return;

    size_t n = strlen(hw);
    if (n > 2 && strcmp(hw + n - 2, "AP") == 0) n -= 2;
    if (n >= sizeof(g_board_short)) n = sizeof(g_board_short) - 1;
    memcpy(g_board_short, hw, n);
    g_board_short[n] = '\0';

    if (!is_qc) {
        if (!hook_commcenter_26_sites()) {
            return;
        }
        _dyld_register_func_for_add_image(on_image_added);
    }

    void *tu = dlopen("/usr/lib/libTelephonyUtilDynamic.dylib", RTLD_NOW);
    void *tc = dlopen("/usr/lib/libTelephonyCapabilities.dylib", RTLD_NOW);
    if (!tu || !tc) {
        cell_status_note("Telephony capability libraries unavailable", 0);
        return;
    }

    const char *(*get_hw)(void) = dlsym(tu, "TelephonyCapabilitiesGetHardwareModel");
    int (*set_hw)(const char *) = dlsym(tu, "TelephonyCapabilitiesSetHardwareModelFromString");
    int (*get_prod)(void) = dlsym(tu, "TelephonyRadiosGetProduct");
    int (*parse_hw)(const char *, void *) = dlsym(tu, "TelephonyUtilParseHardwareModel");
    int (*det_radio)(void *) = dlsym(tu, "TelephonyRadiosDetermineRadio");
    if (!get_hw || !set_hw || !get_prod || !parse_hw || !det_radio) {
        cell_status_note("TelephonyUtilDynamic entrypoints incomplete", 0);
        return;
    }

    ygr_img_t tc_img;
    if (!find_image_info("/libTelephonyCapabilities.dylib", &tc_img)) return;

    (void)get_hw();
    (void)get_prod();

    uint8_t parsed[16] = {0};
    const char *cap_donor = is_qc ? "D52gAP" : "D79AP";
    if (parse_hw(cap_donor, parsed)) {
        set_hw(cap_donor);
        det_radio(parsed);
    }
    prime_exported_prefix(&tc_img, "__ZN12capabilities2ct", is_qc);
    for (int i = 0; kSingleSimOverrides[i]; i++) {
        set_cap_override(tc, kSingleSimOverrides[i], 0);
    }
    if (is_qc) {
        set_cap_override(tc, "_ZN12capabilities2ct25supportsDataQMIExtensionsEv", 0);
    } else {
        set_cap_override(tc, "_ZN12capabilities2ct24supportsExtendedLTEBandsEv", 0);
        set_cap_override(tc, "_ZN12capabilities2ct23supportsECDSASignaturesEv", 0);
        set_cap_override(tc, "_ZN12capabilities2ct21supportsSHA2SignatureEv", 1);
    }

    set_hw(g_target_radio);
    (void)hook_function_tracked((uint32_t *)set_hw, (void *)ygr_set_hw_model, (void **)&g_orig_set_hw, NULL);
    memset(parsed, 0, sizeof(parsed));
    if (parse_hw(g_target_radio, parsed)) det_radio(parsed);
    (void)hook_function_tracked((uint32_t *)parse_hw, (void *)ygr_parse_hw_model, (void **)&g_orig_parse_hw, NULL);
    prime_exported_prefix(&tc_img, "__ZN12capabilities5radio", false);

    if (!is_qc) {
        set_cap_override(tc, "_ZN12capabilities5radio6chipIDEv", 0x65);
        set_cap_override(tc, "_ZN12capabilities7updater17getProgrammerTypeEv", 2);
    }
    (void)replace_function((uint32_t *)dlsym(tc, "_ZN12capabilities2ct37compatibleHardwareConfigurationStringEv"),
                           (void *)ygr_hw_cfg_str);
    (void)replace_function((uint32_t *)dlsym(tc, "_ZN12capabilities2ct24supportedPDPContextCountEv"),
                           (void *)ygr_pdp_count);
    patch_bbupdater_26_and_bridge(is_qc);
    cell_status_note("TelephonyCapabilities radio profile primed", is_qc ? 2 : 1);
}

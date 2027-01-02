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
#include <sys/sysctl.h>
#include <syslog.h>
#include <unistd.h>

extern kern_return_t mach_vm_protect(vm_map_t, mach_vm_address_t, mach_vm_size_t, boolean_t, vm_prot_t);

#define YGR_CELL_DIR "/usr/share/yigitzra1n/cellular"
#define YGR_UTF8     0x08000100u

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

static ygr_syms_t g_syms;
static char g_board_short[24];
static const char *g_target_radio = NULL;
static bool g_kcd_done = false;
static void (*g_vec_push_fn)(void *, void *) = NULL;
static os_log_t g_cell_log = NULL;

static void cell_log_warn(const char *msg, const char *a, const char *b) {
    if (!g_cell_log) g_cell_log = os_log_create("com.yigitzra1n.cellular", "bundle");
    if (g_cell_log) {
        os_log_with_type(g_cell_log, OS_LOG_TYPE_ERROR, "%{public}s path=%{public}s fallback=%{public}s", msg, a ? a : "", b ? b : "");
    }
    syslog(LOG_WARNING, "libygr_cellular: %s path=%s fallback=%s", msg, a ? a : "", b ? b : "");
}

static void cell_log_info(const char *msg, const char *a, const char *b) {
    if (!g_cell_log) g_cell_log = os_log_create("com.yigitzra1n.cellular", "bundle");
    if (g_cell_log) {
        os_log_with_type(g_cell_log, OS_LOG_TYPE_DEFAULT, "%{public}s src=%{public}s resolved=%{public}s", msg, a ? a : "", b ? b : "");
    }
}

static void strip_trailing_slashes(char *buf) {
    size_t len = strlen(buf);
    while (len > 1 && buf[len - 1] == '/') {
        buf[--len] = '\0';
    }
}

static int (*g_orig_set_hw)(const char *) = NULL;
static int (*g_orig_pri)(ygr_pri_out_t *, void *, void *, uint64_t, void *, void *) = NULL;
static int (*g_orig_gri)(void *, void *, void *, int, int, void *) = NULL;
static ygr_cpp_str_t (*g_orig_lnk1)(int, int) = NULL;
static ygr_cpp_str_t (*g_orig_lnk2)(int, int) = NULL;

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
    mach_vm_protect(mach_task_self(), lo, hi - lo, 0, VM_PROT_READ | VM_PROT_EXECUTE);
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

static int hook_function(uint32_t *fn, void *repl, void **orig_out) {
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

    uint32_t jmp[4];
    encode_far_jump(jmp, repl);
    int rc = patch_words(fn, jmp, 4);
    if (rc == 0) {
        *orig_out = tramp;
    } else {
        munmap(tramp, 0x4000);
    }
    return rc;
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
    if (code[0] != 0xa9be4ff4u || code[1] != 0xa9017bfdu) return false;
    if ((code[3] & 0x9f000000u) != 0x90000000u || code[5] != 0x08dffd08u) return false;
    if ((code[6] & 0xff00001fu) != 0x36000008u || (code[7] & 0x9f000000u) != 0x90000000u) return false;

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
    memcpy(s.raw, "D79", 3);
    s.raw[23] = 3;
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
            patch_words((uint32_t *)&w[i], &lte_repl, 1);
        }
    }

    if (access("/var/yigitzra1n/novolte", F_OK) == 0) {
        uint32_t nv_repl = 0x52800008u;
        for (size_t i = 1; i + 1 < n; i++) {
            if (w[i - 1] == 0x71000abfu && w[i] == 0x52800068u && w[i + 1] == 0x1a9f0108u) {
                patch_words((uint32_t *)&w[i], &nv_repl, 1);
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

static bool load_pair_file(const char *path, char *a, size_t asz, char *b, size_t bsz) {
    int fd = open(path, O_RDONLY);
    if (fd < 0) return false;
    char tmp[220];
    ssize_t n = read(fd, tmp, sizeof(tmp) - 1);
    close(fd);
    if (n <= 0) return false;
    tmp[n] = '\0';
    char *nl = strchr(tmp, '\n');
    if (!nl) return false;
    *nl = '\0';
    char *line2 = nl + 1;
    char *nl2 = strchr(line2, '\n');
    if (nl2) *nl2 = '\0';
    if (!tmp[0] || !line2[0]) return false;
    snprintf(a, asz, "%s", tmp);
    snprintf(b, bsz, "%s", line2);
    return true;
}

static _Thread_local bool t_gri_override = false;

static ygr_cpp_str_t ygr_gri_resolve_dir(void *mgr) {
    if (t_gri_override) {
        t_gri_override = false;
        if (access(YGR_CELL_DIR "/gri_bundle", F_OK) == 0) {
            ygr_cpp_str_t s;
            memset(&s, 0, sizeof(s));
            ensure_syms();
            if (g_syms.str_set) {
                g_syms.str_set(&s, YGR_CELL_DIR "/gri_bundle");
                cell_log_info("gri bundle dir redirected", "Default.bundle", YGR_CELL_DIR "/gri_bundle");
                return s;
            }
        }
    }
    typedef ygr_cpp_str_t (*ygr_gri_dir_vfn_t)(void *);
    ygr_gri_dir_vfn_t fn = (ygr_gri_dir_vfn_t)((*(void ***)mgr)[0x98 / sizeof(void *)]);
    return fn(mgr);
}

static int hook_gri_dir_site(uint32_t *site) {
    if (!site) return -1;
    uint32_t *tramp = (uint32_t *)mmap(NULL, 0x4000, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON, -1, 0);
    if (tramp == MAP_FAILED) return -2;

    uint64_t helper_va = (uint64_t)(uintptr_t)&ygr_gri_resolve_dir;
    uint64_t resume_va = (uint64_t)(uintptr_t)(site + 5);

    tramp[0]  = 0xf85803a0u;
    tramp[1]  = 0xd10183a8u;
    tramp[2]  = 0x580000d0u;
    tramp[3]  = 0xd63f0200u;
    tramp[4]  = 0x580000d0u;
    tramp[5]  = 0xd61f0200u;
    tramp[6]  = 0xd503201fu;
    tramp[7]  = 0xd503201fu;
    tramp[8]  = (uint32_t)(helper_va & 0xffffffffu);
    tramp[9]  = (uint32_t)(helper_va >> 32);
    tramp[10] = (uint32_t)(resume_va & 0xffffffffu);
    tramp[11] = (uint32_t)(resume_va >> 32);

    if (mprotect(tramp, 0x4000, PROT_READ | PROT_EXEC) != 0) {
        munmap(tramp, 0x4000);
        return -3;
    }
    sys_icache_invalidate(tramp, 48);

    uint32_t patch[5];
    encode_far_jump(patch, tramp);
    patch[4] = 0xd503201fu;
    int rc = patch_words(site, patch, 5);
    if (rc != 0) munmap(tramp, 0x4000);
    return rc;
}

static int ygr_pri_hook(ygr_pri_out_t *out, void *k_name, void *k_ver, uint64_t kind, void *dir_s, void *cb) {
    int rc = g_orig_pri(out, k_name, k_ver, kind, dir_s, cb);
    if (!out || !out->file_cf || !out->ver_cf || !out->dir_str || !out->kind_ptr || !dir_s || !cf_equals(k_name, "DerPriFileName")) return rc;

    const uint8_t *raw = (const uint8_t *)dir_s;
    const char *dir_c = (raw[23] & 0x80) ? *(const char *const *)dir_s : (const char *)dir_s;
    ensure_syms();
    if (!dir_c || !dir_c[0]) {
        if (g_syms.cf_rel) {
            if (*out->file_cf) { g_syms.cf_rel(*out->file_cf); *out->file_cf = NULL; }
            if (*out->ver_cf) { g_syms.cf_rel(*out->ver_cf); *out->ver_cf = NULL; }
        }
        return 0;
    }

    char canon[1024];
    const char *p = realpath(dir_c, canon) ? canon : dir_c;
    char pclean[1024];
    snprintf(pclean, sizeof(pclean), "%s", p);
    strip_trailing_slashes(pclean);
    const char *leaf = strrchr(pclean, '/');
    leaf = (leaf && leaf[1]) ? leaf + 1 : pclean;

    if (!g_syms.cf_make || !g_syms.cf_rel || !g_syms.str_set) return 0;

    char sdir[256], mpath[300], pname[128], pver[128];
    snprintf(sdir, sizeof(sdir), YGR_CELL_DIR "/pri/%s", leaf);
    snprintf(mpath, sizeof(mpath), "%s/pri", sdir);
    if (!load_pair_file(mpath, pname, sizeof(pname), pver, sizeof(pver))) {
        if (*out->file_cf) {
            g_syms.cf_rel(*out->file_cf);
            *out->file_cf = NULL;
        }
        if (*out->ver_cf) {
            g_syms.cf_rel(*out->ver_cf);
            *out->ver_cf = NULL;
        }
        cell_log_info("no ICE16 PRI staged, suppressing ICE19 PRI", leaf, mpath);
        return 0;
    }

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
    t_gri_override = false;
    if (kind == 4 && fmt == 2) {
        return 0;
    }
    int rc = g_orig_gri(ctx, k1, k2, kind, fmt, vec);
    if ((rc & 1) || kind != 4 || fmt != 1 || !g_vec_push_fn) return rc;

    char gname[128], gver[128];
    if (!load_pair_file(YGR_CELL_DIR "/gri", gname, sizeof(gname), gver, sizeof(gver))) {
        cell_log_warn("gri lookup missing", YGR_CELL_DIR "/gri", "none");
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
    t_gri_override = true;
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
        snprintf(out_path, out_sz, "%.*s/CarrierBundles/iPhone/%s", (int)pre, cleaned, sp_hit + strlen("/Carrier Bundles/iPhone/"));
        if (access(out_path, F_OK) == 0) return true;
    }
    const char *ns_hit = strstr(cleaned, "/CarrierBundles/iPhone/");
    if (ns_hit) {
        size_t pre = (size_t)(ns_hit - cleaned);
        snprintf(out_path, out_sz, "%.*s/Carrier Bundles/iPhone/%s", (int)pre, cleaned, ns_hit + strlen("/CarrierBundles/iPhone/"));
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
    if (!p || !p[0]) return s;
    if (strstr(p, "/BundleLinks/") != NULL) return s;
    if (access(p, F_OK) == 0) return s;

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
    const char *def_path = (access(kDefSpaced, F_OK) == 0) ? kDefSpaced : ((access(kDefCompact, F_OK) == 0) ? kDefCompact : kDefSpaced);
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

static void hook_commcenter_sites(void) {
    ygr_img_t cc;
    if (!find_image_info("/CommCenter", &cc) || !cc.text_ptr) return;

    static const uint32_t kBandPat[4] = { 0xd10103a2u, 0x52800041u, 0xd63f0100u, 0xf85c83a1u };
    static const uint32_t kPriPat[8] = {
        0xd10143ffu, 0xa9015ff8u, 0xa90257f6u, 0xa9034ff4u,
        0xa9047bfdu, 0x910103fdu, 0xaa0003f5u, 0xf90007e2u,
    };
    static const uint32_t kGriPat[10] = {
        0xd10203ffu, 0xa9045ff8u, 0xa90557f6u, 0xa9064ff4u, 0xa9077bfdu,
        0x9101c3fdu, 0xaa0503f3u, 0xaa0403f4u, 0xaa0303f5u, 0xaa0203f6u,
    };
    static const uint32_t kVecPat[8] = {
        0xd100c3ffu, 0xa9014ff4u, 0xa9027bfdu, 0x910083fdu,
        0xaa0103f4u, 0xaa0003f3u, 0xeb01001fu, 0x54000220u,
    };
    static const uint32_t kLnk1Pat[6] = {
        0xd10183ffu, 0xa9044ff4u, 0xa9057bfdu, 0x910143fdu, 0xaa0803f3u, 0xa9027fffu,
    };
    static const uint32_t kLnk2Pat[6] = {
        0xd10203ffu, 0xa9064ff4u, 0xa9077bfdu, 0x9101c3fdu, 0xaa0803f3u, 0xa93d7fbfu,
    };

    static const uint32_t kGriDirPat[6] = {
        0xf85803a0u, 0xf9400008u, 0xf9404d09u, 0xd10183a8u, 0xd63f0120u, 0x910283f5u,
    };

    if (access("/var/yigitzra1n/sendbands", F_OK) != 0) {
        uint32_t *band = scan_u32_pattern(cc.text_ptr, cc.text_len, kBandPat, 4);
        if (band) {
            uint32_t nop = 0xd503201fu;
            patch_words(band + 2, &nop, 1);
        }
    }

    uint32_t *pri = scan_u32_pattern(cc.text_ptr, cc.text_len, kPriPat, 8);
    if (pri) hook_function(pri, (void *)ygr_pri_hook, (void **)&g_orig_pri);

    g_vec_push_fn = (void (*)(void *, void *))scan_u32_pattern(cc.text_ptr, cc.text_len, kVecPat, 8);
    uint32_t *gri = scan_u32_pattern(cc.text_ptr, cc.text_len, kGriPat, 10);
    if (gri && g_vec_push_fn) hook_function(gri, (void *)ygr_gri_hook, (void **)&g_orig_gri);

    uint32_t *gri_dir = scan_u32_pattern(cc.text_ptr, cc.text_len, kGriDirPat, 6);
    if (gri_dir) hook_gri_dir_site(gri_dir);

    uint32_t *lnk1 = scan_u32_pattern(cc.text_ptr, cc.text_len, kLnk1Pat, 6);
    uint32_t *lnk2 = scan_u32_pattern(cc.text_ptr, cc.text_len, kLnk2Pat, 6);
    if (lnk1 && lnk2) {
        hook_function(lnk1, (void *)ygr_lnk1_hook, (void **)&g_orig_lnk1);
        hook_function(lnk2, (void *)ygr_lnk2_hook, (void **)&g_orig_lnk2);
    }
}

__attribute__((constructor))
static void ygr_cellular_init(void) {
    if (access("/var/yigitzra1n/cellular_off", F_OK) == 0) return;

    char hw[32] = {0};
    size_t hwsz = sizeof(hw);
    if (sysctlbyname("hw.model", hw, &hwsz, NULL, 0) != 0) return;

    bool is_qc = false;
    if (strcmp(hw, "D101AP") == 0) g_target_radio = "D201AP";
    else if (strcmp(hw, "D111AP") == 0) g_target_radio = "D211AP";
    else if (strcmp(hw, "D10AP") == 0 || strcmp(hw, "D11AP") == 0) {
        g_target_radio = "J208AP";
        is_qc = true;
    } else return;

    size_t n = strlen(hw);
    if (n > 2 && strcmp(hw + n - 2, "AP") == 0) n -= 2;
    if (n >= sizeof(g_board_short)) n = sizeof(g_board_short) - 1;
    memcpy(g_board_short, hw, n);
    g_board_short[n] = '\0';

    void *tu = dlopen("/usr/lib/libTelephonyUtilDynamic.dylib", RTLD_NOW);
    void *tc = dlopen("/usr/lib/libTelephonyCapabilities.dylib", RTLD_NOW);
    if (!tu || !tc) return;

    const char *(*get_hw)(void) = dlsym(tu, "TelephonyCapabilitiesGetHardwareModel");
    int (*set_hw)(const char *) = dlsym(tu, "TelephonyCapabilitiesSetHardwareModelFromString");
    int (*get_prod)(void) = dlsym(tu, "TelephonyRadiosGetProduct");
    int (*parse_hw)(const char *, void *) = dlsym(tu, "TelephonyUtilParseHardwareModel");
    int (*det_radio)(void *) = dlsym(tu, "TelephonyRadiosDetermineRadio");
    if (!get_hw || !set_hw || !get_prod || !parse_hw || !det_radio) return;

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
    hook_function((uint32_t *)set_hw, (void *)ygr_set_hw_model, (void **)&g_orig_set_hw);
    memset(parsed, 0, sizeof(parsed));
    if (parse_hw(g_target_radio, parsed)) det_radio(parsed);
    prime_exported_prefix(&tc_img, "__ZN12capabilities5radio", false);

    if (!is_qc) {
        set_cap_override(tc, "_ZN12capabilities5radio6chipIDEv", 0x65);
        set_cap_override(tc, "_ZN12capabilities7updater17getProgrammerTypeEv", 2);
    }
    replace_function((uint32_t *)dlsym(tc, "_ZN12capabilities2ct37compatibleHardwareConfigurationStringEv"), (void *)ygr_hw_cfg_str);
    replace_function((uint32_t *)dlsym(tc, "_ZN12capabilities2ct24supportedPDPContextCountEv"), (void *)ygr_pdp_count);

    if (!is_qc) {
        _dyld_register_func_for_add_image(on_image_added);
        hook_commcenter_sites();
    }
}

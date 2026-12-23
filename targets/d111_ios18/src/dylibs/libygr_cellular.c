#include <dlfcn.h>
#include <fcntl.h>
#include <libkern/OSCacheControl.h>
#include <mach-o/dyld.h>
#include <mach/mach.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/sysctl.h>
#include <unistd.h>

#include "ygr_caps.h"

extern kern_return_t mach_vm_protect(vm_map_t, mach_vm_address_t, mach_vm_size_t, boolean_t, vm_prot_t);

#define YGR_CELL_DATA_ROOT "/usr/share/yigitzra1n/cellular"
#define YGR_CF_UTF8_ENC    0x08000100u

typedef void *(*cf_create_fn)(void *, const char *, unsigned);
typedef void (*cf_release_fn)(const void *);
typedef int (*cf_get_cstr_fn)(const void *, char *, long, unsigned);
typedef void *(*cpp_assign_fn)(void *, const char *);

typedef struct {
    cf_create_fn create_str;
    cf_release_fn release_obj;
    cf_get_cstr_fn to_cstr;
    cpp_assign_fn std_assign;
} ygr_runtime_syms_t;

static ygr_runtime_syms_t g_rt;
static char g_short_board[24];
static bool g_kcd_applied = false;

static void resolve_runtime_syms(void) {
    if (!g_rt.create_str) g_rt.create_str = (cf_create_fn)dlsym(RTLD_DEFAULT, "CFStringCreateWithCString");
    if (!g_rt.release_obj) g_rt.release_obj = (cf_release_fn)dlsym(RTLD_DEFAULT, "CFRelease");
    if (!g_rt.to_cstr) g_rt.to_cstr = (cf_get_cstr_fn)dlsym(RTLD_DEFAULT, "CFStringGetCString");
    if (!g_rt.std_assign) g_rt.std_assign = (cpp_assign_fn)dlsym(RTLD_DEFAULT, "_ZNSt3__112basic_stringIcNS_11char_traitsIcEENS_9allocatorIcEEE6assignEPKc");
}

static bool arm64_uses_pc(uint32_t op) {
    return ((op & 0x1f000000u) == 0x10000000u) ||
           ((op & 0x7c000000u) == 0x14000000u) ||
           ((op & 0x7e000000u) == 0x34000000u) ||
           ((op & 0x7e000000u) == 0x36000000u) ||
           ((op & 0xff000010u) == 0x54000000u) ||
           ((op & 0x3b000000u) == 0x18000000u);
}

static int write_code_block(uint32_t *site, const uint32_t *words, size_t count) {
    size_t byte_len = count * sizeof(uint32_t);
    uint64_t page_lo = (uint64_t)site & ~0x3fffULL;
    uint64_t page_hi = (((uint64_t)site + byte_len + 0x3fffULL) & ~0x3fffULL);
    if (mach_vm_protect(mach_task_self(), page_lo, page_hi - page_lo, 0, VM_PROT_READ | VM_PROT_WRITE | VM_PROT_COPY) != KERN_SUCCESS) {
        return -3;
    }
    memcpy(site, words, byte_len);
    mach_vm_protect(mach_task_self(), page_lo, page_hi - page_lo, 0, VM_PROT_READ | VM_PROT_EXECUTE);
    sys_icache_invalidate(site, byte_len);
    return 0;
}

static void build_abs_branch(uint32_t out_words[4], const void *dest) {
    uint64_t addr = (uint64_t)dest;
    out_words[0] = 0x58000050u;
    out_words[1] = 0xd61f0200u;
    out_words[2] = (uint32_t)(addr & 0xffffffffu);
    out_words[3] = (uint32_t)(addr >> 32);
}

static int attach_detour(uint32_t *fn_site, void *replacement, void **trampoline_out) {
    if (!fn_site) return -1;
    while ((fn_site[0] & 0xfc000000u) == 0x14000000u) {
        fn_site += ((int32_t)(fn_site[0] << 6)) >> 6;
    }
    for (int idx = 0; idx < 4; idx++) {
        if (arm64_uses_pc(fn_site[idx])) return -1;
    }

    uint32_t *stub = (uint32_t *)mmap(NULL, 0x4000, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON, -1, 0);
    if (stub == MAP_FAILED) return -2;
    memcpy(stub, fn_site, 16);
    build_abs_branch(stub + 4, fn_site + 4);
    mprotect(stub, 0x4000, PROT_READ | PROT_EXEC);
    sys_icache_invalidate(stub, 32);

    uint32_t jump_words[4];
    build_abs_branch(jump_words, replacement);
    int rc = write_code_block(fn_site, jump_words, 4);
    if (rc != 0) return rc;
    *trampoline_out = stub;
    return 0;
}

static int redirect_fn(uint32_t *fn_site, void *replacement) {
    if (!fn_site) return -1;
    uint32_t jump_words[4];
    build_abs_branch(jump_words, replacement);
    return write_code_block(fn_site, jump_words, 4);
}

static uint8_t *locate_loaded_image(const char *tail) {
    size_t tail_len = strlen(tail);
    uint32_t total = _dyld_image_count();
    for (uint32_t i = 0; i < total; i++) {
        const char *img_path = _dyld_get_image_name(i);
        if (!img_path) continue;
        size_t full_len = strlen(img_path);
        if (full_len >= tail_len && strcmp(img_path + full_len - tail_len, tail) == 0) {
            return (uint8_t *)_dyld_get_image_header(i);
        }
    }
    return NULL;
}

typedef struct { char raw[24]; } ygr_sso_str_t;

static ygr_sso_str_t hooked_hw_cfg_str(void) {
    ygr_sso_str_t res;
    memset(&res, 0, sizeof(res));
    size_t n = strlen(g_short_board);
    if (n > 22) n = 22;
    memcpy(res.raw, g_short_board, n);
    res.raw[23] = (char)n;
    return res;
}

static int hooked_pdp_limit(void) { return 5; }

static int (*orig_set_hw_model)(const char *) = NULL;
static int hooked_set_hw_model(const char *hw_name) {
    if (hw_name != NULL) {
        if (strcmp(hw_name, "D101AP") == 0) hw_name = "D201AP";
        else if (strcmp(hw_name, "D111AP") == 0) hw_name = "D211AP";
        else if (strcmp(hw_name, "D10AP") == 0 || strcmp(hw_name, "D11AP") == 0) hw_name = "J208AP";
    }
    return orig_set_hw_model(hw_name);
}

static void on_kcd_loaded(const struct mach_header *mh, intptr_t slide) {
    (void)slide;
    if (g_kcd_applied) return;
    uint8_t *img_base = locate_loaded_image("/libCommCenterKCommandDrivers.dylib");
    if (!img_base || (const void *)img_base != (const void *)mh) return;
    g_kcd_applied = true;

    static const uint64_t kLteRelOffs[2] = { 0x92424ULL, 0x92468ULL };
    bool lte_valid = true;
    for (int i = 0; i < 2; i++) {
        uint32_t *ins = (uint32_t *)(img_base + kLteRelOffs[i]);
        if (ins[0] != 0x12003ec0u || ins[-1] != 0x36000088u || (ins[1] >> 26) != 0x25u) {
            lte_valid = false;
        }
    }
    if (lte_valid) {
        uint32_t repl = 0x110006c0u;
        for (int i = 0; i < 2; i++) {
            write_code_block((uint32_t *)(img_base + kLteRelOffs[i]), &repl, 1);
        }
    }

    if (access("/var/yigitzra1n/novolte", F_OK) == 0) {
        static const uint64_t kNoVolteOffs[2] = { 0xfbac8ULL, 0xfbbacULL };
        bool nv_valid = true;
        for (int i = 0; i < 2; i++) {
            uint32_t *ins = (uint32_t *)(img_base + kNoVolteOffs[i]);
            if (ins[-1] != 0x71000abfu || ins[0] != 0x52800068u || ins[1] != 0x1a9f0108u) {
                nv_valid = false;
            }
        }
        if (nv_valid) {
            uint32_t repl = 0x52800008u;
            for (int i = 0; i < 2; i++) {
                write_code_block((uint32_t *)(img_base + kNoVolteOffs[i]), &repl, 1);
            }
        }
    }
}

typedef struct {
    void **version_cf;
    void **filename_cf;
    void *bundle_dir;
    uint8_t *kind_out;
} ygr_pri_result_t;

typedef struct { uint64_t w0, w1, w2; } ygr_str24_t;

static int (*orig_pri_lookup)(ygr_pri_result_t *, void *, void *, uint64_t, void *, void *) = NULL;
static int (*orig_gri_lookup)(void *, void *, void *, int, int, void *) = NULL;
static ygr_str24_t (*orig_bundle_link1)(int, int) = NULL;
static ygr_str24_t (*orig_bundle_link2)(int, int) = NULL;

static bool cf_string_matches(void *cf_str, const char *expected) {
    resolve_runtime_syms();
    if (!cf_str || !g_rt.to_cstr) return false;
    char tmp[64];
    if (!g_rt.to_cstr(cf_str, tmp, sizeof(tmp), YGR_CF_UTF8_ENC)) return false;
    return strcmp(tmp, expected) == 0;
}

static bool read_two_line_meta(const char *meta_path, char *out_first, size_t cap_first, char *out_second, size_t cap_second) {
    int fd = open(meta_path, O_RDONLY);
    if (fd < 0) return false;
    char raw[200];
    ssize_t got = read(fd, raw, sizeof(raw) - 1);
    close(fd);
    if (got <= 0) return false;
    raw[got] = '\0';

    char *nl1 = strchr(raw, '\n');
    if (!nl1) return false;
    *nl1 = '\0';
    char *second = nl1 + 1;
    char *nl2 = strchr(second, '\n');
    if (nl2) *nl2 = '\0';
    if (raw[0] == '\0' || second[0] == '\0') return false;

    snprintf(out_first, cap_first, "%s", raw);
    snprintf(out_second, cap_second, "%s", second);
    return true;
}

static int hooked_pri_lookup(ygr_pri_result_t *out, void *name_key, void *ver_key, uint64_t pri_kind, void *dir_cpp, void *cb) {
    int orig_rc = orig_pri_lookup(out, name_key, ver_key, pri_kind, dir_cpp, cb);
    if (orig_rc != 0 || !cf_string_matches(name_key, "DerPriFileName")) return orig_rc;

    const uint8_t *bytes = (const uint8_t *)dir_cpp;
    const char *dir_cstr = (bytes[23] & 0x80) ? *(const char *const *)dir_cpp : (const char *)dir_cpp;
    if (!dir_cstr || dir_cstr[0] == '\0') return orig_rc;

    char resolved[1024];
    const char *canonical = realpath(dir_cstr, resolved) ? resolved : dir_cstr;
    const char *leaf = strrchr(canonical, '/');
    leaf = (leaf && leaf[1]) ? (leaf + 1) : canonical;

    char staged_dir[256];
    char meta_file[300];
    snprintf(staged_dir, sizeof(staged_dir), YGR_CELL_DATA_ROOT "/pri/%s", leaf);
    snprintf(meta_file, sizeof(meta_file), "%s/pri", staged_dir);

    char pri_name[128], pri_ver[128];
    if (!read_two_line_meta(meta_file, pri_name, sizeof(pri_name), pri_ver, sizeof(pri_ver))) return orig_rc;

    resolve_runtime_syms();
    if (!g_rt.create_str || !g_rt.release_obj || !g_rt.std_assign) return orig_rc;

    if (*out->filename_cf) g_rt.release_obj(*out->filename_cf);
    if (*out->version_cf) g_rt.release_obj(*out->version_cf);
    *out->filename_cf = g_rt.create_str(NULL, pri_name, YGR_CF_UTF8_ENC);
    *out->version_cf = g_rt.create_str(NULL, pri_ver, YGR_CF_UTF8_ENC);
    g_rt.std_assign(out->bundle_dir, staged_dir);
    *out->kind_out = (uint8_t)pri_kind;
    return 1;
}

static int hooked_gri_lookup(void *ctx, void *k1, void *k2, int kind, int fmt, void *out_vec) {
    int orig_rc = orig_gri_lookup(ctx, k1, k2, kind, fmt, out_vec);
    if ((orig_rc & 1) || kind != 4 || fmt != 1) return orig_rc;

    char gri_name[128], gri_ver[128];
    if (!read_two_line_meta(YGR_CELL_DATA_ROOT "/gri", gri_name, sizeof(gri_name), gri_ver, sizeof(gri_ver))) {
        return orig_rc;
    }

    resolve_runtime_syms();
    uint8_t *cc_base = locate_loaded_image("/CommCenter");
    if (!g_rt.create_str || !g_rt.release_obj || !cc_base) return orig_rc;

    struct { void *fname; void *fver; uint8_t format_id; } item = {
        g_rt.create_str(NULL, gri_name, YGR_CF_UTF8_ENC),
        g_rt.create_str(NULL, gri_ver, YGR_CF_UTF8_ENC),
        (uint8_t)fmt,
    };
    void (*vec_push)(void *, void *) = (void (*)(void *, void *))(cc_base + 0x5ccb1cULL);
    vec_push(out_vec, &item);
    if (item.fname) g_rt.release_obj(item.fname);
    if (item.fver) g_rt.release_obj(item.fver);
    return 1;
}

static ygr_str24_t fallback_carrier_bundle(ygr_str24_t path_val, int kind) {
    if (kind != 4) return path_val;
    const char *cstr = ((int8_t)(path_val.w2 >> 56) < 0) ? (const char *)path_val.w0 : (const char *)&path_val;
    if (access(cstr, F_OK) == 0) return path_val;
    resolve_runtime_syms();
    if (g_rt.std_assign) {
        g_rt.std_assign(&path_val, "/System/Library/Carrier Bundles/iPhone/Default.bundle");
    }
    return path_val;
}

static ygr_str24_t hooked_bundle_link1(int kind, int slot) { return fallback_carrier_bundle(orig_bundle_link1(kind, slot), kind); }
static ygr_str24_t hooked_bundle_link2(int kind, int slot) { return fallback_carrier_bundle(orig_bundle_link2(kind, slot), kind); }

static bool decode_cap_slot(uint32_t *fn_words, uint64_t *slot_addr, bool *is_u32) {
    if (!fn_words) return false;
    if (fn_words[0] != 0xa9be4ff4u || fn_words[1] != 0xa9017bfdu) return false;
    if ((fn_words[3] & 0x9f000000u) != 0x90000000u || fn_words[5] != 0x08dffd08u) return false;
    if ((fn_words[6] & 0xff00001fu) != 0x36000008u || (fn_words[7] & 0x9f000000u) != 0x90000000u) return false;

    uint32_t ldr_op = fn_words[8];
    if ((ldr_op & 0xffc0001fu) == 0xb9400000u) *is_u32 = true;
    else if ((ldr_op & 0xffc0001fu) == 0x39400000u) *is_u32 = false;
    else return false;

    uint32_t adrp_op = fn_words[7];
    int64_t page_delta = ((int64_t)((((adrp_op >> 5) & 0x7ffffu) << 2) | ((adrp_op >> 29) & 3u)) << 43) >> 31;
    uint64_t page_base = ((uint64_t)&fn_words[7]) & ~0xfffULL;
    uint64_t page_off = ((ldr_op >> 10) & 0xfffu) * (*is_u32 ? 4ULL : 1ULL);
    *slot_addr = page_base + (uint64_t)page_delta + page_off;
    return true;
}

static void prime_cap(void *lib_tc, const char *sym) {
    uint32_t *fn_ptr = (uint32_t *)dlsym(lib_tc, sym);
    uint64_t slot = 0;
    bool is_u32 = false;
    if (decode_cap_slot(fn_ptr, &slot, &is_u32)) {
        (void)((int (*)(void))fn_ptr)();
    }
}

static void override_cap(void *lib_tc, const char *sym, int value) {
    uint32_t *fn_ptr = (uint32_t *)dlsym(lib_tc, sym);
    uint64_t slot = 0;
    bool is_u32 = false;
    if (!decode_cap_slot(fn_ptr, &slot, &is_u32)) return;
    (void)((int (*)(void))fn_ptr)();
    if (is_u32) *(volatile int *)slot = value;
    else *(volatile uint8_t *)slot = (uint8_t)value;
}

static const char *const kDisableDualSimCaps[] = {
    "_ZN12capabilities2ct14supportsGeminiEv",
    "_ZN12capabilities2ct18defaultVinylSlotIDEv",
    "_ZN12capabilities2ct23defaultDebugVinylSlotIDEv",
    "_ZN12capabilities2ct28firmwarePreflightVinylSlotIDEv",
    "_ZN12capabilities2ct40cellularPlanDeleteSupportedOnVinylSlotIDEv",
    "_ZN12capabilities2ct35defaultMobileEquipmentInfoCSNSlotIDEv",
    "_ZN12capabilities2ct27supportsVinylFirmwareUpdateEv",
    "_ZN12capabilities2ct26defaultVinylCardTypeToGSMAEv",
    "_ZN12capabilities2ct33supportsBundleUpdateFromVinylInfoEv",
    "_ZN12capabilities2ct26supportsRemoteCellularPlanEv",
    "_ZN12capabilities2ct26supportsLocalCellularPlanSignupEv",
    "_ZN12capabilities2ct33supportsSIMProvisioningAsSignupSourceEv",
    NULL,
};

__attribute__((constructor))
static void ygr_cellular_bootstrap(void) {
    if (access("/var/yigitzra1n/cellular_off", F_OK) == 0) return;

    char model_buf[32] = {0};
    size_t model_sz = sizeof(model_buf);
    if (sysctlbyname("hw.model", model_buf, &model_sz, NULL, 0) != 0) return;

    const char *mapped_radio = NULL;
    bool qualcomm = false;
    if (strcmp(model_buf, "D101AP") == 0) mapped_radio = "D201AP";
    else if (strcmp(model_buf, "D111AP") == 0) mapped_radio = "D211AP";
    else if (strcmp(model_buf, "D10AP") == 0 || strcmp(model_buf, "D11AP") == 0) {
        mapped_radio = "J208AP";
        qualcomm = true;
    } else {
        return;
    }

    size_t mlen = strlen(model_buf);
    if (mlen > 2 && strcmp(model_buf + mlen - 2, "AP") == 0) mlen -= 2;
    if (mlen >= sizeof(g_short_board)) mlen = sizeof(g_short_board) - 1;
    memcpy(g_short_board, model_buf, mlen);
    g_short_board[mlen] = '\0';

    void *lib_tu = dlopen("/usr/lib/libTelephonyUtilDynamic.dylib", RTLD_NOW);
    void *lib_tc = dlopen("/usr/lib/libTelephonyCapabilities.dylib", RTLD_NOW);
    if (!lib_tu || !lib_tc) return;

    const char *(*get_hw)(void) = dlsym(lib_tu, "TelephonyCapabilitiesGetHardwareModel");
    int (*set_hw)(const char *) = dlsym(lib_tu, "TelephonyCapabilitiesSetHardwareModelFromString");
    int (*get_prod)(void) = dlsym(lib_tu, "TelephonyRadiosGetProduct");
    int (*parse_hw)(const char *, void *) = dlsym(lib_tu, "TelephonyUtilParseHardwareModel");
    int (*det_radio)(void *) = dlsym(lib_tu, "TelephonyRadiosDetermineRadio");
    if (!get_hw || !set_hw || !get_prod || !parse_hw || !det_radio) return;

    const char *seed_model = qualcomm ? "D52gAP" : "D79AP";
    (void)get_hw();
    (void)get_prod();

    uint8_t parsed[16] = {0};
    if (parse_hw(seed_model, parsed)) {
        set_hw(seed_model);
        det_radio(parsed);
    }
    for (int i = 0; caps_ct[i] != NULL; i++) prime_cap(lib_tc, caps_ct[i]);
    for (int i = 0; kDisableDualSimCaps[i] != NULL; i++) override_cap(lib_tc, kDisableDualSimCaps[i], 0);

    override_cap(lib_tc, "_ZN12capabilities2ct24supportsExtendedLTEBandsEv", 0);
    if (qualcomm) {
        for (int i = 0; caps_ct[i] != NULL; i++) {
            if (strstr(caps_ct[i], "5G")) override_cap(lib_tc, caps_ct[i], 0);
        }
        override_cap(lib_tc, "_ZN12capabilities2ct25supportsDataQMIExtensionsEv", 0);
    } else {
        override_cap(lib_tc, "_ZN12capabilities2ct23supportsECDSASignaturesEv", 0);
        override_cap(lib_tc, "_ZN12capabilities2ct21supportsSHA2SignatureEv", 1);
    }

    set_hw(mapped_radio);
    attach_detour((uint32_t *)set_hw, (void *)hooked_set_hw_model, (void **)&orig_set_hw_model);
    memset(parsed, 0, sizeof(parsed));
    if (parse_hw(mapped_radio, parsed)) det_radio(parsed);
    for (int i = 0; caps_radio[i] != NULL; i++) prime_cap(lib_tc, caps_radio[i]);

    if (!qualcomm) {
        override_cap(lib_tc, "_ZN12capabilities5radio6chipIDEv", 0x65);
        override_cap(lib_tc, "_ZN12capabilities7updater17getProgrammerTypeEv", 2);
    }
    redirect_fn((uint32_t *)dlsym(lib_tc, "_ZN12capabilities2ct37compatibleHardwareConfigurationStringEv"), (void *)hooked_hw_cfg_str);
    redirect_fn((uint32_t *)dlsym(lib_tc, "_ZN12capabilities2ct24supportedPDPContextCountEv"), (void *)hooked_pdp_limit);

    if (!qualcomm) {
        _dyld_register_func_for_add_image(on_kcd_loaded);
        uint8_t *cc_base = locate_loaded_image("/CommCenter");
        if (cc_base != NULL) {
            uint32_t *band_call = (uint32_t *)(cc_base + 0x20a05cULL);
            if (access("/var/yigitzra1n/sendbands", F_OK) != 0 &&
                band_call[-2] == 0xd10103a2u && band_call[-1] == 0x52800041u &&
                band_call[0] == 0xd63f0100u && band_call[1] == 0xf85c83a1u) {
                uint32_t nop_ins = 0xd503201fu;
                write_code_block(band_call, &nop_ins, 1);
            }
            uint32_t *pri_fn = (uint32_t *)(cc_base + 0x5c5b90ULL);
            if (pri_fn[0] == 0xd10143ffu && pri_fn[1] == 0xa9015ff8u && pri_fn[2] == 0xa90257f6u && pri_fn[3] == 0xa9034ff4u) {
                attach_detour(pri_fn, (void *)hooked_pri_lookup, (void **)&orig_pri_lookup);
            }
            uint32_t *gri_fn = (uint32_t *)(cc_base + 0x5cae88ULL);
            if (gri_fn[0] == 0xd10203ffu && gri_fn[1] == 0xa9045ff8u && gri_fn[2] == 0xa90557f6u && gri_fn[3] == 0xa9064ff4u) {
                attach_detour(gri_fn, (void *)hooked_gri_lookup, (void **)&orig_gri_lookup);
            }
            uint32_t *lnk1 = (uint32_t *)(cc_base + 0x6a4340ULL);
            uint32_t *lnk2 = (uint32_t *)(cc_base + 0x6a4568ULL);
            if (lnk1[0] == 0xd10183ffu && lnk1[1] == 0xa9044ff4u && lnk2[0] == 0xd10203ffu && lnk2[1] == 0xa9064ff4u) {
                attach_detour(lnk1, (void *)hooked_bundle_link1, (void **)&orig_bundle_link1);
                attach_detour(lnk2, (void *)hooked_bundle_link2, (void **)&orig_bundle_link2);
            }
        }
    }
}

#include <CoreFoundation/CoreFoundation.h>
#include <dlfcn.h>
#include <fcntl.h>
#include <mach/mach.h>
#include <os/lock.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/sysctl.h>
#include <syslog.h>
#include <unistd.h>

#define YGR_IORETURN_UNSUPPORTED  ((kern_return_t)0xe00002c7u)
#define YGR_SPU_VTBL_SEND_OFFSET  0x50u
#define YGR_SPU_MAX_PAYLOAD       4096u
#define YGR_SPU_CACHE_CAP         32u
#define YGR_AOP_PAD_BYTES         12u

typedef struct {
    const char *tag;
    const char *product;
    const char *model;
    uint64_t product_type;
    uint8_t digest[20];
} ygr_board_profile_t;

/* Supported A10 impersonation targets for iOS 26 locationd / AOP compatibility. */
static const ygr_board_profile_t kBoardProfiles[] = {
    {
        "se2",
        "iPhone12,8",
        "D79AP",
        0x80bb21e1ULL,
        { 0xc4, 0x59, 0xfd, 0xb0, 0xee, 0xf4, 0x55, 0x58, 0x8d, 0xbc,
          0x6f, 0x58, 0x7c, 0x20, 0xa5, 0x37, 0x27, 0x92, 0xbb, 0xf8 },
    },
    {
        "iphone8",
        "iPhone10,1",
        "D20AP",
        0x89cccc92ULL,
        { 0xa9, 0xb0, 0x14, 0xbc, 0x70, 0xd7, 0xa9, 0x91, 0xa4, 0xdb,
          0x2d, 0x1a, 0x54, 0x15, 0x62, 0x86, 0x44, 0x26, 0xb3, 0x18 },
    },
};

static const ygr_board_profile_t *g_active_profile = NULL;

/* Explicit AOP vendor packet layouts between iOS 15 firmware and iOS 26 parsers. */
typedef struct __attribute__((packed)) {
    uint8_t body[88];
} ygr_aop15_type2_pkt_t;

typedef struct __attribute__((packed)) {
    uint8_t body[88];
    uint8_t pad[YGR_AOP_PAD_BYTES];
} ygr_aop26_type2_pkt_t;

typedef struct __attribute__((packed)) {
    uint8_t head[0x29];
    uint8_t tail[77 - 0x29];
} ygr_aop15_type24_pkt_t;

typedef struct __attribute__((packed)) {
    uint8_t head[0x29];
    uint8_t pad[YGR_AOP_PAD_BYTES];
    uint8_t tail[77 - 0x29];
} ygr_aop26_type24_pkt_t;

_Static_assert(sizeof(ygr_aop15_type2_pkt_t) == 88, "AOP15 type 2 packet size mismatch");
_Static_assert(sizeof(ygr_aop26_type2_pkt_t) == 100, "AOP26 type 2 packet size mismatch");
_Static_assert(sizeof(ygr_aop15_type24_pkt_t) == 77, "AOP15 type 24 packet size mismatch");
_Static_assert(sizeof(ygr_aop26_type24_pkt_t) == 89, "AOP26 type 24 packet size mismatch");

typedef union {
    ygr_aop26_type2_pkt_t type2;
    ygr_aop26_type24_pkt_t type24;
    uint8_t raw[128];
} ygr_aop_tls_buf_t;

static _Thread_local ygr_aop_tls_buf_t t_aop_xlate_buf;

static bool ygr_translate_aop_packet(const uint8_t *src, long src_len,
                                     uint8_t **dst_out, long *dst_len_out) {
    if (!src || src_len <= 0) return false;

    if (src_len == (long)sizeof(ygr_aop15_type2_pkt_t) && src[0] == 2u) {
        const ygr_aop15_type2_pkt_t *in = (const ygr_aop15_type2_pkt_t *)src;
        ygr_aop26_type2_pkt_t *out = &t_aop_xlate_buf.type2;
        memcpy(out->body, in->body, sizeof(in->body));
        memset(out->pad, 0, sizeof(out->pad));
        *dst_out = (uint8_t *)out;
        *dst_len_out = (long)sizeof(*out);
        return true;
    }

    if (src_len == (long)sizeof(ygr_aop15_type24_pkt_t) && src[0] == 24u) {
        const ygr_aop15_type24_pkt_t *in = (const ygr_aop15_type24_pkt_t *)src;
        ygr_aop26_type24_pkt_t *out = &t_aop_xlate_buf.type24;
        memcpy(out->head, in->head, sizeof(in->head));
        memset(out->pad, 0, sizeof(out->pad));
        memcpy(out->tail, in->tail, sizeof(in->tail));
        *dst_out = (uint8_t *)out;
        *dst_len_out = (long)sizeof(*out);
        return true;
    }

    return false;
}

extern int MGIsDeviceOfType(const void *digest);
extern uint64_t MGGetProductType(void);
extern CFTypeRef MGCopyAnswer(CFStringRef key, CFDictionaryRef opts);
extern int MGGetBoolAnswer(CFStringRef key);
extern void IOHIDEventGetVendorDefinedData(void *ev, uint8_t **data, long *len);

static int ygr_mg_is_device_of_type(const void *digest) {
    if (!g_active_profile || !digest) return MGIsDeviceOfType(digest);
    return memcmp(digest, g_active_profile->digest, sizeof(g_active_profile->digest)) == 0 ? 1 : 0;
}

static uint64_t ygr_mg_get_product_type(void) {
    return g_active_profile ? g_active_profile->product_type : MGGetProductType();
}

static CFTypeRef ygr_mg_copy_answer(CFStringRef key, CFDictionaryRef opts) {
    if (g_active_profile && key && CFGetTypeID(key) == CFStringGetTypeID()) {
        if (CFStringCompare(key, CFSTR("ProductType"), 0) == kCFCompareEqualTo) {
            return CFStringCreateWithCString(kCFAllocatorDefault, g_active_profile->product,
                                             kCFStringEncodingUTF8);
        }
        if (CFStringCompare(key, CFSTR("HWModelStr"), 0) == kCFCompareEqualTo) {
            return CFStringCreateWithCString(kCFAllocatorDefault, g_active_profile->model,
                                             kCFStringEncodingUTF8);
        }
        if (CFStringCompare(key, CFSTR("contains-cellular-radio"), 0) == kCFCompareEqualTo) {
            return kCFBooleanFalse;
        }
    }
    return MGCopyAnswer(key, opts);
}

static int ygr_mg_get_bool_answer(CFStringRef key) {
    if (g_active_profile && key && CFGetTypeID(key) == CFStringGetTypeID()) {
        if (CFStringCompare(key, CFSTR("contains-cellular-radio"), 0) == kCFCompareEqualTo) {
            return 0;
        }
    }
    return MGGetBoolAnswer(key);
}

static int ygr_sysctlbyname(const char *name, void *oldp, size_t *oldlenp,
                            void *newp, size_t newlen) {
    if (g_active_profile && !newp && name && oldlenp) {
        const char *value = NULL;
        if (strcmp(name, "hw.machine") == 0 || strcmp(name, "hw.product") == 0) {
            value = g_active_profile->product;
        } else if (strcmp(name, "hw.model") == 0 || strcmp(name, "hw.target") == 0) {
            value = g_active_profile->model;
        }
        if (value) {
            size_t need = strlen(value) + 1;
            if (!oldp) {
                *oldlenp = need;
                return 0;
            }
            if (*oldlenp < need) {
                *oldlenp = need;
                return -1;
            }
            memcpy(oldp, value, need);
            *oldlenp = need;
            return 0;
        }
    }
    return sysctlbyname(name, oldp, oldlenp, newp, newlen);
}

static void ygr_iohid_vendor_data(void *ev, uint8_t **data, long *len) {
    IOHIDEventGetVendorDefinedData(ev, data, len);
    if (!g_active_profile || !data || !*data || !len) return;

    uint8_t *xlated = NULL;
    long xlated_len = 0;
    if (ygr_translate_aop_packet(*data, *len, &xlated, &xlated_len)) {
        *data = xlated;
        *len = xlated_len;
    }
}

typedef struct {
    const void *replacement;
    const void *original;
} ygr_interpose_entry_t;

__attribute__((used, section("__DATA,__interpose")))
static const ygr_interpose_entry_t kSensorInterposes[] = {
    { (const void *)ygr_mg_is_device_of_type, (const void *)MGIsDeviceOfType },
    { (const void *)ygr_mg_get_product_type, (const void *)MGGetProductType },
    { (const void *)ygr_mg_copy_answer, (const void *)MGCopyAnswer },
    { (const void *)ygr_mg_get_bool_answer, (const void *)MGGetBoolAnswer },
    { (const void *)ygr_sysctlbyname, (const void *)sysctlbyname },
    { (const void *)ygr_iohid_vendor_data, (const void *)IOHIDEventGetVendorDefinedData },
};

/*
 * Bounded cache + O(log N) binary-search length negotiation for AppleSPULib
 * vtable +0x50 when iOS 15 AOP firmware rejects newer trailing command fields
 * with kIOReturnUnsupported (0xe00002c7).
 */
typedef kern_return_t (*ygr_spu_send_fn)(void *iface, const void *in_buf, size_t in_len,
                                         void *out_buf, size_t *out_len);

typedef enum {
    YGR_SPU_EMPTY = 0,
    YGR_SPU_FITTED = 1,
    YGR_SPU_UNFIXABLE = 2,
} ygr_spu_state_t;

typedef struct {
    uint8_t cmd_id;
    uint8_t state;
    uint16_t req_len;
    uint16_t fit_len;
} ygr_spu_cache_entry_t;

static ygr_spu_send_fn g_orig_spu_send = NULL;
static os_unfair_lock g_spu_lock = OS_UNFAIR_LOCK_INIT;
static ygr_spu_cache_entry_t g_spu_cache[YGR_SPU_CACHE_CAP];
static uint32_t g_spu_evict_idx = 0;

static ygr_spu_state_t spu_cache_lookup(uint8_t cmd_id, size_t req_len, size_t *fit_out) {
    if (req_len > UINT16_MAX) return YGR_SPU_EMPTY;
    ygr_spu_state_t st = YGR_SPU_EMPTY;
    os_unfair_lock_lock(&g_spu_lock);
    for (uint32_t i = 0; i < YGR_SPU_CACHE_CAP; i++) {
        const ygr_spu_cache_entry_t *e = &g_spu_cache[i];
        if (e->state != YGR_SPU_EMPTY && e->cmd_id == cmd_id && e->req_len == (uint16_t)req_len) {
            st = (ygr_spu_state_t)e->state;
            if (fit_out && st == YGR_SPU_FITTED) {
                *fit_out = (size_t)e->fit_len;
            }
            break;
        }
    }
    os_unfair_lock_unlock(&g_spu_lock);
    return st;
}

static void spu_cache_store(uint8_t cmd_id, size_t req_len, ygr_spu_state_t state, size_t fit_len) {
    if (req_len > UINT16_MAX || fit_len > UINT16_MAX) return;
    os_unfair_lock_lock(&g_spu_lock);
    uint32_t slot = YGR_SPU_CACHE_CAP;
    for (uint32_t i = 0; i < YGR_SPU_CACHE_CAP; i++) {
        if (g_spu_cache[i].state == YGR_SPU_EMPTY) {
            slot = i;
            break;
        }
        if (g_spu_cache[i].cmd_id == cmd_id && g_spu_cache[i].req_len == (uint16_t)req_len) {
            slot = i;
            break;
        }
    }
    if (slot == YGR_SPU_CACHE_CAP) {
        slot = g_spu_evict_idx++ & (YGR_SPU_CACHE_CAP - 1u);
    }
    g_spu_cache[slot].cmd_id = cmd_id;
    g_spu_cache[slot].state = (uint8_t)state;
    g_spu_cache[slot].req_len = (uint16_t)req_len;
    g_spu_cache[slot].fit_len = (uint16_t)fit_len;
    os_unfair_lock_unlock(&g_spu_lock);
}

static kern_return_t spu_negotiate_length(void *iface, const void *in_buf, size_t in_len,
                                          void *out_buf, size_t *out_len, size_t saved_out,
                                          uint8_t cmd_id) {
    /*
     * AOP firmware validates many command payloads with exact-equality checks
     * (in_len == expected), which is non-monotonic and breaks binary search.
     * Probe common 4-byte aligned shrink deltas first, then scan downward from
     * in_len - 1 to 1 (bounded by YGR_SPU_MAX_PAYLOAD and cached after first hit).
     * Stopping immediately on KERN_SUCCESS guarantees out_buf and *out_len are clean.
     */
    static const size_t kFastDeltas[] = { 4, 8, 12, 16, 20, 24, 28, 32, 36, 40, 48, 64 };
    kern_return_t last_err = YGR_IORETURN_UNSUPPORTED;

    for (size_t i = 0; i < sizeof(kFastDeltas) / sizeof(kFastDeltas[0]); i++) {
        if (in_len <= kFastDeltas[i]) continue;
        size_t cand = in_len - kFastDeltas[i];
        if (out_len) *out_len = saved_out;
        kern_return_t kr = g_orig_spu_send(iface, in_buf, cand, out_buf, out_len);
        if (kr == KERN_SUCCESS) {
            spu_cache_store(cmd_id, in_len, YGR_SPU_FITTED, cand);
            return KERN_SUCCESS;
        }
        if (kr != YGR_IORETURN_UNSUPPORTED) {
            last_err = kr;
            break;
        }
    }

    if (last_err == YGR_IORETURN_UNSUPPORTED) {
        for (size_t cand = in_len - 1; cand >= 1; cand--) {
            size_t delta = in_len - cand;
            bool already_tried = false;
            for (size_t i = 0; i < sizeof(kFastDeltas) / sizeof(kFastDeltas[0]); i++) {
                if (delta == kFastDeltas[i]) {
                    already_tried = true;
                    break;
                }
            }
            if (already_tried) continue;

            if (out_len) *out_len = saved_out;
            kern_return_t kr = g_orig_spu_send(iface, in_buf, cand, out_buf, out_len);
            if (kr == KERN_SUCCESS) {
                spu_cache_store(cmd_id, in_len, YGR_SPU_FITTED, cand);
                return KERN_SUCCESS;
            }
            if (kr != YGR_IORETURN_UNSUPPORTED) {
                last_err = kr;
                break;
            }
        }
    }

    spu_cache_store(cmd_id, in_len, YGR_SPU_UNFIXABLE, 0);
    return last_err;
}

static kern_return_t ygr_spu_send_hook(void *iface, const void *in_buf, size_t in_len,
                                       void *out_buf, size_t *out_len) {
    if (!in_buf || in_len == 0) {
        return g_orig_spu_send(iface, in_buf, in_len, out_buf, out_len);
    }

    uint8_t cmd_id = ((const uint8_t *)in_buf)[0];
    size_t cached_fit = 0;
    ygr_spu_state_t state = spu_cache_lookup(cmd_id, in_len, &cached_fit);
    size_t send_len = (state == YGR_SPU_FITTED && cached_fit > 0 && cached_fit < in_len)
                          ? cached_fit
                          : in_len;
    size_t saved_out = out_len ? *out_len : 0;

    kern_return_t kr = g_orig_spu_send(iface, in_buf, send_len, out_buf, out_len);
    if (kr == YGR_IORETURN_UNSUPPORTED && state == YGR_SPU_EMPTY &&
        in_len > 1 && in_len <= YGR_SPU_MAX_PAYLOAD) {
        return spu_negotiate_length(iface, in_buf, in_len, out_buf, out_len,
                                    saved_out, cmd_id);
    }
    return kr;
}

static void install_spu_send_hook(void) {
    void *handle = dlopen("/System/Library/Extensions/AppleSPU.kext/PlugIns/AppleSPULib.plugin/AppleSPULib", RTLD_LAZY);
    if (!handle) {
        handle = dlopen("/System/Library/PrivateFrameworks/AppleSPULib.framework/AppleSPULib", RTLD_LAZY);
    }
    void **vtbl = (void **)dlsym(handle ? handle : RTLD_DEFAULT, "_ZN22AppleSPUHIDDriverClass7vtbl_v1E");
    if (!vtbl) return;

    void **slot = (void **)((uint8_t *)vtbl + YGR_SPU_VTBL_SEND_OFFSET);
    if (!*slot || *slot == (void *)ygr_spu_send_hook) return;

    g_orig_spu_send = (ygr_spu_send_fn)(*slot);
    uintptr_t page = (uintptr_t)slot & ~(uintptr_t)0x3fffu;
    if (vm_protect(mach_task_self(), (vm_address_t)page, 0x4000, 0,
                   VM_PROT_READ | VM_PROT_WRITE | VM_PROT_COPY) == KERN_SUCCESS) {
        *slot = (void *)ygr_spu_send_hook;
        (void)vm_protect(mach_task_self(), (vm_address_t)page, 0x4000, 0, VM_PROT_READ);
    }
}

static void trim_token(char *buf) {
    for (char *p = buf; *p; p++) {
        if (*p == '\n' || *p == '\r' || *p == ' ' || *p == '\t') {
            *p = '\0';
            break;
        }
    }
}

static bool load_profile_override(char *out, size_t cap) {
    const char *env_tag = getenv("YGR_SENSORS_PROFILE");
    if (env_tag && env_tag[0]) {
        snprintf(out, cap, "%s", env_tag);
        trim_token(out);
        if (out[0]) return true;
    }

    static const char *const kOverrideFiles[] = {
        "/var/yigitzra1n/sensors_target",
        "/private/var/db/ygr_sensors_target",
        NULL,
    };
    for (int i = 0; kOverrideFiles[i]; i++) {
        int fd = open(kOverrideFiles[i], O_RDONLY);
        if (fd < 0) continue;
        ssize_t n = read(fd, out, cap - 1);
        close(fd);
        if (n <= 0) continue;
        out[n] = '\0';
        trim_token(out);
        if (out[0]) return true;
    }
    return false;
}

static const ygr_board_profile_t *find_profile_by_tag(const char *tag) {
    size_t count = sizeof(kBoardProfiles) / sizeof(kBoardProfiles[0]);
    for (size_t i = 0; i < count; i++) {
        if (strcmp(tag, kBoardProfiles[i].tag) == 0) {
            return &kBoardProfiles[i];
        }
    }
    return NULL;
}

__attribute__((constructor))
static void ygr_sensors_init(void) {
    char hw_model[32] = {0};
    size_t sz = sizeof(hw_model);
    if (sysctlbyname("hw.model", hw_model, &sz, NULL, 0) != 0) return;

    const ygr_board_profile_t *selected = NULL;
    if (strcmp(hw_model, "D101AP") == 0 || strcmp(hw_model, "D111AP") == 0) {
        selected = &kBoardProfiles[0]; /* se2 (D79AP / iPhone12,8) */
    } else if (strcmp(hw_model, "D10AP") == 0 || strcmp(hw_model, "D11AP") == 0) {
        selected = &kBoardProfiles[1]; /* iphone8 (D20AP / iPhone10,1) */
    } else {
        return;
    }

    char override_tag[32] = {0};
    if (load_profile_override(override_tag, sizeof(override_tag))) {
        if (strcmp(override_tag, "off") == 0) return;
        selected = find_profile_by_tag(override_tag);
        if (!selected) return;
    }

    g_active_profile = selected;
    install_spu_send_hook();
    syslog(LOG_NOTICE, "libygr_sensors: active profile=%s (%s/%s)",
           g_active_profile->tag, g_active_profile->product, g_active_profile->model);
}

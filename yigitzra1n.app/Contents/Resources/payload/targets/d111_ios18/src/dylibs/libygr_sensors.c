#include <CoreFoundation/CoreFoundation.h>
#include <dlfcn.h>
#include <mach/mach.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include <sys/sysctl.h>

static const char kIntelSpoofProduct[] = "iPhone12,8";
static const char kIntelSpoofModel[] = "D79AP";
static const uint32_t kIntelSpoofProductType = 0x80bb21e1u;
static const uint8_t kIntelSpoofDigest[20] = {
    0xc4, 0x59, 0xfd, 0xb0, 0xee, 0xf4, 0x55, 0x58, 0x8d, 0xbc,
    0x6f, 0x58, 0x7c, 0x20, 0xa5, 0x37, 0x27, 0x92, 0xbb, 0xf8
};

static bool g_active = false;

extern int MGIsDeviceOfType(const void *digest);
extern uint32_t MGGetProductType(void);
extern CFTypeRef MGCopyAnswer(CFStringRef key, CFDictionaryRef opts);
extern int MGGetBoolAnswer(CFStringRef key);
extern void IOHIDEventGetVendorDefinedData(void *ev, uint8_t **data, long *len);

static int ygr_MGIsDeviceOfType(const void *digest) {
    if (!g_active || !digest) return MGIsDeviceOfType(digest);
    return memcmp(digest, kIntelSpoofDigest, sizeof(kIntelSpoofDigest)) == 0 ? 1 : 0;
}

static uint32_t ygr_MGGetProductType(void) {
    return g_active ? kIntelSpoofProductType : MGGetProductType();
}

static CFTypeRef ygr_MGCopyAnswer(CFStringRef key, CFDictionaryRef opts) {
    if (g_active && key) {
        if (CFStringCompare(key, CFSTR("ProductType"), 0) == kCFCompareEqualTo) {
            return CFStringCreateWithCString(kCFAllocatorDefault, kIntelSpoofProduct, kCFStringEncodingUTF8);
        }
        if (CFStringCompare(key, CFSTR("HWModelStr"), 0) == kCFCompareEqualTo) {
            return CFStringCreateWithCString(kCFAllocatorDefault, kIntelSpoofModel, kCFStringEncodingUTF8);
        }
        if (CFStringCompare(key, CFSTR("contains-cellular-radio"), 0) == kCFCompareEqualTo) {
            return kCFBooleanFalse;
        }
    }
    return MGCopyAnswer(key, opts);
}

static int ygr_MGGetBoolAnswer(CFStringRef key) {
    if (g_active && key && CFStringCompare(key, CFSTR("contains-cellular-radio"), 0) == kCFCompareEqualTo) {
        return 0;
    }
    return MGGetBoolAnswer(key);
}

static int ygr_sysctlbyname(const char *name, void *oldp, size_t *oldlenp, void *newp, size_t newlen) {
    if (g_active && !newp && name && oldlenp) {
        const char *val = NULL;
        if (strcmp(name, "hw.machine") == 0 || strcmp(name, "hw.product") == 0) {
            val = kIntelSpoofProduct;
        } else if (strcmp(name, "hw.model") == 0 || strcmp(name, "hw.target") == 0) {
            val = kIntelSpoofModel;
        }
        if (val) {
            size_t need = strlen(val) + 1;
            if (!oldp) {
                *oldlenp = need;
                return 0;
            }
            if (*oldlenp < need) {
                *oldlenp = need;
                return -1;
            }
            memcpy(oldp, val, need);
            *oldlenp = need;
            return 0;
        }
    }
    return sysctlbyname(name, oldp, oldlenp, newp, newlen);
}

static uint8_t g_hid_slab[64][128];
static uint32_t g_hid_cursor = 0;

static void ygr_IOHIDEventGetVendorDefinedData(void *ev, uint8_t **data, long *len) {
    IOHIDEventGetVendorDefinedData(ev, data, len);
    if (!g_active || !data || !*data || !len) return;
    if (*len == 88 && (*data)[0] == 2) {
        uint32_t idx = __atomic_fetch_add(&g_hid_cursor, 1, __ATOMIC_RELAXED) & 63u;
        memcpy(g_hid_slab[idx], *data, 88);
        memset(g_hid_slab[idx] + 88, 0, 12);
        *data = g_hid_slab[idx];
        *len = 100;
    } else if (*len == 77 && (*data)[0] == 24) {
        uint32_t idx = __atomic_fetch_add(&g_hid_cursor, 1, __ATOMIC_RELAXED) & 63u;
        memcpy(g_hid_slab[idx], *data, 0x29);
        memset(g_hid_slab[idx] + 0x29, 0, 12);
        memcpy(g_hid_slab[idx] + 0x35, (*data) + 0x29, 77 - 0x29);
        *data = g_hid_slab[idx];
        *len = 89;
    }
}

typedef struct {
    const void *replacement;
    const void *original;
} ygr_interpose_t;

__attribute__((used, section("__DATA,__interpose")))
static const ygr_interpose_t kSensorHooks[] = {
    { (const void *)ygr_MGIsDeviceOfType, (const void *)MGIsDeviceOfType },
    { (const void *)ygr_MGGetProductType, (const void *)MGGetProductType },
    { (const void *)ygr_MGCopyAnswer, (const void *)MGCopyAnswer },
    { (const void *)ygr_MGGetBoolAnswer, (const void *)MGGetBoolAnswer },
    { (const void *)ygr_sysctlbyname, (const void *)sysctlbyname },
    { (const void *)ygr_IOHIDEventGetVendorDefinedData, (const void *)IOHIDEventGetVendorDefinedData },
};

typedef int (*ygr_spu_cmd_fn)(void *self, uint32_t cmd, void *in_buf, uint32_t in_len, void *out_buf, uint32_t *out_len);
static ygr_spu_cmd_fn g_orig_spu_cmd = NULL;

typedef struct {
    uint32_t cmd;
    uint32_t in_len;
    int32_t mapped_len;
    uint8_t valid;
} ygr_spu_slot_t;

static ygr_spu_slot_t g_spu_table[64];

static int32_t lookup_spu_len(uint32_t cmd, uint32_t in_len) {
    for (int i = 0; i < 64; i++) {
        if (g_spu_table[i].valid && g_spu_table[i].cmd == cmd && g_spu_table[i].in_len == in_len) {
            return g_spu_table[i].mapped_len;
        }
    }
    return 0;
}

static void cache_spu_len(uint32_t cmd, uint32_t in_len, int32_t mapped_len) {
    for (int i = 0; i < 64; i++) {
        if (!g_spu_table[i].valid || (g_spu_table[i].cmd == cmd && g_spu_table[i].in_len == in_len)) {
            g_spu_table[i].cmd = cmd;
            g_spu_table[i].in_len = in_len;
            g_spu_table[i].mapped_len = mapped_len;
            g_spu_table[i].valid = 1;
            return;
        }
    }
}

static int ygr_spu_send(void *self, uint32_t cmd, void *in_buf, uint32_t in_len, void *out_buf, uint32_t *out_len) {
    if (in_len <= 4096) {
        int32_t cached = lookup_spu_len(cmd, in_len);
        if (cached > 0) return g_orig_spu_cmd(self, cmd, in_buf, (uint32_t)cached, out_buf, out_len);
        if (cached < 0) return (int)0xe00002c7;
    }
    int rc = g_orig_spu_cmd(self, cmd, in_buf, in_len, out_buf, out_len);
    if (rc == (int)0xe00002c7 && in_len > 1 && in_len <= 4096) {
        for (uint32_t l = in_len - 1; l >= 1; l--) {
            int rc2 = g_orig_spu_cmd(self, cmd, in_buf, l, out_buf, out_len);
            if (rc2 == 0) {
                cache_spu_len(cmd, in_len, (int32_t)l);
                return 0;
            }
            if (rc2 != (int)0xe00002c7) {
                cache_spu_len(cmd, in_len, -1);
                return rc2;
            }
        }
        cache_spu_len(cmd, in_len, -1);
    }
    return rc;
}

static void install_spu_hook(void) {
    void *h = dlopen("/System/Library/Extensions/AppleSPU.kext/PlugIns/AppleSPULib.plugin/AppleSPULib", RTLD_LAZY);
    if (!h) h = dlopen("/System/Library/PrivateFrameworks/AppleSPULib.framework/AppleSPULib", RTLD_LAZY);
    void **vt = (void **)dlsym(h ? h : RTLD_DEFAULT, "_ZN22AppleSPUHIDDriverClass7vtbl_v1E");
    if (!vt) return;
    void **slot = &vt[0xc0 / sizeof(void *)];
    g_orig_spu_cmd = (ygr_spu_cmd_fn)(*slot);
    if (!g_orig_spu_cmd) return;
    uintptr_t page = (uintptr_t)slot & ~(uintptr_t)0x3fff;
    if (vm_protect(mach_task_self(), page, 0x4000, 0, VM_PROT_READ | VM_PROT_WRITE | VM_PROT_COPY) == KERN_SUCCESS) {
        *slot = (void *)ygr_spu_send;
    }
}

__attribute__((constructor))
static void ygr_sensors_bootstrap(void) {
    char hw[32] = {0};
    size_t sz = sizeof(hw);
    if (sysctlbyname("hw.model", hw, &sz, NULL, 0) != 0) return;
    if (strcmp(hw, "D101AP") != 0 && strcmp(hw, "D111AP") != 0) return;
    g_active = true;
    install_spu_hook();
}

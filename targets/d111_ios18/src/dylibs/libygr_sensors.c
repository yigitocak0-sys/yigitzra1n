#include <CoreFoundation/CoreFoundation.h>
#include <dlfcn.h>
#include <mach/mach.h>
#include <stdint.h>
#include <string.h>
#include <sys/sysctl.h>

typedef struct {
    const char *product;
    const char *model;
    uint32_t pt;
    uint8_t digest[20];
} YgrDevId;

static const YgrDevId kIdSE2 = {
    "iPhone12,8", "D79AP", 0x80bb21e1u,
    { 0xc4,0x59,0xfd,0xb0,0xee,0xf4,0x55,0x58,0x8d,0xbc,0x6f,0x58,0x7c,0x20,0xa5,0x37,0x27,0x92,0xbb,0xf8 }
};
static const YgrDevId kIdIP8 = {
    "iPhone10,1", "D20AP", 0x89cccc92u,
    { 0xa9,0xb0,0x14,0xbc,0x70,0xd7,0xa9,0x91,0xa4,0xdb,0x2d,0x1a,0x54,0x15,0x62,0x86,0x44,0x26,0xb3,0x18 }
};

static const YgrDevId *g_target = &kIdSE2;
static int g_enabled = 1;

extern int MGIsDeviceOfType(const void *digest);
extern uint32_t MGGetProductType(void);
extern CFTypeRef MGCopyAnswer(CFStringRef key, CFDictionaryRef opts);
extern int MGGetBoolAnswer(CFStringRef key);
extern void IOHIDEventGetVendorDefinedData(void *ev, uint8_t **data, long *len);

static int my_MGIsDeviceOfType(const void *d) {
    if (!g_enabled || !d) return MGIsDeviceOfType(d);
    return memcmp(d, g_target->digest, 20) == 0 ? 1 : 0;
}

static uint32_t my_MGGetProductType(void) {
    return g_enabled ? g_target->pt : MGGetProductType();
}

static CFTypeRef my_MGCopyAnswer(CFStringRef key, CFDictionaryRef opts) {
    if (g_enabled && key) {
        if (CFStringCompare(key, CFSTR("ProductType"), 0) == kCFCompareEqualTo)
            return CFStringCreateWithCString(kCFAllocatorDefault, g_target->product, kCFStringEncodingUTF8);
        if (CFStringCompare(key, CFSTR("HWModelStr"), 0) == kCFCompareEqualTo)
            return CFStringCreateWithCString(kCFAllocatorDefault, g_target->model, kCFStringEncodingUTF8);
        if (CFStringCompare(key, CFSTR("contains-cellular-radio"), 0) == kCFCompareEqualTo)
            return kCFBooleanFalse;
    }
    return MGCopyAnswer(key, opts);
}

static int my_MGGetBoolAnswer(CFStringRef key) {
    if (g_enabled && key && CFStringCompare(key, CFSTR("contains-cellular-radio"), 0) == kCFCompareEqualTo)
        return 0;
    return MGGetBoolAnswer(key);
}

static int my_sysctlbyname(const char *name, void *oldp, size_t *oldlenp, void *newp, size_t newlen) {
    if (g_enabled && !newp && name && oldlenp) {
        const char *rep = NULL;
        if (!strcmp(name, "hw.machine") || !strcmp(name, "hw.product")) rep = g_target->product;
        else if (!strcmp(name, "hw.model") || !strcmp(name, "hw.target")) rep = g_target->model;
        if (rep) {
            size_t need = strlen(rep) + 1;
            if (!oldp) { *oldlenp = need; return 0; }
            if (*oldlenp < need) { *oldlenp = need; return -1; }
            memcpy(oldp, rep, need);
            *oldlenp = need;
            return 0;
        }
    }
    return sysctlbyname(name, oldp, oldlenp, newp, newlen);
}

static uint8_t g_ring[64][128];
static unsigned int g_ring_idx = 0;

static void my_IOHIDEventGetVendorDefinedData(void *ev, uint8_t **data, long *len) {
    IOHIDEventGetVendorDefinedData(ev, data, len);
    if (!g_enabled || !data || !*data || !len) return;
    if (*len == 88 && (*data)[0] == 2) {
        unsigned int slot = __atomic_fetch_add(&g_ring_idx, 1, __ATOMIC_RELAXED) & 63;
        memcpy(g_ring[slot], *data, 88);
        memset(g_ring[slot] + 88, 0, 12);
        *data = g_ring[slot];
        *len = 100;
    } else if (*len == 77 && (*data)[0] == 24) {
        unsigned int slot = __atomic_fetch_add(&g_ring_idx, 1, __ATOMIC_RELAXED) & 63;
        memcpy(g_ring[slot], *data, 0x29);
        memset(g_ring[slot] + 0x29, 0, 12);
        memcpy(g_ring[slot] + 0x35, (*data) + 0x29, 77 - 0x29);
        *data = g_ring[slot];
        *len = 89;
    }
}

typedef struct { const void *replacement; const void *original; } Interpose;
__attribute__((used, section("__DATA,__interpose")))
static const Interpose kInterposes[] = {
    { (const void *)my_MGIsDeviceOfType, (const void *)MGIsDeviceOfType },
    { (const void *)my_MGGetProductType, (const void *)MGGetProductType },
    { (const void *)my_MGCopyAnswer, (const void *)MGCopyAnswer },
    { (const void *)my_MGGetBoolAnswer, (const void *)MGGetBoolAnswer },
    { (const void *)my_sysctlbyname, (const void *)sysctlbyname },
    { (const void *)my_IOHIDEventGetVendorDefinedData, (const void *)IOHIDEventGetVendorDefinedData },
};

typedef int (*spu_send_fn)(void *self, uint32_t cmd, void *in_buf, uint32_t in_len, void *out_buf, uint32_t *out_len);
static spu_send_fn orig_spu_send = NULL;

typedef struct {
    uint32_t cmd;
    uint32_t orig_len;
    int32_t fit_len;
    uint32_t used;
} SpuCacheEntry;

static SpuCacheEntry g_spu_cache[64];

static int32_t spu_cache_lookup(uint32_t cmd, uint32_t orig_len) {
    for (int i = 0; i < 64; i++) {
        if (g_spu_cache[i].used && g_spu_cache[i].cmd == cmd && g_spu_cache[i].orig_len == orig_len) {
            return g_spu_cache[i].fit_len;
        }
    }
    return 0;
}

static void spu_cache_store(uint32_t cmd, uint32_t orig_len, int32_t fit_len) {
    for (int i = 0; i < 64; i++) {
        if (!g_spu_cache[i].used || (g_spu_cache[i].cmd == cmd && g_spu_cache[i].orig_len == orig_len)) {
            g_spu_cache[i].cmd = cmd;
            g_spu_cache[i].orig_len = orig_len;
            g_spu_cache[i].fit_len = fit_len;
            g_spu_cache[i].used = 1;
            return;
        }
    }
}

static int my_spu_send(void *self, uint32_t cmd, void *in_buf, uint32_t in_len, void *out_buf, uint32_t *out_len) {
    if (in_len <= 4096) {
        int32_t cached = spu_cache_lookup(cmd, in_len);
        if (cached > 0) {
            return orig_spu_send(self, cmd, in_buf, (uint32_t)cached, out_buf, out_len);
        }
        if (cached < 0) {
            return (int)0xe00002c7;
        }
    }
    int r = orig_spu_send(self, cmd, in_buf, in_len, out_buf, out_len);
    if (r == (int)0xe00002c7 && in_len > 1 && in_len <= 4096) {
        for (uint32_t l = in_len - 1; l >= 1; l--) {
            int r2 = orig_spu_send(self, cmd, in_buf, l, out_buf, out_len);
            if (r2 == 0) {
                spu_cache_store(cmd, in_len, (int32_t)l);
                return 0;
            }
            if (r2 != (int)0xe00002c7) {
                spu_cache_store(cmd, in_len, -1);
                return r2;
            }
        }
        spu_cache_store(cmd, in_len, -1);
    }
    return r;
}

static void patch_spu_vtable(void) {
    void *h = dlopen("/System/Library/Extensions/AppleSPU.kext/PlugIns/AppleSPULib.plugin/AppleSPULib", RTLD_LAZY);
    if (!h) h = dlopen("/System/Library/PrivateFrameworks/AppleSPULib.framework/AppleSPULib", RTLD_LAZY);
    void **vt = (void **)dlsym(h ? h : RTLD_DEFAULT, "_ZN22AppleSPUHIDDriverClass7vtbl_v1E");
    if (!vt) return;
    void **slot = &vt[0x50 / sizeof(void *)];
    orig_spu_send = (spu_send_fn)(*slot);
    if (!orig_spu_send) return;
    uintptr_t pg = (uintptr_t)slot & ~(uintptr_t)0x3fff;
    if (vm_protect(mach_task_self(), pg, 0x4000, 0, VM_PROT_READ | VM_PROT_WRITE | VM_PROT_COPY) == KERN_SUCCESS) {
        *slot = (void *)my_spu_send;
    }
}

__attribute__((constructor))
static void ygr_sensors_init(void) {
    char hw[32] = {0};
    size_t sz = sizeof(hw);
    if (sysctlbyname("hw.model", hw, &sz, NULL, 0) == 0) {
        if (!strcmp(hw, "D10AP") || !strcmp(hw, "D11AP")) g_target = &kIdIP8;
    }
    patch_spu_vtable();
}

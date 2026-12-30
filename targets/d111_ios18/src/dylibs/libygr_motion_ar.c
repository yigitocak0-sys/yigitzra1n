#include <dlfcn.h>
#include <mach-o/dyld.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/sysctl.h>

typedef void (*ygr_mshook_fn)(void *symbol, void *replace, void **result);
typedef void (*ygr_hid_vd_fn)(void *ev, uint8_t **data, long *len);
typedef int (*ygr_cv3d_hw_fn)(void);

static ygr_mshook_fn g_ms_hook = NULL;
static ygr_hid_vd_fn g_orig_hid_vd = NULL;
static ygr_cv3d_hw_fn g_orig_cv3d_hw = NULL;

static int g_target_cv3d_hw = -1;
static volatile int g_hid_hooked = 0;
static volatile int g_cv3d_hooked = 0;

static uint8_t g_hid_slab[64][128];
static uint32_t g_hid_cursor = 0;

static void ygr_hid_vd_hook(void *ev, uint8_t **data, long *len) {
    if (!g_orig_hid_vd) return;
    g_orig_hid_vd(ev, data, len);
    if (!data || !*data || !len) return;
    long n = *len;
    if (n == 88 && (*data)[0] == 2) {
        uint32_t idx = __atomic_fetch_add(&g_hid_cursor, 1, __ATOMIC_RELAXED) & 63u;
        memcpy(g_hid_slab[idx], *data, 88);
        memset(g_hid_slab[idx] + 88, 0, 12);
        *data = g_hid_slab[idx];
        *len = 100;
    } else if (n == 77 && (*data)[0] == 24) {
        uint32_t idx = __atomic_fetch_add(&g_hid_cursor, 1, __ATOMIC_RELAXED) & 63u;
        memcpy(g_hid_slab[idx], *data, 0x29);
        memset(g_hid_slab[idx] + 0x29, 0, 12);
        memcpy(g_hid_slab[idx] + 0x35, (*data) + 0x29, 77 - 0x29);
        *data = g_hid_slab[idx];
        *len = 89;
    }
}

static int ygr_cv3d_hw_hook(void) {
    int r = g_orig_cv3d_hw ? g_orig_cv3d_hw() : -1;
    if (r < 0 && g_target_cv3d_hw >= 0) {
        return g_target_cv3d_hw;
    }
    return r;
}

static void try_hook_hid(void) {
    if (__atomic_load_n(&g_hid_hooked, __ATOMIC_ACQUIRE) || !g_ms_hook) return;
    void *io = dlopen("/System/Library/Frameworks/IOKit.framework/IOKit", RTLD_NOLOAD);
    if (!io) return;
    void *sym = dlsym(io, "IOHIDEventGetVendorDefinedData");
    if (!sym) return;
    if (__atomic_exchange_n(&g_hid_hooked, 1, __ATOMIC_ACQ_REL) == 0) {
        g_ms_hook(sym, (void *)ygr_hid_vd_hook, (void **)&g_orig_hid_vd);
    }
}

static void try_hook_cv3d(void) {
    if (__atomic_load_n(&g_cv3d_hooked, __ATOMIC_ACQUIRE) || !g_ms_hook || g_target_cv3d_hw < 0) return;
    void *cv = dlopen("/System/Library/PrivateFrameworks/AppleCV3D.framework/AppleCV3D", RTLD_NOLOAD);
    if (!cv) return;
    void *sym = dlsym(cv, "CV3DSLAMCalibrationDetectRuntimeHardware");
    if (!sym) return;
    if (__atomic_exchange_n(&g_cv3d_hooked, 1, __ATOMIC_ACQ_REL) == 0) {
        g_ms_hook(sym, (void *)ygr_cv3d_hw_hook, (void **)&g_orig_cv3d_hw);
    }
}

static void on_image_added(const struct mach_header *mh, intptr_t slide) {
    (void)mh;
    (void)slide;
    if (!__atomic_load_n(&g_hid_hooked, __ATOMIC_RELAXED)) try_hook_hid();
    if (g_target_cv3d_hw >= 0 && !__atomic_load_n(&g_cv3d_hooked, __ATOMIC_RELAXED)) try_hook_cv3d();
}

__attribute__((constructor))
static void ygr_motion_ar_bootstrap(void) {
    const char *prog = getprogname();
    if (prog && (strcmp(prog, "locationd") == 0 ||
                 strcmp(prog, "SpringBoard") == 0 ||
                 strcmp(prog, "backboardd") == 0 ||
                 strcmp(prog, "runningboardd") == 0)) {
        return;
    }

    char hw[32] = {0};
    size_t sz = sizeof(hw);
    if (sysctlbyname("hw.model", hw, &sz, NULL, 0) != 0) return;

    bool is_a10 = false;
    if (strcmp(hw, "D101AP") == 0) {
        is_a10 = true;
        g_target_cv3d_hw = 6;
    } else if (strcmp(hw, "D111AP") == 0) {
        is_a10 = true;
        g_target_cv3d_hw = 7;
    } else if (strcmp(hw, "D10AP") == 0 || strcmp(hw, "D11AP") == 0) {
        is_a10 = true;
        g_target_cv3d_hw = -1;
    }
    if (!is_a10) return;

    void *ek = dlopen("/var/jb/usr/lib/libellekit.dylib", RTLD_NOW);
    if (!ek) return;
    g_ms_hook = (ygr_mshook_fn)dlsym(ek, "MSHookFunction");
    if (!g_ms_hook) return;

    try_hook_hid();
    try_hook_cv3d();
    _dyld_register_func_for_add_image(on_image_added);
}

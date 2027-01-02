#include <dispatch/dispatch.h>
#include <dlfcn.h>
#include <mach-o/dyld.h>
#include <objc/message.h>
#include <objc/runtime.h>
#include <os/lock.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/sysctl.h>
#include <syslog.h>

#define YGR_AOP_PAD_LEN      12u
#define YGR_TLS_RING_SLOTS   16u
#define YGR_GRAVITY_TAU_SEC  0.12
#define YGR_DT_MIN_SEC       0.005
#define YGR_DT_MAX_SEC       0.100
#define YGR_DT_DEFAULT_SEC   0.020

extern void IOHIDEventGetVendorDefinedData(const void *ev, uint8_t **data, long *len);

typedef void (*ygr_mshook_fn)(void *symbol, void *replace, void **result);
typedef void (*ygr_hid_vd_fn)(const void *ev, uint8_t **data, long *len);
typedef int (*ygr_cv3d_hw_fn)(void);

typedef struct {
    double x;
    double y;
    double z;
} ygr_vec3_t;

typedef struct {
    double x;
    double y;
    double z;
    int accuracy;
} ygr_mag_field_t;

typedef struct __attribute__((packed)) {
    uint8_t body[88];
} ygr_aop15_pkt2_t;

typedef struct __attribute__((packed)) {
    uint8_t body[88];
    uint8_t pad[YGR_AOP_PAD_LEN];
} ygr_aop26_pkt2_t;

typedef struct __attribute__((packed)) {
    uint8_t head[0x29];
    uint8_t tail[77 - 0x29];
} ygr_aop15_pkt24_t;

typedef struct __attribute__((packed)) {
    uint8_t head[0x29];
    uint8_t pad[YGR_AOP_PAD_LEN];
    uint8_t tail[77 - 0x29];
} ygr_aop26_pkt24_t;

_Static_assert(sizeof(ygr_aop26_pkt2_t) == 100, "AOP18 type 2 layout mismatch");
_Static_assert(sizeof(ygr_aop26_pkt24_t) == 89, "AOP18 type 24 layout mismatch");

typedef union {
    ygr_aop26_pkt2_t pkt2;
    ygr_aop26_pkt24_t pkt24;
    uint8_t raw[128];
} ygr_motion_tls_buf_t;

static _Thread_local ygr_motion_tls_buf_t t_motion_ring[YGR_TLS_RING_SLOTS];
static _Thread_local uint32_t t_motion_ring_idx = 0;

static ygr_mshook_fn g_ms_hook = NULL;
static ygr_hid_vd_fn g_orig_hid_vd = NULL;
static ygr_cv3d_hw_fn g_orig_cv3d_hw = NULL;
static int g_target_cv3d_hw = -1;
static volatile int g_hid_hooked = 0;
static volatile int g_cv3d_hooked = 0;
static bool g_is_a10 = false;

static bool ygr_aop_expand_report(const uint8_t *src, long src_len,
                                  uint8_t **dst_out, long *dst_len_out) {
    if (!src || src_len <= 0) return false;
    uint32_t slot = t_motion_ring_idx++ & (YGR_TLS_RING_SLOTS - 1u);

    if (src_len == (long)sizeof(ygr_aop15_pkt2_t) && src[0] == 2u) {
        const ygr_aop15_pkt2_t *in = (const ygr_aop15_pkt2_t *)src;
        ygr_aop26_pkt2_t *out = &t_motion_ring[slot].pkt2;
        memcpy(out->body, in->body, sizeof(in->body));
        memset(out->pad, 0, sizeof(out->pad));
        *dst_out = (uint8_t *)out;
        *dst_len_out = (long)sizeof(*out);
        return true;
    }

    if (src_len == (long)sizeof(ygr_aop15_pkt24_t) && src[0] == 24u) {
        const ygr_aop15_pkt24_t *in = (const ygr_aop15_pkt24_t *)src;
        ygr_aop26_pkt24_t *out = &t_motion_ring[slot].pkt24;
        memcpy(out->head, in->head, sizeof(in->head));
        memset(out->pad, 0, sizeof(out->pad));
        memcpy(out->tail, in->tail, sizeof(in->tail));
        *dst_out = (uint8_t *)out;
        *dst_len_out = (long)sizeof(*out);
        return true;
    }

    return false;
}

static void ygr_iohid_vendor_data(const void *ev, uint8_t **data, long *len) {
    IOHIDEventGetVendorDefinedData(ev, data, len);
    if (!g_is_a10 || !data || !*data || !len) return;
    uint8_t *xlated = NULL;
    long xlated_len = 0;
    if (ygr_aop_expand_report(*data, *len, &xlated, &xlated_len)) {
        *data = xlated;
        *len = xlated_len;
    }
}

typedef struct {
    const void *replacement;
    const void *original;
} ygr_interpose_t;

__attribute__((used, section("__DATA,__interpose")))
static const ygr_interpose_t kMotionInterposes[] = {
    { (const void *)ygr_iohid_vendor_data, (const void *)IOHIDEventGetVendorDefinedData },
};

static void ygr_hid_vd_hook(const void *ev, uint8_t **data, long *len) {
    ygr_hid_vd_fn orig = __atomic_load_n(&g_orig_hid_vd, __ATOMIC_ACQUIRE);
    if (!orig) {
        IOHIDEventGetVendorDefinedData(ev, data, len);
        return;
    }
    orig(ev, data, len);
    if (!g_is_a10 || !data || !*data || !len) return;
    uint8_t *xlated = NULL;
    long xlated_len = 0;
    if (ygr_aop_expand_report(*data, *len, &xlated, &xlated_len)) {
        *data = xlated;
        *len = xlated_len;
    }
}

static int ygr_cv3d_hw_hook(void) {
    ygr_cv3d_hw_fn orig = __atomic_load_n(&g_orig_cv3d_hw, __ATOMIC_ACQUIRE);
    int r = orig ? orig() : -1;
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
        void *orig = NULL;
        g_ms_hook(sym, (void *)ygr_hid_vd_hook, &orig);
        __atomic_store_n(&g_orig_hid_vd, (ygr_hid_vd_fn)orig, __ATOMIC_RELEASE);
    }
}

static void try_hook_cv3d(void) {
    if (__atomic_load_n(&g_cv3d_hooked, __ATOMIC_ACQUIRE) || !g_ms_hook || g_target_cv3d_hw < 0) return;
    void *cv = dlopen("/System/Library/PrivateFrameworks/AppleCV3D.framework/AppleCV3D", RTLD_NOLOAD);
    if (!cv) return;
    void *sym = dlsym(cv, "CV3DSLAMCalibrationDetectRuntimeHardware");
    if (!sym) return;
    if (__atomic_exchange_n(&g_cv3d_hooked, 1, __ATOMIC_ACQ_REL) == 0) {
        void *orig = NULL;
        g_ms_hook(sym, (void *)ygr_cv3d_hw_hook, &orig);
        __atomic_store_n(&g_orig_cv3d_hw, (ygr_cv3d_hw_fn)orig, __ATOMIC_RELEASE);
    }
}

typedef struct {
    os_unfair_lock lock;
    os_unfair_lock synth_lock;
    id bridge_obj;
    id location_mgr;
    id accel_mgr;
    id synth_motion;
    ygr_vec3_t gravity;
    double last_accel_ts;
    double magnetic_heading;
    bool has_heading;
    bool start_queued;
    bool started;
    bool accel_started;
} ygr_compass_bridge_t;

static ygr_compass_bridge_t g_bridge = {
    .lock = OS_UNFAIR_LOCK_INIT,
    .synth_lock = OS_UNFAIR_LOCK_INIT,
    .bridge_obj = NULL,
    .location_mgr = NULL,
    .accel_mgr = NULL,
    .synth_motion = NULL,
    .gravity = { 0.0, 0.0, -1.0 },
    .last_accel_ts = -1.0,
    .magnetic_heading = -1.0,
    .has_heading = false,
    .start_queued = false,
    .started = false,
    .accel_started = false,
};

static IMP g_orig_cm_start_ref = NULL;
static IMP g_orig_cm_start_ref_q = NULL;
static IMP g_orig_dm_heading = NULL;
static IMP g_orig_dm_magfield = NULL;
static IMP g_orig_compass_dm = NULL;
static volatile int g_compass_hooked = 0;

static double ygr_clamp_dt(double dt) {
    if (dt < YGR_DT_MIN_SEC) return YGR_DT_MIN_SEC;
    if (dt > YGR_DT_MAX_SEC) return YGR_DT_MAX_SEC;
    return dt;
}

static void ygr_update_gravity_lpf_locked(ygr_vec3_t raw_accel, double sample_ts) {
    double dt = YGR_DT_DEFAULT_SEC;
    if (g_bridge.last_accel_ts >= 0.0 && sample_ts > g_bridge.last_accel_ts) {
        dt = ygr_clamp_dt(sample_ts - g_bridge.last_accel_ts);
    }
    if (sample_ts >= 0.0) {
        g_bridge.last_accel_ts = sample_ts;
    }

    double alpha = dt / (YGR_GRAVITY_TAU_SEC + dt);
    g_bridge.gravity.x += alpha * (raw_accel.x - g_bridge.gravity.x);
    g_bridge.gravity.y += alpha * (raw_accel.y - g_bridge.gravity.y);
    g_bridge.gravity.z += alpha * (raw_accel.z - g_bridge.gravity.z);
}

static void bridge_on_heading(id self, SEL _cmd, id manager, id heading_obj) {
    (void)self;
    (void)_cmd;
    (void)manager;
    if (!heading_obj) return;

    double heading = ((double (*)(id, SEL))objc_msgSend)(heading_obj,
                                                         sel_registerName("magneticHeading"));
    if (heading >= 0.0) {
        os_unfair_lock_lock(&g_bridge.lock);
        g_bridge.magnetic_heading = heading;
        g_bridge.has_heading = true;
        os_unfair_lock_unlock(&g_bridge.lock);
    }
}

static BOOL bridge_suppress_calibration(id self, SEL _cmd, id manager) {
    (void)self;
    (void)_cmd;
    (void)manager;
    return NO;
}

static Class ensure_bridge_class(void) {
    Class cls = objc_getClass("YGRCompassSensorBridge");
    if (cls) return cls;

    Class ns_obj = objc_getClass("NSObject");
    if (!ns_obj) return NULL;

    cls = objc_allocateClassPair(ns_obj, "YGRCompassSensorBridge", 0);
    if (!cls) return NULL;

    class_addMethod(cls, sel_registerName("locationManager:didUpdateHeading:"),
                    (IMP)bridge_on_heading, "v@:@@");
    class_addMethod(cls, sel_registerName("locationManagerShouldDisplayHeadingCalibration:"),
                    (IMP)bridge_suppress_calibration, "B@:@");
    objc_registerClassPair(cls);
    return cls;
}

static void bridge_start_on_main(void *ctx) {
    (void)ctx;
    os_unfair_lock_lock(&g_bridge.lock);
    if (g_bridge.started) {
        os_unfair_lock_unlock(&g_bridge.lock);
        return;
    }
    os_unfair_lock_unlock(&g_bridge.lock);

    (void)dlopen("/System/Library/Frameworks/CoreLocation.framework/CoreLocation", RTLD_LAZY);
    Class cl_cls = objc_getClass("CLLocationManager");
    Class bridge_cls = ensure_bridge_class();
    if (!cl_cls || !bridge_cls) {
        os_unfair_lock_lock(&g_bridge.lock);
        g_bridge.start_queued = false;
        os_unfair_lock_unlock(&g_bridge.lock);
        return;
    }

    id del_alloc = ((id (*)(id, SEL))objc_msgSend)((id)bridge_cls, sel_registerName("alloc"));
    id del_obj = ((id (*)(id, SEL))objc_msgSend)(del_alloc, sel_registerName("init"));
    id mgr_alloc = ((id (*)(id, SEL))objc_msgSend)((id)cl_cls, sel_registerName("alloc"));
    id mgr_obj = ((id (*)(id, SEL))objc_msgSend)(mgr_alloc, sel_registerName("init"));
    if (!del_obj || !mgr_obj) {
        os_unfair_lock_lock(&g_bridge.lock);
        g_bridge.start_queued = false;
        os_unfair_lock_unlock(&g_bridge.lock);
        return;
    }

    id acc_obj = NULL;
    Class cm_mgr_cls = objc_getClass("CMMotionManager");
    if (cm_mgr_cls) {
        id acc_alloc = ((id (*)(id, SEL))objc_msgSend)((id)cm_mgr_cls, sel_registerName("alloc"));
        acc_obj = ((id (*)(id, SEL))objc_msgSend)(acc_alloc, sel_registerName("init"));
        if (acc_obj) {
            ((void (*)(id, SEL, double))objc_msgSend)(acc_obj,
                                                     sel_registerName("setAccelerometerUpdateInterval:"),
                                                     YGR_DT_DEFAULT_SEC);
            ((void (*)(id, SEL))objc_msgSend)(acc_obj, sel_registerName("startAccelerometerUpdates"));
        }
    }

    id dm_obj = NULL;
    Class test_dm_cls = objc_getClass("CompassTestDeviceMotion");
    if (test_dm_cls &&
        class_getInstanceMethod(test_dm_cls, sel_registerName("setHeading:")) &&
        class_getInstanceMethod(test_dm_cls, sel_registerName("setGravity:"))) {
        id dm_alloc = ((id (*)(id, SEL))objc_msgSend)((id)test_dm_cls, sel_registerName("alloc"));
        dm_obj = ((id (*)(id, SEL))objc_msgSend)(dm_alloc, sel_registerName("init"));
    }

    os_unfair_lock_lock(&g_bridge.lock);
    g_bridge.bridge_obj = del_obj;
    g_bridge.location_mgr = mgr_obj;
    if (acc_obj) {
        g_bridge.accel_mgr = acc_obj;
        g_bridge.accel_started = true;
    }
    if (dm_obj) {
        g_bridge.synth_motion = dm_obj;
    }
    g_bridge.gravity.x = 0.0;
    g_bridge.gravity.y = 0.0;
    g_bridge.gravity.z = -1.0;
    g_bridge.last_accel_ts = -1.0;
    g_bridge.started = true;
    os_unfair_lock_unlock(&g_bridge.lock);

    ((void (*)(id, SEL, id))objc_msgSend)(mgr_obj, sel_registerName("setDelegate:"), del_obj);
    ((void (*)(id, SEL, double))objc_msgSend)(mgr_obj, sel_registerName("setHeadingFilter:"), 0.5);
    ((void (*)(id, SEL))objc_msgSend)(mgr_obj, sel_registerName("startUpdatingHeading"));
}

static void bridge_start_streams(void) {
    os_unfair_lock_lock(&g_bridge.lock);
    if (g_bridge.started || g_bridge.start_queued) {
        os_unfair_lock_unlock(&g_bridge.lock);
        return;
    }
    g_bridge.start_queued = true;
    os_unfair_lock_unlock(&g_bridge.lock);

    dispatch_async_f(dispatch_get_main_queue(), NULL, bridge_start_on_main);
}

static id bridge_synthesize_motion(void) {
    os_unfair_lock_lock(&g_bridge.lock);
    bool ready = g_bridge.has_heading;
    double heading = g_bridge.magnetic_heading;
    id acc_mgr = g_bridge.accel_mgr;
    id synth = g_bridge.synth_motion;
    os_unfair_lock_unlock(&g_bridge.lock);

    if (!ready || !synth) return NULL;

    ygr_vec3_t gravity;
    if (acc_mgr) {
        id sample = ((id (*)(id, SEL))objc_msgSend)(acc_mgr, sel_registerName("accelerometerData"));
        if (sample) {
            ygr_vec3_t accel = ((ygr_vec3_t (*)(id, SEL))objc_msgSend)(sample,
                                                                       sel_registerName("acceleration"));
            double ts = ((double (*)(id, SEL))objc_msgSend)(sample, sel_registerName("timestamp"));
            os_unfair_lock_lock(&g_bridge.lock);
            ygr_update_gravity_lpf_locked(accel, ts);
            gravity = g_bridge.gravity;
            os_unfair_lock_unlock(&g_bridge.lock);
        } else {
            os_unfair_lock_lock(&g_bridge.lock);
            gravity = g_bridge.gravity;
            os_unfair_lock_unlock(&g_bridge.lock);
        }
    } else {
        os_unfair_lock_lock(&g_bridge.lock);
        gravity = g_bridge.gravity;
        os_unfair_lock_unlock(&g_bridge.lock);
    }

    os_unfair_lock_lock(&g_bridge.synth_lock);
    ((void (*)(id, SEL, double))objc_msgSend)(synth, sel_registerName("setHeading:"), heading);
    ((void (*)(id, SEL, ygr_vec3_t))objc_msgSend)(synth, sel_registerName("setGravity:"), gravity);
    os_unfair_lock_unlock(&g_bridge.synth_lock);
    return synth;
}

static inline unsigned long normalize_reference_frame(unsigned long frame) {
    return (frame == 4UL || frame == 8UL) ? 2UL : frame;
}

static void ygr_cm_start_ref(id self, SEL _cmd, unsigned long frame) {
    bridge_start_streams();
    if (g_orig_cm_start_ref) {
        ((void (*)(id, SEL, unsigned long))g_orig_cm_start_ref)(self, _cmd,
                                                                normalize_reference_frame(frame));
    }
}

static void ygr_cm_start_ref_queue(id self, SEL _cmd, unsigned long frame, id queue, id handler) {
    bridge_start_streams();
    if (g_orig_cm_start_ref_q) {
        ((void (*)(id, SEL, unsigned long, id, id))g_orig_cm_start_ref_q)(
            self, _cmd, normalize_reference_frame(frame), queue, handler);
    }
}

static double ygr_dm_heading(id self, SEL _cmd) {
    os_unfair_lock_lock(&g_bridge.lock);
    bool valid = g_bridge.has_heading;
    double h = g_bridge.magnetic_heading;
    os_unfair_lock_unlock(&g_bridge.lock);
    if (valid && h >= 0.0) return h;
    return g_orig_dm_heading ? ((double (*)(id, SEL))g_orig_dm_heading)(self, _cmd) : 0.0;
}

static ygr_mag_field_t ygr_dm_magfield(id self, SEL _cmd) {
    ygr_mag_field_t field = { 0.0, 0.0, 0.0, -1 };
    if (g_orig_dm_magfield) {
        field = ((ygr_mag_field_t (*)(id, SEL))g_orig_dm_magfield)(self, _cmd);
    }
    os_unfair_lock_lock(&g_bridge.lock);
    bool valid = g_bridge.has_heading;
    os_unfair_lock_unlock(&g_bridge.lock);
    if (valid) {
        field.accuracy = 2;
    }
    return field;
}

static id ygr_compass_device_motion(id self, SEL _cmd) {
    id dm = g_orig_compass_dm ? ((id (*)(id, SEL))g_orig_compass_dm)(self, _cmd) : NULL;
    return dm ? dm : bridge_synthesize_motion();
}

static bool replace_objc_imp(const char *cls_name, const char *sel_name, IMP repl, IMP *orig_out) {
    Class cls = objc_getClass(cls_name);
    if (!cls) return false;
    Method m = class_getInstanceMethod(cls, sel_registerName(sel_name));
    if (!m) return false;
    *orig_out = method_setImplementation(m, repl);
    return true;
}

static void try_install_compass_bridge(void) {
    if (__atomic_load_n(&g_compass_hooked, __ATOMIC_ACQUIRE)) return;
    if (!objc_getClass("CompassMotionManager")) return;
    if (__atomic_exchange_n(&g_compass_hooked, 1, __ATOMIC_ACQ_REL) != 0) return;

    (void)dlopen("/System/Library/Frameworks/CoreMotion.framework/CoreMotion", RTLD_NOLOAD);
    bool ok_dm = replace_objc_imp("CompassMotionManager", "deviceMotion",
                                  (IMP)ygr_compass_device_motion, &g_orig_compass_dm);
    bool ok_s1 = replace_objc_imp("CMMotionManager", "startDeviceMotionUpdatesUsingReferenceFrame:",
                                  (IMP)ygr_cm_start_ref, &g_orig_cm_start_ref);
    bool ok_s2 = replace_objc_imp("CMMotionManager",
                                  "startDeviceMotionUpdatesUsingReferenceFrame:toQueue:withHandler:",
                                  (IMP)ygr_cm_start_ref_queue, &g_orig_cm_start_ref_q);
    (void)replace_objc_imp("CMDeviceMotion", "heading", (IMP)ygr_dm_heading, &g_orig_dm_heading);
    (void)replace_objc_imp("CMDeviceMotion", "magneticField", (IMP)ygr_dm_magfield, &g_orig_dm_magfield);
    (void)ok_dm;
    (void)ok_s1;
    (void)ok_s2;
}

static void on_image_added(const struct mach_header *mh, intptr_t slide) {
    (void)mh;
    (void)slide;
    if (g_ms_hook && !__atomic_load_n(&g_hid_hooked, __ATOMIC_RELAXED)) try_hook_hid();
    if (g_ms_hook && g_target_cv3d_hw >= 0 && !__atomic_load_n(&g_cv3d_hooked, __ATOMIC_RELAXED)) try_hook_cv3d();
    if (!__atomic_load_n(&g_compass_hooked, __ATOMIC_RELAXED)) try_install_compass_bridge();
}

__attribute__((constructor))
static void ygr_motion_ar_bootstrap(void) {
    const char *prog = getprogname();
    if (prog && (strcmp(prog, "locationd") == 0 ||
                 strcmp(prog, "SpringBoard") == 0 ||
                 strcmp(prog, "backboardd") == 0 ||
                 strcmp(prog, "runningboardd") == 0 ||
                 strcmp(prog, "CommCenter") == 0)) {
        return;
    }

    char hw[32] = {0};
    size_t sz = sizeof(hw);
    if (sysctlbyname("hw.model", hw, &sz, NULL, 0) != 0) return;

    if (strcmp(hw, "D101AP") == 0 || strcmp(hw, "D10AP") == 0) {
        g_is_a10 = true;
        g_target_cv3d_hw = 6;
    } else if (strcmp(hw, "D111AP") == 0 || strcmp(hw, "D11AP") == 0) {
        g_is_a10 = true;
        g_target_cv3d_hw = 7;
    }
    if (!g_is_a10) return;

    void *ek = dlopen("/var/jb/usr/lib/libellekit.dylib", RTLD_NOLOAD);
    if (ek) {
        g_ms_hook = (ygr_mshook_fn)dlsym(ek, "MSHookFunction");
        if (g_ms_hook) {
            try_hook_hid();
            try_hook_cv3d();
        }
    }

    try_install_compass_bridge();
    _dyld_register_func_for_add_image(on_image_added);
}

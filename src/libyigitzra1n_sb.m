#import <Foundation/NSObject.h>
#import <Foundation/NSArray.h>
#import <Foundation/NSCharacterSet.h>
#import <Foundation/NSString.h>
#import <Foundation/NSDictionary.h>
#import <Foundation/NSValue.h>
#include <dlfcn.h>
#include <objc/message.h>
#include <objc/runtime.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/sysctl.h>
#include <time.h>
#include <unistd.h>

typedef struct { double width; double height; } YGSize;
typedef struct { double x; double y; } YGPoint;
typedef struct { YGPoint origin; YGSize size; } YGRect;
typedef struct { double top; double left; double bottom; double right; } YGEdgeInsets;

static inline YGSize YGSizeMake(double w, double h) { YGSize s = {w, h}; return s; }
static inline YGRect YGRectMake(double x, double y, double w, double h) { YGRect r = {{x, y}, {w, h}}; return r; }

#define YG_SB_PREFS_PATH        "/var/mobile/Library/Preferences/com.yigitzra1n.sb.plist"
#define YG_SIM_STATE_PATH       "/var/mobile/Library/Preferences/com.yigitzra1n.sim_state"
#define YG_SB_LOG_PATH          "/tmp/yigitzra1n_sb_tweak.log"
#define MG_PLIST_PATH           "/var/containers/Shared/SystemGroup/systemgroup.com.apple.mobilegestaltcache/Library/Caches/com.apple.MobileGestalt.plist"
#define SB_OVERRIDES_LIVE       "/private/var/mobile/Library/SpringBoard/statusBarOverrides"
#define SB_OVERRIDES_DISABLED   "/usr/local/share/yigitzra1n/.statusbar_disabled"

static double g_screen_w = 375.0;
static int g_last_sim_state = -1;
static NSString *(*g_orig_serviceDesc)(id, SEL) = NULL;
static NSString *(*g_orig_secServiceDesc)(id, SEL) = NULL;

static void detect_hw_geometry(char *hw_out, size_t hw_cap) {
    hw_out[0] = '\0';
    size_t sz = hw_cap;
    if (sysctlbyname("hw.model", hw_out, &sz, NULL, 0) == 0) {
        if (strncmp(hw_out, "D11", 3) == 0 || strncmp(hw_out, "N66", 3) == 0) {
            g_screen_w = 414.0;
        }
    }
    char mach[64] = {0};
    size_t msz = sizeof(mach);
    if (sysctlbyname("hw.machine", mach, &msz, NULL, 0) == 0) {
        if (strcmp(mach, "iPhone9,2") == 0 || strcmp(mach, "iPhone9,4") == 0 || strcmp(mach, "iPhone8,2") == 0) {
            g_screen_w = 414.0;
        }
    }
}

static BOOL yg_is_placeholder_carrier(NSString *s) {
    if (!s) return YES;
    NSString *t = [[s stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]] lowercaseString];
    if (t.length == 0) return YES;
    NSArray<NSString *> *bad = @[
        @"no sim", @"sim yok", @"no service", @"servis yok",
        @"searching", @"aranıyor", @"sos", @"sos only",
        @"emergency", @"acil", @"no signal", @"sinyal yok",
        @"insert sim", @"sim kart yok", @"invalid sim", @"yigitzra1n"
    ];
    for (NSString *b in bad) {
        if ([t isEqualToString:b] || [t hasPrefix:@"searching"] || [t hasPrefix:@"aranıyor"]) return YES;
    }
    return NO;
}

static BOOL yg_sim_info_present(id simInfo, NSString *orig) {
    if (simInfo) {
        SEL simSel = sel_registerName("isSIMPresent");
        if ([simInfo respondsToSelector:simSel]) {
            BOOL p = ((BOOL (*)(id, SEL))objc_msgSend)(simInfo, simSel);
            if (!p) return NO;
            return YES;
        }
        SEL simSel2 = sel_registerName("SIMStatus");
        if ([simInfo respondsToSelector:simSel2]) {
            NSInteger st = ((NSInteger (*)(id, SEL))objc_msgSend)(simInfo, simSel2);
            if (st == 0 || st == 1) return NO;
            return YES;
        }
    }
    return !yg_is_placeholder_carrier(orig);
}

static void yg_record_sim_state(BOOL present) {
    int v = present ? 1 : 0;
    if (g_last_sim_state == v) return;
    g_last_sim_state = v;
    NSString *s = present ? @"1\n" : @"0\n";
    [s writeToFile:@YG_SIM_STATE_PATH atomically:YES encoding:NSUTF8StringEncoding error:nil];
    if (present) {
        NSDictionary *prefs = [NSDictionary dictionaryWithContentsOfFile:@YG_SB_PREFS_PATH];
        BOOL showReal = ([prefs isKindOfClass:[NSDictionary class]] && prefs[@"show_real_carrier"] != nil)
            ? [prefs[@"show_real_carrier"] boolValue]
            : NO;
        if (showReal && access(SB_OVERRIDES_LIVE, F_OK) == 0) {
            unlink(SB_OVERRIDES_LIVE);
        }
    }
}

static int yg_ct_sim_present_cached(void) {
    static int cached = -1;
    static time_t last_check = 0;
    struct timespec ts = {0, 0};
    clock_gettime(CLOCK_MONOTONIC, &ts);
    if (last_check != 0 && (ts.tv_sec - last_check) < 2) {
        return cached;
    }
    last_check = ts.tv_sec;
    static CFStringRef (*pSimStatus)(CFAllocatorRef) = NULL;
    static BOOL tried = NO;
    if (!tried) {
        tried = YES;
        void *ct = dlopen("/System/Library/Frameworks/CoreTelephony.framework/CoreTelephony", RTLD_LAZY);
        if (ct) {
            pSimStatus = (CFStringRef (*)(CFAllocatorRef))dlsym(ct, "CTSIMSupportGetSIMStatus");
        }
    }
    if (!pSimStatus) {
        cached = -1;
        return cached;
    }
    CFStringRef stRef = pSimStatus(kCFAllocatorDefault);
    if (!stRef) {
        cached = -1;
        return cached;
    }
    NSString *st = CFBridgingRelease(stRef);
    if ([st isEqualToString:@"kCTSIMSupportSIMStatusNotInserted"] ||
        [st rangeOfString:@"NotInserted" options:NSCaseInsensitiveSearch].location != NSNotFound) {
        cached = 0;
    } else if ([st isEqualToString:@"kCTSIMSupportSIMStatusReady"] ||
               [st isEqualToString:@"kCTSIMSupportSIMStatusInserted"] ||
               [st isEqualToString:@"kCTSIMSupportSIMStatusPINLocked"] ||
               [st isEqualToString:@"kCTSIMSupportSIMStatusPUKLocked"] ||
               [st rangeOfString:@"Ready" options:NSCaseInsensitiveSearch].location != NSNotFound ||
               [st rangeOfString:@"Locked" options:NSCaseInsensitiveSearch].location != NSNotFound ||
               [st rangeOfString:@"Inserted" options:NSCaseInsensitiveSearch].location != NSNotFound) {
        cached = 1;
    } else {
        cached = -1;
    }
    return cached;
}

static NSString *yg_resolve_carrier(id self, NSString *orig) {
    BOOL slotPresent = yg_sim_info_present(self, orig);
    int ctPresent = yg_ct_sim_present_cached();
    BOOL deviceHasSim = (ctPresent >= 0) ? (ctPresent == 1) : slotPresent;
    yg_record_sim_state(deviceHasSim);

    // Do not clobber empty secondary SIM slots (e.g. SIMTwoInfo) when a SIM is present in another slot.
    if (deviceHasSim && !slotPresent) {
        return orig;
    }
    if (!deviceHasSim) {
        return @"yigitzra1n";
    }
    NSDictionary *prefs = [NSDictionary dictionaryWithContentsOfFile:@YG_SB_PREFS_PATH];
    BOOL showReal = ([prefs isKindOfClass:[NSDictionary class]] && prefs[@"show_real_carrier"] != nil)
        ? [prefs[@"show_real_carrier"] boolValue]
        : NO;
    if (showReal) {
        if (access(SB_OVERRIDES_LIVE, F_OK) == 0) unlink(SB_OVERRIDES_LIVE);
        return orig;
    }
    return @"yigitzra1n";
}

static NSString *yg_serviceDescription(id self, SEL _cmd) {
    NSString *orig = g_orig_serviceDesc ? g_orig_serviceDesc(self, _cmd) : nil;
    return yg_resolve_carrier(self, orig);
}

static NSString *yg_secServiceDescription(id self, SEL _cmd) {
    NSString *orig = g_orig_secServiceDesc ? g_orig_secServiceDesc(self, _cmd) : nil;
    return yg_resolve_carrier(self, orig);
}

static int yg_decode_adrp_ldr(const uint32_t *pc, uint64_t *out_addr, int *out_reg, int is_fp) {
    uint32_t i0 = pc[0], i1 = pc[1];
    if ((i0 & 0x9F000000u) != 0x90000000u) return 0;
    int rd0 = i0 & 0x1f;
    int64_t imm = (((int64_t)((i0 >> 5) & 0x7ffff)) << 2) | ((i0 >> 29) & 3);
    if (imm & (1LL << 20)) imm -= (1LL << 21);
    uint64_t page = ((uint64_t)(uintptr_t)pc & ~0xfffULL) + (uint64_t)(imm << 12);
    uint32_t expect = is_fp ? 0xFD400000u : 0xF9400000u;
    if ((i1 & 0xFFC00000u) != expect) return 0;
    if (((i1 >> 5) & 0x1f) != rd0) return 0;
    *out_addr = page + (((uint64_t)((i1 >> 10) & 0xfff)) << 3);
    if (out_reg) *out_reg = i1 & 0x1f;
    return 1;
}

static BOOL yg_prime_cc_doubles(const char *sym_name, const double *vals, int count) {
    void *fn = dlsym(RTLD_DEFAULT, sym_name);
    if (!fn) return NO;
    const uint32_t *insns = (const uint32_t *)fn;
    uint64_t tok_addr = 0;
    int after_branch = -1;
    for (int i = 0; i < 16; i++) {
        uint64_t a = 0;
        if (yg_decode_adrp_ldr(insns + i, &a, NULL, 0)) {
            uint32_t i2 = insns[i + 2], i3 = insns[i + 3];
            if ((i2 & 0xFFFFFC1Fu) == 0xB100041Fu && (i3 & 0xFF00001Fu) == 0x54000001u) {
                tok_addr = a;
                after_branch = i + 4;
                break;
            }
        }
    }
    if (!tok_addr || after_branch < 0) return NO;
    uint64_t slots[4] = {0, 0, 0, 0};
    int found = 0;
    for (int i = after_branch; i < after_branch + 24 && found < count; i++) {
        uint64_t a = 0;
        int reg = -1;
        if (yg_decode_adrp_ldr(insns + i, &a, &reg, 1)) {
            if (reg >= 0 && reg < count) { slots[reg] = a; found++; }
            i++;
        }
    }
    if (found != count) return NO;
    for (int k = 0; k < count; k++) if (!slots[k]) return NO;
    for (int k = 0; k < count; k++) *(double *)(uintptr_t)slots[k] = vals[k];
    __atomic_store_n((long *)(uintptr_t)tok_addr, ~0L, __ATOMIC_RELEASE);
    return YES;
}

static double (*g_orig_maxCornerRadius)(id, SEL) = NULL;
static double (*g_orig_minCornerRadius)(id, SEL) = NULL;
static YGSize (*g_orig_sensorSize)(id, SEL) = NULL;
static YGSize (*g_orig_inertSize)(id, SEL) = NULL;
static YGSize (*g_orig_minCompactSize)(id, SEL) = NULL;
static Class (*g_orig_sbVisualProviderClass)(id, SEL) = NULL;
static Class (*g_orig_vpSubclass)(id, SEL, id, id) = NULL;
static YGRect (*g_orig_sensorAreaRect)(id, SEL) = NULL;
static double (*g_orig_trailingScale)(id, SEL, double, BOOL) = NULL;
static YGEdgeInsets (*g_orig_portraitInsets)(id, SEL) = NULL;
static void (*g_orig_viewSetContCR)(id, SEL, double) = NULL;
static void (*g_orig_sacvSetContCR)(id, SEL, double) = NULL;
static void (*g_orig_sacvSetIDCR)(id, SEL, double) = NULL;
static Class (*g_orig_stuiVisualProviderClass)(id, SEL) = NULL;
static Class (*g_orig_stuiVpSubclass)(id, SEL, id, id) = NULL;
static Class (*g_orig_uiVpSubclass)(id, SEL, id, id) = NULL;
static id (*g_orig_stuiSetupInContainer)(id, SEL, id) = NULL;
static void (*g_orig_stuiAvoidanceUpdated)(id, SEL, YGRect, id, unsigned long long) = NULL;
static void (*g_orig_savcViewWillLayout)(id, SEL) = NULL;
static void (*g_orig_primaryFrameChanged)(id, SEL, id, YGRect) = NULL;
static void (*g_orig_setCAFlipbook)(id, SEL, BOOL) = NULL;
static void (*g_orig_setFlipbookDisabled)(id, SEL, BOOL) = NULL;

static Class g_forced_vp_class = Nil;
static Class g_stui_legacy_phone = Nil;
static Class g_stui_phone = Nil;
static Class g_stui_dynamic_split = Nil;
static Class g_ui_legacy_phone = Nil;
static Class g_ui_phone = Nil;
static Class g_ui_dynamic_split = Nil;
static BOOL g_home_safe_area = NO;
static BOOL g_compact_di = NO;
static BOOL g_ios18 = NO;
static BOOL g_d11_ios18 = NO;
static NSInteger g_di_subtype = 0;
static BOOL g_force_stui_split = NO;
static BOOL g_logged_sensor_rect = NO;
static BOOL g_logged_portrait_insets = NO;
static BOOL g_logged_stui_vp = NO;
static BOOL g_logged_ui_vp = NO;
static BOOL g_logged_stui_setup = NO;
static BOOL g_logged_idle_pill = NO;

static BOOL install_local_method(Class c, const char *selName, const char *expectRetPrefix,
                                 unsigned int expectArgs, IMP repl, IMP *origOut) {
    if (!c || !repl || !origOut || *origOut) return NO;
    SEL s = sel_registerName(selName);
    Method m = class_getInstanceMethod(c, s);
    if (!m) return NO;
    if (expectArgs > 0 && method_getNumberOfArguments(m) != expectArgs) return NO;
    if (expectRetPrefix && expectRetPrefix[0]) {
        char rtype[64] = {0};
        method_getReturnType(m, rtype, sizeof(rtype));
        if (strncmp(rtype, expectRetPrefix, strlen(expectRetPrefix)) != 0) return NO;
    }
    *origOut = method_getImplementation(m);
    class_replaceMethod(c, s, repl, method_getTypeEncoding(m));
    return YES;
}

static void write_log(const char *msg) {
    FILE *fp = fopen("/var/mobile/Library/Logs/yigitzra1n_sb.log", "a");
    if (!fp) fp = fopen(YG_SB_LOG_PATH, "a");
    if (!fp) return;
    fprintf(fp, "%s\n", msg);
    fclose(fp);
}

static BOOL is_ios18_or_newer(void) {
    char rel[32] = {0};
    size_t sz = sizeof(rel);
    if (sysctlbyname("kern.osrelease", rel, &sz, NULL, 0) == 0) {
        int maj = atoi(rel);
        if (maj >= 24) return YES;
    }
    return NO;
}

static BOOL read_mg_has_dynamic_island(void) {
    NSDictionary *mg = [NSDictionary dictionaryWithContentsOfFile:@MG_PLIST_PATH];
    if (![mg isKindOfClass:[NSDictionary class]]) return NO;
    NSDictionary *ce = mg[@"CacheExtra"];
    if (![ce isKindOfClass:[NSDictionary class]]) return NO;
    NSDictionary *art = ce[@"oPeik/9e8lQWMszEjbPzng"];
    if (![art isKindOfClass:[NSDictionary class]]) return NO;
    NSInteger sub = [art[@"ArtworkDeviceSubType"] integerValue];
    g_di_subtype = sub;
    return (sub == 2556 || sub == 2796 || sub == 2622 || sub == 2868);
}

static double yg_maxCornerRadius(id self, SEL _cmd) {
    (void)self;
    (void)_cmd;
    return 43.67;
}

static double yg_minCornerRadius(id self, SEL _cmd) {
    (void)self;
    (void)_cmd;
    return 16.0;
}

static YGSize yg_compactSize(id self, SEL _cmd) {
    (void)self;
    (void)_cmd;
    return YGSizeMake(96.0, 32.0);
}

static BOOL is_aperture_view(id obj) {
    if (!obj) return NO;
    const char *cn = class_getName(object_getClass(obj));
    if (!cn) return NO;
    return (strstr(cn, "SystemAperture") != NULL || strstr(cn, "SBSA") != NULL);
}

static double yg_clamp_aperture_radius(double r) {
    if (r < 0.0 || (r > 45.0 && r < 260.0)) {
        return 43.67;
    }
    return r;
}

static void yg_viewSetContCR(id self, SEL _cmd, double r) {
    if (pthread_main_np() != 0 && is_aperture_view(self)) {
        r = yg_clamp_aperture_radius(r);
    }
    if (g_orig_viewSetContCR) g_orig_viewSetContCR(self, _cmd, r);
}

static void yg_sacvSetContCR(id self, SEL _cmd, double r) {
    r = yg_clamp_aperture_radius(r);
    if (g_orig_sacvSetContCR) g_orig_sacvSetContCR(self, _cmd, r);
}

static void yg_sacvSetIDCR(id self, SEL _cmd, double r) {
    r = yg_clamp_aperture_radius(r);
    if (g_orig_sacvSetIDCR) g_orig_sacvSetIDCR(self, _cmd, r);
}

static Class yg_stuiVisualProviderClass(id self, SEL _cmd) {
    Class orig = g_orig_stuiVisualProviderClass ? g_orig_stuiVisualProviderClass(self, _cmd) : Nil;
    if (g_force_stui_split && g_stui_dynamic_split && orig &&
        (orig == g_stui_legacy_phone || orig == g_stui_phone)) {
        if (!g_logged_stui_vp) {
            g_logged_stui_vp = YES;
            char buf[160];
            snprintf(buf, sizeof(buf), "STUIStatusBar provider %s -> %s",
                     class_getName(orig), class_getName(g_stui_dynamic_split));
            write_log(buf);
        }
        return g_stui_dynamic_split;
    }
    if (!g_logged_stui_vp && orig) {
        g_logged_stui_vp = YES;
        char buf[160];
        snprintf(buf, sizeof(buf), "STUIStatusBar provider kept: %s", class_getName(orig));
        write_log(buf);
    }
    return orig;
}

static Class yg_stuiVpSubclass(id self, SEL _cmd, id screen, id info) {
    Class orig = g_orig_stuiVpSubclass ? g_orig_stuiVpSubclass(self, _cmd, screen, info) : Nil;
    if (g_force_stui_split && g_stui_dynamic_split && orig &&
        (orig == g_stui_legacy_phone || orig == g_stui_phone)) {
        if (!g_logged_stui_vp) {
            g_logged_stui_vp = YES;
            char buf[192];
            snprintf(buf, sizeof(buf), "STUI +vpSubclass %s -> %s",
                     class_getName(orig), class_getName(g_stui_dynamic_split));
            write_log(buf);
        }
        return g_stui_dynamic_split;
    }
    if (!g_logged_stui_vp && orig) {
        g_logged_stui_vp = YES;
        char buf[192];
        snprintf(buf, sizeof(buf), "STUI +vpSubclass kept: %s", class_getName(orig));
        write_log(buf);
    }
    return orig;
}

static Class yg_uiVpSubclass(id self, SEL _cmd, id screen, id info) {
    Class orig = g_orig_uiVpSubclass ? g_orig_uiVpSubclass(self, _cmd, screen, info) : Nil;
    if (g_force_stui_split && g_ui_dynamic_split && orig &&
        (orig == g_ui_legacy_phone || orig == g_ui_phone)) {
        if (!g_logged_ui_vp) {
            g_logged_ui_vp = YES;
            char buf[192];
            snprintf(buf, sizeof(buf), "UI +vpSubclass %s -> %s",
                     class_getName(orig), class_getName(g_ui_dynamic_split));
            write_log(buf);
        }
        return g_ui_dynamic_split;
    }
    if (!g_logged_ui_vp && orig) {
        g_logged_ui_vp = YES;
        char buf[192];
        snprintf(buf, sizeof(buf), "UI +vpSubclass kept: %s", class_getName(orig));
        write_log(buf);
    }
    return orig;
}

typedef struct { double top; double leading; double bottom; double trailing; } YGDirEdgeInsets;

static YGRect g_real_di_rect = {{0, 0}, {0, 0}};

static double yg_di_top_y(void) {
    if (g_di_subtype == 2556 || g_di_subtype == 2796) return 11.333333333333336;
    return 14.0;
}

static YGRect yg_target_sensor_rect(double screenW) {
    double w = g_compact_di ? 96.0 : 125.0;
    double h = g_compact_di ? 32.0 : 36.67;
    double sw = (screenW > 200.0) ? screenW : g_screen_w;
    return YGRectMake((sw - w) / 2.0, yg_di_top_y(), w, h);
}

static YGRect yg_stui_sensor_rect(double statusBarW) {
    // status bar uses 360pt width on d111 ios 18
    double sw = (statusBarW >= 300.0 && statusBarW <= 500.0) ? statusBarW : g_screen_w;
    double scale = (!g_d11_ios18 && is_ios18_or_newer() && sw >= 410.0) ? (414.0 / 360.0) : 1.0;
    double w = (g_compact_di ? 96.0 : 125.0) * scale;
    double h = (g_compact_di ? 32.0 : 36.67) * scale;
    double y = yg_di_top_y() * scale;
    return YGRectMake((sw - w) / 2.0, y, w, h);
}

static void yg_prime_stui_dynamic_split_ivars(id vp, double widthHint) {
    if (!vp) return;
    double sw = (widthHint >= 300.0 && widthHint <= 500.0) ? widthHint : g_screen_w;
    Class cls = object_getClass(vp);
    Ivar ivRect = class_getInstanceVariable(cls, "_sensorAreaRect");
    Ivar ivWidth = class_getInstanceVariable(cls, "_effectiveTargetDisplayWidth");
    Ivar ivInsets = class_getInstanceVariable(cls, "_edgeInsets");
    Ivar ivFlags = class_getInstanceVariable(cls, "_dynamicSplitVisualProviderFlags");
    YGRect target = yg_stui_sensor_rect(sw);
    if (ivRect) {
        *(YGRect *)((uint8_t *)(__bridge void *)vp + ivar_getOffset(ivRect)) = target;
    }
    if (ivWidth) {
        *(double *)((uint8_t *)(__bridge void *)vp + ivar_getOffset(ivWidth)) = sw;
    }
    if (ivInsets) {
        YGDirEdgeInsets ins = g_d11_ios18 ? (YGDirEdgeInsets){ 0.0, 8.0, 0.0, 8.0 }
                                          : (g_ios18 ? (YGDirEdgeInsets){ 0.0, 12.0, 0.0, 12.0 }
                                                     : (YGDirEdgeInsets){ 0.0, 24.0, 0.0, 18.0 });
        *(YGDirEdgeInsets *)((uint8_t *)(__bridge void *)vp + ivar_getOffset(ivInsets)) = ins;
    }
    if (ivFlags) {
        uint8_t *fp = (uint8_t *)(__bridge void *)vp + ivar_getOffset(ivFlags);
        *fp |= 0x07u;
    }
}

static id yg_stuiSetupInContainer(id self, SEL _cmd, id containerView) {
    double sw = g_screen_w;
    if (containerView) {
        YGRect cb = ((YGRect (*)(id, SEL))objc_msgSend)(containerView, sel_registerName("bounds"));
        if (cb.size.width >= 300.0 && cb.size.width <= 500.0) sw = cb.size.width;
    }
    if (g_d11_ios18) sw = 360.0;
    yg_prime_stui_dynamic_split_ivars(self, sw);
    id res = g_orig_stuiSetupInContainer ? g_orig_stuiSetupInContainer(self, _cmd, containerView) : nil;
    if (!g_logged_stui_setup) {
        g_logged_stui_setup = YES;
        Class cls = object_getClass(self);
        Ivar ivIns = class_getInstanceVariable(cls, "_edgeInsets");
        Ivar ivRect = class_getInstanceVariable(cls, "_sensorAreaRect");
        YGDirEdgeInsets postIns = ivIns ? *(YGDirEdgeInsets *)((uint8_t *)(__bridge void *)self + ivar_getOffset(ivIns)) : (YGDirEdgeInsets){0,0,0,0};
        YGRect postR = ivRect ? *(YGRect *)((uint8_t *)(__bridge void *)self + ivar_getOffset(ivRect)) : (YGRect){{0,0},{0,0}};
        char buf[256];
        snprintf(buf, sizeof(buf), "STUI(%s) post-setup sensor=(%.1f,%.2f,%.1f,%.2f) w=%.0f postInsets=(t=%.1f,l=%.1f,b=%.1f,r=%.1f)",
                 class_getName(cls), postR.origin.x, postR.origin.y, postR.size.width, postR.size.height,
                 sw, postIns.top, postIns.leading, postIns.bottom, postIns.trailing);
        write_log(buf);
    }
    return res;
}

static void yg_stuiAvoidanceUpdated(id self, SEL _cmd, YGRect frame, id animSettings, unsigned long long opts) {
    yg_prime_stui_dynamic_split_ivars(self, g_screen_w);
    if (frame.size.width < 20.0 || frame.size.height < 20.0) {
        frame = yg_stui_sensor_rect(g_screen_w);
    }
    if (g_orig_stuiAvoidanceUpdated) {
        g_orig_stuiAvoidanceUpdated(self, _cmd, frame, animSettings, opts);
    }
}

#define YG_IDLE_PILL_TAG 0x79674449L

static id yg_find_subview_of_class(id view, Class targetCls, id skipView, int depth) {
    if (!view || !targetCls || depth > 6) return nil;
    NSArray *subs = ((NSArray *(*)(id, SEL))objc_msgSend)(view, sel_registerName("subviews"));
    for (id sv in subs) {
        if (sv == skipView) continue;
        if ([sv isKindOfClass:targetCls]) return sv;
        id found = yg_find_subview_of_class(sv, targetCls, skipView, depth + 1);
        if (found) return found;
    }
    return nil;
}

static YGRect yg_query_real_aperture_rect(id vc, YGRect bounds) {
    YGRect r = {{0, 0}, {0, 0}};
    SEL fSel = sel_registerName("_frameForSensorRegionInBounds:");
    if ([vc respondsToSelector:fSel]) {
        r = ((YGRect (*)(id, SEL, YGRect))objc_msgSend)(vc, fSel, bounds);
    }
    if (r.size.width < 50.0 || r.size.height < 20.0) {
        SEL mSel = sel_registerName("minimumSensorRegionFrame");
        if ([vc respondsToSelector:mSel]) {
            r = ((YGRect (*)(id, SEL))objc_msgSend)(vc, mSel);
        }
    }
    if (r.size.width >= 50.0 && r.size.height >= 20.0) {
        g_real_di_rect = r;
        return r;
    }
    return yg_target_sensor_rect(bounds.size.width);
}

static void yg_syncIdlePill(id self) {
    if (!self) return;
    id rootView = ((id (*)(id, SEL))objc_msgSend)(self, sel_registerName("view"));
    if (!rootView) return;
    YGRect b = ((YGRect (*)(id, SEL))objc_msgSend)(rootView, sel_registerName("bounds"));
    id pill = ((id (*)(id, SEL, long))objc_msgSend)(rootView, sel_registerName("viewWithTag:"), YG_IDLE_PILL_TAG);
    if (!pill) {
        Class uiViewCls = objc_getClass("UIView");
        Class uiColorCls = objc_getClass("UIColor");
        if (!uiViewCls || !uiColorCls) return;
        YGRect r = yg_target_sensor_rect(b.size.width);
        pill = ((id (*)(id, SEL, YGRect))objc_msgSend)(((id (*)(id, SEL))objc_msgSend)(uiViewCls, sel_registerName("alloc")),
                                                       sel_registerName("initWithFrame:"), r);
        if (!pill) return;
        ((void (*)(id, SEL, long))objc_msgSend)(pill, sel_registerName("setTag:"), YG_IDLE_PILL_TAG);
        id black = ((id (*)(id, SEL))objc_msgSend)(uiColorCls, sel_registerName("blackColor"));
        ((void (*)(id, SEL, id))objc_msgSend)(pill, sel_registerName("setBackgroundColor:"), black);
        ((void (*)(id, SEL, BOOL))objc_msgSend)(pill, sel_registerName("setUserInteractionEnabled:"), NO);
        ((void (*)(id, SEL, BOOL))objc_msgSend)(pill, sel_registerName("setClipsToBounds:"), YES);
        ((void (*)(id, SEL, id, long))objc_msgSend)(rootView, sel_registerName("insertSubview:atIndex:"), pill, 0);
    }
    BOOL isLandscape = (b.size.width > b.size.height) || (b.size.width < 200.0);
    if (isLandscape) {
        ((void (*)(id, SEL, BOOL))objc_msgSend)(pill, sel_registerName("setHidden:"), YES);
        return;
    }
    YGRect r = yg_query_real_aperture_rect(self, b);
    BOOL activeExpanded = NO;
    Class sacvCls = objc_getClass("SBSystemApertureContainerView");
    if (sacvCls) {
        SEL primary = sel_registerName("_primaryContainerView");
        id sv = (g_ios18 && [self respondsToSelector:primary])
            ? ((id (*)(id, SEL))objc_msgSend)(self, primary)
            : yg_find_subview_of_class(rootView, sacvCls, pill, 0);
        if (sv) {
            BOOL svHidden = ((BOOL (*)(id, SEL))objc_msgSend)(sv, sel_registerName("isHidden"));
            double svAlpha = ((double (*)(id, SEL))objc_msgSend)(sv, sel_registerName("alpha"));
            YGRect sb = ((YGRect (*)(id, SEL))objc_msgSend)(sv, sel_registerName("bounds"));
            YGRect cf = ((YGRect (*)(id, SEL, YGRect, id))objc_msgSend)(sv, sel_registerName("convertRect:toView:"), sb, rootView);
            if (!svHidden && svAlpha >= 0.05 &&
                cf.size.width >= 50.0 && cf.size.height >= 24.0 && cf.origin.y >= 4.0 && cf.origin.y <= 36.0) {
                static BOOL logged_cf = NO;
                if (!logged_cf) {
                    logged_cf = YES;
                    char cb[192];
                    snprintf(cb, sizeof(cb), "live SBSystemApertureContainerView rect=(%.2f,%.2f,%.2f,%.2f) vs sensor=(%.2f,%.2f,%.2f,%.2f)",
                             cf.origin.x, cf.origin.y, cf.size.width, cf.size.height,
                             r.origin.x, r.origin.y, r.size.width, r.size.height);
                    write_log(cb);
                }
                if (!g_ios18 && cf.size.height <= 48.0) {
                    r.origin.y = cf.origin.y + (cf.size.height - r.size.height) / 2.0;
                }
                if (cf.size.width > r.size.width + 8.0 || cf.size.height > r.size.height + 6.0) {
                    activeExpanded = YES;
                }
            }
        }
    }
    if (!g_logged_idle_pill) {
        g_logged_idle_pill = YES;
        char buf[192];
        snprintf(buf, sizeof(buf), "aligned persistent idle DI capsule to live sensorRect=(%.2f,%.2f,%.2f,%.2f) in bounds %.0fx%.0f",
                 r.origin.x, r.origin.y, r.size.width, r.size.height, b.size.width, b.size.height);
        write_log(buf);
    }
    ((void (*)(id, SEL, BOOL))objc_msgSend)(pill, sel_registerName("setHidden:"), activeExpanded);
    ((void (*)(id, SEL, YGRect))objc_msgSend)(pill, sel_registerName("setFrame:"), r);
    id layer = ((id (*)(id, SEL))objc_msgSend)(pill, sel_registerName("layer"));
    if (layer) {
        ((void (*)(id, SEL, double))objc_msgSend)(layer, sel_registerName("setCornerRadius:"), r.size.height / 2.0);
        ((void (*)(id, SEL, id))objc_msgSend)(layer, sel_registerName("setCornerCurve:"), @"continuous");
    }
    if (!g_ios18) {
        ((void (*)(id, SEL, id))objc_msgSend)(rootView, sel_registerName("sendSubviewToBack:"), pill);
    }
}

static void yg_savcLayout(id self, SEL _cmd) {
    if (g_orig_savcViewWillLayout) g_orig_savcViewWillLayout(self, _cmd);
    yg_syncIdlePill(self);
}

static void yg_primaryFrameChanged(id self, SEL _cmd, id container, YGRect frame) {
    if (g_orig_primaryFrameChanged) g_orig_primaryFrameChanged(self, _cmd, container, frame);
    if (!((id (*)(id, SEL))objc_msgSend)(self, sel_registerName("viewIfLoaded"))) return;
    SEL primary = sel_registerName("_primaryContainerView");
    if ([self respondsToSelector:primary] &&
        ((id (*)(id, SEL))objc_msgSend)(self, primary) == container) {
        yg_syncIdlePill(self);
    }
}

static YGSize yg_dsSensorAreaSize(id self, SEL _cmd) {
    (void)self;
    (void)_cmd;
    return g_compact_di ? YGSizeMake(96.0, 32.0) : YGSizeMake(125.0, 36.67);
}

static YGRect yg_dsSensorAreaRect(id self, SEL _cmd) {
    YGRect orig = g_orig_sensorAreaRect ? g_orig_sensorAreaRect(self, _cmd) : YGRectMake(0, 0, 0, 0);
    double w = g_compact_di ? 96.0 : 125.0;
    double h = g_compact_di ? 32.0 : 36.67;
    double x = (g_screen_w - w) / 2.0;
    double y = 11.33;
    if (!g_logged_sensor_rect) {
        g_logged_sensor_rect = YES;
        char buf[192];
        snprintf(buf, sizeof(buf), "ds sensorAreaRect orig=(%.1f,%.1f,%.1f,%.1f) -> (%.1f,%.2f,%.1f,%.2f)",
                 orig.origin.x, orig.origin.y, orig.size.width, orig.size.height, x, y, w, h);
        write_log(buf);
    }
    return YGRectMake(x, y, w, h);
}

static double yg_dsTargetWidth(id self, SEL _cmd) {
    (void)self;
    (void)_cmd;
    return g_screen_w;
}

static double yg_dsTrailingScale(id self, SEL _cmd, double width, BOOL privacy) {
    double orig = g_orig_trailingScale ? g_orig_trailingScale(self, _cmd, width, privacy) : 1.0;
    double scaled = orig * 1.15;
    return scaled > 1.15 ? 1.15 : scaled;
}

static double yg_dsItemSpacing(id self, SEL _cmd) {
    (void)self;
    (void)_cmd;
    return 3.5;
}

static Class yg_sbVisualProviderClass(id self, SEL _cmd) {
    if (g_forced_vp_class != Nil) {
        return g_forced_vp_class;
    }
    return g_orig_sbVisualProviderClass ? g_orig_sbVisualProviderClass(self, _cmd) : Nil;
}

static Class yg_vpSubclass(id self, SEL _cmd, id screen, id info) {
    if (g_forced_vp_class != Nil) {
        return g_forced_vp_class;
    }
    return g_orig_vpSubclass ? g_orig_vpSubclass(self, _cmd, screen, info) : Nil;
}

static YGEdgeInsets yg_portraitInsets(id self, SEL _cmd) {
    YGEdgeInsets zero = {0.0, 0.0, 0.0, 0.0};
    YGEdgeInsets ins = g_orig_portraitInsets ? g_orig_portraitInsets(self, _cmd) : zero;
    if (g_home_safe_area && self) {
        NSUInteger cols = ((NSUInteger (*)(id, SEL))objc_msgSend)(self, sel_registerName("numberOfPortraitColumns"));
        NSUInteger rows = ((NSUInteger (*)(id, SEL))objc_msgSend)(self, sel_registerName("numberOfPortraitRows"));
        double origTop = ins.top;
        double targetTop = g_d11_ios18 ? (g_compact_di ? 60.0 : 64.0)
                                       : (g_ios18 ? (g_compact_di ? 52.0 : 56.0)
                                                  : (g_compact_di ? 50.0 : 56.0));
        if (cols == 4 && (rows == 6 || rows == 5) && ins.top > 0.0 && ins.top < targetTop) {
            ins.top = targetTop;
            if (ins.bottom > 125.0) ins.bottom = 122.0;
            if (!g_logged_portrait_insets) {
                g_logged_portrait_insets = YES;
                char buf[160];
                snprintf(buf, sizeof(buf), "applied portraitLayoutInsets (%lux%lu): top %.1f -> %.1f, bottom %.1f",
                         (unsigned long)cols, (unsigned long)rows, origTop, ins.top, ins.bottom);
                write_log(buf);
            }
        }
    }
    return ins;
}

static BOOL yg_retNO(id self, SEL _cmd) {
    (void)self;
    (void)_cmd;
    return NO;
}

static BOOL yg_retYES(id self, SEL _cmd) {
    (void)self;
    (void)_cmd;
    return YES;
}

static void yg_setCAFlipbookEnabled(id self, SEL _cmd, BOOL enabled) {
    (void)enabled;
    if (g_orig_setCAFlipbook) g_orig_setCAFlipbook(self, _cmd, NO);
}

static void yg_setFlipbookDisabled(id self, SEL _cmd, BOOL disabled) {
    (void)disabled;
    if (g_orig_setFlipbookDisabled) g_orig_setFlipbookDisabled(self, _cmd, YES);
}

__attribute__((constructor))
static void yigitzra1n_sb_init(void) {
    @autoreleasepool {
        char hw[32];
        detect_hw_geometry(hw, sizeof(hw));

        if (strncmp(hw, "D11", 3) == 0) {
            if (dlopen("/System/Library/PrivateFrameworks/ControlCenterUIKit.framework/ControlCenterUIKit", RTLD_NOW | RTLD_GLOBAL)) {
                const double grid[2]   = { 70.0, 46.0 / 3.0 };
                const double bounds[4] = { 0.0, 0.0, 389.0, 736.0 };
                BOOL ok1 = yg_prime_cc_doubles("CCUIPortraitMainListGridGeometryInfo", grid, 2);
                BOOL ok2 = yg_prime_cc_doubles("CCUIReferenceScreenBounds", bounds, 4);
                write_log((ok1 && ok2)
                    ? "primed 414pt 4-col ControlCenterUIKit geometry"
                    : "skipped 4-col ControlCenterUIKit geometry (symbol/pattern mismatch)");
            }
        }

        {
            dlopen("/System/Library/PrivateFrameworks/SystemStatus.framework/SystemStatus", RTLD_LAZY);
            Class simCls = objc_getClass("STTelephonyStatusDomainSIMInfo");
            if (simCls) {
                Method m1 = class_getInstanceMethod(simCls, sel_registerName("serviceDescription"));
                if (m1) {
                    g_orig_serviceDesc = (NSString *(*)(id, SEL))method_getImplementation(m1);
                    method_setImplementation(m1, (IMP)yg_serviceDescription);
                }
                Method m2 = class_getInstanceMethod(simCls, sel_registerName("secondaryServiceDescription"));
                if (m2) {
                    g_orig_secServiceDesc = (NSString *(*)(id, SEL))method_getImplementation(m2);
                    method_setImplementation(m2, (IMP)yg_secServiceDescription);
                }
                write_log("hooked STTelephonyStatusDomainSIMInfo (SIM-aware yigitzra1n)");
            }
            int initSim = yg_ct_sim_present_cached();
            if (initSim >= 0) {
                yg_record_sim_state(initSim == 1);
            }
        }

        NSDictionary *prefs = [NSDictionary dictionaryWithContentsOfFile:@YG_SB_PREFS_PATH];
        if (![prefs isKindOfClass:[NSDictionary class]]) {
            return;
        }

        BOOL ios18 = is_ios18_or_newer();
        BOOL mgDi = read_mg_has_dynamic_island();
        BOOL diPref = (prefs[@"dynamic_island_enabled"] != nil) ? [prefs[@"dynamic_island_enabled"] boolValue] : mgDi;
        BOOL diActive = mgDi && diPref;

        BOOL fixCorners = diActive && [prefs[@"fix_di_corners"] boolValue];
        BOOL compactDi = diActive && [prefs[@"compact_di"] boolValue];
        BOOL homeSafeArea = diActive && [prefs[@"home_safe_area"] boolValue];
        NSString *sbStyle = (diActive && [prefs[@"status_bar_style"] isKindOfClass:[NSString class]]) ? prefs[@"status_bar_style"] : @"";
        BOOL aodLcdFix = [prefs[@"aod_lcd_fix"] boolValue];
        g_compact_di = compactDi;
        g_ios18 = ios18;
        g_d11_ios18 = ios18 && (strncmp(hw, "D11", 3) == 0);

        if (!fixCorners && !compactDi && !homeSafeArea && sbStyle.length == 0 && !aodLcdFix && !(ios18 && diActive)) {
            return;
        }

        if (fixCorners || compactDi) {
            dlopen("/System/Library/PrivateFrameworks/SpringBoardUIServices.framework/SpringBoardUIServices", RTLD_LAZY);
            Class lm = objc_getClass("SBUISystemApertureLayoutMetrics");
            if (lm) {
                if (fixCorners) {
                    if (install_local_method(lm, "maximumContinuousCornerRadius", "d", 2,
                                             (IMP)yg_maxCornerRadius, (IMP *)&g_orig_maxCornerRadius)) {
                        write_log("hooked maximumContinuousCornerRadius -> 43.67");
                    }
                    dlopen("/System/Library/PrivateFrameworks/SpringBoard.framework/SpringBoard", RTLD_LAZY);
                    Class sacv = objc_getClass("SBSystemApertureContainerView");
                    BOOL hookedContainer = NO;
                    if (ios18 && sacv) {
                        if (install_local_method(sacv, "_setContinuousCornerRadius:", "v", 3,
                                                 (IMP)yg_sacvSetContCR, (IMP *)&g_orig_sacvSetContCR)) {
                            hookedContainer = YES;
                        }
                        if (install_local_method(sacv, "setIDCornerRadius:", "v", 3,
                                                 (IMP)yg_sacvSetIDCR, (IMP *)&g_orig_sacvSetIDCR)) {
                            hookedContainer = YES;
                        }
                        if (hookedContainer) write_log("hooked SBSystemApertureContainerView corner radius (local)");
                    }
                    if (!ios18 && !hookedContainer) {
                        dlopen("/System/Library/PrivateFrameworks/UIKitCore.framework/UIKitCore", RTLD_LAZY);
                        Class uiv = objc_getClass("UIView");
                        if (uiv) {
                            install_local_method(uiv, "_setContinuousCornerRadius:", "v", 3,
                                                 (IMP)yg_viewSetContCR, (IMP *)&g_orig_viewSetContCR);
                        }
                    }
                }
                if (compactDi) {
                    Method ms = class_getInstanceMethod(lm, sel_registerName("sensorRegionSize"));
                    if (ms) {
                        g_orig_sensorSize = (YGSize (*)(id, SEL))method_getImplementation(ms);
                        method_setImplementation(ms, (IMP)yg_compactSize);
                    }
                    Method mi = class_getInstanceMethod(lm, sel_registerName("_inertSize"));
                    if (mi) {
                        g_orig_inertSize = (YGSize (*)(id, SEL))method_getImplementation(mi);
                        method_setImplementation(mi, (IMP)yg_compactSize);
                    }
                    Method mc = class_getInstanceMethod(lm, sel_registerName("minimumCompactSize"));
                    if (mc) {
                        g_orig_minCompactSize = (YGSize (*)(id, SEL))method_getImplementation(mc);
                        method_setImplementation(mc, (IMP)yg_compactSize);
                    }
                    Method mr = class_getInstanceMethod(lm, sel_registerName("minimumContinuousCornerRadius"));
                    if (mr) {
                        g_orig_minCornerRadius = (double (*)(id, SEL))method_getImplementation(mr);
                        method_setImplementation(mr, (IMP)yg_minCornerRadius);
                    }
                    write_log("hooked compact_di -> 96x32 r=16");
                }
            }
        }

        if (homeSafeArea) {
            dlopen("/System/Library/PrivateFrameworks/SpringBoardHome.framework/SpringBoardHome", RTLD_LAZY);
            Class cfg = objc_getClass("SBIconListGridLayoutConfiguration");
            if (cfg) {
                Method m = class_getInstanceMethod(cfg, sel_registerName("portraitLayoutInsets"));
                if (m) {
                    g_home_safe_area = YES;
                    g_orig_portraitInsets = (YGEdgeInsets (*)(id, SEL))method_getImplementation(m);
                    method_setImplementation(m, (IMP)yg_portraitInsets);
                    write_log("hooked portraitLayoutInsets");
                }
            }
        }

        // keep a black pill behind the aperture when idle on lcd
        if (ios18 && diActive) {
            dlopen("/System/Library/PrivateFrameworks/SpringBoard.framework/SpringBoard", RTLD_LAZY);
            Class savc = objc_getClass("SBSystemApertureViewController");
            if (savc) {
                const char *layoutSel = g_ios18 ? "viewDidLayoutSubviews" : "viewWillLayoutSubviews";
                if (install_local_method(savc, layoutSel, "v", 2,
                                         (IMP)yg_savcLayout, (IMP *)&g_orig_savcViewWillLayout)) {
                    if (g_ios18) {
                        install_local_method(savc, "systemApertureContainerView:didChangeFrame:", "v", 4,
                                             (IMP)yg_primaryFrameChanged, (IMP *)&g_orig_primaryFrameChanged);
                    }
                    write_log("hooked SBSystemApertureViewController persistent idle capsule");
                }
            }
        }

        if (ios18 && [sbStyle isEqualToString:@"dynamic_split"]) {
            dlopen("/System/Library/PrivateFrameworks/SystemStatusUI.framework/SystemStatusUI", RTLD_LAZY);
            g_stui_legacy_phone = objc_getClass("STUIStatusBarVisualProvider_LegacyPhone");
            g_stui_phone = objc_getClass("STUIStatusBarVisualProvider_Phone");
            Class dsBase = objc_getClass("STUIStatusBarVisualProvider_DynamicSplit");
            Class dsMed = objc_getClass("STUIStatusBarVisualProvider_DynamicSplitMedium");
            g_stui_dynamic_split = dsMed ? dsMed : dsBase;
            Class stBar = objc_getClass("STUIStatusBar");
            if (g_stui_dynamic_split && g_stui_phone) {
                g_force_stui_split = YES;
                if (stBar) {
                    install_local_method(stBar, "_visualProviderClass", "#", 2,
                                         (IMP)yg_stuiVisualProviderClass, (IMP *)&g_orig_stuiVisualProviderClass);
                }
                SEL vpSel = sel_registerName("visualProviderSubclassForScreen:visualProviderInfo:");
                Method cm = class_getClassMethod(g_stui_phone, vpSel);
                if (cm && method_getImplementation(cm) != (IMP)yg_stuiVpSubclass) {
                    g_orig_stuiVpSubclass = (Class (*)(id, SEL, id, id))method_getImplementation(cm);
                    class_replaceMethod(object_getClass(g_stui_phone), vpSel, (IMP)yg_stuiVpSubclass, method_getTypeEncoding(cm));
                }
                if (dsBase) {
                    install_local_method(dsBase, "setupInContainerView:", "@", 3,
                                         (IMP)yg_stuiSetupInContainer, (IMP *)&g_orig_stuiSetupInContainer);
                    if (!g_ios18) {
                        install_local_method(dsBase, "avoidanceFrameUpdatedFromFrame:withAnimationSettings:options:", "v", 5,
                                             (IMP)yg_stuiAvoidanceUpdated, (IMP *)&g_orig_stuiAvoidanceUpdated);
                    }
                    Method ism = class_getInstanceMethod(dsBase, sel_registerName("itemSpacing"));
                    if (ism) {
                        class_replaceMethod(dsBase, sel_registerName("itemSpacing"),
                                            (IMP)yg_dsItemSpacing, method_getTypeEncoding(ism));
                    }
                }
                dlopen("/System/Library/PrivateFrameworks/UIKitCore.framework/UIKitCore", RTLD_LAZY);
                g_ui_legacy_phone = objc_getClass("_UIStatusBarVisualProvider_LegacyPhone");
                g_ui_phone = objc_getClass("_UIStatusBarVisualProvider_Phone");
                g_ui_dynamic_split = objc_getClass("_UIStatusBarVisualProvider_DynamicSplit");
                if (g_ui_dynamic_split && g_ui_phone) {
                    Method ucm = class_getClassMethod(g_ui_phone, vpSel);
                    if (ucm && method_getImplementation(ucm) != (IMP)yg_uiVpSubclass) {
                        g_orig_uiVpSubclass = (Class (*)(id, SEL, id, id))method_getImplementation(ucm);
                        class_replaceMethod(object_getClass(g_ui_phone), vpSel, (IMP)yg_uiVpSubclass, method_getTypeEncoding(ucm));
                    }
                }
                write_log("hooked STUIStatusBar -> DynamicSplit (iOS 18)");
            }
        }

        if ([sbStyle isEqualToString:@"dynamic_split"] && !ios18) {
            dlopen("/System/Library/PrivateFrameworks/UIKitCore.framework/UIKitCore", RTLD_LAZY);
            Class targetCls = objc_getClass("_UIStatusBarVisualProvider_DynamicSplit");
            if (targetCls) {
                g_forced_vp_class = targetCls;
                Class sbCls = objc_getClass("_UIStatusBar");
                if (sbCls) {
                    Method m = class_getInstanceMethod(sbCls, sel_registerName("_visualProviderClass"));
                    if (m) {
                        g_orig_sbVisualProviderClass = (Class (*)(id, SEL))method_getImplementation(m);
                        method_setImplementation(m, (IMP)yg_sbVisualProviderClass);
                    }
                }
                const char *bases[] = {
                    "_UIStatusBarVisualProvider_iOS",
                    "_UIStatusBarVisualProvider_Phone",
                    "_UIStatusBarVisualProvider_Split",
                    "_UIStatusBarVisualProvider_DynamicSplit",
                    NULL
                };
                for (int bi = 0; bases[bi] != NULL; bi++) {
                    Class bc = objc_getClass(bases[bi]);
                    if (!bc) continue;
                    Method m = class_getClassMethod(bc, sel_registerName("visualProviderSubclassForScreen:visualProviderInfo:"));
                    if (m && method_getImplementation(m) != (IMP)yg_vpSubclass) {
                        if (!g_orig_vpSubclass) g_orig_vpSubclass = (Class (*)(id, SEL, id, id))method_getImplementation(m);
                        method_setImplementation(m, (IMP)yg_vpSubclass);
                    }
                }
                Method srm = class_getInstanceMethod(targetCls, sel_registerName("sensorAreaRect"));
                if (srm) {
                    g_orig_sensorAreaRect = (YGRect (*)(id, SEL))method_getImplementation(srm);
                    method_setImplementation(srm, (IMP)yg_dsSensorAreaRect);
                }
                Method ssm = class_getInstanceMethod(targetCls, sel_registerName("sensorAreaSize"));
                if (ssm) method_setImplementation(ssm, (IMP)yg_dsSensorAreaSize);
                Method twm = class_getInstanceMethod(targetCls, sel_registerName("effectiveTargetDisplayWidth"));
                if (twm) method_setImplementation(twm, (IMP)yg_dsTargetWidth);
                Method tsm = class_getInstanceMethod(targetCls, sel_registerName("trailingScaleForWidth:includingPrivacyIndicator:"));
                if (tsm) {
                    g_orig_trailingScale = (double (*)(id, SEL, double, BOOL))method_getImplementation(tsm);
                    method_setImplementation(tsm, (IMP)yg_dsTrailingScale);
                }
                Method ism = class_getInstanceMethod(targetCls, sel_registerName("itemSpacing"));
                if (ism) method_setImplementation(ism, (IMP)yg_dsItemSpacing);
                write_log("hooked DynamicSplit clean");
            }
        }

        if (aodLcdFix) {
            dlopen("/System/Library/PrivateFrameworks/BacklightServicesHost.framework/BacklightServicesHost", RTLD_LAZY);
            Class osCls = objc_getClass("BLSHBacklightOSInterfaceProvider");
            if (osCls) {
                Method mSup = class_getInstanceMethod(osCls, sel_registerName("supportsFlipbookState"));
                if (mSup) method_setImplementation(mSup, (IMP)yg_retNO);
                Method mEn = class_getInstanceMethod(osCls, sel_registerName("isCAFlipbookEnabled"));
                if (mEn) method_setImplementation(mEn, (IMP)yg_retNO);
                Method mSet = class_getInstanceMethod(osCls, sel_registerName("setCAFlipbookEnabled:"));
                if (mSet) {
                    g_orig_setCAFlipbook = (void (*)(id, SEL, BOOL))method_getImplementation(mSet);
                    method_setImplementation(mSet, (IMP)yg_setCAFlipbookEnabled);
                }
            }
            Class tmCls = objc_getClass("BLSHBacklightTransitionStateMachine");
            if (tmCls) {
                Method mDis = class_getInstanceMethod(tmCls, sel_registerName("isFlipbookDisabled"));
                if (mDis) method_setImplementation(mDis, (IMP)yg_retYES);
                Method mSetDis = class_getInstanceMethod(tmCls, sel_registerName("setFlipbookDisabled:"));
                if (mSetDis) {
                    g_orig_setFlipbookDisabled = (void (*)(id, SEL, BOOL))method_getImplementation(mSetDis);
                    method_setImplementation(mSetDis, (IMP)yg_setFlipbookDisabled);
                }
            }
            write_log("hooked AOD LCD flipbook disable");
        }
    }
}

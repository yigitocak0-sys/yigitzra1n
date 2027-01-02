#include "ygr_cc_geometry.h"
#include "ygr_preferences.h"
#include <notify.h>
#include <stdatomic.h>
#include <dispatch/dispatch.h>
#import <Foundation/NSData.h>
#import <Foundation/NSJSONSerialization.h>
#import <Foundation/NSObject.h>
#import <Foundation/NSArray.h>
#import <Foundation/NSBundle.h>
#import <Foundation/NSCalendar.h>
#import <Foundation/NSCharacterSet.h>
#import <Foundation/NSDate.h>
#import <Foundation/NSLocale.h>
#import <Foundation/NSProcessInfo.h>
#import <Foundation/NSString.h>
#import <Foundation/NSThread.h>
#import <Foundation/NSDictionary.h>
#import <Foundation/NSValue.h>
#include <dlfcn.h>
#include <math.h>
#include <objc/message.h>
#include <objc/runtime.h>
#include <os/lock.h>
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
typedef struct { double a, b, c, d, tx, ty; } YGAffineTransform;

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
    uint64_t page = ((uint64_t)(uintptr_t)pc & ~0xfffULL) + ((uint64_t)imm << 12);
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
static double (*g_orig_cellSize)(id, SEL, NSInteger, double, double *);
static YGEdgeInsets (*g_orig_edges)(id, SEL);
static double (*g_orig_powerWidth)(id, SEL);
static NSString *(*g_orig_lockName)(id, SEL);
static NSString *(*g_orig_lockContentName)(id, SEL) = NULL;
static void (*g_orig_lockViewLayout)(id, SEL) = NULL;
static void (*g_orig_lockContentLayout)(id, SEL) = NULL;
static YGEdgeInsets (*g_orig_compactLegible)(id, SEL) = NULL;
static BOOL g_used_lock_fallback = NO;
static NSUInteger (*g_orig_gridType)(id, SEL);
static void (*g_orig_qaLayout)(id, SEL) = NULL;
static id (*g_orig_dsStyleAttrs)(id, SEL, NSInteger) = NULL;
static double (*g_orig_dsNormalIconScale)(id, SEL) = NULL;
static long (*g_orig_dsNormalIconSize)(id, SEL) = NULL;
static long (*g_orig_dsExpandedIconSize)(id, SEL) = NULL;
static double (*g_orig_dsMinScaleFactor)(id, SEL) = NULL;
static void (*g_orig_dsUpdateItemScale)(id, SEL, id, double) = NULL;
static void (*g_orig_dsUpdateItemHiddenScale)(id, SEL, id, BOOL, double) = NULL;
static double (*g_orig_dsTrailingScaleFixed)(id, SEL, double, BOOL) = NULL;
static double (*g_orig_dsLeadingScaleFixed)(id, SEL, double) = NULL;
static double (*g_orig_cskSubY)(id, SEL) = NULL;
static double (*g_orig_cskTimeY)(id, SEL) = NULL;
static double (*g_orig_cskCompY)(id, SEL) = NULL;
static double (*g_orig_cskLeadInset)(id, SEL) = NULL;
static double (*g_orig_cskLeadInsetCls)(id, SEL) = NULL;
static BOOL g_di_active = NO;
static double (*g_orig_ccHeaderHeight)(id, SEL) = NULL;
static void (*g_orig_hpLayoutSubviews)(id, SEL) = NULL;
static YGEdgeInsets (*g_orig_portraitInsets)(id, SEL) = NULL;
static void (*g_orig_viewSetContCR)(id, SEL, double) = NULL;
static void (*g_orig_sacvSetContCR)(id, SEL, double) = NULL;
static void (*g_orig_sacvSetIDCR)(id, SEL, double) = NULL;
static Class (*g_orig_stuiVisualProviderClass)(id, SEL) = NULL;
static Class (*g_orig_stuiVpSubclass)(id, SEL, id, id) = NULL;
static Class (*g_orig_uiVpSubclass)(id, SEL, id, id) = NULL;
static id (*g_orig_stuiSetupInContainer)(id, SEL, id) = NULL;
static void (*g_orig_stuiAvoidanceUpdated)(id, SEL, YGRect, id, unsigned long long) = NULL;
static YGRect (*g_orig_stuiAvoidanceFrame)(id, SEL) = NULL;
static void (*g_orig_stuiSetAvoidanceFrame)(id, SEL, YGRect, id, unsigned long long) = NULL;
static void (*g_orig_stuiSetAvoidanceFrame1)(id, SEL, YGRect) = NULL;
static void (*g_orig_savcViewWillLayout)(id, SEL) = NULL;
static void (*g_orig_primaryFrameChanged)(id, SEL, id, YGRect) = NULL;
static void (*g_orig_setCAFlipbook)(id, SEL, BOOL) = NULL;
static void (*g_orig_setFlipbookDisabled)(id, SEL, BOOL) = NULL;
static void (*g_orig_dateSetTransform)(id, SEL, YGAffineTransform) = NULL;
static NSInteger (*g_orig_bsHomeButtonType)(id, SEL) = NULL;
static id (*g_orig_homeBtnInit4)(id, SEL, id, NSInteger, id, id) = NULL;
static id (*g_orig_homeBtnInit2)(id, SEL, id, NSInteger) = NULL;
static id (*g_orig_homeBtnActionsInit)(id, SEL, NSInteger) = NULL;
static id (*g_orig_lockBtnInit8)(id, SEL, id, id, id, id, id, id, NSInteger, BOOL) = NULL;
static id (*g_orig_lockBtnInit6)(id, SEL, id, id, id, id, id, NSInteger) = NULL;
static id (*g_orig_lockBtnActionsInit)(id, SEL, NSInteger, id) = NULL;
static id (*g_orig_volBtnInit3)(id, SEL, id, id, NSInteger) = NULL;
static void (*g_orig_pressSetAllowed)(id, SEL, id) = NULL;
static void (*g_orig_clickAddShortcut)(id, SEL, id) = NULL;
static Class g_sb_click_gr_cls = Nil;
static NSInteger g_real_home_button_type = 1;

static Class g_forced_vp_class = Nil;
static Class g_stui_legacy_phone = Nil;
static Class g_stui_phone = Nil;
static Class g_stui_fallback = Nil;
static Class g_stui_dynamic_split = Nil;
static Class g_ui_legacy_phone = Nil;
static Class g_ui_phone = Nil;
static Class g_ui_fallback = Nil;
static Class g_ui_dynamic_split = Nil;
static BOOL g_home_safe_area = NO;
static BOOL g_compact_di = NO;
static BOOL g_ios18 = NO;
static BOOL g_a10_26 = NO;
static YGRCCGeometry g_cc26;
static BOOL g_d11_ios18 = NO;
static BOOL g_tight_di;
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

static BOOL is_ios26_or_newer(void) {
    NSOperatingSystemVersion v = [[NSProcessInfo processInfo] operatingSystemVersion];
    if (v.majorVersion >= 26) return YES;
    NSDictionary *sv = [NSDictionary dictionaryWithContentsOfFile:@"/System/Library/CoreServices/SystemVersion.plist"];
    if ([sv isKindOfClass:[NSDictionary class]]) {
        NSString *pv = sv[@"ProductVersion"];
        if ([pv isKindOfClass:[NSString class]] && [pv doubleValue] >= 26.0) return YES;
    }
    char rel[32] = {0};
    size_t sz = sizeof(rel);
    if (sysctlbyname("kern.osrelease", rel, &sz, NULL, 0) == 0) {
        int maj = atoi(rel);
        if (maj >= 25) return YES;
    }
    return NO;
}

static BOOL yg_is_springboard_process(void) {
    const char *prog = getprogname();
    return (prog != NULL && strcmp(prog, "SpringBoard") == 0);
}

typedef struct {
    double width;
    double height;
    double scale;
    double continuousCornerRadius;
} YGSBIconImageInfo;

@protocol YGSBIconCacheProto <NSObject>
- (instancetype)initWithDate:(id)date calendar:(id)calendar format:(NSInteger)format;
- (instancetype)initWithTypeIdentifier:(id)typeIdentifier layerGroups:(id)layerGroups;
- (id)prepareImageForDescriptor:(id)descriptor;
- (id)imageForDescriptor:(id)descriptor;
- (id)digest;
- (YGSize)size;
- (double)scale;
- (BOOL)placeholder;
- (id)dateTimeController;
- (id)currentDate;
- (id)imageProvider;
- (id)preparedISIcon;
- (id)activeDataSource;
- (id)iconTypeIdentifierForImageForIcon:(id)icon;
+ (id)sbh_iconImageAppearanceFromTraitCollection:(id)traits;
- (BOOL)hasGlass;
@end

#import <Foundation/NSCache.h>

@interface YGRIconImageMemo : NSObject {
    NSCache<NSString *, id> *_images;
    NSString *_scopeKey;
    NSDate *_calendarDate;
    NSCalendar *_calendar;
    id _typeIdentifier;
}
@property (atomic, copy) NSString *lastCachedKey;
- (instancetype)initWithScopeKey:(NSString *)scopeKey
                    calendarDate:(NSDate *)date
                        calendar:(NSCalendar *)calendar
                  typeIdentifier:(id)typeId;
- (BOOL)hasCachedImage;
- (void)invalidateImages;
@end

@implementation YGRIconImageMemo

- (instancetype)initWithScopeKey:(NSString *)scopeKey
                    calendarDate:(NSDate *)date
                        calendar:(NSCalendar *)calendar
                  typeIdentifier:(id)typeId {
    self = [super init];
    if (self) {
        _scopeKey = [scopeKey copy];
        _calendarDate = date;
        _calendar = calendar;
        _typeIdentifier = typeId;
        _images = [[NSCache alloc] init];
        _images.countLimit = 8;
        _images.name = [NSString stringWithFormat:@"com.yigitzra1n.iconmemo.%@", _scopeKey ?: @"default"];
    }
    return self;
}

- (NSString *)yg_compositeKeyForDescriptor:(id)descriptor {
    if (!descriptor) return nil;
    id<YGSBIconCacheProto> desc = (id<YGSBIconCacheProto>)descriptor;
    id digest = [desc digest];
    if (!digest) return nil;
    YGSize sz = [desc size];
    double sc = [desc scale];
    NSString *digestDesc = [digest description] ?: @"";
    return [NSString stringWithFormat:@"%@|%.2fx%.2f@%.2f|%lu|%@",
            _scopeKey ?: @"", sz.width, sz.height, sc, (unsigned long)[digest hash], digestDesc];
}

- (id)yg_spawnUnderlyingIcon {
    Class iconCls = objc_getClass("ISIcon");
    if (!iconCls) return nil;
    id raw = [iconCls alloc];
    if (_calendar && _calendarDate) {
        return [(id<YGSBIconCacheProto>)raw initWithDate:_calendarDate calendar:_calendar format:0];
    }
    if (_typeIdentifier) {
        return [(id<YGSBIconCacheProto>)raw initWithTypeIdentifier:_typeIdentifier layerGroups:@[]];
    }
    return nil;
}

- (BOOL)hasCachedImage {
    NSString *key = self.lastCachedKey;
    return (key != nil && [_images objectForKey:key] != nil);
}

- (void)invalidateImages {
    self.lastCachedKey = nil;
    [_images removeAllObjects];
}

- (id)imageForDescriptor:(id)descriptor {
    NSString *key = [self yg_compositeKeyForDescriptor:descriptor];
    return key ? [_images objectForKey:key] : nil;
}

- (id)prepareImageForDescriptor:(id)descriptor {
    NSString *key = [self yg_compositeKeyForDescriptor:descriptor];
    if (!key) return nil;
    id hit = [_images objectForKey:key];
    if (hit) return hit;

    id underlying = [self yg_spawnUnderlyingIcon];
    if (!underlying) return nil;
    id rendered = [(id<YGSBIconCacheProto>)underlying prepareImageForDescriptor:descriptor];
    if (rendered && ![(id<YGSBIconCacheProto>)rendered placeholder]) {
        [_images setObject:rendered forKey:key];
        self.lastCachedKey = key;
    }
    return rendered;
}

- (id)forwardingTargetForSelector:(SEL)aSelector {
    (void)aSelector;
    return [self yg_spawnUnderlyingIcon];
}

- (BOOL)respondsToSelector:(SEL)aSelector {
    if ([super respondsToSelector:aSelector]) return YES;
    Class iconCls = objc_getClass("ISIcon");
    return iconCls ? [iconCls instancesRespondToSelector:aSelector] : NO;
}

@end

static NSCache<NSString *, YGRIconImageMemo *> *yg_cal_memo_cache(void) {
    static NSCache<NSString *, YGRIconImageMemo *> *cache = nil;
    static dispatch_once_t onceToken;
    dispatch_once(&onceToken, ^{
        cache = [[NSCache alloc] init];
        cache.countLimit = 4;
        cache.name = @"com.yigitzra1n.iconmemo.calendar";
    });
    return cache;
}

static NSCache<NSString *, YGRIconImageMemo *> *yg_clk_memo_cache(void) {
    static NSCache<NSString *, YGRIconImageMemo *> *cache = nil;
    static dispatch_once_t onceToken;
    dispatch_once(&onceToken, ^{
        cache = [[NSCache alloc] init];
        cache.countLimit = 4;
        cache.name = @"com.yigitzra1n.iconmemo.clock";
    });
    return cache;
}

static _Atomic NSUInteger g_yg_cal_epoch = 0;
static Class g_yg_cal_app_cls = Nil;
static Class g_yg_clk_ds_cls = Nil;
static Class g_yg_trait_cls = Nil;
static id (*g_orig_calPreparedISIcon)(id, SEL) = NULL;
static void (*g_orig_calReloadIconImage)(id, SEL) = NULL;
static id (*g_orig_sbLeafLoadingIcon)(id, SEL, YGSBIconImageInfo, id, NSUInteger) = NULL;

static BOOL yg_cls_has_sel(Class cls, const char *selName, BOOL isClassMethod) {
    if (!cls || !selName) return NO;
    SEL sel = sel_registerName(selName);
    return isClassMethod ? (class_getClassMethod(cls, sel) != NULL)
                         : (class_getInstanceMethod(cls, sel) != NULL);
}

static BOOL yg_icon_services_ready(void) {
    Class iconCls = objc_getClass("ISIcon");
    Class descCls = objc_getClass("ISImageDescriptor");
    return yg_cls_has_sel(iconCls, "prepareImageForDescriptor:", NO) &&
           yg_cls_has_sel(iconCls, "initWithDate:calendar:format:", NO) &&
           yg_cls_has_sel(descCls, "digest", NO) &&
           yg_cls_has_sel(descCls, "size", NO) &&
           yg_cls_has_sel(descCls, "scale", NO);
}

static BOOL yg_traits_have_glass(id traits) {
    if (!g_yg_trait_cls || !traits) return NO;
    id appearance = [(id<YGSBIconCacheProto>)g_yg_trait_cls sbh_iconImageAppearanceFromTraitCollection:traits];
    if (!appearance || ![appearance respondsToSelector:sel_registerName("hasGlass")]) return NO;
    return [(id<YGSBIconCacheProto>)appearance hasGlass];
}

static YGRIconImageMemo *yg_calendar_memo_for_date(NSDate *date, NSCalendar *cal) {
    if (!date || !cal) return nil;
    NSCalendarUnit units = NSCalendarUnitEra | NSCalendarUnitYear | NSCalendarUnitMonth | NSCalendarUnitDay;
    NSDateComponents *comps = [cal components:units fromDate:date];
    if (!comps) return nil;
    NSString *lang = [[NSLocale preferredLanguages] firstObject] ?: @"";
    NSUInteger epoch = atomic_load(&g_yg_cal_epoch);
    NSString *scope = [NSString stringWithFormat:@"%04ld-%02ld-%02ld|e%ld|%@|%@|v%lu",
                       (long)comps.year, (long)comps.month, (long)comps.day,
                       (long)comps.era, cal.calendarIdentifier ?: @"", lang, (unsigned long)epoch];
    NSCache<NSString *, YGRIconImageMemo *> *pool = yg_cal_memo_cache();
    YGRIconImageMemo *memo = [pool objectForKey:scope];
    if (!memo) {
        memo = [[YGRIconImageMemo alloc] initWithScopeKey:scope
                                             calendarDate:date
                                                 calendar:cal
                                           typeIdentifier:nil];
        [pool setObject:memo forKey:scope];
    }
    return memo;
}

static YGRIconImageMemo *yg_clock_memo_for_type(id typeId) {
    if (!typeId) return nil;
    long long minuteBucket = (long long)floor([[NSDate date] timeIntervalSince1970] / 60.0);
    NSString *scope = [NSString stringWithFormat:@"clk:%@|m%lld", [typeId description] ?: @"", minuteBucket];
    NSCache<NSString *, YGRIconImageMemo *> *pool = yg_clk_memo_cache();
    YGRIconImageMemo *memo = [pool objectForKey:scope];
    if (!memo) {
        memo = [[YGRIconImageMemo alloc] initWithScopeKey:scope
                                             calendarDate:nil
                                                 calendar:nil
                                           typeIdentifier:typeId];
        [pool setObject:memo forKey:scope];
    }
    return memo;
}

static id yg_calPreparedISIcon(id self, SEL _cmd) {
    if (!yg_icon_services_ready()) {
        return g_orig_calPreparedISIcon ? g_orig_calPreparedISIcon(self, _cmd) : nil;
    }
    id dtc = [(id<YGSBIconCacheProto>)self dateTimeController];
    NSDate *date = dtc ? [(id<YGSBIconCacheProto>)dtc currentDate] : nil;
    NSCalendar *cal = [NSCalendar currentCalendar];
    YGRIconImageMemo *memo = yg_calendar_memo_for_date(date, cal);
    if (memo) return memo;
    return g_orig_calPreparedISIcon ? g_orig_calPreparedISIcon(self, _cmd) : nil;
}

static void yg_calReloadIconImage(id self, SEL _cmd) {
    atomic_fetch_add(&g_yg_cal_epoch, 1);
    [yg_cal_memo_cache() removeAllObjects];
    if (g_orig_calReloadIconImage) g_orig_calReloadIconImage(self, _cmd);
}

static id yg_clockIconServicesIcon(id self, SEL _cmd, id icon) {
    (void)_cmd;
    id typeId = [(id<YGSBIconCacheProto>)self iconTypeIdentifierForImageForIcon:icon];
    return yg_clock_memo_for_type(typeId);
}

static id yg_leafLoadingIconServicesIcon(id self, SEL _cmd, YGSBIconImageInfo info, id traits, NSUInteger options) {
    YGRIconImageMemo *kept = nil;
    if (g_yg_cal_app_cls && [self isKindOfClass:g_yg_cal_app_cls]) {
        id prov = [(id<YGSBIconCacheProto>)self imageProvider];
        id cand = prov ? [(id<YGSBIconCacheProto>)prov preparedISIcon] : nil;
        if ([cand isKindOfClass:[YGRIconImageMemo class]]) {
            kept = (YGRIconImageMemo *)cand;
        }
    } else if (g_yg_clk_ds_cls) {
        id src = [(id<YGSBIconCacheProto>)self activeDataSource];
        if (src && object_getClass(src) == g_yg_clk_ds_cls) {
            kept = (YGRIconImageMemo *)yg_clockIconServicesIcon(src, _cmd, self);
        }
    }
    if (kept && [kept hasCachedImage] && !yg_traits_have_glass(traits)) {
        return kept;
    }
    return g_orig_sbLeafLoadingIcon ? g_orig_sbLeafLoadingIcon(self, _cmd, info, traits, options) : nil;
}

static BOOL yg_install_calendar_icon_hook(Class calApp, Class calProvCls) {
    if (!yg_cls_has_sel(calApp, "imageProvider", NO) ||
        !yg_cls_has_sel(calApp, "reloadIconImage", NO) ||
        !yg_cls_has_sel(calProvCls, "preparedISIcon", NO) ||
        !yg_cls_has_sel(calProvCls, "dateTimeController", NO)) {
        return NO;
    }
    Method mPrep = class_getInstanceMethod(calProvCls, sel_registerName("preparedISIcon"));
    SEL reloadSel = sel_registerName("reloadIconImage");
    Method mReload = class_getInstanceMethod(calApp, reloadSel);
    if (!mPrep || !mReload) return NO;

    g_yg_cal_app_cls = calApp;
    g_orig_calPreparedISIcon = (id (*)(id, SEL))method_setImplementation(mPrep, (IMP)yg_calPreparedISIcon);
    g_orig_calReloadIconImage = (void (*)(id, SEL))method_getImplementation(mReload);
    if (!class_addMethod(calApp, reloadSel, (IMP)yg_calReloadIconImage, "v@:")) {
        method_setImplementation(mReload, (IMP)yg_calReloadIconImage);
    }
    return YES;
}

static BOOL yg_install_clock_icon_hook(Class clkDs) {
    if (!yg_cls_has_sel(clkDs, "iconTypeIdentifierForImageForIcon:", NO) ||
        yg_cls_has_sel(clkDs, "iconServicesIconForImageForIcon:", NO)) {
        return NO;
    }
    return class_addMethod(clkDs, sel_registerName("iconServicesIconForImageForIcon:"),
                           (IMP)yg_clockIconServicesIcon, "@@:@");
}

static void yg_install_ios26_icon_cache_hooks(void) {
    static BOOL installed = NO;
    if (installed) return;
    if (!yg_is_springboard_process()) return;

    dlopen("/System/Library/PrivateFrameworks/IconServices.framework/IconServices", RTLD_LAZY);
    dlopen("/System/Library/PrivateFrameworks/SpringBoardHome.framework/SpringBoardHome", RTLD_LAZY);
    dlopen("/System/Library/PrivateFrameworks/UIKitCore.framework/UIKitCore", RTLD_LAZY);

    const char *loadingSelName = "iconServicesIconForLoadingIconImageWithInfo:traitCollection:options:";
    Class sbLeafCls = objc_getClass("SBLeafIcon");
    Class traitCls = objc_getClass("UITraitCollection");
    Class appearanceCls = objc_getClass("SBHIconImageAppearance");
    if (!yg_icon_services_ready() ||
        !yg_cls_has_sel(sbLeafCls, loadingSelName, NO) ||
        !yg_cls_has_sel(sbLeafCls, "activeDataSource", NO) ||
        !yg_cls_has_sel(appearanceCls, "hasGlass", NO) ||
        !yg_cls_has_sel(traitCls, "sbh_iconImageAppearanceFromTraitCollection:", YES)) {
        write_log("skipped iOS 26 Calendar/Clock icon cache (runtime contract mismatch)");
        return;
    }

    Method mLoad = class_getInstanceMethod(sbLeafCls, sel_registerName(loadingSelName));
    if (!mLoad) return;

    BOOL calOK = yg_install_calendar_icon_hook(objc_getClass("SBHCalendarApplicationIcon"),
                                               objc_getClass("SBCalendarIconImageProvider"));
    BOOL clkOK = yg_install_clock_icon_hook(objc_getClass("SBHClockBackgroundIconDataSource"));
    if (!calOK && !clkOK) {
        write_log("skipped iOS 26 Calendar/Clock icon cache (no target hook installed)");
        return;
    }

    installed = YES;
    g_yg_trait_cls = traitCls;
    if (clkOK) g_yg_clk_ds_cls = objc_getClass("SBHClockBackgroundIconDataSource");
    g_orig_sbLeafLoadingIcon = (id (*)(id, SEL, YGSBIconImageInfo, id, NSUInteger))method_setImplementation(mLoad, (IMP)yg_leafLoadingIconServicesIcon);
    write_log("hooked iOS 26 Calendar/Clock home screen icon cache (NSCache, Glass-aware)");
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
    if ((sub == 2556 || sub == 2796) && g_ios18) {
        write_log([ce[@"YlEtTtHlNesRBMal1CqRaA"] boolValue]
                  ? "DI: DeviceSupportsDynamicIsland set in plist"
                  : "DI: DeviceSupportsDynamicIsland missing or false in plist");
    }
    return (sub == 2556 || sub == 2796 || sub == 2622 || sub == 2868);
}

static double yg_maxCornerRadius(id self, SEL _cmd) {
    (void)self;
    (void)_cmd;
    return 43.67;
}

// Home only. N56 (2) has the Plus grid with a 38 pt top, N61 (1) the 4.7" grid.
static NSUInteger yg_gridType(id self, SEL cmd) {
    (void)self;
    (void)cmd;
    return (g_d11_ios18 || g_screen_w == 414.0) ? 2 : 1;
}

static void yg_qaLayoutSubviews(id self, SEL cmd) {
    if (g_orig_qaLayout) g_orig_qaLayout(self, cmd);
    if (!self) return;
    YGRect b = ((YGRect (*)(id, SEL))objc_msgSend)(self, sel_registerName("bounds"));
    if (b.size.width < 200.0 || b.size.width > 450.0 || b.size.height < 300.0) return;
    id leftBtn = nil, rightBtn = nil;
    SEL flSel = sel_registerName("flashlightButton");
    SEL camSel = sel_registerName("cameraButton");
    if ([self respondsToSelector:flSel]) leftBtn = ((id (*)(id, SEL))objc_msgSend)(self, flSel);
    if ([self respondsToSelector:camSel]) rightBtn = ((id (*)(id, SEL))objc_msgSend)(self, camSel);
    if (!leftBtn && !rightBtn && [self respondsToSelector:sel_registerName("buttons")]) {
        NSArray *arr = ((NSArray *(*)(id, SEL))objc_msgSend)(self, sel_registerName("buttons"));
        if ([arr isKindOfClass:[NSArray class]] && arr.count >= 2) {
            leftBtn = arr[0];
            rightBtn = arr[1];
        }
    }
    SEL frameSel = sel_registerName("frame");
    SEL setFrameSel = sel_registerName("setFrame:");
    double insetX = 36.0;
    double bottomGap = 36.0;
    if (leftBtn) {
        YGRect f = ((YGRect (*)(id, SEL))objc_msgSend)(leftBtn, frameSel);
        if (f.size.width > 10.0 && f.size.height > 10.0) {
            double nx = insetX;
            double ny = b.size.height - bottomGap - f.size.height;
            if (fabs(f.origin.x - nx) > 0.25 || fabs(f.origin.y - ny) > 0.25) {
                f.origin.x = nx;
                f.origin.y = ny;
                ((void (*)(id, SEL, YGRect))objc_msgSend)(leftBtn, setFrameSel, f);
            }
        }
    }
    if (rightBtn) {
        YGRect f = ((YGRect (*)(id, SEL))objc_msgSend)(rightBtn, frameSel);
        if (f.size.width > 10.0 && f.size.height > 10.0) {
            double nx = b.size.width - insetX - f.size.width;
            double ny = b.size.height - bottomGap - f.size.height;
            if (fabs(f.origin.x - nx) > 0.25 || fabs(f.origin.y - ny) > 0.25) {
                f.origin.x = nx;
                f.origin.y = ny;
                ((void (*)(id, SEL, YGRect))objc_msgSend)(rightBtn, setFrameSel, f);
            }
        }
    }
}

static double yg_dsNormalIconScale(id self, SEL cmd) {
    (void)self;
    (void)cmd;
    return 1.18;
}

static long yg_dsNormalIconSize(id self, SEL cmd) {
    (void)self;
    (void)cmd;
    static BOOL logged_nis = NO;
    if (!logged_nis) {
        logged_nis = YES;
        write_log("6s DynamicSplit normalIconSize -> 5 (@2x native)");
    }
    return 5;
}

static long yg_dsExpandedIconSize(id self, SEL cmd) {
    (void)self;
    (void)cmd;
    return 11;
}

static double yg_dsMinScaleFactor(id self, SEL cmd) {
    (void)self;
    (void)cmd;
    return 1.0;
}

static id yg_dsStyleAttrs(id self, SEL cmd, NSInteger style) {
    id attrs = g_orig_dsStyleAttrs ? g_orig_dsStyleAttrs(self, cmd, style) : nil;
    if (attrs) {
        if ([attrs respondsToSelector:sel_registerName("iconSize")] &&
            [attrs respondsToSelector:sel_registerName("setIconSize:")]) {
            long curSz = ((long (*)(id, SEL))objc_msgSend)(attrs, sel_registerName("iconSize"));
            if (curSz == 1) {
                ((void (*)(id, SEL, long))objc_msgSend)(attrs, sel_registerName("setIconSize:"), 5);
            }
        }
        if ([attrs respondsToSelector:sel_registerName("iconScale")] &&
            [attrs respondsToSelector:sel_registerName("setIconScale:")]) {
            double cur = ((double (*)(id, SEL))objc_msgSend)(attrs, sel_registerName("iconScale"));
            if (cur > 0.1 && cur < 1.15) {
                ((void (*)(id, SEL, double))objc_msgSend)(attrs, sel_registerName("setIconScale:"), 1.18);
            }
        }
    }
    return attrs;
}

static double yg_dsFixedScale1(id self, SEL cmd, double w, BOOL privacy) {
    (void)self;
    (void)cmd;
    (void)w;
    (void)privacy;
    return 1.0;
}

static double yg_dsFixedLeading1(id self, SEL cmd, double w) {
    (void)self;
    (void)cmd;
    (void)w;
    return 1.0;
}

static void yg_dsUpdateItemScale(id self, SEL cmd, id item, double scale) {
    if (scale > 0.01 && scale < 1.0) scale = 1.0;
    if (g_orig_dsUpdateItemScale) g_orig_dsUpdateItemScale(self, cmd, item, scale);
}

static void yg_dsUpdateItemHiddenScale(id self, SEL cmd, id item, BOOL hidden, double scale) {
    if (scale > 0.01 && scale < 1.0) {
        static BOOL logged_hs = NO;
        if (!logged_hs) {
            logged_hs = YES;
            char buf[96];
            snprintf(buf, sizeof(buf), "6s clamped DynamicSplit item scale %.3f -> 1.000", scale);
            write_log(buf);
        }
        scale = 1.0;
    }
    if (g_orig_dsUpdateItemHiddenScale) g_orig_dsUpdateItemHiddenScale(self, cmd, item, hidden, scale);
}

static double yg_cskSubY(id self, SEL cmd) {
    (void)self;
    (void)cmd;
    return g_di_active ? 54.0 : 45.0;
}

static double yg_cskTimeY(id self, SEL cmd) {
    (void)self;
    (void)cmd;
    return g_di_active ? 81.0 : 72.0;
}

static double yg_cskCompY(id self, SEL cmd) {
    (void)self;
    (void)cmd;
    return g_di_active ? 179.0 : 170.0;
}

static double yg_cskLeadInset(id self, SEL cmd) {
    double orig = g_orig_cskLeadInset ? g_orig_cskLeadInset(self, cmd) : 0.0;
    return orig < 1.0 ? 26.0 : orig;
}

static double yg_cskLeadInsetCls(id self, SEL cmd) {
    double orig = g_orig_cskLeadInsetCls ? g_orig_cskLeadInsetCls(self, cmd) : 0.0;
    return orig < 1.0 ? 26.0 : orig;
}

static double yg_powerWidth(id self, SEL cmd) {
    // iOS 16 constrains the icon to 42 pt and leaves a 2 pt label gap.
    return fmax(90.0, g_orig_powerWidth(self, cmd));
}

typedef struct {
    double m11, m12, m13, m14;
    double m21, m22, m23, m24;
    double m31, m32, m33, m34;
    double m41, m42, m43, m44;
} YGTransform3D;

static id yg_find_package_view(id view, int depth) {
    if (!view || depth > 4) return nil;
    const char *cn = class_getName(object_getClass(view));
    if (cn && strstr(cn, "PackageView") != NULL) return view;
    Ivar iv = class_getInstanceVariable(object_getClass(view), "_lockView");
    if (iv) {
        id lv = object_getIvar(view, iv);
        if (lv) return lv;
    }
    if ([view respondsToSelector:sel_registerName("subviews")]) {
        NSArray *subs = ((NSArray *(*)(id, SEL))objc_msgSend)(view, sel_registerName("subviews"));
        for (id sv in subs) {
            id found = yg_find_package_view(sv, depth + 1);
            if (found) return found;
        }
    }
    return nil;
}

static void yg_scale_fallback_lock(id view) {
    if (!view || !g_used_lock_fallback) return;
    YGRect b = ((YGRect (*)(id, SEL))objc_msgSend)(view, sel_registerName("bounds"));
    if (b.size.height > 54.0) return;
    id target = yg_find_package_view(view, 0) ?: view;
    id layer = [target respondsToSelector:sel_registerName("layer")]
        ? ((id (*)(id, SEL))objc_msgSend)(target, sel_registerName("layer"))
        : nil;
    if (!layer) return;
    double s = g_d11_ios18 ? 0.80 : 0.82;
    double tx = g_d11_ios18 ? 0.5 : 0.5;
    double ty = g_d11_ios18 ? -0.8 : -0.6;
    YGTransform3D t = {
        s, 0, 0, 0,
        0, s, 0, 0,
        0, 0, 1, 0,
        tx, ty, 0, 1
    };
    ((void (*)(id, SEL, YGTransform3D))objc_msgSend)(layer, sel_registerName("setSublayerTransform:"), t);
    static BOOL logged_lock_scale = NO;
    if (!logged_lock_scale) {
        logged_lock_scale = YES;
        char buf[160];
        snprintf(buf, sizeof(buf), "scaled fallback lock %s (%.1fx%.1f) -> s=%.2f ty=%.1f",
                 class_getName(object_getClass(target)), b.size.width, b.size.height, s, ty);
        write_log(buf);
    }
}

static NSString *yg_resolve_lock_package(id self, NSString *name) {
    if (![name isKindOfClass:[NSString class]] || ![name hasPrefix:@"lock@"]) return name;
    NSBundle *bundle = [NSBundle bundleForClass:[self class]];
    if ([bundle pathForResource:name ofType:@"ca"]) return name;
    for (NSString *alt in @[@"lock@2x-812h", @"lock@2x-896h", @"lock@3x-812h", @"lock@3x-d73"]) {
        if ([bundle pathForResource:alt ofType:@"ca"]) {
            g_used_lock_fallback = YES;
            static BOOL logged_lock = NO;
            if (!logged_lock) {
                logged_lock = YES;
                char buf[160];
                snprintf(buf, sizeof(buf), "lock package %s -> %s", name.UTF8String, alt.UTF8String);
                write_log(buf);
            }
            return alt;
        }
    }
    return name;
}

static NSString *yg_lockName(id self, SEL cmd) {
    NSString *name = g_orig_lockName ? g_orig_lockName(self, cmd) : nil;
    return yg_resolve_lock_package(self, name);
}

static NSString *yg_lockContentName(id self, SEL cmd) {
    NSString *name = g_orig_lockContentName ? g_orig_lockContentName(self, cmd) : nil;
    return yg_resolve_lock_package(self, name);
}

static void yg_lockViewLayout(id self, SEL cmd) {
    if (g_orig_lockViewLayout) g_orig_lockViewLayout(self, cmd);
    yg_scale_fallback_lock(self);
}

static void yg_lockContentLayout(id self, SEL cmd) {
    if (g_orig_lockContentLayout) g_orig_lockContentLayout(self, cmd);
    yg_scale_fallback_lock(self);
}

static YGEdgeInsets yg_compactLegibleInsets(id self, SEL cmd) {
    YGEdgeInsets ins = g_orig_compactLegible ? g_orig_compactLegible(self, cmd) : (YGEdgeInsets){0.0, 10.0, 0.0, 10.0};
    double pad = g_d11_ios18 ? 4.5 : 5.0;
    ins.left = pad;
    ins.right = pad;
    return ins;
}

static double yg_ccHeaderHeight(id self, SEL cmd) {
    double h = g_orig_ccHeaderHeight ? g_orig_ccHeaderHeight(self, cmd) : 0.0;
    if (h > 80.0) {
        double nh = fmax(66.0, h - 28.0);
        static BOOL logged_cch = NO;
        if (!logged_cch) {
            logged_cch = YES;
            char buf[128];
            snprintf(buf, sizeof(buf), "CC statusBar headerHeight %.1f -> %.1f", h, nh);
            write_log(buf);
        }
        return nh;
    }
    return h;
}

static void yg_hpLayoutSubviews(id self, SEL cmd) {
    if (g_orig_hpLayoutSubviews) g_orig_hpLayoutSubviews(self, cmd);
    if (!self) return;
    YGRect b = ((YGRect (*)(id, SEL))objc_msgSend)(self, sel_registerName("bounds"));
    if (b.size.width > 450.0) return;
    SEL editSel = sel_registerName("editButton");
    SEL pwrSel = sel_registerName("powerButton");
    SEL frameSel = sel_registerName("frame");
    SEL setFrameSel = sel_registerName("setFrame:");
    SEL hiddenSel = sel_registerName("isHidden");
    SEL frontSel = sel_registerName("bringSubviewToFront:");
    SEL subsSel = sel_registerName("subviews");
    NSArray *subs = ((NSArray *(*)(id, SEL))objc_msgSend)(self, subsSel);
    if ([self respondsToSelector:editSel]) {
        id btn = ((id (*)(id, SEL))objc_msgSend)(self, editSel);
        if (btn && !((BOOL (*)(id, SEL))objc_msgSend)(btn, hiddenSel)) {
            YGRect f = ((YGRect (*)(id, SEL))objc_msgSend)(btn, frameSel);
            double ny = (f.origin.y > 14.0) ? 10.0 : f.origin.y;
            double nx = (f.origin.x < 12.0) ? 14.0 : f.origin.x;
            if (fabs(f.origin.x - nx) > 0.25 || fabs(f.origin.y - ny) > 0.25) {
                f.origin.x = nx;
                f.origin.y = ny;
                ((void (*)(id, SEL, YGRect))objc_msgSend)(btn, setFrameSel, f);
            }
            if (subs.lastObject != btn) ((void (*)(id, SEL, id))objc_msgSend)(self, frontSel, btn);
        }
    }
    if ([self respondsToSelector:pwrSel]) {
        id btn = ((id (*)(id, SEL))objc_msgSend)(self, pwrSel);
        if (btn && !((BOOL (*)(id, SEL))objc_msgSend)(btn, hiddenSel)) {
            YGRect f = ((YGRect (*)(id, SEL))objc_msgSend)(btn, frameSel);
            double ny = (f.origin.y > 14.0) ? 10.0 : f.origin.y;
            double nx = (f.origin.x + f.size.width > b.size.width - 12.0)
                ? (b.size.width - 14.0 - f.size.width) : f.origin.x;
            if (fabs(f.origin.x - nx) > 0.25 || fabs(f.origin.y - ny) > 0.25) {
                f.origin.x = nx;
                f.origin.y = ny;
                ((void (*)(id, SEL, YGRect))objc_msgSend)(btn, setFrameSel, f);
            }
            if (subs.lastObject != btn) ((void (*)(id, SEL, id))objc_msgSend)(self, frontSel, btn);
        }
    }
}

static double yg_minCornerRadius(id self, SEL _cmd) {
    (void)self;
    (void)_cmd;
    if (g_tight_di) return g_d11_ios18 ? 14.5 : 16.0;
    return 16.0;
}

static YGSize yg_compactSize(id self, SEL _cmd) {
    (void)self;
    (void)_cmd;
    if (g_tight_di) return g_d11_ios18 ? YGSizeMake(78.0, 29.0) : YGSizeMake(84.0, 32.0);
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

static BOOL yg_is_stui_fallback(Class c) {
    if (!c) return YES;
    if (g_stui_fallback && c == g_stui_fallback) return YES;
    const char *n = class_getName(c);
    return (n && strstr(n, "Fallback") != NULL);
}

static BOOL yg_is_ui_fallback(Class c) {
    if (!c) return YES;
    if (g_ui_fallback && c == g_ui_fallback) return YES;
    const char *n = class_getName(c);
    return (n && strstr(n, "Fallback") != NULL);
}

static Class yg_stuiVisualProviderClass(id self, SEL _cmd) {
    Class orig = g_orig_stuiVisualProviderClass ? g_orig_stuiVisualProviderClass(self, _cmd) : Nil;
    if (g_force_stui_split && g_stui_dynamic_split &&
        (orig == g_stui_legacy_phone || orig == g_stui_phone || yg_is_stui_fallback(orig))) {
        if (!g_logged_stui_vp) {
            g_logged_stui_vp = YES;
            char buf[160];
            snprintf(buf, sizeof(buf), "STUIStatusBar provider %s -> %s",
                     orig ? class_getName(orig) : "nil", class_getName(g_stui_dynamic_split));
            write_log(buf);
        }
        return g_stui_dynamic_split;
    }
    if (!g_force_stui_split && g_stui_legacy_phone && yg_is_stui_fallback(orig)) {
        if (!g_logged_stui_vp) {
            g_logged_stui_vp = YES;
            write_log("STUIStatusBar provider Fallback -> LegacyPhone");
        }
        return g_stui_legacy_phone;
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
    if (g_force_stui_split && g_stui_dynamic_split &&
        (orig == g_stui_legacy_phone || orig == g_stui_phone || yg_is_stui_fallback(orig))) {
        if (!g_logged_stui_vp) {
            g_logged_stui_vp = YES;
            char buf[192];
            snprintf(buf, sizeof(buf), "STUI +vpSubclass %s -> %s",
                     orig ? class_getName(orig) : "nil", class_getName(g_stui_dynamic_split));
            write_log(buf);
        }
        return g_stui_dynamic_split;
    }
    if (!g_force_stui_split && g_stui_legacy_phone && yg_is_stui_fallback(orig)) {
        if (!g_logged_stui_vp) {
            g_logged_stui_vp = YES;
            write_log("STUI +vpSubclass Fallback -> LegacyPhone");
        }
        return g_stui_legacy_phone;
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
    if (g_force_stui_split && g_ui_dynamic_split &&
        (orig == g_ui_legacy_phone || orig == g_ui_phone || yg_is_ui_fallback(orig))) {
        if (!g_logged_ui_vp) {
            g_logged_ui_vp = YES;
            char buf[192];
            snprintf(buf, sizeof(buf), "UI +vpSubclass %s -> %s",
                     orig ? class_getName(orig) : "nil", class_getName(g_ui_dynamic_split));
            write_log(buf);
        }
        return g_ui_dynamic_split;
    }
    if (!g_force_stui_split && g_ui_legacy_phone && yg_is_ui_fallback(orig)) {
        if (!g_logged_ui_vp) {
            g_logged_ui_vp = YES;
            write_log("UI +vpSubclass Fallback -> LegacyPhone");
        }
        return g_ui_legacy_phone;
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
    if (g_tight_di) return g_d11_ios18 ? 7.5 : 9.0;
    if (g_di_subtype == 2556 || g_di_subtype == 2796) return 11.333333333333336;
    return 14.0;
}

static YGEdgeInsets yg_sensorEdges(id self, SEL cmd) {
    YGEdgeInsets edges = g_orig_edges(self, cmd);
    edges.top = yg_di_top_y();
    return edges;
}

static YGRect yg_target_sensor_rect(double screenW) {
    YGSize s = g_compact_di ? yg_compactSize(nil, NULL) : YGSizeMake(125.0, 36.67);
    double sw = (screenW > 200.0) ? screenW : g_screen_w;
    return YGRectMake((sw - s.width) / 2.0, yg_di_top_y(), s.width, s.height);
}

static YGRect yg_stui_sensor_rect(double statusBarW) {
    double sw = (statusBarW >= 300.0 && statusBarW <= 500.0) ? statusBarW : g_screen_w;
    double scale = (!g_d11_ios18 && g_ios18 && sw >= 410.0) ? (414.0 / 360.0) : 1.0;
    YGRect r = yg_target_sensor_rect(sw);
    double w = r.size.width * scale;
    return YGRectMake((sw - w) / 2.0, r.origin.y * scale, w, r.size.height * scale);
}

static void (*g_orig_ccuiLayoutSubviews)(id, SEL) = NULL;

typedef struct { NSUInteger column, row, width, height; } YGCCLayoutRect;

@protocol YGCCView <NSObject>
- (YGRect)bounds;
- (YGRect)convertRect:(YGRect)rect fromView:(id)view;
- (id)window;
- (id<YGCCView>)c2AnimationContainerView;
- (void)enumerateOverlayModuleViewsWithBlock:(void (^)(id<YGCCView>, YGCCLayoutRect))block;
- (id<YGCCView>)delegate;
- (id<YGCCView>)expandedStatusBar;
- (NSInteger)orientation;
- (BOOL)alignCompactAndExpandedStatusBars;
- (void)layoutIfNeeded;
- (YGRect)frameForPartWithIdentifier:(NSString *)part;
- (YGPoint)offsetForPartWithIdentifier:(NSString *)part;
- (void)setOffset:(YGPoint)offset forPartWithIdentifier:(NSString *)part;
@end

@protocol YGCC26View <YGCCView>
- (BOOL)isDescendantOfView:(id)view;
- (BOOL)isHidden;
- (id<YGCC26View>)compactStatusBar;
- (YGPoint)center;
- (void)setCenter:(YGPoint)point;
- (id<YGCC26View>)superview;
- (YGRect)convertRect:(YGRect)rect toView:(id)view;
@end

/* A gesture container can still translate a completed layout. Correct only an intact
   four-column grid at rest, using one parent so module hit targets travel with it. */
static void yg_align_cc26_grid(id<YGCC26View> bar, id<YGCC26View> window, double statusHeight) {
    if (![bar respondsToSelector:@selector(delegate)]) return;
    id<YGCCView> owner = [bar delegate];
    if (![owner respondsToSelector:@selector(enumerateOverlayModuleViewsWithBlock:)]) return;
    __block id<YGCC26View> grid = nil;
    __block double left = INFINITY, right = -INFINITY, top = INFINITY;
    __block BOOL mixed = NO;
    [owner enumerateOverlayModuleViewsWithBlock:^(id<YGCCView> module, YGCCLayoutRect slot) {
        if (slot.row != 0 || ![module respondsToSelector:@selector(c2AnimationContainerView)] ||
            ![module respondsToSelector:@selector(superview)]) return;
        id<YGCCView> tile = [module c2AnimationContainerView];
        if (!tile || [tile window] != window) return;
        YGRect rect = [window convertRect:[tile bounds] fromView:tile];
        if (rect.size.width <= 0 || rect.size.height <= 0 ||
            rect.origin.x >= g_cc26.width || rect.origin.x + rect.size.width <= 0) return;
        id<YGCC26View> parent = [(id<YGCC26View>)module superview];
        if (grid && parent != grid) mixed = YES;
        grid = parent;
        left = fmin(left, rect.origin.x);
        right = fmax(right, rect.origin.x + rect.size.width);
        top = fmin(top, rect.origin.y);
    }];
    if (!grid || mixed || ![grid superview] || [bar isDescendantOfView:grid] ||
        [grid isKindOfClass:objc_getClass("UIScrollView")] ||
        fabs((right - left) - (g_cc26.width - 2 * g_cc26.side)) > 1 ||
        top < 0 || top > 165) return;
    id<YGCC26View> parent = [grid superview];
    YGRect src = [parent convertRect:YGRectMake(left, top, 1, 1) fromView:window];
    double targetTop = g_cc26.gridTop + statusHeight - g_cc26.statusHeight;
    YGRect dst = [parent convertRect:YGRectMake(g_cc26.side, targetTop, 1, 1) fromView:window];
    double dx = dst.origin.x - src.origin.x, dy = dst.origin.y - src.origin.y;
    if (!isfinite(dx) || !isfinite(dy) || fabs(dx) > 50 || fabs(dy) > 92) return;
    if (fabs(dx) < 0.01 && fabs(dy) < 0.01) return;
    YGPoint center = [grid center];
    [grid setCenter:(YGPoint){center.x + dx, center.y + dy}];
}

static void yg_cc26Layout(id<YGCC26View> self, SEL cmd) {
    g_orig_ccuiLayoutSubviews(self, cmd);
    id<YGCC26View> window = [self window];
    if (!window) return;
    YGRect screen = [window bounds];
    if (!ygr_cc_portrait(g_cc26, screen.size.width, screen.size.height)) return;
    if ([self respondsToSelector:@selector(orientation)] && [self orientation] != 1) return;

    id<YGCC26View> bar = [self respondsToSelector:@selector(expandedStatusBar)]
        ? (id<YGCC26View>)[self expandedStatusBar] : nil;
    if ((!bar || [bar isHidden] || [bar window] != window) &&
        [self respondsToSelector:@selector(compactStatusBar)]) bar = [self compactStatusBar];
    if (!bar || [bar window] != window) bar = self;
    id<YGCC26View> parent = [bar superview];
    if (!parent) return;
    YGRect box = [bar bounds];
    if (!(box.size.width > 0 && box.size.height > 0)) return;
    double height = g_cc26.statusHeight;
    double top = box.origin.y + (box.size.height - height) / 2;
    if ([bar respondsToSelector:@selector(frameForPartWithIdentifier:)]) {
        YGRect l = [bar frameForPartWithIdentifier:@"fittingLeadingPartIdentifier"];
        YGRect r = [bar frameForPartWithIdentifier:@"fittingTrailingPartIdentifier"];
        if (l.size.height > 0 && r.size.height > 0) {
            top = fmin(l.origin.y, r.origin.y);
            double measured = fmax(l.origin.y + l.size.height, r.origin.y + r.size.height) - top;
            if (measured >= 14 && measured <= 30) height = measured;
        }
    }
    /* Keep Control Center status bar vertically pinned 2px below the real Dynamic Island pill,
       without shifting horizontally or colliding with + / power buttons at y=10pt. */
    YGRect from = [bar convertRect:YGRectMake(box.origin.x, top, box.size.width, 0) toView:parent];
    YGRect to = [parent convertRect:YGRectMake(screen.origin.x, screen.origin.y + g_cc26.statusTop,
                                              g_cc26.width, 0) fromView:window];
    double dy = to.origin.y - from.origin.y;
    if (!isfinite(dy) || fabs(dy) > 160) return;
    if (fabs(dy) < 0.25) return;
    YGPoint center = [bar center];
    [bar setCenter:(YGPoint){center.x, center.y + dy}];
}

static void yg_install_cc26(BOOL plus, BOOL island, BOOL gestures) {
    g_cc26 = ygr_cc_geometry(plus, island, gestures);
    /* Override with real slim DI pill geometry + proven dead-center horizontal margins (side=20, 68/14). */
    double pillTop = yg_di_top_y();
    double pillH = g_compact_di ? yg_compactSize(nil, NULL).height : 36.67;
    double twoPx = plus ? (2.0 / 3.0) : 1.0;
    g_cc26.pillTop = pillTop;
    g_cc26.pillHeight = pillH;
    g_cc26.edge = plus ? 68.0 : 64.0;
    g_cc26.spacing = plus ? 14.0 : 12.0;
    g_cc26.side = 20.0;
    g_cc26.statusTop = island ? (pillTop + pillH + twoPx) : 20.0;
    g_cc26.gridTop = island ? (g_cc26.statusTop + 26.0) : 36.0;
    void *lib = dlopen("/Applications/yigitzra1n.app/libygr_ccfix.dylib", RTLD_LOCAL | RTLD_LAZY);
    YGRCCInstall install = lib ? (YGRCCInstall)dlsym(lib, "ygr_cc_install_26") : NULL;
    if (!install) {
        lib = dlopen("/usr/lib/libygr_ccfix.dylib", RTLD_LOCAL | RTLD_LAZY);
        install = lib ? (YGRCCInstall)dlsym(lib, "ygr_cc_install_26") : NULL;
    }
    int hooks = install ? install(g_cc26) : 0;
    BOOL bar = install_local_method(objc_getClass("CCUIStatusBar"), "layoutSubviews", "v", 2,
                                    (IMP)yg_cc26Layout, (IMP *)&g_orig_ccuiLayoutSubviews);
    (void)yg_align_cc26_grid;
    char line[192];
    snprintf(line, sizeof(line), "CC26 hooks=%d bar=%d DI=%d gestures=%d status=%.3f grid=%.3f side=%.1f",
             hooks, bar, island, gestures, g_cc26.statusTop, g_cc26.gridTop, g_cc26.side);
    write_log(line);
}

static atomic_bool yg_fastTransitions;
static atomic_bool yg_reduceBlur;
static atomic_bool yg_reduceMotionCached;
static _Atomic(IMP) yg_originalDuration;
static _Atomic(IMP) yg_originalScale;
static _Atomic(IMP) yg_originalBackdropInit;
static Class yg_basicAnimation;
static SEL yg_keyPathSel;
static BOOL (*yg_reduceMotion)(void);

static void yg_refresh_reduce_motion_main(void) {
    if (!yg_reduceMotion) {
        yg_reduceMotion = (BOOL (*)(void))dlsym(RTLD_DEFAULT, "UIAccessibilityIsReduceMotionEnabled");
    }
    BOOL rm = yg_reduceMotion ? yg_reduceMotion() : NO;
    atomic_store_explicit(&yg_reduceMotionCached, rm, memory_order_relaxed);
}

static void yg_duration(id animation, SEL cmd, double duration) {
    void (*orig)(id, SEL, double) = (void (*)(id, SEL, double))atomic_load_explicit(&yg_originalDuration, memory_order_acquire);
    if (!orig) return;
    if (atomic_load_explicit(&yg_fastTransitions, memory_order_relaxed) &&
        object_getClass(animation) == yg_basicAnimation && duration >= 0.2 && duration <= 0.6 &&
        !atomic_load_explicit(&yg_reduceMotionCached, memory_order_relaxed)) {
        NSString *key = ((id (*)(id, SEL))objc_msgSend)(animation, yg_keyPathSel);
        if ([key isEqualToString:@"position"] || [key isEqualToString:@"transform"] ||
            [key isEqualToString:@"opacity"]) duration *= 0.85;
    }
    orig(animation, cmd, duration);
}

static void yg_backdropScale(id layer, SEL cmd, double scale) {
    void (*orig)(id, SEL, double) = (void (*)(id, SEL, double))atomic_load_explicit(&yg_originalScale, memory_order_acquire);
    if (!orig) return;
    if (atomic_load_explicit(&yg_reduceBlur, memory_order_relaxed) && scale > 0.35 && scale <= 3.0) scale = 0.35;
    orig(layer, cmd, scale);
}

static id yg_backdropInit(id self, SEL cmd) {
    id (*origInit)(id, SEL) = (id (*)(id, SEL))atomic_load_explicit(&yg_originalBackdropInit, memory_order_acquire);
    id obj = origInit ? origInit(self, cmd) : nil;
    void (*origScale)(id, SEL, double) = (void (*)(id, SEL, double))atomic_load_explicit(&yg_originalScale, memory_order_acquire);
    if (obj && origScale && atomic_load_explicit(&yg_reduceBlur, memory_order_relaxed)) {
        origScale(obj, sel_registerName("setScale:"), 0.35);
    }
    return obj;
}

static void yg_install_double_setter_atomic(Class cls, const char *name, IMP impl, _Atomic(IMP) *original) {
    if (!cls || atomic_load_explicit(original, memory_order_acquire) != NULL) return;
    SEL s = sel_registerName(name);
    Method method = class_getInstanceMethod(cls, s);
    if (!method || method_getNumberOfArguments(method) != 3) return;
    char rtype[16] = {0};
    char arg[16] = {0};
    method_getReturnType(method, rtype, sizeof(rtype));
    method_getArgumentType(method, 2, arg, sizeof(arg));
    if (rtype[0] != 'v' || strcmp(arg, "d") != 0) return;
    IMP prev = method_getImplementation(method);
    if (!prev || prev == impl) return;
    atomic_store_explicit(original, prev, memory_order_release);
    class_replaceMethod(cls, s, impl, method_getTypeEncoding(method));
}

static void yg_install_init_atomic(Class cls, IMP impl, _Atomic(IMP) *original) {
    if (!cls || atomic_load_explicit(original, memory_order_acquire) != NULL) return;
    SEL s = sel_registerName("init");
    Method method = class_getInstanceMethod(cls, s);
    if (!method || method_getNumberOfArguments(method) != 2) return;
    char rtype[16] = {0};
    method_getReturnType(method, rtype, sizeof(rtype));
    if (rtype[0] != '@') return;
    IMP prev = method_getImplementation(method);
    if (!prev || prev == impl) return;
    atomic_store_explicit(original, prev, memory_order_release);
    class_replaceMethod(cls, s, impl, method_getTypeEncoding(method));
}

static void yg_reload_performance(void) {
    NSData *data = [NSData dataWithContentsOfFile:@YG_PERF_PATH];
    NSDictionary *state = data ? [NSJSONSerialization JSONObjectWithData:data options:0 error:NULL] : nil;
    BOOL enabled = [state isKindOfClass:NSDictionary.class] &&
        [@[@"balanced", @"ultra"] containsObject:state[@"profile"]];
    BOOL wantBlur = enabled && (state[@"reduced_blur"] == nil || [state[@"reduced_blur"] boolValue]);
    atomic_store_explicit(&yg_fastTransitions, enabled, memory_order_relaxed);
    atomic_store_explicit(&yg_reduceBlur, wantBlur, memory_order_relaxed);
    if (!enabled) return;
    dlopen("/System/Library/Frameworks/QuartzCore.framework/QuartzCore", RTLD_LAZY);
    yg_basicAnimation = objc_getClass("CABasicAnimation");
    yg_keyPathSel = sel_registerName("keyPath");
    if ([NSThread isMainThread]) {
        yg_refresh_reduce_motion_main();
    } else {
        dispatch_async(dispatch_get_main_queue(), ^{
            yg_refresh_reduce_motion_main();
        });
    }
    if (yg_basicAnimation && class_getInstanceMethod(yg_basicAnimation, yg_keyPathSel)) {
        yg_install_double_setter_atomic(yg_basicAnimation, "setDuration:", (IMP)yg_duration, &yg_originalDuration);
    }
    Class backdropCls = objc_getClass("CABackdropLayer");
    if (wantBlur && backdropCls) {
        yg_install_double_setter_atomic(backdropCls, "setScale:", (IMP)yg_backdropScale, &yg_originalScale);
        yg_install_init_atomic(backdropCls, (IMP)yg_backdropInit, &yg_originalBackdropInit);
    }
    write_log(atomic_load_explicit(&yg_originalDuration, memory_order_acquire) ? "A10 animation adjustment active" : "A10 duration setter unavailable");
    if (wantBlur)
        write_log(atomic_load_explicit(&yg_originalScale, memory_order_acquire) ? "A10 backdrop scale cap (0.35 + init) active" : "A10 backdrop scale setter unavailable");
}

static void yg_install_performance(void) {
    static dispatch_once_t onceToken;
    dispatch_once(&onceToken, ^{
        yg_reload_performance();
        static int token;
        notify_register_dispatch(YG_PERF_NOTIFICATION, &token, dispatch_get_main_queue(), ^(int unused) {
            (void)unused;
            yg_reload_performance();
        });
        static int rmToken;
        notify_register_dispatch("com.apple.accessibility.reduce.motion.status", &rmToken, dispatch_get_main_queue(), ^(int unused) {
            (void)unused;
            yg_refresh_reduce_motion_main();
        });
    });
}

static void yg_ccuiLayoutSubviews(id<YGCCView> self, SEL cmd) {
    g_orig_ccuiLayoutSubviews(self, cmd);
    if ([self orientation] != 1 || [self alignCompactAndExpandedStatusBars]) return;
    id<YGCCView> bar = [self expandedStatusBar], owner = [self delegate];
    if (![bar respondsToSelector:@selector(frameForPartWithIdentifier:)] ||
        ![bar respondsToSelector:@selector(offsetForPartWithIdentifier:)] ||
        ![bar respondsToSelector:@selector(setOffset:forPartWithIdentifier:)]) return;

    NSString *lead = @"leadingPartIdentifier", *trail = @"trailingPartIdentifier";
    [bar layoutIfNeeded];
    YGRect l = [bar frameForPartWithIdentifier:@"fittingLeadingPartIdentifier"];
    YGRect r = [bar frameForPartWithIdentifier:@"fittingTrailingPartIdentifier"];
    if (l.origin.x > r.origin.x) {
        YGRect tmp = l; l = r; r = tmp;
        NSString *part = lead; lead = trail; trail = part;
    }

    YGSize size = [bar bounds].size;
    __block double left = INFINITY, right = -INFINITY, top = INFINITY;
    BOOL measured = l.size.width > 0 && r.size.width > 0 && l.size.height > 0 && r.size.height > 0;
    if (measured && [owner respondsToSelector:@selector(enumerateOverlayModuleViewsWithBlock:)]) {
        [owner enumerateOverlayModuleViewsWithBlock:^(id<YGCCView> module, YGCCLayoutRect slot) {
            (void)slot;
            if (![module respondsToSelector:@selector(c2AnimationContainerView)]) return;
            id<YGCCView> tile = [module c2AnimationContainerView];
            if (!tile || [tile window] != [bar window]) return;
            YGRect f = [bar convertRect:[tile bounds] fromView:tile];
            double x = f.origin.x, end = x + f.size.width;
            if (!(f.size.width > 0 && f.size.height > 0 && end > 0 && x < size.width)) return;
            if (f.origin.y < 0 || f.origin.y > 3 * size.height) return;
            left = fmin(left, x);
            right = fmax(right, end);
            top = fmin(top, f.origin.y);
        }];
    }

    double dy = 17.0 - (yg_stui_sensor_rect(size.width).size.height - 5.0 / 3.0);
    double dxL = 0, dxR = 0;
    if (isfinite(top)) {
        YGPoint a = [bar offsetForPartWithIdentifier:lead];
        YGPoint b = [bar offsetForPartWithIdentifier:trail];
        double bottom = fmax(l.origin.y + l.size.height - a.y, r.origin.y + r.size.height - b.y);
        if (isfinite(bottom)) dy = top - 12.0 - bottom;
        double xL = left - (l.origin.x - a.x);
        double xR = right - (r.origin.x + r.size.width - b.x);
        if (fabs(xL) < size.width / 8) dxL = xL;
        if (fabs(xR) < size.width / 8) dxR = xR;
        static BOOL logged;
        if (!logged) {
            logged = YES;
            char buf[200];
            snprintf(buf, sizeof(buf), "CC expanded edges %.2f..%.2f gap %.2f, tiles %.2f..%.2f, offsets %.2f/%.2f y %.2f",
                     l.origin.x, r.origin.x + r.size.width, top - fmax(l.origin.y + l.size.height, r.origin.y + r.size.height),
                     left, right, dxL, dxR, dy);
            write_log(buf);
        }
    }
    [bar setOffset:(YGPoint){dxL, dy} forPartWithIdentifier:lead];
    [bar setOffset:(YGPoint){dxR, dy} forPartWithIdentifier:trail];
}

static BOOL yg_ivar_matches_prefix(Ivar iv, const char *prefix) {
    if (!iv || !prefix) return NO;
    const char *enc = ivar_getTypeEncoding(iv);
    return enc && strncmp(enc, prefix, strlen(prefix)) == 0;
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
    if (yg_ivar_matches_prefix(ivRect, "{CGRect=")) {
        *(YGRect *)((uint8_t *)(__bridge void *)vp + ivar_getOffset(ivRect)) = target;
    }
    if (yg_ivar_matches_prefix(ivWidth, "d")) {
        *(double *)((uint8_t *)(__bridge void *)vp + ivar_getOffset(ivWidth)) = sw;
    }
    if (yg_ivar_matches_prefix(ivInsets, "{NSDirectionalEdgeInsets=")) {
        YGDirEdgeInsets ins = g_d11_ios18 ? (YGDirEdgeInsets){ 0.0, 8.0, 0.0, 8.0 }
                                          : (g_ios18 ? (YGDirEdgeInsets){ 0.0, 12.0, 0.0, 12.0 }
                                                     : (YGDirEdgeInsets){ 0.0, 24.0, 0.0, 18.0 });
        *(YGDirEdgeInsets *)((uint8_t *)(__bridge void *)vp + ivar_getOffset(ivInsets)) = ins;
    }
    if (ivFlags) {
        const char *fenc = ivar_getTypeEncoding(ivFlags);
        if (fenc && (fenc[0] == '{' || fenc[0] == 'C' || fenc[0] == 'c' || fenc[0] == 'I' || fenc[0] == 'i' || fenc[0] == 'Q' || fenc[0] == 'q')) {
            uint8_t *fp = (uint8_t *)(__bridge void *)vp + ivar_getOffset(ivFlags);
            *fp |= 0x07u;
        }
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

static YGRect yg_normalize_stui_avoidance_frame(id bar, YGRect r) {
    if (!bar || !g_ios18 || !g_tight_di) return r;
    id win = ((id (*)(id, SEL))objc_msgSend)(bar, sel_registerName("window"));
    Class switcherCls = objc_getClass("SBMainSwitcherWindow");
    if (!win || !switcherCls || ![win isKindOfClass:switcherCls]) return r;
    YGRect b = ((YGRect (*)(id, SEL))objc_msgSend)(bar, sel_registerName("bounds"));
    double bw = b.size.width;
    if (bw < 300.0 || bw > 500.0) return r;
    double baseW = g_d11_ios18 ? 360.0 : bw;
    YGRect pillBase = yg_target_sensor_rect(baseW);
    double scale = bw / baseW;
    double pillX = pillBase.origin.x * scale;
    double pillW = pillBase.size.width * scale;
    if (fabs(r.origin.x - pillX) < 1.5 &&
        r.size.width > pillW + 4.0 &&
        r.size.width < pillW + 40.0) {
        static BOOL logged_af = NO;
        if (!logged_af) {
            logged_af = YES;
            char buf[192];
            snprintf(buf, sizeof(buf), "clamped asymmetric switcher avoidanceFrame (%.1f,w=%.1f) -> w=%.1f (bw=%.0f)",
                     r.origin.x, r.size.width, pillW, bw);
            write_log(buf);
        }
        r.size.width = pillW;
    }
    return r;
}

static YGRect yg_stuiAvoidanceFrame(id self, SEL _cmd) {
    YGRect r = g_orig_stuiAvoidanceFrame ? g_orig_stuiAvoidanceFrame(self, _cmd) : YGRectMake(0, 0, 0, 0);
    return yg_normalize_stui_avoidance_frame(self, r);
}

static void yg_stuiSetAvoidanceFrame(id self, SEL _cmd, YGRect frame, id animSettings, unsigned long long opts) {
    frame = yg_normalize_stui_avoidance_frame(self, frame);
    if (g_orig_stuiSetAvoidanceFrame) {
        g_orig_stuiSetAvoidanceFrame(self, _cmd, frame, animSettings, opts);
    }
}

static void yg_stuiSetAvoidanceFrame1(id self, SEL _cmd, YGRect frame) {
    frame = yg_normalize_stui_avoidance_frame(self, frame);
    if (g_orig_stuiSetAvoidanceFrame1) {
        g_orig_stuiSetAvoidanceFrame1(self, _cmd, frame);
    }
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
        void *rawAlloc = ((void *(*)(id, SEL))objc_msgSend)(uiViewCls, sel_registerName("alloc"));
        void *rawInit = rawAlloc ? ((void *(*)(void *, SEL, YGRect))objc_msgSend)(rawAlloc, sel_registerName("initWithFrame:"), r) : NULL;
        pill = (__bridge_transfer id)rawInit;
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
    static BOOL seen;
    if (!seen) {
        seen = YES;
        write_log("DI: aperture VC reached layout");
    }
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
    return yg_target_sensor_rect(g_screen_w).size;
}

static YGRect yg_dsSensorAreaRect(id self, SEL _cmd) {
    YGRect orig = g_orig_sensorAreaRect ? g_orig_sensorAreaRect(self, _cmd) : YGRectMake(0, 0, 0, 0);
    YGRect r = yg_target_sensor_rect(g_screen_w);
    if (!g_logged_sensor_rect) {
        g_logged_sensor_rect = YES;
        char buf[192];
        snprintf(buf, sizeof(buf), "ds sensorAreaRect orig=(%.1f,%.1f,%.1f,%.1f) -> (%.1f,%.2f,%.1f,%.2f)",
                 orig.origin.x, orig.origin.y, orig.size.width, orig.size.height,
                 r.origin.x, r.origin.y, r.size.width, r.size.height);
        write_log(buf);
    }
    return r;
}

static double yg_dsTargetWidth(id self, SEL _cmd) {
    (void)self;
    (void)_cmd;
    return g_screen_w;
}

static double yg_cellSize(id self, SEL cmd, NSInteger type, double size, double *baseline) {
    double points = g_orig_cellSize(self, cmd, type, size, baseline);
    // UIKitCore 20H392: 6 is LTE. Keep the provider's baseline and smaller fonts.
    return type == 6 ? fmin(points, 12.0) : points;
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
            if (ins.bottom > 125.0) ins.bottom = 122.0;
            // Translate the grid without increasing the vertical cell pitch.
            ins.top = g_tight_di ? (g_d11_ios18 ? 46.0 : 50.0) : targetTop;
            ins.bottom += targetTop - ins.top;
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

static void yg_dateSetTransform(id self, SEL _cmd, YGAffineTransform t) {
    if (fabs(t.a - t.d) < 0.01 && t.a >= 0.94 && t.a <= 0.995 &&
        fabs(t.b) < 0.001 && fabs(t.c) < 0.001 &&
        fabs(t.tx) < 0.01 && fabs(t.ty) < 0.01) {
        static BOOL logged_aod_tf = NO;
        if (!logged_aod_tf) {
            logged_aod_tf = YES;
            char buf[96];
            snprintf(buf, sizeof(buf), "neutralized AOD date scale transform %.3f -> 1.000", t.a);
            write_log(buf);
        }
        t = (YGAffineTransform){1.0, 0.0, 0.0, 1.0, 0.0, 0.0};
    }
    if (g_orig_dateSetTransform) g_orig_dateSetTransform(self, _cmd, t);
}

static NSInteger yg_bsHomeButtonType(id self, SEL _cmd) {
    (void)self;
    (void)_cmd;
    return 2;
}

static id yg_homeBtnInit4(id self, SEL _cmd, id ss, NSInteger t, id act, id cfg) {
    (void)t;
    return g_orig_homeBtnInit4 ? g_orig_homeBtnInit4(self, _cmd, ss, g_real_home_button_type, act, cfg) : self;
}

static id yg_homeBtnInit2(id self, SEL _cmd, id ss, NSInteger t) {
    (void)t;
    return g_orig_homeBtnInit2 ? g_orig_homeBtnInit2(self, _cmd, ss, g_real_home_button_type) : self;
}

static id yg_homeBtnActionsInit(id self, SEL _cmd, NSInteger t) {
    (void)t;
    return g_orig_homeBtnActionsInit ? g_orig_homeBtnActionsInit(self, _cmd, g_real_home_button_type) : self;
}

static id yg_lockBtnInit8(id self, SEL _cmd, id ss, id sd, id prox, id hb, id vb, id act, NSInteger t, BOOL cg) {
    (void)t;
    return g_orig_lockBtnInit8 ? g_orig_lockBtnInit8(self, _cmd, ss, sd, prox, hb, vb, act, g_real_home_button_type, cg) : self;
}

static id yg_lockBtnInit6(id self, SEL _cmd, id ss, id sd, id prox, id hb, id vb, NSInteger t) {
    (void)t;
    return g_orig_lockBtnInit6 ? g_orig_lockBtnInit6(self, _cmd, ss, sd, prox, hb, vb, g_real_home_button_type) : self;
}

static id yg_lockBtnActionsInit(id self, SEL _cmd, NSInteger t, id prox) {
    (void)t;
    return g_orig_lockBtnActionsInit ? g_orig_lockBtnActionsInit(self, _cmd, g_real_home_button_type, prox) : self;
}

static id yg_volBtnInit3(id self, SEL _cmd, id ss, id sd, NSInteger t) {
    (void)t;
    return g_orig_volBtnInit3 ? g_orig_volBtnInit3(self, _cmd, ss, sd, g_real_home_button_type) : self;
}

static BOOL yg_press_types_match(id arr, const NSInteger *vals, NSUInteger count) {
    if (![arr isKindOfClass:[NSArray class]]) return NO;
    NSArray *a = (NSArray *)arr;
    if (a.count != count) return NO;
    for (NSUInteger i = 0; i < count; i++) {
        if (![a[i] respondsToSelector:@selector(integerValue)]) return NO;
        if ([a[i] integerValue] != vals[i]) return NO;
    }
    return YES;
}

static void yg_pressSetAllowed(id self, SEL _cmd, id arr) {
    static const NSInteger kLockVol3[3] = {104, 102, 103};
    static const NSInteger kLockVol2[2] = {104, 102};
    if (g_sb_click_gr_cls && object_getClass(self) == g_sb_click_gr_cls &&
        (yg_press_types_match(arr, kLockVol3, 3) || yg_press_types_match(arr, kLockVol2, 2))) {
        arr = @[@104, @101];
        write_log("X Gestures: remapped screenshot SBClickGestureRecognizer allowedPressTypes -> [104, 101] (Power+Home)");
    }
    if (g_orig_pressSetAllowed) g_orig_pressSetAllowed(self, _cmd, arr);
}

static void yg_clickAddShortcut(id self, SEL _cmd, id arr) {
    static const NSInteger kLockVol2[2] = {104, 102};
    static const NSInteger kLockVol3[3] = {104, 102, 103};
    if (g_sb_click_gr_cls && object_getClass(self) == g_sb_click_gr_cls &&
        (yg_press_types_match(arr, kLockVol2, 2) || yg_press_types_match(arr, kLockVol3, 3))) {
        write_log("X Gestures: skipped screenshot SBClickGestureRecognizer [104, 102] shortcut");
        return;
    }
    if (g_orig_clickAddShortcut) g_orig_clickAddShortcut(self, _cmd, arr);
}

__attribute__((constructor))
static void yigitzra1n_sb_init(void) {
    @autoreleasepool {
        if (!yg_is_springboard_process()) {
            // Never hook or mutate globals outside SpringBoard (safe for dlopen probe/tools).
            return;
        }

        char hw[32];
        detect_hw_geometry(hw, sizeof(hw));

        BOOL ios26 = is_ios26_or_newer();
        BOOL ios18 = ios26 || is_ios18_or_newer();
        BOOL plus = !strcasecmp(hw, "D111AP") || !strcasecmp(hw, "D11AP");
        g_a10_26 = ios26 && (plus || !strcasecmp(hw, "D101AP") || !strcasecmp(hw, "D10AP"));
        g_ios18 = ios18;

        if (ios26) {
            write_log("init: SpringBoard on iOS 26+ (libyigitzra1n_sb v7.0.0)");
        }

        if (strncmp(hw, "D11", 3) == 0 && !ios26) {
            if (dlopen("/System/Library/PrivateFrameworks/ControlCenterUIKit.framework/ControlCenterUIKit", RTLD_NOW | RTLD_GLOBAL)) {
                const double grid[2]   = { 65.0, 12.0 };
                const double bounds[4] = { 0.0, 0.0, 389.0, 736.0 };
                const double side[1]   = { 55.0 };
                BOOL ok1 = yg_prime_cc_doubles("CCUIPortraitMainListGridGeometryInfo", grid, 2);
                BOOL ok2 = yg_prime_cc_doubles("CCUIReferenceScreenBounds", bounds, 4);
                BOOL ok3 = yg_prime_cc_doubles("CCUIPortraitGridLayoutSideMargin", side, 1);
                write_log((ok1 && ok2 && ok3)
                    ? "primed 4-col centered ControlCenterUIKit geometry (65/12, side=55)"
                    : "skipped 4-col ControlCenterUIKit geometry (symbol/pattern mismatch)");
            }
        } else if (ios26 && (strncmp(hw, "D11", 3) == 0 || strncmp(hw, "D10", 3) == 0)) {
            if (dlopen("/System/Library/PrivateFrameworks/ControlCenterUIKit.framework/ControlCenterUIKit", RTLD_NOW | RTLD_GLOBAL)) {
                const BOOL is_d11 = (strncmp(hw, "D11", 3) == 0);
                const double grid[2]   = { is_d11 ? 68.0 : 64.0, is_d11 ? 14.0 : 12.0 };
                const double bounds[4] = { 0.0, 0.0, is_d11 ? 414.0 : 375.0, is_d11 ? 736.0 : 667.0 };
                const double side[1]   = { is_d11 ? 24.0 : 20.0 };
                BOOL ok1 = yg_prime_cc_doubles("CCUIPortraitMainListGridGeometryInfo", grid, 2);
                BOOL ok2 = yg_prime_cc_doubles("CCUIReferenceScreenBounds", bounds, 4);
                BOOL ok3 = yg_prime_cc_doubles("CCUIPortraitGridLayoutSideMargin", side, 1);
                if (ok1 && ok2 && ok3) {
                    write_log(is_d11 ? "primed 4-col centered ControlCenterUIKit geometry (68/14, side=24)" : "primed 4-col ControlCenterUIKit geometry (64/12, 375x667, side=20)");
                } else if (ok1 && ok2) {
                    write_log(is_d11 ? "primed 4-col ControlCenterUIKit grid+bounds (68/14, 414x736; sideMargin skipped)" : "primed 4-col ControlCenterUIKit grid+bounds (64/12, 375x667; sideMargin skipped)");
                } else {
                    write_log("skipped 4-col ControlCenterUIKit geometry (symbol/pattern mismatch)");
                }
            }
        }

        if (ios26) {
            yg_install_ios26_icon_cache_hooks();
        }

        {
            dlopen("/System/Library/PrivateFrameworks/SystemStatus.framework/SystemStatus", RTLD_LAZY);
            Class simCls = objc_getClass("STTelephonyStatusDomainSIMInfo");
            if (simCls) {
                BOOL h1 = install_local_method(simCls, "serviceDescription", "@", 2,
                                               (IMP)yg_serviceDescription, (IMP *)&g_orig_serviceDesc);
                BOOL h2 = install_local_method(simCls, "secondaryServiceDescription", "@", 2,
                                               (IMP)yg_secServiceDescription, (IMP *)&g_orig_secServiceDesc);
                if (h1 || h2) {
                    write_log("hooked STTelephonyStatusDomainSIMInfo (SIM-aware yigitzra1n)");
                } else {
                    write_log("skipped STTelephonyStatusDomainSIMInfo (selector/signature mismatch)");
                }
            }
            int initSim = yg_ct_sim_present_cached();
            if (initSim >= 0) {
                yg_record_sim_state(initSim == 1);
            }
        }

        g_d11_ios18 = ios18 && (strncmp(hw, "D11", 3) == 0);
        BOOL a10 = ios18 && (g_d11_ios18 || strncmp(hw, "D10", 3) == 0);
        if (a10) {
            yg_install_performance();
        }

        NSDictionary *prefs = [NSDictionary dictionaryWithContentsOfFile:@YG_SB_PREFS_PATH];
        if (g_a10_26) {
            NSMutableDictionary *merged = [prefs mutableCopy] ?: [NSMutableDictionary dictionary];
            NSDictionary *app = [NSDictionary dictionaryWithContentsOfFile:@YG_APP_PREFS_PATH];
            for (NSString *key in @[@"dynamic_island_enabled", @"x_gestures"]) {
                if ([app[key] isKindOfClass:NSNumber.class]) merged[key] = app[key];
            }
            prefs = merged;
        }
        if (![prefs isKindOfClass:NSDictionary.class]) return;

        BOOL mgDi = read_mg_has_dynamic_island();
        BOOL diPref = (prefs[@"dynamic_island_enabled"] != nil) ? [prefs[@"dynamic_island_enabled"] boolValue] : mgDi;
        BOOL diActive = mgDi && diPref;
        g_di_active = diActive;

        BOOL fixCorners = diActive && [prefs[@"fix_di_corners"] boolValue];
        BOOL compactDi = diActive && [prefs[@"compact_di"] boolValue];
        BOOL homeSafeArea = diActive && [prefs[@"home_safe_area"] boolValue];
        NSString *sbStyle = (diActive && [prefs[@"status_bar_style"] isKindOfClass:[NSString class]]) ? prefs[@"status_bar_style"] : @"";
        BOOL aodLcdFix = [prefs[@"aod_lcd_fix"] boolValue];
        BOOL xGestures = [prefs[@"x_gestures"] boolValue];
        g_compact_di = compactDi;
        BOOL n71 = !ios18 && strncmp(hw, "N71", 3) == 0;
        if (g_d11_ios18) g_screen_w = 360.0;
        g_tight_di = compactDi && (n71 || a10);

        if (g_a10_26) {
            yg_install_cc26(plus, diActive, xGestures);
        }

        BOOL n71Island = n71 && diActive && g_di_subtype == 2556;
        if (!fixCorners && !compactDi && !homeSafeArea && sbStyle.length == 0 && !aodLcdFix &&
            !xGestures && !(ios18 && diActive) && !n71Island) {
            return;
        }

        if (xGestures) {
            g_real_home_button_type = (strncmp(hw, "D1", 2) == 0) ? 1 : 0;
            dlopen("/System/Library/PrivateFrameworks/BaseBoard.framework/BaseBoard", RTLD_LAZY);
            Class bsPlat = objc_getClass("BSPlatform");
            if (bsPlat) {
                SEL shSel = sel_registerName("sharedInstance");
                SEL hbSel = sel_registerName("homeButtonType");
                if ([bsPlat respondsToSelector:shSel]) {
                    id inst = ((id (*)(id, SEL))objc_msgSend)(bsPlat, shSel);
                    if (inst && [inst respondsToSelector:hbSel]) {
                        NSInteger curType = ((NSInteger (*)(id, SEL))objc_msgSend)(inst, hbSel);
                        if (curType == 0 || curType == 1) {
                            g_real_home_button_type = curType;
                        }
                    }
                }
                if (install_local_method(bsPlat, "homeButtonType", "q", 2,
                                         (IMP)yg_bsHomeButtonType, (IMP *)&g_orig_bsHomeButtonType)) {
                    dlopen("/System/Library/PrivateFrameworks/SpringBoard.framework/SpringBoard", RTLD_LAZY);
                    dlopen("/System/Library/PrivateFrameworks/SpringBoardHome.framework/SpringBoardHome", RTLD_LAZY);
                    dlopen("/System/Library/PrivateFrameworks/CoverSheet.framework/CoverSheet", RTLD_LAZY);
                    if (a10 || n71 || g_screen_w == 414.0) {
                        Class grid = objc_getClass("SBHDefaultIconListLayoutProvider");
                        if (!grid || !install_local_method(object_getClass(grid), "currentDeviceScreenType", "Q", 2,
                                                  (IMP)yg_gridType, (IMP *)&g_orig_gridType))
                            write_log("DI: Home grid override unavailable");
                    }
                    install_local_method(objc_getClass("CSQuickActionsView"), "layoutSubviews", "v", 2,
                                         (IMP)yg_qaLayoutSubviews, (IMP *)&g_orig_qaLayout);
                    if (n71 || (ios18 && strncmp(hw, "D10", 3) == 0)) {
                        dlopen("/System/Library/PrivateFrameworks/CoverSheetKit.framework/CoverSheetKit", RTLD_LAZY);
                        Class csk = objc_getClass("CSProminentLayoutController");
                        if (csk) {
                            install_local_method(csk, "subtitleElementBoundingTopY", "d", 2,
                                                 (IMP)yg_cskSubY, (IMP *)&g_orig_cskSubY);
                            install_local_method(csk, "timeElementBoundingTopY", "d", 2,
                                                 (IMP)yg_cskTimeY, (IMP *)&g_orig_cskTimeY);
                            install_local_method(csk, "complicationElementBoundingTopY", "d", 2,
                                                 (IMP)yg_cskCompY, (IMP *)&g_orig_cskCompY);
                            install_local_method(csk, "leadingPortraitLayoutInset", "d", 2,
                                                 (IMP)yg_cskLeadInset, (IMP *)&g_orig_cskLeadInset);
                            Method clm = class_getClassMethod(csk, sel_registerName("leadingPortraitLayoutInset"));
                            if (clm && method_getImplementation(clm) != (IMP)yg_cskLeadInsetCls) {
                                g_orig_cskLeadInsetCls = (double (*)(id, SEL))method_getImplementation(clm);
                                class_replaceMethod(object_getClass(csk), sel_registerName("leadingPortraitLayoutInset"),
                                                    (IMP)yg_cskLeadInsetCls, method_getTypeEncoding(clm));
                            }
                            write_log("hooked CSProminentLayoutController (667h date/time spacing)");
                        }
                    }
                    if (a10) {
                        dlopen("/System/Library/PrivateFrameworks/ControlCenterUI.framework/ControlCenterUI", RTLD_LAZY);
                        if (!ios26) {
                            install_local_method(objc_getClass("CCUIOverlayStatusBarPresentationProvider"), "_effectiveHeaderViewHeight", "d", 2,
                                                 (IMP)yg_ccHeaderHeight, (IMP *)&g_orig_ccHeaderHeight);
                        }
                        install_local_method(objc_getClass("CCUIHeaderPocketView"), "layoutSubviews", "v", 2,
                                             (IMP)yg_hpLayoutSubviews, (IMP *)&g_orig_hpLayoutSubviews);
                    }
                    Class hbCls = objc_getClass("SBHomeHardwareButton");
                    if (hbCls) {
                        install_local_method(hbCls, "initWithScreenshotGestureRecognizer:homeButtonType:buttonActions:gestureRecognizerConfiguration:", "@", 6,
                                             (IMP)yg_homeBtnInit4, (IMP *)&g_orig_homeBtnInit4);
                        install_local_method(hbCls, "initWithScreenshotGestureRecognizer:homeButtonType:", "@", 4,
                                             (IMP)yg_homeBtnInit2, (IMP *)&g_orig_homeBtnInit2);
                    }
                    Class hbaCls = objc_getClass("SBHomeHardwareButtonActions");
                    if (hbaCls) {
                        install_local_method(hbaCls, "initWitHomeButtonType:", "@", 3,
                                             (IMP)yg_homeBtnActionsInit, (IMP *)&g_orig_homeBtnActionsInit);
                    }
                    Class lbCls = objc_getClass("SBLockHardwareButton");
                    if (lbCls) {
                        install_local_method(lbCls, "initWithScreenshotGestureRecognizer:shutdownGestureRecognizer:proximitySensorManager:homeHardwareButton:volumeHardwareButton:buttonActions:homeButtonType:createGestures:", "@", 10,
                                             (IMP)yg_lockBtnInit8, (IMP *)&g_orig_lockBtnInit8);
                        install_local_method(lbCls, "initWithScreenshotGestureRecognizer:shutdownGestureRecognizer:proximitySensorManager:homeHardwareButton:volumeHardwareButton:homeButtonType:", "@", 8,
                                             (IMP)yg_lockBtnInit6, (IMP *)&g_orig_lockBtnInit6);
                    }
                    Class lbaCls = objc_getClass("SBLockHardwareButtonActions");
                    if (lbaCls) {
                        install_local_method(lbaCls, "initWithHomeButtonType:proximitySensorManager:", "@", 4,
                                             (IMP)yg_lockBtnActionsInit, (IMP *)&g_orig_lockBtnActionsInit);
                    }
                    Class vbCls = objc_getClass("SBVolumeHardwareButton");
                    if (vbCls) {
                        install_local_method(vbCls, "initWithScreenshotGestureRecognizer:shutdownGestureRecognizer:homeButtonType:", "@", 5,
                                             (IMP)yg_volBtnInit3, (IMP *)&g_orig_volBtnInit3);
                    }
                    g_sb_click_gr_cls = objc_getClass("SBClickGestureRecognizer");
                    Class pgCls = objc_getClass("SBPressGestureRecognizer");
                    if (pgCls && g_sb_click_gr_cls) {
                        install_local_method(pgCls, "setAllowedPressTypes:", "v", 3,
                                             (IMP)yg_pressSetAllowed, (IMP *)&g_orig_pressSetAllowed);
                        install_local_method(g_sb_click_gr_cls, "addShortcutWithPressTypes:", "v", 3,
                                             (IMP)yg_clickAddShortcut, (IMP *)&g_orig_clickAddShortcut);
                    }
                    char buf[128];
                    snprintf(buf, sizeof(buf), "hooked X Gestures (BSPlatform homeButtonType -> 2, hw=%ld)",
                             (long)g_real_home_button_type);
                    write_log(buf);
                }
            }
        }

        if (n71Island) {
            dlopen("/System/Library/PrivateFrameworks/SpringBoard.framework/SpringBoard", RTLD_LAZY);
            install_local_method(objc_getClass("SBPowerAlertElement"), "_trailingViewWidth", "d", 2,
                                 (IMP)yg_powerWidth, (IMP *)&g_orig_powerWidth);
        }

        if (diActive) {
            dlopen("/System/Library/PrivateFrameworks/SpringBoardUIServices.framework/SpringBoardUIServices", RTLD_LAZY);
            Class plv = objc_getClass("SBUIProudLockIconView");
            if (plv) {
                install_local_method(plv, "fileNameForCurrentDevice", "@", 2,
                                     (IMP)yg_lockName, (IMP *)&g_orig_lockName);
                install_local_method(plv, "layoutSubviews", "v", 2,
                                     (IMP)yg_lockViewLayout, (IMP *)&g_orig_lockViewLayout);
            }
            Class plcv = objc_getClass("SBUIProudLockIconContentView");
            if (plcv) {
                install_local_method(plcv, "_fileNameForCurrentDevice", "@", 2,
                                     (IMP)yg_lockContentName, (IMP *)&g_orig_lockContentName);
                install_local_method(plcv, "layoutSubviews", "v", 2,
                                     (IMP)yg_lockContentLayout, (IMP *)&g_orig_lockContentLayout);
            }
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
                    install_local_method(lm, "sensorRegionSize", "{CGSize=dd}", 2,
                                         (IMP)yg_compactSize, (IMP *)&g_orig_sensorSize);
                    install_local_method(lm, "_inertSize", "{CGSize=dd}", 2,
                                         (IMP)yg_compactSize, (IMP *)&g_orig_inertSize);
                    install_local_method(lm, "minimumCompactSize", "{CGSize=dd}", 2,
                                         (IMP)yg_compactSize, (IMP *)&g_orig_minCompactSize);
                    install_local_method(lm, "minimumContinuousCornerRadius", "d", 2,
                                         (IMP)yg_minCornerRadius, (IMP *)&g_orig_minCornerRadius);
                    if (g_tight_di) {
                        install_local_method(lm, "minimumScreenEdgeInsets", "{NSDirectionalEdgeInsets=", 2,
                                             (IMP)yg_sensorEdges, (IMP *)&g_orig_edges);
                    }
                    if (g_tight_di) {
                        install_local_method(lm, "compactLegibleAreaInsets", "{NSDirectionalEdgeInsets=", 2,
                                             (IMP)yg_compactLegibleInsets, (IMP *)&g_orig_compactLegible);
                    }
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
                const char *layoutSel = "viewWillLayoutSubviews";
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

        if (ios18 && ([sbStyle isEqualToString:@"dynamic_split"] || xGestures)) {
            BOOL wantSplit = [sbStyle isEqualToString:@"dynamic_split"];
            dlopen("/System/Library/PrivateFrameworks/SystemStatusUI.framework/SystemStatusUI", RTLD_LAZY);
            g_stui_legacy_phone = objc_getClass("STUIStatusBarVisualProvider_LegacyPhone");
            g_stui_phone = objc_getClass("STUIStatusBarVisualProvider_Phone");
            g_stui_fallback = objc_getClass("STUIStatusBarVisualProvider_Fallback");
            Class dsBase = objc_getClass("STUIStatusBarVisualProvider_DynamicSplit");
            Class dsMed = objc_getClass("STUIStatusBarVisualProvider_DynamicSplitMedium");
            g_stui_dynamic_split = dsMed ? dsMed : dsBase;
            Class stBar = objc_getClass("STUIStatusBar");
            if (g_stui_phone && (wantSplit ? (g_stui_dynamic_split != Nil) : (g_stui_legacy_phone != Nil))) {
                g_force_stui_split = wantSplit;
                if (stBar) {
                    install_local_method(stBar, "_visualProviderClass", "#", 2,
                                         (IMP)yg_stuiVisualProviderClass, (IMP *)&g_orig_stuiVisualProviderClass);
                    if (wantSplit && g_tight_di) {
                        BOOL hAf = install_local_method(stBar, "avoidanceFrame", "{CGRect=", 2,
                                                        (IMP)yg_stuiAvoidanceFrame, (IMP *)&g_orig_stuiAvoidanceFrame);
                        BOOL hSaf3 = install_local_method(stBar, "setAvoidanceFrame:animationSettings:options:", "v", 5,
                                                          (IMP)yg_stuiSetAvoidanceFrame, (IMP *)&g_orig_stuiSetAvoidanceFrame);
                        BOOL hSaf1 = install_local_method(stBar, "setAvoidanceFrame:", "v", 3,
                                                          (IMP)yg_stuiSetAvoidanceFrame1, (IMP *)&g_orig_stuiSetAvoidanceFrame1);
                        char abuf[128];
                        snprintf(abuf, sizeof(abuf), "hooked STUI avoidanceFrame=%d set3=%d set1=%d", hAf ? 1 : 0, hSaf3 ? 1 : 0, hSaf1 ? 1 : 0);
                        write_log(abuf);
                    }
                }
                SEL vpSel = sel_registerName("visualProviderSubclassForScreen:visualProviderInfo:");
                Method cm = class_getClassMethod(g_stui_phone, vpSel);
                if (cm && method_getImplementation(cm) != (IMP)yg_stuiVpSubclass) {
                    g_orig_stuiVpSubclass = (Class (*)(id, SEL, id, id))method_getImplementation(cm);
                    class_replaceMethod(object_getClass(g_stui_phone), vpSel, (IMP)yg_stuiVpSubclass, method_getTypeEncoding(cm));
                }
                if (wantSplit && dsBase) {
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
                g_ui_fallback = objc_getClass("_UIStatusBarVisualProvider_Fallback");
                g_ui_dynamic_split = objc_getClass("_UIStatusBarVisualProvider_DynamicSplit");
                if (g_ui_phone && (wantSplit ? (g_ui_dynamic_split != Nil) : (g_ui_legacy_phone != Nil))) {
                    Method ucm = class_getClassMethod(g_ui_phone, vpSel);
                    if (ucm && method_getImplementation(ucm) != (IMP)yg_uiVpSubclass) {
                        g_orig_uiVpSubclass = (Class (*)(id, SEL, id, id))method_getImplementation(ucm);
                        class_replaceMethod(object_getClass(g_ui_phone), vpSel, (IMP)yg_uiVpSubclass, method_getTypeEncoding(ucm));
                    }
                }
                if (!ios26 && wantSplit && (g_di_subtype == 2556 || g_di_subtype == 2796 || g_di_subtype == 2622 || g_di_subtype == 2868) &&
                    (strncmp(hw, "D11", 3) == 0 || strncmp(hw, "D10", 3) == 0)) {
                    dlopen("/System/Library/PrivateFrameworks/ControlCenterUI.framework/ControlCenterUI", RTLD_LAZY);
                    Class cc = objc_getClass("CCUIStatusBar");
                    if (cc && class_getInstanceMethod(cc, @selector(expandedStatusBar)) &&
                        class_getInstanceMethod(cc, @selector(alignCompactAndExpandedStatusBars)) &&
                        install_local_method(cc, "layoutSubviews", "v", 2,
                                             (IMP)yg_ccuiLayoutSubviews, (IMP *)&g_orig_ccuiLayoutSubviews)) {
                        write_log("hooked CCUIStatusBar expanded slide-up layout");
                    }
                }
                write_log(wantSplit ? "hooked STUIStatusBar -> DynamicSplit (iOS 18)" : "hooked STUIStatusBar Fallback -> LegacyPhone (iOS 18)");
            }
        }

        if (!ios18 && xGestures && ![sbStyle isEqualToString:@"dynamic_split"]) {
            dlopen("/System/Library/PrivateFrameworks/UIKitCore.framework/UIKitCore", RTLD_LAZY);
            g_ui_legacy_phone = objc_getClass("_UIStatusBarVisualProvider_LegacyPhone");
            g_ui_phone = objc_getClass("_UIStatusBarVisualProvider_Phone");
            g_ui_fallback = objc_getClass("_UIStatusBarVisualProvider_Fallback");
            g_force_stui_split = NO;
            if (g_ui_phone && g_ui_legacy_phone) {
                SEL vpSel = sel_registerName("visualProviderSubclassForScreen:visualProviderInfo:");
                Method ucm = class_getClassMethod(g_ui_phone, vpSel);
                if (ucm && method_getImplementation(ucm) != (IMP)yg_uiVpSubclass) {
                    g_orig_uiVpSubclass = (Class (*)(id, SEL, id, id))method_getImplementation(ucm);
                    class_replaceMethod(object_getClass(g_ui_phone), vpSel, (IMP)yg_uiVpSubclass, method_getTypeEncoding(ucm));
                    write_log("hooked UIStatusBar Fallback -> LegacyPhone (iOS 16)");
                }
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
                if (n71) {
                    install_local_method(targetCls, "condensedPointSizeForCellularType:defaultPointSize:baselineOffset:",
                                         "d", 5, (IMP)yg_cellSize, (IMP *)&g_orig_cellSize);
                    install_local_method(targetCls, "normalIconSize",
                                         "q", 2, (IMP)yg_dsNormalIconSize, (IMP *)&g_orig_dsNormalIconSize);
                    install_local_method(targetCls, "expandedIconSize",
                                         "q", 2, (IMP)yg_dsExpandedIconSize, (IMP *)&g_orig_dsExpandedIconSize);
                    install_local_method(targetCls, "normalIconScale",
                                         "d", 2, (IMP)yg_dsNormalIconScale, (IMP *)&g_orig_dsNormalIconScale);
                    install_local_method(targetCls, "minimumItemScaleFactor",
                                         "d", 2, (IMP)yg_dsMinScaleFactor, (IMP *)&g_orig_dsMinScaleFactor);
                    install_local_method(targetCls, "styleAttributesForStyle:",
                                         "@", 3, (IMP)yg_dsStyleAttrs, (IMP *)&g_orig_dsStyleAttrs);
                    install_local_method(targetCls, "trailingScaleForWidth:includingPrivacyIndicator:",
                                         "d", 4, (IMP)yg_dsFixedScale1, (IMP *)&g_orig_dsTrailingScaleFixed);
                    install_local_method(targetCls, "leadingScaleForWidth:",
                                         "d", 3, (IMP)yg_dsFixedLeading1, (IMP *)&g_orig_dsLeadingScaleFixed);
                    install_local_method(targetCls, "updateDisplayItem:toScale:",
                                         "v", 4, (IMP)yg_dsUpdateItemScale, (IMP *)&g_orig_dsUpdateItemScale);
                    install_local_method(targetCls, "updateDisplayItem:toDynamicallyHidden:scale:",
                                         "v", 5, (IMP)yg_dsUpdateItemHiddenScale, (IMP *)&g_orig_dsUpdateItemHiddenScale);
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
            dlopen("/System/Library/PrivateFrameworks/SpringBoardFoundation.framework/SpringBoardFoundation", RTLD_LAZY);
            Class dateCls = objc_getClass("SBFLockScreenDateView");
            if (dateCls) {
                install_local_method(dateCls, "setTransform:", "v", 3,
                                     (IMP)yg_dateSetTransform, (IMP *)&g_orig_dateSetTransform);
            }
            write_log("hooked AOD LCD flipbook disable");
        }
    }
}

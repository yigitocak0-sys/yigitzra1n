/* SpringBoard supplies one preference snapshot after checking the board and OS. */
#include "../../../../src/ygr_cc_geometry.h"
#include <CoreGraphics/CoreGraphics.h>
#include <dlfcn.h>
#include <objc/message.h>
#include <objc/runtime.h>
#include <string.h>

typedef struct { CGFloat top, left, bottom, right; } YGRInsets;
typedef CGFloat (*Metric)(id, SEL);
typedef YGRInsets (*InsetsMethod)(id, SEL, CGSize, CGRect, YGRInsets, long);

static YGRCCGeometry geometry;
static Metric originalEdge, originalSpacing, originalHeader;
static InsetsMethod originalInsets;
static CGRect (*referenceBounds)(void);

static bool portrait(void) {
    Class cls = objc_getClass("UIScreen");
    SEL main = sel_registerName("mainScreen"), bounds = sel_registerName("bounds");
    if (!cls || !class_getClassMethod(cls, main)) return false;
    id screen = ((id (*)(id, SEL))objc_msgSend)((id)cls, main);
    if (!screen || !class_getInstanceMethod(object_getClass(screen), bounds)) return false;
    CGRect rect = ((CGRect (*)(id, SEL))objc_msgSend)(screen, bounds);
    return ygr_cc_portrait(geometry, rect.size.width, rect.size.height);
}

static CGFloat edge(id self, SEL cmd) {
    return portrait() ? geometry.edge : originalEdge(self, cmd);
}

static CGFloat spacing(id self, SEL cmd) {
    return portrait() ? geometry.spacing : originalSpacing(self, cmd);
}

static CGFloat header(id self, SEL cmd) {
    return portrait() ? geometry.gridTop : originalHeader(self, cmd);
}

static YGRInsets insets(id self, SEL cmd, CGSize size, CGRect bounds, YGRInsets content, long orientation) {
    if (orientation == 1 && portrait()) {
        bool full = ygr_cc_portrait(geometry, bounds.size.width, bounds.size.height);
        /* The gesture layout can pass the donor reference rectangle. Keep caches read-only. */
        if (!full && referenceBounds && bounds.size.width < bounds.size.height) {
            CGRect ref = referenceBounds();
            full = CGRectEqualToRect(bounds, ref);
        }
        if (full) {
            /* Absolute coordinates already reserve the header and gesture safe area. */
            YGRInsets result = {geometry.gridTop, geometry.side, geometry.bottom, geometry.side};
            if (size.height > 0 && size.height <= geometry.statusHeight + 4)
                result.top = geometry.statusTop;
            return result;
        }
    }
    return originalInsets(self, cmd, size, bounds, content, orientation);
}

static bool signature(Method method, const char *ret, unsigned argc) {
    if (!method || method_getNumberOfArguments(method) != argc) return false;
    char type[128] = {0};
    method_getReturnType(method, type, sizeof(type));
    return strcmp(type, ret) == 0;
}

static int replaceMetric(Class cls, const char *name, Metric replacement, Metric *original) {
    SEL sel = sel_registerName(name);
    Method m = cls ? class_getInstanceMethod(cls, sel) : NULL;
    if (*original || !signature(m, "d", 2)) return 0;
    *original = (Metric)method_getImplementation(m);
    class_replaceMethod(cls, sel, (IMP)replacement, method_getTypeEncoding(m));
    return 1;
}

int ygr_cc_install_26(YGRCCGeometry snapshot) {
    if (originalInsets || originalEdge || originalSpacing || originalHeader) return 0;
    geometry = snapshot;
    void *kit = dlopen("/System/Library/PrivateFrameworks/ControlCenterUIKit.framework/ControlCenterUIKit", RTLD_LAZY);
    if (kit) referenceBounds = (CGRect (*)(void))dlsym(kit, "CCUIReferenceScreenBounds");
    dlopen("/System/Library/PrivateFrameworks/ControlCenterUI.framework/ControlCenterUI", RTLD_LAZY);
    Class layout = objc_getClass("CCUILayoutOptions");
    Class provider = objc_getClass("CCUIOverlayStatusBarPresentationProvider");
    int count = replaceMetric(layout, "itemEdgeSize", edge, &originalEdge);
    count += replaceMetric(layout, "itemSpacing", spacing, &originalSpacing);
    count += replaceMetric(provider, "_effectiveHeaderViewHeight", header, &originalHeader);
    SEL sel = sel_registerName("_edgeInsetsForContentSize:withinBounds:contentEdgeInsets:orientation:");
    Method m = provider ? class_getInstanceMethod(provider, sel) : NULL;
    if (signature(m, "{UIEdgeInsets=dddd}", 6)) {
        const char *expected[] = {"{CGSize=dd}", "{CGRect={CGPoint=dd}{CGSize=dd}}", "{UIEdgeInsets=dddd}", "q"};
        for (unsigned i = 0; i < 4; ++i) {
            char type[128] = {0};
            method_getArgumentType(m, i + 2, type, sizeof(type));
            if (strcmp(type, expected[i]) && !(i == 3 && !strcmp(type, "Q"))) return count;
        }
        originalInsets = (InsetsMethod)method_getImplementation(m);
        class_replaceMethod(provider, sel, (IMP)insets, method_getTypeEncoding(m));
        ++count;
    }
    return count;
}

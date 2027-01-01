#ifndef YGR_CC_GEOMETRY_H
#define YGR_CC_GEOMETRY_H

#include <stdbool.h>
#include <math.h>

typedef struct {
    double width, height, scale;
    double pillTop, pillHeight, statusTop, statusHeight, gridTop;
    double edge, spacing, side, bottom;
} YGRCCGeometry;

static inline YGRCCGeometry ygr_cc_geometry(bool plus, bool island, bool gestures) {
    YGRCCGeometry g = {0};
    g.width = plus ? 414 : 375;
    g.height = plus ? 736 : 667;
    g.scale = plus ? 3 : 2;
    g.pillTop = island ? 11 : 0;
    g.pillHeight = island ? 36 : 0;
    g.statusTop = island ? g.pillTop + g.pillHeight + 2 / g.scale : 8;
    g.statusHeight = 20;
    g.gridTop = g.statusTop + g.statusHeight + 12;
    g.edge = plus ? 74 : 68;
    g.spacing = plus ? 14 : 13;
    g.side = (g.width - (4 * g.edge + 3 * g.spacing)) / 2;
    g.bottom = gestures ? 34 : 16;
    return g;
}

static inline bool ygr_cc_portrait(YGRCCGeometry g, double width, double height) {
    return fabs(width - g.width) < 0.5 && fabs(height - g.height) < 0.5;
}

typedef int (*YGRCCInstall)(YGRCCGeometry);
#endif

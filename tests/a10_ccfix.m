#import <Foundation/Foundation.h>
#import <CoreGraphics/CoreGraphics.h>
#include "../src/ygr_cc_geometry.h"
#include <assert.h>

extern int ygr_cc_install_26(YGRCCGeometry);
typedef struct UIEdgeInsets { CGFloat top, left, bottom, right; } Insets;

static CGRect screen;
@interface UIScreen : NSObject
@end
@implementation UIScreen
+ (instancetype)mainScreen {
    static UIScreen *instance;
    if (!instance) instance = [UIScreen new];
    return instance;
}
- (CGRect)bounds { return screen; }
@end

@interface CCUILayoutOptions : NSObject
@end
@implementation CCUILayoutOptions
- (CGFloat)itemEdgeSize { return 99; }
- (CGFloat)itemSpacing { return 42; }
@end

@interface CCUIOverlayStatusBarPresentationProvider : NSObject
@end
@implementation CCUIOverlayStatusBarPresentationProvider
- (CGFloat)_effectiveHeaderViewHeight { return 104; }
- (Insets)_edgeInsetsForContentSize:(CGSize)size withinBounds:(CGRect)bounds
                 contentEdgeInsets:(Insets)insets orientation:(NSInteger)orientation {
    (void)size; (void)bounds; (void)orientation;
    return insets;
}
@end

int main(int argc, char **argv) {
    @autoreleasepool {
        assert(argc == 2);
        int mode = atoi(argv[1]);
        YGRCCGeometry g = ygr_cc_geometry(mode & 4, mode & 1, mode & 2);
        screen = CGRectMake(0, 0, g.width, g.height);
        assert(ygr_cc_install_26(g) == 4);
        assert(ygr_cc_install_26(g) == 0);
        CCUILayoutOptions *layout = [CCUILayoutOptions new];
        CCUIOverlayStatusBarPresentationProvider *provider = [CCUIOverlayStatusBarPresentationProvider new];
        assert(layout.itemEdgeSize == g.edge && layout.itemSpacing == g.spacing);
        assert(provider._effectiveHeaderViewHeight == g.gridTop);
        Insets input = {104, 12, 12, 30};
        Insets grid = [provider _edgeInsetsForContentSize:CGSizeMake(338, 500) withinBounds:screen
                                        contentEdgeInsets:input orientation:1];
        assert(grid.left == g.side && grid.right == g.side && grid.top == g.gridTop && grid.bottom == g.bottom);
        Insets bar = [provider _edgeInsetsForContentSize:CGSizeMake(338, 20) withinBounds:screen
                                       contentEdgeInsets:input orientation:1];
        assert(bar.top == g.statusTop);
        screen = CGRectMake(0, 0, g.height, g.width);
        assert(layout.itemEdgeSize == 99 && layout.itemSpacing == 42);
        assert(provider._effectiveHeaderViewHeight == 104);
        Insets landscape = [provider _edgeInsetsForContentSize:CGSizeMake(338, 500) withinBounds:screen
                                             contentEdgeInsets:input orientation:3];
        assert(landscape.top == 104 && landscape.left == 12 && landscape.right == 30);
        printf("CC mode %d passed, status %.3f grid %.3f gutter %.1f\n", mode, bar.top, grid.top, grid.left);
    }
}

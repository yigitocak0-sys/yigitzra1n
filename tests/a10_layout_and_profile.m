#import "../src/yigitzra1n_app/A10Performance.h"
#include "../src/ygr_cc_geometry.h"
#include <assert.h>

int main(int argc, char **argv) {
    @autoreleasepool {
        for (int flags = 0; flags < 8; ++flags) {
            bool island = flags & 1, gestures = flags & 2, plus = flags & 4;
            YGRCCGeometry g = ygr_cc_geometry(plus, island, gestures);
            assert(ygr_cc_portrait(g, g.width, g.height));
            assert(!ygr_cc_portrait(g, g.height, g.width));
            assert(g.side == (plus ? 38 : 32));
            assert(g.side * 2 + 4 * g.edge + 3 * g.spacing == g.width);
            assert(fabs(g.gridTop - g.statusTop - g.statusHeight - 12) < 1e-6);
            if (island) assert(fabs((g.statusTop - 47) * g.scale - 2) < 1e-6);
            else assert(g.gridTop == 40);
            assert(g.bottom == (gestures ? 34 : 16));
        }
        puts("8 layout cases passed");
        if (argc != 5) return 0;
        NSString *folder = @(argv[1]), *manifest = @(argv[2]);
        NSString *board = @(argv[3]), *profile = @(argv[4]);
        __block int writes = 0;
        BOOL simulate = [profile isEqual:@"fail"];
        NSString *err = yg_perf_transaction(folder, manifest, board, simulate ? @"stock" : profile, YES,
            ^BOOL(NSData *data, NSString *path) {
                if (simulate && ++writes == 4) return NO;
                NSString *tmp = [path stringByAppendingString:@".tmp"];
                return [data writeToFile:tmp atomically:NO] &&
                    rename(tmp.fileSystemRepresentation, path.fileSystemRepresentation) == 0;
            });
        if (err) fprintf(stderr, "%s\n", err.UTF8String);
        return simulate ? !(writes == 7 && err) : err != nil;
    }
}

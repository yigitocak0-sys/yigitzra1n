#import <Cocoa/Cocoa.h>
#import <WebKit/WebKit.h>
#include <signal.h>
#include <unistd.h>

static NSString *resolvePythonPath(void) {
    NSArray<NSString *> *cands = @[
        @"/opt/homebrew/bin/python3",
        @"/usr/local/bin/python3",
        @"/usr/bin/python3"
    ];
    NSFileManager *fm = [NSFileManager defaultManager];
    for (NSString *p in cands) {
        if ([fm isExecutableFileAtPath:p]) return p;
    }
    return @"/usr/bin/python3";
}

static BOOL copyTreeInProcess(NSFileManager *fm, NSString *src, NSString *dst) {
    NSDictionary *attrs = [fm attributesOfItemAtPath:src error:nil];
    if (!attrs) return NO;
    NSString *ftype = attrs[NSFileType];
    if ([ftype isEqualToString:NSFileTypeSymbolicLink]) {
        NSString *target = [fm destinationOfSymbolicLinkAtPath:src error:nil];
        if (!target) return NO;
        [fm removeItemAtPath:dst error:nil];
        return [fm createSymbolicLinkAtPath:dst withDestinationPath:target error:nil];
    }
    if ([ftype isEqualToString:NSFileTypeDirectory]) {
        BOOL dstIsDir = NO;
        if ([fm fileExistsAtPath:dst isDirectory:&dstIsDir]) {
            if (!dstIsDir) [fm removeItemAtPath:dst error:nil];
        }
        [fm createDirectoryAtPath:dst withIntermediateDirectories:YES attributes:nil error:nil];
        NSArray<NSString *> *entries = [fm contentsOfDirectoryAtPath:src error:nil];
        for (NSString *name in entries) {
            @autoreleasepool {
                copyTreeInProcess(fm,
                                  [src stringByAppendingPathComponent:name],
                                  [dst stringByAppendingPathComponent:name]);
            }
        }
        NSNumber *perms = attrs[NSFilePosixPermissions];
        if (perms) {
            [fm setAttributes:@{NSFilePosixPermissions: perms} ofItemAtPath:dst error:nil];
        }
        return YES;
    }
    NSDictionary *dstAttrs = [fm attributesOfItemAtPath:dst error:nil];
    if (dstAttrs && [dstAttrs[NSFileType] isEqualToString:NSFileTypeRegular]) {
        NSNumber *sSize = attrs[NSFileSize];
        NSNumber *dSize = dstAttrs[NSFileSize];
        NSDate *sDate = attrs[NSFileModificationDate];
        NSDate *dDate = dstAttrs[NSFileModificationDate];
        if (sSize && dSize && [sSize isEqualToNumber:dSize] &&
            sDate && dDate && fabs([sDate timeIntervalSinceDate:dDate]) < 1.0) {
            return YES;
        }
    }
    [fm removeItemAtPath:dst error:nil];
    BOOL ok = [fm copyItemAtPath:src toPath:dst error:nil];
    if (ok) {
        NSNumber *perms = attrs[NSFilePosixPermissions];
        if (perms) {
            [fm setAttributes:@{NSFilePosixPermissions: perms} ofItemAtPath:dst error:nil];
        }
    }
    return ok;
}

static void syncItemPreservingData(NSString *srcDir, NSString *dstDir, NSString *rel) {
    NSFileManager *fm = [NSFileManager defaultManager];
    NSString *src = [srcDir stringByAppendingPathComponent:rel];
    NSString *dst = [dstDir stringByAppendingPathComponent:rel];
    if (![fm fileExistsAtPath:src]) return;
    if ([[src stringByResolvingSymlinksInPath] isEqualToString:[dst stringByResolvingSymlinksInPath]]) return;
    copyTreeInProcess(fm, src, dst);
}

static NSComparisonResult compareVersionStr(NSString *a, NSString *b) {
    NSCharacterSet *trim = [NSCharacterSet whitespaceAndNewlineCharacterSet];
    NSString *ca = [a stringByTrimmingCharactersInSet:trim];
    NSString *cb = [b stringByTrimmingCharactersInSet:trim];
    if ([ca hasPrefix:@"v"] || [ca hasPrefix:@"V"]) ca = [ca substringFromIndex:1];
    if ([cb hasPrefix:@"v"] || [cb hasPrefix:@"V"]) cb = [cb substringFromIndex:1];
    NSArray<NSString *> *pa = [ca componentsSeparatedByString:@"."];
    NSArray<NSString *> *pb = [cb componentsSeparatedByString:@"."];
    NSUInteger n = MAX(pa.count, pb.count);
    for (NSUInteger i = 0; i < n; i++) {
        NSInteger va = (i < pa.count) ? pa[i].integerValue : 0;
        NSInteger vb = (i < pb.count) ? pb[i].integerValue : 0;
        if (va < vb) return NSOrderedAscending;
        if (va > vb) return NSOrderedDescending;
    }
    return NSOrderedSame;
}

static NSString *prepareWorkspaceAndInstall(void) {
    NSFileManager *fm = [NSFileManager defaultManager];
    NSString *home = NSHomeDirectory();
    NSString *appSup = [home stringByAppendingPathComponent:@"Library/Application Support/yigitzra1n"];
    NSString *bundlePath = [[NSBundle mainBundle] bundlePath];
    NSString *resolvedBundle = [bundlePath stringByResolvingSymlinksInPath];
    NSString *bundleParent = [resolvedBundle stringByDeletingLastPathComponent];
    NSString *payloadDir = [resolvedBundle stringByAppendingPathComponent:@"Contents/Resources/payload"];
    NSString *installedScript = [appSup stringByAppendingPathComponent:@"yigitzra1n.sh"];
    NSString *installedApp = [appSup stringByAppendingPathComponent:@"yigitzra1n.app"];

    NSString *envRoot = [[[NSProcessInfo processInfo] environment] objectForKey:@"YIGITZRA1N_GUI_ROOT"];
    if (envRoot.length > 0 && [fm fileExistsAtPath:[envRoot stringByAppendingPathComponent:@"yigitzra1n.sh"]]) {
        return envRoot;
    }

    NSString *resolvedSup = [appSup stringByResolvingSymlinksInPath];
    NSString *resolvedParent = [bundleParent stringByResolvingSymlinksInPath];
    BOOL runningFromInstalled = [resolvedParent isEqualToString:resolvedSup];

    NSString *instVer = [NSString stringWithContentsOfFile:[appSup stringByAppendingPathComponent:@"VERSION"] encoding:NSUTF8StringEncoding error:nil];
    NSString *payVer = [NSString stringWithContentsOfFile:[payloadDir stringByAppendingPathComponent:@"VERSION"] encoding:NSUTF8StringEncoding error:nil];
    NSComparisonResult verCmp = (instVer.length > 0 && payVer.length > 0)
        ? compareVersionStr(instVer, payVer)
        : NSOrderedAscending;
    BOOL payloadNewerSameVer = NO;
    if (verCmp == NSOrderedSame) {
        NSDate *payDate = [[fm attributesOfItemAtPath:[resolvedBundle stringByAppendingPathComponent:@"Contents/Info.plist"] error:nil] fileModificationDate];
        NSDate *instDate = [[fm attributesOfItemAtPath:[installedApp stringByAppendingPathComponent:@"Contents/Info.plist"] error:nil] fileModificationDate];
        if (payDate && (!instDate || [payDate compare:instDate] == NSOrderedDescending)) {
            payloadNewerSameVer = YES;
        }
    }
    BOOL skipSync = ([fm fileExistsAtPath:installedScript] &&
                     (verCmp == NSOrderedDescending || (verCmp == NSOrderedSame && !payloadNewerSameVer)));

    if (!runningFromInstalled && !skipSync && [fm fileExistsAtPath:[payloadDir stringByAppendingPathComponent:@"yigitzra1n.sh"]]) {
        [fm createDirectoryAtPath:appSup withIntermediateDirectories:YES attributes:nil error:nil];
        NSArray<NSString *> *items = @[
            @"yigitzra1n.sh", @"VERSION", @"LICENSE", @"README.md",
            @"config", @"entitlements", @"scripts", @"src", @"targets", @"tools", @"gui"
        ];
        for (NSString *it in items) {
            syncItemPreservingData(payloadDir, appSup, it);
        }
        [fm createDirectoryAtPath:[appSup stringByAppendingPathComponent:@"ipsw"]
      withIntermediateDirectories:YES attributes:nil error:nil];

        if (![[resolvedBundle stringByResolvingSymlinksInPath] isEqualToString:[installedApp stringByResolvingSymlinksInPath]]) {
            NSString *tmpApp = [installedApp stringByAppendingString:@".staging"];
            [fm removeItemAtPath:tmpApp error:nil];
            if (copyTreeInProcess(fm, resolvedBundle, tmpApp)) {
                [fm removeItemAtPath:installedApp error:nil];
                if (![fm moveItemAtPath:tmpApp toPath:installedApp error:nil]) {
                    [fm removeItemAtPath:tmpApp error:nil];
                }
            } else {
                [fm removeItemAtPath:tmpApp error:nil];
            }
        }
    }

    NSString *activeRoot = [fm fileExistsAtPath:installedScript] ? appSup : payloadDir;

    if ([fm fileExistsAtPath:installedApp]) {
        NSArray<NSString *> *appTargets = @[
            @"/Applications/yigitzra1n.app",
            [home stringByAppendingPathComponent:@"Applications/yigitzra1n.app"]
        ];
        for (NSString *linkPath in appTargets) {
            NSString *parentDir = [linkPath stringByDeletingLastPathComponent];
            if (![fm fileExistsAtPath:parentDir]) {
                [fm createDirectoryAtPath:parentDir withIntermediateDirectories:YES attributes:nil error:nil];
            }
            if (![fm isWritableFileAtPath:parentDir]) continue;
            NSDictionary *attrs = [fm attributesOfItemAtPath:linkPath error:nil];
            if (attrs != nil) {
                if ([attrs.fileType isEqualToString:NSFileTypeSymbolicLink]) {
                    NSString *curDest = [fm destinationOfSymbolicLinkAtPath:linkPath error:nil];
                    if ([curDest isEqualToString:installedApp]) break;
                    [fm removeItemAtPath:linkPath error:nil];
                } else {
                    break;
                }
            }
            if ([fm createSymbolicLinkAtPath:linkPath withDestinationPath:installedApp error:nil]) {
                break;
            }
        }
    }

    NSString *activeScript = [activeRoot stringByAppendingPathComponent:@"yigitzra1n.sh"];
    if ([fm fileExistsAtPath:activeScript]) {
        NSTask *initCli = [[NSTask alloc] init];
        initCli.executableURL = [NSURL fileURLWithPath:@"/bin/bash"];
        initCli.arguments = @[activeScript, @"version", @"--no-update"];
        NSMutableDictionary *env = [[[NSProcessInfo processInfo] environment] mutableCopy];
        env[@"YIGITZRA1N_QUIET_INSTALL"] = @"1";
        env[@"YIGITZRA1N_NO_UPDATE"] = @"1";
        initCli.environment = env;
        initCli.standardOutput = [NSFileHandle fileHandleWithNullDevice];
        initCli.standardError = [NSFileHandle fileHandleWithNullDevice];
        @try { [initCli launchAndReturnError:nil]; } @catch (NSException *ex) { (void)ex; }
    }

    return activeRoot;
}

@interface YigitzAppDelegate : NSObject <NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler>
@property (strong) NSWindow *window;
@property (strong) WKWebView *webView;
@property (strong) NSTask *bridgeTask;
@end

@implementation YigitzAppDelegate

- (void)showFatalError:(NSString *)title body:(NSString *)body {
    NSAlert *a = [[NSAlert alloc] init];
    a.alertStyle = NSAlertStyleCritical;
    a.messageText = title;
    a.informativeText = body;
    [a runModal];
    [NSApp terminate:nil];
}

- (void)applicationDidFinishLaunching:(NSNotification *)notification {
    (void)notification;
    NSString *rootDir = prepareWorkspaceAndInstall();
    NSString *bridgePy = [rootDir stringByAppendingPathComponent:@"scripts/gui_bridge.py"];
    if (![[NSFileManager defaultManager] fileExistsAtPath:bridgePy]) {
        [self showFatalError:@"yigitzra1n files not found"
                        body:[NSString stringWithFormat:@"Missing %@", bridgePy]];
        return;
    }

    NSPipe *outPipe = [NSPipe pipe];
    NSTask *task = [[NSTask alloc] init];
    task.executableURL = [NSURL fileURLWithPath:resolvePythonPath()];
    task.arguments = @[bridgePy, @"--root", rootDir];
    task.currentDirectoryURL = [NSURL fileURLWithPath:rootDir];
    NSMutableDictionary *env = [[[NSProcessInfo processInfo] environment] mutableCopy];
    env[@"PATH"] = [NSString stringWithFormat:@"/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:%@",
                    env[@"PATH"] ?: @""];
    task.environment = env;
    task.standardOutput = outPipe;
    task.standardError = [NSFileHandle fileHandleWithNullDevice];

    NSError *err = nil;
    if (![task launchAndReturnError:&err]) {
        [self showFatalError:@"Failed to start yigitzra1n bridge"
                        body:err.localizedDescription ?: @"Unknown error"];
        return;
    }
    self.bridgeTask = task;

    NSFileHandle *fh = outPipe.fileHandleForReading;
    NSMutableData *buf = [NSMutableData data];
    NSString *readyLine = nil;
    NSDate *deadline = [NSDate dateWithTimeIntervalSinceNow:8.0];
    while ([deadline timeIntervalSinceNow] > 0) {
        NSData *chunk = [fh availableData];
        if (chunk.length == 0) break;
        [buf appendData:chunk];
        NSString *s = [[NSString alloc] initWithData:buf encoding:NSUTF8StringEncoding];
        NSRange nl = [s rangeOfString:@"\n"];
        if (nl.location != NSNotFound) {
            readyLine = [[s substringToIndex:nl.location] stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]];
            break;
        }
    }

    if (![readyLine hasPrefix:@"READY "]) {
        [self showFatalError:@"yigitzra1n bridge failed to initialize"
                        body:readyLine ?: @"Timed out waiting for local bridge."];
        return;
    }
    NSArray<NSString *> *parts = [readyLine componentsSeparatedByString:@" "];
    if (parts.count < 3) {
        [self showFatalError:@"Invalid bridge handshake" body:readyLine];
        return;
    }
    NSString *port = parts[1];
    NSString *token = parts[2];
    NSString *urlStr = [NSString stringWithFormat:@"http://127.0.0.1:%@/?token=%@", port, token];

    NSRect frame = NSMakeRect(0, 0, 1080, 720);
    NSWindowStyleMask style = NSWindowStyleMaskTitled | NSWindowStyleMaskClosable |
                              NSWindowStyleMaskMiniaturizable | NSWindowStyleMaskResizable |
                              NSWindowStyleMaskFullSizeContentView;
    NSWindow *win = [[NSWindow alloc] initWithContentRect:frame
                                                styleMask:style
                                                  backing:NSBackingStoreBuffered
                                                    defer:NO];
    win.title = @"yigitzra1n";
    win.titleVisibility = NSWindowTitleHidden;
    win.titlebarAppearsTransparent = YES;
    win.movableByWindowBackground = YES;
    win.minSize = NSMakeSize(920, 640);
    win.maxSize = NSMakeSize(1240, 860);
    win.collectionBehavior = NSWindowCollectionBehaviorFullScreenNone;
    win.backgroundColor = [NSColor windowBackgroundColor];
    [win center];

    WKWebViewConfiguration *cfg = [[WKWebViewConfiguration alloc] init];
    WKUserScript *platScript = [[WKUserScript alloc]
        initWithSource:@"document.documentElement.dataset.platform='macos';"
        injectionTime:WKUserScriptInjectionTimeAtDocumentStart
        forMainFrameOnly:YES];
    [cfg.userContentController addUserScript:platScript];
    [cfg.userContentController addScriptMessageHandler:self name:@"ygrDrag"];
    WKWebView *wv = [[WKWebView alloc] initWithFrame:win.contentView.bounds configuration:cfg];
    wv.autoresizingMask = NSViewWidthSizable | NSViewHeightSizable;
    wv.navigationDelegate = self;
    wv.UIDelegate = self;
    [wv setValue:@NO forKey:@"drawsBackground"];
    [win.contentView addSubview:wv];

    [wv loadRequest:[NSURLRequest requestWithURL:[NSURL URLWithString:urlStr]]];
    win.delegate = self;
    self.window = win;
    self.webView = wv;
    [self alignTrafficLightsInWindow:win];
    [win makeKeyAndOrderFront:nil];
    dispatch_async(dispatch_get_main_queue(), ^{
        [self alignTrafficLightsInWindow:win];
    });
    [NSApp activateIgnoringOtherApps:YES];
}

- (void)alignTrafficLightsInWindow:(NSWindow *)win {
    if (!win) return;
    NSButton *closeBtn = [win standardWindowButton:NSWindowCloseButton];
    NSButton *minBtn = [win standardWindowButton:NSWindowMiniaturizeButton];
    NSButton *zoomBtn = [win standardWindowButton:NSWindowZoomButton];
    if (!closeBtn || !minBtn || !zoomBtn || !closeBtn.superview) return;

    NSView *titlebar = closeBtn.superview;
    NSView *container = titlebar.superview;
    if (container) {
        CGFloat wantH = 44.0;
        NSRect cf = container.frame;
        CGFloat winH = win.frame.size.height;
        cf.origin.y = winH - wantH;
        cf.size.height = wantH;
        container.frame = cf;

        NSRect tf = titlebar.frame;
        tf.origin.y = 0;
        tf.size.height = container.bounds.size.height;
        titlebar.frame = tf;
    }

    NSArray<NSButton *> *btns = @[closeBtn, minBtn, zoomBtn];
    CGFloat x = 16.0;
    CGFloat targetCenterFromTop = 21.0; // Matches CSS optical center of yigitzra1n wordmark (10 + 22/2).
    for (NSButton *b in btns) {
        NSRect f = b.frame;
        f.origin.x = x;
        f.origin.y = round(titlebar.bounds.size.height - targetCenterFromTop - f.size.height * 0.5);
        b.frame = f;
        x += 20.0;
    }
}

- (void)userContentController:(WKUserContentController *)userContentController
      didReceiveScriptMessage:(WKScriptMessage *)message {
    (void)userContentController;
    if ([message.name isEqualToString:@"ygrDrag"] && self.window) {
        NSEvent *ev = [NSApp currentEvent];
        if (ev) {
            [self.window performWindowDragWithEvent:ev];
        }
    }
}

- (void)windowDidResize:(NSNotification *)notification {
    [self alignTrafficLightsInWindow:(NSWindow *)notification.object];
}

- (void)windowDidEndLiveResize:(NSNotification *)notification {
    [self alignTrafficLightsInWindow:(NSWindow *)notification.object];
}

- (void)windowDidBecomeKey:(NSNotification *)notification {
    [self alignTrafficLightsInWindow:(NSWindow *)notification.object];
}

- (void)windowDidResignKey:(NSNotification *)notification {
    [self alignTrafficLightsInWindow:(NSWindow *)notification.object];
}

- (BOOL)applicationShouldTerminateAfterLastWindowClosed:(NSApplication *)sender {
    (void)sender;
    return YES;
}

- (void)applicationWillTerminate:(NSNotification *)notification {
    (void)notification;
    if (self.bridgeTask && self.bridgeTask.isRunning) {
        pid_t bpid = self.bridgeTask.processIdentifier;
        [self.bridgeTask terminate];
        for (int i = 0; i < 25 && self.bridgeTask.isRunning; i++) {
            usleep(100000);
        }
        if (self.bridgeTask.isRunning && bpid > 0) {
            kill(-bpid, SIGKILL);
            kill(bpid, SIGKILL);
        }
    }
}

- (void)webView:(WKWebView *)webView decidePolicyForNavigationAction:(WKNavigationAction *)navigationAction
decisionHandler:(void (^)(WKNavigationActionPolicy))decisionHandler {
    (void)webView;
    NSURL *u = navigationAction.request.URL;
    if (u && ![u.host isEqualToString:@"127.0.0.1"] && ([u.scheme isEqualToString:@"http"] || [u.scheme isEqualToString:@"https"])) {
        [[NSWorkspace sharedWorkspace] openURL:u];
        decisionHandler(WKNavigationActionPolicyCancel);
        return;
    }
    decisionHandler(WKNavigationActionPolicyAllow);
}

- (WKWebView *)webView:(WKWebView *)webView createWebViewWithConfiguration:(WKWebViewConfiguration *)configuration
   forNavigationAction:(WKNavigationAction *)navigationAction windowFeatures:(WKWindowFeatures *)windowFeatures {
    (void)webView; (void)configuration; (void)windowFeatures;
    if (navigationAction.request.URL) {
        [[NSWorkspace sharedWorkspace] openURL:navigationAction.request.URL];
    }
    return nil;
}

- (void)webView:(WKWebView *)webView runJavaScriptAlertPanelWithMessage:(NSString *)message
initiatedByFrame:(WKFrameInfo *)frame completionHandler:(void (^)(void))completionHandler {
    (void)webView; (void)frame;
    NSAlert *a = [[NSAlert alloc] init];
    a.messageText = @"yigitzra1n";
    a.informativeText = message ?: @"";
    [a runModal];
    completionHandler();
}

- (void)webView:(WKWebView *)webView runJavaScriptConfirmPanelWithMessage:(NSString *)message
initiatedByFrame:(WKFrameInfo *)frame completionHandler:(void (^)(BOOL))completionHandler {
    (void)webView; (void)frame;
    NSAlert *a = [[NSAlert alloc] init];
    a.messageText = @"yigitzra1n";
    a.informativeText = message ?: @"";
    [a addButtonWithTitle:@"Continue"];
    [a addButtonWithTitle:@"Cancel"];
    completionHandler([a runModal] == NSAlertFirstButtonReturn);
}

- (void)openGitHubHelp:(id)sender {
    (void)sender;
    NSURL *u = [NSURL URLWithString:@"https://github.com/yigitocak0-sys/yigitzra1n"];
    if (u) [[NSWorkspace sharedWorkspace] openURL:u];
}

@end

static void setupMainMenu(YigitzAppDelegate *del) {
    NSMenu *bar = [[NSMenu alloc] init];

    NSMenuItem *appItem = [[NSMenuItem alloc] init];
    [bar addItem:appItem];
    NSMenu *appMenu = [[NSMenu alloc] initWithTitle:@"yigitzra1n"];
    [appMenu addItemWithTitle:@"About yigitzra1n" action:@selector(orderFrontStandardAboutPanel:) keyEquivalent:@""];
    [appMenu addItem:[NSMenuItem separatorItem]];
    [appMenu addItemWithTitle:@"Hide yigitzra1n" action:@selector(hide:) keyEquivalent:@"h"];
    NSMenuItem *appHideOthers = [appMenu addItemWithTitle:@"Hide Others" action:@selector(hideOtherApplications:) keyEquivalent:@"h"];
    appHideOthers.keyEquivalentModifierMask = NSEventModifierFlagCommand | NSEventModifierFlagOption;
    [appMenu addItemWithTitle:@"Show All" action:@selector(unhideAllApplications:) keyEquivalent:@""];
    [appMenu addItem:[NSMenuItem separatorItem]];
    [appMenu addItemWithTitle:@"Quit yigitzra1n" action:@selector(terminate:) keyEquivalent:@"q"];
    appItem.submenu = appMenu;

    NSMenuItem *editItem = [[NSMenuItem alloc] init];
    [bar addItem:editItem];
    NSMenu *editMenu = [[NSMenu alloc] initWithTitle:@"Edit"];
    [editMenu addItemWithTitle:@"Undo" action:@selector(undo:) keyEquivalent:@"z"];
    NSMenuItem *redoItem = [editMenu addItemWithTitle:@"Redo" action:@selector(redo:) keyEquivalent:@"Z"];
    redoItem.keyEquivalentModifierMask = NSEventModifierFlagCommand | NSEventModifierFlagShift;
    [editMenu addItem:[NSMenuItem separatorItem]];
    [editMenu addItemWithTitle:@"Cut" action:@selector(cut:) keyEquivalent:@"x"];
    [editMenu addItemWithTitle:@"Copy" action:@selector(copy:) keyEquivalent:@"c"];
    [editMenu addItemWithTitle:@"Paste" action:@selector(paste:) keyEquivalent:@"v"];
    [editMenu addItemWithTitle:@"Select All" action:@selector(selectAll:) keyEquivalent:@"a"];
    editItem.submenu = editMenu;

    NSArray<NSString *> *birdNames = @[@"Ruya", @"Daisy", @"Anka", @"Masal", @"Sky"];
    for (NSString *bname in birdNames) {
        NSMenuItem *bItem = [[NSMenuItem alloc] initWithTitle:bname action:NULL keyEquivalent:@""];
        NSMenu *bMenu = [[NSMenu alloc] initWithTitle:bname];
        bMenu.autoenablesItems = NO;
        bItem.submenu = bMenu;
        [bar addItem:bItem];
    }

    NSMenuItem *winItem = [[NSMenuItem alloc] init];
    [bar addItem:winItem];
    NSMenu *winMenu = [[NSMenu alloc] initWithTitle:@"Pencere"];
    [winMenu addItemWithTitle:@"Kapat" action:@selector(performClose:) keyEquivalent:@"w"];
    [winMenu addItemWithTitle:@"Simge Durumuna Küçült" action:@selector(performMiniaturize:) keyEquivalent:@"m"];
    [winMenu addItemWithTitle:@"Büyüt" action:@selector(performZoom:) keyEquivalent:@""];
    [winMenu addItem:[NSMenuItem separatorItem]];
    [winMenu addItemWithTitle:@"yigitzra1n'i Gizle" action:@selector(hide:) keyEquivalent:@""];
    NSMenuItem *winHideOthers = [winMenu addItemWithTitle:@"Diğerlerini Gizle" action:@selector(hideOtherApplications:) keyEquivalent:@""];
    winHideOthers.target = NSApp;
    NSMenuItem *winShowAll = [winMenu addItemWithTitle:@"Tümünü Göster" action:@selector(unhideAllApplications:) keyEquivalent:@""];
    winShowAll.target = NSApp;
    [winMenu addItem:[NSMenuItem separatorItem]];
    [winMenu addItemWithTitle:@"Tümünü Öne Getir" action:@selector(arrangeInFront:) keyEquivalent:@""];
    winItem.submenu = winMenu;
    [NSApp setWindowsMenu:winMenu];

    NSMenuItem *helpItem = [[NSMenuItem alloc] init];
    [bar addItem:helpItem];
    NSMenu *helpMenu = [[NSMenu alloc] initWithTitle:@"Yardım"];
    NSMenuItem *ghItem = [helpMenu addItemWithTitle:@"yigitzra1n GitHub" action:@selector(openGitHubHelp:) keyEquivalent:@""];
    ghItem.target = del;
    helpItem.submenu = helpMenu;
    [NSApp setHelpMenu:helpMenu];

    [NSApp setMainMenu:bar];
}

int main(int argc, const char *argv[]) {
    (void)argc; (void)argv;
    @autoreleasepool {
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyRegular];
        YigitzAppDelegate *del = [[YigitzAppDelegate alloc] init];
        setupMainMenu(del);
        [NSApp setDelegate:del];
        [NSApp run];
    }
    return 0;
}

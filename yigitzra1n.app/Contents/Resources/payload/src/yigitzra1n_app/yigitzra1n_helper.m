#import <Foundation/Foundation.h>
#import <CommonCrypto/CommonCrypto.h>
#import <CommonCrypto/CommonKeyDerivation.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <fts.h>
#include <limits.h>
#include <mach/mach.h>
#include <mach/task_policy.h>
#include <mach-o/fat.h>
#include <mach-o/loader.h>
#include <objc/message.h>
#include <objc/runtime.h>
#include <pthread/qos.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/sysctl.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <unistd.h>
#include <zlib.h>
#if __has_include(<sys/reboot.h>)
#include <sys/reboot.h>
#else
extern int reboot(int howto);
#endif
#include "../ygr_sudo_crypt.h"
#include "../ygr_preferences.h"
#include "A10Performance.h"
#include <notify.h>

extern int proc_pidpath(int pid, void *buffer, uint32_t buffersize);
extern char **environ;

#define GMR_SOCK_PATH "/var/run/yigitzra1n_gmr.sock"
#define GMR_MAX_ARGS  256
#define GMR_MAX_ENV   256
#define GMR_MAX_FDS   64
#define GMR_SCAN_FDS  512
#define HELPER_PATH   "/Applications/yigitzra1n.app/yigitzra1n-helper"
#define APP_EXEC_PATH "/Applications/yigitzra1n.app/yigitzra1n"

#define MG_PLIST_PATH "/var/containers/Shared/SystemGroup/systemgroup.com.apple.mobilegestaltcache/Library/Caches/com.apple.MobileGestalt.plist"
#define MG_BACKUP_PATH "/var/containers/Shared/SystemGroup/systemgroup.com.apple.mobilegestaltcache/Library/Caches/com.apple.MobileGestalt.plist.yigitzra1n.orig"
#define MANAGED_DIR "/var/Managed Preferences/mobile"
#define SB_PLIST_PATH "/var/Managed Preferences/mobile/com.apple.springboard.plist"
#define GP_PLIST_PATH "/var/Managed Preferences/mobile/.GlobalPreferences.plist"
#define BB_PLIST_PATH "/var/Managed Preferences/mobile/com.apple.backboardd.plist"
#define RES_PLIST_PATH "/var/Managed Preferences/mobile/com.apple.iokit.IOMobileGraphicsFamily.plist"
#define OTA_PLIST_PATH "/var/Managed Preferences/mobile/com.apple.MobileAsset.plist"
#define FOOTNOTE_PATH "/var/containers/Shared/SystemGroup/systemgroup.com.apple.configurationprofiles/Library/ConfigurationProfiles/SharedDeviceConfiguration.plist"
#define JB_REMOVED_MARKER "/var/mobile/Library/Preferences/com.yigitzra1n.jb_removed"
#define JB_ROOT_STASH_DIR "/usr/local/share/yigitzra1n/.stash"
#define JB_VAR_STASH_DIR  "/private/var/db/.ygr_jb_stash"
#define SB_OVERRIDES_LIVE "/private/var/mobile/Library/SpringBoard/statusBarOverrides"
#define SB_OVERRIDES_SHARE "/usr/local/share/yigitzra1n/statusBarOverrides"
#define SB_OVERRIDES_DISABLED "/usr/local/share/yigitzra1n/.statusbar_disabled"
#define YG_SIM_STATE_PATH "/var/mobile/Library/Preferences/com.yigitzra1n.sim_state"

static int query_ct_sim_present(void) {
    static void *ctHandle = NULL;
    static CFStringRef (*pSimStatus)(CFAllocatorRef) = NULL;
    static BOOL tried = NO;
    if (!tried) {
        tried = YES;
        ctHandle = dlopen("/System/Library/Frameworks/CoreTelephony.framework/CoreTelephony", RTLD_LAZY);
        if (ctHandle) {
            pSimStatus = (CFStringRef (*)(CFAllocatorRef))dlsym(ctHandle, "CTSIMSupportGetSIMStatus");
        }
    }
    if (!pSimStatus) return -1;
    CFStringRef stRef = pSimStatus(kCFAllocatorDefault);
    if (!stRef) return -1;
    NSString *st = CFBridgingRelease(stRef);
    if (st.length == 0) return -1;
    if ([st isEqualToString:@"kCTSIMSupportSIMStatusNotInserted"] ||
        [st rangeOfString:@"NotInserted" options:NSCaseInsensitiveSearch].location != NSNotFound) {
        return 0;
    }
    if ([st isEqualToString:@"kCTSIMSupportSIMStatusReady"] ||
        [st isEqualToString:@"kCTSIMSupportSIMStatusInserted"] ||
        [st isEqualToString:@"kCTSIMSupportSIMStatusPINLocked"] ||
        [st isEqualToString:@"kCTSIMSupportSIMStatusPUKLocked"] ||
        [st rangeOfString:@"Ready" options:NSCaseInsensitiveSearch].location != NSNotFound ||
        [st rangeOfString:@"Locked" options:NSCaseInsensitiveSearch].location != NSNotFound ||
        [st rangeOfString:@"Inserted" options:NSCaseInsensitiveSearch].location != NSNotFound) {
        return 1;
    }
    return -1;
}

static BOOL read_has_sim(void) {
    NSString *txt = [NSString stringWithContentsOfFile:@YG_SIM_STATE_PATH encoding:NSUTF8StringEncoding error:nil];
    if (txt.length > 0) {
        NSString *trim = [txt stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]];
        if ([trim isEqualToString:@"1"]) return YES;
        if ([trim isEqualToString:@"0"]) return NO;
    }
    __block int ct = -1;
    dispatch_semaphore_t sem = dispatch_semaphore_create(0);
    dispatch_async(dispatch_get_global_queue(DISPATCH_QUEUE_PRIORITY_DEFAULT, 0), ^{
        ct = query_ct_sim_present();
        dispatch_semaphore_signal(sem);
    });
    if (dispatch_semaphore_wait(sem, dispatch_time(DISPATCH_TIME_NOW, (int64_t)(1.5 * NSEC_PER_SEC))) == 0 && ct >= 0) {
        BOOL present = (ct == 1);
        if (geteuid() == 0) {
            NSString *want = present ? @"1\n" : @"0\n";
            [want writeToFile:@YG_SIM_STATE_PATH atomically:YES encoding:NSUTF8StringEncoding error:nil];
            chown(YG_SIM_STATE_PATH, 501, 501);
            chmod(YG_SIM_STATE_PATH, 0644);
        }
        return present;
    }
    return NO;
}

static void sync_statusbar_carrier_state(BOOL hasSim, BOOL showRealCarrier) {
    NSFileManager *fm = [NSFileManager defaultManager];
    if (hasSim && showRealCarrier) {
        [fm removeItemAtPath:@SB_OVERRIDES_LIVE error:nil];
        [@"1\n" writeToFile:@SB_OVERRIDES_DISABLED atomically:YES encoding:NSUTF8StringEncoding error:nil];
        chmod(SB_OVERRIDES_DISABLED, 0644);
    } else {
        [fm removeItemAtPath:@SB_OVERRIDES_DISABLED error:nil];
        if ([fm fileExistsAtPath:@SB_OVERRIDES_SHARE]) {
            NSData *ov = [NSData dataWithContentsOfFile:@SB_OVERRIDES_SHARE];
            if (ov.length > 0) {
                [fm createDirectoryAtPath:@"/private/var/mobile/Library/SpringBoard" withIntermediateDirectories:YES attributes:nil error:nil];
                if ([ov writeToFile:@SB_OVERRIDES_LIVE atomically:YES]) {
                    chown(SB_OVERRIDES_LIVE, 501, 501);
                    chmod(SB_OVERRIDES_LIVE, 0644);
                }
            }
        }
    }
}
#define YG_SB_PREFS_PATH "/var/mobile/Library/Preferences/com.yigitzra1n.sb.plist"
#define BLS_MANAGED_PATH "/var/Managed Preferences/mobile/com.apple.BacklightServices.plist"
#define BLS_MOBILE_PATH "/var/mobile/Library/Preferences/com.apple.BacklightServices.plist"
#define YG_CLIENT_ID_PATH "/usr/local/share/yigitzra1n/client_id"
#define YG_CLIENT_ID_CACHE "/var/mobile/Library/Preferences/.yigitzra1n_client_id"
#define YG_FORUM_TOKENS_PATH "/usr/local/share/yigitzra1n/forum_tokens.json"
#define YG_SAVED_TWEAKS_PATH "/var/mobile/Library/Preferences/com.yigitzra1n.saved_tweaks.json"
#define TM_N71M_PATH "/System/Library/ThermalMonitor/N71mAP-Info.plist"
#define TM_N71_PATH  "/System/Library/ThermalMonitor/N71AP-Info.plist"
#define TM_N66M_PATH "/System/Library/ThermalMonitor/N66mAP-Info.plist"
#define TM_N66_PATH  "/System/Library/ThermalMonitor/N66AP-Info.plist"
#define TM_D111_PATH "/System/Library/ThermalMonitor/D111AP-Info.plist"
#define TM_D11_PATH  "/System/Library/ThermalMonitor/D11AP-Info.plist"
#define TM_D101_PATH "/System/Library/ThermalMonitor/D101AP-Info.plist"
#define TM_D10_PATH  "/System/Library/ThermalMonitor/D10AP-Info.plist"
#define TM_N71M_BAK  "/usr/local/share/backups/N71mAP-Info.plist.orig"
#define TM_N71_BAK   "/usr/local/share/backups/N71AP-Info.plist.orig"
#define TM_N66M_BAK  "/usr/local/share/backups/N66mAP-Info.plist.orig"
#define TM_N66_BAK   "/usr/local/share/backups/N66AP-Info.plist.orig"
#define TM_D111_BAK  "/usr/local/share/backups/D111AP-Info.plist.orig"
#define TM_D11_BAK   "/usr/local/share/backups/D11AP-Info.plist.orig"
#define TM_D101_BAK  "/usr/local/share/backups/D101AP-Info.plist.orig"
#define TM_D10_BAK   "/usr/local/share/backups/D10AP-Info.plist.orig"
#define WP_COLLECTIONS_DIR "/Library/Wallpaper/Collections"
#define WP_COLLECTIONS_PLIST "/Library/Wallpaper/Collections/Collections~iphone.plist"
#define WP_COLLECTIONS_BACKUP "/usr/local/share/backups/Collections~iphone.plist.orig"
#define STATUS_BAR_OVERRIDE_SIZE 3944

static int write_all(int fd, const void *buf, size_t len) {
    const uint8_t *p = (const uint8_t *)buf;
    size_t off = 0;
    while (off < len) {
        ssize_t w = write(fd, p + off, len - off);
        if (w < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        if (w == 0) return -1;
        off += (size_t)w;
    }
    return 0;
}

static int read_all(int fd, void *buf, size_t len) {
    uint8_t *p = (uint8_t *)buf;
    size_t off = 0;
    while (off < len) {
        ssize_t r = read(fd, p + off, len - off);
        if (r < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        if (r == 0) return -1;
        off += (size_t)r;
    }
    return 0;
}

static int send_str_vec(int sock, char *const vec[], uint32_t count) {
    if (write_all(sock, &count, sizeof(count)) != 0) return -1;
    for (uint32_t i = 0; i < count; i++) {
        const char *s = vec[i] ? vec[i] : "";
        uint32_t slen = (uint32_t)strlen(s);
        if (write_all(sock, &slen, sizeof(slen)) != 0) return -1;
        if (slen > 0 && write_all(sock, s, slen) != 0) return -1;
    }
    return 0;
}

static void ensure_interactive_priority(void) {
    (void)setpriority(PRIO_DARWIN_PROCESS, 0, 0);
    (void)setpriority(PRIO_DARWIN_THREAD, 0, 0);
    (void)setpriority(PRIO_PROCESS, 0, 0);
#if defined(IOPOL_TYPE_DISK) && defined(IOPOL_SCOPE_PROCESS) && defined(IOPOL_IMPORTANT)
    (void)setiopolicy_np(IOPOL_TYPE_DISK, IOPOL_SCOPE_PROCESS, IOPOL_IMPORTANT);
#endif
    task_category_policy_data_t cat;
    cat.role = TASK_FOREGROUND_APPLICATION;
    (void)task_policy_set(mach_task_self(), TASK_CATEGORY_POLICY, (task_policy_t)&cat, TASK_CATEGORY_POLICY_COUNT);
    struct task_qos_policy qos;
    qos.task_latency_qos_tier = LATENCY_QOS_TIER_0;
    qos.task_throughput_qos_tier = THROUGHPUT_QOS_TIER_0;
    (void)task_policy_set(mach_task_self(), TASK_BASE_QOS_POLICY, (task_policy_t)&qos, TASK_QOS_POLICY_COUNT);
    (void)task_policy_set(mach_task_self(), TASK_OVERRIDE_QOS_POLICY, (task_policy_t)&qos, TASK_QOS_POLICY_COUNT);
    integer_t sup[16];
    memset(sup, 0, sizeof(sup));
    (void)task_policy_set(mach_task_self(), TASK_SUPPRESSION_POLICY, (task_policy_t)sup, 16);
    (void)pthread_set_qos_class_self_np(QOS_CLASS_USER_INITIATED, 0);
}

static int escalate_via_gmr(int argc, char **argv) {
    char *app_real = realpath(APP_EXEC_PATH, NULL);
    char parent_path[PATH_MAX * 2];
    memset(parent_path, 0, sizeof(parent_path));
    int plen = proc_pidpath((int)getppid(), parent_path, (uint32_t)sizeof(parent_path));
    BOOL caller_ok = NO;
    if (plen > 0) {
        if (app_real && strcmp(parent_path, app_real) == 0) caller_ok = YES;
        else if (strcmp(parent_path, "/Applications/yigitzra1n.app/yigitzra1n") == 0) caller_ok = YES;
        else if (strcmp(parent_path, "/Applications/yigitzra1n.app.old/yigitzra1n") == 0) caller_ok = YES;
        else if (strcmp(parent_path, "/Applications/yigitzra1n.app.new/yigitzra1n") == 0) caller_ok = YES;
        else if (strcmp(parent_path, "/private/Applications/yigitzra1n.app/yigitzra1n") == 0) caller_ok = YES;
        else if (strcmp(parent_path, "/private/Applications/yigitzra1n.app.old/yigitzra1n") == 0) caller_ok = YES;
        else if (strcmp(parent_path, "/private/Applications/yigitzra1n.app.new/yigitzra1n") == 0) caller_ok = YES;
        else if (strcmp(parent_path, "/var/jb/Applications/yigitzra1n.app/yigitzra1n") == 0) caller_ok = YES;
        else if (strcmp(parent_path, "/private/var/jb/Applications/yigitzra1n.app/yigitzra1n") == 0) caller_ok = YES;
    }
    if (app_real) free(app_real);
    if (!caller_ok) {
        fprintf(stderr, "Error: permission denied (invalid caller)\n");
        return 77;
    }

    int sock = -1;
    int last_err = 0;
    struct sockaddr_un addr;
    memset(&addr, 0, sizeof(addr));
    addr.sun_family = AF_UNIX;
    snprintf(addr.sun_path, sizeof(addr.sun_path), "%s", GMR_SOCK_PATH);
    for (int attempt = 0; attempt < 8; attempt++) {
        sock = socket(AF_UNIX, SOCK_STREAM, 0);
        if (sock < 0) {
            last_err = errno;
            usleep(80000);
            continue;
        }
        if (connect(sock, (struct sockaddr *)&addr, sizeof(addr)) == 0) {
            break;
        }
        last_err = errno;
        close(sock);
        sock = -1;
        if (last_err == ENOENT || last_err == ECONNREFUSED || last_err == EACCES || last_err == EAGAIN) {
            usleep(100000);
            continue;
        }
        break;
    }
    if (sock < 0) {
        fprintf(stderr, "Error: cannot connect to yigitzra1n_gmr daemon (%s)\n", strerror(last_err ? last_err : errno));
        return 71;
    }

    int pass_fds[GMR_MAX_FDS];
    int32_t pass_nums[GMR_MAX_FDS];
    uint32_t fd_count = 0;
    for (int fd = 0; fd <= STDERR_FILENO; fd++) {
        if (fd == sock) continue;
        if (fcntl(fd, F_GETFD) == -1) continue;
        pass_fds[fd_count] = fd;
        pass_nums[fd_count] = (int32_t)fd;
        fd_count++;
    }

    struct iovec iov = { .iov_base = &fd_count, .iov_len = sizeof(fd_count) };
    union {
        struct cmsghdr hdr;
        char buf[CMSG_SPACE(sizeof(int) * GMR_MAX_FDS)];
    } cmsg_u;
    memset(&cmsg_u, 0, sizeof(cmsg_u));

    struct msghdr msg;
    memset(&msg, 0, sizeof(msg));
    msg.msg_iov = &iov;
    msg.msg_iovlen = 1;
    if (fd_count > 0) {
        msg.msg_control = cmsg_u.buf;
        msg.msg_controllen = (socklen_t)CMSG_SPACE(sizeof(int) * fd_count);
        struct cmsghdr *cm = CMSG_FIRSTHDR(&msg);
        cm->cmsg_level = SOL_SOCKET;
        cm->cmsg_type = SCM_RIGHTS;
        cm->cmsg_len = (socklen_t)CMSG_LEN(sizeof(int) * fd_count);
        memcpy(CMSG_DATA(cm), pass_fds, sizeof(int) * fd_count);
    }

    if (sendmsg(sock, &msg, 0) < 0) {
        close(sock);
        return 71;
    }
    if (fd_count > 0 && write_all(sock, pass_nums, sizeof(int32_t) * fd_count) != 0) {
        close(sock);
        return 71;
    }

    char **send_argv = calloc((size_t)argc + 1, sizeof(char *));
    if (!send_argv) {
        close(sock);
        return 71;
    }
    send_argv[0] = (char *)HELPER_PATH;
    for (int i = 1; i < argc; i++) send_argv[i] = argv[i];
    uint32_t send_argc = (uint32_t)argc;
    if (send_argc > GMR_MAX_ARGS) send_argc = GMR_MAX_ARGS;
    if (send_str_vec(sock, send_argv, send_argc) != 0) {
        free(send_argv);
        close(sock);
        return 71;
    }
    free(send_argv);

    uint32_t envc = 0;
    if (environ) {
        while (environ[envc] != NULL && envc < GMR_MAX_ENV) envc++;
    }
    if (send_str_vec(sock, environ, envc) != 0) {
        close(sock);
        return 71;
    }

    int32_t rc = 71;
    if (read_all(sock, &rc, sizeof(rc)) != 0) rc = 71;
    close(sock);
    return (int)rc;
}

static void print_json(NSDictionary *obj) {
    NSData *d = [NSJSONSerialization dataWithJSONObject:obj options:0 error:nil];
    if (d) {
        fwrite(d.bytes, 1, d.length, stdout);
        fputc('\n', stdout);
        fflush(stdout);
    }
}

static NSString *resolve_tool_path(NSString *name) {
    NSArray<NSString *> *dirs = @[
        @"/var/jb/usr/bin",
        @"/cores/binpack/usr/bin",
        @"/cores/binpack/bin",
        @"/usr/bin",
        @"/bin",
        @"/usr/sbin",
        @"/sbin"
    ];
    for (NSString *d in dirs) {
        NSString *p = [d stringByAppendingPathComponent:name];
        if (access(p.UTF8String, X_OK) == 0) return p;
    }
    return nil;
}

static BOOL is_di_subtype(NSInteger sub) {
    return (sub == 2556 || sub == 2796 || sub == 2622 || sub == 2868);
}

static int run_tool(NSString *path, NSArray<NSString *> *args) {
    if (access(path.UTF8String, X_OK) != 0) return -1;
    pid_t pid = fork();
    if (pid < 0) return -1;
    if (pid == 0) {
        int dn = open("/dev/null", O_RDWR);
        if (dn >= 0) {
            dup2(dn, STDOUT_FILENO);
            dup2(dn, STDERR_FILENO);
            if (dn > STDERR_FILENO) close(dn);
        }
        size_t n = args.count + 2;
        char **av = calloc(n, sizeof(char *));
        if (!av) _exit(127);
        av[0] = (char *)path.UTF8String;
        for (NSUInteger i = 0; i < args.count; i++) av[i + 1] = (char *)args[i].UTF8String;
        av[args.count + 1] = NULL;
        execv(path.UTF8String, av);
        _exit(127);
    }
    int st = 0;
    while (waitpid(pid, &st, 0) < 0 && errno == EINTR) {}
    return WIFEXITED(st) ? WEXITSTATUS(st) : -1;
}

static int run_tool_capture(NSString *path, NSArray<NSString *> *args, NSString **stderrOut) {
    if (stderrOut) *stderrOut = nil;
    if (access(path.UTF8String, X_OK) != 0) {
        if (stderrOut) *stderrOut = [NSString stringWithFormat:@"Executable not found or not executable: %@", path];
        return -1;
    }
    int errPipe[2] = {-1, -1};
    if (pipe(errPipe) != 0) {
        if (stderrOut) *stderrOut = @"pipe() failed";
        return -1;
    }
    pid_t pid = fork();
    if (pid < 0) {
        close(errPipe[0]);
        close(errPipe[1]);
        if (stderrOut) *stderrOut = @"fork() failed";
        return -1;
    }
    if (pid == 0) {
        close(errPipe[0]);
        int dn = open("/dev/null", O_RDWR);
        if (dn >= 0) {
            dup2(dn, STDOUT_FILENO);
            if (dn > STDERR_FILENO) close(dn);
        }
        dup2(errPipe[1], STDERR_FILENO);
        if (errPipe[1] > STDERR_FILENO) close(errPipe[1]);
        size_t n = args.count + 2;
        char **av = calloc(n, sizeof(char *));
        if (!av) _exit(127);
        av[0] = (char *)path.UTF8String;
        for (NSUInteger i = 0; i < args.count; i++) av[i + 1] = (char *)args[i].UTF8String;
        av[args.count + 1] = NULL;
        execv(path.UTF8String, av);
        _exit(127);
    }
    close(errPipe[1]);
    NSMutableData *buf = [NSMutableData data];
    char tmp[512];
    ssize_t r = 0;
    while ((r = read(errPipe[0], tmp, sizeof(tmp))) > 0) {
        if (buf.length < 2048) {
            NSUInteger take = (NSUInteger)r;
            if (buf.length + take > 2048) take = 2048 - buf.length;
            [buf appendBytes:tmp length:take];
        }
    }
    close(errPipe[0]);
    int st = 0;
    while (waitpid(pid, &st, 0) < 0 && errno == EINTR) {}
    NSString *errTxt = [[NSString alloc] initWithData:buf encoding:NSUTF8StringEncoding];
    errTxt = [errTxt stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]];
    if (WIFSIGNALED(st)) {
        int sig = WTERMSIG(st);
        if (stderrOut) {
            *stderrOut = errTxt.length
                ? [NSString stringWithFormat:@"terminated by signal %d: %@", sig, errTxt]
                : [NSString stringWithFormat:@"terminated by signal %d", sig];
        }
        return 128 + sig;
    }
    if (stderrOut && errTxt.length) *stderrOut = errTxt;
    return WIFEXITED(st) ? WEXITSTATUS(st) : -1;
}

static int run_killall_names(NSArray<NSString *> *names) {
    NSString *ka = resolve_tool_path(@"killall");
    if (!ka.length || names.count == 0) return -1;
    NSMutableArray<NSString *> *args = [NSMutableArray arrayWithObject:@"-9"];
    [args addObjectsFromArray:names];
    return run_tool(ka, args);
}

static void ensure_rootfs_rw(void) {
    if (access("/Applications", W_OK) != 0) {
        run_tool(@"/sbin/mount", @[@"-u", @"-w", @"/"]);
    }
}

static void ensure_rootfs_ro(void) {
    sync();
    run_tool(@"/sbin/mount", @[@"-u", @"-r", @"/"]);
}

static void chown_recursive(NSString *rootPath, uid_t uid, gid_t gid) {
    char *paths[] = { (char *)rootPath.UTF8String, NULL };
    FTS *ftsp = fts_open(paths, FTS_PHYSICAL | FTS_NOCHDIR, NULL);
    if (!ftsp) return;
    FTSENT *ent;
    while ((ent = fts_read(ftsp)) != NULL) {
        if (ent->fts_info == FTS_DP) continue;
        lchown(ent->fts_path, uid, gid);
    }
    fts_close(ftsp);
}

static NSMutableDictionary *read_plist_dict(NSString *path) {
    NSData *d = [NSData dataWithContentsOfFile:path];
    if (!d) return nil;
    id obj = [NSPropertyListSerialization propertyListWithData:d options:NSPropertyListMutableContainersAndLeaves format:NULL error:nil];
    if ([obj isKindOfClass:[NSMutableDictionary class]]) return (NSMutableDictionary *)obj;
    if ([obj isKindOfClass:[NSDictionary class]]) return [obj mutableCopy];
    return nil;
}

static BOOL write_data_atomic_fsync_err(NSData *data, NSString *path, uid_t uid, gid_t gid, mode_t mode, NSString **errOut) {
    NSString *dir = [path stringByDeletingLastPathComponent];
    NSError *dirErr = nil;
    if (![[NSFileManager defaultManager] createDirectoryAtPath:dir withIntermediateDirectories:YES attributes:nil error:&dirErr]) {
        if (errOut) *errOut = [NSString stringWithFormat:@"mkdir failed (%@)", dirErr.localizedDescription ?: @"unknown"];
        return NO;
    }
    NSString *tmp = [NSString stringWithFormat:@"%@.ygtmp.%d", path, (int)getpid()];
    int fd = open(tmp.UTF8String, O_WRONLY | O_CREAT | O_TRUNC, mode);
    if (fd < 0) {
        int e = errno;
        if (errOut) *errOut = [NSString stringWithFormat:@"open failed (euid=%u, errno=%d: %s)", (unsigned)geteuid(), e, strerror(e)];
        return NO;
    }
    BOOL ok = (write_all(fd, data.bytes, data.length) == 0);
    int werr = ok ? 0 : errno;
    if (ok && fsync(fd) != 0) {
        ok = NO;
        werr = errno;
    }
    if (ok && fchmod(fd, mode) != 0) {
        ok = NO;
        werr = errno;
    }
    if (ok && fchown(fd, uid, gid) != 0) {
        ok = NO;
        werr = errno;
    }
    if (close(fd) != 0 && ok) {
        ok = NO;
        werr = errno;
    }
    if (!ok) {
        unlink(tmp.UTF8String);
        if (errOut) *errOut = [NSString stringWithFormat:@"write/sync failed (euid=%u, errno=%d: %s)", (unsigned)geteuid(), werr, strerror(werr)];
        return NO;
    }
    if (rename(tmp.UTF8String, path.UTF8String) != 0) {
        int e = errno;
        unlink(tmp.UTF8String);
        if (errOut) *errOut = [NSString stringWithFormat:@"rename failed (euid=%u, errno=%d: %s)", (unsigned)geteuid(), e, strerror(e)];
        return NO;
    }
    return YES;
}

static BOOL write_data_atomic_fsync(NSData *data, NSString *path, uid_t uid, gid_t gid, mode_t mode) {
    return write_data_atomic_fsync_err(data, path, uid, gid, mode, NULL);
}

static BOOL write_plist_atomic(NSDictionary *dict, NSString *path, uid_t uid, gid_t gid, mode_t mode) {
    NSError *err = nil;
    NSData *data = [NSPropertyListSerialization dataWithPropertyList:dict format:NSPropertyListBinaryFormat_v1_0 options:0 error:&err];
    if (!data) return NO;
    return write_data_atomic_fsync(data, path, uid, gid, mode);
}

static NSString *resolve_mg_plist_path(void) {
    static NSString *cachedPath = nil;
    if (cachedPath.length > 0 && access(cachedPath.UTF8String, F_OK) == 0) {
        return cachedPath;
    }
    if (access(MG_PLIST_PATH, F_OK) == 0) {
        cachedPath = @MG_PLIST_PATH;
        return cachedPath;
    }
    NSFileManager *fm = [NSFileManager defaultManager];
    NSString *sgRoot = @"/var/containers/Shared/SystemGroup";
    NSArray<NSString *> *entries = [fm contentsOfDirectoryAtPath:sgRoot error:nil];
    NSString *fallback = nil;
    for (NSString *entry in entries) {
        NSString *dir = [sgRoot stringByAppendingPathComponent:entry];
        NSString *cand = [dir stringByAppendingPathComponent:@"Library/Caches/com.apple.MobileGestalt.plist"];
        if (access(cand.UTF8String, F_OK) != 0) continue;
        NSString *metaPath = [dir stringByAppendingPathComponent:@".com.apple.mobile_container_manager.metadata.plist"];
        NSDictionary *meta = read_plist_dict(metaPath);
        NSString *ident = [meta[@"MCMMetadataIdentifier"] isKindOfClass:[NSString class]] ? meta[@"MCMMetadataIdentifier"] : nil;
        if ([ident isEqualToString:@"systemgroup.com.apple.mobilegestaltcache"]) {
            cachedPath = cand;
            return cachedPath;
        }
        if (!fallback) fallback = cand;
    }
    if (fallback) {
        cachedPath = fallback;
        return cachedPath;
    }
    return @MG_PLIST_PATH;
}

static NSString *resolve_mg_backup_path(void) {
    NSString *plistPath = resolve_mg_plist_path();
    NSString *siblingBak = [plistPath stringByAppendingString:@".yigitzra1n.orig"];
    if (access(siblingBak.UTF8String, F_OK) == 0) return siblingBak;
    if (access(MG_BACKUP_PATH, F_OK) == 0) return @MG_BACKUP_PATH;
    return siblingBak;
}

static BOOL ensure_mg_backup(NSString **errOut) {
    NSFileManager *fm = [NSFileManager defaultManager];
    NSString *mgPath = resolve_mg_plist_path();
    NSString *bakPath = resolve_mg_backup_path();
    if ([fm fileExistsAtPath:bakPath]) {
        NSDictionary *existing = read_plist_dict(bakPath);
        if (existing && [existing[@"CacheExtra"] isKindOfClass:[NSDictionary class]]) {
            return YES;
        }
        if (errOut) {
            *errOut = [NSString stringWithFormat:@"Existing MobileGestalt backup is unreadable or corrupt (euid=%u)", (unsigned)geteuid()];
        }
        return NO;
    }
    if (access(mgPath.UTF8String, R_OK) != 0) {
        int e = errno;
        if (errOut) {
            *errOut = [NSString stringWithFormat:@"MobileGestalt.plist not accessible at %@ (euid=%u, errno=%d: %s)", mgPath, (unsigned)geteuid(), e, strerror(e)];
        }
        return NO;
    }
    NSError *readErr = nil;
    NSData *orig = [NSData dataWithContentsOfFile:mgPath options:0 error:&readErr];
    if (!orig || orig.length < 100) {
        if (errOut) {
            *errOut = [NSString stringWithFormat:@"Cannot read MobileGestalt.plist (euid=%u, %@)", (unsigned)geteuid(), readErr.localizedDescription ?: @"empty"];
        }
        return NO;
    }
    NSError *parseErr = nil;
    id parsed = [NSPropertyListSerialization propertyListWithData:orig options:NSPropertyListImmutable format:NULL error:&parseErr];
    if (![parsed isKindOfClass:[NSDictionary class]] || ![((NSDictionary *)parsed)[@"CacheExtra"] isKindOfClass:[NSDictionary class]]) {
        if (errOut) {
            *errOut = [NSString stringWithFormat:@"MobileGestalt.plist is not a valid plist dictionary (%@)", parseErr.localizedDescription ?: @"missing CacheExtra"];
        }
        return NO;
    }
    NSString *writeDetail = nil;
    if (!write_data_atomic_fsync_err(orig, bakPath, 0, 0, 0644, &writeDetail)) {
        if (errOut) {
            *errOut = [NSString stringWithFormat:@"Failed to create MobileGestalt backup (%@)", writeDetail ?: @"write error"];
        }
        return NO;
    }
    return YES;
}

static NSString *read_clean_client_id_file(NSString *path) {
    NSString *s = [NSString stringWithContentsOfFile:path encoding:NSUTF8StringEncoding error:nil];
    if (!s) return nil;
    s = [[s stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]] lowercaseString];
    if (s.length < 8 || s.length > 64) return nil;
    NSCharacterSet *hex = [NSCharacterSet characterSetWithCharactersInString:@"0123456789abcdef"];
    if ([[s stringByTrimmingCharactersInSet:hex] length] != 0) return nil;
    return s;
}

static BOOL is_quarantined_shared_client_id(NSString *cid) {
    if (!cid) return NO;
    return [cid isEqualToString:@"1732f71e8021996a"] ||
           [cid isEqualToString:@"de71b6b78390377e"] ||
           [cid isEqualToString:@"9845ef1c73bd09e9"] ||
           [cid isEqualToString:@"b7168fd07c5a527a"];
}

static NSString *derive_device_client_id(NSDictionary *mg) {
    (void)mg;
    NSString *pinned = read_clean_client_id_file(@YG_CLIENT_ID_PATH);
    if (pinned && !is_quarantined_shared_client_id(pinned)) return pinned;
    NSString *cached = read_clean_client_id_file(@YG_CLIENT_ID_CACHE);
    if (cached && !is_quarantined_shared_client_id(cached)) return cached;
    if (cached && is_quarantined_shared_client_id(cached)) {
        unlink(YG_CLIENT_ID_CACHE);
    }

    uint8_t rnd[8];
    arc4random_buf(rnd, sizeof(rnd));
    NSMutableString *hex = [NSMutableString stringWithCapacity:16];
    for (int i = 0; i < 8; i++) [hex appendFormat:@"%02x", rnd[i]];
    NSData *outData = [hex dataUsingEncoding:NSUTF8StringEncoding];
    if (outData) {
        write_data_atomic_fsync(outData, @YG_CLIENT_ID_CACHE, 501, 501, 0644);
        if (geteuid() == 0 && (!pinned || is_quarantined_shared_client_id(pinned))) {
            [[NSFileManager defaultManager] createDirectoryAtPath:@"/usr/local/share/yigitzra1n"
                                      withIntermediateDirectories:YES
                                                       attributes:nil
                                                            error:nil];
            write_data_atomic_fsync(outData, @YG_CLIENT_ID_PATH, 0, 0, 0644);
        }
    }
    return hex;
}

static BOOL is_valid_lower_hex(NSString *s, NSUInteger minLen, NSUInteger maxLen) {
    if (![s isKindOfClass:[NSString class]]) return NO;
    NSUInteger len = s.length;
    if (len < minLen || len > maxLen) return NO;
    for (NSUInteger i = 0; i < len; i++) {
        unichar c = [s characterAtIndex:i];
        BOOL ok = (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f');
        if (!ok) return NO;
    }
    return YES;
}

static NSMutableDictionary *load_forum_tokens_dict(void) {
    NSData *raw = [NSData dataWithContentsOfFile:@YG_FORUM_TOKENS_PATH];
    if (!raw.length) return [NSMutableDictionary dictionary];
    id obj = [NSJSONSerialization JSONObjectWithData:raw options:0 error:nil];
    if (![obj isKindOfClass:[NSDictionary class]]) return [NSMutableDictionary dictionary];
    NSMutableDictionary *out = [NSMutableDictionary dictionary];
    for (id k in (NSDictionary *)obj) {
        id v = ((NSDictionary *)obj)[k];
        if (![k isKindOfClass:[NSString class]] || ![v isKindOfClass:[NSString class]]) continue;
        NSString *ck = [[(NSString *)k stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]] lowercaseString];
        NSString *cv = [[(NSString *)v stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]] lowercaseString];
        if (is_valid_lower_hex(ck, 16, 32) && is_valid_lower_hex(cv, 64, 64)) {
            out[ck] = cv;
        }
    }
    return out;
}

static BOOL save_forum_tokens_dict(NSDictionary *dict) {
    NSData *data = [NSJSONSerialization dataWithJSONObject:dict options:NSJSONWritingSortedKeys error:nil];
    if (!data) return NO;
    [[NSFileManager defaultManager] createDirectoryAtPath:@"/usr/local/share/yigitzra1n"
                              withIntermediateDirectories:YES
                                               attributes:nil
                                                    error:nil];
    return write_data_atomic_fsync(data, @YG_FORUM_TOKENS_PATH, 0, 0, 0600);
}

static NSString *read_forum_token_for_cid(NSString *cid) {
    if (![cid isKindOfClass:[NSString class]]) return nil;
    NSString *ck = [[cid stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]] lowercaseString];
    if (!is_valid_lower_hex(ck, 16, 32)) return nil;
    NSDictionary *d = load_forum_tokens_dict();
    NSString *tok = d[ck];
    return is_valid_lower_hex(tok, 64, 64) ? tok : nil;
}

static int cmd_get_forum_token(NSString *cid) {
    NSString *tok = read_forum_token_for_cid(cid);
    print_json(@{@"ok": @YES, @"token": tok ?: @""});
    return 0;
}

static int cmd_save_forum_token(NSString *cid, NSString *tokOrPath) {
    NSString *ck = [[cid stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]] lowercaseString];
    if (!is_valid_lower_hex(ck, 16, 32)) {
        print_json(@{@"ok": @NO, @"error": @"Invalid client_id"});
        return 1;
    }
    NSString *rawTok = tokOrPath ?: @"";
    if ([rawTok hasPrefix:@"/"]) {
        NSString *fromFile = [NSString stringWithContentsOfFile:rawTok encoding:NSUTF8StringEncoding error:nil];
        rawTok = fromFile ?: @"";
    }
    NSString *tv = [[rawTok stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]] lowercaseString];
    if (!is_valid_lower_hex(tv, 64, 64)) {
        print_json(@{@"ok": @NO, @"error": @"Invalid forum token"});
        return 1;
    }
    NSMutableDictionary *d = load_forum_tokens_dict();
    d[ck] = tv;
    if (!save_forum_tokens_dict(d)) {
        print_json(@{@"ok": @NO, @"error": @"Failed saving forum token"});
        return 1;
    }
    print_json(@{@"ok": @YES});
    return 0;
}

static int cmd_delete_forum_token(NSString *cid) {
    NSString *ck = [[cid stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]] lowercaseString];
    if (!is_valid_lower_hex(ck, 16, 32)) {
        print_json(@{@"ok": @NO, @"error": @"Invalid client_id"});
        return 1;
    }
    NSMutableDictionary *d = load_forum_tokens_dict();
    if (d[ck]) {
        [d removeObjectForKey:ck];
        save_forum_tokens_dict(d);
    }
    print_json(@{@"ok": @YES});
    return 0;
}

static NSString *find_posterboard_container(void) {
    NSString *base = @"/var/mobile/Containers/Data/Application";
    NSFileManager *fm = [NSFileManager defaultManager];
    NSArray<NSString *> *dirs = [fm contentsOfDirectoryAtPath:base error:nil];
    for (NSString *d in dirs) {
        NSString *cand = [base stringByAppendingPathComponent:d];
        NSString *prb = [cand stringByAppendingPathComponent:@"Library/Application Support/PRBPosterExtensionDataStore"];
        BOOL isDir = NO;
        if ([fm fileExistsAtPath:prb isDirectory:&isDir] && isDir) {
            return cand;
        }
    }
    return nil;
}

static NSString *resolve_posterboard_store_dir(NSString *container) {
    NSString *prbRoot = [container stringByAppendingPathComponent:@"Library/Application Support/PRBPosterExtensionDataStore"];
    NSFileManager *fm = [NSFileManager defaultManager];
    NSArray<NSString *> *items = [fm contentsOfDirectoryAtPath:prbRoot error:nil];
    NSInteger bestNum = -1;
    NSString *bestName = nil;
    NSCharacterSet *nonDigits = [[NSCharacterSet decimalDigitCharacterSet] invertedSet];
    for (NSString *name in items) {
        if (!name.length || [name rangeOfCharacterFromSet:nonDigits].location != NSNotFound) continue;
        NSString *full = [prbRoot stringByAppendingPathComponent:name];
        BOOL isDir = NO;
        if (![fm fileExistsAtPath:full isDirectory:&isDir] || !isDir) continue;
        NSInteger val = name.integerValue;
        if (val > bestNum) {
            bestNum = val;
            bestName = name;
        }
    }
    return [prbRoot stringByAppendingPathComponent:(bestName ?: @"59")];
}

static BOOL check_pmu_active(void) {
    return YES;
}

static BOOL is_ios26_host(void);
static BOOL is_a10_host(void);
static BOOL is_a10_ios18_host(void);
static NSString *read_sysctl_string(const char *name);

static BOOL ensure_launchd_plist_interactive(NSString *plistPath) {
    if (!plistPath.length || access(plistPath.UTF8String, F_OK) != 0) return NO;
    NSDictionary *orig = read_plist_dict(plistPath);
    if (!orig) return NO;
    BOOL needsUpdate = NO;
    NSString *pt = [orig[@"ProcessType"] isKindOfClass:[NSString class]] ? orig[@"ProcessType"] : nil;
    if (![pt isEqualToString:@"Interactive"]) needsUpdate = YES;
    NSNumber *lpio = [orig[@"LowPriorityIO"] isKindOfClass:[NSNumber class]] ? orig[@"LowPriorityIO"] : nil;
    if (!lpio || lpio.boolValue) needsUpdate = YES;
    NSNumber *lpbio = [orig[@"LowPriorityBackgroundIO"] isKindOfClass:[NSNumber class]] ? orig[@"LowPriorityBackgroundIO"] : nil;
    if (!lpbio || lpbio.boolValue) needsUpdate = YES;
    if (!needsUpdate) return NO;

    NSMutableDictionary *mut = [orig mutableCopy];
    mut[@"ProcessType"] = @"Interactive";
    mut[@"LowPriorityIO"] = @NO;
    mut[@"LowPriorityBackgroundIO"] = @NO;
    NSData *xml = [NSPropertyListSerialization dataWithPropertyList:mut
                                                             format:NSPropertyListXMLFormat_v1_0
                                                            options:0
                                                              error:nil];
    if (!xml.length) return NO;
    ensure_rootfs_rw();
    return write_data_atomic_fsync(xml, plistPath, 0, 0, 0644);
}

static void ensure_gmr_launchd_interactive_plist(void) {
    (void)ensure_launchd_plist_interactive(@"/Library/LaunchDaemons/com.yigitzra1n.gmr.plist");
    if (!is_a10_host()) {
        (void)ensure_launchd_plist_interactive(@"/System/Library/LaunchDaemons/com.openssh.sshd.plist");
    }
}

static BOOL is_plus_a10_host(void) {
    NSString *machine = read_sysctl_string("hw.machine") ?: @"";
    if ([machine isEqualToString:@"iPhone9,2"] || [machine isEqualToString:@"iPhone9,4"]) return YES;
    NSString *model = read_sysctl_string("hw.model") ?: @"";
    if ([model hasPrefix:@"D11"] || [model hasPrefix:@"d11"]) return YES;
    return NO;
}

static NSString *default_host_model_name(void) {
    if (!is_a10_host()) return @"iPhone 6s";
    return is_plus_a10_host() ? @"iPhone 7 Plus" : @"iPhone 7";
}

static BOOL thermal_override_present(NSDictionary *pl) {
    if (!pl) return NO;
    NSDictionary *cpu = pl[@"cpuComponentControl"];
    if ([cpu isKindOfClass:[NSDictionary class]] && [cpu[@"minReachableLoadIndex"] integerValue] >= 100) {
        return YES;
    }
    NSDictionary *tml = pl[@"thermalMitigationLimits"];
    NSDictionary *heavy = [tml isKindOfClass:[NSDictionary class]] ? tml[@"heavy"] : nil;
    if ([heavy isKindOfClass:[NSDictionary class]]) {
        if ([heavy[@"dtPackage"] integerValue] >= 100 || [heavy[@"dtCPU"] integerValue] >= 100) {
            return YES;
        }
    }
    return NO;
}

static BOOL read_thermal_throttling_disabled(void) {
    NSMutableArray<NSString *> *paths = [NSMutableArray array];
    NSString *hwModel = read_sysctl_string("hw.model");
    if (hwModel.length > 0) {
        [paths addObject:[NSString stringWithFormat:@"/System/Library/ThermalMonitor/%@-Info.plist", hwModel]];
    }
    [paths addObjectsFromArray:(is_a10_host()
        ? @[@TM_D111_PATH, @TM_D11_PATH, @TM_D101_PATH, @TM_D10_PATH]
        : @[@TM_N71M_PATH, @TM_N71_PATH, @TM_N66M_PATH, @TM_N66_PATH, @TM_D111_PATH, @TM_D11_PATH])];
    NSDictionary *pl = nil;
    for (NSString *p in paths) {
        pl = read_plist_dict(p);
        if (pl) break;
    }
    return thermal_override_present(pl);
}

// Stock only. Never promote an already modified live file to a .orig backup.
static void restore_stock_thermal(void) {
    if (!read_thermal_throttling_disabled()) return;
    ensure_rootfs_rw();
    NSFileManager *fm = [NSFileManager defaultManager];
    NSArray<NSArray<NSString *> *> *pairs = @[
        @[@TM_N71M_PATH, @TM_N71M_BAK],
        @[@TM_N71_PATH,  @TM_N71_BAK],
        @[@TM_N66M_PATH, @TM_N66M_BAK],
        @[@TM_N66_PATH,  @TM_N66_BAK],
        @[@TM_D111_PATH, @TM_D111_BAK],
        @[@TM_D11_PATH,  @TM_D11_BAK],
        @[@TM_D101_PATH, @TM_D101_BAK],
        @[@TM_D10_PATH,  @TM_D10_BAK]
    ];
    BOOL changed = NO;
    for (NSArray<NSString *> *pair in pairs) {
        NSString *live = pair[0];
        NSString *bak = pair[1];
        if (![fm fileExistsAtPath:live]) continue;
        NSData *orig = [NSData dataWithContentsOfFile:bak];
        NSDictionary *backup = read_plist_dict(bak);
        if (orig.length <= 100 || !backup || thermal_override_present(backup)) continue;
        if ([orig isEqualToData:[NSData dataWithContentsOfFile:live]]) continue;
        if (write_data_atomic_fsync(orig, live, 0, 0, 0644)) changed = YES;
    }
    if (read_thermal_throttling_disabled())
        NSLog(@"ThermalMonitor: stock restoration unverified, check .orig backups");
    if (changed) {
        NSString *ka = resolve_tool_path(@"killall");
        if (ka) run_tool(ka, @[@"-9", @"thermalmonitord"]);
    }
}

static void apply_thermal_throttling(BOOL disable) {
    if (!disable) {
        restore_stock_thermal();
        return;
    }
    ensure_rootfs_rw();
    NSFileManager *fm = [NSFileManager defaultManager];
    [fm createDirectoryAtPath:@"/usr/local/share/backups" withIntermediateDirectories:YES attributes:nil error:nil];
    NSArray<NSArray<NSString *> *> *pairs = @[
        @[@TM_N71M_PATH, @TM_N71M_BAK],
        @[@TM_N71_PATH,  @TM_N71_BAK],
        @[@TM_N66M_PATH, @TM_N66M_BAK],
        @[@TM_N66_PATH,  @TM_N66_BAK],
        @[@TM_D111_PATH, @TM_D111_BAK],
        @[@TM_D11_PATH,  @TM_D11_BAK],
        @[@TM_D101_PATH, @TM_D101_BAK],
        @[@TM_D10_PATH,  @TM_D10_BAK]
    ];
    BOOL changed = NO;
    for (NSArray<NSString *> *pair in pairs) {
        NSString *live = pair[0];
        NSString *bak = pair[1];
        if (![fm fileExistsAtPath:live]) continue;
        NSData *raw = [NSData dataWithContentsOfFile:live];
        if (!raw || raw.length < 100) continue;
        NSMutableDictionary *pl = [NSPropertyListSerialization propertyListWithData:raw options:NSPropertyListMutableContainersAndLeaves format:NULL error:nil];
        if (![pl isKindOfClass:[NSMutableDictionary class]]) continue;

        if (![fm fileExistsAtPath:bak] && !thermal_override_present(pl)) {
            write_data_atomic_fsync(raw, bak, 0, 0, 0644);
        }
        if (thermal_override_present(pl)) continue;

        NSMutableDictionary *bl = pl[@"backlightComponentControl"];
        if ([bl isKindOfClass:[NSMutableDictionary class]]) {
            NSMutableArray *bb = bl[@"BacklightBrightness"];
            if ([bb isKindOfClass:[NSMutableArray class]]) {
                for (id item in bb) {
                    if ([item isKindOfClass:[NSMutableDictionary class]]) {
                        item[@"level"] = @100;
                    }
                }
            }
        }
        NSMutableDictionary *cpu = pl[@"cpuComponentControl"];
        if ([cpu isKindOfClass:[NSMutableDictionary class]]) {
            cpu[@"minReachableLoadIndex"] = @100;
        }
        NSMutableDictionary *gpc = pl[@"generalProductConfig"];
        if ([gpc isKindOfClass:[NSMutableDictionary class]]) {
            gpc[@"canForceThermalLevels"] = @NO;
            gpc[@"needsContextualClamp"] = @NO;
        }
        NSMutableDictionary *tml = pl[@"thermalMitigationLimits"];
        if ([tml isKindOfClass:[NSMutableDictionary class]]) {
            for (id val in [tml allValues]) {
                if ([val isKindOfClass:[NSMutableDictionary class]]) {
                    for (NSString *k in [val allKeys]) {
                        val[k] = [k isEqualToString:@"dtThermalLevel"] ? @100 : @101;
                    }
                }
            }
        }
        NSMutableArray *hotspots = pl[@"hotspots"];
        if ([hotspots isKindOfClass:[NSMutableArray class]]) {
            for (id h in hotspots) {
                if (![h isKindOfClass:[NSMutableDictionary class]]) continue;
                if ([h[@"description"] isEqualToString:@"DieTempHS"]) {
                    h[@"target"] = @95;
                } else {
                    h[@"target"] = @78;
                    if (h[@"ForcedThermalLevelTarget0"]) h[@"ForcedThermalLevelTarget0"] = @82;
                    if (h[@"ForcedThermalLevelTarget1"]) h[@"ForcedThermalLevelTarget1"] = @86;
                    if (h[@"ForcedThermalPressureLevelLightTarget"]) h[@"ForcedThermalPressureLevelLightTarget"] = @78;
                    if (h[@"THERMAL_TRAP_LOAD"]) h[@"THERMAL_TRAP_LOAD"] = @88;
                    if (h[@"THERMAL_TRAP_SLEEP"]) h[@"THERMAL_TRAP_SLEEP"] = @92;
                }
            }
        }
        NSMutableDictionary *dtt = pl[@"DecisionTreeTable"];
        if ([dtt isKindOfClass:[NSMutableDictionary class]]) {
            NSArray<NSString *> *keys = @[@"dtCPU", @"dtGPU", @"dtBacklight", @"dtCharger", @"dtRadio"];
            for (id tbl in [dtt allValues]) {
                if (![tbl isKindOfClass:[NSMutableDictionary class]]) continue;
                for (NSString *k in keys) {
                    id v = tbl[k];
                    if ([v isKindOfClass:[NSMutableArray class]]) {
                        NSMutableArray *arr = (NSMutableArray *)v;
                        for (NSUInteger i = 0; i < arr.count; i++) arr[i] = @101;
                    } else if ([v isKindOfClass:[NSMutableDictionary class]] && [v[@"maxLIs"] isKindOfClass:[NSMutableArray class]]) {
                        NSMutableArray *arr = (NSMutableArray *)v[@"maxLIs"];
                        for (NSUInteger i = 0; i < arr.count; i++) arr[i] = @101;
                    }
                }
                id tl = tbl[@"dtThermalLevel"];
                if ([tl isKindOfClass:[NSMutableDictionary class]] && [tl[@"maxLIs"] isKindOfClass:[NSMutableArray class]]) {
                    NSMutableArray *arr = (NSMutableArray *)tl[@"maxLIs"];
                    for (NSUInteger i = 0; i < arr.count; i++) arr[i] = @100;
                }
            }
        }

        NSData *patched = [NSPropertyListSerialization dataWithPropertyList:pl format:NSPropertyListBinaryFormat_v1_0 options:0 error:nil];
        if (patched && write_data_atomic_fsync(patched, live, 0, 0, 0644)) {
            changed = YES;
        }
    }
    if (changed) {
        NSString *ka = resolve_tool_path(@"killall");
        if (ka) run_tool(ka, @[@"-9", @"thermalmonitord"]);
    }
}

static uint64_t folder_size_bytes(NSString *path) {
    uint64_t total = 0;
    char *paths[] = { (char *)path.UTF8String, NULL };
    FTS *ftsp = fts_open(paths, FTS_PHYSICAL | FTS_NOCHDIR, NULL);
    if (!ftsp) return 0;
    FTSENT *ent;
    while ((ent = fts_read(ftsp)) != NULL) {
        if (ent->fts_info == FTS_D && ent->fts_namelen > 6 && strcmp(ent->fts_name + ent->fts_namelen - 6, ".lproj") == 0) {
            fts_set(ftsp, ent, FTS_SKIP);
            continue;
        }
        if (ent->fts_info == FTS_F && ent->fts_statp) total += (uint64_t)ent->fts_statp->st_size;
    }
    fts_close(ftsp);
    return total;
}

static NSDictionary *read_posterboard_status(void) {
    NSString *container = find_posterboard_container();
    if (!container) {
        return @{@"found": @NO, @"path": @"", @"collections_count": @0, @"photos_count": @0, @"mercury_count": @0, @"gallery_cache_files": @0, @"installed_descriptors": @[]};
    }
    NSString *base59 = resolve_posterboard_store_dir(container);
    NSFileManager *fm = [NSFileManager defaultManager];
    NSMutableArray *descs = [NSMutableArray array];
    NSMutableSet<NSString *> *ygIds = [NSMutableSet set];

    NSArray<NSString *> *sysItems = [[fm contentsOfDirectoryAtPath:@WP_COLLECTIONS_DIR error:nil] sortedArrayUsingSelector:@selector(compare:)];
    for (NSString *it in sysItems) {
        if (![it hasPrefix:@"yg_"] || ![it hasSuffix:@".wallpaperCollection"]) continue;
        NSString *full = [@WP_COLLECTIONS_DIR stringByAppendingPathComponent:it];
        BOOL isDir = NO;
        if (![fm fileExistsAtPath:full isDirectory:&isDir] || !isDir) continue;
        NSDictionary *wc = read_plist_dict([full stringByAppendingPathComponent:@"WallpaperCollection.plist"]);
        NSString *idPart = [[it substringFromIndex:3] stringByDeletingPathExtension];
        [ygIds addObject:idPart];
        NSArray *ord = [wc[@"order"] isKindOfClass:[NSArray class]] ? wc[@"order"] : @[];
        for (id oid in ord) {
            [ygIds addObject:[NSString stringWithFormat:@"%@", oid]];
        }
        NSString *wpName = [wc[@"name"] isKindOfClass:[NSString class]] ? wc[@"name"] : @"";
        NSString *label;
        if (wpName.length > 0 && ord.count > 1) {
            label = [NSString stringWithFormat:@"yg_%@ (%@ · %lu)", idPart, wpName, (unsigned long)ord.count];
        } else if (wpName.length > 0) {
            label = [NSString stringWithFormat:@"yg_%@ (%@)", idPart, wpName];
        } else {
            label = [NSString stringWithFormat:@"yg_%@", idPart];
        }
        uint64_t sz = folder_size_bytes(full);
        [descs addObject:@{
            @"ext": @"com.apple.WallpaperKit.CollectionsPoster",
            @"uuid": label,
            @"size_kb": @((unsigned long long)((sz + 1023) / 1024))
        }];
    }

    NSArray<NSString *> *exts = @[
        @"com.apple.WallpaperKit.CollectionsPoster",
        @"com.apple.PhotosUIPrivate.PhotosPosterProvider",
        @"com.apple.MercuryPoster"
    ];
    NSInteger counts[3] = {0, 0, 0};
    for (NSUInteger idx = 0; idx < exts.count; idx++) {
        NSString *ext = exts[idx];
        NSString *ddir = [[base59 stringByAppendingPathComponent:@"Extensions"] stringByAppendingPathComponent:[ext stringByAppendingPathComponent:@"descriptors"]];
        NSArray<NSString *> *items = [fm contentsOfDirectoryAtPath:ddir error:nil];
        for (NSString *it in items) {
            if ([it hasPrefix:@"."]) continue;
            NSString *full = [ddir stringByAppendingPathComponent:it];
            BOOL isDir = NO;
            if (![fm fileExistsAtPath:full isDirectory:&isDir] || !isDir) continue;
            counts[idx]++;
            if (idx == 0) {
                NSString *did = [[NSString stringWithContentsOfFile:[full stringByAppendingPathComponent:@"com.apple.posterkit.provider.descriptor.identifier"] encoding:NSUTF8StringEncoding error:nil]
                    stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]];
                if (did.length > 0 && [ygIds containsObject:did]) continue;
            }
            uint64_t sz = folder_size_bytes(full);
            [descs addObject:@{
                @"ext": ext,
                @"uuid": it,
                @"size_kb": @((unsigned long long)((sz + 1023) / 1024))
            }];
        }
    }
    NSString *gdir = [base59 stringByAppendingPathComponent:@"GalleryCache"];
    NSArray<NSString *> *gitems = [fm contentsOfDirectoryAtPath:gdir error:nil];
    return @{
        @"found": @YES,
        @"path": base59,
        @"collections_count": @(counts[0]),
        @"photos_count": @(counts[1]),
        @"mercury_count": @(counts[2]),
        @"gallery_cache_files": @(gitems.count),
        @"installed_descriptors": descs
    };
}

static BOOL file_contains_ascii(NSString *path, const char *needle) {
    if (!path.length || !needle || !needle[0]) return NO;
    size_t nlen = strlen(needle);
    int fd = open(path.UTF8String, O_RDONLY);
    if (fd >= 0) {
        uint8_t hdr[65536];
        ssize_t got = pread(fd, hdr, sizeof(hdr), 0);
        close(fd);
        if (got >= (ssize_t)nlen && memmem(hdr, (size_t)got, needle, nlen) != NULL) {
            return YES;
        }
        if (got >= 4 && memcmp(hdr, "\xcf\xfa\xed\xfe", 4) == 0 && strstr(needle, ".dylib") != NULL) {
            return NO;
        }
    }
    NSData *d = [NSData dataWithContentsOfFile:path options:NSDataReadingMappedIfSafe error:nil];
    if (!d || d.length == 0) return NO;
    return memmem(d.bytes, d.length, needle, nlen) != NULL;
}

static BOOL is_n66_host(void) {
    NSString *model = read_sysctl_string("hw.model") ?: @"";
    if ([model hasPrefix:@"N66"] || [model hasPrefix:@"n66"]) return YES;
    NSString *machine = read_sysctl_string("hw.machine") ?: @"";
    if ([machine isEqualToString:@"iPhone8,2"]) return YES;
    return NO;
}

typedef struct {
    uint32_t off;
    uint8_t size;
    uint32_t orig;
    uint32_t patched;
} N66VirtualAudioPatch;

static const N66VirtualAudioPatch kN66VirtualAudioPatches[] = {
    { 0x498CC4U, 2, 0x044EU,      0x03F9U      },
    { 0x498E22U, 2, 0x00D3U,      0x003DU      },
    { 0x49902EU, 2, 0x0835U,      0x05CEU      },
    { 0x4992BCU, 1, 0x7FU,        0x69U        },
    { 0x4995BEU, 2, 0x0017U,      0x01F7U      },
    { 0x4996C0U, 1, 0x6DU,        0x65U        },
    { 0x0F20CCU, 4, 0x7101B81FU,  0x7101B01FU  },
    { 0x3D61ACU, 4, 0x7101BA9FU,  0x7101B29FU  },
};

static BOOL check_virtualaudio_vspd_patched(void) {
    static int cached = -1;
    if (cached >= 0) return cached == 1;
    BOOL vspdOk = NO;
    int fd = open("/Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin/VirtualAudio", O_RDONLY);
    if (fd >= 0) {
        uint32_t words[3] = {0, 0, 0};
        ssize_t got = pread(fd, words, sizeof(words), 0x1c4ba4);
        if (got == (ssize_t)sizeof(words) &&
            words[0] == 0x6B0D023FU && words[1] == 0x7A5F0164U && words[2] == 0x1A801140U) {
            vspdOk = YES;
        }
        if (vspdOk && is_n66_host()) {
            for (size_t i = 0; i < sizeof(kN66VirtualAudioPatches) / sizeof(kN66VirtualAudioPatches[0]); i++) {
                const N66VirtualAudioPatch *p = &kN66VirtualAudioPatches[i];
                uint32_t val = 0;
                if (pread(fd, &val, p->size, p->off) != (ssize_t)p->size || val != p->patched) {
                    close(fd);
                    cached = 0;
                    return NO;
                }
            }
        }
        close(fd);
        if (vspdOk) {
            cached = 1;
            return YES;
        }
    }
    if (is_n66_host()) {
        cached = 0;
        return NO;
    }
    NSData *d = [NSData dataWithContentsOfFile:@"/Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin/VirtualAudio"
                                       options:NSDataReadingMappedIfSafe error:nil];
    if (!d || d.length < 0x1c4bb0) {
        cached = 0;
        return NO;
    }
    const uint8_t *b = (const uint8_t *)d.bytes;
    static const uint8_t sig[12] = {
        0x3F, 0x02, 0x0D, 0x6B,
        0x64, 0x01, 0x5F, 0x7A,
        0x40, 0x11, 0x80, 0x1A
    };
    cached = (memmem(b, d.length, sig, sizeof(sig)) != NULL) ? 1 : 0;
    return cached == 1;
}

static BOOL check_vpv4_d20_tunings_exist(void) {
    NSFileManager *fm = [NSFileManager defaultManager];
    for (NSString *dir in @[@"/Library/Audio/Tunings/N71/VPV4", @"/Library/Audio/Tunings/N66/VPV4"]) {
        for (NSString *fn in ([fm contentsOfDirectoryAtPath:dir error:nil] ?: @[])) {
            if ([fn hasPrefix:@"d20-"]) return YES;
        }
    }
    return NO;
}

static BOOL check_jetsam_stability_applied(void) {
    NSArray<NSString *> *cands = @[
        @"/System/Library/LaunchDaemons/com.apple.jetsamproperties.N71.plist",
        @"/System/Library/LaunchDaemons/com.apple.jetsamproperties.N71m.plist",
        @"/System/Library/LaunchDaemons/com.apple.jetsamproperties.N66.plist",
        @"/System/Library/LaunchDaemons/com.apple.jetsamproperties.N66m.plist",
        @"/System/Library/LaunchDaemons/com.apple.jetsamproperties.J71s.plist",
        @"/System/Library/LaunchDaemons/com.apple.jetsamproperties.J71t.plist",
        @"/System/Library/LaunchDaemons/com.apple.jetsamproperties.J72s.plist",
        @"/System/Library/LaunchDaemons/com.apple.jetsamproperties.J72t.plist"
    ];
    BOOL foundAny = NO;
    for (NSString *p in cands) {
        NSDictionary *pl = read_plist_dict(p);
        if (!pl) continue;
        foundAny = YES;
        NSDictionary *v4 = pl[@"Version4"];
        NSDictionary *dOvr = [v4 isKindOfClass:[NSDictionary class]] ? v4[@"Daemon"][@"Override"] : nil;
        if (![dOvr isKindOfClass:[NSDictionary class]]) return NO;
        NSDictionary *tp = dOvr[@"com.apple.security.TrustedPeersHelper"];
        if (![tp isKindOfClass:[NSDictionary class]] || [tp[@"ActiveSoftMemoryLimit"] integerValue] < 32) {
            return NO;
        }
        NSDictionary *cda = dOvr[@"com.apple.contacts.donation-agent"];
        if (![cda isKindOfClass:[NSDictionary class]] || [cda[@"ActiveHardMemoryLimit"] integerValue] < 24) {
            return NO;
        }
        NSDictionary *ast = dOvr[@"com.apple.assetsd"];
        if (![ast isKindOfClass:[NSDictionary class]] || [ast[@"InactiveHardMemoryLimit"] integerValue] < 40) {
            return NO;
        }
    }
    return foundAny;
}

static BOOL check_webinspectord_disabled(void) {
    NSDictionary *d501 = read_plist_dict(@"/var/db/com.apple.xpc.launchd/disabled.501.plist");
    if ([d501[@"com.apple.webinspectord"] boolValue]) return YES;
    NSDictionary *dSys = read_plist_dict(@"/var/db/com.apple.xpc.launchd/disabled.plist");
    if ([dSys[@"com.apple.webinspectord"] boolValue]) return YES;
    return NO;
}

static NSString *read_sysctl_string(const char *name) {
    size_t sz = 0;
    if (sysctlbyname(name, NULL, &sz, NULL, 0) != 0 || sz == 0 || sz > 256) return nil;
    char buf[257] = {0};
    if (sysctlbyname(name, buf, &sz, NULL, 0) != 0) return nil;
    buf[256] = '\0';
    return [NSString stringWithUTF8String:buf];
}

static NSDictionary *read_system_version_plist(void) {
    return [NSDictionary dictionaryWithContentsOfFile:@"/System/Library/CoreServices/SystemVersion.plist"];
}

static BOOL is_ios26_host(void) {
    NSDictionary *sv = read_system_version_plist();
    NSString *ver = [sv[@"ProductVersion"] isKindOfClass:[NSString class]] ? sv[@"ProductVersion"] : @"";
    return ver.integerValue >= 26;
}

static BOOL is_a10_host(void) {
    NSString *machine = read_sysctl_string("hw.machine") ?: @"";
    if ([machine hasPrefix:@"iPhone9,"]) return YES;
    NSString *model = (read_sysctl_string("hw.model") ?: @"").lowercaseString;
    if ([model hasPrefix:@"d10"] || [model hasPrefix:@"d11"]) return YES;
    NSDictionary *sv = read_system_version_plist();
    NSString *ver = [sv[@"ProductVersion"] isKindOfClass:[NSString class]] ? sv[@"ProductVersion"] : @"";
    if (ver.integerValue >= 18) return YES;
    return NO;
}

static BOOL is_a10_ios18_host(void) {
    if (is_ios26_host()) return NO;
    return is_a10_host();
}

static NSDictionary *read_hardware_telemetry(void) {
    NSMutableDictionary *tel = [NSMutableDictionary dictionary];
    BOOL isA10 = is_a10_host();
    BOOL bbOk = isA10
        ? (access("/usr/lib/libygr_cellular.dylib", F_OK) == 0)
        : ((access("/usr/lib/libn71m_bbvoice.dylib", F_OK) == 0) &&
           file_contains_ascii(@"/System/Library/Frameworks/CoreTelephony.framework/Support/CommCenter", "libn71m_bbvoice.dylib"));
    BOOL vpOk = isA10
        ? (access("/usr/lib/libygr_camera.dylib", F_OK) == 0 && access("/usr/lib/libygr_sensors.dylib", F_OK) == 0)
        : ((access("/usr/lib/libn71m_vpfix.dylib", F_OK) == 0) &&
           file_contains_ascii(@"/usr/sbin/mediaserverd", "libn71m_vpfix.dylib"));
    BOOL siriOk = isA10 ? YES : check_virtualaudio_vspd_patched();
    BOOL jetsamOk = isA10 ? YES : check_jetsam_stability_applied();
    BOOL ellekitOk = (access("/var/run/yigitzra1n_ellekit.loaded", F_OK) == 0);
    BOOL audioFixOk = (access("/usr/lib/libygr_audiofix.dylib", F_OK) == 0);
    BOOL sbTweakOk = (access("/usr/lib/libyigitzra1n_sb.dylib", F_OK) == 0);
    BOOL motionArOk = (access("/usr/lib/libygr_motion_ar.dylib", F_OK) == 0);

    tel[@"bbvoice_active"] = @(bbOk);
    tel[@"bbvoice_status"] = bbOk ? @"installed_unverified" : @"missing";
    tel[@"vpfix_active"] = @(vpOk);
    tel[@"siri_mic_active"] = @(siriOk);
    tel[@"jetsam_tuned"] = @(jetsamOk);
    tel[@"ellekit_loaded"] = @(ellekitOk);
    tel[@"audiofix_active"] = @(audioFixOk);
    tel[@"sb_tweak_active"] = @(sbTweakOk);
    tel[@"motion_ar_active"] = @(motionArOk);

    void *iokit = dlopen("/System/Library/Frameworks/IOKit.framework/IOKit", RTLD_LAZY);
    if (iokit) {
        typedef CFMutableDictionaryRef (*fn_match)(const char *);
        typedef uint32_t (*fn_getsvc)(mach_port_t, CFDictionaryRef);
        typedef int (*fn_props)(uint32_t, CFMutableDictionaryRef *, CFAllocatorRef, uint32_t);
        typedef int (*fn_rel)(uint32_t);
        fn_match pMatch = (fn_match)dlsym(iokit, "IOServiceMatching");
        fn_getsvc pGetSvc = (fn_getsvc)dlsym(iokit, "IOServiceGetMatchingService");
        fn_props pProps = (fn_props)dlsym(iokit, "IORegistryEntryCreateCFProperties");
        fn_rel pRel = (fn_rel)dlsym(iokit, "IOObjectRelease");
        if (pMatch && pGetSvc && pProps && pRel) {
            const char *svcNames[] = { "AppleARMPMUCharger", "IOPMPowerSource", "AppleSmartBattery", NULL };
            uint32_t svc = 0;
            for (int si = 0; svcNames[si] && !svc; si++) {
                svc = pGetSvc(0, pMatch(svcNames[si]));
            }
            if (svc) {
                CFMutableDictionaryRef cfProps = NULL;
                if (pProps(svc, &cfProps, kCFAllocatorDefault, 0) == 0 && cfProps) {
                    NSDictionary *bp = CFBridgingRelease(cfProps);
                    if ([bp[@"CycleCount"] isKindOfClass:[NSNumber class]]) tel[@"cycle_count"] = bp[@"CycleCount"];
                    if ([bp[@"DesignCapacity"] isKindOfClass:[NSNumber class]]) tel[@"design_capacity"] = bp[@"DesignCapacity"];
                    if ([bp[@"NominalChargeCapacity"] isKindOfClass:[NSNumber class]]) {
                        tel[@"nominal_capacity"] = bp[@"NominalChargeCapacity"];
                    } else if ([bp[@"AppleRawMaxCapacity"] isKindOfClass:[NSNumber class]]) {
                        tel[@"nominal_capacity"] = bp[@"AppleRawMaxCapacity"];
                    }
                    NSNumber *curCap = bp[@"CurrentCapacity"];
                    NSNumber *maxCap = bp[@"MaxCapacity"];
                    if ([curCap isKindOfClass:[NSNumber class]] && curCap.doubleValue >= 0) {
                        if ([maxCap isKindOfClass:[NSNumber class]] && maxCap.doubleValue > 100) {
                            if (curCap.doubleValue <= maxCap.doubleValue) {
                                tel[@"current_capacity"] = @((NSInteger)(100.0 * curCap.doubleValue / maxCap.doubleValue + 0.5));
                            }
                        } else {
                            tel[@"current_capacity"] = curCap;
                        }
                    }
                    if ([bp[@"Temperature"] isKindOfClass:[NSNumber class]]) {
                        double tC = [bp[@"Temperature"] doubleValue] / 100.0;
                        if (tC > -20.0 && tC < 120.0) tel[@"temperature_c"] = @(tC);
                    }
                    if ([bp[@"Voltage"] isKindOfClass:[NSNumber class]]) tel[@"voltage_mv"] = bp[@"Voltage"];
                    if ([bp[@"InstantAmperage"] isKindOfClass:[NSNumber class]]) {
                        int64_t ma = [bp[@"InstantAmperage"] longLongValue];
                        tel[@"instant_amperage_ma"] = @(ma);
                    }
                    if ([bp[@"IsCharging"] isKindOfClass:[NSNumber class]]) tel[@"is_charging"] = @([bp[@"IsCharging"] boolValue]);
                    if ([bp[@"ExternalConnected"] isKindOfClass:[NSNumber class]]) tel[@"external_connected"] = @([bp[@"ExternalConnected"] boolValue]);
                }
                pRel(svc);
            }
        }
    }
    return tel;
}

static BOOL a10_d101_camera_needs_fix(void) {
    NSString *d101Path = @"/System/Library/PrivateFrameworks/CMCapture.framework/D101/AVCaptureSession.plist";
    if (access(d101Path.UTF8String, R_OK) != 0) return NO;
    NSArray<NSString *> *paths = @[
        d101Path,
        @"/System/Library/PrivateFrameworks/CMCapture.framework/J171/AVCaptureSession.plist",
        @"/System/Library/PrivateFrameworks/CMCapture.framework/J172/AVCaptureSession.plist"
    ];
    for (NSString *p in paths) {
        if (access(p.UTF8String, R_OK) != 0) continue;
        NSDictionary *d = read_plist_dict(p);
        NSArray *devs = [d[@"AVCaptureDevices"] isKindOfClass:[NSArray class]] ? d[@"AVCaptureDevices"] : nil;
        for (id item in devs) {
            if (![item isKindOfClass:[NSDictionary class]]) continue;
            NSString *uname = [item[@"uniqueName"] isKindOfClass:[NSString class]] ? item[@"uniqueName"] : @"";
            if ([uname isEqualToString:@"Back Camera"] || [uname isEqualToString:@"Front Camera"]) {
                NSInteger scheme = [item[@"stillImageNoiseReductionAndFusionScheme"] integerValue];
                if (scheme != 2) return YES;
                if (item[@"StereoFusionSupported"] != nil) return YES;
                for (NSString *k in item) {
                    if ([k isKindOfClass:[NSString class]] && [k hasPrefix:@"VideoStabilizationTypeOverride"]) {
                        return YES;
                    }
                }
                if ([uname isEqualToString:@"Back Camera"]) {
                    id tnr = item[@"needsPhotoTNR"];
                    if (!tnr || [tnr boolValue]) return YES;
                }
            }
        }
    }
    return NO;
}

static BOOL generate_a10_d79_tunings(NSString **errOut) {
    char hw[32] = {0};
    size_t sz = sizeof(hw);
    if (sysctlbyname("hw.model", hw, &sz, NULL, 0) != 0) {
        if (errOut) *errOut = @"Could not read hw.model for D79 audio tunings";
        return NO;
    }
    NSString *modelDir = nil;
    NSString *srcPrefix = nil;
    if (strcmp(hw, "D111AP") == 0) { modelDir = @"D111"; srcPrefix = @"d11-"; }
    else if (strcmp(hw, "D11AP") == 0) { modelDir = @"D11"; srcPrefix = @"d11-"; }
    else if (strcmp(hw, "D101AP") == 0) { modelDir = @"D101"; srcPrefix = @"d10-"; }
    else if (strcmp(hw, "D10AP") == 0) { modelDir = @"D10"; srcPrefix = @"d10-"; }
    else { return YES; }

    NSFileManager *fm = [NSFileManager defaultManager];
    NSString *tuningsRoot = @"/Library/Audio/Tunings";
    NSString *baseDir = [tuningsRoot stringByAppendingPathComponent:modelDir];
    if (![fm fileExistsAtPath:baseDir]) {
        NSString *fallbackDir = [tuningsRoot stringByAppendingPathComponent:([srcPrefix hasPrefix:@"d11"] ? @"D111" : @"D101")];
        if ([fm fileExistsAtPath:fallbackDir]) {
            baseDir = fallbackDir;
            modelDir = [baseDir lastPathComponent];
        } else {
            if (errOut) *errOut = [NSString stringWithFormat:@"Missing audio tunings directory %@", baseDir];
            return NO;
        }
    }

    NSInteger written = 0;
    for (NSString *sub in @[@"VPV5", @"AU"]) {
        NSString *subDir = [baseDir stringByAppendingPathComponent:sub];
        NSArray<NSString *> *entries = [fm contentsOfDirectoryAtPath:subDir error:nil];
        for (NSString *name in entries) {
            if (![name hasPrefix:srcPrefix]) continue;
            NSString *srcPath = [subDir stringByAppendingPathComponent:name];
            NSDictionary *attrs = [fm attributesOfItemAtPath:srcPath error:nil];
            if (![attrs[NSFileType] isEqualToString:NSFileTypeRegular]) continue;
            NSData *raw = [NSData dataWithContentsOfFile:srcPath];
            if (!raw.length) continue;
            NSData *outData = raw;
            id plist = [NSPropertyListSerialization propertyListWithData:raw options:NSPropertyListMutableContainers format:NULL error:nil];
            if ([plist isKindOfClass:[NSMutableDictionary class]]) {
                NSMutableDictionary *dict = (NSMutableDictionary *)plist;
                for (NSString *k in @[@"name", @"displayname"]) {
                    id v = dict[k];
                    if ([v isKindOfClass:[NSString class]] && [(NSString *)v hasPrefix:srcPrefix]) {
                        dict[k] = [@"d79-" stringByAppendingString:[(NSString *)v substringFromIndex:srcPrefix.length]];
                    }
                }
                NSData *ser = [NSPropertyListSerialization dataWithPropertyList:dict format:NSPropertyListBinaryFormat_v1_0 options:0 error:nil];
                if (ser.length) outData = ser;
            }
            NSString *dstName = [@"d79-" stringByAppendingString:[name substringFromIndex:srcPrefix.length]];
            NSString *dstPath = [subDir stringByAppendingPathComponent:dstName];
            if (![outData writeToFile:dstPath options:NSDataWritingAtomic error:nil]) continue;
            chown(dstPath.UTF8String, 0, 0);
            chmod(dstPath.UTF8String, 0644);
            written++;
        }
    }

    NSString *d79Link = [tuningsRoot stringByAppendingPathComponent:@"D79"];
    unlink(d79Link.UTF8String);
    if (symlink(modelDir.UTF8String, d79Link.UTF8String) != 0) {
        if (errOut) *errOut = @"Failed creating /Library/Audio/Tunings/D79 symlink";
        return NO;
    }
    if (written == 0) {
        if (errOut) *errOut = [NSString stringWithFormat:@"No %@* tunings found under %@", srcPrefix, baseDir];
        return NO;
    }
    return YES;
}

static BOOL patch_a10_d101_camera_plists(NSString **errOut) {
    NSArray<NSString *> *paths = @[
        @"/System/Library/PrivateFrameworks/CMCapture.framework/D101/AVCaptureSession.plist",
        @"/System/Library/PrivateFrameworks/CMCapture.framework/J171/AVCaptureSession.plist",
        @"/System/Library/PrivateFrameworks/CMCapture.framework/J172/AVCaptureSession.plist"
    ];
    BOOL anyPatched = NO;
    for (NSString *p in paths) {
        if (access(p.UTF8String, R_OK) != 0) continue;
        NSMutableDictionary *d = read_plist_dict(p);
        if (!d) continue;
        NSArray *origDevs = [d[@"AVCaptureDevices"] isKindOfClass:[NSArray class]] ? d[@"AVCaptureDevices"] : nil;
        if (!origDevs) continue;
        NSMutableArray *newDevs = [NSMutableArray arrayWithCapacity:origDevs.count];
        BOOL changed = NO;
        for (id item in origDevs) {
            if (![item isKindOfClass:[NSDictionary class]]) {
                [newDevs addObject:item];
                continue;
            }
            NSMutableDictionary *dev = [item mutableCopy];
            NSString *uname = [dev[@"uniqueName"] isKindOfClass:[NSString class]] ? dev[@"uniqueName"] : @"";
            if ([uname isEqualToString:@"Back Camera"] || [uname isEqualToString:@"Front Camera"]) {
                if (![dev[@"stillImageNoiseReductionAndFusionScheme"] isEqual:@2]) {
                    dev[@"stillImageNoiseReductionAndFusionScheme"] = @2;
                    changed = YES;
                }
                if (dev[@"StereoFusionSupported"] != nil) {
                    [dev removeObjectForKey:@"StereoFusionSupported"];
                    changed = YES;
                }
                NSArray *keysCopy = [dev allKeys];
                for (id k in keysCopy) {
                    if ([k isKindOfClass:[NSString class]] && [(NSString *)k hasPrefix:@"VideoStabilizationTypeOverride"]) {
                        [dev removeObjectForKey:k];
                        changed = YES;
                    }
                }
                if ([uname isEqualToString:@"Back Camera"]) {
                    id tnr = dev[@"needsPhotoTNR"];
                    if (!tnr || [tnr boolValue]) {
                        dev[@"needsPhotoTNR"] = @NO;
                        changed = YES;
                    }
                }
            }
            [newDevs addObject:dev];
        }
        if (changed) {
            d[@"AVCaptureDevices"] = newDevs;
            if (!write_plist_atomic(d, p, 0, 0, 0644)) {
                if (errOut) *errOut = [NSString stringWithFormat:@"Failed writing %@", p];
                return NO;
            }
            anyPatched = YES;
        }
    }
    if (anyPatched) {
        run_killall_names(@[@"cameracaptured", @"Camera"]);
    }
    return YES;
}

static NSInteger compare_dot_versions(NSString *a, NSString *b);

static NSDictionary *read_installed_patches(void) {
    if (is_ios26_host()) {
        NSMutableDictionary *ios26Out = [NSMutableDictionary dictionary];
        NSData *d = [NSData dataWithContentsOfFile:@"/usr/local/share/yigitzra1n/patches.json"];
        if (d) {
            id obj = [NSJSONSerialization JSONObjectWithData:d options:0 error:nil];
            NSDictionary *patches = [obj isKindOfClass:[NSDictionary class]] ? obj[@"patches"] : nil;
            if ([patches isKindOfClass:[NSDictionary class]]) {
                for (NSString *k in patches) {
                    id v = patches[k];
                    if ([v isKindOfClass:[NSDictionary class]] && [v[@"version"] isKindOfClass:[NSString class]]) {
                        ios26Out[k] = v[@"version"];
                    } else if ([v isKindOfClass:[NSString class]]) {
                        ios26Out[k] = v;
                    }
                }
            }
        }
        return ios26Out;
    }
    if (is_a10_ios18_host()) {
        NSMutableDictionary *a10Out = [NSMutableDictionary dictionary];
        NSData *d = [NSData dataWithContentsOfFile:@"/usr/local/share/yigitzra1n/patches.json"];
        if (d) {
            id obj = [NSJSONSerialization JSONObjectWithData:d options:0 error:nil];
            NSDictionary *patches = [obj isKindOfClass:[NSDictionary class]] ? obj[@"patches"] : nil;
            if ([patches isKindOfClass:[NSDictionary class]]) {
                for (NSString *k in patches) {
                    id v = patches[k];
                    if ([v isKindOfClass:[NSDictionary class]] && [v[@"version"] isKindOfClass:[NSString class]]) {
                        a10Out[k] = v[@"version"];
                    } else if ([v isKindOfClass:[NSString class]]) {
                        a10Out[k] = v;
                    }
                }
            }
        }
        if (!a10Out[@"a10_tips_fix"] && access("/usr/lib/libygr_tipsmodel.dylib", F_OK) == 0 && file_contains_ascii(@"/usr/libexec/tipsd", "libygr_tipsmodel.dylib")) {
            a10Out[@"a10_tips_fix"] = @"installed";
        }
        if (!a10Out[@"a10_audio_fix"] && access("/usr/lib/libygr_audiofix.dylib", F_OK) == 0 && file_contains_ascii(@"/usr/libexec/audiomxd", "libygr_audiofix.dylib")) {
            a10Out[@"a10_audio_fix"] = @"installed";
        }
        if (!a10Out[@"a10_sensors_fix"] && access("/usr/lib/libygr_sensors.dylib", F_OK) == 0) {
            a10Out[@"a10_sensors_fix"] = @"installed";
        }
        if (!a10Out[@"a10_motion_ar_fix"] &&
            access("/var/jb/usr/lib/TweakInject/libygr_motion_ar.dylib", F_OK) == 0 &&
            access("/var/jb/usr/lib/TweakInject/libygr_motion_ar.plist", F_OK) == 0) {
            a10Out[@"a10_motion_ar_fix"] = @"1.0.0";
        }
        if (!a10Out[@"a10_sb_tweak"] && access("/usr/lib/libyigitzra1n_sb.dylib", F_OK) == 0) {
            a10Out[@"a10_sb_tweak"] = @"installed";
        }
        if (!a10Out[@"a10_gmr_launcher"] && access("/usr/local/libexec/ios16_sshd_launcher", F_OK) == 0) {
            if (file_contains_ascii(@"/usr/local/libexec/ios16_sshd_launcher", "yigitzra1n_gmr_daemon_v7_7_cleanenv")) {
                a10Out[@"a10_gmr_launcher"] = @"1.1.5";
            } else if (file_contains_ascii(@"/usr/local/libexec/ios16_sshd_launcher", "yigitzra1n_gmr_daemon_v7_6_interactive")) {
                a10Out[@"a10_gmr_launcher"] = @"1.1.4";
            } else {
                a10Out[@"a10_gmr_launcher"] = @"1.1.3";
            }
        }
        if (!a10Out[@"a10_sileo_fix"] && access("/var/jb/etc/pwd.db", R_OK) == 0 && access("/var/jb/etc/spwd.db", R_OK) == 0) {
            a10Out[@"a10_sileo_fix"] = @"installed";
        }
        if (!a10Out[@"a10_jetsam_fix"] && access("/System/Library/LaunchDaemons/com.apple.jetsamproperties.D111.plist", R_OK) == 0) {
            a10Out[@"a10_jetsam_fix"] = @"installed";
        }
        if (a10Out[@"a10_tips_fix"] &&
            (access("/usr/lib/libygr_tipsmodel.dylib", F_OK) != 0 ||
             !file_contains_ascii(@"/usr/libexec/tipsd", "libygr_tipsmodel.dylib"))) {
            [a10Out removeObjectForKey:@"a10_tips_fix"];
        }
        if (a10Out[@"a10_audio_fix"] &&
            (access("/usr/lib/libygr_audiofix.dylib", F_OK) != 0 ||
             !file_contains_ascii(@"/usr/libexec/audiomxd", "libygr_audiofix.dylib"))) {
            [a10Out removeObjectForKey:@"a10_audio_fix"];
        }
        if (a10Out[@"a10_sensors_fix"] && access("/usr/lib/libygr_sensors.dylib", F_OK) != 0) {
            [a10Out removeObjectForKey:@"a10_sensors_fix"];
        }
        if (a10Out[@"a10_motion_ar_fix"] &&
            (access("/var/jb/usr/lib/TweakInject/libygr_motion_ar.dylib", F_OK) != 0 ||
             access("/var/jb/usr/lib/TweakInject/libygr_motion_ar.plist", F_OK) != 0)) {
            [a10Out removeObjectForKey:@"a10_motion_ar_fix"];
        }
        if (a10Out[@"a10_sb_tweak"] && access("/usr/lib/libyigitzra1n_sb.dylib", F_OK) != 0) {
            [a10Out removeObjectForKey:@"a10_sb_tweak"];
        }
        if (a10Out[@"a10_gmr_launcher"] && access("/usr/local/libexec/ios16_sshd_launcher", F_OK) != 0) {
            [a10Out removeObjectForKey:@"a10_gmr_launcher"];
        }
        if (a10Out[@"a10_sileo_fix"] &&
            access(JB_REMOVED_MARKER, F_OK) != 0 &&
            (access("/var/jb/etc/pwd.db", R_OK) != 0 ||
             access("/var/jb/etc/spwd.db", R_OK) != 0)) {
            [a10Out removeObjectForKey:@"a10_sileo_fix"];
        }
        if (a10Out[@"a10_jetsam_fix"] &&
            access("/System/Library/LaunchDaemons/com.apple.jetsamproperties.D111.plist", R_OK) != 0) {
            [a10Out removeObjectForKey:@"a10_jetsam_fix"];
        }
        if (a10_d101_camera_needs_fix()) {
            [a10Out removeObjectForKey:@"a10_d101_camera_fix"];
        } else if (!a10Out[@"a10_d101_camera_fix"]) {
            a10Out[@"a10_d101_camera_fix"] = @"1.0.2";
        }
        NSArray<NSString *> *legacyN71Ids = @[
            @"sn2400_charger", @"sshd_launcher", @"sb_tweak", @"photos_poster_fix",
            @"posterboard_alpha_fix",
            @"notes_fix", @"thermal_relief", @"sileo_dpkg_krw0", @"bbvoice_fix",
            @"vp_audio_fix", @"siri_mic_fix", @"jetsam_stability", @"webinspectord_fix",
            @"newterm_login_fix", @"sudo_bridge", @"pmu_kernel_dt",
            @"health_support", @"camera_orientation_fix", @"usb_charger_dt_fix"
        ];
        for (NSString *pid in legacyN71Ids) {
            a10Out[pid] = @"99.0.0";
        }
        return a10Out;
    }
    NSMutableDictionary *out = [NSMutableDictionary dictionary];
    NSData *d = [NSData dataWithContentsOfFile:@"/usr/local/share/yigitzra1n/patches.json"];
    if (d) {
        id obj = [NSJSONSerialization JSONObjectWithData:d options:0 error:nil];
        NSDictionary *patches = [obj isKindOfClass:[NSDictionary class]] ? obj[@"patches"] : nil;
        if ([patches isKindOfClass:[NSDictionary class]]) {
            for (NSString *k in patches) {
                id v = patches[k];
                if ([v isKindOfClass:[NSDictionary class]] && [v[@"version"] isKindOfClass:[NSString class]]) {
                    out[k] = v[@"version"];
                } else if ([v isKindOfClass:[NSString class]]) {
                    out[k] = v;
                }
            }
        }
    }
    if (!out[@"bbvoice_fix"] &&
        access("/usr/lib/libn71m_bbvoice.dylib", F_OK) == 0 &&
        file_contains_ascii(@"/System/Library/Frameworks/CoreTelephony.framework/Support/CommCenter", "libn71m_bbvoice.dylib")) {
        out[@"bbvoice_fix"] = @"installed";
    }
    if (!out[@"vp_audio_fix"] &&
        access("/usr/lib/libn71m_vpfix.dylib", F_OK) == 0 &&
        file_contains_ascii(@"/usr/sbin/mediaserverd", "libn71m_vpfix.dylib") &&
        check_vpv4_d20_tunings_exist()) {
        out[@"vp_audio_fix"] = @"installed";
    }
    if (!out[@"siri_mic_fix"] && check_virtualaudio_vspd_patched()) {
        out[@"siri_mic_fix"] = @"installed";
    }
    if (!out[@"jetsam_stability"] && check_jetsam_stability_applied()) {
        out[@"jetsam_stability"] = @"installed";
    }
    if (!out[@"sb_tweak"] && access("/usr/lib/libyigitzra1n_sb.dylib", F_OK) == 0) {
        out[@"sb_tweak"] = @"installed";
    }
    if (!out[@"sn2400_charger"] && access("/usr/local/libexec/sn2400_charger_daemon", X_OK) == 0) {
        out[@"sn2400_charger"] = @"installed";
    }
    if (!out[@"sshd_launcher"] && access("/usr/local/libexec/ios16_sshd_launcher", X_OK) == 0) {
        out[@"sshd_launcher"] = @"installed";
    }
    extern BOOL check_usb_charger_dt_active(void);
    if (!out[@"usb_charger_dt_fix"] && check_usb_charger_dt_active()) {
        out[@"usb_charger_dt_fix"] = @"1.0.0";
    }
    // Verify on-disk state for binary-patched v4.0 items so a stale patches.json
    // written by an older helper cannot mask unapplied patches.
    if (out[@"bbvoice_fix"] &&
        (access("/usr/lib/libn71m_bbvoice.dylib", F_OK) != 0 ||
         !file_contains_ascii(@"/System/Library/Frameworks/CoreTelephony.framework/Support/CommCenter", "libn71m_bbvoice.dylib"))) {
        [out removeObjectForKey:@"bbvoice_fix"];
    }
    if (out[@"vp_audio_fix"] &&
        (access("/usr/lib/libn71m_vpfix.dylib", F_OK) != 0 ||
         !file_contains_ascii(@"/usr/sbin/mediaserverd", "libn71m_vpfix.dylib") ||
         !check_vpv4_d20_tunings_exist())) {
        [out removeObjectForKey:@"vp_audio_fix"];
    }
    if (out[@"siri_mic_fix"] && !check_virtualaudio_vspd_patched()) {
        [out removeObjectForKey:@"siri_mic_fix"];
    }
    if (out[@"jetsam_stability"] && !check_jetsam_stability_applied()) {
        [out removeObjectForKey:@"jetsam_stability"];
    }
    if (out[@"webinspectord_fix"] && !check_webinspectord_disabled()) {
        [out removeObjectForKey:@"webinspectord_fix"];
    }
    if (out[@"sshd_launcher"] &&
        compare_dot_versions(out[@"sshd_launcher"], @"7.3") >= 0 &&
        access("/var/jb/etc/apt", F_OK) == 0 &&
        access("/var/jb/etc/apt/apt.conf.d/99yigitzra1n", F_OK) != 0) {
        [out removeObjectForKey:@"sshd_launcher"];
    }
    return out;
}

static BOOL is_jb_stash_ready(void) {
    return (access(JB_VAR_STASH_DIR "/var_jb", F_OK) == 0) ||
           (access(JB_ROOT_STASH_DIR "/procursus", F_OK) == 0) ||
           (access(JB_ROOT_STASH_DIR "/Sileo.app", F_OK) == 0) ||
           (access(JB_ROOT_STASH_DIR "/sys_com.openssh.sshd.plist", F_OK) == 0) ||
           (access(JB_ROOT_STASH_DIR "/lib_com.openssh.sshd.plist", F_OK) == 0) ||
           (access(JB_ROOT_STASH_DIR "/99_ygr_sshd.sh", F_OK) == 0);
}

static NSDictionary *read_ssh_security_status(void) {
    BOOL isA10 = is_a10_host();
    BOOL wifiEnabled = NO;
    BOOL isKeyOnly = isA10;
    if (isA10) {
        wifiEnabled = YES;
    } else {
        NSString *cfg = [NSString stringWithContentsOfFile:@"/var/jb/etc/ssh/sshd_config_ios16"
                                                  encoding:NSUTF8StringEncoding
                                                     error:nil];
        if (cfg.length > 0) {
            BOOL sawListen = NO;
            for (NSString *rawLine in [cfg componentsSeparatedByCharactersInSet:[NSCharacterSet newlineCharacterSet]]) {
                NSString *line = [rawLine stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]];
                if (line.length == 0 || [line hasPrefix:@"#"]) continue;
                NSRange r = [line rangeOfString:@"ListenAddress" options:(NSCaseInsensitiveSearch | NSAnchoredSearch)];
                if (r.location != NSNotFound) {
                    sawListen = YES;
                    NSString *val = [[line substringFromIndex:r.length] stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceCharacterSet]];
                    if ([val isEqualToString:@"0.0.0.0"] || [val isEqualToString:@"::"] || [val isEqualToString:@"[::]"]) {
                        wifiEnabled = YES;
                    }
                }
            }
            if (!sawListen) wifiEnabled = YES;
        }
    }
    NSDictionary *sysVer = read_system_version_plist() ?: @{};
    NSString *sysIosVer = [sysVer[@"ProductVersion"] isKindOfClass:[NSString class]] ? sysVer[@"ProductVersion"] : @"";
    BOOL isIos26 = (sysIosVer.integerValue >= 26);
    int sshPort = isIos26 ? 4444 : (isA10 ? 2222 : 22);
    int defRc = ygr_sudo_verify_root_password("alpine");
    return @{
        @"wifi_enabled": wifiEnabled ? @YES : @NO,
        @"default_root_password": (defRc == 1) ? @YES : @NO,
        @"is_key_only": isIos26 ? @NO : (isKeyOnly ? @YES : @NO),
        @"port": @(sshPort)
    };
}

static BOOL yg_is_23h250(void) {
    NSDictionary *system = read_system_version_plist();
    NSString *ver = [system[@"ProductVersion"] isKindOfClass:[NSString class]] ? system[@"ProductVersion"] : @"";
    return [system[@"ProductBuildVersion"] isEqual:@"23H250"] || ver.integerValue >= 26;
}

static NSString *yg_perf_board(void) {
    NSDictionary *system = read_system_version_plist();
    NSString *build = [system[@"ProductBuildVersion"] isKindOfClass:[NSString class]] ? system[@"ProductBuildVersion"] : @"";
    NSString *ver = [system[@"ProductVersion"] isKindOfClass:[NSString class]] ? system[@"ProductVersion"] : @"";
    BOOL supportedOs = [build isEqual:@"23H250"] || [build isEqual:@"22H390"] ||
                       [build hasPrefix:@"22H"] || [build hasPrefix:@"23H"] || ver.integerValue >= 18;
    if (!supportedOs) return nil;
    NSString *board = read_sysctl_string("hw.model").lowercaseString;
    return [@[@"d111ap", @"d11ap", @"d101ap", @"d10ap"] containsObject:board] ? board : nil;
}

static BOOL yg_sync_single_disabled_plist(NSString *disabledPath, NSString *ownedPath,
                                          NSArray<NSString *> *wantDisabled, BOOL restoringStock) {
    NSString *backupPath = [disabledPath stringByAppendingString:@".ygr.orig"];

    NSData *liveData = [NSData dataWithContentsOfFile:disabledPath];
    NSMutableDictionary *dict = nil;
    if (liveData) {
        id parsed = [NSPropertyListSerialization propertyListWithData:liveData
                                                              options:NSPropertyListMutableContainers
                                                               format:NULL
                                                                error:NULL];
        if (![parsed isKindOfClass:NSMutableDictionary.class]) return NO;
        dict = parsed;
        if (access(backupPath.fileSystemRepresentation, F_OK) != 0) {
            if (![liveData writeToFile:backupPath options:NSDataWritingWithoutOverwriting error:NULL]) {
                return NO;
            }
        }
    } else {
        dict = [NSMutableDictionary dictionary];
    }

    NSData *prevOwnedData = [NSData dataWithContentsOfFile:ownedPath];
    NSArray *prevOwned = nil;
    if (prevOwnedData) {
        id j = [NSJSONSerialization JSONObjectWithData:prevOwnedData options:0 error:NULL];
        if ([j isKindOfClass:NSArray.class]) prevOwned = j;
    }
    NSSet<NSString *> *prevOwnedSet = prevOwned ? [NSSet setWithArray:prevOwned] : [NSSet set];
    NSSet<NSString *> *wantSet = restoringStock ? [NSSet set] : [NSSet setWithArray:(wantDisabled ?: @[])];

    // Remove only labels previously added by yigitzra1n that are no longer desired.
    for (NSString *lbl in prevOwnedSet) {
        if (![wantSet containsObject:lbl]) {
            [dict removeObjectForKey:lbl];
        }
    }

    // Track keys that yigitzra1n owns (never claim pre-existing Apple entries).
    NSMutableArray<NSString *> *newOwned = [NSMutableArray array];
    for (NSString *lbl in wantSet) {
        if ([prevOwnedSet containsObject:lbl]) {
            dict[lbl] = @YES;
            [newOwned addObject:lbl];
        } else if (dict[lbl] == nil) {
            dict[lbl] = @YES;
            [newOwned addObject:lbl];
        }
    }
    [newOwned sortUsingSelector:@selector(compare:)];

    NSData *xmlOut = [NSPropertyListSerialization dataWithPropertyList:dict
                                                              format:NSPropertyListXMLFormat_v1_0
                                                             options:0
                                                               error:NULL];
    if (!xmlOut) return NO;
    if (!write_data_atomic_fsync(xmlOut, disabledPath, 0, 0, 0644)) return NO;

    NSData *ownedOut = [NSJSONSerialization dataWithJSONObject:newOwned options:NSJSONWritingSortedKeys error:NULL];
    if (!ownedOut) return NO;
    return write_data_atomic_fsync(ownedOut, ownedPath, 0, 0, 0644);
}

static BOOL yg_sync_launchd_disabled_plist(NSArray<NSString *> *wantDisabled, BOOL restoringStock) {
    BOOL sysOk = yg_sync_single_disabled_plist(
        @"/var/db/com.apple.xpc.launchd/disabled.plist",
        @"/usr/local/share/yigitzra1n/perf_launchd_owned.json",
        wantDisabled,
        restoringStock
    );
    BOOL userOk = yg_sync_single_disabled_plist(
        @"/var/db/com.apple.xpc.launchd/disabled.501.plist",
        @"/usr/local/share/yigitzra1n/perf_launchd_501_owned.json",
        wantDisabled,
        restoringStock
    );
    return sysOk && userOk;
}

static NSString *yg_set_performance(NSString *profile, BOOL blur) {
    NSString *board = yg_perf_board();
    if (!board) return @"A10 Performance Boost requires a supported iOS 18.7.12 or iOS 26.7.5 A10 board.";
    NSString *folder = @"/System/Library/LaunchDaemons";
    int fd = open(folder.fileSystemRepresentation, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (fd < 0 || flock(fd, LOCK_EX | LOCK_NB) != 0) {
        if (fd >= 0) close(fd);
        return @"I cannot lock the A10 settings. Try again.";
    }
    BOOL readOnly = access(folder.fileSystemRepresentation, W_OK) != 0;
    if (readOnly) ensure_rootfs_rw();
    NSString *error = yg_perf_transaction(folder, @YG_PERF_PATH, board, profile, blur,
        ^BOOL(NSData *data, NSString *path) {
            return write_data_atomic_fsync(data, path, 0, 0, 0644);
        });
    if (readOnly) ensure_rootfs_ro();
    close(fd);
    if (!error) {
        NSDictionary *state = yg_perf_state(@YG_PERF_PATH);
        NSArray *disabled = [state[@"disabled_labels"] isKindOfClass:NSArray.class]
            ? state[@"disabled_labels"]
            : ([state[@"disabled_daemons"] isKindOfClass:NSArray.class] ? state[@"disabled_daemons"] : @[]);
        if (!yg_sync_launchd_disabled_plist(disabled, [profile isEqual:@"stock"])) {
            return @"Updated LaunchDaemons, but failed to sync launchd disabled.plist.";
        }
        notify_post(YG_PERF_NOTIFICATION);
    }
    return error;
}

static BOOL yg_save_cc_settings(BOOL island, BOOL gestures, BOOL reset) {
    if (!yg_is_23h250() || !yg_perf_board()) return YES;
    NSMutableDictionary *app = read_plist_dict(@YG_APP_PREFS_PATH);
    if (!app && access(YG_APP_PREFS_PATH, F_OK) == 0) return NO;
    if (!app) app = [NSMutableDictionary dictionary];
    if (reset) {
        [app removeObjectsForKeys:@[@"dynamic_island_enabled", @"x_gestures"]];
    } else {
        app[@"dynamic_island_enabled"] = @(island);
        app[@"x_gestures"] = @(gestures);
    }
    return write_plist_atomic(app, @YG_APP_PREFS_PATH, 501, 501, 0644);
}

static BOOL yg_ensure_a10_appstore_daemons_restored(void) {
    if (!yg_perf_board()) return NO;
    NSString *bootUuid = read_sysctl_string("kern.bootsessionuuid");
    NSString *markerPath = @"/usr/local/share/yigitzra1n/.appstore_reboot_uuid";
    NSDictionary *pstate = (access(YG_PERF_PATH, F_OK) == 0) ? yg_perf_state(@YG_PERF_PATH) : nil;
    NSString *prof = [pstate[@"profile"] isKindOfClass:NSString.class] ? pstate[@"profile"] : @"stock";
    NSArray *disabled = [pstate[@"disabled_daemons"] isKindOfClass:NSArray.class] ? pstate[@"disabled_daemons"] : @[];
    BOOL needsFix = [disabled containsObject:@"com.apple.adid"] || [disabled containsObject:@"com.apple.amsengagementd"];
    if (!needsFix) {
        for (NSString *p in @[@"/System/Library/LaunchDaemons/com.apple.adid.plist",
                              @"/System/Library/LaunchDaemons/com.apple.amsengagementd.plist"]) {
            NSDictionary *pl = read_plist_dict(p);
            if ([pl[@"Disabled"] boolValue]) {
                needsFix = YES;
                break;
            }
        }
    }
    if (needsFix) {
        if ([@"balanced" isEqual:prof] || [@"ultra" isEqual:prof]) {
            (void)yg_set_performance(prof, [pstate[@"reduced_blur"] boolValue]);
        } else {
            for (NSString *p in @[@"/System/Library/LaunchDaemons/com.apple.adid.plist",
                                  @"/System/Library/LaunchDaemons/com.apple.amsengagementd.plist"]) {
                NSMutableDictionary *pl = read_plist_dict(p);
                if (pl && [pl[@"Disabled"] boolValue]) {
                    [pl removeObjectForKey:@"Disabled"];
                    (void)write_plist_atomic(pl, p, 0, 0, 0644);
                }
            }
            for (NSString *dp in @[@"/var/db/com.apple.xpc.launchd/disabled.plist",
                                   @"/var/db/com.apple.xpc.launchd/disabled.501.plist"]) {
                NSMutableDictionary *d = read_plist_dict(dp);
                if (d && (d[@"com.apple.adid"] || d[@"com.apple.amsengagementd"])) {
                    [d removeObjectForKey:@"com.apple.adid"];
                    [d removeObjectForKey:@"com.apple.amsengagementd"];
                    (void)write_plist_atomic(d, dp, 0, 0, 0644);
                }
            }
        }
        if (bootUuid.length) {
            NSData *bd = [bootUuid dataUsingEncoding:NSUTF8StringEncoding];
            (void)write_data_atomic_fsync(bd, markerPath, 0, 0, 0644);
        }
        return YES;
    }
    if (access(markerPath.fileSystemRepresentation, F_OK) == 0) {
        NSString *saved = [[NSString stringWithContentsOfFile:markerPath encoding:NSUTF8StringEncoding error:nil]
                           stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]];
        if (bootUuid.length && [saved isEqualToString:bootUuid]) {
            return YES;
        }
        unlink(markerPath.fileSystemRepresentation);
    }
    return NO;
}

static int cmd_status(void) {
    NSDictionary *performance = yg_perf_state(@YG_PERF_PATH);
    NSDictionary *appPrefs = yg_perf_board() ? read_plist_dict(@YG_APP_PREFS_PATH) : nil;
    NSString *mgPath = resolve_mg_plist_path();
    NSString *bakPath = resolve_mg_backup_path();
    NSDictionary *mg = read_plist_dict(mgPath) ?: @{};
    NSDictionary *origMg = read_plist_dict(bakPath) ?: mg;
    NSDictionary *ce = mg[@"CacheExtra"] ?: @{};
    NSDictionary *origCe = origMg[@"CacheExtra"] ?: @{};
    NSDictionary *art = ce[@"oPeik/9e8lQWMszEjbPzng"] ?: @{};
    NSDictionary *origArt = origCe[@"oPeik/9e8lQWMszEjbPzng"] ?: @{};

    NSInteger subType = [art[@"ArtworkDeviceSubType"] integerValue];
    NSInteger diSubtype = is_di_subtype(subType) ? subType : 0;

    NSDictionary *sbP = read_plist_dict(@SB_PLIST_PATH) ?: @{};
    NSDictionary *gpP = read_plist_dict(@GP_PLIST_PATH) ?: @{};
    NSDictionary *bbP = read_plist_dict(@BB_PLIST_PATH) ?: @{};
    NSDictionary *otaP = read_plist_dict(@OTA_PLIST_PATH);
    NSDictionary *fnP = read_plist_dict(@FOOTNOTE_PATH) ?: @{};
    NSDictionary *ygSbP = read_plist_dict(@YG_SB_PREFS_PATH) ?: @{};

    NSArray *fam = [ce[@"9MZ5AdH43csAUajl/dU+IQ"] isKindOfClass:[NSArray class]] ? ce[@"9MZ5AdH43csAUajl/dU+IQ"] : @[];
    BOOL ipadApps = [fam containsObject:@2];

    BOOL disableShutter = ([ce[@"h63QSdBCiT/z0WU6rdQv6Q"] isEqual:@"US"] &&
                           [ce[@"zHeENZu+wbg7PUprwNwBWg"] isEqual:@"LL/A"] &&
                           ![origCe[@"h63QSdBCiT/z0WU6rdQv6Q"] isEqual:@"US"]);

    BOOL disableOta = (otaP && [otaP[@"MobileAssetSUAllowOSVersionChange"] isEqual:@NO]);
    BOOL diActive = is_di_subtype(diSubtype);
    NSString *sbStyle = (diActive && [ygSbP[@"status_bar_style"] isKindOfClass:[NSString class]]) ? ygSbP[@"status_bar_style"] : @"";
    if (![sbStyle isEqualToString:@"dynamic_split"]) sbStyle = @"";

    NSDictionary *tweaks = @{
        @"dynamic_island_subtype": @(diSubtype),
        @"di_in_screenshots": @([sbP[@"SBAlwaysShowSystemApertureInSnapshots"] boolValue]),
        @"fix_di_corners": (diActive && [ygSbP[@"fix_di_corners"] boolValue]) ? @YES : @NO,
        @"compact_di": (diActive && [ygSbP[@"compact_di"] boolValue]) ? @YES : @NO,
        @"home_safe_area": (diActive && [ygSbP[@"home_safe_area"] boolValue]) ? @YES : @NO,
        @"status_bar_style": sbStyle,
        @"x_gestures": @([(appPrefs[@"x_gestures"] ?: ygSbP[@"x_gestures"]) boolValue]),
        @"tap_to_wake": @([ce[@"yZf3GTRMGTuwSV/lD7Cagw"] boolValue]),
        @"always_on_display": @([ce[@"j8/Omm6s1lsmTDFsXjsBfA"] boolValue]),
        @"charge_limit": @([ce[@"37NVydb//GP/GrhuTN+exg"] boolValue]),
        @"boot_chime": @([ce[@"QHxt+hGLaBPbQJbXiUJX3w"] boolValue]),
        @"action_button": @([ce[@"cT44WE1EohiwRzhsZ8xEsw"] boolValue]),
        @"stage_manager": @([ce[@"qeaj75wk3HF4DwQ8qbIi7g"] boolValue]),
        @"ipad_apps": @(ipadApps),
        @"disable_shutter": @(disableShutter),
        @"model_name": art[@"ArtworkDeviceProductDescription"] ?: default_host_model_name(),
        @"orig_model_name": origArt[@"ArtworkDeviceProductDescription"] ?: default_host_model_name(),
        @"lockscreen_footnote": fnP[@"LockScreenFootnote"] ?: @"",
        @"dont_lock_after_respring": @([sbP[@"SBDontLockAfterCrash"] boolValue]),
        @"dont_dim_on_ac": @([sbP[@"SBDontDimOrLockOnAC"] boolValue]),
        @"hide_low_power_alerts": @([sbP[@"SBHideLowPowerAlerts"] boolValue]),
        @"never_breadcrumb": @([sbP[@"SBNeverBreadcrumb"] boolValue]),
        @"show_build_number": @([gpP[@"UIStatusBarShowBuildVersion"] boolValue]),
        @"disable_seconds_hand": @([gpP[@"SBDisableClockIconSecondsHand"] boolValue]),
        @"metal_hud": @([gpP[@"MetalForceHudEnabled"] boolValue]),
        @"visualize_touches": @([bbP[@"BKDigitizerVisualizeTouches"] boolValue]),
        @"hide_respring_logo": @([bbP[@"BKHideAppleLogoOnLaunch"] boolValue]),
        @"disable_ota": @(disableOta),
        @"disable_thermal_throttling": @(read_thermal_throttling_disabled()),
        @"show_real_carrier": ((ygSbP[@"show_real_carrier"] != nil) ? ([ygSbP[@"show_real_carrier"] boolValue] ? @YES : @NO) : @NO)
    };

    BOOL needsAppStoreReboot = yg_ensure_a10_appstore_daemons_restored();
    performance = yg_perf_state(@YG_PERF_PATH);
    BOOL hasSim = read_has_sim();

    NSDictionary *sysVer = read_system_version_plist() ?: @{};
    NSString *sysMachine = read_sysctl_string("hw.machine");
    NSString *sysModel = read_sysctl_string("hw.model");
    NSString *defaultBoard = sysModel.length ? sysModel : @"N71mAP";
    NSString *defaultProduct = sysMachine.length ? sysMachine : @"iPhone8,1";
    NSString *defaultIos = [sysVer[@"ProductVersion"] isKindOfClass:[NSString class]] ? sysVer[@"ProductVersion"] : @"16.7.16";
    NSString *defaultBuild = [sysVer[@"ProductBuildVersion"] isKindOfClass:[NSString class]] ? sysVer[@"ProductBuildVersion"] : @"20H392";

    NSString *devCid = derive_device_client_id(origMg);
    NSString *forumTok = read_forum_token_for_cid(devCid) ?: @"";

    NSDictionary *res = @{
        @"ok": @YES,
        @"root_ok": (geteuid() == 0) ? @YES : @NO,
        @"board": ce[@"oYicEKzVTz4/CxxE05pEgQ"] ?: defaultBoard,
        @"product_type": ce[@"0+nc/Udy4WNG8S+Q7a/s1A"] ?: defaultProduct,
        @"ios_version": ce[@"qNNddlUK+B/YlooNoymwgA"] ?: defaultIos,
        @"build_version": ce[@"mZfUC7qo4pURNhyMHZ62RQ"] ?: defaultBuild,
        @"pmu_active": @(check_pmu_active()),
        @"has_gestalt_backup": @([[NSFileManager defaultManager] fileExistsAtPath:bakPath]),
        @"device_client_id": devCid,
        @"forum_device_token": forumTok,
        @"tweaks": tweaks,
        @"a10_supported": @(yg_perf_board() != nil),
        @"a10_profile": performance[@"profile"] ?: @"stock",
        @"a10_reduced_blur": @([performance[@"reduced_blur"] boolValue]),
        @"needs_appstore_reboot": @(needsAppStoreReboot),
        @"posterboard": read_posterboard_status(),
        @"installed_patches": read_installed_patches(),
        @"telemetry": read_hardware_telemetry(),
        @"has_sim": hasSim ? @YES : @NO,
        @"jb_removed": (access(JB_REMOVED_MARKER, F_OK) == 0) ? @YES : @NO,
        @"jb_present": (access("/var/jb", F_OK) == 0) ? @YES : @NO,
        @"binpack_present": (access("/cores/binpack", F_OK) == 0) ? @YES : @NO,
        @"sileo_present": ((access("/Applications/Sileo.app", F_OK) == 0) || (access("/var/jb/Applications/Sileo.app", F_OK) == 0)) ? @YES : @NO,
        @"jb_stash_ready": @(is_jb_stash_ready()),
        @"ssh": read_ssh_security_status()
    };
    print_json(res);
    return 0;
}

static void set_or_remove_bool(NSMutableDictionary *d, NSString *k, BOOL val) {
    if (val) d[k] = @YES;
    else [d removeObjectForKey:k];
}

static BOOL save_tweaks(NSDictionary *cfg) {
    NSData *data = [NSJSONSerialization dataWithJSONObject:cfg options:0 error:nil];
    return data && write_data_atomic_fsync(data, @YG_SAVED_TWEAKS_PATH, 501, 501, 0644);
}

static NSDictionary *load_stock_tweaks(void) {
    NSData *raw = [NSData dataWithContentsOfFile:@YG_SAVED_TWEAKS_PATH];
    if (!raw) return nil;
    NSDictionary *cfg = [NSJSONSerialization JSONObjectWithData:raw options:0 error:nil];
    if (![cfg isKindOfClass:[NSDictionary class]]) return nil;
    return cfg;
}

static NSString *sha256_file_hex(NSString *path);
static BOOL save_installed_patches_updates(NSDictionary<NSString *, NSString *> *updates,
                                           NSDictionary<NSString *, NSDictionary *> *metaById,
                                           NSString *toolVer);
static int native_kill_by_name(NSArray<NSString *> *names, int sig);

static BOOL sync_embedded_sb_dylib_if_needed(NSString *appDir) {
    NSString *baseDir = appDir.length ? appDir : @"/Applications/yigitzra1n.app";
    NSString *src = [baseDir stringByAppendingPathComponent:@"libyigitzra1n_sb.dylib"];
    NSFileManager *fm = [NSFileManager defaultManager];
    if (![fm fileExistsAtPath:src]) return NO;

    NSString *dst = @"/usr/lib/libyigitzra1n_sb.dylib";
    NSString *srcSha = sha256_file_hex(src);
    if (!srcSha.length) return NO;
    NSString *dstSha = [fm fileExistsAtPath:dst] ? sha256_file_hex(dst) : nil;
    if (dstSha && [dstSha isEqualToString:srcSha]) {
        NSDictionary *info = read_plist_dict([baseDir stringByAppendingPathComponent:@"Info.plist"]);
        NSString *appVer = [info[@"CFBundleShortVersionString"] isKindOfClass:[NSString class]]
            ? info[@"CFBundleShortVersionString"]
            : @"";
        if (appVer.length > 0 && !is_ios26_host()) {
            NSString *patchId = is_a10_ios18_host() ? @"a10_sb_tweak" : @"sb_tweak";
            NSDictionary *cur = read_installed_patches();
            NSString *curVer = [cur[patchId] isKindOfClass:[NSString class]] ? cur[patchId] : @"";
            if (![curVer isEqualToString:appVer]) {
                (void)save_installed_patches_updates(@{ patchId: appVer }, @{}, appVer);
            }
        }
        return NO;
    }

    ensure_rootfs_rw();
    NSString *tmp = [dst stringByAppendingString:@".ygnew"];
    [fm removeItemAtPath:tmp error:nil];
    if (![fm copyItemAtPath:src toPath:tmp error:nil]) {
        return NO;
    }
    chown(tmp.UTF8String, 0, 0);
    chmod(tmp.UTF8String, 0755);
    if (rename(tmp.UTF8String, dst.UTF8String) != 0) {
        [fm removeItemAtPath:tmp error:nil];
        return NO;
    }

    NSDictionary *info = read_plist_dict([baseDir stringByAppendingPathComponent:@"Info.plist"]);
    NSString *appVer = [info[@"CFBundleShortVersionString"] isKindOfClass:[NSString class]]
        ? info[@"CFBundleShortVersionString"]
        : @"";
    if (appVer.length > 0 && !is_ios26_host()) {
        NSString *patchId = is_a10_ios18_host() ? @"a10_sb_tweak" : @"sb_tweak";
        (void)save_installed_patches_updates(@{ patchId: appVer }, @{}, appVer);
    }
    return YES;
}

static BOOL apply_tweaks_dict(NSDictionary *cfg, BOOL saveState, NSString **errOut) {
    NSString *bakErr = nil;
    if (!ensure_mg_backup(&bakErr)) {
        if (errOut) *errOut = bakErr ?: @"Failed to create MobileGestalt backup";
        return NO;
    }

    NSString *mgPath = resolve_mg_plist_path();
    NSString *bakPath = resolve_mg_backup_path();
    NSMutableDictionary *mg = read_plist_dict(mgPath);
    NSDictionary *origMg = read_plist_dict(bakPath);
    if (!mg || !origMg) {
        if (errOut) *errOut = @"Cannot load MobileGestalt.plist";
        return NO;
    }

    NSMutableDictionary *ce = [mg[@"CacheExtra"] mutableCopy] ?: [NSMutableDictionary dictionary];
    NSDictionary *origCe = origMg[@"CacheExtra"] ?: @{};
    NSMutableDictionary *art = [ce[@"oPeik/9e8lQWMszEjbPzng"] mutableCopy] ?: [NSMutableDictionary dictionary];
    NSDictionary *origArt = origCe[@"oPeik/9e8lQWMszEjbPzng"] ?: @{};

    BOOL isA10 = is_a10_host();
    NSInteger diSubtype = [cfg[@"dynamic_island_subtype"] integerValue];
    BOOL diActive = is_di_subtype(diSubtype);
    if (diActive) {
        art[@"ArtworkDeviceSubType"] = @(diSubtype);
        if (isA10) {
            ce[@"YlEtTtHlNesRBMal1CqRaA"] = @1;
        } else {
            [ce removeObjectForKey:@"YlEtTtHlNesRBMal1CqRaA"];
        }
    } else {
        if (origArt[@"ArtworkDeviceSubType"]) art[@"ArtworkDeviceSubType"] = origArt[@"ArtworkDeviceSubType"];
        else art[@"ArtworkDeviceSubType"] = is_plus_a10_host() ? @570 : @569;
        if (origCe[@"YlEtTtHlNesRBMal1CqRaA"]) ce[@"YlEtTtHlNesRBMal1CqRaA"] = origCe[@"YlEtTtHlNesRBMal1CqRaA"];
        else [ce removeObjectForKey:@"YlEtTtHlNesRBMal1CqRaA"];
    }

    NSString *modelName = [cfg[@"model_name"] isKindOfClass:[NSString class]] ? [cfg[@"model_name"] stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]] : @"";
    if (modelName.length > 0) {
        art[@"ArtworkDeviceProductDescription"] = modelName;
    } else if (origArt[@"ArtworkDeviceProductDescription"]) {
        art[@"ArtworkDeviceProductDescription"] = origArt[@"ArtworkDeviceProductDescription"];
    }
    ce[@"oPeik/9e8lQWMszEjbPzng"] = art;

    if ([cfg[@"tap_to_wake"] boolValue]) {
        ce[@"yZf3GTRMGTuwSV/lD7Cagw"] = @1;
    } else {
        if (origCe[@"yZf3GTRMGTuwSV/lD7Cagw"]) ce[@"yZf3GTRMGTuwSV/lD7Cagw"] = origCe[@"yZf3GTRMGTuwSV/lD7Cagw"];
        else [ce removeObjectForKey:@"yZf3GTRMGTuwSV/lD7Cagw"];
    }

    BOOL aodOn = [cfg[@"always_on_display"] boolValue];
    if (aodOn) {
        ce[@"j8/Omm6s1lsmTDFsXjsBfA"] = @1;
        if (isA10) {
            ce[@"2OOJf1VhaM7NxfRok3HbWQ"] = @1;
        } else {
            [ce removeObjectForKey:@"2OOJf1VhaM7NxfRok3HbWQ"];
        }
    } else {
        if (origCe[@"j8/Omm6s1lsmTDFsXjsBfA"]) ce[@"j8/Omm6s1lsmTDFsXjsBfA"] = origCe[@"j8/Omm6s1lsmTDFsXjsBfA"];
        else [ce removeObjectForKey:@"j8/Omm6s1lsmTDFsXjsBfA"];
        if (origCe[@"2OOJf1VhaM7NxfRok3HbWQ"]) ce[@"2OOJf1VhaM7NxfRok3HbWQ"] = origCe[@"2OOJf1VhaM7NxfRok3HbWQ"];
        else [ce removeObjectForKey:@"2OOJf1VhaM7NxfRok3HbWQ"];
    }
    [ce removeObjectForKey:@"ykpu7qyhqFweVMKtxNylWA"];

    if ([cfg[@"charge_limit"] boolValue]) {
        ce[@"37NVydb//GP/GrhuTN+exg"] = @1;
    } else {
        if (origCe[@"37NVydb//GP/GrhuTN+exg"]) ce[@"37NVydb//GP/GrhuTN+exg"] = origCe[@"37NVydb//GP/GrhuTN+exg"];
        else [ce removeObjectForKey:@"37NVydb//GP/GrhuTN+exg"];
    }

    if ([cfg[@"boot_chime"] boolValue]) {
        ce[@"QHxt+hGLaBPbQJbXiUJX3w"] = @1;
    } else {
        if (origCe[@"QHxt+hGLaBPbQJbXiUJX3w"]) ce[@"QHxt+hGLaBPbQJbXiUJX3w"] = origCe[@"QHxt+hGLaBPbQJbXiUJX3w"];
        else [ce removeObjectForKey:@"QHxt+hGLaBPbQJbXiUJX3w"];
    }

    if ([cfg[@"action_button"] boolValue]) {
        ce[@"cT44WE1EohiwRzhsZ8xEsw"] = @1;
    } else {
        if (origCe[@"cT44WE1EohiwRzhsZ8xEsw"]) ce[@"cT44WE1EohiwRzhsZ8xEsw"] = origCe[@"cT44WE1EohiwRzhsZ8xEsw"];
        else [ce removeObjectForKey:@"cT44WE1EohiwRzhsZ8xEsw"];
    }

    if ([cfg[@"stage_manager"] boolValue]) {
        ce[@"qeaj75wk3HF4DwQ8qbIi7g"] = @1;
    } else {
        if (origCe[@"qeaj75wk3HF4DwQ8qbIi7g"]) ce[@"qeaj75wk3HF4DwQ8qbIi7g"] = origCe[@"qeaj75wk3HF4DwQ8qbIi7g"];
        else [ce removeObjectForKey:@"qeaj75wk3HF4DwQ8qbIi7g"];
    }

    if ([cfg[@"ipad_apps"] boolValue]) {
        ce[@"9MZ5AdH43csAUajl/dU+IQ"] = @[@1, @2];
    } else {
        if (origCe[@"9MZ5AdH43csAUajl/dU+IQ"]) ce[@"9MZ5AdH43csAUajl/dU+IQ"] = origCe[@"9MZ5AdH43csAUajl/dU+IQ"];
        else ce[@"9MZ5AdH43csAUajl/dU+IQ"] = @[@1];
    }

    if ([cfg[@"disable_shutter"] boolValue]) {
        ce[@"h63QSdBCiT/z0WU6rdQv6Q"] = @"US";
        ce[@"zHeENZu+wbg7PUprwNwBWg"] = @"LL/A";
    } else {
        if (origCe[@"h63QSdBCiT/z0WU6rdQv6Q"]) ce[@"h63QSdBCiT/z0WU6rdQv6Q"] = origCe[@"h63QSdBCiT/z0WU6rdQv6Q"];
        if (origCe[@"zHeENZu+wbg7PUprwNwBWg"]) ce[@"zHeENZu+wbg7PUprwNwBWg"] = origCe[@"zHeENZu+wbg7PUprwNwBWg"];
    }

    mg[@"CacheExtra"] = ce;
    if (!write_plist_atomic(mg, mgPath, 501, 0, 0644)) {
        if (errOut) *errOut = @"Failed to write MobileGestalt.plist";
        return NO;
    }

    NSFileManager *fm = [NSFileManager defaultManager];
    [fm removeItemAtPath:@RES_PLIST_PATH error:nil];
    [fm removeItemAtPath:@"/var/mobile/Library/Preferences/com.apple.iokit.IOMobileGraphicsFamily.plist" error:nil];

    BOOL fixDiCorners = diActive && [cfg[@"fix_di_corners"] boolValue];
    BOOL compactDi = diActive && [cfg[@"compact_di"] boolValue];
    BOOL homeSafeArea = diActive && [cfg[@"home_safe_area"] boolValue];
    BOOL xGestures = [cfg[@"x_gestures"] boolValue];
    NSString *sbStyle = (diActive && [cfg[@"status_bar_style"] isKindOfClass:[NSString class]]) ? cfg[@"status_bar_style"] : @"";
    if (![sbStyle isEqualToString:@"dynamic_split"]) sbStyle = @"";
    BOOL hasSim = read_has_sim();
    BOOL showRealCarrier = (cfg[@"show_real_carrier"] != nil) ? [cfg[@"show_real_carrier"] boolValue] : NO;
    sync_statusbar_carrier_state(hasSim, showRealCarrier);
    if (fixDiCorners || compactDi || homeSafeArea || sbStyle.length > 0 || aodOn || xGestures || cfg[@"show_real_carrier"] != nil) {
        if (!write_plist_atomic(@{
            @"dynamic_island_enabled": diActive ? @YES : @NO,
            @"fix_di_corners": fixDiCorners ? @YES : @NO,
            @"compact_di": compactDi ? @YES : @NO,
            @"home_safe_area": homeSafeArea ? @YES : @NO,
            @"status_bar_style": sbStyle,
            @"aod_lcd_fix": aodOn ? @YES : @NO,
            @"x_gestures": xGestures ? @YES : @NO,
            @"show_real_carrier": showRealCarrier ? @YES : @NO
        }, @YG_SB_PREFS_PATH, 501, 501, 0644)) {
            if (errOut) *errOut = @"Cannot save SpringBoard preferences.";
            return NO;
        }
    } else {
        [fm removeItemAtPath:@YG_SB_PREFS_PATH error:nil];
    }

    if (!yg_save_cc_settings(diActive, xGestures, NO)) {
        if (errOut) *errOut = @"Cannot save Control Center preferences.";
        return NO;
    }

    if (aodOn) {
        NSDictionary *bls = @{
            @"disableFlipbook": @YES,
            @"backlightWatchdogsDisabled": @YES
        };
        write_plist_atomic(bls, @BLS_MANAGED_PATH, 501, 501, 0644);
        write_plist_atomic(bls, @BLS_MOBILE_PATH, 501, 501, 0644);
    } else {
        [fm removeItemAtPath:@BLS_MANAGED_PATH error:nil];
        [fm removeItemAtPath:@BLS_MOBILE_PATH error:nil];
    }

    NSMutableDictionary *sbP = read_plist_dict(@SB_PLIST_PATH) ?: [NSMutableDictionary dictionary];
    set_or_remove_bool(sbP, @"SBAlwaysShowSystemApertureInSnapshots", diActive && [cfg[@"di_in_screenshots"] boolValue]);
    set_or_remove_bool(sbP, @"SBDontLockAfterCrash", [cfg[@"dont_lock_after_respring"] boolValue]);
    set_or_remove_bool(sbP, @"SBDontDimOrLockOnAC", [cfg[@"dont_dim_on_ac"] boolValue]);
    set_or_remove_bool(sbP, @"SBHideLowPowerAlerts", [cfg[@"hide_low_power_alerts"] boolValue]);
    set_or_remove_bool(sbP, @"SBNeverBreadcrumb", [cfg[@"never_breadcrumb"] boolValue]);
    if (sbP.count > 0) write_plist_atomic(sbP, @SB_PLIST_PATH, 501, 501, 0644);
    else [fm removeItemAtPath:@SB_PLIST_PATH error:nil];

    NSMutableDictionary *gpP = read_plist_dict(@GP_PLIST_PATH) ?: [NSMutableDictionary dictionary];
    set_or_remove_bool(gpP, @"UIStatusBarShowBuildVersion", [cfg[@"show_build_number"] boolValue]);
    set_or_remove_bool(gpP, @"SBDisableClockIconSecondsHand", [cfg[@"disable_seconds_hand"] boolValue]);
    set_or_remove_bool(gpP, @"MetalForceHudEnabled", [cfg[@"metal_hud"] boolValue]);
    write_plist_atomic(gpP, @GP_PLIST_PATH, 501, 501, 0644);

    NSMutableDictionary *bbP = read_plist_dict(@BB_PLIST_PATH) ?: [NSMutableDictionary dictionary];
    set_or_remove_bool(bbP, @"BKDigitizerVisualizeTouches", [cfg[@"visualize_touches"] boolValue]);
    set_or_remove_bool(bbP, @"BKHideAppleLogoOnLaunch", [cfg[@"hide_respring_logo"] boolValue]);
    if (bbP.count > 0) write_plist_atomic(bbP, @BB_PLIST_PATH, 501, 501, 0644);
    else [fm removeItemAtPath:@BB_PLIST_PATH error:nil];

    if ([cfg[@"disable_ota"] boolValue]) {
        NSDictionary *ota = @{
            @"MobileAssetServerURL-com.apple.MobileAsset.MobileSoftwareUpdate.UpdateBrain": @"https://mesu.apple.com/assets/tvOS16DeveloperSeed",
            @"MobileAssetSUAllowOSVersionChange": @NO,
            @"MobileAssetSUAllowSameVersionFullReplacement": @NO,
            @"MobileAssetServerURL-com.apple.MobileAsset.RecoveryOSUpdate": @"https://mesu.apple.com/assets/tvOS16DeveloperSeed",
            @"MobileAssetServerURL-com.apple.MobileAsset.RecoveryOSUpdateBrain": @"https://mesu.apple.com/assets/tvOS16DeveloperSeed",
            @"MobileAssetServerURL-com.apple.MobileAsset.SoftwareUpdate": @"https://mesu.apple.com/assets/tvOS16DeveloperSeed",
            @"MobileAssetAssetAudience": @"65254ac3-f331-4c19-8559-cbe22f5bc1a6"
        };
        write_plist_atomic(ota, @OTA_PLIST_PATH, 501, 501, 0644);
    } else {
        [fm removeItemAtPath:@OTA_PLIST_PATH error:nil];
    }

    NSString *footnote = [cfg[@"lockscreen_footnote"] isKindOfClass:[NSString class]] ? cfg[@"lockscreen_footnote"] : @"";
    NSMutableDictionary *fnP = read_plist_dict(@FOOTNOTE_PATH) ?: [NSMutableDictionary dictionary];
    if (footnote.length > 0) {
        fnP[@"LockScreenFootnote"] = footnote;
        write_plist_atomic(fnP, @FOOTNOTE_PATH, 501, 501, 0644);
    } else if (fnP[@"LockScreenFootnote"]) {
        [fnP removeObjectForKey:@"LockScreenFootnote"];
        write_plist_atomic(fnP, @FOOTNOTE_PATH, 501, 501, 0644);
    }

    if (cfg[@"disable_thermal_throttling"] != nil) {
        apply_thermal_throttling([cfg[@"disable_thermal_throttling"] boolValue]);
    }

    if (saveState) {
        sync_embedded_sb_dylib_if_needed(@"/Applications/yigitzra1n.app");
        if (!save_tweaks(cfg)) {
            if (errOut) *errOut = @"Cannot save tweaks";
            return NO;
        }
    }
    return YES;
}

static int cmd_apply(NSString *jsonPath) {
    NSData *raw = [NSData dataWithContentsOfFile:jsonPath];
    if (!raw) {
        print_json(@{@"ok": @NO, @"error": @"Cannot read tweaks JSON"});
        return 1;
    }
    NSDictionary *cfg = [NSJSONSerialization JSONObjectWithData:raw options:0 error:nil];
    if (![cfg isKindOfClass:[NSDictionary class]]) {
        print_json(@{@"ok": @NO, @"error": @"Invalid tweaks JSON"});
        return 1;
    }
    NSString *err = nil;
    if (!apply_tweaks_dict(cfg, YES, &err)) {
        print_json(@{@"ok": @NO, @"error": err ?: @"Apply failed"});
        return 1;
    }
    print_json(@{@"ok": @YES});
    return 0;
}

static int cmd_boot_reapply(void) {
    // Sync /var/db/com.apple.xpc.launchd/disabled.plist for pre-baked or user-selected A10 performance profiles.
    if (yg_perf_board() && access(YG_PERF_PATH, F_OK) == 0) {
        NSDictionary *pstate = yg_perf_state(@YG_PERF_PATH);
        NSString *prof = [pstate[@"profile"] isKindOfClass:NSString.class] ? pstate[@"profile"] : @"stock";
        NSArray *disabled = [pstate[@"disabled_daemons"] isKindOfClass:NSArray.class] ? pstate[@"disabled_daemons"] : @[];
        if ([@"balanced" isEqual:prof] || [@"ultra" isEqual:prof]) {
            NSDictionary *pol = yg_perf_policy();
            BOOL hasRetired = NO;
            for (NSString *lbl in disabled) {
                if (!pol[@"balanced"][lbl] && !pol[@"ultra"][lbl]) {
                    hasRetired = YES;
                    break;
                }
            }
            if (hasRetired) {
                (void)yg_set_performance(prof, [pstate[@"reduced_blur"] boolValue]);
            } else {
                (void)yg_sync_launchd_disabled_plist(disabled, NO);
            }
        }
    }
    NSDictionary *cfg = load_stock_tweaks();
    if (!cfg) {
        print_json(@{@"ok": @YES, @"reapplied": @NO});
        return 0;
    }

    NSDictionary *mg = nil;
    NSDictionary *ce = nil;
    for (int attempt = 0; attempt < 4; attempt++) {
        mg = read_plist_dict(resolve_mg_plist_path());
        ce = [mg[@"CacheExtra"] isKindOfClass:[NSDictionary class]] ? mg[@"CacheExtra"] : nil;
        if (ce.count > 0) break;
        usleep(750000);
    }
    if (ce.count == 0) {
        print_json(@{@"ok": @YES, @"reapplied": @NO, @"reason": @"mg_unavailable"});
        return 0;
    }
    NSDictionary *art = [ce[@"oPeik/9e8lQWMszEjbPzng"] isKindOfClass:[NSDictionary class]] ? ce[@"oPeik/9e8lQWMszEjbPzng"] : @{};

    NSInteger wantDi = [cfg[@"dynamic_island_subtype"] integerValue];
    if (!is_di_subtype(wantDi)) wantDi = 0;
    NSInteger curSub = [art[@"ArtworkDeviceSubType"] integerValue];
    NSInteger curDi = is_di_subtype(curSub) ? curSub : 0;

    BOOL wantAod = [cfg[@"always_on_display"] boolValue];
    BOOL curAod = [ce[@"j8/Omm6s1lsmTDFsXjsBfA"] boolValue];
    BOOL wantTtw = [cfg[@"tap_to_wake"] boolValue];
    BOOL curTtw = [ce[@"yZf3GTRMGTuwSV/lD7Cagw"] boolValue];
    BOOL wantSm = [cfg[@"stage_manager"] boolValue];
    BOOL curSm = [ce[@"qeaj75wk3HF4DwQ8qbIi7g"] boolValue];
    BOOL wantIpad = [cfg[@"ipad_apps"] boolValue];
    NSArray *fam = [ce[@"9MZ5AdH43csAUajl/dU+IQ"] isKindOfClass:[NSArray class]] ? ce[@"9MZ5AdH43csAUajl/dU+IQ"] : @[];
    BOOL curIpad = [fam containsObject:@2];
    BOOL wantCharge = [cfg[@"charge_limit"] boolValue];
    BOOL curCharge = [ce[@"37NVydb//GP/GrhuTN+exg"] boolValue];
    BOOL wantChime = [cfg[@"boot_chime"] boolValue];
    BOOL curChime = [ce[@"QHxt+hGLaBPbQJbXiUJX3w"] boolValue];
    BOOL wantAction = [cfg[@"action_button"] boolValue];
    BOOL curAction = [ce[@"cT44WE1EohiwRzhsZ8xEsw"] boolValue];

    BOOL blsOk = !wantAod || [[NSFileManager defaultManager] fileExistsAtPath:@BLS_MANAGED_PATH];
    if (wantDi == curDi && wantAod == curAod && wantTtw == curTtw && wantSm == curSm && wantIpad == curIpad &&
        wantCharge == curCharge && wantChime == curChime && wantAction == curAction && blsOk) {
        print_json(@{@"ok": @YES, @"reapplied": @NO});
        return 0;
    }

    FILE *bfp = fopen("/tmp/yigitzra1n_boot_reapply.log", "a");
    if (bfp) {
        fprintf(bfp, "reapply di=%ld/%ld aod=%d/%d ttw=%d/%d sm=%d/%d ipad=%d/%d chg=%d/%d chime=%d/%d act=%d/%d bls=%d\n",
                (long)curDi, (long)wantDi, curAod, wantAod, curTtw, wantTtw, curSm, wantSm,
                curIpad, wantIpad, curCharge, wantCharge, curChime, wantChime, curAction, wantAction, blsOk);
        fclose(bfp);
    }

    NSString *err = nil;
    if (!apply_tweaks_dict(cfg, NO, &err)) {
        print_json(@{@"ok": @NO, @"error": err ?: @"Boot reapply failed"});
        return 1;
    }
    if (is_a10_host()) {
        NSString *lctl = resolve_tool_path(@"launchctl");
        if (!lctl && access("/bin/launchctl", X_OK) == 0) lctl = @"/bin/launchctl";
        int rc = -1;
        if (lctl) rc = run_tool(lctl, @[@"kickstart", @"-k", @"user/501/com.apple.SpringBoard"]);
        if (rc != 0) {
            NSString *ka = resolve_tool_path(@"killall");
            if (ka) run_tool(ka, @[@"-TERM", @"SpringBoard"]);
        }
    } else {
        NSString *ka = resolve_tool_path(@"killall");
        if (ka) {
            run_tool(ka, @[@"-9", @"cfprefsd", @"backboardd", @"SpringBoard"]);
        } else {
            native_kill_by_name(@[@"cfprefsd", @"backboardd", @"SpringBoard"], SIGKILL);
        }
    }
    print_json(@{@"ok": @YES, @"reapplied": @YES});
    return 0;
}

static int cmd_reset_all(void) {
    if (yg_perf_board() && access(YG_PERF_PATH, F_OK) == 0) {
        NSString *error = yg_set_performance(@"stock", NO);
        if (error) {
            print_json(@{@"ok": @NO, @"error": error});
            return 1;
        }
    }
    if (!yg_save_cc_settings(NO, NO, YES)) {
        print_json(@{@"ok": @NO, @"error": @"Cannot reset Control Center preferences."});
        return 1;
    }
    NSFileManager *fm = [NSFileManager defaultManager];
    NSString *mgPath = resolve_mg_plist_path();
    NSString *bakPath = resolve_mg_backup_path();
    if ([fm fileExistsAtPath:bakPath]) {
        NSData *orig = [NSData dataWithContentsOfFile:bakPath];
        if (orig && orig.length > 100) {
            write_data_atomic_fsync(orig, mgPath, 501, 0, 0644);
        }
    }
    [fm removeItemAtPath:@RES_PLIST_PATH error:nil];
    [fm removeItemAtPath:@"/var/mobile/Library/Preferences/com.apple.iokit.IOMobileGraphicsFamily.plist" error:nil];
    [fm removeItemAtPath:@YG_SB_PREFS_PATH error:nil];
    [fm removeItemAtPath:@YG_SAVED_TWEAKS_PATH error:nil];
    [fm removeItemAtPath:@BLS_MANAGED_PATH error:nil];
    [fm removeItemAtPath:@BLS_MOBILE_PATH error:nil];
    [fm removeItemAtPath:@SB_PLIST_PATH error:nil];
    [fm removeItemAtPath:@BB_PLIST_PATH error:nil];
    [fm removeItemAtPath:@OTA_PLIST_PATH error:nil];
    restore_stock_thermal();

    NSMutableDictionary *gpP = read_plist_dict(@GP_PLIST_PATH);
    if (gpP) {
        [gpP removeObjectForKey:@"UIStatusBarShowBuildVersion"];
        [gpP removeObjectForKey:@"SBDisableClockIconSecondsHand"];
        [gpP removeObjectForKey:@"MetalForceHudEnabled"];
        write_plist_atomic(gpP, @GP_PLIST_PATH, 501, 501, 0644);
    }
    NSMutableDictionary *fnP = read_plist_dict(@FOOTNOTE_PATH);
    if (fnP && fnP[@"LockScreenFootnote"]) {
        [fnP removeObjectForKey:@"LockScreenFootnote"];
        write_plist_atomic(fnP, @FOOTNOTE_PATH, 501, 501, 0644);
    }
    print_json(@{@"ok": @YES});
    return 0;
}

static uint16_t rd16(const uint8_t *p) {
    return (uint16_t)(p[0] | ((uint16_t)p[1] << 8));
}

static uint32_t rd32(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static BOOL is_safe_zip_relpath(NSString *rel) {
    if (!rel || rel.length == 0) return NO;
    if ([rel hasPrefix:@"/"] || [rel hasPrefix:@"\\"]) return NO;
    NSArray<NSString *> *parts = [rel pathComponents];
    for (NSString *c in parts) {
        if ([c isEqualToString:@".."]) return NO;
    }
    return YES;
}

static BOOL extract_zip_to_dir(NSString *zipPath, NSString *outDir, NSString **errOut) {
    NSData *zdata = [NSData dataWithContentsOfFile:zipPath];
    if (!zdata || zdata.length < 22) {
        if (errOut) *errOut = @"Archive is empty or too small";
        return NO;
    }
    const uint8_t *b = (const uint8_t *)zdata.bytes;
    size_t len = zdata.length;

    size_t maxBack = MIN(len, (size_t)65557);
    ssize_t eocd = -1;
    for (size_t pos = len - 22; ; pos--) {
        if (rd32(b + pos) == 0x06054b50u) {
            eocd = (ssize_t)pos;
            break;
        }
        if (pos == len - maxBack || pos == 0) break;
    }
    if (eocd < 0) {
        if (errOut) *errOut = @"Not a valid ZIP/tendies archive";
        return NO;
    }

    uint16_t totalEntries = rd16(b + eocd + 10);
    uint32_t cdSize = rd32(b + eocd + 12);
    uint32_t cdOff = rd32(b + eocd + 16);
    if ((uint64_t)cdOff + (uint64_t)cdSize > len) {
        if (errOut) *errOut = @"Corrupted ZIP central directory";
        return NO;
    }

    NSFileManager *fm = [NSFileManager defaultManager];
    [fm createDirectoryAtPath:outDir withIntermediateDirectories:YES attributes:nil error:nil];

    size_t p = cdOff;
    for (uint16_t i = 0; i < totalEntries; i++) {
        if (p + 46 > len || rd32(b + p) != 0x02014b50u) {
            if (errOut) *errOut = @"Invalid ZIP entry header";
            return NO;
        }
        uint16_t method = rd16(b + p + 10);
        uint32_t crcExp = rd32(b + p + 16);
        uint32_t compSize = rd32(b + p + 20);
        uint32_t uncompSize = rd32(b + p + 24);
        uint16_t nameLen = rd16(b + p + 28);
        uint16_t extraLen = rd16(b + p + 30);
        uint16_t commLen = rd16(b + p + 32);
        uint32_t localOff = rd32(b + p + 42);

        if (p + 46 + nameLen + extraLen + commLen > len) {
            if (errOut) *errOut = @"Truncated ZIP entry";
            return NO;
        }
        NSString *name = [[NSString alloc] initWithBytes:(b + p + 46) length:nameLen encoding:NSUTF8StringEncoding];
        p += 46 + nameLen + extraLen + commLen;
        if (!name || [name hasPrefix:@"__MACOSX/"] || [name rangeOfString:@"__MACOSX/"].location != NSNotFound) continue;
        if (!is_safe_zip_relpath(name)) {
            if (errOut) *errOut = @"Unsafe path inside ZIP archive";
            return NO;
        }

        NSString *dst = [outDir stringByAppendingPathComponent:name];
        if ([name hasSuffix:@"/"]) {
            [fm createDirectoryAtPath:dst withIntermediateDirectories:YES attributes:nil error:nil];
            continue;
        }

        if ((uint64_t)localOff + 30 > len || rd32(b + localOff) != 0x04034b50u) {
            if (errOut) *errOut = @"Corrupted local ZIP header";
            return NO;
        }
        uint16_t lNameLen = rd16(b + localOff + 26);
        uint16_t lExtraLen = rd16(b + localOff + 28);
        size_t dataOff = (size_t)localOff + 30 + lNameLen + lExtraLen;
        if (dataOff + compSize > len) {
            if (errOut) *errOut = @"Truncated ZIP payload";
            return NO;
        }
        if (uncompSize > 256u * 1024u * 1024u) {
            if (errOut) *errOut = @"ZIP entry too large";
            return NO;
        }

        NSData *outData = nil;
        if (method == 0) {
            outData = [NSData dataWithBytes:(b + dataOff) length:compSize];
        } else if (method == 8) {
            NSMutableData *buf = [NSMutableData dataWithLength:uncompSize];
            z_stream zs;
            memset(&zs, 0, sizeof(zs));
            zs.next_in = (Bytef *)(b + dataOff);
            zs.avail_in = (uInt)compSize;
            zs.next_out = (Bytef *)buf.mutableBytes;
            zs.avail_out = (uInt)uncompSize;
            if (inflateInit2(&zs, -MAX_WBITS) != Z_OK) {
                if (errOut) *errOut = @"zlib init failed";
                return NO;
            }
            int zrc = inflate(&zs, Z_FINISH);
            inflateEnd(&zs);
            if (zrc != Z_STREAM_END || zs.total_out != uncompSize) {
                if (errOut) *errOut = @"zlib inflate failed";
                return NO;
            }
            outData = buf;
        } else {
            if (errOut) *errOut = [NSString stringWithFormat:@"Unsupported ZIP compression method %u", method];
            return NO;
        }

        uLong crcGot = crc32(0L, Z_NULL, 0);
        if (outData.length > 0) crcGot = crc32(crcGot, (const Bytef *)outData.bytes, (uInt)outData.length);
        if ((uint32_t)crcGot != crcExp) {
            if (errOut) *errOut = @"ZIP CRC32 mismatch";
            return NO;
        }

        [fm createDirectoryAtPath:[dst stringByDeletingLastPathComponent] withIntermediateDirectories:YES attributes:nil error:nil];
        if (![outData writeToFile:dst options:0 error:nil]) {
            if (errOut) *errOut = @"Failed to write extracted file";
            return NO;
        }
    }
    return YES;
}

static id patch_plist_recursive(id obj, NSString *key, id val, BOOL recursive) {
    if ([obj isKindOfClass:[NSMutableDictionary class]]) {
        NSMutableDictionary *d = (NSMutableDictionary *)obj;
        if (d[key] != nil) d[key] = val;
        if (recursive) {
            for (NSString *k in [d allKeys]) {
                patch_plist_recursive(d[k], key, val, YES);
            }
        }
        return d;
    } else if ([obj isKindOfClass:[NSMutableArray class]] && recursive) {
        for (id item in (NSMutableArray *)obj) {
            patch_plist_recursive(item, key, val, YES);
        }
    }
    return obj;
}

static void chmod_tree_standard(NSString *path) {
    char *paths[] = { (char *)path.UTF8String, NULL };
    FTS *ftsp = fts_open(paths, FTS_PHYSICAL | FTS_NOCHDIR, NULL);
    if (!ftsp) return;
    FTSENT *ent;
    while ((ent = fts_read(ftsp)) != NULL) {
        if (ent->fts_info == FTS_D) {
            chmod(ent->fts_path, 0755);
            chown(ent->fts_path, 0, 0);
        } else if (ent->fts_info == FTS_F) {
            chmod(ent->fts_path, 0644);
            chown(ent->fts_path, 0, 0);
        }
    }
    fts_close(ftsp);
}

static BOOL is_stock_wallpaper_id(NSInteger wid) {
    static const NSInteger stockIds[] = {
        365, 370, 375, 380, 385, 390, 395, 400,
        1510, 1520, 1530, 1540, 1550, 1560,
        1750, 1760, 1770, 1780, 1880, 1890,
        5010, 7365, 7370, 7375, 7380, 7385, 7390, 7395,
        7400, 7410, 7420
    };
    for (size_t i = 0; i < sizeof(stockIds) / sizeof(stockIds[0]); i++) {
        if (stockIds[i] == wid) return YES;
    }
    return NO;
}

static NSString *yg_collection_uuid_for_id(NSInteger wid) {
    return [NSString stringWithFormat:@"F0716000-0000-4000-8000-%012lX", (unsigned long)wid];
}

static void ensure_collections_plist_backup(void) {
    NSFileManager *fm = [NSFileManager defaultManager];
    if ([fm fileExistsAtPath:@WP_COLLECTIONS_BACKUP]) return;
    [fm createDirectoryAtPath:@"/usr/local/share/backups" withIntermediateDirectories:YES attributes:nil error:nil];
    NSData *orig = [NSData dataWithContentsOfFile:@WP_COLLECTIONS_PLIST];
    if (orig && orig.length > 16) {
        [orig writeToFile:@WP_COLLECTIONS_BACKUP options:NSDataWritingAtomic error:nil];
        chmod(WP_COLLECTIONS_BACKUP, 0644);
        chown(WP_COLLECTIONS_BACKUP, 0, 0);
    }
}

static void collect_wallpaper_bundles(NSString *dir, NSMutableArray<NSString *> *out) {
    NSFileManager *fm = [NSFileManager defaultManager];
    NSArray<NSString *> *items = [[fm contentsOfDirectoryAtPath:dir error:nil] sortedArrayUsingSelector:@selector(compare:)];
    for (NSString *name in items) {
        if ([name hasPrefix:@"."] || [name isEqualToString:@"__MACOSX"]) continue;
        NSString *full = [dir stringByAppendingPathComponent:name];
        BOOL isDir = NO;
        if (![fm fileExistsAtPath:full isDirectory:&isDir] || !isDir) continue;
        if ([name.lowercaseString hasSuffix:@".wallpaper"] &&
            [fm fileExistsAtPath:[full stringByAppendingPathComponent:@"Wallpaper.plist"]]) {
            [out addObject:full];
        } else {
            collect_wallpaper_bundles(full, out);
        }
    }
}

static BOOL install_system_wallpapers(NSArray<NSString *> *bundles, NSString *archiveBaseName, NSMutableArray *installed) {
    if (bundles.count == 0) return NO;
    ensure_rootfs_rw();
    ensure_collections_plist_backup();

    NSFileManager *fm = [NSFileManager defaultManager];
    NSMutableDictionary *ci = read_plist_dict(@WP_COLLECTIONS_PLIST) ?: [NSMutableDictionary dictionary];
    NSMutableArray<NSString *> *order = [ci[@"order"] isKindOfClass:[NSArray class]]
        ? [ci[@"order"] mutableCopy]
        : [NSMutableArray array];

    NSMutableArray<NSDictionary *> *parsed = [NSMutableArray array];
    NSMutableSet<NSString *> *families = [NSMutableSet set];
    for (NSString *srcWp in bundles) {
        NSString *wpPlistPath = [srcWp stringByAppendingPathComponent:@"Wallpaper.plist"];
        NSMutableDictionary *wp = read_plist_dict(wpPlistPath);
        if (!wp) continue;
        NSInteger wid = [wp[@"identifier"] integerValue];
        if (wid <= 0 || is_stock_wallpaper_id(wid)) {
            wid = 80000 + (NSInteger)arc4random_uniform(19000);
        }
        wp[@"identifier"] = @(wid);
        [wp removeObjectForKey:@"productTypes"];
        wp[@"logicalScreenClass"] = @"any";
        if ([wp[@"assets"] isKindOfClass:[NSMutableDictionary class]]) {
            patch_plist_recursive(wp[@"assets"], @"identifier", @(wid), YES);
        }
        NSString *fam = [wp[@"family"] isKindOfClass:[NSString class]] ? wp[@"family"] : @"";
        NSString *wpName = [wp[@"name"] isKindOfClass:[NSString class]] ? wp[@"name"] : [NSString stringWithFormat:@"Wallpaper %ld", (long)wid];
        if (fam.length > 0) [families addObject:fam];
        [parsed addObject:@{@"src": srcWp, @"plist": wp, @"wid": @(wid), @"family": fam, @"name": wpName}];
    }
    if (parsed.count == 0) return NO;

    NSMutableArray<NSDictionary *> *groups = [NSMutableArray array];
    if (parsed.count > 1 && (families.count <= 1 || parsed.count > 3)) {
        NSString *gName = (archiveBaseName.length > 0) ? archiveBaseName : (families.anyObject ?: parsed.firstObject[@"name"]);
        [groups addObject:@{@"name": gName, @"items": parsed}];
    } else {
        NSMutableDictionary<NSString *, NSMutableArray *> *byFam = [NSMutableDictionary dictionary];
        NSMutableArray<NSString *> *famOrder = [NSMutableArray array];
        for (NSDictionary *p in parsed) {
            NSString *key = [p[@"family"] length] > 0 ? p[@"family"] : [NSString stringWithFormat:@"id_%@", p[@"wid"]];
            if (!byFam[key]) {
                byFam[key] = [NSMutableArray array];
                [famOrder addObject:key];
            }
            [byFam[key] addObject:p];
        }
        for (NSString *k in famOrder) {
            NSArray *items = byFam[k];
            NSString *gName = (items.count == 1) ? items.firstObject[@"name"] : k;
            [groups addObject:@{@"name": gName, @"items": items}];
        }
    }

    for (NSDictionary *grp in groups) {
        NSArray<NSDictionary *> *items = grp[@"items"];
        NSString *gName = grp[@"name"];
        NSInteger firstId = [items.firstObject[@"wid"] integerValue];
        NSString *collUuid = yg_collection_uuid_for_id(firstId);
        NSString *collDir = [@WP_COLLECTIONS_DIR stringByAppendingPathComponent:[NSString stringWithFormat:@"yg_%ld.wallpaperCollection", (long)firstId]];
        NSString *wallpapersDir = [collDir stringByAppendingPathComponent:@"Wallpapers"];

        [fm removeItemAtPath:collDir error:nil];
        [fm createDirectoryAtPath:wallpapersDir withIntermediateDirectories:YES attributes:nil error:nil];

        NSMutableArray<NSNumber *> *idOrder = [NSMutableArray array];
        for (NSDictionary *it in items) {
            NSString *srcWp = it[@"src"];
            NSDictionary *wp = it[@"plist"];
            NSNumber *widNum = it[@"wid"];
            NSString *dstWp = [wallpapersDir stringByAppendingPathComponent:[srcWp lastPathComponent]];
            [fm removeItemAtPath:dstWp error:nil];
            if (![fm copyItemAtPath:srcWp toPath:dstWp error:nil]) continue;
            write_plist_atomic(wp, [dstWp stringByAppendingPathComponent:@"Wallpaper.plist"], 0, 0, 0644);
            [idOrder addObject:widNum];
        }
        if (idOrder.count == 0) {
            [fm removeItemAtPath:collDir error:nil];
            continue;
        }

        NSMutableDictionary *wcPlist = [@{
            @"identifier": collUuid,
            @"name": gName,
            @"isLegacyContent": @NO,
            @"source": @"Apple",
            @"order": idOrder
        } mutableCopy];
        if (idOrder.count > 1) {
            wcPlist[@"wallpapersShareBaseAppearance"] = @YES;
        }
        write_plist_atomic(wcPlist, [collDir stringByAppendingPathComponent:@"WallpaperCollection.plist"], 0, 0, 0644);

        NSDictionary *infoPlist = @{
            @"CFBundleDevelopmentRegion": @"en",
            @"CFBundleIdentifier": [NSString stringWithFormat:@"com.yigitzra1n.wallpaper.%ld", (long)firstId],
            @"CFBundleInfoDictionaryVersion": @"6.0",
            @"CFBundleName": gName,
            @"CFBundlePackageType": @"BNDL",
            @"CFBundleShortVersionString": @"1.0",
            @"CFBundleVersion": @"1"
        };
        write_plist_atomic(infoPlist, [collDir stringByAppendingPathComponent:@"Info.plist"], 0, 0, 0644);
        chmod_tree_standard(collDir);

        [order removeObject:collUuid];
        [order insertObject:collUuid atIndex:0];
        [installed addObject:@{@"ext": @"com.apple.WallpaperKit.CollectionsPoster", @"uuid": [NSString stringWithFormat:@"yg_%ld", (long)firstId]}];
    }

    if (installed.count == 0) return NO;
    ci[@"order"] = order;
    write_plist_atomic(ci, @WP_COLLECTIONS_PLIST, 0, 0, 0644);
    return YES;
}

static void remove_yg_collection_by_id(NSInteger wid) {
    if (wid <= 0) return;
    ensure_rootfs_rw();
    NSFileManager *fm = [NSFileManager defaultManager];
    NSString *collDir = [@WP_COLLECTIONS_DIR stringByAppendingPathComponent:[NSString stringWithFormat:@"yg_%ld.wallpaperCollection", (long)wid]];
    if ([fm fileExistsAtPath:collDir]) {
        [fm removeItemAtPath:collDir error:nil];
    }
    NSString *collUuid = yg_collection_uuid_for_id(wid);
    NSMutableDictionary *ci = read_plist_dict(@WP_COLLECTIONS_PLIST);
    if (ci && [ci[@"order"] isKindOfClass:[NSArray class]]) {
        NSMutableArray *order = [ci[@"order"] mutableCopy];
        if ([order containsObject:collUuid]) {
            [order removeObject:collUuid];
            ci[@"order"] = order;
            write_plist_atomic(ci, @WP_COLLECTIONS_PLIST, 0, 0, 0644);
        }
    }
}

static void remove_all_yg_collections(void) {
    ensure_rootfs_rw();
    NSFileManager *fm = [NSFileManager defaultManager];
    NSArray<NSString *> *items = [fm contentsOfDirectoryAtPath:@WP_COLLECTIONS_DIR error:nil];
    for (NSString *it in items) {
        if ([it hasPrefix:@"yg_"] && [it hasSuffix:@".wallpaperCollection"]) {
            [fm removeItemAtPath:[@WP_COLLECTIONS_DIR stringByAppendingPathComponent:it] error:nil];
        }
    }
    if ([fm fileExistsAtPath:@WP_COLLECTIONS_BACKUP]) {
        NSData *orig = [NSData dataWithContentsOfFile:@WP_COLLECTIONS_BACKUP];
        if (orig && orig.length > 16) {
            NSString *tmp = [@WP_COLLECTIONS_PLIST stringByAppendingString:@".ygtmp"];
            if ([orig writeToFile:tmp options:0 error:nil]) {
                chmod(tmp.UTF8String, 0644);
                chown(tmp.UTF8String, 0, 0);
                rename(tmp.UTF8String, WP_COLLECTIONS_PLIST);
            }
        }
    } else {
        NSMutableDictionary *ci = read_plist_dict(@WP_COLLECTIONS_PLIST);
        if (ci && [ci[@"order"] isKindOfClass:[NSArray class]]) {
            NSMutableArray *filtered = [NSMutableArray array];
            for (NSString *u in ci[@"order"]) {
                if (![u isKindOfClass:[NSString class]] || ![u hasPrefix:@"F0716000-"]) {
                    [filtered addObject:u];
                }
            }
            ci[@"order"] = filtered;
            write_plist_atomic(ci, @WP_COLLECTIONS_PLIST, 0, 0, 0644);
        }
    }
}

static void copy_and_patch_descriptor(NSString *srcDir, NSString *dstDir, NSInteger randId) {
    NSFileManager *fm = [NSFileManager defaultManager];
    [fm createDirectoryAtPath:dstDir withIntermediateDirectories:YES attributes:nil error:nil];
    NSArray<NSString *> *items = [fm contentsOfDirectoryAtPath:srcDir error:nil];
    for (NSString *name in items) {
        if ([name hasPrefix:@"."] || [name isEqualToString:@"__MACOSX"]) continue;
        NSString *s = [srcDir stringByAppendingPathComponent:name];
        NSString *d = [dstDir stringByAppendingPathComponent:name];
        BOOL isDir = NO;
        if (![fm fileExistsAtPath:s isDirectory:&isDir]) continue;
        if (isDir) {
            copy_and_patch_descriptor(s, d, randId);
        } else {
            if ([name isEqualToString:@"com.apple.posterkit.provider.descriptor.identifier"]) {
                NSString *idStr = [NSString stringWithFormat:@"%ld", (long)randId];
                [idStr writeToFile:d atomically:YES encoding:NSUTF8StringEncoding error:nil];
            } else if ([name isEqualToString:@"com.apple.posterkit.provider.contents.userInfo"]) {
                NSMutableDictionary *pl = read_plist_dict(s);
                if (pl) {
                    NSString *idStr = [NSString stringWithFormat:@"%ld", (long)randId];
                    patch_plist_recursive(pl, @"wallpaperRepresentingIdentifier", idStr, YES);
                    write_plist_atomic(pl, d, 501, 501, 0644);
                } else {
                    [fm removeItemAtPath:d error:nil];
                    [fm copyItemAtPath:s toPath:d error:nil];
                }
            } else if ([name hasSuffix:@"Wallpaper.plist"]) {
                NSMutableDictionary *pl = read_plist_dict(s);
                if (pl) {
                    patch_plist_recursive(pl, @"identifier", @(randId), NO);
                    write_plist_atomic(pl, d, 501, 501, 0644);
                } else {
                    [fm removeItemAtPath:d error:nil];
                    [fm copyItemAtPath:s toPath:d error:nil];
                }
            } else {
                [fm removeItemAtPath:d error:nil];
                [fm copyItemAtPath:s toPath:d error:nil];
            }
            chown(d.UTF8String, 501, 501);
            chmod(d.UTF8String, 0644);
        }
    }
}

static void merge_tree_mobile(NSString *srcDir, NSString *dstDir) {
    NSFileManager *fm = [NSFileManager defaultManager];
    [fm createDirectoryAtPath:dstDir withIntermediateDirectories:YES attributes:nil error:nil];
    NSArray<NSString *> *items = [fm contentsOfDirectoryAtPath:srcDir error:nil];
    for (NSString *name in items) {
        if ([name hasPrefix:@"."] || [name isEqualToString:@"__MACOSX"]) continue;
        NSString *s = [srcDir stringByAppendingPathComponent:name];
        NSString *d = [dstDir stringByAppendingPathComponent:name];
        BOOL isDir = NO;
        if (![fm fileExistsAtPath:s isDirectory:&isDir]) continue;
        if (isDir) {
            merge_tree_mobile(s, d);
        } else {
            [fm removeItemAtPath:d error:nil];
            [fm copyItemAtPath:s toPath:d error:nil];
            chown(d.UTF8String, 501, 501);
            chmod(d.UTF8String, 0644);
        }
    }
}

static void scan_tendies_dir(NSString *curDir, NSString *containerPath, BOOL allowUnsafe, NSMutableArray *installed, BOOL *sawUnsafe, BOOL *didContainer) {
    NSFileManager *fm = [NSFileManager defaultManager];
    NSArray<NSString *> *items = [[fm contentsOfDirectoryAtPath:curDir error:nil] sortedArrayUsingSelector:@selector(compare:)];
    for (NSString *name in items) {
        if ([name hasPrefix:@"."] || [name isEqualToString:@"__MACOSX"]) continue;
        NSString *full = [curDir stringByAppendingPathComponent:name];
        BOOL isDir = NO;
        if (![fm fileExistsAtPath:full isDirectory:&isDir] || !isDir) continue;
        NSString *low = name.lowercaseString;
        if ([low isEqualToString:@"container"]) {
            NSDirectoryEnumerator *en = [fm enumeratorAtPath:full];
            NSString *rel;
            while ((rel = [en nextObject])) {
                if ([rel rangeOfString:@"PBFPosterExtensionDataStoreSQLiteDatabase.sqlite3"].location != NSNotFound) {
                    *sawUnsafe = YES;
                    break;
                }
            }
            if (*sawUnsafe && !allowUnsafe) return;
            NSString *prbBase = [full stringByAppendingPathComponent:@"Library/Application Support/PRBPosterExtensionDataStore"];
            BOOL prbIsDir = NO;
            if ([fm fileExistsAtPath:prbBase isDirectory:&prbIsDir] && prbIsDir) {
                NSArray<NSString *> *verDirs = [[fm contentsOfDirectoryAtPath:prbBase error:nil] sortedArrayUsingSelector:@selector(compare:)];
                NSUInteger beforeCount = installed.count;
                for (NSString *vdir in verDirs) {
                    if ([vdir hasPrefix:@"."]) continue;
                    NSString *extRoot = [[prbBase stringByAppendingPathComponent:vdir] stringByAppendingPathComponent:@"Extensions"];
                    BOOL extIsDir = NO;
                    if (![fm fileExistsAtPath:extRoot isDirectory:&extIsDir] || !extIsDir) continue;
                    NSArray<NSString *> *exts = [[fm contentsOfDirectoryAtPath:extRoot error:nil] sortedArrayUsingSelector:@selector(compare:)];
                    for (NSString *ext in exts) {
                        if ([ext hasPrefix:@"."]) continue;
                        NSString *descDir = [[extRoot stringByAppendingPathComponent:ext] stringByAppendingPathComponent:@"descriptors"];
                        BOOL descIsDir = NO;
                        if (![fm fileExistsAtPath:descDir isDirectory:&descIsDir] || !descIsDir) continue;
                        NSString *dstBase = [[resolve_posterboard_store_dir(containerPath) stringByAppendingPathComponent:@"Extensions"]
                            stringByAppendingPathComponent:[ext stringByAppendingPathComponent:@"descriptors"]];
                        [fm createDirectoryAtPath:dstBase withIntermediateDirectories:YES attributes:nil error:nil];
                        NSArray<NSString *> *subs = [[fm contentsOfDirectoryAtPath:descDir error:nil] sortedArrayUsingSelector:@selector(compare:)];
                        for (NSString *sub in subs) {
                            if ([sub hasPrefix:@"."] || [sub isEqualToString:@"__MACOSX"]) continue;
                            NSString *subFull = [descDir stringByAppendingPathComponent:sub];
                            BOOL subDir = NO;
                            if (![fm fileExistsAtPath:subFull isDirectory:&subDir] || !subDir) continue;
                            NSString *newUuid = [[NSUUID UUID] UUIDString].uppercaseString;
                            NSInteger rid = 10000 + (NSInteger)arc4random_uniform(89000);
                            NSString *dstDesc = [dstBase stringByAppendingPathComponent:newUuid];
                            copy_and_patch_descriptor(subFull, dstDesc, rid);
                            chown_recursive(dstDesc, 501, 501);
                            [installed addObject:@{@"ext": ext, @"uuid": newUuid}];
                        }
                    }
                }
                if (installed.count > beforeCount) {
                    return;
                }
            }
            merge_tree_mobile(full, containerPath);
            *didContainer = YES;
            return;
        } else if ([low rangeOfString:@"descriptor"].location != NSNotFound) {
            NSString *ext = @"com.apple.WallpaperKit.CollectionsPoster";
            if ([low rangeOfString:@"video"].location != NSNotFound || [low rangeOfString:@"photos"].location != NSNotFound) {
                ext = @"com.apple.PhotosUIPrivate.PhotosPosterProvider";
            } else if ([low rangeOfString:@"mercury"].location != NSNotFound) {
                ext = @"com.apple.MercuryPoster";
            }
            NSString *dstBase = [[resolve_posterboard_store_dir(containerPath) stringByAppendingPathComponent:@"Extensions"]
                stringByAppendingPathComponent:[ext stringByAppendingPathComponent:@"descriptors"]];
            [fm createDirectoryAtPath:dstBase withIntermediateDirectories:YES attributes:nil error:nil];

            NSArray<NSString *> *subs = [[fm contentsOfDirectoryAtPath:full error:nil] sortedArrayUsingSelector:@selector(compare:)];
            BOOL ordered = ([low rangeOfString:@"ordered"].location != NSNotFound);
            NSInteger baseId = 10000 + (NSInteger)arc4random_uniform(80000);
            NSInteger idx = 0;
            for (NSString *sub in subs) {
                if ([sub hasPrefix:@"."] || [sub isEqualToString:@"__MACOSX"]) continue;
                NSString *subFull = [full stringByAppendingPathComponent:sub];
                BOOL subDir = NO;
                if (![fm fileExistsAtPath:subFull isDirectory:&subDir] || !subDir) continue;
                NSString *newUuid = [[NSUUID UUID] UUIDString].uppercaseString;
                NSInteger rid = ordered ? (baseId + (NSInteger)subs.count - idx) : (10000 + (NSInteger)arc4random_uniform(89000));
                idx++;
                NSString *dstDesc = [dstBase stringByAppendingPathComponent:newUuid];
                copy_and_patch_descriptor(subFull, dstDesc, rid);
                chown_recursive(dstDesc, 501, 501);
                [installed addObject:@{@"ext": ext, @"uuid": newUuid}];
            }
        } else {
            scan_tendies_dir(full, containerPath, allowUnsafe, installed, sawUnsafe, didContainer);
        }
    }
}

static void refresh_posterboard(NSString *container) {
    NSFileManager *fm = [NSFileManager defaultManager];
    NSString *gdir = [resolve_posterboard_store_dir(container) stringByAppendingPathComponent:@"GalleryCache"];
    NSArray<NSString *> *gitems = [fm contentsOfDirectoryAtPath:gdir error:nil];
    for (NSString *g in gitems) {
        [fm removeItemAtPath:[gdir stringByAppendingPathComponent:g] error:nil];
    }
    NSString *prefPath = [container stringByAppendingPathComponent:@"Library/Preferences/com.apple.PosterBoard.unprotectedUserDefaults.plist"];
    write_plist_atomic(@{@"PBF_LOCALE_DID_CHANGE": @YES, @"PBF_RESET_FILE_PROTECTIONS": @YES}, prefPath, 501, 501, 0644);
    sync();
    run_tool(@"/var/jb/usr/bin/killall", @[@"-9", @"PosterBoard", @"CollectionsPoster", @"duetexpertd"]);
}

static int cmd_install_tendies(NSString *zipPath, BOOL allowUnsafe) {
    NSString *container = find_posterboard_container();
    if (!container) {
        print_json(@{@"ok": @NO, @"error": @"PosterBoard container not found on device"});
        return 1;
    }
    NSString *tmpDir = [NSString stringWithFormat:@"/tmp/yg_tendies_%u", arc4random()];
    NSString *errStr = nil;
    if (!extract_zip_to_dir(zipPath, tmpDir, &errStr)) {
        [[NSFileManager defaultManager] removeItemAtPath:tmpDir error:nil];
        print_json(@{@"ok": @NO, @"error": errStr ?: @"ZIP extraction failed"});
        return 1;
    }

    NSMutableArray *installed = [NSMutableArray array];
    BOOL sawUnsafe = NO;
    BOOL didContainer = NO;
    NSMutableArray<NSString *> *wpBundles = [NSMutableArray array];
    collect_wallpaper_bundles(tmpDir, wpBundles);
    if (wpBundles.count > 0) {
        NSString *baseName = [[zipPath lastPathComponent] stringByDeletingPathExtension];
        if ([baseName hasPrefix:@"yg_import_"]) baseName = @"";
        install_system_wallpapers(wpBundles, baseName, installed);
    } else {
        scan_tendies_dir(tmpDir, container, allowUnsafe, installed, &sawUnsafe, &didContainer);
    }
    [[NSFileManager defaultManager] removeItemAtPath:tmpDir error:nil];

    if (sawUnsafe && !allowUnsafe) {
        print_json(@{@"ok": @NO, @"unsafe_container": @YES, @"error": @"This .tendies contains a full PosterBoard SQLite database container, which may conflict with this iOS version."});
        return 2;
    }
    if (installed.count == 0 && !didContainer) {
        print_json(@{@"ok": @NO, @"error": @"No valid descriptor or container folder found inside .tendies archive"});
        return 1;
    }

    refresh_posterboard(container);
    print_json(@{@"ok": @YES, @"installed_count": @(installed.count), @"container_applied": didContainer ? @YES : @NO, @"installed": installed});
    return 0;
}

static int cmd_delete_descriptor(NSString *ext, NSString *uuid) {
    if ([ext rangeOfString:@"/"].location != NSNotFound || [uuid rangeOfString:@"/"].location != NSNotFound ||
        [ext rangeOfString:@".."].location != NSNotFound || [uuid rangeOfString:@".."].location != NSNotFound) {
        print_json(@{@"ok": @NO, @"error": @"Invalid descriptor identifier"});
        return 1;
    }
    NSString *container = find_posterboard_container();
    if (!container) {
        print_json(@{@"ok": @NO, @"error": @"PosterBoard container not found"});
        return 1;
    }
    if ([uuid hasPrefix:@"yg_"]) {
        NSInteger wid = (NSInteger)strtol([[uuid substringFromIndex:3] UTF8String], NULL, 10);
        if (wid > 0) {
            remove_yg_collection_by_id(wid);
            refresh_posterboard(container);
            print_json(@{@"ok": @YES});
            return 0;
        }
    }
    NSString *target = [[resolve_posterboard_store_dir(container) stringByAppendingPathComponent:@"Extensions"]
        stringByAppendingPathComponent:[NSString stringWithFormat:@"%@/descriptors/%@", ext, uuid]];
    if ([ext isEqualToString:@"com.apple.WallpaperKit.CollectionsPoster"]) {
        NSString *did = [[NSString stringWithContentsOfFile:[target stringByAppendingPathComponent:@"com.apple.posterkit.provider.descriptor.identifier"] encoding:NSUTF8StringEncoding error:nil]
            stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]];
        NSInteger wid = (NSInteger)strtol(did.UTF8String ?: "", NULL, 10);
        if (wid > 0) remove_yg_collection_by_id(wid);
    }
    [[NSFileManager defaultManager] removeItemAtPath:target error:nil];
    refresh_posterboard(container);
    print_json(@{@"ok": @YES});
    return 0;
}

static int cmd_reset_posterboard(NSString *mode) {
    NSString *container = find_posterboard_container();
    if (!container) {
        print_json(@{@"ok": @NO, @"error": @"PosterBoard container not found"});
        return 1;
    }
    NSString *base59 = resolve_posterboard_store_dir(container);
    NSFileManager *fm = [NSFileManager defaultManager];
    if ([mode isEqualToString:@"collections"]) {
        remove_all_yg_collections();
        [fm removeItemAtPath:[base59 stringByAppendingPathComponent:@"Extensions/com.apple.MercuryPoster/descriptors"] error:nil];
    } else if ([mode isEqualToString:@"photos"]) {
        [fm removeItemAtPath:[base59 stringByAppendingPathComponent:@"Extensions/com.apple.PhotosUIPrivate.PhotosPosterProvider/descriptors"] error:nil];
    } else if ([mode isEqualToString:@"gallery"]) {
        [fm removeItemAtPath:[base59 stringByAppendingPathComponent:@"GalleryCache"] error:nil];
    } else if ([mode isEqualToString:@"all"]) {
        remove_all_yg_collections();
        [fm removeItemAtPath:[base59 stringByAppendingPathComponent:@"Extensions/com.apple.MercuryPoster/descriptors"] error:nil];
        [fm removeItemAtPath:[base59 stringByAppendingPathComponent:@"Extensions/com.apple.PhotosUIPrivate.PhotosPosterProvider/descriptors"] error:nil];
        [fm removeItemAtPath:[base59 stringByAppendingPathComponent:@"GalleryCache"] error:nil];
    }
    refresh_posterboard(container);
    print_json(@{@"ok": @YES});
    return 0;
}

static pid_t read_gmr_pid(void) {
    FILE *f = fopen("/var/run/yigitzra1n_gmr.pid", "r");
    if (!f) return 0;
    long p = 0;
    if (fscanf(f, "%ld", &p) != 1) p = 0;
    fclose(f);
    return (p > 1) ? (pid_t)p : 0;
}

static int native_kill_by_name_except(NSArray<NSString *> *names, int sig, pid_t excludePid) {
    int mib[4] = { CTL_KERN, KERN_PROC, KERN_PROC_ALL, 0 };
    size_t sz = 0;
    if (sysctl(mib, 4, NULL, &sz, NULL, 0) != 0 || sz == 0) return -1;
    struct kinfo_proc *procs = (struct kinfo_proc *)malloc(sz);
    if (!procs) return -1;
    if (sysctl(mib, 4, procs, &sz, NULL, 0) != 0) {
        free(procs);
        return -1;
    }
    int count = (int)(sz / sizeof(struct kinfo_proc));
    pid_t selfPid = getpid();
    pid_t parentPid = getppid();
    int hit = 0;
    for (int i = 0; i < count; i++) {
        pid_t pid = procs[i].kp_proc.p_pid;
        if (pid <= 1 || pid == selfPid || pid == parentPid || (excludePid > 1 && pid == excludePid)) continue;
        char pathBuf[4096] = {0};
        const char *base = procs[i].kp_proc.p_comm;
        if (proc_pidpath(pid, pathBuf, sizeof(pathBuf)) > 0) {
            const char *slash = strrchr(pathBuf, '/');
            if (slash && slash[1]) base = slash + 1;
        }
        NSString *bStr = [NSString stringWithUTF8String:base ?: ""];
        NSString *cStr = [NSString stringWithUTF8String:procs[i].kp_proc.p_comm];
        for (NSString *target in names) {
            if ([bStr isEqualToString:target] || [cStr isEqualToString:target]) {
                if (kill(pid, sig) == 0) hit++;
                break;
            }
        }
    }
    free(procs);
    return hit;
}

static int native_kill_by_name(NSArray<NSString *> *names, int sig) {
    return native_kill_by_name_except(names, sig, 0);
}

static NSArray<NSString *> *jb_usr_bin_symlinks(void) {
    return @[
        @"dpkg", @"dpkg-deb", @"plutil", @"apt", @"apt-get",
        @"apt-cache", @"apt-mark", @"apt-key", @"uicache", @"env", @"sbreload"
    ];
}

static BOOL is_jb_symlink(const char *path) {
    struct stat st;
    if (lstat(path, &st) != 0 || !S_ISLNK(st.st_mode)) return NO;
    char target[PATH_MAX];
    ssize_t n = readlink(path, target, sizeof(target) - 1);
    if (n <= 0) return NO;
    target[n] = '\0';
    return (strstr(target, "var/jb") != NULL || strstr(target, "procursus") != NULL);
}

static int cmd_remove_jb(void) {
    NSString *uicacheBin = (access("/var/jb/usr/bin/uicache", X_OK) == 0)
        ? @"/var/jb/usr/bin/uicache"
        : ((access("/cores/binpack/usr/bin/uicache", X_OK) == 0) ? @"/cores/binpack/usr/bin/uicache" : nil);
    if (uicacheBin && access("/Applications/Sileo.app", F_OK) == 0) {
        run_tool(uicacheBin, @[@"-u", @"/Applications/Sileo.app"]);
    }

    ensure_rootfs_rw();
    NSFileManager *fm = [NSFileManager defaultManager];

    if (mkdir(JB_ROOT_STASH_DIR, 0700) != 0 && errno != EEXIST) {
        ensure_rootfs_ro();
        print_json(@{@"ok": @NO, @"error": @"Cannot create root stash directory"});
        return 1;
    }
    chown(JB_ROOT_STASH_DIR, 0, 0);
    chmod(JB_ROOT_STASH_DIR, 0700);

    if (mkdir(JB_VAR_STASH_DIR, 0700) != 0 && errno != EEXIST) {
        rmdir(JB_ROOT_STASH_DIR);
        ensure_rootfs_ro();
        print_json(@{@"ok": @NO, @"error": @"Cannot create var stash directory"});
        return 1;
    }
    chown(JB_VAR_STASH_DIR, 0, 0);
    chmod(JB_VAR_STASH_DIR, 0700);

    if (access("/Applications/Sileo.app", F_OK) == 0) {
        [fm removeItemAtPath:@JB_ROOT_STASH_DIR "/Sileo.app" error:nil];
        if (rename("/Applications/Sileo.app", JB_ROOT_STASH_DIR "/Sileo.app") != 0) {
            NSError *mvErr = nil;
            if (![fm moveItemAtPath:@"/Applications/Sileo.app" toPath:@JB_ROOT_STASH_DIR "/Sileo.app" error:&mvErr]) {
                rmdir(JB_ROOT_STASH_DIR);
                rmdir(JB_VAR_STASH_DIR);
                ensure_rootfs_ro();
                print_json(@{@"ok": @NO, @"error": mvErr.localizedDescription ?: @"Cannot stash Sileo.app"});
                return 1;
            }
        }
    }

    if (access("/usr/local/procursus", F_OK) == 0) {
        [fm removeItemAtPath:@JB_ROOT_STASH_DIR "/procursus" error:nil];
        if (rename("/usr/local/procursus", JB_ROOT_STASH_DIR "/procursus") != 0) {
            NSError *mvErr = nil;
            if (![fm moveItemAtPath:@"/usr/local/procursus" toPath:@JB_ROOT_STASH_DIR "/procursus" error:&mvErr]) {
                rmdir(JB_ROOT_STASH_DIR);
                rmdir(JB_VAR_STASH_DIR);
                ensure_rootfs_ro();
                print_json(@{@"ok": @NO, @"error": mvErr.localizedDescription ?: @"Cannot stash /usr/local/procursus"});
                return 1;
            }
        }
    }

    if (access("/private/var/jb", F_OK) == 0) {
        [fm removeItemAtPath:@JB_VAR_STASH_DIR "/var_jb" error:nil];
        if (rename("/private/var/jb", JB_VAR_STASH_DIR "/var_jb") != 0) {
            NSError *mvErr = nil;
            if (![fm moveItemAtPath:@"/private/var/jb" toPath:@JB_VAR_STASH_DIR "/var_jb" error:&mvErr]) {
                rmdir(JB_ROOT_STASH_DIR);
                rmdir(JB_VAR_STASH_DIR);
                ensure_rootfs_ro();
                print_json(@{@"ok": @NO, @"error": mvErr.localizedDescription ?: @"Cannot stash /var/jb"});
                return 1;
            }
        }
    }

    const char *fixed_links[] = { "/bin/sh", "/bin/bash", "/etc/apt", "/usr/libexec/sftp-server", NULL };
    for (int i = 0; fixed_links[i]; i++) {
        if (is_jb_symlink(fixed_links[i])) unlink(fixed_links[i]);
    }
    for (NSString *name in jb_usr_bin_symlinks()) {
        NSString *p = [@"/usr/bin" stringByAppendingPathComponent:name];
        if (is_jb_symlink(p.UTF8String)) unlink(p.UTF8String);
    }

    if (access("/etc/profile", F_OK) == 0) {
        NSString *prof = [NSString stringWithContentsOfFile:@"/etc/profile" encoding:NSUTF8StringEncoding error:nil];
        if (!prof || [prof containsString:@"/var/jb"] || [prof containsString:@"procursus"]) {
            [fm removeItemAtPath:@JB_ROOT_STASH_DIR "/etc_profile" error:nil];
            if (rename("/etc/profile", JB_ROOT_STASH_DIR "/etc_profile") != 0) {
                [fm moveItemAtPath:@"/etc/profile" toPath:@JB_ROOT_STASH_DIR "/etc_profile" error:nil];
            }
        }
    }

    const char *ssh_plists[][2] = {
        { "/System/Library/LaunchDaemons/com.openssh.sshd.plist", JB_ROOT_STASH_DIR "/sys_com.openssh.sshd.plist" },
        { "/Library/LaunchDaemons/com.openssh.sshd.plist", JB_ROOT_STASH_DIR "/lib_com.openssh.sshd.plist" },
        { "/private/etc/rc.d/99_ygr_sshd.sh", JB_ROOT_STASH_DIR "/99_ygr_sshd.sh" },
        { NULL, NULL }
    };
    for (int i = 0; ssh_plists[i][0]; i++) {
        if (access(ssh_plists[i][0], F_OK) == 0) {
            unlink(ssh_plists[i][1]);
            if (rename(ssh_plists[i][0], ssh_plists[i][1]) != 0) {
                [fm moveItemAtPath:[NSString stringWithUTF8String:ssh_plists[i][0]]
                            toPath:[NSString stringWithUTF8String:ssh_plists[i][1]] error:nil];
            }
        }
    }

    int mf = open(JB_REMOVED_MARKER, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (mf >= 0) {
        write(mf, "1\n", 2);
        close(mf);
        chown(JB_REMOVED_MARKER, 501, 501);
        chmod(JB_REMOVED_MARKER, 0644);
    }

    BOOL isA10 = is_a10_host();
    // Stop SSH listener cleanly while keeping active GMR daemon socket alive.
    // On A10 iOS 18, ios16_sshd_launcher is exclusively the GMR root daemon (SSH is dropbear),
    // so never SIGTERM it on A10 or when its PID file cannot be read.
    pid_t gmrPid = read_gmr_pid();
    native_kill_by_name_except(@[@"sshd", @"dropbear"], SIGTERM, gmrPid);
    usleep(300000);
    native_kill_by_name_except(@[@"sshd", @"dropbear"], SIGKILL, gmrPid);
    if (!isA10 && gmrPid > 1) {
        native_kill_by_name_except(@[@"ios16_sshd_launcher"], SIGTERM, gmrPid);
    }

    rmdir(JB_ROOT_STASH_DIR);
    rmdir(JB_VAR_STASH_DIR);
    ensure_rootfs_ro();

    NSMutableDictionary *res = [@{
        @"ok": @YES,
        @"jb_removed": @YES,
        @"needs_userspace_reboot": @(!isA10),
        @"jb_stash_ready": @(is_jb_stash_ready())
    } mutableCopy];
    if (isA10) {
        res[@"needs_tethered_reboot"] = @YES;
    }
    print_json(res);
    return 0;
}

static int cmd_restore_jb(void) {
    BOOL isA10 = is_a10_host();
    ensure_rootfs_rw();
    NSFileManager *fm = [NSFileManager defaultManager];

    if (access(JB_VAR_STASH_DIR "/var_jb", F_OK) == 0) {
        if (access("/private/var/jb", F_OK) == 0 && access("/private/var/jb/.yigitzra1n_ready", F_OK) != 0) {
            [fm removeItemAtPath:@"/private/var/jb" error:nil];
        }
        if (access("/private/var/jb", F_OK) != 0) {
            if (rename(JB_VAR_STASH_DIR "/var_jb", "/private/var/jb") != 0) {
                NSError *mvErr = nil;
                if (![fm moveItemAtPath:@JB_VAR_STASH_DIR "/var_jb" toPath:@"/private/var/jb" error:&mvErr]) {
                    ensure_rootfs_ro();
                    print_json(@{@"ok": @NO, @"error": mvErr.localizedDescription ?: @"Cannot restore /var/jb"});
                    return 1;
                }
            }
        }
    }

    if (access(JB_ROOT_STASH_DIR "/procursus", F_OK) == 0 && access("/usr/local/procursus", F_OK) != 0) {
        if (rename(JB_ROOT_STASH_DIR "/procursus", "/usr/local/procursus") != 0) {
            NSError *mvErr = nil;
            if (![fm moveItemAtPath:@JB_ROOT_STASH_DIR "/procursus" toPath:@"/usr/local/procursus" error:&mvErr]) {
                ensure_rootfs_ro();
                print_json(@{@"ok": @NO, @"error": mvErr.localizedDescription ?: @"Cannot restore /usr/local/procursus"});
                return 1;
            }
        }
    }

    if (access(JB_ROOT_STASH_DIR "/Sileo.app", F_OK) == 0 && access("/Applications/Sileo.app", F_OK) != 0) {
        if (rename(JB_ROOT_STASH_DIR "/Sileo.app", "/Applications/Sileo.app") != 0) {
            [fm moveItemAtPath:@JB_ROOT_STASH_DIR "/Sileo.app" toPath:@"/Applications/Sileo.app" error:nil];
        }
    }

    if (access(JB_ROOT_STASH_DIR "/etc_profile", F_OK) == 0 && access("/etc/profile", F_OK) != 0) {
        if (rename(JB_ROOT_STASH_DIR "/etc_profile", "/etc/profile") != 0) {
            [fm moveItemAtPath:@JB_ROOT_STASH_DIR "/etc_profile" toPath:@"/etc/profile" error:nil];
        }
    }

    const char *ssh_plists[][2] = {
        { JB_ROOT_STASH_DIR "/sys_com.openssh.sshd.plist", "/System/Library/LaunchDaemons/com.openssh.sshd.plist" },
        { JB_ROOT_STASH_DIR "/lib_com.openssh.sshd.plist", "/Library/LaunchDaemons/com.openssh.sshd.plist" },
        { JB_ROOT_STASH_DIR "/99_ygr_sshd.sh", "/private/etc/rc.d/99_ygr_sshd.sh" },
        { NULL, NULL }
    };
    for (int i = 0; ssh_plists[i][0]; i++) {
        if (access(ssh_plists[i][0], F_OK) == 0 && access(ssh_plists[i][1], F_OK) != 0) {
            if (rename(ssh_plists[i][0], ssh_plists[i][1]) != 0) {
                [fm moveItemAtPath:[NSString stringWithUTF8String:ssh_plists[i][0]]
                            toPath:[NSString stringWithUTF8String:ssh_plists[i][1]] error:nil];
            }
        }
    }
    if (access("/private/etc/rc.d/99_ygr_sshd.sh", F_OK) == 0) {
        chown("/private/etc/rc.d/99_ygr_sshd.sh", 0, 0);
        chmod("/private/etc/rc.d/99_ygr_sshd.sh", 0755);
    }

    if (access("/var/jb/usr/bin/bash", X_OK) == 0) {
        if (access("/bin/sh", F_OK) != 0) symlink("/var/jb/usr/bin/bash", "/bin/sh");
        if (access("/bin/bash", F_OK) != 0) symlink("/var/jb/usr/bin/bash", "/bin/bash");
    }
    if (access("/var/jb/etc/apt", F_OK) == 0 && access("/etc/apt", F_OK) != 0) {
        symlink("/var/jb/etc/apt", "/etc/apt");
    }
    if (access("/var/jb/usr/libexec/sftp-server", F_OK) == 0 && access("/usr/libexec/sftp-server", F_OK) != 0) {
        symlink("/var/jb/usr/libexec/sftp-server", "/usr/libexec/sftp-server");
    }
    for (NSString *name in jb_usr_bin_symlinks()) {
        NSString *src = [@"/var/jb/usr/bin" stringByAppendingPathComponent:name];
        NSString *dst = [@"/usr/bin" stringByAppendingPathComponent:name];
        if (access(src.UTF8String, F_OK) == 0 && access(dst.UTF8String, F_OK) != 0) {
            symlink(src.UTF8String, dst.UTF8String);
        }
    }

    unlink(JB_REMOVED_MARKER);

    if (access("/Applications/Sileo.app", F_OK) == 0 && access("/var/jb/Applications", F_OK) == 0 && access("/var/jb/Applications/Sileo.app", F_OK) != 0) {
        symlink("/Applications/Sileo.app", "/var/jb/Applications/Sileo.app");
    }

    NSString *uicacheBin = (access("/var/jb/usr/bin/uicache", X_OK) == 0)
        ? @"/var/jb/usr/bin/uicache"
        : ((access("/cores/binpack/usr/bin/uicache", X_OK) == 0) ? @"/cores/binpack/usr/bin/uicache" : nil);
    if (uicacheBin && access("/Applications/Sileo.app", F_OK) == 0) {
        run_tool(uicacheBin, @[@"-p", @"/Applications/Sileo.app"]);
    }
    if (isA10 && access("/private/etc/rc.d/99_ygr_sshd.sh", X_OK) == 0 && access("/cores/binpack/bin/sh", X_OK) == 0) {
        run_tool(@"/cores/binpack/bin/sh", @[@"/private/etc/rc.d/99_ygr_sshd.sh"]);
    }

    // Restart non-GMR launcher on A9 so launchd brings sshd & ElleKit back while GMR stays up.
    pid_t gmrPid = read_gmr_pid();
    if (!isA10 && gmrPid > 1) {
        native_kill_by_name_except(@[@"ios16_sshd_launcher"], SIGTERM, gmrPid);
    }

    rmdir(JB_ROOT_STASH_DIR);
    rmdir(JB_VAR_STASH_DIR);
    ensure_rootfs_ro();

    NSMutableDictionary *res = [@{
        @"ok": @YES,
        @"jb_removed": @NO,
        @"needs_userspace_reboot": @(!isA10)
    } mutableCopy];
    if (isA10) {
        res[@"needs_tethered_reboot"] = @YES;
    }
    print_json(res);
    return 0;
}

static int cmd_userspace_reboot(void) {
    if (is_a10_host()) {
        print_json(@{
            @"ok": @NO,
            @"error": @"Userspace reboot is disabled on iPhone 7/7 Plus because BCM4355 Wi-Fi cannot restart without a kernel reset. Run Tethered Boot from your computer instead."
        });
        return 1;
    }
    typedef int (*reboot3_fn_t)(uint64_t howto);
    reboot3_fn_t fn = (reboot3_fn_t)dlsym(RTLD_DEFAULT, "reboot3");
    if (!fn) {
        print_json(@{@"ok": @NO, @"error": @"reboot3 unavailable in libSystem"});
        return 1;
    }
    int rc = fn(0x2000000000000000ULL);
    if (rc != 0) {
        print_json(@{@"ok": @NO, @"error": [NSString stringWithFormat:@"Userspace reboot failed (rc=%d, errno=%d)", rc, errno]});
        return 1;
    }
    print_json(@{@"ok": @YES});
    fflush(stdout);
    return 0;
}

static int cmd_uicache(void) {
    NSString *uicacheBin = nil;
    if (access("/var/jb/usr/bin/uicache", X_OK) == 0) {
        uicacheBin = @"/var/jb/usr/bin/uicache";
    } else if (access("/cores/binpack/usr/bin/uicache", X_OK) == 0) {
        uicacheBin = @"/cores/binpack/usr/bin/uicache";
    }
    if (!uicacheBin) {
        print_json(@{@"ok": @NO, @"error": @"uicache binary not found"});
        return 1;
    }
    int rc = run_tool(uicacheBin, @[@"-a"]);
    if (rc != 0) {
        print_json(@{@"ok": @NO, @"error": [NSString stringWithFormat:@"uicache failed (rc=%d)", rc]});
        return 1;
    }
    print_json(@{@"ok": @YES, @"tool": uicacheBin});
    return 0;
}

static int cmd_reboot(void) {
    NSString *rebootBin = (access("/sbin/reboot", X_OK) == 0) ? @"/sbin/reboot" : ((access("/cores/binpack/sbin/reboot", X_OK) == 0) ? @"/cores/binpack/sbin/reboot" : nil);
    print_json(@{@"ok": @YES, @"rebooting": @YES});
    fflush(stdout);
    if (rebootBin) {
        run_tool(rebootBin, @[]);
    }
    reboot(0);
    return 0;
}

static int cmd_respring(BOOL withBackboard) {
    if (is_a10_host()) {
        // Never kill backboardd on A10 iOS 18 or the screen stays black.
        // launchctl kickstart returns 32 (Broken pipe) and SpringBoard ignores SIGTERM on 22H390.
        NSString *ka = resolve_tool_path(@"killall");
        int rc = -1;
        if (ka) {
            rc = run_tool(ka, @[@"-9", @"SpringBoard"]);
        }
        if (rc != 0) {
            rc = (native_kill_by_name(@[@"SpringBoard"], SIGKILL) > 0) ? 0 : -1;
        }
        if (rc != 0) {
            print_json(@{@"ok": @NO, @"error": @"SpringBoard restart failed"});
            return 1;
        }
        print_json(@{
            @"ok": @YES,
            @"springboard_only": @YES,
            @"full_boot_may_be_required": @(withBackboard)
        });
        return 0;
    }
    NSString *ka = resolve_tool_path(@"killall");
    int rc = -1;
    if (withBackboard) {
        if (ka) rc = run_tool(ka, @[@"-9", @"cfprefsd", @"backboardd", @"SpringBoard"]);
        else rc = (native_kill_by_name(@[@"cfprefsd", @"backboardd", @"SpringBoard"], SIGKILL) > 0) ? 0 : -1;
    } else if (ka) {
        rc = run_tool(ka, @[@"-9", @"cfprefsd", @"SpringBoard"]);
    } else {
        rc = (native_kill_by_name(@[@"cfprefsd", @"SpringBoard"], SIGKILL) > 0) ? 0 : -1;
    }
    if (rc != 0) {
        print_json(@{@"ok": @NO, @"error": [NSString stringWithFormat:@"Respring command exited with code %d", rc]});
        return 1;
    }
    print_json(@{@"ok": @YES});
    return 0;
}

static NSString *sha256_file_hex(NSString *path) {
    NSData *d = [NSData dataWithContentsOfFile:path];
    if (!d) return nil;
    uint8_t digest[CC_SHA256_DIGEST_LENGTH];
    CC_SHA256(d.bytes, (CC_LONG)d.length, digest);
    NSMutableString *s = [NSMutableString stringWithCapacity:64];
    for (int i = 0; i < CC_SHA256_DIGEST_LENGTH; i++) [s appendFormat:@"%02x", digest[i]];
    return s;
}

static void spawn_detached_relaunch_app(void);

static BOOL is_valid_sha256_hex(NSString *s) {
    if (s.length != 64) return NO;
    const char *p = s.UTF8String;
    if (!p) return NO;
    for (int i = 0; i < 64; i++) {
        char c = p[i];
        BOOL ok = (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F');
        if (!ok) return NO;
    }
    return YES;
}

static int cmd_self_update(NSString *zipPath, NSString *expectedSha, BOOL autoRelaunch) {
    if (!is_valid_sha256_hex(expectedSha)) {
        print_json(@{@"ok": @NO, @"error": @"Update archive missing valid SHA-256 checksum"});
        return 1;
    }
    NSString *got = sha256_file_hex(zipPath);
    if (!got || ![got.lowercaseString isEqualToString:expectedSha.lowercaseString]) {
        print_json(@{@"ok": @NO, @"error": @"Update archive SHA-256 verification failed"});
        return 1;
    }
    NSString *tmpDir = [NSString stringWithFormat:@"/tmp/yg_upd_%u", arc4random()];
    NSString *errStr = nil;
    if (!extract_zip_to_dir(zipPath, tmpDir, &errStr)) {
        [[NSFileManager defaultManager] removeItemAtPath:tmpDir error:nil];
        print_json(@{@"ok": @NO, @"error": errStr ?: @"Update ZIP extraction failed"});
        return 1;
    }

    NSFileManager *fm = [NSFileManager defaultManager];
    NSString *srcApp = [tmpDir stringByAppendingPathComponent:@"yigitzra1n.app"];
    if (![fm fileExistsAtPath:[srcApp stringByAppendingPathComponent:@"yigitzra1n"]] ||
        ![fm fileExistsAtPath:[srcApp stringByAppendingPathComponent:@"Info.plist"]]) {
        [fm removeItemAtPath:tmpDir error:nil];
        print_json(@{@"ok": @NO, @"error": @"Update package missing yigitzra1n.app bundle"});
        return 1;
    }

    ensure_rootfs_rw();
    NSString *dstNew = @"/Applications/yigitzra1n.app.new";
    NSString *dstOld = @"/Applications/yigitzra1n.app.old";
    NSString *dstApp = @"/Applications/yigitzra1n.app";
    [fm removeItemAtPath:dstNew error:nil];
    [fm removeItemAtPath:dstOld error:nil];
    if (![fm moveItemAtPath:srcApp toPath:dstNew error:nil]) {
        [fm removeItemAtPath:tmpDir error:nil];
        ensure_rootfs_ro();
        print_json(@{@"ok": @NO, @"error": @"Failed to stage updated app bundle"});
        return 1;
    }
    chown_recursive(dstNew, 0, 0);
    chmod([dstNew stringByAppendingPathComponent:@"yigitzra1n"].UTF8String, 0755);
    chmod([dstNew stringByAppendingPathComponent:@"yigitzra1n-helper"].UTF8String, 0755);

    if ([fm fileExistsAtPath:dstApp]) {
        rename(dstApp.UTF8String, dstOld.UTF8String);
    }
    if (rename(dstNew.UTF8String, dstApp.UTF8String) != 0) {
        if ([fm fileExistsAtPath:dstOld]) rename(dstOld.UTF8String, dstApp.UTF8String);
        [fm removeItemAtPath:tmpDir error:nil];
        ensure_rootfs_ro();
        print_json(@{@"ok": @NO, @"error": @"Failed to swap updated app bundle"});
        return 1;
    }
    [fm removeItemAtPath:dstOld error:nil];
    [fm removeItemAtPath:tmpDir error:nil];
    if ([zipPath hasPrefix:@"/tmp/yg_app_update_"]) {
        [fm removeItemAtPath:zipPath error:nil];
    }
    BOOL sbSynced = sync_embedded_sb_dylib_if_needed(dstApp);
    ensure_gmr_launchd_interactive_plist();
    ensure_rootfs_ro();
    if (!is_a10_host() && access("/var/jb/usr/bin/uicache", X_OK) == 0) {
        run_tool(@"/var/jb/usr/bin/uicache", @[@"-p", dstApp]);
    }
    print_json(@{@"ok": @YES, @"sb_dylib_synced": @(sbSynced)});
    fflush(stdout);
    if (autoRelaunch) {
        spawn_detached_relaunch_app();
    }
    return 0;
}

static BOOL is_allowed_crash_name(NSString *name) {
    if (!name.length || [name hasPrefix:@"."]) return NO;
    NSString *low = name.lowercaseString;
    NSArray<NSString *> *exts = @[@".ips", @".ips.synced", @".crash", @".panic", @".log", @".diag", @".analytics"];
    for (NSString *e in exts) {
        if ([low hasSuffix:e]) return YES;
    }
    return NO;
}

static NSString *classify_crash_name(NSString *name) {
    NSString *low = name.lowercaseString;
    if ([low hasPrefix:@"panic-full"] || [low hasPrefix:@"panic-base"] || [low containsString:@"panic"]) {
        return @"panic";
    }
    if ([low hasSuffix:@".ips"] || [low hasSuffix:@".ips.synced"] || [low hasSuffix:@".crash"]) {
        return @"crash";
    }
    return @"log";
}

static int cmd_crash_logs(void) {
    NSArray<NSString *> *dirs = @[
        @"/private/var/mobile/Library/Logs/CrashReporter",
        @"/private/var/mobile/Library/Logs/CrashReporter/Panics",
        @"/private/var/mobile/Library/Logs/CrashReporter/Retired",
        @"/Library/Logs/CrashReporter"
    ];
    NSFileManager *fm = [NSFileManager defaultManager];
    NSMutableArray<NSDictionary *> *items = [NSMutableArray array];
    NSMutableSet<NSString *> *seen = [NSMutableSet set];
    for (NSString *dir in dirs) {
        NSArray<NSString *> *entries = [fm contentsOfDirectoryAtPath:dir error:nil];
        if (!entries) continue;
        for (NSString *name in entries) {
            if (!is_allowed_crash_name(name)) continue;
            NSString *full = [dir stringByAppendingPathComponent:name];
            if ([seen containsObject:full]) continue;
            [seen addObject:full];
            struct stat st;
            if (lstat(full.UTF8String, &st) != 0) continue;
            if (!S_ISREG(st.st_mode) || st.st_size <= 0) continue;
            [items addObject:@{
                @"name": name,
                @"path": full,
                @"size": @((long long)st.st_size),
                @"mtime": @((long long)st.st_mtime),
                @"category": classify_crash_name(name)
            }];
        }
    }
    [items sortUsingComparator:^NSComparisonResult(NSDictionary *a, NSDictionary *b) {
        long long ma = [a[@"mtime"] longLongValue];
        long long mb = [b[@"mtime"] longLongValue];
        if (ma != mb) return (mb > ma) ? NSOrderedDescending : NSOrderedAscending;
        return [a[@"name"] compare:b[@"name"]];
    }];
    if (items.count > 150) {
        [items removeObjectsInRange:NSMakeRange(150, items.count - 150)];
    }
    print_json(@{@"ok": @YES, @"logs": items});
    return 0;
}

static int cmd_read_crash_log(NSString *path) {
    if (!path.length || [path containsString:@".."] || [path containsString:@"\n"]) {
        fprintf(stderr, "Invalid crash log path\n");
        return 1;
    }
    NSArray<NSString *> *allowed = @[
        @"/private/var/mobile/Library/Logs/CrashReporter/",
        @"/var/mobile/Library/Logs/CrashReporter/",
        @"/Library/Logs/CrashReporter/"
    ];
    BOOL okPref = NO;
    for (NSString *p in allowed) {
        if ([path hasPrefix:p]) { okPref = YES; break; }
    }
    if (!okPref || !is_allowed_crash_name(path.lastPathComponent)) {
        fprintf(stderr, "Path not allowed\n");
        return 1;
    }
    struct stat st;
    if (lstat(path.UTF8String, &st) != 0 || !S_ISREG(st.st_mode)) {
        fprintf(stderr, "File not found\n");
        return 1;
    }
    if (st.st_size <= 0 || st.st_size > 5 * 1024 * 1024) {
        fprintf(stderr, "File size out of bounds\n");
        return 1;
    }
    NSData *d = [NSData dataWithContentsOfFile:path];
    if (!d) {
        fprintf(stderr, "Failed reading file\n");
        return 1;
    }
    fwrite(d.bytes, 1, d.length, stdout);
    fflush(stdout);
    return 0;
}

static NSString *utc_now_iso_str(void) {
    time_t now = time(NULL);
    struct tm g;
    gmtime_r(&now, &g);
    char buf[32];
    strftime(buf, sizeof(buf), "%Y-%m-%dT%H:%M:%SZ", &g);
    return [NSString stringWithUTF8String:buf];
}

static NSInteger compare_dot_versions(NSString *a, NSString *b) {
    NSArray<NSString *> *pa = [[a ?: @"" stringByTrimmingCharactersInSet:[NSCharacterSet characterSetWithCharactersInString:@"vV "]] componentsSeparatedByString:@"."];
    NSArray<NSString *> *pb = [[b ?: @"" stringByTrimmingCharactersInSet:[NSCharacterSet characterSetWithCharactersInString:@"vV "]] componentsSeparatedByString:@"."];
    NSUInteger n = MAX(pa.count, pb.count);
    for (NSUInteger i = 0; i < n; i++) {
        NSInteger va = (i < pa.count) ? pa[i].integerValue : 0;
        NSInteger vb = (i < pb.count) ? pb[i].integerValue : 0;
        if (va != vb) return (va > vb) ? 1 : -1;
    }
    return 0;
}

static uint32_t yg_read_be32(const uint8_t *p) {
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) | ((uint32_t)p[2] << 8) | (uint32_t)p[3];
}

static void yg_write_be32(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)((v >> 24) & 0xFF);
    p[1] = (uint8_t)((v >> 16) & 0xFF);
    p[2] = (uint8_t)((v >> 8) & 0xFF);
    p[3] = (uint8_t)(v & 0xFF);
}

static void yg_write_be64(uint8_t *p, uint64_t v) {
    yg_write_be32(p, (uint32_t)(v >> 32));
    yg_write_be32(p + 4, (uint32_t)(v & 0xFFFFFFFFULL));
}

static BOOL inject_weak_dylib_and_adhoc_sign(NSString *binPath,
                                             NSString *dylibPath,
                                             NSString *defaultIdent,
                                             NSString *backupPath,
                                             NSString **errOut) {
    struct stat st;
    if (stat(binPath.UTF8String, &st) != 0 || !S_ISREG(st.st_mode)) {
        if (errOut) *errOut = [NSString stringWithFormat:@"Binary not found: %@", binPath];
        return NO;
    }

    NSString *readPath = binPath;
    if (backupPath.length) {
        NSData *curData = [NSData dataWithContentsOfFile:binPath];
        const char *dCStr = dylibPath.UTF8String;
        BOOL curHasDylib = (curData.length >= sizeof(struct mach_header_64) &&
                            memmem(curData.bytes, MIN(curData.length, (NSUInteger)65536), dCStr, strlen(dCStr)) != NULL);
        if (!curHasDylib && [[NSFileManager defaultManager] fileExistsAtPath:backupPath]) {
            readPath = backupPath;
        }
    }

    NSMutableData *data = [NSMutableData dataWithContentsOfFile:readPath];
    if (!data || data.length < sizeof(struct mach_header_64)) {
        if (errOut) *errOut = [NSString stringWithFormat:@"Failed reading Mach-O: %@", readPath];
        return NO;
    }

    uint8_t *bytes = (uint8_t *)data.mutableBytes;
    struct mach_header_64 *mh = (struct mach_header_64 *)bytes;
    if (mh->magic != MH_MAGIC_64) {
        if (errOut) *errOut = [NSString stringWithFormat:@"Not a 64-bit Mach-O: %@", binPath];
        return NO;
    }

    uint32_t hdrSize = sizeof(struct mach_header_64);
    uint32_t ncmds = mh->ncmds;
    uint32_t sizeofcmds = mh->sizeofcmds;
    if ((uint64_t)hdrSize + sizeofcmds > data.length) {
        if (errOut) *errOut = @"Corrupt Mach-O load commands";
        return NO;
    }

    const char *dylibCStr = dylibPath.UTF8String;
    size_t dylibLen = strlen(dylibCStr);
    BOOL hasDylib = (memmem(bytes + hdrSize, sizeofcmds, dylibCStr, dylibLen) != NULL);

    uint32_t minSecOff = (uint32_t)data.length;
    uint64_t textFileSize = 0;
    uint32_t linkeditLcOff = 0;
    uint32_t csLcOff = 0;
    uint32_t origCsOff = 0;
    uint32_t origCsSize = 0;

    uint32_t off = hdrSize;
    for (uint32_t i = 0; i < ncmds; i++) {
        if (off + sizeof(struct load_command) > hdrSize + sizeofcmds) break;
        struct load_command *lc = (struct load_command *)(bytes + off);
        if (lc->cmdsize < sizeof(struct load_command) || off + lc->cmdsize > hdrSize + sizeofcmds) break;
        if (lc->cmd == LC_SEGMENT_64 && lc->cmdsize >= sizeof(struct segment_command_64)) {
            struct segment_command_64 *seg = (struct segment_command_64 *)(bytes + off);
            if (strncmp(seg->segname, "__TEXT", 16) == 0) {
                textFileSize = seg->filesize;
            } else if (strncmp(seg->segname, "__LINKEDIT", 16) == 0) {
                linkeditLcOff = off;
            }
            uint32_t secStart = off + (uint32_t)sizeof(struct segment_command_64);
            for (uint32_t s = 0; s < seg->nsects; s++) {
                uint32_t sOff = secStart + s * (uint32_t)sizeof(struct section_64);
                if (sOff + sizeof(struct section_64) > off + lc->cmdsize) break;
                struct section_64 *sec = (struct section_64 *)(bytes + sOff);
                if (sec->offset > 0 && sec->offset < minSecOff) {
                    minSecOff = sec->offset;
                }
            }
        } else if (lc->cmd == LC_CODE_SIGNATURE && lc->cmdsize >= sizeof(struct linkedit_data_command)) {
            struct linkedit_data_command *cs = (struct linkedit_data_command *)(bytes + off);
            csLcOff = off;
            origCsOff = cs->dataoff;
            origCsSize = cs->datasize;
        }
        off += lc->cmdsize;
    }

    if (linkeditLcOff == 0) {
        if (errOut) *errOut = @"Missing __LINKEDIT segment";
        return NO;
    }

    BOOL isCoreTelephony = [defaultIdent isEqualToString:@"com.apple.coretelephony"];
    BOOL readingLiveBin = [readPath isEqualToString:binPath];
    NSString *identStr = defaultIdent;
    NSString *existingIdent = nil;
    NSData *xmlEntBlob = nil;
    NSData *derEntBlob = nil;
    NSDictionary *xmlEntDict = nil;
    BOOL derStructOk = NO;
    BOOL existingAdhoc = NO;

    if (origCsOff > 0 && origCsSize >= 12 && (uint64_t)origCsOff + origCsSize <= data.length) {
        const uint8_t *sb = bytes + origCsOff;
        if (yg_read_be32(sb) == 0xFADE0CC0U) {
            uint32_t count = yg_read_be32(sb + 8);
            for (uint32_t i = 0; i < count && (12 + (i + 1) * 8) <= origCsSize; i++) {
                uint32_t stype = yg_read_be32(sb + 12 + i * 8);
                uint32_t boff = yg_read_be32(sb + 12 + i * 8 + 4);
                if (boff + 8 > origCsSize) continue;
                uint32_t bmagic = yg_read_be32(sb + boff);
                uint32_t blen = yg_read_be32(sb + boff + 4);
                if (blen < 8 || boff + blen > origCsSize) continue;
                if (stype == 0 && bmagic == 0xFADE0C02U && blen >= 44) {
                    uint32_t cflags = yg_read_be32(sb + boff + 12);
                    existingAdhoc = ((cflags & 0x2U) != 0);
                    uint32_t ioff = yg_read_be32(sb + boff + 20);
                    if (ioff >= 44 && ioff < blen) {
                        const char *idPtr = (const char *)(sb + boff + ioff);
                        size_t maxLen = blen - ioff;
                        size_t n = strnlen(idPtr, maxLen);
                        if (n > 0 && n < maxLen) {
                            NSString *parsed = [[NSString alloc] initWithBytes:idPtr length:n encoding:NSUTF8StringEncoding];
                            if (parsed.length) {
                                existingIdent = parsed;
                                if (!isCoreTelephony) {
                                    identStr = parsed;
                                }
                            }
                        }
                    }
                } else if (stype == 5 && bmagic == 0xFADE7171U && blen > 8) {
                    xmlEntBlob = [NSData dataWithBytes:(sb + boff) length:blen];
                    NSData *xmlPayload = [NSData dataWithBytes:(sb + boff + 8) length:(blen - 8)];
                    id plistObj = [NSPropertyListSerialization propertyListWithData:xmlPayload options:NSPropertyListImmutable format:NULL error:nil];
                    if ([plistObj isKindOfClass:[NSDictionary class]]) {
                        xmlEntDict = (NSDictionary *)plistObj;
                    }
                } else if (stype == 7 && bmagic == 0xFADE7172U && blen > 10) {
                    const uint8_t *dp = sb + boff + 8;
                    size_t dlen = blen - 8;
                    uint8_t dtag = dp[0];
                    uint8_t dfirst = dp[1];
                    size_t dhdr = 0, dcontent = 0;
                    BOOL okLen = NO;
                    if (dtag == 0x30 || dtag == 0x31 || dtag == 0x70) {
                        if (dfirst < 0x80) {
                            dhdr = 2; dcontent = dfirst; okLen = YES;
                        } else if (dfirst != 0x80) {
                            uint8_t nb = dfirst & 0x7FU;
                            if (nb >= 1 && nb <= 4 && (size_t)(2 + nb) <= dlen && dp[2] != 0) {
                                for (uint8_t bi = 0; bi < nb; bi++) dcontent = (dcontent << 8) | dp[2 + bi];
                                if (dcontent >= 0x80) { dhdr = 2 + nb; okLen = YES; }
                            }
                        }
                    }
                    if (okLen && dcontent > 0 && (dhdr + dcontent == dlen)) {
                        derEntBlob = [NSData dataWithBytes:(sb + boff) length:blen];
                        derStructOk = YES;
                    }
                }
            }
        }
    }

    if (isCoreTelephony) {
        BOOL xmlOk = [xmlEntDict[@"application-identifier"] isEqual:@"com.apple.coretelephony"]
            && [xmlEntDict[@"seatbelt-profiles"] isKindOfClass:[NSArray class]]
            && [(NSArray *)xmlEntDict[@"seatbelt-profiles"] containsObject:@"CommCenter"];
        if (!xmlEntBlob || !derEntBlob || !xmlOk || !derStructOk) {
            if (errOut) *errOut = @"Missing or invalid XML/DER entitlements on CommCenter; refusing to re-sign";
            return NO;
        }
        if (!readingLiveBin && (hasDylib || ![existingIdent isEqualToString:@"com.apple.coretelephony"])) {
            if (errOut) *errOut = @"Contaminated or invalid CommCenter backup; refusing to use it";
            return NO;
        }
    }

    BOOL identOk = !isCoreTelephony || [existingIdent isEqualToString:@"com.apple.coretelephony"];
    if (readingLiveBin && hasDylib && existingAdhoc && identOk) {
        return YES;
    }

    if (backupPath.length) {
        NSFileManager *fm = [NSFileManager defaultManager];
        if (![fm fileExistsAtPath:backupPath]) {
            if (isCoreTelephony) {
                if (hasDylib || ![existingIdent isEqualToString:@"com.apple.coretelephony"] || !xmlEntBlob || !derEntBlob) {
                    if (errOut) *errOut = @"Missing clean stock CommCenter backup; refusing to save modified binary as backup";
                    return NO;
                }
            }
            NSError *mkErr = nil;
            [fm createDirectoryAtPath:[backupPath stringByDeletingLastPathComponent] withIntermediateDirectories:YES attributes:nil error:&mkErr];
            NSError *cpErr = nil;
            if (![fm copyItemAtPath:binPath toPath:backupPath error:&cpErr] && isCoreTelephony) {
                if (errOut) *errOut = [NSString stringWithFormat:@"Failed creating backup %@: %@", backupPath, cpErr.localizedDescription ?: @"copy error"];
                return NO;
            }
        }
    }

    // 1. Inject LC_LOAD_WEAK_DYLIB if missing
    if (!hasDylib) {
        uint32_t lcSize = (uint32_t)((sizeof(struct dylib_command) + dylibLen + 1 + 7) & ~7ULL);
        uint32_t endCmds = hdrSize + sizeofcmds;
        if (minSecOff < endCmds || (minSecOff - endCmds) < lcSize) {
            if (errOut) *errOut = @"Insufficient Mach-O header padding for dylib injection";
            return NO;
        }
        struct dylib_command dc;
        memset(&dc, 0, sizeof(dc));
        dc.cmd = LC_LOAD_WEAK_DYLIB;
        dc.cmdsize = lcSize;
        dc.dylib.name.offset = sizeof(struct dylib_command);
        dc.dylib.timestamp = 2;
        dc.dylib.current_version = 0x10000;
        dc.dylib.compatibility_version = 0x10000;
        memset(bytes + endCmds, 0, lcSize);
        memcpy(bytes + endCmds, &dc, sizeof(dc));
        memcpy(bytes + endCmds + sizeof(struct dylib_command), dylibCStr, dylibLen + 1);
        ncmds += 1;
        sizeofcmds += lcSize;
        mh->ncmds = ncmds;
        mh->sizeofcmds = sizeofcmds;
    }

    // 2. Ensure LC_CODE_SIGNATURE exists
    if (csLcOff == 0) {
        uint32_t lcSize = (uint32_t)sizeof(struct linkedit_data_command);
        uint32_t endCmds = hdrSize + sizeofcmds;
        if (minSecOff < endCmds || (minSecOff - endCmds) < lcSize) {
            if (errOut) *errOut = @"Insufficient Mach-O header padding for LC_CODE_SIGNATURE";
            return NO;
        }
        struct linkedit_data_command cs;
        memset(&cs, 0, sizeof(cs));
        cs.cmd = LC_CODE_SIGNATURE;
        cs.cmdsize = lcSize;
        memcpy(bytes + endCmds, &cs, sizeof(cs));
        csLcOff = endCmds;
        ncmds += 1;
        sizeofcmds += lcSize;
        mh->ncmds = ncmds;
        mh->sizeofcmds = sizeofcmds;
    }

    // 3. Strip previous signature and align codeLimit to 16 bytes
    uint32_t codeLimit = (origCsOff > 0 && origCsOff <= data.length) ? origCsOff : (uint32_t)data.length;
    uint32_t alignedCodeLimit = (codeLimit + 15U) & ~15U;
    [data setLength:codeLimit];
    if (alignedCodeLimit > codeLimit) {
        uint8_t zeros[16] = {0};
        [data appendBytes:zeros length:(alignedCodeLimit - codeLimit)];
    }
    codeLimit = alignedCodeLimit;

    // 4. Compute CodeDirectory + SuperBlob sizes BEFORE hashing page 0
    const char *idCStr = identStr.UTF8String;
    uint32_t idLen = (uint32_t)(strlen(idCStr) + 1);
    uint32_t nSpecialSlots = derEntBlob ? 7U : (xmlEntBlob ? 5U : 0U);
    uint32_t nCodeSlots = (codeLimit + 4095U) / 4096U;
    uint32_t cdHeaderLen = 88U; // CodeDirectory version 0x20400
    uint32_t cdHashOffset = cdHeaderLen + idLen + nSpecialSlots * 32U;
    uint32_t cdLen = cdHashOffset + nCodeSlots * 32U;

    uint32_t blobCount = 1U + (xmlEntBlob ? 1U : 0U) + (derEntBlob ? 1U : 0U);
    uint32_t sbHeaderLen = 12U + blobCount * 8U;
    uint32_t superBlobLen = sbHeaderLen + cdLen + (uint32_t)xmlEntBlob.length + (uint32_t)derEntBlob.length;

    // 5. Update __LINKEDIT and LC_CODE_SIGNATURE BEFORE page hashing
    bytes = (uint8_t *)data.mutableBytes;
    struct segment_command_64 *linkedit = (struct segment_command_64 *)(bytes + linkeditLcOff);
    struct linkedit_data_command *csLc = (struct linkedit_data_command *)(bytes + csLcOff);
    csLc->dataoff = codeLimit;
    csLc->datasize = superBlobLen;
    uint64_t newLinkFileSize = ((uint64_t)codeLimit + superBlobLen) - linkedit->fileoff;
    linkedit->filesize = newLinkFileSize;
    uint64_t newLinkVmSize = (newLinkFileSize + 0x3FFFULL) & ~0x3FFFULL;
    if (newLinkVmSize > linkedit->vmsize) {
        linkedit->vmsize = newLinkVmSize;
    }

    // 6. Build ad-hoc SuperBlob (CS_ADHOC = 0x2, SHA-256)
    NSMutableData *sbData = [NSMutableData dataWithLength:superBlobLen];
    uint8_t *sb = (uint8_t *)sbData.mutableBytes;
    yg_write_be32(sb + 0, 0xFADE0CC0U);
    yg_write_be32(sb + 4, superBlobLen);
    yg_write_be32(sb + 8, blobCount);

    uint32_t idx = 0;
    uint32_t curBlobOff = sbHeaderLen;
    // Slot 0: CodeDirectory
    yg_write_be32(sb + 12 + idx * 8, 0U);
    yg_write_be32(sb + 12 + idx * 8 + 4, curBlobOff);
    uint32_t cdOffInSb = curBlobOff;
    curBlobOff += cdLen;
    idx++;

    uint32_t xmlOffInSb = 0;
    if (xmlEntBlob) {
        yg_write_be32(sb + 12 + idx * 8, 5U);
        yg_write_be32(sb + 12 + idx * 8 + 4, curBlobOff);
        xmlOffInSb = curBlobOff;
        curBlobOff += (uint32_t)xmlEntBlob.length;
        idx++;
    }
    uint32_t derOffInSb = 0;
    if (derEntBlob) {
        yg_write_be32(sb + 12 + idx * 8, 7U);
        yg_write_be32(sb + 12 + idx * 8 + 4, curBlobOff);
        derOffInSb = curBlobOff;
        curBlobOff += (uint32_t)derEntBlob.length;
        idx++;
    }

    uint8_t *cd = sb + cdOffInSb;
    yg_write_be32(cd + 0, 0xFADE0C02U);   // CSMAGIC_CODEDIRECTORY
    yg_write_be32(cd + 4, cdLen);
    yg_write_be32(cd + 8, 0x00020400U);   // version 2.4 (execSeg)
    yg_write_be32(cd + 12, 0x00000002U);  // CS_ADHOC
    yg_write_be32(cd + 16, cdHashOffset);
    yg_write_be32(cd + 20, cdHeaderLen);  // identOffset
    yg_write_be32(cd + 24, nSpecialSlots);
    yg_write_be32(cd + 28, nCodeSlots);
    yg_write_be32(cd + 32, codeLimit);
    cd[36] = 32;  // SHA-256 hashSize
    cd[37] = 2;   // CS_HASHTYPE_SHA256
    cd[38] = 0;   // platform
    cd[39] = 12;  // 2^12 = 4096 pageSize
    yg_write_be32(cd + 40, 0);
    yg_write_be32(cd + 44, 0);
    yg_write_be32(cd + 48, 0);
    yg_write_be32(cd + 52, 0);
    yg_write_be64(cd + 56, 0);
    yg_write_be64(cd + 64, 0);
    yg_write_be64(cd + 72, textFileSize);
    struct mach_header_64 *mhCur = (struct mach_header_64 *)bytes;
    yg_write_be64(cd + 80, (mhCur->filetype == MH_EXECUTE) ? 1ULL : 0ULL); // CS_EXECSEG_MAIN_BINARY only for MH_EXECUTE
    memcpy(cd + cdHeaderLen, idCStr, idLen);

    if (xmlEntBlob) {
        memcpy(sb + xmlOffInSb, xmlEntBlob.bytes, xmlEntBlob.length);
        CC_SHA256(xmlEntBlob.bytes, (CC_LONG)xmlEntBlob.length, cd + cdHashOffset - 5U * 32U);
    }
    if (derEntBlob) {
        memcpy(sb + derOffInSb, derEntBlob.bytes, derEntBlob.length);
        CC_SHA256(derEntBlob.bytes, (CC_LONG)derEntBlob.length, cd + cdHashOffset - 7U * 32U);
    }

    for (uint32_t p = 0; p < nCodeSlots; p++) {
        uint32_t pOff = p * 4096U;
        uint32_t chunk = (codeLimit - pOff > 4096U) ? 4096U : (codeLimit - pOff);
        CC_SHA256(bytes + pOff, (CC_LONG)chunk, cd + cdHashOffset + p * 32U);
    }

    [data appendData:sbData];

    // 7. Atomically install preserving original uid/gid & 0755 permissions
    NSString *tmpPath = [binPath stringByAppendingString:@".ygpatch"];
    if (![data writeToFile:tmpPath atomically:NO]) {
        if (errOut) *errOut = [NSString stringWithFormat:@"Failed writing %@", tmpPath];
        return NO;
    }
    chown(tmpPath.UTF8String, st.st_uid, st.st_gid);
    chmod(tmpPath.UTF8String, 0755);
    if (rename(tmpPath.UTF8String, binPath.UTF8String) != 0) {
        unlink(tmpPath.UTF8String);
        if (errOut) *errOut = [NSString stringWithFormat:@"Failed replacing %@ (errno=%d)", binPath, errno];
        return NO;
    }
    return YES;
}

static BOOL patch_a10_tipsd_binary(NSString **errOut) {
    NSFileManager *fm = [NSFileManager defaultManager];
    NSString *tipsdBin = @"/usr/libexec/tipsd";
    NSString *pErr = nil;
    if (!inject_weak_dylib_and_adhoc_sign(tipsdBin, @"/usr/lib/libygr_tipsmodel.dylib", @"com.apple.tipsd", @"/usr/local/share/backups/tipsd.orig", &pErr)) {
        if (errOut) *errOut = pErr ?: @"Failed patching tipsd";
        return NO;
    }
    NSMutableArray<NSString *> *appTargets = [NSMutableArray array];
    if ([fm fileExistsAtPath:@"/Applications/Tips.app/Tips"]) {
        [appTargets addObject:@"/Applications/Tips.app/Tips"];
    }
    NSString *appsRoot = @"/private/var/containers/Bundle/Application";
    for (NSString *uuid in ([fm contentsOfDirectoryAtPath:appsRoot error:nil] ?: @[])) {
        NSString *cand = [[appsRoot stringByAppendingPathComponent:uuid] stringByAppendingPathComponent:@"Tips.app/Tips"];
        if ([fm fileExistsAtPath:cand]) {
            [appTargets addObject:cand];
        }
    }
    for (NSString *binPath in appTargets) {
        NSString *bak = [binPath hasPrefix:@"/Applications/"]
            ? @"/usr/local/share/backups/Tips.orig"
            : @"/usr/local/share/backups/Tips.container.orig";
        NSString *appErr = nil;
        if (!inject_weak_dylib_and_adhoc_sign(binPath, @"/usr/lib/libygr_tipsmodel.dylib", @"com.apple.tips", bak, &appErr)) {
            if (errOut) *errOut = appErr ?: @"Failed patching Tips.app";
            return NO;
        }
    }
    NSString *cacheDir = @"/private/var/mobile/Library/Caches/com.apple.tipsd";
    for (NSString *item in ([fm contentsOfDirectoryAtPath:cacheDir error:nil] ?: @[])) {
        [fm removeItemAtPath:[cacheDir stringByAppendingPathComponent:item] error:nil];
    }
    run_killall_names(@[@"Tips", @"tipsd"]);
    return YES;
}

static BOOL patch_a10_audiomxd_binary(NSString **errOut) {
    NSString *bin = @"/usr/libexec/audiomxd";
    NSString *pErr = nil;
    if (!inject_weak_dylib_and_adhoc_sign(bin, @"/usr/lib/libygr_audiofix.dylib", @"com.apple.audiomxd", @"/usr/local/share/backups/audiomxd.orig", &pErr)) {
        if (errOut) *errOut = pErr ?: @"Failed patching audiomxd";
        return NO;
    }
    run_killall_names(@[@"audiomxd"]);
    return YES;
}

static BOOL patch_posterboard_alpha(NSString **errOut) {
    NSString *pbBin = @"/Applications/PosterBoard.app/PosterBoard";
    NSString *pbBak = @"/usr/local/share/backups/PosterBoard.orig";
    if (![[NSFileManager defaultManager] fileExistsAtPath:pbBin]) {
        if (errOut) *errOut = @"PosterBoard binary not found";
        return NO;
    }
    run_killall_names(@[@"PosterBoard", @"CollectionsPoster"]);
    NSString *pErr = nil;
    if (!inject_weak_dylib_and_adhoc_sign(pbBin, @"/usr/lib/libn71m_posterfix.dylib", @"com.apple.PosterBoard", pbBak, &pErr)) {
        if (errOut) *errOut = pErr ?: @"Failed patching PosterBoard";
        return NO;
    }
    NSString *container = find_posterboard_container();
    if (container.length > 0) {
        NSFileManager *fm = [NSFileManager defaultManager];
        NSDirectoryEnumerator *en = [fm enumeratorAtPath:container];
        NSString *rel = nil;
        while ((rel = [en nextObject])) {
            NSString *fn = [rel lastPathComponent];
            if ([fn hasSuffix:@".atx"] &&
                ([fn containsString:@"FLOATING_LAYER"] || [fn containsString:@"floatingLayerOnly"])) {
                NSString *full = [container stringByAppendingPathComponent:rel];
                unlink(full.UTF8String);
            }
        }
    }
    run_killall_names(@[@"PosterBoard", @"CollectionsPoster", @"PhotosPosterProvider"]);
    return YES;
}

static BOOL patch_all_mobile_notes_binaries(NSString **errOut) {
    NSFileManager *fm = [NSFileManager defaultManager];
    NSMutableArray<NSString *> *targets = [NSMutableArray array];
    if ([fm fileExistsAtPath:@"/Applications/MobileNotes.app/MobileNotes"]) {
        [targets addObject:@"/Applications/MobileNotes.app/MobileNotes"];
    }
    NSString *appsRoot = @"/private/var/containers/Bundle/Application";
    for (NSString *uuid in ([fm contentsOfDirectoryAtPath:appsRoot error:nil] ?: @[])) {
        NSString *cand = [[appsRoot stringByAppendingPathComponent:uuid] stringByAppendingPathComponent:@"MobileNotes.app/MobileNotes"];
        if ([fm fileExistsAtPath:cand]) {
            [targets addObject:cand];
        }
    }
    if (targets.count == 0) {
        return YES; // Notes app not installed
    }
    run_tool(@"/var/jb/usr/bin/killall", @[@"-9", @"MobileNotes"]);
    for (NSString *binPath in targets) {
        NSString *bak = [binPath hasPrefix:@"/Applications/"]
            ? @"/usr/local/share/backups/MobileNotes.orig"
            : @"/usr/local/share/backups/MobileNotes.container.orig";
        NSString *pErr = nil;
        if (!inject_weak_dylib_and_adhoc_sign(binPath, @"/usr/lib/libn71m_notesfix.dylib", @"com.apple.mobilenotes", bak, &pErr)) {
            if (errOut) *errOut = pErr ?: @"Failed patching MobileNotes";
            return NO;
        }
    }
    run_tool(@"/var/jb/usr/bin/killall", @[@"-9", @"MobileNotes"]);
    return YES;
}

static NSDictionary *inspect_carrier_trees_summary(void) {
    NSFileManager *fm = [NSFileManager defaultManager];
    NSString *(^treeType)(NSString *) = ^NSString *(NSString *path) {
        struct stat st;
        if (lstat(path.UTF8String, &st) != 0) return @"missing";
        if (S_ISLNK(st.st_mode)) return @"symlink";
        if (S_ISDIR(st.st_mode)) return @"dir";
        return @"other";
    };
    BOOL enumFailed = NO;
    BOOL *enumFailedPtr = &enumFailed;
    NSUInteger (^countNSeries)(NSString *) = ^NSUInteger(NSString *root) {
        NSUInteger cnt = 0;
        NSError *rootErr = nil;
        NSArray<NSString *> *entries = [fm contentsOfDirectoryAtPath:root error:&rootErr];
        if (!entries || rootErr) {
            *enumFailedPtr = YES;
            return 0;
        }
        for (NSString *entry in entries) {
            NSString *bPath = [root stringByAppendingPathComponent:entry];
            struct stat bst;
            if (lstat(bPath.UTF8String, &bst) != 0 || !S_ISDIR(bst.st_mode)) continue;
            for (NSString *sDir in @[bPath, [bPath stringByAppendingPathComponent:@"signatures"]]) {
                struct stat sst;
                if (lstat(sDir.UTF8String, &sst) != 0 || !S_ISDIR(sst.st_mode)) continue;
                NSError *subErr = nil;
                NSArray<NSString *> *files = [fm contentsOfDirectoryAtPath:sDir error:&subErr];
                if (!files || subErr) {
                    *enumFailedPtr = YES;
                    continue;
                }
                for (NSString *fn in files) {
                    NSString *low = fn.lowercaseString;
                    if ([low hasPrefix:@"overrides_n71"] || [low hasPrefix:@"overrides_n66"]) {
                        cnt++;
                    }
                }
            }
        }
        return cnt;
    };
    NSString *cbPath = @"/System/Library/Carrier Bundles/iPhone";
    NSString *cnPath = @"/System/Library/CountryBundles/iPhone";
    NSString *cbType = treeType(cbPath);
    NSString *cnType = treeType(cnPath);
    NSUInteger cbN = [cbType isEqualToString:@"dir"] ? countNSeries(cbPath) : 0;
    NSUInteger cnN = [cnType isEqualToString:@"dir"] ? countNSeries(cnPath) : 0;
    NSString *status = @"ok_clean_donor_shape";
    if (![cbType isEqualToString:@"dir"] || ![cnType isEqualToString:@"dir"]) {
        NSString *tgt = [cnType isEqualToString:@"symlink"] ? ([fm destinationOfSymbolicLinkAtPath:cnPath error:nil] ?: @"") : @"";
        status = tgt.length
            ? [NSString stringWithFormat:@"invalid(cb=%@,cn=%@->%@)", cbType, cnType, tgt]
            : [NSString stringWithFormat:@"invalid(cb=%@,cn=%@)", cbType, cnType];
    } else if (enumFailed) {
        status = @"error(enumeration_failed)";
    } else if (cbN > 0) {
        status = [NSString stringWithFormat:@"needs_review(carrier_n_overrides=%lu)", (unsigned long)cbN];
    }
    return @{
        @"carrier_tree_status": status,
        @"carrier_n_overrides": @(cbN),
        @"country_n_overrides": @(cnN),
    };
}

static BOOL patch_commcenter_bbvoice(NSString **errOut, NSDictionary **metaOut) {
    NSString *ccBin = @"/System/Library/Frameworks/CoreTelephony.framework/Support/CommCenter";
    NSString *ccBak = @"/usr/local/share/backups/CommCenter.orig";
    NSString *pErr = nil;
    // Preserve stock com.apple.coretelephony signing identity and XML/DER entitlements.
    // Do not blindly delete N66/N71 overrides or symlink CountryBundles/iPhone -> iPad.
    if (!inject_weak_dylib_and_adhoc_sign(ccBin, @"/usr/lib/libn71m_bbvoice.dylib", @"com.apple.coretelephony", ccBak, &pErr)) {
        if (errOut) *errOut = pErr ?: @"Failed patching CommCenter";
        return NO;
    }
    unlink("/usr/lib/libn71m_bbvoice_test.dylib");
    if (metaOut) {
        NSMutableDictionary *meta = [inspect_carrier_trees_summary() mutableCopy];
        meta[@"commcenter_id"] = @"com.apple.coretelephony";
        meta[@"entitlements_verified"] = @YES;
        meta[@"status"] = @"installed_unverified";
        NSString *dSha = sha256_file_hex(@"/usr/lib/libn71m_bbvoice.dylib");
        if (dSha.length == 64) {
            meta[@"binary_sha256"] = dSha;
        }
        *metaOut = meta;
    }

    run_tool(@"/var/jb/usr/bin/killall", @[@"-9", @"CommCenter"]);
    return YES;
}

static void generate_d20_vpv4_tunings_for_model(NSString *modelDir, NSString *devLow) {
    struct stat mst;
    if (lstat(modelDir.UTF8String, &mst) != 0 || !S_ISDIR(mst.st_mode)) return;
    NSFileManager *fm = [NSFileManager defaultManager];
    NSString *prefix = [NSString stringWithFormat:@"%@-", devLow.lowercaseString];

    for (NSString *sub in @[@"VPV4", @"AU"]) {
        NSString *subDir = [modelDir stringByAppendingPathComponent:sub];
        for (NSString *fn in ([fm contentsOfDirectoryAtPath:subDir error:nil] ?: @[])) {
            if (![fn hasPrefix:prefix]) continue;
            NSString *srcPath = [subDir stringByAppendingPathComponent:fn];
            struct stat sst;
            if (stat(srcPath.UTF8String, &sst) != 0 || !S_ISREG(sst.st_mode)) continue;

            NSString *dstName = [@"d20-" stringByAppendingString:[fn substringFromIndex:prefix.length]];
            NSString *dstPath = [subDir stringByAppendingPathComponent:dstName];

            NSData *raw = [NSData dataWithContentsOfFile:srcPath];
            if (!raw) continue;
            NSData *outData = raw;
            id plist = [NSPropertyListSerialization propertyListWithData:raw
                                                                 options:NSPropertyListMutableContainersAndLeaves
                                                                  format:NULL
                                                                   error:nil];
            if ([plist isKindOfClass:[NSMutableDictionary class]]) {
                NSMutableDictionary *dict = (NSMutableDictionary *)plist;
                for (NSString *k in @[@"name", @"displayname"]) {
                    id v = dict[k];
                    if ([v isKindOfClass:[NSString class]] && [(NSString *)v hasPrefix:prefix]) {
                        dict[k] = [@"d20-" stringByAppendingString:[(NSString *)v substringFromIndex:prefix.length]];
                    }
                }
                NSData *ser = [NSPropertyListSerialization dataWithPropertyList:dict
                                                                         format:NSPropertyListBinaryFormat_v1_0
                                                                        options:0
                                                                          error:nil];
                if (ser) outData = ser;
            }

            unlink(dstPath.UTF8String);
            if ([outData writeToFile:dstPath atomically:NO]) {
                chown(dstPath.UTF8String, 0, 0);
                chmod(dstPath.UTF8String, 0644);
            }
        }
    }
}

static BOOL patch_mediaserverd_vpfix(NSString **errOut) {
    NSString *msBin = @"/usr/sbin/mediaserverd";
    NSString *msBak = @"/usr/local/share/backups/mediaserverd.orig";
    NSString *pErr = nil;
    if (!inject_weak_dylib_and_adhoc_sign(msBin, @"/usr/lib/libn71m_vpfix.dylib", @"com.apple.mediaserverd", msBak, &pErr)) {
        if (errOut) *errOut = pErr ?: @"Failed patching mediaserverd";
        return NO;
    }
    unlink("/usr/lib/libn71m_vp_test.dylib");
    unlink("/tmp/n71_vp_test.log");

    generate_d20_vpv4_tunings_for_model(@"/Library/Audio/Tunings/N71", @"n71");
    generate_d20_vpv4_tunings_for_model(@"/Library/Audio/Tunings/N66", @"n66");

    run_tool(@"/var/jb/usr/bin/killall", @[@"-9", @"mediaserverd"]);
    return YES;
}

static BOOL resign_macho_bundle_adhoc_and_replace(NSMutableData *data, NSString *binPath, NSString *defaultIdent, NSString **errOut) {
    uint8_t *bytes = (uint8_t *)data.mutableBytes;
    struct mach_header_64 *mh = (struct mach_header_64 *)bytes;
    uint32_t hdrSize = sizeof(struct mach_header_64);
    uint32_t ncmds = mh->ncmds;
    uint32_t sizeofcmds = mh->sizeofcmds;
    uint64_t textFileSize = 0;
    uint32_t linkeditLcOff = 0, csLcOff = 0, origCsOff = 0, origCsSize = 0;
    uint32_t off = hdrSize;
    for (uint32_t i = 0; i < ncmds; i++) {
        if (off + sizeof(struct load_command) > hdrSize + sizeofcmds) break;
        struct load_command *lc = (struct load_command *)(bytes + off);
        if (lc->cmdsize < sizeof(struct load_command) || off + lc->cmdsize > hdrSize + sizeofcmds) break;
        if (lc->cmd == LC_SEGMENT_64 && lc->cmdsize >= sizeof(struct segment_command_64)) {
            struct segment_command_64 *seg = (struct segment_command_64 *)(bytes + off);
            if (strncmp(seg->segname, "__TEXT", 16) == 0) textFileSize = seg->filesize;
            else if (strncmp(seg->segname, "__LINKEDIT", 16) == 0) linkeditLcOff = off;
        } else if (lc->cmd == LC_CODE_SIGNATURE && lc->cmdsize >= sizeof(struct linkedit_data_command)) {
            struct linkedit_data_command *cs = (struct linkedit_data_command *)(bytes + off);
            csLcOff = off;
            origCsOff = cs->dataoff;
            origCsSize = cs->datasize;
        }
        off += lc->cmdsize;
    }
    if (linkeditLcOff == 0 || csLcOff == 0) {
        if (errOut) *errOut = @"VirtualAudio missing __LINKEDIT or LC_CODE_SIGNATURE";
        return NO;
    }

    NSString *identStr = defaultIdent ?: @"com.apple.audio.CoreAudio.VirtualAudio";
    NSData *xmlEntBlob = nil;
    NSData *derEntBlob = nil;
    if (origCsOff > 0 && origCsSize >= 12 && (uint64_t)origCsOff + origCsSize <= data.length) {
        const uint8_t *sb = bytes + origCsOff;
        if (yg_read_be32(sb) == 0xFADE0CC0U) {
            uint32_t count = yg_read_be32(sb + 8);
            for (uint32_t i = 0; i < count && (12 + (i + 1) * 8) <= origCsSize; i++) {
                uint32_t stype = yg_read_be32(sb + 12 + i * 8);
                uint32_t boff = yg_read_be32(sb + 12 + i * 8 + 4);
                if (boff + 8 > origCsSize) continue;
                uint32_t bmagic = yg_read_be32(sb + boff);
                uint32_t blen = yg_read_be32(sb + boff + 4);
                if (blen < 8 || boff + blen > origCsSize) continue;
                if (stype == 0 && bmagic == 0xFADE0C02U && blen >= 24) {
                    uint32_t ioff = yg_read_be32(sb + boff + 20);
                    if (ioff > 0 && ioff < blen) {
                        const char *idPtr = (const char *)(sb + boff + ioff);
                        size_t n = strnlen(idPtr, blen - ioff);
                        if (n > 0 && n < (blen - ioff)) {
                            NSString *parsed = [[NSString alloc] initWithBytes:idPtr length:n encoding:NSUTF8StringEncoding];
                            if (parsed.length) identStr = parsed;
                        }
                    }
                } else if (stype == 5 && bmagic == 0xFADE7171U) {
                    xmlEntBlob = [NSData dataWithBytes:(sb + boff) length:blen];
                } else if (stype == 7 && bmagic == 0xFADE7172U) {
                    derEntBlob = [NSData dataWithBytes:(sb + boff) length:blen];
                }
            }
        }
    }

    uint32_t codeLimit = (origCsOff > 0 && origCsOff <= data.length) ? origCsOff : (uint32_t)data.length;
    uint32_t alignedCodeLimit = (codeLimit + 15U) & ~15U;
    [data setLength:codeLimit];
    if (alignedCodeLimit > codeLimit) {
        uint8_t zeros[16] = {0};
        [data appendBytes:zeros length:(alignedCodeLimit - codeLimit)];
    }
    codeLimit = alignedCodeLimit;

    const char *idCStr = identStr.UTF8String;
    uint32_t idLen = (uint32_t)(strlen(idCStr) + 1);
    uint32_t nSpecialSlots = derEntBlob ? 7U : (xmlEntBlob ? 5U : 0U);
    uint32_t nCodeSlots = (codeLimit + 4095U) / 4096U;
    uint32_t cdHeaderLen = 88U;
    uint32_t cdHashOffset = cdHeaderLen + idLen + nSpecialSlots * 32U;
    uint32_t cdLen = cdHashOffset + nCodeSlots * 32U;

    uint32_t blobCount = 1U + (xmlEntBlob ? 1U : 0U) + (derEntBlob ? 1U : 0U);
    uint32_t sbHeaderLen = 12U + blobCount * 8U;
    uint32_t superBlobLen = sbHeaderLen + cdLen + (uint32_t)xmlEntBlob.length + (uint32_t)derEntBlob.length;

    bytes = (uint8_t *)data.mutableBytes;
    struct segment_command_64 *linkedit = (struct segment_command_64 *)(bytes + linkeditLcOff);
    struct linkedit_data_command *csLc = (struct linkedit_data_command *)(bytes + csLcOff);
    csLc->dataoff = codeLimit;
    csLc->datasize = superBlobLen;
    uint64_t newLinkFileSize = ((uint64_t)codeLimit + superBlobLen) - linkedit->fileoff;
    linkedit->filesize = newLinkFileSize;
    uint64_t newLinkVmSize = (newLinkFileSize + 0x3FFFULL) & ~0x3FFFULL;
    if (newLinkVmSize > linkedit->vmsize) linkedit->vmsize = newLinkVmSize;

    NSMutableData *sbData = [NSMutableData dataWithLength:superBlobLen];
    uint8_t *sb = (uint8_t *)sbData.mutableBytes;
    yg_write_be32(sb + 0, 0xFADE0CC0U);
    yg_write_be32(sb + 4, superBlobLen);
    yg_write_be32(sb + 8, blobCount);

    uint32_t idx = 0, curBlobOff = sbHeaderLen;
    yg_write_be32(sb + 12 + idx * 8, 0U);
    yg_write_be32(sb + 12 + idx * 8 + 4, curBlobOff);
    uint32_t cdOffInSb = curBlobOff;
    curBlobOff += cdLen;
    idx++;

    uint32_t xmlOffInSb = 0, derOffInSb = 0;
    if (xmlEntBlob) {
        yg_write_be32(sb + 12 + idx * 8, 5U);
        yg_write_be32(sb + 12 + idx * 8 + 4, curBlobOff);
        xmlOffInSb = curBlobOff;
        curBlobOff += (uint32_t)xmlEntBlob.length;
        idx++;
    }
    if (derEntBlob) {
        yg_write_be32(sb + 12 + idx * 8, 7U);
        yg_write_be32(sb + 12 + idx * 8 + 4, curBlobOff);
        derOffInSb = curBlobOff;
        curBlobOff += (uint32_t)derEntBlob.length;
        idx++;
    }

    uint8_t *cd = sb + cdOffInSb;
    yg_write_be32(cd + 0, 0xFADE0C02U);
    yg_write_be32(cd + 4, cdLen);
    yg_write_be32(cd + 8, 0x00020400U);
    yg_write_be32(cd + 12, 0x00000002U);
    yg_write_be32(cd + 16, cdHashOffset);
    yg_write_be32(cd + 20, cdHeaderLen);
    yg_write_be32(cd + 24, nSpecialSlots);
    yg_write_be32(cd + 28, nCodeSlots);
    yg_write_be32(cd + 32, codeLimit);
    cd[36] = 32;
    cd[37] = 2;
    cd[38] = 0;
    cd[39] = 12;
    yg_write_be64(cd + 72, textFileSize);
    yg_write_be64(cd + 80, 0ULL);
    memcpy(cd + cdHeaderLen, idCStr, idLen);

    if (xmlEntBlob) {
        memcpy(sb + xmlOffInSb, xmlEntBlob.bytes, xmlEntBlob.length);
        CC_SHA256(xmlEntBlob.bytes, (CC_LONG)xmlEntBlob.length, cd + cdHashOffset - 5U * 32U);
    }
    if (derEntBlob) {
        memcpy(sb + derOffInSb, derEntBlob.bytes, derEntBlob.length);
        CC_SHA256(derEntBlob.bytes, (CC_LONG)derEntBlob.length, cd + cdHashOffset - 7U * 32U);
    }
    for (uint32_t p = 0; p < nCodeSlots; p++) {
        uint32_t pOff = p * 4096U;
        uint32_t chunk = (codeLimit - pOff > 4096U) ? 4096U : (codeLimit - pOff);
        CC_SHA256(bytes + pOff, (CC_LONG)chunk, cd + cdHashOffset + p * 32U);
    }

    [data appendData:sbData];
    NSString *tmpPath = [binPath stringByAppendingString:@".ygpatch"];
    if (![data writeToFile:tmpPath atomically:NO]) {
        if (errOut) *errOut = @"Failed writing patched VirtualAudio";
        return NO;
    }
    chown(tmpPath.UTF8String, 0, 0);
    chmod(tmpPath.UTF8String, 0755);
    if (rename(tmpPath.UTF8String, binPath.UTF8String) != 0) {
        unlink(tmpPath.UTF8String);
        if (errOut) *errOut = [NSString stringWithFormat:@"Failed replacing VirtualAudio (errno=%d)", errno];
        return NO;
    }
    return YES;
}

static BOOL patch_a10_virtualaudio_bt_binary(NSString **errOut) {
    NSString *vaPath = @"/Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin/VirtualAudio";
    NSString *vaBak = @"/usr/local/share/backups/VirtualAudio.a10.orig";
    struct stat st;
    if (stat(vaPath.UTF8String, &st) != 0) {
        if (errOut) *errOut = @"VirtualAudio binary not found";
        return NO;
    }
    NSMutableData *data = [NSMutableData dataWithContentsOfFile:vaPath];
    if (!data || data.length < 0x3c3400) {
        if (errOut) *errOut = @"Failed reading VirtualAudio binary";
        return NO;
    }
    uint8_t *bytes = (uint8_t *)data.mutableBytes;
    struct mach_header_64 *mh = (struct mach_header_64 *)bytes;
    if (mh->magic != MH_MAGIC_64) {
        if (errOut) *errOut = @"Unsupported VirtualAudio Mach-O format";
        return NO;
    }

    static const uint32_t oldRetSig[3] = { 0x97F55250U, 0xD65F03C0U, 0x6D092BEBU };
    static const uint32_t uafOrigSig[3] = { 0xA90557E9U, 0x910143E0U, 0x97F50E41U };
    static const uint32_t uafDoneSig[3] = { 0xA90557E9U, 0x910143E0U, 0xD503201FU };
    static const uint32_t unkOrigSig[6] = { 0x910443FFU, 0xD65F03C0U, 0xB00014A8U, 0x9115A108U, 0x08DFFD08U, 0x36000DE8U };
    static const uint32_t unkDoneSig[6] = { 0x910443FFU, 0xD65F03C0U, 0xAA1503E0U, 0x9403F57DU, 0x17FFFE54U, 0x36000DE8U };

    BOOL changed = NO;
    uint8_t *retHit = (uint8_t *)memmem(bytes, data.length, oldRetSig, sizeof(oldRetSig));
    uint8_t *uafHit = (uint8_t *)memmem(bytes, data.length, uafOrigSig, sizeof(uafOrigSig));
    uint8_t *uafDone = (uint8_t *)memmem(bytes, data.length, uafDoneSig, sizeof(uafDoneSig));
    uint8_t *unkHit = (uint8_t *)memmem(bytes, data.length, unkOrigSig, sizeof(unkOrigSig));
    uint8_t *unkDone = (uint8_t *)memmem(bytes, data.length, unkDoneSig, sizeof(unkDoneSig));

    if (!uafHit && !uafDone) {
        if (errOut) *errOut = @"Could not locate VirtualAudio avap CFArray pattern";
        return NO;
    }
    if (!unkHit && !unkDone) {
        if (errOut) *errOut = @"Could not locate VirtualAudio avap profile-skip pattern";
        return NO;
    }

    if (retHit || uafHit || unkHit) {
        NSFileManager *fm = [NSFileManager defaultManager];
        if (![fm fileExistsAtPath:vaBak]) {
            [fm createDirectoryAtPath:@"/usr/local/share/backups" withIntermediateDirectories:YES attributes:nil error:nil];
            [fm copyItemAtPath:vaPath toPath:vaBak error:nil];
        }
        if (retHit) {
            uint32_t origPrologue = 0xD10443FFU;
            memcpy(retHit + 4, &origPrologue, 4);
            changed = YES;
        }
        if (uafHit) {
            uint32_t nopWord = 0xD503201FU;
            memcpy(uafHit + 8, &nopWord, 4);
            changed = YES;
        }
        if (unkHit) {
            static const uint32_t skipInsns[3] = { 0xAA1503E0U, 0x9403F57DU, 0x17FFFE54U };
            memcpy(unkHit + 8, skipInsns, sizeof(skipInsns));
            changed = YES;
        }
        if (changed) {
            if (!resign_macho_bundle_adhoc_and_replace(data, vaPath, @"com.apple.audio.VirtualAudio", errOut)) {
                return NO;
            }
        }
    }
    run_killall_names(@[@"audiomxd"]);
    return YES;
}

static BOOL patch_a10_thermalmonitord_binary(NSString **errOut) {
    NSString *tmPath = @"/usr/libexec/thermalmonitord";
    NSString *tmBak = @"/usr/local/share/backups/thermalmonitord.a10.orig";
    struct stat st;
    if (stat(tmPath.UTF8String, &st) != 0) {
        if (errOut) *errOut = @"thermalmonitord binary not found";
        return NO;
    }
    NSMutableData *data = [NSMutableData dataWithContentsOfFile:tmPath];
    if (!data || data.length < 0x10000) {
        if (errOut) *errOut = @"Failed reading thermalmonitord binary";
        return NO;
    }
    uint8_t *bytes = (uint8_t *)data.mutableBytes;
    struct mach_header_64 *mh = (struct mach_header_64 *)bytes;
    if (mh->magic != MH_MAGIC_64) {
        if (errOut) *errOut = @"Unsupported thermalmonitord Mach-O format";
        return NO;
    }
    static const char guardStr[] = "tm1999e121298b648399d013196e64b976";
    if (!memmem(bytes, data.length, guardStr, sizeof(guardStr) - 1)) {
        if (errOut) *errOut = @"thermalmonitord J171 guard mismatch";
        return NO;
    }

    static const uint32_t bugCaseSig[3]  = { 0x14000006U, 0xF0000448U, 0x91032108U };
    static const uint32_t origCaseSig[3] = { 0x14000006U, 0xD0000368U, 0x91024108U };
    static const uint32_t doneCaseSig[3] = { 0x14000006U, 0xD0000368U, 0x9101A108U };
    static const uint32_t origLeafSig[3] = { 0x6B09011FU, 0x54003821U, 0xD0000368U };
    static const uint32_t doneLeafSig[3] = { 0x6B09011FU, 0x540036E1U, 0xD0000368U };

    uint8_t *caseBug  = (uint8_t *)memmem(bytes, data.length, bugCaseSig,  sizeof(bugCaseSig));
    uint8_t *caseOrig = (uint8_t *)memmem(bytes, data.length, origCaseSig, sizeof(origCaseSig));
    uint8_t *caseDone = (uint8_t *)memmem(bytes, data.length, doneCaseSig, sizeof(doneCaseSig));
    uint8_t *leafOrig = (uint8_t *)memmem(bytes, data.length, origLeafSig, sizeof(origLeafSig));
    uint8_t *leafDone = (uint8_t *)memmem(bytes, data.length, doneLeafSig, sizeof(doneLeafSig));

    if (!caseBug && !caseOrig && !caseDone) {
        if (errOut) *errOut = @"Could not locate thermalmonitord product case pattern";
        return NO;
    }
    if (!leafOrig && !leafDone) {
        if (errOut) *errOut = @"Could not locate thermalmonitord D101/D111 leaf pattern";
        return NO;
    }

    BOOL changed = NO;
    if (caseBug || caseOrig || leafOrig) {
        NSFileManager *fm = [NSFileManager defaultManager];
        if (![fm fileExistsAtPath:tmBak]) {
            [fm createDirectoryAtPath:@"/usr/local/share/backups" withIntermediateDirectories:YES attributes:nil error:nil];
            [fm copyItemAtPath:tmPath toPath:tmBak error:nil];
        }
        uint8_t *caseHit = caseBug ? caseBug : caseOrig;
        if (caseHit) {
            uint32_t insAdrp = 0xD0000368U;
            uint32_t insAdd  = 0x9101A108U;
            memcpy(caseHit + 4, &insAdrp, 4);
            memcpy(caseHit + 8, &insAdd, 4);
            changed = YES;
        }
        if (leafOrig) {
            uint32_t insBr = 0x540036E1U;
            memcpy(leafOrig + 4, &insBr, 4);
            changed = YES;
        }
        if (changed) {
            if (!resign_macho_bundle_adhoc_and_replace(data, tmPath, @"com.apple.thermalmonitord", errOut)) {
                return NO;
            }
        }
    }
    run_killall_names(@[@"thermalmonitord"]);
    return YES;
}

static BOOL patch_virtualaudio_vspd_binary(NSString **errOut) {
    NSString *vaPath = @"/Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin/VirtualAudio";
    NSString *vaBak = @"/usr/local/share/backups/VirtualAudio.orig";
    struct stat st;
    if (stat(vaPath.UTF8String, &st) != 0) {
        if (errOut) *errOut = @"VirtualAudio binary not found";
        return NO;
    }
    NSMutableData *data = [NSMutableData dataWithContentsOfFile:vaPath];
    if (!data || data.length < 0x1c4bb0) {
        if (errOut) *errOut = @"Failed reading VirtualAudio binary";
        return NO;
    }
    uint8_t *bytes = (uint8_t *)data.mutableBytes;
    struct mach_header_64 *mh = (struct mach_header_64 *)bytes;
    if (mh->magic != MH_MAGIC_64) {
        if (errOut) *errOut = @"Unsupported VirtualAudio Mach-O format";
        return NO;
    }

    static const uint8_t origSig[12] = {
        0x3F, 0x02, 0x0D, 0x6B, // cmp w17, w13 ('pmbi')
        0x64, 0x01, 0x4F, 0x7A, // ccmp w11, w15, #4, eq ('vspd')
        0x40, 0x11, 0x80, 0x1A  // csel w0, w10, w0, ne
    };
    static const uint8_t patchedSig[12] = {
        0x3F, 0x02, 0x0D, 0x6B,
        0x64, 0x01, 0x5F, 0x7A, // ccmp w11, wzr, #4, eq
        0x40, 0x11, 0x80, 0x1A
    };

    uint8_t *vspdDone = (uint8_t *)memmem(bytes, data.length, patchedSig, sizeof(patchedSig));
    uint8_t *vspdOrig = vspdDone ? NULL : (uint8_t *)memmem(bytes, data.length, origSig, sizeof(origSig));
    if (!vspdDone && !vspdOrig) {
        if (errOut) *errOut = @"Could not locate VirtualAudio vspd mic-power check pattern";
        return NO;
    }

    BOOL changed = NO;
    BOOL needN66 = is_n66_host();
    if (vspdOrig) {
        changed = YES;
    }
    if (needN66) {
        for (size_t i = 0; i < sizeof(kN66VirtualAudioPatches) / sizeof(kN66VirtualAudioPatches[0]); i++) {
            const N66VirtualAudioPatch *p = &kN66VirtualAudioPatches[i];
            if ((size_t)p->off + p->size > data.length) {
                if (errOut) *errOut = @"VirtualAudio binary too small for N66 audio table patch";
                return NO;
            }
            uint32_t cur = 0;
            memcpy(&cur, bytes + p->off, p->size);
            if (cur == p->orig) {
                changed = YES;
            } else if (cur != p->patched) {
                if (errOut) *errOut = [NSString stringWithFormat:@"VirtualAudio N66 patch mismatch at 0x%x (got 0x%x)", p->off, cur];
                return NO;
            }
        }
    }

    if (!changed) {
        run_tool(@"/var/jb/usr/bin/killall", @[@"-9", @"mediaserverd"]);
        return YES;
    }

    NSFileManager *fm = [NSFileManager defaultManager];
    if (![fm fileExistsAtPath:vaBak]) {
        [fm createDirectoryAtPath:@"/usr/local/share/backups" withIntermediateDirectories:YES attributes:nil error:nil];
        [fm copyItemAtPath:vaPath toPath:vaBak error:nil];
    }

    if (vspdOrig) {
        uint32_t newWord = 0x7A5F0164U;
        memcpy(vspdOrig + 4, &newWord, 4);
    }
    if (needN66) {
        for (size_t i = 0; i < sizeof(kN66VirtualAudioPatches) / sizeof(kN66VirtualAudioPatches[0]); i++) {
            const N66VirtualAudioPatch *p = &kN66VirtualAudioPatches[i];
            uint32_t val = p->patched;
            memcpy(bytes + p->off, &val, p->size);
        }
    }

    if (!resign_macho_bundle_adhoc_and_replace(data, vaPath, @"com.apple.audio.CoreAudio.VirtualAudio", errOut)) {
        return NO;
    }
    run_tool(@"/var/jb/usr/bin/killall", @[@"-9", @"mediaserverd"]);
    return YES;
}

static BOOL patch_jetsam_stability_plists(NSString **errOut) {
    NSFileManager *fm = [NSFileManager defaultManager];
    [fm createDirectoryAtPath:@"/usr/local/share/backups" withIntermediateDirectories:YES attributes:nil error:nil];
    NSDictionary<NSString *, NSDictionary<NSString *, NSDictionary<NSString *, NSNumber *> *> *> *upgrades = @{
        @"Daemon": @{
            @"com.apple.security.TrustedPeersHelper": @{@"ActiveSoftMemoryLimit": @32, @"InactiveHardMemoryLimit": @24},
            @"com.apple.accessoryupdaterd": @{@"ActiveSoftMemoryLimit": @48, @"InactiveHardMemoryLimit": @32},
            @"com.apple.CommCenter": @{@"ActiveSoftMemoryLimit": @56, @"InactiveHardMemoryLimit": @36},
            @"com.apple.mediaserverd": @{@"InactiveHardMemoryLimit": @96},
            @"com.apple.corespeechd": @{@"ActiveSoftMemoryLimit": @64, @"InactiveHardMemoryLimit": @24},
            @"com.apple.contacts.donation-agent": @{@"ActiveHardMemoryLimit": @24, @"ActiveSoftMemoryLimit": @24},
            @"com.apple.assetsd": @{@"InactiveHardMemoryLimit": @40},
            @"com.apple.biometrickitd.mesa": @{@"InactiveHardMemoryLimit": @12}
        },
        @"Extension": @{
            @"com.apple.PridePoster.PridePosterExtension": @{@"ActiveHardMemoryLimit": @80, @"InactiveHardMemoryLimit": @48},
            @"com.apple.WatchFacesWallpaperSupport.ExtragalacticPoster": @{@"ActiveHardMemoryLimit": @80, @"InactiveHardMemoryLimit": @48},
            @"com.apple.NanoUniverse.AegirProxyApp.AegirPoster": @{@"ActiveHardMemoryLimit": @80, @"InactiveHardMemoryLimit": @48},
            @"com.apple.PhotosUIPrivate.PhotosPosterProvider": @{@"ActiveHardMemoryLimit": @80, @"InactiveHardMemoryLimit": @48}
        }
    };
    NSArray<NSString *> *models = @[@"N71", @"N71m", @"N66", @"N66m", @"J71s", @"J71t", @"J72s", @"J72t"];
    BOOL foundAny = NO;
    for (NSString *m in models) {
        NSString *p = [NSString stringWithFormat:@"/System/Library/LaunchDaemons/com.apple.jetsamproperties.%@.plist", m];
        if (![fm fileExistsAtPath:p]) continue;
        foundAny = YES;
        NSString *bak = [NSString stringWithFormat:@"/usr/local/share/backups/com.apple.jetsamproperties.%@.plist.orig", m];
        if (![fm fileExistsAtPath:bak]) {
            [fm copyItemAtPath:p toPath:bak error:nil];
        }
        NSMutableDictionary *pl = read_plist_dict(p);
        if (!pl) {
            if (errOut) *errOut = [NSString stringWithFormat:@"Unreadable %@", p.lastPathComponent];
            return NO;
        }
        NSMutableDictionary *v4 = [pl[@"Version4"] isKindOfClass:[NSMutableDictionary class]] ? pl[@"Version4"] : [NSMutableDictionary dictionary];
        pl[@"Version4"] = v4;
        BOOL changed = NO;
        for (NSString *sec in upgrades) {
            NSMutableDictionary *secDict = [v4[sec] isKindOfClass:[NSMutableDictionary class]] ? v4[sec] : [NSMutableDictionary dictionary];
            v4[sec] = secDict;
            NSMutableDictionary *ovr = [secDict[@"Override"] isKindOfClass:[NSMutableDictionary class]] ? secDict[@"Override"] : [NSMutableDictionary dictionary];
            secDict[@"Override"] = ovr;
            NSDictionary *entries = upgrades[sec];
            for (NSString *proc in entries) {
                NSMutableDictionary *cur = [ovr[proc] isKindOfClass:[NSMutableDictionary class]] ? ovr[proc] : [NSMutableDictionary dictionary];
                ovr[proc] = cur;
                NSDictionary<NSString *, NSNumber *> *lims = entries[proc];
                for (NSString *k in lims) {
                    NSNumber *target = lims[k];
                    NSNumber *old = [cur[k] isKindOfClass:[NSNumber class]] ? cur[k] : nil;
                    if (old && (old.integerValue < 0 || old.integerValue >= target.integerValue)) continue;
                    cur[k] = target;
                    changed = YES;
                }
            }
        }
        if (changed) {
            if (!write_plist_atomic(pl, p, 0, 0, 0644)) {
                if (errOut) *errOut = [NSString stringWithFormat:@"Failed writing %@", p.lastPathComponent];
                return NO;
            }
        }
    }
    if (!foundAny) {
        if (errOut) *errOut = @"No matching A9/J71 jetsamproperties plists found";
        return NO;
    }
    return YES;
}

static BOOL disable_a9_webinspectord(NSString **errOut) {
    NSArray<NSString *> *paths = @[
        @"/var/db/com.apple.xpc.launchd/disabled.501.plist",
        @"/var/db/com.apple.xpc.launchd/disabled.plist"
    ];
    for (NSString *p in paths) {
        NSData *live = [NSData dataWithContentsOfFile:p];
        NSMutableDictionary *dict = nil;
        if (live) {
            id parsed = [NSPropertyListSerialization propertyListWithData:live options:NSPropertyListMutableContainers format:NULL error:NULL];
            if (![parsed isKindOfClass:[NSMutableDictionary class]]) {
                if (errOut) *errOut = [NSString stringWithFormat:@"Cannot parse %@", p.lastPathComponent];
                return NO;
            }
            dict = parsed;
            NSString *bak = [p stringByAppendingString:@".ygr.orig"];
            if (access(bak.UTF8String, F_OK) != 0) {
                [live writeToFile:bak options:NSDataWritingWithoutOverwriting error:NULL];
            }
        } else {
            dict = [NSMutableDictionary dictionary];
        }
        dict[@"com.apple.webinspectord"] = @YES;
        NSData *xmlOut = [NSPropertyListSerialization dataWithPropertyList:dict format:NSPropertyListXMLFormat_v1_0 options:0 error:NULL];
        if (!xmlOut || !write_data_atomic_fsync(xmlOut, p, 0, 0, 0644)) {
            if (errOut) *errOut = [NSString stringWithFormat:@"Failed updating %@", p.lastPathComponent];
            return NO;
        }
    }
    if (access("/bin/launchctl", X_OK) == 0) {
        run_tool(@"/bin/launchctl", @[@"disable", @"user/501/com.apple.webinspectord"]);
    }
    run_killall_names(@[@"webinspectord"]);
    return check_webinspectord_disabled();
}

static void yg_der_append_len(NSMutableData *out, NSUInteger len) {
    if (len < 0x80U) {
        uint8_t b = (uint8_t)len;
        [out appendBytes:&b length:1];
        return;
    }
    uint8_t tmp[8];
    int n = 0;
    NSUInteger v = len;
    while (v > 0) {
        tmp[n++] = (uint8_t)(v & 0xFFU);
        v >>= 8;
    }
    uint8_t hdr = (uint8_t)(0x80U | (uint8_t)n);
    [out appendBytes:&hdr length:1];
    for (int i = n - 1; i >= 0; i--) {
        [out appendBytes:&tmp[i] length:1];
    }
}

static NSData *yg_der_tlv(uint8_t tag, NSData *val) {
    NSMutableData *out = [NSMutableData dataWithCapacity:val.length + 8];
    [out appendBytes:&tag length:1];
    yg_der_append_len(out, val.length);
    if (val.length) [out appendData:val];
    return out;
}

static NSData *yg_der_encode_val(id val) {
    if (!val) return nil;
    if ([val isKindOfClass:[NSNumber class]]) {
        NSNumber *num = (NSNumber *)val;
        if (CFGetTypeID((__bridge CFTypeRef)num) == CFBooleanGetTypeID()) {
            uint8_t b = num.boolValue ? 0xFF : 0x00;
            return yg_der_tlv(0x01, [NSData dataWithBytes:&b length:1]);
        }
        int64_t iv = num.longLongValue;
        uint8_t buf[9];
        int n = 0;
        if (iv == 0) {
            buf[0] = 0;
            n = 1;
        } else {
            uint8_t rev[8];
            int rn = 0;
            int64_t tmp = iv;
            for (int i = 0; i < 8; i++) {
                rev[rn++] = (uint8_t)(tmp & 0xFF);
                tmp >>= 8;
                if ((iv > 0 && tmp == 0 && (rev[rn - 1] & 0x80) == 0) ||
                    (iv < 0 && tmp == -1 && (rev[rn - 1] & 0x80) != 0)) {
                    break;
                }
            }
            for (int i = rn - 1; i >= 0; i--) buf[n++] = rev[i];
        }
        return yg_der_tlv(0x02, [NSData dataWithBytes:buf length:(NSUInteger)n]);
    }
    if ([val isKindOfClass:[NSString class]]) {
        NSData *utf8 = [(NSString *)val dataUsingEncoding:NSUTF8StringEncoding] ?: [NSData data];
        return yg_der_tlv(0x0C, utf8);
    }
    if ([val isKindOfClass:[NSData class]]) {
        return yg_der_tlv(0x04, (NSData *)val);
    }
    if ([val isKindOfClass:[NSArray class]]) {
        NSMutableData *body = [NSMutableData data];
        for (id item in (NSArray *)val) {
            NSData *enc = yg_der_encode_val(item);
            if (enc) [body appendData:enc];
        }
        return yg_der_tlv(0x30, body);
    }
    if ([val isKindOfClass:[NSDictionary class]]) {
        NSDictionary *dict = (NSDictionary *)val;
        NSArray<NSString *> *keys = [[dict allKeys] sortedArrayUsingComparator:^NSComparisonResult(id a, id b) {
            const char *sa = [a isKindOfClass:[NSString class]] ? [(NSString *)a UTF8String] : "";
            const char *sb = [b isKindOfClass:[NSString class]] ? [(NSString *)b UTF8String] : "";
            int r = strcmp(sa, sb);
            return (r < 0) ? NSOrderedAscending : (r > 0 ? NSOrderedDescending : NSOrderedSame);
        }];
        NSMutableData *body = [NSMutableData data];
        for (id kObj in keys) {
            if (![kObj isKindOfClass:[NSString class]]) continue;
            NSData *kEnc = yg_der_encode_val(kObj);
            NSData *vEnc = yg_der_encode_val(dict[kObj]);
            if (kEnc && vEnc) {
                NSMutableData *pair = [NSMutableData dataWithCapacity:kEnc.length + vEnc.length];
                [pair appendData:kEnc];
                [pair appendData:vEnc];
                [body appendData:yg_der_tlv(0x30, pair)];
            }
        }
        return yg_der_tlv(0xB0, body);
    }
    return nil;
}

static NSData *yg_build_der_entitlements_blob(NSDictionary *dict) {
    if (!dict || dict.count == 0) return nil;
    uint8_t verOne = 0x01;
    NSData *verTlv = yg_der_tlv(0x02, [NSData dataWithBytes:&verOne length:1]);
    NSData *dictTlv = yg_der_encode_val(dict);
    if (!dictTlv) return nil;
    NSMutableData *rootBody = [NSMutableData dataWithCapacity:verTlv.length + dictTlv.length];
    [rootBody appendData:verTlv];
    [rootBody appendData:dictTlv];
    NSData *derPayload = yg_der_tlv(0x70, rootBody);

    uint32_t totalLen = (uint32_t)(8U + derPayload.length);
    NSMutableData *blob = [NSMutableData dataWithCapacity:totalLen];
    uint8_t hdr[8];
    yg_write_be32(hdr + 0, 0xFADE7172U);
    yg_write_be32(hdr + 4, totalLen);
    [blob appendBytes:hdr length:8];
    [blob appendData:derPayload];
    return blob;
}

static NSData *yg_build_xml_entitlements_blob(NSDictionary *dict) {
    if (!dict || dict.count == 0) return nil;
    NSData *xml = [NSPropertyListSerialization dataWithPropertyList:dict
                                                             format:NSPropertyListXMLFormat_v1_0
                                                            options:0
                                                              error:nil];
    if (!xml || xml.length == 0) return nil;
    uint32_t totalLen = (uint32_t)(8U + xml.length);
    NSMutableData *blob = [NSMutableData dataWithCapacity:totalLen];
    uint8_t hdr[8];
    yg_write_be32(hdr + 0, 0xFADE7171U);
    yg_write_be32(hdr + 4, totalLen);
    [blob appendBytes:hdr length:8];
    [blob appendData:xml];
    return blob;
}

static BOOL resign_jb_macho_file(NSString *binPath, BOOL isMainAppBin, NSString *identHint, BOOL *changedOut) {
    if (changedOut) *changedOut = NO;
    struct stat st;
    if (lstat(binPath.UTF8String, &st) != 0 || !S_ISREG(st.st_mode) || st.st_size < (off_t)sizeof(struct mach_header_64)) {
        return NO;
    }
    NSData *raw = [NSData dataWithContentsOfFile:binPath];
    if (!raw || raw.length < sizeof(struct mach_header_64)) return NO;
    const uint8_t *rBytes = (const uint8_t *)raw.bytes;
    uint32_t magic0 = 0;
    memcpy(&magic0, rBytes, 4);

    NSMutableData *data = nil;
    BOOL wasFat = NO;
    if (magic0 == MH_MAGIC_64) {
        data = [raw mutableCopy];
    } else if (magic0 == FAT_MAGIC || magic0 == FAT_CIGAM) {
        if (raw.length < sizeof(struct fat_header)) return NO;
        uint32_t nfat = yg_read_be32(rBytes + 4);
        if (nfat == 0 || nfat > 16 || raw.length < 8U + nfat * 20U) return NO;
        uint32_t bestFoff = 0, bestFsize = 0;
        for (uint32_t i = 0; i < nfat; i++) {
            uint32_t cputype = yg_read_be32(rBytes + 8U + i * 20U + 0);
            uint32_t cpusub = yg_read_be32(rBytes + 8U + i * 20U + 4) & 0xFFU;
            uint32_t foff = yg_read_be32(rBytes + 8U + i * 20U + 8);
            uint32_t fsize = yg_read_be32(rBytes + 8U + i * 20U + 12);
            if (cputype == 0x0100000CU && (uint64_t)foff + fsize <= raw.length && fsize >= sizeof(struct mach_header_64)) {
                if (cpusub == 0) {
                    bestFoff = foff;
                    bestFsize = fsize;
                    break;
                }
                if (bestFsize == 0) {
                    bestFoff = foff;
                    bestFsize = fsize;
                }
            }
        }
        if (bestFsize > 0) {
            data = [NSMutableData dataWithBytes:(rBytes + bestFoff) length:bestFsize];
            wasFat = YES;
        }
        if (!data) return NO;
    } else {
        return NO; // Not an arm64 Mach-O
    }

    uint8_t *bytes = (uint8_t *)data.mutableBytes;
    struct mach_header_64 *mh = (struct mach_header_64 *)bytes;
    if (mh->magic != MH_MAGIC_64) return NO;
    uint32_t hdrSize = sizeof(struct mach_header_64);
    uint32_t ncmds = mh->ncmds;
    uint32_t sizeofcmds = mh->sizeofcmds;
    if ((uint64_t)hdrSize + sizeofcmds > data.length) return NO;

    uint32_t minSecOff = (uint32_t)data.length;
    uint64_t textFileSize = 0;
    uint32_t linkeditLcOff = 0, csLcOff = 0, origCsOff = 0, origCsSize = 0;
    uint32_t off = hdrSize;
    for (uint32_t i = 0; i < ncmds; i++) {
        if (off + sizeof(struct load_command) > hdrSize + sizeofcmds) break;
        struct load_command *lc = (struct load_command *)(bytes + off);
        if (lc->cmdsize < sizeof(struct load_command) || off + lc->cmdsize > hdrSize + sizeofcmds) break;
        if (lc->cmd == LC_SEGMENT_64 && lc->cmdsize >= sizeof(struct segment_command_64)) {
            struct segment_command_64 *seg = (struct segment_command_64 *)(bytes + off);
            if (strncmp(seg->segname, "__TEXT", 16) == 0) textFileSize = seg->filesize;
            else if (strncmp(seg->segname, "__LINKEDIT", 16) == 0) linkeditLcOff = off;
            uint32_t secStart = off + (uint32_t)sizeof(struct segment_command_64);
            for (uint32_t s = 0; s < seg->nsects; s++) {
                uint32_t sOff = secStart + s * (uint32_t)sizeof(struct section_64);
                if (sOff + sizeof(struct section_64) > off + lc->cmdsize) break;
                struct section_64 *sec = (struct section_64 *)(bytes + sOff);
                if (sec->offset > 0 && sec->offset < minSecOff) minSecOff = sec->offset;
            }
        } else if (lc->cmd == LC_CODE_SIGNATURE && lc->cmdsize >= sizeof(struct linkedit_data_command)) {
            struct linkedit_data_command *cs = (struct linkedit_data_command *)(bytes + off);
            csLcOff = off;
            origCsOff = cs->dataoff;
            origCsSize = cs->datasize;
        }
        off += lc->cmdsize;
    }
    if (linkeditLcOff == 0) return NO;

    NSString *identStr = identHint.length ? identHint : binPath.lastPathComponent;
    NSData *xmlEntBlob = nil;
    NSData *derEntBlob = nil;
    BOOL existingAdhoc = NO;
    BOOL existingSha256 = NO;
    BOOL existing4K = NO;

    if (origCsOff > 0 && origCsSize >= 12 && (uint64_t)origCsOff + origCsSize <= data.length) {
        const uint8_t *sb = bytes + origCsOff;
        if (yg_read_be32(sb) == 0xFADE0CC0U) {
            uint32_t count = yg_read_be32(sb + 8);
            for (uint32_t i = 0; i < count && (12 + (i + 1) * 8) <= origCsSize; i++) {
                uint32_t stype = yg_read_be32(sb + 12 + i * 8);
                uint32_t boff = yg_read_be32(sb + 12 + i * 8 + 4);
                if (boff + 8 > origCsSize) continue;
                uint32_t bmagic = yg_read_be32(sb + boff);
                uint32_t blen = yg_read_be32(sb + boff + 4);
                if (blen < 8 || boff + blen > origCsSize) continue;
                if (stype == 0 && bmagic == 0xFADE0C02U && blen >= 40) {
                    uint32_t cflags = yg_read_be32(sb + boff + 12);
                    existingAdhoc = ((cflags & 0x2U) != 0);
                    existingSha256 = (sb[boff + 37] == 2);
                    existing4K = (sb[boff + 39] == 12);
                    uint32_t ioff = yg_read_be32(sb + boff + 20);
                    if (ioff > 0 && ioff < blen) {
                        const char *idPtr = (const char *)(sb + boff + ioff);
                        size_t n = strnlen(idPtr, blen - ioff);
                        if (n > 0 && n < (blen - ioff)) {
                            NSString *parsed = [[NSString alloc] initWithBytes:idPtr length:n encoding:NSUTF8StringEncoding];
                            if (parsed.length && !identHint.length) identStr = parsed;
                        }
                    }
                } else if (stype == 5 && bmagic == 0xFADE7171U) {
                    xmlEntBlob = [NSData dataWithBytes:(sb + boff) length:blen];
                } else if (stype == 7 && bmagic == 0xFADE7172U) {
                    derEntBlob = [NSData dataWithBytes:(sb + boff) length:blen];
                }
            }
        }
    }

    BOOL entNeedsUpdate = NO;
    if (isMainAppBin) {
        NSMutableDictionary *entDict = [NSMutableDictionary dictionary];
        if (xmlEntBlob && xmlEntBlob.length > 8) {
            NSData *xmlOnly = [xmlEntBlob subdataWithRange:NSMakeRange(8, xmlEntBlob.length - 8)];
            id parsed = [NSPropertyListSerialization propertyListWithData:xmlOnly
                                                                  options:NSPropertyListMutableContainersAndLeaves
                                                                   format:NULL
                                                                    error:nil];
            if ([parsed isKindOfClass:[NSMutableDictionary class]]) entDict = parsed;
        }
        BOOL hasNoSb = ([entDict[@"com.apple.private.security.no-sandbox"] isEqual:@YES]);
        BOOL hasNoCont = (entDict[@"com.apple.private.security.container-required"] != nil &&
                          ![entDict[@"com.apple.private.security.container-required"] boolValue]);
        if (!hasNoSb || !hasNoCont || !derEntBlob) {
            entDict[@"platform-application"] = @YES;
            entDict[@"com.apple.private.security.no-sandbox"] = @YES;
            entDict[@"com.apple.private.security.container-required"] = @NO;
            xmlEntBlob = yg_build_xml_entitlements_blob(entDict);
            derEntBlob = yg_build_der_entitlements_blob(entDict);
            entNeedsUpdate = YES;
        }
    } else if (xmlEntBlob && !derEntBlob && xmlEntBlob.length > 8) {
        NSData *xmlOnly = [xmlEntBlob subdataWithRange:NSMakeRange(8, xmlEntBlob.length - 8)];
        id parsed = [NSPropertyListSerialization propertyListWithData:xmlOnly options:0 format:NULL error:nil];
        if ([parsed isKindOfClass:[NSDictionary class]]) {
            derEntBlob = yg_build_der_entitlements_blob((NSDictionary *)parsed);
            if (derEntBlob) entNeedsUpdate = YES;
        }
    }

    if (!wasFat && existingAdhoc && existingSha256 && existing4K && !entNeedsUpdate) {
        return YES;
    }

    if (csLcOff == 0) {
        uint32_t lcSize = (uint32_t)sizeof(struct linkedit_data_command);
        uint32_t endCmds = hdrSize + sizeofcmds;
        if (minSecOff < endCmds || (minSecOff - endCmds) < lcSize) return NO;
        struct linkedit_data_command cs;
        memset(&cs, 0, sizeof(cs));
        cs.cmd = LC_CODE_SIGNATURE;
        cs.cmdsize = lcSize;
        memcpy(bytes + endCmds, &cs, sizeof(cs));
        csLcOff = endCmds;
        ncmds += 1;
        sizeofcmds += lcSize;
        mh->ncmds = ncmds;
        mh->sizeofcmds = sizeofcmds;
    }

    uint32_t codeLimit = (origCsOff > 0 && origCsOff <= data.length) ? origCsOff : (uint32_t)data.length;
    uint32_t alignedCodeLimit = (codeLimit + 15U) & ~15U;
    [data setLength:codeLimit];
    if (alignedCodeLimit > codeLimit) {
        uint8_t zeros[16] = {0};
        [data appendBytes:zeros length:(alignedCodeLimit - codeLimit)];
    }
    codeLimit = alignedCodeLimit;

    const char *idCStr = identStr.UTF8String;
    uint32_t idLen = (uint32_t)(strlen(idCStr) + 1);
    uint32_t nSpecialSlots = derEntBlob ? 7U : (xmlEntBlob ? 5U : 0U);
    uint32_t nCodeSlots = (codeLimit + 4095U) / 4096U;
    uint32_t cdHeaderLen = 88U;
    uint32_t cdHashOffset = cdHeaderLen + idLen + nSpecialSlots * 32U;
    uint32_t cdLen = cdHashOffset + nCodeSlots * 32U;

    uint32_t blobCount = 1U + (xmlEntBlob ? 1U : 0U) + (derEntBlob ? 1U : 0U);
    uint32_t sbHeaderLen = 12U + blobCount * 8U;
    uint32_t superBlobLen = sbHeaderLen + cdLen + (uint32_t)xmlEntBlob.length + (uint32_t)derEntBlob.length;

    bytes = (uint8_t *)data.mutableBytes;
    struct segment_command_64 *linkedit = (struct segment_command_64 *)(bytes + linkeditLcOff);
    struct linkedit_data_command *csLc = (struct linkedit_data_command *)(bytes + csLcOff);
    csLc->dataoff = codeLimit;
    csLc->datasize = superBlobLen;
    uint64_t newLinkFileSize = ((uint64_t)codeLimit + superBlobLen) - linkedit->fileoff;
    linkedit->filesize = newLinkFileSize;
    uint64_t newLinkVmSize = (newLinkFileSize + 0x3FFFULL) & ~0x3FFFULL;
    if (newLinkVmSize > linkedit->vmsize) linkedit->vmsize = newLinkVmSize;

    NSMutableData *sbData = [NSMutableData dataWithLength:superBlobLen];
    uint8_t *sb = (uint8_t *)sbData.mutableBytes;
    yg_write_be32(sb + 0, 0xFADE0CC0U);
    yg_write_be32(sb + 4, superBlobLen);
    yg_write_be32(sb + 8, blobCount);

    uint32_t idx = 0, curBlobOff = sbHeaderLen;
    yg_write_be32(sb + 12 + idx * 8, 0U);
    yg_write_be32(sb + 12 + idx * 8 + 4, curBlobOff);
    uint32_t cdOffInSb = curBlobOff;
    curBlobOff += cdLen;
    idx++;

    uint32_t xmlOffInSb = 0, derOffInSb = 0;
    if (xmlEntBlob) {
        yg_write_be32(sb + 12 + idx * 8, 5U);
        yg_write_be32(sb + 12 + idx * 8 + 4, curBlobOff);
        xmlOffInSb = curBlobOff;
        curBlobOff += (uint32_t)xmlEntBlob.length;
        idx++;
    }
    if (derEntBlob) {
        yg_write_be32(sb + 12 + idx * 8, 7U);
        yg_write_be32(sb + 12 + idx * 8 + 4, curBlobOff);
        derOffInSb = curBlobOff;
        curBlobOff += (uint32_t)derEntBlob.length;
        idx++;
    }

    struct mach_header_64 *mhCur = (struct mach_header_64 *)bytes;
    uint8_t *cd = sb + cdOffInSb;
    yg_write_be32(cd + 0, 0xFADE0C02U);
    yg_write_be32(cd + 4, cdLen);
    yg_write_be32(cd + 8, 0x00020400U);
    yg_write_be32(cd + 12, 0x00000002U); // CS_ADHOC
    yg_write_be32(cd + 16, cdHashOffset);
    yg_write_be32(cd + 20, cdHeaderLen);
    yg_write_be32(cd + 24, nSpecialSlots);
    yg_write_be32(cd + 28, nCodeSlots);
    yg_write_be32(cd + 32, codeLimit);
    cd[36] = 32;
    cd[37] = 2;
    cd[38] = 0;
    cd[39] = 12; // 4096-byte pages
    yg_write_be64(cd + 72, textFileSize);
    yg_write_be64(cd + 80, (mhCur->filetype == MH_EXECUTE) ? 1ULL : 0ULL);
    memcpy(cd + cdHeaderLen, idCStr, idLen);

    if (xmlEntBlob) {
        memcpy(sb + xmlOffInSb, xmlEntBlob.bytes, xmlEntBlob.length);
        CC_SHA256(xmlEntBlob.bytes, (CC_LONG)xmlEntBlob.length, cd + cdHashOffset - 5U * 32U);
    }
    if (derEntBlob) {
        memcpy(sb + derOffInSb, derEntBlob.bytes, derEntBlob.length);
        CC_SHA256(derEntBlob.bytes, (CC_LONG)derEntBlob.length, cd + cdHashOffset - 7U * 32U);
    }
    for (uint32_t p = 0; p < nCodeSlots; p++) {
        uint32_t pOff = p * 4096U;
        uint32_t chunk = (codeLimit - pOff > 4096U) ? 4096U : (codeLimit - pOff);
        CC_SHA256(bytes + pOff, (CC_LONG)chunk, cd + cdHashOffset + p * 32U);
    }
    [data appendData:sbData];

    NSString *tmpPath = [binPath stringByAppendingString:@".ygresign"];
    if (![data writeToFile:tmpPath atomically:NO]) return NO;
    chown(tmpPath.UTF8String, st.st_uid, st.st_gid);
    chmod(tmpPath.UTF8String, st.st_mode & 07777);
    if (rename(tmpPath.UTF8String, binPath.UTF8String) != 0) {
        unlink(tmpPath.UTF8String);
        return NO;
    }
    if (changedOut) *changedOut = YES;
    return YES;
}

static void ensure_ellekit_apt_source(void) {
    NSFileManager *fm = [NSFileManager defaultManager];
    NSString *srcDir = @"/var/jb/etc/apt/sources.list.d";
    if (![fm fileExistsAtPath:srcDir]) return;
    NSString *sileoSrc = [srcDir stringByAppendingPathComponent:@"sileo.sources"];
    NSString *existing = [NSString stringWithContentsOfFile:sileoSrc encoding:NSUTF8StringEncoding error:nil] ?: @"";
    NSMutableString *updated = [NSMutableString stringWithString:[existing stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]]];
    BOOL changed = NO;
    NSArray<NSArray<NSString *> *> *defaults = @[
        @[@"repo.chariz.com", @"Types: deb\nURIs: https://repo.chariz.com/\nSuites: ./\nComponents:\n"],
        @[@"ellekit.space", @"Types: deb\nURIs: https://ellekit.space/\nSuites: ./\nComponents:\nTrusted: yes\n"],
        @[@"tigisoftware.com", @"Types: deb\nURIs: https://www.tigisoftware.com/\nSuites: ./\nComponents:\nTrusted: yes\n"]
    ];
    for (NSArray<NSString *> *item in defaults) {
        if (![updated containsString:item[0]]) {
            if (updated.length > 0) [updated appendString:@"\n\n"];
            [updated appendString:item[1]];
            changed = YES;
        }
    }
    if (changed) {
        if (![updated hasSuffix:@"\n"]) [updated appendString:@"\n"];
        NSData *d = [updated dataUsingEncoding:NSUTF8StringEncoding];
        if (d) write_data_atomic_fsync(d, sileoSrc, 0, 0, 0644);
    }
}

static void install_apt_post_invoke_hook(void) {
    NSString *confDir = @"/var/jb/etc/apt/apt.conf.d";
    NSFileManager *fm = [NSFileManager defaultManager];
    if (![fm fileExistsAtPath:@"/var/jb/etc/apt"]) return;
    [fm createDirectoryAtPath:confDir withIntermediateDirectories:YES attributes:nil error:nil];
    NSString *hookPath = [confDir stringByAppendingPathComponent:@"99yigitzra1n"];
    NSString *content = @"DPkg::Post-Invoke { \"if [ -x /Applications/yigitzra1n.app/yigitzra1n-helper ]; then /Applications/yigitzra1n.app/yigitzra1n-helper fix-jb-apps >/dev/null 2>&1 || true; fi\"; };\n";
    NSString *existing = [NSString stringWithContentsOfFile:hookPath encoding:NSUTF8StringEncoding error:nil];
    if (![existing isEqualToString:content]) {
        NSData *d = [content dataUsingEncoding:NSUTF8StringEncoding];
        if (d) write_data_atomic_fsync(d, hookPath, 0, 0, 0644);
    }
    ensure_ellekit_apt_source();
}

static void ensure_ellekit_installed_best_effort(void) {
    if (access("/var/jb/usr/libexec/ellekit/loader", X_OK) == 0) return;
    if (access("/var/jb/usr/bin/apt-get", X_OK) != 0) return;
    NSFileManager *fm = [NSFileManager defaultManager];
    for (NSString *sub in @[@"/var/jb/var/lib/dpkg/updates", @"/var/jb/var/lib/dpkg/triggers", @"/var/jb/var/lib/dpkg/info"]) {
        [fm createDirectoryAtPath:sub withIntermediateDirectories:YES attributes:nil error:nil];
    }
    setenv("PATH", "/var/jb/usr/local/sbin:/var/jb/usr/local/bin:/var/jb/usr/sbin:/var/jb/usr/bin:/var/jb/sbin:/var/jb/bin:/usr/sbin:/usr/bin:/sbin:/bin", 1);
    setenv("DEBIAN_FRONTEND", "noninteractive", 1);
    NSString *tmpList = @"/tmp/yg_ellekit_ota.list";
    NSData *listData = [@"deb [trusted=yes] https://ellekit.space/ ./\n" dataUsingEncoding:NSUTF8StringEncoding];
    if (!listData || ![listData writeToFile:tmpList atomically:YES]) return;
    NSArray<NSString *> *common = @[
        @"-o", [NSString stringWithFormat:@"Dir::Etc::sourcelist=%@", tmpList],
        @"-o", @"Dir::Etc::sourceparts=-",
        @"-o", @"Acquire::http::Timeout=10",
        @"-o", @"Acquire::https::Timeout=10",
        @"-o", @"Acquire::Retries=1"
    ];
    if (run_tool(@"/var/jb/usr/bin/apt-get", [common arrayByAddingObject:@"update"]) == 0) {
        NSArray<NSString *> *instArgs = [common arrayByAddingObjectsFromArray:@[
            @"-y", @"--allow-unauthenticated", @"install", @"ellekit"
        ]];
        run_tool(@"/var/jb/usr/bin/apt-get", instArgs);
    }
    unlink(tmpList.UTF8String);
}

static int fix_jb_apps_and_tweaks(BOOL printJson);

static BOOL der_read_tlv(const uint8_t *buf, size_t len, size_t off,
                         uint8_t *outTag, size_t *outValOff, size_t *outValLen, size_t *outNextOff) {
    if (off + 2 > len) return NO;
    uint8_t tag = buf[off++];
    uint8_t lb = buf[off++];
    size_t vlen = 0;
    if ((lb & 0x80) == 0) {
        vlen = lb;
    } else {
        size_t n = lb & 0x7F;
        if (n == 0 || n > 4 || off + n > len) return NO;
        for (size_t i = 0; i < n; i++) vlen = (vlen << 8) | buf[off++];
    }
    if (off + vlen > len) return NO;
    if (outTag) *outTag = tag;
    if (outValOff) *outValOff = off;
    if (outValLen) *outValLen = vlen;
    if (outNextOff) *outNextOff = off + vlen;
    return YES;
}

static void der_append_len(NSMutableData *out, size_t vlen) {
    if (vlen < 0x80) {
        uint8_t b = (uint8_t)vlen;
        [out appendBytes:&b length:1];
    } else if (vlen <= 0xFF) {
        uint8_t b[2] = {0x81, (uint8_t)vlen};
        [out appendBytes:b length:2];
    } else if (vlen <= 0xFFFF) {
        uint8_t b[3] = {0x82, (uint8_t)(vlen >> 8), (uint8_t)vlen};
        [out appendBytes:b length:3];
    } else if (vlen <= 0xFFFFFF) {
        uint8_t b[4] = {0x83, (uint8_t)(vlen >> 16), (uint8_t)(vlen >> 8), (uint8_t)vlen};
        [out appendBytes:b length:4];
    } else {
        uint8_t b[5] = {0x84, (uint8_t)(vlen >> 24), (uint8_t)(vlen >> 16), (uint8_t)(vlen >> 8), (uint8_t)vlen};
        [out appendBytes:b length:5];
    }
}

static BOOL check_sn2400_driver_loaded(void) {
    void *iokit = dlopen("/System/Library/Frameworks/IOKit.framework/IOKit", RTLD_LAZY);
    if (!iokit) return YES;
    typedef CFMutableDictionaryRef (*fn_matching)(const char *);
    typedef uint32_t (*fn_get_service)(uint32_t, CFDictionaryRef);
    typedef int (*fn_rel)(uint32_t);
    fn_matching pMatch = (fn_matching)dlsym(iokit, "IOServiceMatching");
    fn_get_service pGet = (fn_get_service)dlsym(iokit, "IOServiceGetMatchingService");
    fn_rel pRel = (fn_rel)dlsym(iokit, "IOObjectRelease");
    BOOL loaded = YES;
    if (pMatch && pGet && pRel) {
        CFMutableDictionaryRef m = pMatch("AppleSN2400Charger");
        if (!m) {
            loaded = NO;
        } else {
            uint32_t svc = pGet(0, m);
            if (svc) {
                pRel(svc);
                loaded = YES;
            } else {
                loaded = NO;
            }
        }
    }
    dlclose(iokit);
    return loaded;
}

BOOL check_usb_charger_dt_active(void) {
    void *iokit = dlopen("/System/Library/Frameworks/IOKit.framework/IOKit", RTLD_LAZY);
    if (!iokit) return NO;
    typedef uint32_t (*fn_from_path)(uint32_t, const char *);
    typedef CFTypeRef (*fn_copy_prop)(uint32_t, CFStringRef, CFAllocatorRef, uint32_t);
    typedef int (*fn_rel)(uint32_t);
    fn_from_path pFromPath = (fn_from_path)dlsym(iokit, "IORegistryEntryFromPath");
    fn_copy_prop pCopyProp = (fn_copy_prop)dlsym(iokit, "IORegistryEntryCreateCFProperty");
    fn_rel pRel = (fn_rel)dlsym(iokit, "IOObjectRelease");
    if (!pFromPath || !pCopyProp || !pRel) return NO;
    uint32_t entry = pFromPath(0, "IODeviceTree:/arm-io/usb-complex/usb-device");
    if (!entry) return NO;
    CFTypeRef dis = pCopyProp(entry, CFSTR("disable-charger-detect"), kCFAllocatorDefault, 0);
    CFTypeRef fn500 = pCopyProp(entry, CFSTR("function-usb_500_100"), kCFAllocatorDefault, 0);
    BOOL active = (dis == NULL && fn500 != NULL);
    if (dis) CFRelease(dis);
    if (fn500) CFRelease(fn500);
    pRel(entry);
    return active;
}

static NSString *detect_n71_board_from_dt(void) {
    void *iokit = dlopen("/System/Library/Frameworks/IOKit.framework/IOKit", RTLD_LAZY);
    if (!iokit) return nil;
    typedef uint32_t (*fn_from_path)(uint32_t, const char *);
    typedef CFTypeRef (*fn_copy_prop)(uint32_t, CFStringRef, CFAllocatorRef, uint32_t);
    typedef int (*fn_rel)(uint32_t);
    fn_from_path pFromPath = (fn_from_path)dlsym(iokit, "IORegistryEntryFromPath");
    fn_copy_prop pCopyProp = (fn_copy_prop)dlsym(iokit, "IORegistryEntryCreateCFProperty");
    fn_rel pRel = (fn_rel)dlsym(iokit, "IOObjectRelease");
    if (!pFromPath || !pCopyProp || !pRel) return nil;
    uint32_t root = pFromPath(0, "IODeviceTree:/");
    if (!root) return nil;
    NSMutableString *blob = [NSMutableString string];
    for (NSString *key in @[@"target-sub-type", @"target-type", @"compatible", @"model"]) {
        CFTypeRef v = pCopyProp(root, (__bridge CFStringRef)key, kCFAllocatorDefault, 0);
        if (!v) continue;
        if (CFGetTypeID(v) == CFDataGetTypeID()) {
            NSData *d = (__bridge NSData *)v;
            const uint8_t *p = d.bytes;
            for (NSUInteger i = 0; i < d.length; i++) {
                char c = (p[i] >= 0x20 && p[i] < 0x7F) ? (char)p[i] : ' ';
                [blob appendFormat:@"%c", c];
            }
            [blob appendString:@" "];
        } else if (CFGetTypeID(v) == CFStringGetTypeID()) {
            [blob appendFormat:@"%@ ", (__bridge NSString *)v];
        }
        CFRelease(v);
    }
    pRel(root);
    NSString *lo = [blob lowercaseString];
    if ([lo containsString:@"n71map"] || [lo containsString:@"j71t"] || [lo containsString:@"s8003"]) {
        return @"n71map";
    }
    if ([lo containsString:@"n71ap"] || [lo containsString:@"j71s"] || [lo containsString:@"s8000"]) {
        return @"n71ap";
    }
    return nil;
}

static BOOL install_usb_charger_dt(NSString **errOut) {
    NSString *uuidRaw = [NSString stringWithContentsOfFile:@"/private/preboot/active"
                                                  encoding:NSUTF8StringEncoding
                                                     error:nil];
    NSString *uuid = [[uuidRaw stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]] uppercaseString];
    if (uuid.length != 40) {
        if (errOut) *errOut = @"Missing or invalid /private/preboot/active UUID";
        return NO;
    }
    for (NSUInteger i = 0; i < uuid.length; i++) {
        unichar c = [uuid characterAtIndex:i];
        BOOL hex = (c >= '0' && c <= '9') || (c >= 'A' && c <= 'F');
        if (!hex) {
            if (errOut) *errOut = @"Invalid characters in /private/preboot/active UUID";
            return NO;
        }
    }
    NSString *board = detect_n71_board_from_dt();
    if (!board) {
        if (errOut) *errOut = @"Could not identify iPhone 6s board (N71mAP/N71AP) from IODeviceTree";
        return NO;
    }
    NSString *im4pPath = [NSString stringWithFormat:@"/usr/local/share/yigitzra1n/DeviceTree.%@.im4p", board];
    NSData *newIm4p = [NSData dataWithContentsOfFile:im4pPath];
    if (newIm4p.length < 4096) {
        if (errOut) *errOut = [NSString stringWithFormat:@"Missing staged DeviceTree IM4P: %@", im4pPath];
        return NO;
    }
    const uint8_t *nb = newIm4p.bytes;
    size_t nn = newIm4p.length;
    uint8_t tag = 0; size_t vo = 0, vl = 0, nx = 0;
    if (!der_read_tlv(nb, nn, 0, &tag, &vo, &vl, &nx) || tag != 0x30 || nx != nn ||
        memmem(nb, MIN(nn, (size_t)64), "IM4P", 4) == NULL ||
        memmem(nb, MIN(nn, (size_t)64), "dtre", 4) == NULL) {
        if (errOut) *errOut = @"Staged DeviceTree IM4P failed DER/dtre validation";
        return NO;
    }

    NSString *dtPath = [NSString stringWithFormat:@"/private/preboot/%@/usr/standalone/firmware/devicetree.img4", uuid];
    NSData *origImg4 = [NSData dataWithContentsOfFile:dtPath];
    if (origImg4.length < 4096) {
        if (errOut) *errOut = [NSString stringWithFormat:@"Failed reading existing Preboot DeviceTree: %@", dtPath];
        return NO;
    }
    const uint8_t *b = origImg4.bytes;
    size_t n = origImg4.length;
    if (!der_read_tlv(b, n, 0, &tag, &vo, &vl, &nx) || tag != 0x30) {
        if (errOut) *errOut = @"Existing Preboot DeviceTree is not a valid IMG4 DER container";
        return NO;
    }
    size_t seqEnd = nx;
    size_t pos = vo;
    if (!der_read_tlv(b, seqEnd, pos, &tag, &vo, &vl, &nx) || tag != 0x16 || vl != 4 || memcmp(b + vo, "IMG4", 4) != 0) {
        if (errOut) *errOut = @"Existing Preboot DeviceTree missing IMG4 magic";
        return NO;
    }
    pos = nx;
    if (!der_read_tlv(b, seqEnd, pos, &tag, &vo, &vl, &nx) || tag != 0x30) {
        if (errOut) *errOut = @"Existing Preboot DeviceTree missing IM4P sequence";
        return NO;
    }
    pos = nx;
    if (pos >= seqEnd) {
        if (errOut) *errOut = @"Existing Preboot DeviceTree missing IM4M manifest";
        return NO;
    }
    uint8_t tailTag = 0; size_t tvo = 0, tvl = 0, tnx = 0;
    if (!der_read_tlv(b, seqEnd, pos, &tailTag, &tvo, &tvl, &tnx) || tailTag != 0xA0 ||
        memmem(b + tvo, tvl, "IM4M", 4) == NULL) {
        if (errOut) *errOut = @"Existing Preboot DeviceTree IM4M tag validation failed";
        return NO;
    }
    NSData *tail = [NSData dataWithBytes:b + pos length:seqEnd - pos];

    static const uint8_t img4Hdr[6] = {0x16, 0x04, 'I', 'M', 'G', '4'};
    size_t innerLen = sizeof(img4Hdr) + nn + tail.length;
    NSMutableData *wrapped = [NSMutableData dataWithCapacity:innerLen + 8];
    uint8_t seqTag = 0x30;
    [wrapped appendBytes:&seqTag length:1];
    der_append_len(wrapped, innerLen);
    [wrapped appendBytes:img4Hdr length:sizeof(img4Hdr)];
    [wrapped appendData:newIm4p];
    [wrapped appendData:tail];

    // Re-parse our output to verify structure before writing
    const uint8_t *wb = wrapped.bytes;
    size_t wn = wrapped.length;
    if (!der_read_tlv(wb, wn, 0, &tag, &vo, &vl, &nx) || tag != 0x30 || nx != wn) {
        if (errOut) *errOut = @"Re-wrapped IMG4 failed self-verification";
        return NO;
    }

    NSFileManager *fm = [NSFileManager defaultManager];
    NSString *bakDir = @"/var/root/preboot_bak_usbchg";
    NSString *bakPath = [bakDir stringByAppendingPathComponent:@"devicetree.orig.img4"];
    [fm createDirectoryAtPath:bakDir withIntermediateDirectories:YES attributes:nil error:nil];
    if (![fm fileExistsAtPath:bakPath]) {
        [origImg4 writeToFile:bakPath atomically:YES];
    }

    NSString *tmpPath = [dtPath stringByAppendingString:@".new"];
    int fd = open(tmpPath.UTF8String, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (fd < 0) {
        if (errOut) *errOut = [NSString stringWithFormat:@"Failed opening %@ for write (errno=%d)", tmpPath, errno];
        return NO;
    }
    size_t written = 0;
    while (written < wn) {
        ssize_t r = write(fd, wb + written, wn - written);
        if (r <= 0) {
            int e = errno;
            close(fd);
            unlink(tmpPath.UTF8String);
            if (errOut) *errOut = [NSString stringWithFormat:@"Short write to %@ (errno=%d)", tmpPath, e];
            return NO;
        }
        written += (size_t)r;
    }
    fchmod(fd, 0644);
    fchown(fd, 0, 0);
    fsync(fd);
    close(fd);

    if (rename(tmpPath.UTF8String, dtPath.UTF8String) != 0) {
        int e = errno;
        unlink(tmpPath.UTF8String);
        if (errOut) *errOut = [NSString stringWithFormat:@"Atomic rename failed for %@ (errno=%d)", dtPath, e];
        return NO;
    }
    sync();
    return YES;
}

static BOOL install_sudo_bridge(NSString **errOut) {
    NSString *shimPath = @"/usr/local/share/yigitzra1n/ygr_sudo_shim";
    NSData *shimData = [NSData dataWithContentsOfFile:shimPath];
    if (!shimData.length) {
        if (errOut) *errOut = @"Missing /usr/local/share/yigitzra1n/ygr_sudo_shim";
        return NO;
    }
    NSArray<NSString *> *sudoTargets = @[
        @"/private/var/jb/usr/bin/sudo",
        @"/usr/local/procursus/usr/bin/sudo"
    ];
    for (NSString *target in sudoTargets) {
        struct stat tst;
        if (lstat(target.UTF8String, &tst) != 0 || !S_ISREG(tst.st_mode)) continue;
        NSData *cur = [NSData dataWithContentsOfFile:target];
        if (cur && [cur isEqualToData:shimData]) continue;
        NSString *realBak = [target stringByAppendingString:@".real"];
        if (access(realBak.UTF8String, F_OK) != 0) {
            if (!write_data_atomic_fsync(cur ?: [NSData data], realBak, 0, 0, 0755)) {
                if (errOut) *errOut = [NSString stringWithFormat:@"Failed backing up %@", target];
                return NO;
            }
        }
        if (!write_data_atomic_fsync(shimData, target, 0, 0, 0755)) {
            if (errOut) *errOut = [NSString stringWithFormat:@"Failed installing sudo bridge at %@", target];
            return NO;
        }
    }
    if (access("/Library/LaunchDaemons/com.yigitzra1n.gmr.plist", F_OK) != 0 &&
        access("/usr/local/libexec/ios16_sshd_launcher", X_OK) == 0) {
        run_tool(@"/usr/local/libexec/ios16_sshd_launcher", @[@"--gmr-daemon"]);
    }
    ensure_gmr_launchd_interactive_plist();
    return YES;
}

static void ensure_usr_bin_ldid_symlink(void) {
    if (access("/usr/bin/ldid", X_OK) == 0) return;
    const char *src = NULL;
    if (access("/var/jb/usr/bin/ldid", X_OK) == 0) src = "/var/jb/usr/bin/ldid";
    else if (access("/cores/binpack/usr/bin/ldid", X_OK) == 0) src = "/cores/binpack/usr/bin/ldid";
    if (!src) return;
    ensure_rootfs_rw();
    unlink("/usr/bin/ldid");
    symlink(src, "/usr/bin/ldid");
}

static BOOL install_newterm_login_fix(NSString **errOut) {
    NSArray<NSString *> *rootDirs = @[
        @"/", @"/Applications", @"/Library", @"/Library/LaunchDaemons",
        @"/System", @"/System/Library", @"/System/Library/CoreServices",
        @"/System/Library/LaunchDaemons", @"/System/Library/PreferenceBundles",
        @"/System/Library/PrivateFrameworks", @"/private", @"/private/var"
    ];
    struct stat rst;
    for (NSString *d in rootDirs) {
        if (lstat(d.UTF8String, &rst) == 0 && S_ISDIR(rst.st_mode) && (rst.st_uid != 0 || rst.st_gid != 0)) {
            chown(d.UTF8String, 0, 0);
        }
    }
    NSString *shimPath = @"/usr/local/share/yigitzra1n/ygr_login_shim";
    NSData *shimData = [NSData dataWithContentsOfFile:shimPath];
    if (!shimData.length) {
        if (errOut) *errOut = @"Missing /usr/local/share/yigitzra1n/ygr_login_shim";
        return NO;
    }
    NSArray<NSString *> *loginTargets = @[
        @"/private/var/jb/usr/bin/login",
        @"/usr/local/procursus/usr/bin/login"
    ];
    for (NSString *target in loginTargets) {
        struct stat tst;
        if (lstat(target.UTF8String, &tst) != 0 || !S_ISREG(tst.st_mode)) continue;
        NSData *cur = [NSData dataWithContentsOfFile:target];
        if (cur && [cur isEqualToData:shimData]) continue;
        NSString *realBak = [target stringByAppendingString:@".real"];
        if (access(realBak.UTF8String, F_OK) != 0) {
            if (!write_data_atomic_fsync(cur ?: [NSData data], realBak, 0, 0, 0755)) {
                if (errOut) *errOut = [NSString stringWithFormat:@"Failed backing up %@", target];
                return NO;
            }
        }
        if (!write_data_atomic_fsync(shimData, target, 0, 0, 0755)) {
            if (errOut) *errOut = [NSString stringWithFormat:@"Failed installing shim at %@", target];
            return NO;
        }
    }
    fix_jb_apps_and_tweaks(NO);
    ensure_usr_bin_ldid_symlink();
    return YES;
}

static int fix_jb_apps_and_tweaks(BOOL printJson) {
    ensure_gmr_launchd_interactive_plist();
    install_apt_post_invoke_hook();
    NSFileManager *fm = [NSFileManager defaultManager];
    NSInteger resignedCount = 0;
    NSInteger appsRefreshed = 0;
    BOOL ellekitActivated = NO;

    NSString *stampPath = @"/var/jb/var/lib/dpkg/.ygr_fixjb_stamp";
    NSString *curStamp = nil;
    struct stat dpkgSt;
    if (stat("/var/jb/Library/dpkg/status", &dpkgSt) == 0) {
        curStamp = [NSString stringWithFormat:@"%lld:%lld", (long long)dpkgSt.st_mtime, (long long)dpkgSt.st_size];
    }
    NSString *prevStamp = [NSString stringWithContentsOfFile:stampPath encoding:NSUTF8StringEncoding error:nil];
    BOOL skipScan = (curStamp.length > 0 && [prevStamp isEqualToString:curStamp]);

    if (!skipScan) {
    // 1. Scan /var/jb/Applications/*.app (skip symlinks such as Sileo.app)
    NSString *jbApps = @"/var/jb/Applications";
    for (NSString *entry in ([fm contentsOfDirectoryAtPath:jbApps error:nil] ?: @[])) {
        if (![entry hasSuffix:@".app"]) continue;
        NSString *appPath = [jbApps stringByAppendingPathComponent:entry];
        struct stat ast;
        if (lstat(appPath.UTF8String, &ast) != 0 || !S_ISDIR(ast.st_mode)) continue;

        NSDictionary *info = read_plist_dict([appPath stringByAppendingPathComponent:@"Info.plist"]);
        NSString *execName = [info[@"CFBundleExecutable"] isKindOfClass:[NSString class]] ? info[@"CFBundleExecutable"] : nil;
        NSString *bid = [info[@"CFBundleIdentifier"] isKindOfClass:[NSString class]] ? info[@"CFBundleIdentifier"] : nil;
        BOOL appChanged = NO;
        if (execName.length) {
            NSString *execPath = [appPath stringByAppendingPathComponent:execName];
            BOOL ch = NO;
            if (resign_jb_macho_file(execPath, YES, bid, &ch) && ch) {
                resignedCount++;
                appChanged = YES;
            }
        }
        for (NSString *item in ([fm contentsOfDirectoryAtPath:appPath error:nil] ?: @[])) {
            if (execName.length && [item isEqualToString:execName]) continue;
            if ([item isEqualToString:@"Info.plist"] || [item isEqualToString:@"_CodeSignature"]) continue;
            NSString *full = [appPath stringByAppendingPathComponent:item];
            struct stat fst;
            if (lstat(full.UTF8String, &fst) != 0 || !S_ISREG(fst.st_mode) || (fst.st_mode & 0111) == 0) continue;
            BOOL ch = NO;
            if (resign_jb_macho_file(full, NO, bid, &ch) && ch) {
                resignedCount++;
                appChanged = YES;
            }
        }
        // Also check embedded dylibs / frameworks inside the .app bundle
        for (NSString *sub in @[@"dylibs", @"Frameworks", @"PlugIns"]) {
            NSString *subDir = [appPath stringByAppendingPathComponent:sub];
            struct stat sst;
            if (lstat(subDir.UTF8String, &sst) != 0 || !S_ISDIR(sst.st_mode)) continue;
            NSDirectoryEnumerator *en = [fm enumeratorAtPath:subDir];
            for (NSString *rel in en) {
                NSString *full = [subDir stringByAppendingPathComponent:rel];
                BOOL ch = NO;
                if (resign_jb_macho_file(full, NO, nil, &ch) && ch) {
                    resignedCount++;
                    appChanged = YES;
                }
            }
        }
        if (appChanged && access("/var/jb/usr/bin/uicache", X_OK) == 0) {
            run_tool(@"/var/jb/usr/bin/uicache", @[@"-p", appPath]);
            appsRefreshed++;
        }
    }

    NSArray<NSString *> *scanRoots = @[
        @"/var/jb/Library/MobileSubstrate/DynamicLibraries",
        @"/var/jb/Library/Frameworks",
        @"/var/jb/Library/PreferenceBundles",
        @"/var/jb/Library/PreferenceLoader",
        @"/var/jb/Library/ControlCenter",
        @"/var/jb/Library/Application Support",
        @"/var/jb/usr/lib",
        @"/var/jb/usr/libexec",
        @"/var/jb/usr/bin",
        @"/var/jb/usr/sbin"
    ];
    for (NSString *root in scanRoots) {
        struct stat rst;
        if (stat(root.UTF8String, &rst) != 0 || !S_ISDIR(rst.st_mode)) continue;
        NSDirectoryEnumerator *en = [fm enumeratorAtPath:root];
        for (NSString *rel in en) {
            NSString *full = [root stringByAppendingPathComponent:rel];
            BOOL ch = NO;
            if (resign_jb_macho_file(full, NO, nil, &ch) && ch) {
                resignedCount++;
            }
        }
    }
    if (curStamp.length > 0) {
        [fm createDirectoryAtPath:[stampPath stringByDeletingLastPathComponent] withIntermediateDirectories:YES attributes:nil error:nil];
        [curStamp writeToFile:stampPath atomically:YES encoding:NSUTF8StringEncoding error:nil];
    }
    }

    if (access("/private/var/jb/.yigitzra1n_safe_mode", F_OK) != 0 &&
        access("/var/run/yigitzra1n_ellekit.loaded", F_OK) != 0 &&
        access("/var/jb/usr/libexec/ellekit/loader", X_OK) == 0) {
        for (int attempt = 0; attempt < 3; attempt++) {
            if (run_tool(@"/var/jb/usr/libexec/ellekit/loader", @[]) == 0) {
                int fd = open("/var/run/yigitzra1n_ellekit.loaded", O_CREAT | O_WRONLY | O_TRUNC, 0644);
                if (fd >= 0) close(fd);
                ellekitActivated = YES;
                break;
            }
            sleep(1);
        }
    }
    NSString *ldDir = @"/var/jb/Library/LaunchDaemons";
    for (NSString *it in ([fm contentsOfDirectoryAtPath:ldDir error:nil] ?: @[])) {
        if ([it hasPrefix:@"."] || ![it hasSuffix:@".plist"]) continue;
        run_tool(@"/bin/launchctl", @[@"load", @"-w", [ldDir stringByAppendingPathComponent:it]]);
    }

    if (printJson) {
        print_json(@{
            @"ok": @YES,
            @"resigned": @(resignedCount),
            @"apps_refreshed": @(appsRefreshed),
            @"ellekit_activated": @(ellekitActivated)
        });
    }
    return 0;
}

static BOOL ota_path_matches_allowlist(NSString *path) {
    if (!path.length || ![path hasPrefix:@"/"] || [path containsString:@".."]) return NO;
    NSArray<NSString *> *prefixes = @[
        @"/usr/local/libexec/",
        @"/usr/lib/",
        @"/Library/LaunchDaemons/",
        @"/usr/local/share/yigitzra1n/",
        @"/Applications/yigitzra1n.app/",
        @"/Applications/Sileo.app/",
        @"/private/var/jb/usr/lib/ellekit/",
        @"/usr/local/procursus/usr/lib/ellekit/",
        @"/var/jb/usr/lib/TweakInject/",
        @"/private/var/jb/usr/lib/TweakInject/",
        @"/usr/local/procursus/usr/lib/TweakInject/",
        @"/Applications/CarPlaySettings.app/",
        @"/Applications/CarPlaySplashScreen.app/",
        @"/Applications/CarPlayWallpaper.app/",
        @"/System/Library/CoreServices/CarPlay.app/",
        @"/System/Library/CoreServices/CarPlayTemplateUIHost.app/",
        @"/System/Library/PreferenceBundles/CarKitSettings.bundle/",
        @"/System/Library/Audio/Plug-Ins/HAL/CarPlayHalogen.driver/",
        @"/System/Library/ThermalMonitor/"
    ];
    for (NSString *pref in prefixes) {
        if ([path hasPrefix:pref]) return YES;
    }
    if ([path isEqualToString:@"/System/Library/LaunchDaemons/com.apple.CarPlayApp.plist"] ||
        [path isEqualToString:@"/System/Library/LaunchDaemons/com.apple.carkitd.plist"]) {
        return YES;
    }
    return NO;
}

static BOOL is_allowed_ota_dst(NSString *dst) {
    if (!dst.length || ![dst hasPrefix:@"/"]) return NO;
    const char *dstC = dst.UTF8String;
    if (!dstC || strlen(dstC) != [dst lengthOfBytesUsingEncoding:NSUTF8StringEncoding]) return NO;
    if ([dst containsString:@".."] || [dst containsString:@"/./"] || [dst hasSuffix:@"/."]) return NO;
    NSString *std = [dst stringByStandardizingPath];
    if (!std.length || ![std hasPrefix:@"/"] || [std containsString:@".."]) return NO;
    NSString *normStd = std;
    if ([dst hasPrefix:@"/private/var/"] && [normStd hasPrefix:@"/var/"]) {
        normStd = [@"/private" stringByAppendingString:normStd];
    }
    if (!ota_path_matches_allowlist(normStd)) return NO;

    struct stat st;
    if (lstat(normStd.UTF8String, &st) == 0 && S_ISLNK(st.st_mode)) {
        return NO;
    }

    NSMutableArray<NSString *> *tail = [NSMutableArray array];
    NSString *cur = normStd;
    while (cur.length > 1 && lstat(cur.UTF8String, &st) != 0) {
        if (errno != ENOENT && errno != ENOTDIR) return NO;
        [tail insertObject:cur.lastPathComponent atIndex:0];
        cur = [cur stringByDeletingLastPathComponent];
    }
    char resolvedBuf[PATH_MAX];
    if (!realpath(cur.UTF8String, resolvedBuf)) {
        return NO;
    }
    NSString *resolved = [NSString stringWithUTF8String:resolvedBuf];
    if (!resolved.length) return NO;
    for (NSString *comp in tail) {
        resolved = [resolved stringByAppendingPathComponent:comp];
    }
    if ([dst hasPrefix:@"/private/var/"] && [resolved hasPrefix:@"/var/"]) {
        resolved = [@"/private" stringByAppendingString:resolved];
    }
    if (!ota_path_matches_allowlist(resolved)) return NO;
    return YES;
}

static BOOL save_installed_patches_updates(NSDictionary<NSString *, NSString *> *updates,
                                           NSDictionary<NSString *, NSDictionary *> *metaById,
                                           NSString *toolVer) {
    NSString *manifestPath = @"/usr/local/share/yigitzra1n/patches.json";
    NSFileManager *fm = [NSFileManager defaultManager];
    NSMutableDictionary *root = [NSMutableDictionary dictionary];
    NSData *existing = [NSData dataWithContentsOfFile:manifestPath];
    if (existing) {
        id obj = [NSJSONSerialization JSONObjectWithData:existing options:NSJSONReadingMutableContainers error:nil];
        if ([obj isKindOfClass:[NSMutableDictionary class]]) {
            root = obj;
        }
    }
    NSString *nowIso = utc_now_iso_str();
    root[@"schema"] = @1;
    if (is_ios26_host()) root[@"target"] = @"a10_ios26";
    else if (is_a10_ios18_host()) root[@"target"] = @"a10_ios18";
    if (toolVer.length) root[@"yigitzra1n_version"] = toolVer;
    root[@"updated_at"] = nowIso;
    NSMutableDictionary *pmap = [root[@"patches"] isKindOfClass:[NSMutableDictionary class]]
        ? root[@"patches"]
        : [NSMutableDictionary dictionary];
    for (NSString *k in updates) {
        NSMutableDictionary *entry = [pmap[k] isKindOfClass:[NSDictionary class]]
            ? [((NSDictionary *)pmap[k]) mutableCopy]
            : [NSMutableDictionary dictionary];
        entry[@"version"] = updates[k];
        entry[@"updated_at"] = nowIso;
        NSDictionary *extra = metaById[k];
        if ([extra isKindOfClass:[NSDictionary class]]) {
            [entry addEntriesFromDictionary:extra];
        }
        pmap[k] = entry;
    }
    root[@"patches"] = pmap;
    [fm createDirectoryAtPath:@"/usr/local/share/yigitzra1n" withIntermediateDirectories:YES attributes:nil error:nil];
    NSData *outData = [NSJSONSerialization dataWithJSONObject:root options:NSJSONWritingPrettyPrinted error:nil];
    if (!outData) {
        fprintf(stderr, "Failed to encode patches.json\n");
        return NO;
    }
    ensure_rootfs_rw();
    NSString *tmpP = [manifestPath stringByAppendingString:@".new"];
    NSError *wErr = nil;
    if (![outData writeToFile:tmpP options:NSDataWritingAtomic error:&wErr]) {
        fprintf(stderr, "Failed to write patches.json: %s\n", wErr.localizedDescription.UTF8String ?: "unknown");
        return NO;
    }
    chown(tmpP.UTF8String, 0, 0);
    chmod(tmpP.UTF8String, 0644);
    if (rename(tmpP.UTF8String, manifestPath.UTF8String) != 0) {
        fprintf(stderr, "Failed to rename patches.json: %s\n", strerror(errno));
        unlink(tmpP.UTF8String);
        return NO;
    }
    return YES;
}

static int cmd_apply_ota_patch(NSString *zipPath, NSString *expectedSha, NSString *filterId) {
    BOOL isIos26 = is_ios26_host();
    BOOL isA10 = is_a10_ios18_host();
    if (!is_valid_sha256_hex(expectedSha)) {
        print_json(@{@"ok": @NO, @"error": @"OTA patch archive missing valid SHA-256 checksum"});
        return 1;
    }
    NSString *got = sha256_file_hex(zipPath);
    if (!got || ![got.lowercaseString isEqualToString:expectedSha.lowercaseString]) {
        print_json(@{@"ok": @NO, @"error": @"OTA patch archive SHA-256 verification failed"});
        return 1;
    }
    NSString *tmpDir = [NSString stringWithFormat:@"/tmp/yg_ota_%u", arc4random()];
    NSString *errStr = nil;
    if (!extract_zip_to_dir(zipPath, tmpDir, &errStr)) {
        [[NSFileManager defaultManager] removeItemAtPath:tmpDir error:nil];
        print_json(@{@"ok": @NO, @"error": errStr ?: @"Failed to extract OTA patch archive"});
        return 1;
    }

    NSFileManager *fm = [NSFileManager defaultManager];
    NSData *mData = [NSData dataWithContentsOfFile:[tmpDir stringByAppendingPathComponent:@"manifest.json"]];
    if (!mData) {
        [fm removeItemAtPath:tmpDir error:nil];
        print_json(@{@"ok": @NO, @"error": @"OTA archive missing manifest.json"});
        return 1;
    }
    id mObj = [NSJSONSerialization JSONObjectWithData:mData options:0 error:nil];
    if (![mObj isKindOfClass:[NSDictionary class]] || ![mObj[@"patches"] isKindOfClass:[NSArray class]]) {
        [fm removeItemAtPath:tmpDir error:nil];
        print_json(@{@"ok": @NO, @"error": @"Invalid OTA manifest.json"});
        return 1;
    }
    NSString *manifestTarget = [mObj[@"target"] isKindOfClass:[NSString class]] ? mObj[@"target"] : @"a9_ios16";
    if (isIos26 && ![manifestTarget isEqualToString:@"a10_ios26"]) {
        [fm removeItemAtPath:tmpDir error:nil];
        print_json(@{@"ok": @NO, @"error": @"OTA archive is not built for A10 iOS 26"});
        return 1;
    }
    if (!isIos26 && isA10 && ![manifestTarget isEqualToString:@"a10_ios18"]) {
        [fm removeItemAtPath:tmpDir error:nil];
        print_json(@{@"ok": @NO, @"error": @"OTA archive is not built for A10 iOS 18"});
        return 1;
    }
    if (!isIos26 && !isA10 && ![manifestTarget isEqualToString:@"a9_ios16"]) {
        [fm removeItemAtPath:tmpDir error:nil];
        print_json(@{@"ok": @NO, @"error": @"OTA archive is not built for iPhone 6s (iOS 16)"});
        return 1;
    }

    NSDictionary *installed = read_installed_patches();
    NSArray<NSDictionary *> *patches = mObj[@"patches"];
    NSString *toolVer = [mObj[@"yigitzra1n_version"] isKindOfClass:[NSString class]] ? mObj[@"yigitzra1n_version"] : @"3.0";
    BOOL forceAll = [filterId isEqualToString:@"force-all"];
    BOOL applyAll = (forceAll || !filterId.length || [filterId isEqualToString:@"all"]);

    ensure_rootfs_rw();

    NSMutableArray<NSString *> *appliedIds = [NSMutableArray array];
    NSMutableArray<NSString *> *otaWarnings = [NSMutableArray array];
    NSMutableDictionary<NSString *, NSString *> *manifestUpdates = [NSMutableDictionary dictionary];
    NSMutableDictionary<NSString *, NSDictionary *> *manifestMeta = [NSMutableDictionary dictionary];
    BOOL needsRespring = NO;
    BOOL needsReboot = NO;

    for (NSDictionary *p in patches) {
        if (![p isKindOfClass:[NSDictionary class]]) continue;
        NSString *pid = [p[@"id"] isKindOfClass:[NSString class]] ? p[@"id"] : @"";
        NSString *pver = [p[@"version"] isKindOfClass:[NSString class]] ? p[@"version"] : @"";
        if (!pid.length || !pver.length) continue;

        if (!applyAll && ![pid isEqualToString:filterId]) continue;
        if (applyAll && !forceAll) {
            NSString *curVer = installed[pid];
            if (curVer.length && compare_dot_versions(curVer, pver) >= 0) continue;
        }

        NSArray<NSDictionary *> *files = [p[@"files"] isKindOfClass:[NSArray class]] ? p[@"files"] : @[];
        NSMutableArray<NSDictionary *> *rollbackList = [NSMutableArray array];
        void (^rollbackStagedFiles)(void) = ^{
            for (NSDictionary *rb in [rollbackList reverseObjectEnumerator]) {
                NSString *rbDst = rb[@"dst"];
                NSString *rbBak = rb[@"bak"];
                if (rbBak.length > 0) {
                    if ([fm fileExistsAtPath:rbBak]) {
                        rename(rbBak.UTF8String, rbDst.UTF8String);
                    }
                } else {
                    unlink(rbDst.UTF8String);
                }
            }
            [rollbackList removeAllObjects];
        };
        void (^cleanupRollbackBackups)(void) = ^{
            for (NSDictionary *rb in rollbackList) {
                NSString *rbBak = rb[@"bak"];
                if (rbBak.length > 0) {
                    unlink(rbBak.UTF8String);
                }
            }
            [rollbackList removeAllObjects];
        };
        int (^failOta)(NSString *) = ^int(NSString *errMsg) {
            rollbackStagedFiles();
            if (manifestUpdates.count > 0) {
                (void)save_installed_patches_updates(manifestUpdates, manifestMeta, toolVer);
            }
            [fm removeItemAtPath:tmpDir error:nil];
            ensure_rootfs_ro();
            NSMutableDictionary *errResp = [@{
                @"ok": @NO,
                @"error": errMsg ?: @"OTA patch failed",
                @"applied": appliedIds,
                @"installed_patches": read_installed_patches()
            } mutableCopy];
            if (needsRespring) errResp[@"needs_respring"] = @YES;
            if (needsReboot) errResp[@"needs_reboot"] = @YES;
            print_json(errResp);
            return 1;
        };

        for (NSDictionary *f in files) {
            NSString *srcRel = [f[@"src"] isKindOfClass:[NSString class]] ? f[@"src"] : @"";
            NSString *dstPath = [f[@"dst"] isKindOfClass:[NSString class]] ? f[@"dst"] : @"";
            NSString *fsha = [f[@"sha256"] isKindOfClass:[NSString class]] ? f[@"sha256"] : @"";
            NSString *modeStr = [f[@"mode"] isKindOfClass:[NSString class]] ? f[@"mode"] : @"0755";
            if (!srcRel.length || [srcRel containsString:@".."] || !is_allowed_ota_dst(dstPath)) {
                return failOta([NSString stringWithFormat:@"Disallowed OTA file path in %@", pid]);
            }
            NSString *srcFull = [tmpDir stringByAppendingPathComponent:srcRel];
            if (![fm fileExistsAtPath:srcFull]) {
                return failOta([NSString stringWithFormat:@"Missing file %@ in OTA archive", srcRel]);
            }
            if (!is_valid_sha256_hex(fsha)) {
                return failOta([NSString stringWithFormat:@"Missing valid SHA-256 for %@", dstPath.lastPathComponent]);
            }
            NSString *gotSha = sha256_file_hex(srcFull);
            if (!gotSha || ![gotSha.lowercaseString isEqualToString:fsha.lowercaseString]) {
                return failOta([NSString stringWithFormat:@"SHA-256 mismatch for %@", dstPath.lastPathComponent]);
            }
            NSString *parentDir = [dstPath stringByDeletingLastPathComponent];
            [fm createDirectoryAtPath:parentDir withIntermediateDirectories:YES attributes:nil error:nil];
            NSString *tmpDst = [dstPath stringByAppendingString:@".ygnew"];
            [fm removeItemAtPath:tmpDst error:nil];
            if (![fm copyItemAtPath:srcFull toPath:tmpDst error:nil]) {
                return failOta([NSString stringWithFormat:@"Failed staging %@", dstPath]);
            }
            NSString *bakDst = @"";
            struct stat dstSt;
            if (lstat(dstPath.UTF8String, &dstSt) == 0 && S_ISREG(dstSt.st_mode)) {
                bakDst = [dstPath stringByAppendingString:@".ygbak"];
                [fm removeItemAtPath:bakDst error:nil];
                if (![fm copyItemAtPath:dstPath toPath:bakDst error:nil]) {
                    [fm removeItemAtPath:tmpDst error:nil];
                    return failOta([NSString stringWithFormat:@"Failed backing up %@", dstPath]);
                }
                chown(bakDst.UTF8String, dstSt.st_uid, dstSt.st_gid);
                chmod(bakDst.UTF8String, dstSt.st_mode & 07777);
            }
            mode_t mode = (mode_t)strtoul(modeStr.UTF8String, NULL, 8);
            if (mode == 0) mode = 0755;
            chown(tmpDst.UTF8String, 0, 0);
            chmod(tmpDst.UTF8String, mode);
            if (rename(tmpDst.UTF8String, dstPath.UTF8String) != 0) {
                if (bakDst.length) unlink(bakDst.UTF8String);
                [fm removeItemAtPath:tmpDst error:nil];
                return failOta([NSString stringWithFormat:@"Failed installing %@", dstPath]);
            }
            [rollbackList addObject:@{@"dst": dstPath, @"bak": bakDst}];
        }

        BOOL patchSkipped = NO;
        NSArray<NSString *> *actions = [p[@"actions"] isKindOfClass:[NSArray class]] ? p[@"actions"] : @[];
        for (NSString *act in actions) {
            if ([act isEqualToString:@"reload_sn2400"]) {
                run_tool(@"/var/jb/usr/bin/killall", @[@"-9", @"sn2400_charger_daemon"]);
                if ([fm fileExistsAtPath:@"/Library/LaunchDaemons/com.yigitzra1n.sn2400charger.plist"]) {
                    run_tool(@"/bin/launchctl", @[@"load", @"-w", @"/Library/LaunchDaemons/com.yigitzra1n.sn2400charger.plist"]);
                }
            } else if ([act isEqualToString:@"kill_photos_poster"]) {
                run_tool(@"/var/jb/usr/bin/killall", @[@"-9", @"PhotosPosterProvider", @"PosterBoard"]);
            } else if ([act isEqualToString:@"restart_camera"]) {
                run_killall_names(@[@"Camera"]);
            } else if ([act isEqualToString:@"restore_thermal_defaults"]) {
                apply_thermal_throttling(NO);
                NSDictionary *saved = load_stock_tweaks();
                if ([saved isKindOfClass:[NSDictionary class]] && [saved[@"disable_thermal_throttling"] boolValue]) {
                    NSMutableDictionary *mut = [saved mutableCopy];
                    mut[@"disable_thermal_throttling"] = @NO;
                    save_tweaks(mut);
                }
            } else if ([act isEqualToString:@"repair_dpkg"]) {
                for (NSString *sub in @[@"/var/jb/var/lib/dpkg/updates", @"/var/jb/var/lib/dpkg/triggers", @"/var/jb/var/lib/dpkg/info", @"/private/var/jb/var/lib/apt/sileolists/partial", @"/private/var/jb/var/cache/apt/archives/partial", @"/private/var/jb/var/tmp"]) {
                    [fm createDirectoryAtPath:sub withIntermediateDirectories:YES attributes:nil error:nil];
                }
                chown_recursive(@"/private/var/jb/var/lib/apt/sileolists", 501, 501);
                chmod("/private/var/jb/var/lib/apt/sileolists", 0775);
                chmod("/private/var/jb/var/lib/apt/sileolists/partial", 0775);
                chmod("/private/var/jb/var/cache/apt/archives", 01777);
                chmod("/private/var/jb/var/cache/apt/archives/partial", 01777);
                chmod("/private/var/jb/var/tmp", 01777);
                if (access("/var/jb/usr/bin/dpkg", X_OK) == 0) {
                    run_tool(@"/var/jb/usr/bin/dpkg", @[@"--configure", @"-a"]);
                }
            } else if ([act isEqualToString:@"patch_posterboard_alpha"]) {
                NSString *pbErr = nil;
                if (!patch_posterboard_alpha(&pbErr)) {
                    return failOta(pbErr ?: @"Failed patching PosterBoard");
                }
            } else if ([act isEqualToString:@"patch_mobile_notes"]) {
                NSString *notesErr = nil;
                if (!patch_all_mobile_notes_binaries(&notesErr)) {
                    return failOta(notesErr ?: @"Failed patching MobileNotes");
                }
            } else if ([act isEqualToString:@"patch_commcenter_bbvoice"]) {
                NSString *bbErr = nil;
                NSDictionary *bbMeta = nil;
                if (!patch_commcenter_bbvoice(&bbErr, &bbMeta)) {
                    return failOta(bbErr ?: @"Failed patching CommCenter");
                }
                if (bbMeta) {
                    manifestMeta[pid] = bbMeta;
                }
            } else if ([act isEqualToString:@"patch_mediaserverd_vpfix"]) {
                NSString *vpErr = nil;
                if (!patch_mediaserverd_vpfix(&vpErr)) {
                    return failOta(vpErr ?: @"Failed patching mediaserverd");
                }
            } else if ([act isEqualToString:@"patch_virtualaudio_vspd"]) {
                NSString *vaErr = nil;
                if (!patch_virtualaudio_vspd_binary(&vaErr)) {
                    return failOta(vaErr ?: @"Failed patching VirtualAudio");
                }
            } else if ([act isEqualToString:@"patch_jetsam_stability"]) {
                NSString *jetErr = nil;
                if (!patch_jetsam_stability_plists(&jetErr)) {
                    return failOta(jetErr ?: @"Failed patching Jetsam plists");
                }
            } else if ([act isEqualToString:@"disable_webinspectord"]) {
                NSString *wiErr = nil;
                if (!disable_a9_webinspectord(&wiErr)) {
                    return failOta(wiErr ?: @"Failed disabling webinspectord");
                }
            } else if ([act isEqualToString:@"activate_ellekit"]) {
                install_apt_post_invoke_hook();
                ensure_ellekit_installed_best_effort();
                fix_jb_apps_and_tweaks(NO);
                if (access("/private/var/jb/.yigitzra1n_safe_mode", F_OK) != 0 &&
                    access("/var/jb/usr/libexec/ellekit/loader", X_OK) == 0) {
                    if (run_tool(@"/var/jb/usr/libexec/ellekit/loader", @[]) == 0) {
                        int fd = open("/var/run/yigitzra1n_ellekit.loaded", O_CREAT | O_WRONLY | O_TRUNC, 0644);
                        if (fd >= 0) close(fd);
                        NSString *ldDir = @"/var/jb/Library/LaunchDaemons";
                        for (NSString *it in ([fm contentsOfDirectoryAtPath:ldDir error:nil] ?: @[])) {
                            if ([it hasPrefix:@"."] || ![it hasSuffix:@".plist"]) continue;
                            run_tool(@"/bin/launchctl", @[@"load", @"-w", [ldDir stringByAppendingPathComponent:it]]);
                        }
                        needsRespring = YES;
                    }
                }
            } else if ([act isEqualToString:@"fix_jb_apps"]) {
                fix_jb_apps_and_tweaks(NO);
                ensure_usr_bin_ldid_symlink();
            } else if ([act isEqualToString:@"fix_newterm_login"]) {
                NSString *ntErr = nil;
                if (!install_newterm_login_fix(&ntErr)) {
                    return failOta(ntErr ?: @"Failed installing NewTerm login fix");
                }
            } else if ([act isEqualToString:@"install_usb_charger_dt"]) {
                NSString *dtErr = nil;
                if (!install_usb_charger_dt(&dtErr)) {
                    return failOta(dtErr ?: @"Failed updating Preboot DeviceTree for USB/wall charging");
                }
                if (!check_sn2400_driver_loaded()) {
                    [otaWarnings addObject:@"AppleSN2400Charger is not currently active in IOKit (this can be normal before reboot; if charging stays slow after DFU Boot, run 'yigitzra1n patch' from your computer)."];
                }
            } else if ([act isEqualToString:@"install_sudo_bridge"]) {
                NSString *sbErr = nil;
                if (!install_sudo_bridge(&sbErr)) {
                    return failOta(sbErr ?: @"Failed installing sudo bridge");
                }
            } else if ([act isEqualToString:@"ensure_gmr_plist"]) {
                ensure_gmr_launchd_interactive_plist();
            } else if ([act isEqualToString:@"reload_healthd"]) {
                run_killall_names(@[@"Health", @"healthappd", @"healthd"]);
            } else if ([act isEqualToString:@"patch_a10_tipsd"]) {
                NSString *tErr = nil;
                if (!patch_a10_tipsd_binary(&tErr)) {
                    return failOta(tErr ?: @"Failed patching tipsd");
                }
            } else if ([act isEqualToString:@"patch_a10_audiomxd"]) {
                NSString *aErr = nil;
                if (!patch_a10_audiomxd_binary(&aErr)) {
                    return failOta(aErr ?: @"Failed patching audiomxd");
                }
            } else if ([act isEqualToString:@"patch_a10_virtualaudio_bt"]) {
                NSString *btErr = nil;
                if (!patch_a10_virtualaudio_bt_binary(&btErr)) {
                    return failOta(btErr ?: @"Failed patching VirtualAudio BT");
                }
            } else if ([act isEqualToString:@"generate_a10_d79_tunings"]) {
                NSString *tunErr = nil;
                if (!generate_a10_d79_tunings(&tunErr)) {
                    return failOta(tunErr ?: @"Failed generating D79 audio tunings");
                }
            } else if ([act isEqualToString:@"restart_commcenter"]) {
                run_killall_names(@[@"CommCenter"]);
            } else if ([act isEqualToString:@"restart_a10_audio_airplay"]) {
                run_killall_names(@[@"audiomxd", @"mediaserverd", @"airplayd"]);
            } else if ([act isEqualToString:@"patch_a10_thermalmonitord"]) {
                NSString *tmErr = nil;
                if (!patch_a10_thermalmonitord_binary(&tmErr)) {
                    return failOta(tmErr ?: @"Failed patching thermalmonitord");
                }
            } else if ([act isEqualToString:@"restart_thermalmonitord"]) {
                run_killall_names(@[@"thermalmonitord"]);
            } else if ([act isEqualToString:@"fix_a10_d101_camera"]) {
                NSString *camErr = nil;
                if (!patch_a10_d101_camera_plists(&camErr)) {
                    return failOta(camErr ?: @"Failed patching D101 camera plists");
                }
            } else if ([act isEqualToString:@"restart_locationd"]) {
                run_killall_names(@[@"locationd"]);
            } else if ([act isEqualToString:@"restart_compass_measure"]) {
                run_killall_names(@[@"Compass", @"Measure"]);
            } else if ([act isEqualToString:@"fix_sileo_perms"]) {
                NSString *sileoSkipReason = nil;
                NSString *pwdMkdbPath = nil;
                if (access(JB_REMOVED_MARKER, F_OK) == 0) {
                    sileoSkipReason = @"Jailbreak is currently hidden. Restore Jailbreak before applying the Sileo patch.";
                } else if (access("/var/jb", F_OK) != 0) {
                    sileoSkipReason = @"/var/jb bootstrap directory is missing; cannot apply Sileo patch.";
                } else {
                    if (access("/var/jb/usr/sbin/pwd_mkdb", F_OK) == 0) {
                        pwdMkdbPath = @"/var/jb/usr/sbin/pwd_mkdb";
                    } else if (access("/cores/binpack/usr/sbin/pwd_mkdb", F_OK) == 0) {
                        pwdMkdbPath = @"/cores/binpack/usr/sbin/pwd_mkdb";
                    }
                    if (!pwdMkdbPath) {
                        sileoSkipReason = @"Missing pwd_mkdb in /var/jb and /cores/binpack; reinstall Procursus bootstrap or restore Jailbreak.";
                    } else if (access("/var/jb/etc/master.passwd", R_OK) != 0) {
                        NSString *sysMp = [NSString stringWithContentsOfFile:@"/etc/master.passwd" encoding:NSUTF8StringEncoding error:nil];
                        if (sysMp.length > 0) {
                            [fm createDirectoryAtPath:@"/var/jb/etc" withIntermediateDirectories:YES attributes:nil error:nil];
                            chmod("/var/jb/etc", 0755);
                            chown("/var/jb/etc", 0, 0);
                            NSMutableString *seeded = [sysMp mutableCopy];
                            if (![seeded hasSuffix:@"\n"]) [seeded appendString:@"\n"];
                            if ([seeded rangeOfString:@"\n_apt:"].location == NSNotFound && ![seeded hasPrefix:@"_apt:"]) {
                                [seeded appendString:@"_apt:*:270:270::0:0:APT Sandbox:/var/jb/var/empty:/usr/bin/false\n"];
                            }
                            NSData *mpData = [seeded dataUsingEncoding:NSUTF8StringEncoding];
                            if (!mpData || !write_data_atomic_fsync(mpData, @"/var/jb/etc/master.passwd", 0, 0, 0600)) {
                                sileoSkipReason = @"Failed seeding /var/jb/etc/master.passwd from /etc/master.passwd.";
                            }
                        } else {
                            sileoSkipReason = @"Missing /var/jb/etc/master.passwd; cannot rebuild password database.";
                        }
                    }
                }
                if (sileoSkipReason) {
                    if (applyAll) {
                        [otaWarnings addObject:[NSString stringWithFormat:@"Skipped %@: %@", pid, sileoSkipReason]];
                        rollbackStagedFiles();
                        patchSkipped = YES;
                        break;
                    }
                    return failOta(sileoSkipReason);
                }
                ensure_usr_bin_ldid_symlink();
                for (NSString *sub in @[@"/private/var/jb/var/lib/apt/sileolists/partial", @"/private/var/jb/var/cache/apt/archives/partial", @"/private/var/jb/var/tmp", @"/private/var/jb/var/mobile/Library/Caches", @"/private/var/jb/var/mobile/Library/Preferences"]) {
                    [fm createDirectoryAtPath:sub withIntermediateDirectories:YES attributes:nil error:nil];
                }
                if ([pwdMkdbPath isEqualToString:@"/var/jb/usr/sbin/pwd_mkdb"]) {
                    // Re-sign pwd_mkdb and its libiosexec dependency so AMFI never SIGKILLs pwd_mkdb after apt upgrades.
                    chmod("/var/jb/usr/sbin/pwd_mkdb", 0755);
                    if (access("/var/jb/usr/lib/libiosexec.1.dylib", F_OK) == 0) {
                        BOOL libChanged = NO;
                        resign_jb_macho_file(@"/var/jb/usr/lib/libiosexec.1.dylib", NO, @"libiosexec.1.dylib", &libChanged);
                    }
                    BOOL mkdbChanged = NO;
                    resign_jb_macho_file(@"/var/jb/usr/sbin/pwd_mkdb", NO, @"pwd_mkdb", &mkdbChanged);
                }
                unlink("/var/jb/etc/pwd.db.tmp");
                unlink("/var/jb/etc/spwd.db.tmp");
                unlink("/var/jb/etc/pw.lock");
                chmod("/var/jb/etc/master.passwd", 0600);
                chown("/var/jb/etc/master.passwd", 0, 0);
                NSString *mkdbErr = nil;
                int mkdbRc = run_tool_capture(pwdMkdbPath, @[@"-p", @"-d", @"/var/jb/etc", @"/var/jb/etc/master.passwd"], &mkdbErr);
                struct stat pwdSt, spwdSt;
                BOOL pwdOk = (access("/var/jb/etc/pwd.db", R_OK) == 0 && stat("/var/jb/etc/pwd.db", &pwdSt) == 0 && pwdSt.st_size > 0);
                BOOL spwdOk = (access("/var/jb/etc/spwd.db", R_OK) == 0 && stat("/var/jb/etc/spwd.db", &spwdSt) == 0 && spwdSt.st_size > 0);
                if (mkdbRc != 0 || !pwdOk || !spwdOk) {
                    NSString *detail = mkdbErr.length
                        ? [NSString stringWithFormat:@"pwd_mkdb failed (rc=%d): %@", mkdbRc, mkdbErr]
                        : [NSString stringWithFormat:@"pwd_mkdb failed (rc=%d, pwd.db=%d, spwd.db=%d)", mkdbRc, pwdOk ? 1 : 0, spwdOk ? 1 : 0];
                    return failOta(detail);
                }
                chown("/var/jb/etc/pwd.db", 0, 0);
                chmod("/var/jb/etc/pwd.db", 0644);
                chown("/var/jb/etc/spwd.db", 0, 0);
                chmod("/var/jb/etc/spwd.db", 0600);
                chown_recursive(@"/private/var/jb/var/lib/apt/sileolists", 501, 501);
                chown_recursive(@"/private/var/jb/var/mobile", 501, 501);
                chmod("/private/var/jb/var/lib/apt/sileolists", 0775);
                chmod("/private/var/jb/var/lib/apt/sileolists/partial", 0775);
                chmod("/private/var/jb/var/cache/apt/archives", 01777);
                chmod("/private/var/jb/var/cache/apt/archives/partial", 01777);
                chmod("/private/var/jb/var/tmp", 01777);
                if ([fm fileExistsAtPath:@"/Applications/Sileo.app/giveMeRoot"]) {
                    chown("/Applications/Sileo.app/giveMeRoot", 0, 0);
                    chmod("/Applications/Sileo.app/giveMeRoot", 04755);
                }
                ensure_ellekit_apt_source();
                run_killall_names(@[@"Sileo"]);
            } else if ([act isEqualToString:@"patch_a10_jetsam"]) {
                NSString *srcJ = @"/System/Library/LaunchDaemons/com.apple.jetsamproperties.J171.plist";
                NSData *jData = [NSData dataWithContentsOfFile:srcJ];
                if (!jData || jData.length < 1024) {
                    return failOta(@"Missing source com.apple.jetsamproperties.J171.plist");
                }
                for (NSString *jtag in @[@"D111", @"D101", @"D11", @"D10"]) {
                    NSString *dstJ = [NSString stringWithFormat:@"/System/Library/LaunchDaemons/com.apple.jetsamproperties.%@.plist", jtag];
                    if (!write_data_atomic_fsync(jData, dstJ, 0, 0, 0644)) {
                        return failOta([NSString stringWithFormat:@"Failed writing %@", dstJ]);
                    }
                }
            } else if ([act isEqualToString:@"respring"]) {
                needsRespring = YES;
            } else {
                return failOta([NSString stringWithFormat:@"Unsupported OTA action '%@' — update & restart yigitzra1n.app first.", act]);
            }
        }
        if (patchSkipped) continue;
        if ([p[@"requires_respring"] boolValue]) needsRespring = YES;
        if ([p[@"requires_reboot"] boolValue]) needsReboot = YES;

        cleanupRollbackBackups();
        [appliedIds addObject:pid];
        manifestUpdates[pid] = pver;
    }

    if (manifestUpdates.count > 0) {
        if (!save_installed_patches_updates(manifestUpdates, manifestMeta, toolVer)) {
            [fm removeItemAtPath:tmpDir error:nil];
            ensure_rootfs_ro();
            print_json(@{
                @"ok": @NO,
                @"error": @"Applied patch files, but failed writing /usr/local/share/yigitzra1n/patches.json",
                @"applied": appliedIds,
                @"installed_patches": read_installed_patches()
            });
            return 1;
        }
    }
    [fm removeItemAtPath:tmpDir error:nil];
    ensure_rootfs_ro();

    NSMutableDictionary *resp = [@{
        @"ok": @YES,
        @"applied": appliedIds,
        @"needs_respring": @(needsRespring),
        @"needs_reboot": @(needsReboot),
        @"installed_patches": read_installed_patches()
    } mutableCopy];
    if (otaWarnings.count > 0) {
        resp[@"warnings"] = otaWarnings;
    }
    print_json(resp);
    return 0;
}

static void launch_app_once(void) {
    if (access("/var/jb/usr/bin/uiopen", X_OK) == 0) {
        run_tool(@"/var/jb/usr/bin/uiopen", @[@"--bundleid", @"com.yigitzra1n.app"]);
        return;
    }
    if (access("/usr/bin/uiopen", X_OK) == 0) {
        run_tool(@"/usr/bin/uiopen", @[@"--bundleid", @"com.yigitzra1n.app"]);
        return;
    }
    dlopen("/System/Library/Frameworks/MobileCoreServices.framework/MobileCoreServices", RTLD_LAZY);
    Class wsCls = objc_getClass("LSApplicationWorkspace");
    if (wsCls) {
        id ws = ((id (*)(id, SEL))objc_msgSend)(wsCls, sel_registerName("defaultWorkspace"));
        if (ws) {
            ((BOOL (*)(id, SEL, id))objc_msgSend)(ws, sel_registerName("openApplicationWithBundleID:"), @"com.yigitzra1n.app");
        }
    }
}

static BOOL is_yigitzra1n_running(void) {
    int mib[4] = { CTL_KERN, KERN_PROC, KERN_PROC_ALL, 0 };
    size_t sz = 0;
    if (sysctl(mib, 4, NULL, &sz, NULL, 0) != 0 || sz == 0) return NO;
    struct kinfo_proc *procs = (struct kinfo_proc *)malloc(sz);
    if (!procs) return NO;
    BOOL found = NO;
    if (sysctl(mib, 4, procs, &sz, NULL, 0) == 0) {
        size_t n = sz / sizeof(struct kinfo_proc);
        for (size_t i = 0; i < n; i++) {
            if (strcmp(procs[i].kp_proc.p_comm, "yigitzra1n") == 0) {
                found = YES;
                break;
            }
        }
    }
    free(procs);
    return found;
}

static void spawn_detached_relaunch_app(void) {
    pid_t p1 = fork();
    if (p1 < 0) return;
    if (p1 > 0) {
        int st = 0;
        while (waitpid(p1, &st, 0) < 0 && errno == EINTR) {}
        return;
    }
    setsid();
    pid_t p2 = fork();
    if (p2 != 0) _exit(0);
    int dn = open("/dev/null", O_RDWR);
    if (dn >= 0) {
        dup2(dn, STDIN_FILENO);
        dup2(dn, STDOUT_FILENO);
        dup2(dn, STDERR_FILENO);
    }
    for (int fd = 3; fd < 128; fd++) close(fd);
    usleep(450000);
    if (is_yigitzra1n_running()) {
        run_killall_names(@[@"yigitzra1n"]);
    }
    for (int i = 0; i < 15 && is_yigitzra1n_running(); i++) {
        usleep(100000);
    }
    usleep(650000);
    launch_app_once();
    usleep(1400000);
    if (!is_yigitzra1n_running()) {
        launch_app_once();
    }
    _exit(0);
}

static int cmd_relaunch(void) {
    print_json(@{@"ok": @YES});
    fflush(stdout);
    spawn_detached_relaunch_app();
    return 0;
}

static int restart_sshd_listener_only(void) {
    int mib[4] = { CTL_KERN, KERN_PROC, KERN_PROC_ALL, 0 };
    size_t sz = 0;
    if (sysctl(mib, 4, NULL, &sz, NULL, 0) != 0 || sz == 0) return 0;
    struct kinfo_proc *procs = (struct kinfo_proc *)malloc(sz);
    if (!procs) return 0;
    if (sysctl(mib, 4, procs, &sz, NULL, 0) != 0) {
        free(procs);
        return 0;
    }
    int count = (int)(sz / sizeof(struct kinfo_proc));
    int hit = 0;
    for (int i = 0; i < count; i++) {
        pid_t pid = procs[i].kp_proc.p_pid;
        pid_t ppid = procs[i].kp_eproc.e_ppid;
        if (pid <= 1 || ppid != 1) continue;
        char pathBuf[4096] = {0};
        const char *base = procs[i].kp_proc.p_comm;
        if (proc_pidpath(pid, pathBuf, sizeof(pathBuf)) > 0) {
            const char *slash = strrchr(pathBuf, '/');
            if (slash && slash[1]) base = slash + 1;
        }
        if (base && strcmp(base, "sshd") == 0) {
            if (kill(pid, SIGTERM) == 0) hit++;
        }
    }
    free(procs);
    return hit;
}

static int cmd_set_wifi_ssh(BOOL enable) {
    if (is_a10_host()) {
        print_json(@{@"ok": @NO, @"error": @"SSH on iPhone 7 / 7 Plus uses key-only authentication."});
        return 1;
    }
    NSString *cfgPath = @"/var/jb/etc/ssh/sshd_config_ios16";
    NSString *existing = [NSString stringWithContentsOfFile:cfgPath encoding:NSUTF8StringEncoding error:nil];
    NSMutableArray<NSString *> *lines = [NSMutableArray array];
    if (existing.length > 0) {
        for (NSString *raw in [existing componentsSeparatedByCharactersInSet:[NSCharacterSet newlineCharacterSet]]) {
            NSString *trim = [raw stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceCharacterSet]];
            if (trim.length == 0) continue;
            if (![trim hasPrefix:@"#"] &&
                [trim rangeOfString:@"ListenAddress" options:(NSCaseInsensitiveSearch | NSAnchoredSearch)].location != NSNotFound) {
                continue;
            }
            [lines addObject:raw];
        }
    } else {
        [lines addObjectsFromArray:@[
            @"Port 22",
            @"HostKey /var/jb/etc/ssh/ssh_host_rsa_key",
            @"HostKey /var/jb/etc/ssh/ssh_host_ecdsa_key",
            @"HostKey /var/jb/etc/ssh/ssh_host_ed25519_key",
            @"PermitRootLogin yes",
            @"PasswordAuthentication yes",
            @"UsePAM no",
            @"StrictModes no",
            @"Subsystem sftp /var/jb/usr/libexec/sftp-server"
        ]];
    }
    NSUInteger insertIdx = 0;
    for (NSUInteger i = 0; i < lines.count; i++) {
        NSString *t = [lines[i] stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceCharacterSet]];
        if (![t hasPrefix:@"#"] && [t rangeOfString:@"Port " options:(NSCaseInsensitiveSearch | NSAnchoredSearch)].location != NSNotFound) {
            insertIdx = i + 1;
            break;
        }
    }
    if (enable) {
        [lines insertObject:@"ListenAddress 0.0.0.0" atIndex:insertIdx];
    } else {
        [lines insertObject:@"ListenAddress ::1" atIndex:insertIdx];
        [lines insertObject:@"ListenAddress 127.0.0.1" atIndex:insertIdx];
    }
    NSString *finalCfg = [[lines componentsJoinedByString:@"\n"] stringByAppendingString:@"\n"];
    NSString *tmpPath = [NSString stringWithFormat:@"%@.tmp.%d", cfgPath, getpid()];
    NSError *werr = nil;
    if (![finalCfg writeToFile:tmpPath atomically:NO encoding:NSUTF8StringEncoding error:&werr]) {
        print_json(@{@"ok": @NO, @"error": werr.localizedDescription ?: @"Failed writing sshd config"});
        return 1;
    }
    chmod(tmpPath.UTF8String, 0644);
    chown(tmpPath.UTF8String, 0, 0);
    if (rename(tmpPath.UTF8String, cfgPath.UTF8String) != 0) {
        unlink(tmpPath.UTF8String);
        print_json(@{@"ok": @NO, @"error": @"Failed replacing sshd config"});
        return 1;
    }
    restart_sshd_listener_only();
    print_json(@{@"ok": @YES, @"wifi_enabled": @(enable)});
    return 0;
}

static BOOL update_master_passwd_root_hash(const char *path, const char *newHash) {
    struct stat st;
    if (lstat(path, &st) != 0 || !S_ISREG(st.st_mode)) return NO;
    FILE *in = fopen(path, "r");
    if (!in) return NO;
    char tmpPath[PATH_MAX];
    snprintf(tmpPath, sizeof(tmpPath), "%s.ygrtmp.%d", path, getpid());
    int outFd = open(tmpPath, O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (outFd < 0) {
        fclose(in);
        return NO;
    }
    FILE *out = fdopen(outFd, "w");
    if (!out) {
        close(outFd);
        unlink(tmpPath);
        fclose(in);
        return NO;
    }
    char line[2048];
    BOOL updated = NO;
    while (fgets(line, sizeof(line), in)) {
        if (strncmp(line, "root:", 5) == 0) {
            char *p2 = strchr(line + 5, ':');
            if (p2) {
                fprintf(out, "root:%s%s", newHash, p2);
                updated = YES;
                continue;
            }
        }
        fputs(line, out);
    }
    ygr_sudo_zero(line, sizeof(line));
    fclose(in);
    fflush(out);
    fsync(fileno(out));
    fclose(out);
    if (!updated) {
        unlink(tmpPath);
        return NO;
    }
    chmod(tmpPath, 0600);
    chown(tmpPath, 0, 0);
    if (rename(tmpPath, path) != 0) {
        unlink(tmpPath);
        return NO;
    }
    return YES;
}

static int cmd_set_root_password(NSString *pwFilePath) {
    if (!pwFilePath || pwFilePath.length == 0) {
        print_json(@{@"ok": @NO, @"error": @"Missing password input"});
        return 1;
    }
    BOOL allowedPath = [pwFilePath hasPrefix:@"/tmp/"] ||
                       [pwFilePath hasPrefix:@"/private/tmp/"] ||
                       [pwFilePath hasPrefix:@"/var/tmp/"] ||
                       [pwFilePath hasPrefix:@"/private/var/tmp/"] ||
                       [pwFilePath hasPrefix:@"/var/mobile/tmp/"] ||
                       [pwFilePath hasPrefix:@"/private/var/mobile/tmp/"] ||
                       [pwFilePath hasPrefix:@"/var/mobile/Containers/Data/Application/"] ||
                       [pwFilePath hasPrefix:@"/private/var/mobile/Containers/Data/Application/"];
    if (!allowedPath || [pwFilePath containsString:@".."]) {
        print_json(@{@"ok": @NO, @"error": @"Invalid password input path"});
        return 1;
    }
    int fd = open(pwFilePath.UTF8String, O_RDONLY | O_NOFOLLOW);
    unlink(pwFilePath.UTF8String);
    if (fd < 0) {
        print_json(@{@"ok": @NO, @"error": @"Could not read password input"});
        return 1;
    }
    char pw[256];
    memset(pw, 0, sizeof(pw));
    ssize_t n = read(fd, pw, sizeof(pw) - 1);
    close(fd);
    if (n <= 0) {
        ygr_sudo_zero(pw, sizeof(pw));
        print_json(@{@"ok": @NO, @"error": @"Password cannot be empty"});
        return 1;
    }
    while (n > 0 && (pw[n - 1] == '\n' || pw[n - 1] == '\r')) {
        pw[--n] = '\0';
    }
    if (n < 4 || n > 128) {
        ygr_sudo_zero(pw, sizeof(pw));
        print_json(@{@"ok": @NO, @"error": @"Password must be between 4 and 128 characters."});
        return 1;
    }
    for (ssize_t i = 0; i < n; i++) {
        unsigned char c = (unsigned char)pw[i];
        if (c < 0x20 || c == 0x7f) {
            ygr_sudo_zero(pw, sizeof(pw));
            print_json(@{@"ok": @NO, @"error": @"Password contains unsupported control characters."});
            return 1;
        }
    }

    static const char b64t[] = "./0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz";
    uint8_t rnd[16];
    arc4random_buf(rnd, sizeof(rnd));
    char setting[32];
    memcpy(setting, "$6$", 3);
    for (int i = 0; i < 16; i++) {
        setting[3 + i] = b64t[rnd[i] & 0x3f];
    }
    setting[19] = '$';
    setting[20] = '\0';
    ygr_sudo_zero(rnd, sizeof(rnd));

    char hashOut[256];
    memset(hashOut, 0, sizeof(hashOut));
    if (ygr_sha512_crypt(pw, setting, hashOut, sizeof(hashOut)) != 0) {
        ygr_sudo_zero(pw, sizeof(pw));
        ygr_sudo_zero(setting, sizeof(setting));
        ygr_sudo_zero(hashOut, sizeof(hashOut));
        print_json(@{@"ok": @NO, @"error": @"Failed generating password hash"});
        return 1;
    }
    ygr_sudo_zero(setting, sizeof(setting));

    int updatedCount = 0;
    if (update_master_passwd_root_hash("/private/var/jb/etc/master.passwd", hashOut)) updatedCount++;
    ensure_rootfs_rw();
    if (update_master_passwd_root_hash("/usr/local/procursus/etc/master.passwd", hashOut)) updatedCount++;
    if (update_master_passwd_root_hash("/etc/master.passwd", hashOut)) updatedCount++;
    ensure_rootfs_ro();

    if (access("/var/jb/usr/sbin/pwd_mkdb", F_OK) == 0 && access("/var/jb/etc/master.passwd", R_OK) == 0) {
        chmod("/var/jb/usr/sbin/pwd_mkdb", 0755);
        if (access("/var/jb/usr/lib/libiosexec.1.dylib", F_OK) == 0) {
            BOOL libChanged = NO;
            resign_jb_macho_file(@"/var/jb/usr/lib/libiosexec.1.dylib", NO, @"libiosexec.1.dylib", &libChanged);
        }
        BOOL mkdbChanged = NO;
        resign_jb_macho_file(@"/var/jb/usr/sbin/pwd_mkdb", NO, @"pwd_mkdb", &mkdbChanged);
        unlink("/var/jb/etc/pwd.db.tmp");
        unlink("/var/jb/etc/spwd.db.tmp");
        unlink("/var/jb/etc/pw.lock");
        chmod("/var/jb/etc/master.passwd", 0600);
        chown("/var/jb/etc/master.passwd", 0, 0);
        run_tool(@"/var/jb/usr/sbin/pwd_mkdb", @[@"-p", @"-d", @"/var/jb/etc", @"/var/jb/etc/master.passwd"]);
    }

    int verified = ygr_sudo_verify_root_password(pw);
    BOOL isDefault = (strcmp(pw, "alpine") == 0);
    ygr_sudo_zero(pw, sizeof(pw));
    ygr_sudo_zero(hashOut, sizeof(hashOut));

    if (updatedCount == 0 || verified != 1) {
        print_json(@{@"ok": @NO, @"error": @"Failed updating password database"});
        return 1;
    }
    print_json(@{@"ok": @YES, @"default_root_password": @(isDefault)});
    return 0;
}

int main(int argc, char **argv) {
    @autoreleasepool {
        ensure_interactive_priority();
        if (argc < 2) {
            fprintf(stderr, "Usage: yigitzra1n-helper <status|apply|performance|reset-all|install-tendies|delete-descriptor|reset-posterboard|respring|uicache|reboot|self-update|relaunch>\n");
            return 2;
        }
        if (geteuid() != 0) {
            return escalate_via_gmr(argc, argv);
        }

        NSString *cmd = [NSString stringWithUTF8String:argv[1]];
        if ([cmd isEqualToString:@"status"]) {
            return cmd_status();
        } else if ([cmd isEqualToString:@"performance"] && argc == 4) {
            NSString *error = yg_set_performance([NSString stringWithUTF8String:argv[2]], !strcmp(argv[3], "1"));
            if (error) {
                print_json(@{@"ok": @NO, @"error": error});
                return 1;
            }
            print_json(@{@"ok": @YES});
            return 0;
        } else if ([cmd isEqualToString:@"apply"] && argc >= 3) {
            return cmd_apply([NSString stringWithUTF8String:argv[2]]);
        } else if ([cmd isEqualToString:@"boot-reapply"]) {
            return cmd_boot_reapply();
        } else if ([cmd isEqualToString:@"reset-all"]) {
            return cmd_reset_all();
        } else if ([cmd isEqualToString:@"install-tendies"] && argc >= 3) {
            BOOL allowUnsafe = (argc >= 4 && strcmp(argv[3], "1") == 0);
            return cmd_install_tendies([NSString stringWithUTF8String:argv[2]], allowUnsafe);
        } else if ([cmd isEqualToString:@"delete-descriptor"] && argc >= 4) {
            return cmd_delete_descriptor([NSString stringWithUTF8String:argv[2]], [NSString stringWithUTF8String:argv[3]]);
        } else if ([cmd isEqualToString:@"reset-posterboard"] && argc >= 3) {
            return cmd_reset_posterboard([NSString stringWithUTF8String:argv[2]]);
        } else if ([cmd isEqualToString:@"respring"]) {
            BOOL withBB = (argc >= 3 && strcmp(argv[2], "backboard") == 0);
            return cmd_respring(withBB);
        } else if ([cmd isEqualToString:@"uicache"]) {
            return cmd_uicache();
        } else if ([cmd isEqualToString:@"reboot"]) {
            return cmd_reboot();
        } else if ([cmd isEqualToString:@"self-update"] && argc >= 3) {
            NSString *sha = @"";
            BOOL autoRelaunch = NO;
            if (argc >= 4) {
                if (strcmp(argv[3], "relaunch") == 0) {
                    autoRelaunch = YES;
                } else {
                    sha = [NSString stringWithUTF8String:argv[3]];
                }
            }
            if (argc >= 5 && strcmp(argv[4], "relaunch") == 0) {
                autoRelaunch = YES;
            }
            return cmd_self_update([NSString stringWithUTF8String:argv[2]], sha, autoRelaunch);
        } else if ([cmd isEqualToString:@"crash-logs"]) {
            return cmd_crash_logs();
        } else if ([cmd isEqualToString:@"read-crash-log"] && argc >= 3) {
            return cmd_read_crash_log([NSString stringWithUTF8String:argv[2]]);
        } else if ([cmd isEqualToString:@"apply-ota-patch"] && argc >= 3) {
            NSString *sha = (argc >= 4) ? [NSString stringWithUTF8String:argv[3]] : @"";
            NSString *fid = (argc >= 5) ? [NSString stringWithUTF8String:argv[4]] : @"all";
            return cmd_apply_ota_patch([NSString stringWithUTF8String:argv[2]], sha, fid);
        } else if ([cmd isEqualToString:@"relaunch"]) {
            return cmd_relaunch();
        } else if ([cmd isEqualToString:@"remove-jb"]) {
            return cmd_remove_jb();
        } else if ([cmd isEqualToString:@"restore-jb"]) {
            return cmd_restore_jb();
        } else if ([cmd isEqualToString:@"userspace-reboot"]) {
            return cmd_userspace_reboot();
        } else if ([cmd isEqualToString:@"fix-jb-apps"]) {
            return fix_jb_apps_and_tweaks(YES);
        } else if ([cmd isEqualToString:@"set-wifi-ssh"] && argc >= 3) {
            return cmd_set_wifi_ssh(strcmp(argv[2], "1") == 0);
        } else if ([cmd isEqualToString:@"set-root-password"] && argc >= 3) {
            return cmd_set_root_password([NSString stringWithUTF8String:argv[2]]);
        } else if ([cmd isEqualToString:@"get-forum-token"] && argc >= 3) {
            return cmd_get_forum_token([NSString stringWithUTF8String:argv[2]]);
        } else if ([cmd isEqualToString:@"save-forum-token"] && argc >= 4) {
            return cmd_save_forum_token([NSString stringWithUTF8String:argv[2]], [NSString stringWithUTF8String:argv[3]]);
        } else if ([cmd isEqualToString:@"delete-forum-token"] && argc >= 3) {
            return cmd_delete_forum_token([NSString stringWithUTF8String:argv[2]]);
        }
        print_json(@{@"ok": @NO, @"error": @"Unknown helper command"});
        return 2;
    }
}

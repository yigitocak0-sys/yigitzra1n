#include <arpa/inet.h>
#include <dirent.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <mach/mach.h>
#include <net/if.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <signal.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/time.h>
#include <sys/wait.h>
#include <unistd.h>

extern int reboot(int howto);

#define YGR_PORT  41818
#define YGR_LOCKDOWN_PORT 62078
#define YGR_MAGIC 0x31524759u
#ifndef SIOCLL_START
#define SIOCLL_START 0xc0806982UL
#endif

struct ygr_in6_addrlifetime {
    time_t ia6t_expire;
    time_t ia6t_preferred;
    uint32_t ia6t_vltime;
    uint32_t ia6t_pltime;
};

struct ygr_in6_aliasreq {
    char ifra_name[IFNAMSIZ];
    struct sockaddr_in6 ifra_addr;
    struct sockaddr_in6 ifra_dstaddr;
    struct sockaddr_in6 ifra_prefixmask;
    int ifra_flags;
    struct ygr_in6_addrlifetime ifra_lifetime;
};

_Static_assert(sizeof(struct ygr_in6_aliasreq) == 128, "in6_aliasreq size mismatch");

typedef const void *CFTypeRef;
typedef const void *CFStringRef;
typedef const void *CFNumberRef;
typedef const void *CFDataRef;
typedef const void *CFDictionaryRef;
typedef long CFIndex;
typedef uint32_t io_object_t;
typedef io_object_t io_service_t;
typedef io_object_t io_connect_t;
typedef io_object_t io_iterator_t;
typedef io_object_t io_registry_entry_t;
typedef void *IOUSBDeviceControllerRef;
typedef void *IOUSBDeviceDescriptionRef;

enum {
    OP_PING     = 1,
    OP_LISTDIR  = 2,
    OP_PUT      = 3,
    OP_EXEC     = 4,
    OP_UNTAR    = 5,
    OP_SPLIT    = 6,
    OP_RM       = 7,
    OP_SYMLINK  = 8,
    OP_RENAME   = 9,
    OP_READFILE = 10,
    OP_MKDIR    = 11,
    OP_REBOOT   = 12,
    OP_APFS_DELETE = 13
};

struct __attribute__((packed)) ygr_hdr {
    uint32_t magic;
    uint32_t op;
    uint64_t arg_len;
    uint64_t data_len;
};

static int read_all(int fd, void *buf, size_t n) {
    uint8_t *p = (uint8_t *)buf;
    while (n > 0) {
        ssize_t r = read(fd, p, n);
        if (r < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        if (r == 0) return -1;
        p += (size_t)r;
        n -= (size_t)r;
    }
    return 0;
}

static int write_all(int fd, const void *buf, size_t n) {
    const uint8_t *p = (const uint8_t *)buf;
    while (n > 0) {
        ssize_t w = write(fd, p, n);
        if (w < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        if (w == 0) return -1;
        p += (size_t)w;
        n -= (size_t)w;
    }
    return 0;
}

static void send_reply_raw(int fd, int32_t status, const void *data, size_t blen) {
    struct __attribute__((packed)) {
        uint32_t magic;
        int32_t status;
        uint64_t len;
    } rh = { YGR_MAGIC, status, (uint64_t)blen };
    (void)write_all(fd, &rh, sizeof(rh));
    if (blen > 0 && data) (void)write_all(fd, data, blen);
}

static void send_reply(int fd, int32_t status, const char *body) {
    send_reply_raw(fd, status, body, body ? strlen(body) : 0);
}

static int mkdir_p(const char *path, mode_t mode) {
    if (!path || !path[0]) return -EINVAL;
    char tmp[1024];
    int n = snprintf(tmp, sizeof(tmp), "%s", path);
    if (n <= 0 || (size_t)n >= sizeof(tmp)) return -ENAMETOOLONG;
    size_t len = strlen(tmp);
    while (len > 1 && tmp[len - 1] == '/') tmp[--len] = '\0';
    for (char *p = tmp + 1; *p; p++) {
        if (*p == '/') {
            *p = '\0';
            struct stat st;
            if (lstat(tmp, &st) != 0) {
                if (mkdir(tmp, 0755) != 0 && errno != EEXIST) return -errno;
            }
            *p = '/';
        }
    }
    struct stat st;
    if (lstat(tmp, &st) != 0) {
        if (mkdir(tmp, mode) != 0 && errno != EEXIST) return -errno;
    }
    return 0;
}

static int rm_rf(const char *path) {
    struct stat st;
    if (lstat(path, &st) != 0) return (errno == ENOENT) ? 0 : -errno;
    if (!S_ISDIR(st.st_mode)) {
        return (unlink(path) == 0) ? 0 : -errno;
    }
    DIR *d = opendir(path);
    if (!d) return -errno;
    struct dirent *de;
    char child[1024];
    while ((de = readdir(d)) != NULL) {
        if (!strcmp(de->d_name, ".") || !strcmp(de->d_name, "..")) continue;
        snprintf(child, sizeof(child), "%s/%s", path, de->d_name);
        (void)rm_rf(child);
    }
    closedir(d);
    return (rmdir(path) == 0) ? 0 : -errno;
}

static void log_diag(const char *fmt, ...) {
    char buf[512];
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    if (n <= 0) return;
    if ((size_t)n >= sizeof(buf)) n = (int)(sizeof(buf) - 1);
    (void)fwrite(buf, 1, (size_t)n, stderr);
    fflush(stderr);
    int cfd = open("/dev/console", O_WRONLY | O_NOCTTY);
    if (cfd >= 0) {
        (void)write(cfd, buf, (size_t)n);
        close(cfd);
    }
}

static void *dlopen_any(const char *const *paths) {
    for (size_t i = 0; paths[i]; i++) {
        void *h = dlopen(paths[i], RTLD_NOW);
        if (h) return h;
        log_diag("[ygr_a10_installer] dlopen(%s) failed: %s\n", paths[i], dlerror() ? dlerror() : "unknown");
    }
    return NULL;
}

static void *get_cf_handle(void) {
    static void *h = NULL;
    if (!h) {
        const char *cf_paths[] = {
            "/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation",
            "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation",
            NULL
        };
        h = dlopen_any(cf_paths);
    }
    return h;
}

static void *get_io_handle(void) {
    static void *h = NULL;
    if (!h) {
        const char *io_paths[] = {
            "/System/Library/Frameworks/IOKit.framework/Versions/A/IOKit",
            "/System/Library/Frameworks/IOKit.framework/IOKit",
            NULL
        };
        h = dlopen_any(io_paths);
    }
    return h;
}

static void disable_iowatchdog(void) {
    void *io = get_io_handle();
    if (!io) return;

    typedef CFDictionaryRef (*fn_Match)(const char *);
    typedef io_service_t (*fn_GetSvc)(mach_port_t, CFDictionaryRef);
    typedef kern_return_t (*fn_Open)(io_service_t, task_port_t, uint32_t, io_connect_t *);
    typedef kern_return_t (*fn_Rel)(io_object_t);
    typedef kern_return_t (*fn_Close)(io_connect_t);
    typedef kern_return_t (*fn_CallScalar)(io_connect_t, uint32_t, const uint64_t *, uint32_t, uint64_t *, uint32_t *);

    fn_Match pMatch = (fn_Match)dlsym(io, "IOServiceMatching");
    fn_GetSvc pGetSvc = (fn_GetSvc)dlsym(io, "IOServiceGetMatchingService");
    fn_Open pOpen = (fn_Open)dlsym(io, "IOServiceOpen");
    fn_Rel pRel = (fn_Rel)dlsym(io, "IOObjectRelease");
    fn_Close pClose = (fn_Close)dlsym(io, "IOServiceClose");
    fn_CallScalar pCall = (fn_CallScalar)dlsym(io, "IOConnectCallScalarMethod");
    if (!pMatch || !pGetSvc || !pOpen || !pRel || !pClose || !pCall) return;

    CFDictionaryRef m = pMatch("IOWatchdog");
    if (!m) return;
    io_service_t svc = pGetSvc(0, m);
    if (!svc) return;
    io_connect_t conn = 0;
    kern_return_t kr = pOpen(svc, mach_task_self(), 1, &conn);
    pRel(svc);
    if (kr == 0 && conn) {
        kern_return_t ckr = pCall(conn, 3, NULL, 0, NULL, NULL);
        pClose(conn);
        if (ckr == 0) {
            fprintf(stderr, "[ygr_a10_installer] IOWatchdog userspace monitoring disabled\n");
        } else {
            fprintf(stderr, "[ygr_a10_installer] IOWatchdog disable selector returned kr=0x%x\n", ckr);
        }
    } else {
        fprintf(stderr, "[ygr_a10_installer] IOWatchdog open returned kr=0x%x\n", kr);
    }
}

static int bring_up_ifname(const char *ifname, int is_loopback) {
    if (!ifname || !ifname[0]) return -1;
    static char configured_ifs[16][IFNAMSIZ];
    static int configured_cnt = 0;
    int already_logged = 0;
    for (int i = 0; i < configured_cnt; i++) {
        if (!strcmp(configured_ifs[i], ifname)) {
            already_logged = 1;
            break;
        }
    }

    int fd6 = socket(AF_INET6, SOCK_DGRAM, 0);
    int fd4 = socket(AF_INET, SOCK_DGRAM, 0);
    int ll_rc = -1;
    int up_rc = -1;

    if (!is_loopback && fd6 >= 0) {
        struct ygr_in6_aliasreq ifra6;
        memset(&ifra6, 0, sizeof(ifra6));
        snprintf(ifra6.ifra_name, sizeof(ifra6.ifra_name), "%s", ifname);
        ll_rc = ioctl(fd6, SIOCLL_START, &ifra6);
    }

    int ctl_fd = (fd6 >= 0) ? fd6 : fd4;
    if (ctl_fd >= 0) {
        struct ifreq ifr;
        memset(&ifr, 0, sizeof(ifr));
        snprintf(ifr.ifr_name, sizeof(ifr.ifr_name), "%s", ifname);
        if (ioctl(ctl_fd, SIOCGIFFLAGS, &ifr) == 0) {
            if (!(ifr.ifr_flags & IFF_UP)) {
                ifr.ifr_flags |= IFF_UP;
                up_rc = ioctl(ctl_fd, SIOCSIFFLAGS, &ifr);
            } else {
                up_rc = 0;
            }
        }
    }

    if (is_loopback && fd4 >= 0) {
        struct ifreq ifr4;
        memset(&ifr4, 0, sizeof(ifr4));
        snprintf(ifr4.ifr_name, sizeof(ifr4.ifr_name), "%s", ifname);
        if (ioctl(fd4, SIOCGIFADDR, &ifr4) != 0) {
            struct ifaliasreq ifra4;
            memset(&ifra4, 0, sizeof(ifra4));
            snprintf(ifra4.ifra_name, sizeof(ifra4.ifra_name), "%s", ifname);
            struct sockaddr_in *addr = (struct sockaddr_in *)&ifra4.ifra_addr;
            struct sockaddr_in *mask = (struct sockaddr_in *)&ifra4.ifra_mask;
            addr->sin_len = sizeof(*addr);
            addr->sin_family = AF_INET;
            addr->sin_addr.s_addr = htonl(INADDR_LOOPBACK);
            mask->sin_len = sizeof(*mask);
            mask->sin_family = AF_INET;
            mask->sin_addr.s_addr = htonl(0xff000000u);
            (void)ioctl(fd4, SIOCAIFADDR, &ifra4);
        }
    }

    if (fd6 >= 0) close(fd6);
    if (fd4 >= 0) close(fd4);

    if (up_rc == 0 && !already_logged) {
        if (configured_cnt < 16) {
            snprintf(configured_ifs[configured_cnt++], IFNAMSIZ, "%s", ifname);
        }
        fprintf(stderr, "[ygr_a10_installer] network interface %s ready (ll=%d)\n", ifname, ll_rc);
    }
    return up_rc;
}

static int config_usb_network_interfaces(void) {
    (void)bring_up_ifname("lo0", 1);

    void *cf = get_cf_handle();
    void *io = get_io_handle();
    int ext_ready = 0;

    if (cf && io) {
        typedef unsigned char CFBool;
        typedef CFStringRef (*fn_CFStr)(CFTypeRef, const char *, uint32_t);
        typedef CFBool (*fn_CFStrGet)(CFStringRef, char *, CFIndex, uint32_t);
        typedef CFNumberRef (*fn_CFNumCreate)(CFTypeRef, CFIndex, const void *);
        typedef CFBool (*fn_CFNumGet)(CFNumberRef, CFIndex, void *);
        typedef CFDataRef (*fn_CFDataCreate)(CFTypeRef, const uint8_t *, CFIndex);
        typedef CFDictionaryRef (*fn_CFDictCreate)(CFTypeRef, const void **, const void **, CFIndex, const void *, const void *);
        typedef void (*fn_CFRel)(CFTypeRef);
        typedef CFDictionaryRef (*fn_Match)(const char *);
        typedef io_service_t (*fn_GetSvc)(mach_port_t, CFDictionaryRef);
        typedef kern_return_t (*fn_GetSvcs)(mach_port_t, CFDictionaryRef, io_iterator_t *);
        typedef io_object_t (*fn_IterNext)(io_iterator_t);
        typedef kern_return_t (*fn_Open)(io_service_t, task_port_t, uint32_t, io_connect_t *);
        typedef kern_return_t (*fn_Close)(io_connect_t);
        typedef kern_return_t (*fn_Rel)(io_object_t);
        typedef kern_return_t (*fn_GetID)(io_registry_entry_t, uint64_t *);
        typedef CFTypeRef (*fn_GetProp)(io_registry_entry_t, CFStringRef, CFTypeRef, uint32_t);
        typedef kern_return_t (*fn_SetProps)(io_connect_t, CFTypeRef);

        fn_CFStr pCFStr = (fn_CFStr)dlsym(cf, "CFStringCreateWithCString");
        fn_CFStrGet pCFStrGet = (fn_CFStrGet)dlsym(cf, "CFStringGetCString");
        fn_CFNumCreate pCFNum = (fn_CFNumCreate)dlsym(cf, "CFNumberCreate");
        fn_CFNumGet pCFNumGet = (fn_CFNumGet)dlsym(cf, "CFNumberGetValue");
        fn_CFDataCreate pCFData = (fn_CFDataCreate)dlsym(cf, "CFDataCreate");
        fn_CFDictCreate pCFDict = (fn_CFDictCreate)dlsym(cf, "CFDictionaryCreate");
        fn_CFRel pCFRel = (fn_CFRel)dlsym(cf, "CFRelease");
        const void *pKeyCb = dlsym(cf, "kCFTypeDictionaryKeyCallBacks");
        const void *pValCb = dlsym(cf, "kCFTypeDictionaryValueCallBacks");

        fn_Match pMatch = (fn_Match)dlsym(io, "IOServiceMatching");
        fn_GetSvc pGetSvc = (fn_GetSvc)dlsym(io, "IOServiceGetMatchingService");
        fn_GetSvcs pGetSvcs = (fn_GetSvcs)dlsym(io, "IOServiceGetMatchingServices");
        fn_IterNext pNext = (fn_IterNext)dlsym(io, "IOIteratorNext");
        fn_Open pOpen = (fn_Open)dlsym(io, "IOServiceOpen");
        fn_Close pClose = (fn_Close)dlsym(io, "IOServiceClose");
        fn_Rel pRel = (fn_Rel)dlsym(io, "IOObjectRelease");
        fn_GetID pGetID = (fn_GetID)dlsym(io, "IORegistryEntryGetRegistryEntryID");
        fn_GetProp pGetProp = (fn_GetProp)dlsym(io, "IORegistryEntryCreateCFProperty");
        fn_SetProps pSetProps = (fn_SetProps)dlsym(io, "IOConnectSetCFProperties");

        if (pCFStr && pCFStrGet && pCFNum && pCFNumGet && pCFData && pCFDict && pCFRel && pKeyCb && pValCb &&
            pMatch && pGetSvc && pGetSvcs && pNext && pOpen && pClose && pRel && pGetID && pGetProp && pSetProps) {
            io_connect_t stack_conn = 0;
            CFDictionaryRef sm = pMatch("IONetworkStack");
            if (sm) {
                io_service_t stack_svc = pGetSvc(0, sm);
                if (stack_svc) {
                    (void)pOpen(stack_svc, mach_task_self(), 0, &stack_conn);
                    pRel(stack_svc);
                }
            }

            io_iterator_t iter = 0;
            CFDictionaryRef im = pMatch("IONetworkInterface");
            if (im && pGetSvcs(0, im, &iter) == 0 && iter) {
                CFStringRef kUnit = pCFStr(NULL, "IOInterfaceUnit", 0x08000100u);
                CFStringRef kPref = pCFStr(NULL, "IOInterfaceNamePrefix", 0x08000100u);
                CFStringRef kBsd = pCFStr(NULL, "BSD Name", 0x08000100u);
                CFStringRef kCmd = pCFStr(NULL, "IONetworkStackUserCommand", 0x08000100u);
                CFStringRef kEntry = pCFStr(NULL, "IORegistryEntryID", 0x08000100u);

                io_object_t iface;
                while (kUnit && kPref && kBsd && kCmd && kEntry && (iface = pNext(iter)) != 0) {
                    CFTypeRef unitProp = pGetProp(iface, kUnit, NULL, 0);
                    if (!unitProp && stack_conn) {
                        uint64_t entry_id = 0;
                        if (pGetID(iface, &entry_id) == 0 && entry_id != 0) {
                            int32_t cmd_val = 1;
                            int32_t unit_zero = 0;
                            CFNumberRef nCmd = pCFNum(NULL, 3, &cmd_val);
                            CFNumberRef nUnit = pCFNum(NULL, 3, &unit_zero);
                            CFDataRef dEntry = pCFData(NULL, (const uint8_t *)&entry_id, 8);
                            if (nCmd && nUnit && dEntry) {
                                const void *keys[3] = { kCmd, kEntry, kUnit };
                                const void *vals[3] = { nCmd, dEntry, nUnit };
                                CFDictionaryRef dict = pCFDict(NULL, keys, vals, 3, pKeyCb, pValCb);
                                if (dict) {
                                    (void)pSetProps(stack_conn, dict);
                                    pCFRel(dict);
                                }
                            }
                            if (nCmd) pCFRel(nCmd);
                            if (nUnit) pCFRel(nUnit);
                            if (dEntry) pCFRel(dEntry);
                        }
                        unitProp = pGetProp(iface, kUnit, NULL, 0);
                    }

                    char bsd_name[IFNAMSIZ] = {0};
                    CFTypeRef bsdProp = pGetProp(iface, kBsd, NULL, 0);
                    if (bsdProp) {
                        (void)pCFStrGet((CFStringRef)bsdProp, bsd_name, sizeof(bsd_name), 0x08000100u);
                        pCFRel(bsdProp);
                    }
                    if (!bsd_name[0] && unitProp) {
                        CFTypeRef prefProp = pGetProp(iface, kPref, NULL, 0);
                        char pref[12] = {0};
                        long unit_num = -1;
                        if (prefProp) {
                            (void)pCFStrGet((CFStringRef)prefProp, pref, sizeof(pref), 0x08000100u);
                            pCFRel(prefProp);
                        }
                        if (pref[0] && pCFNumGet((CFNumberRef)unitProp, 10, &unit_num) && unit_num >= 0) {
                            snprintf(bsd_name, sizeof(bsd_name), "%s%ld", pref, unit_num);
                        }
                    }
                    if (unitProp) pCFRel(unitProp);

                    if (bsd_name[0] && strcmp(bsd_name, "lo0") != 0) {
                        if (bring_up_ifname(bsd_name, 0) == 0) {
                            ext_ready++;
                        }
                    }
                    pRel(iface);
                }
                pRel(iter);
                if (kUnit) pCFRel(kUnit);
                if (kPref) pCFRel(kPref);
                if (kBsd) pCFRel(kBsd);
                if (kCmd) pCFRel(kCmd);
                if (kEntry) pCFRel(kEntry);
            }
            if (stack_conn) pClose(stack_conn);
        }
    }

    struct if_nameindex *ifni = if_nameindex();
    if (ifni) {
        for (size_t i = 0; ifni[i].if_index != 0 && ifni[i].if_name != NULL; i++) {
            const char *nm = ifni[i].if_name;
            if (!strcmp(nm, "lo0")) continue;
            if (!strncmp(nm, "en", 2) || !strncmp(nm, "usb", 3) || !strncmp(nm, "mux", 3)) {
                if (bring_up_ifname(nm, 0) == 0) {
                    ext_ready++;
                }
            }
        }
        if_freenameindex(ifni);
    }

    return ext_ready;
}

static int init_usb_mux(int quiet_retries) {
    void *cf = get_cf_handle();
    void *io = get_io_handle();
    if (!cf || !io) {
        log_diag("[ygr_a10_installer] ERROR: dlopen CF/IOKit failed (cf=%p io=%p)\n", cf, io);
        return -2;
    }

    typedef CFStringRef (*fn_CFStr)(CFTypeRef, const char *, uint32_t);
    typedef void (*fn_CFRel)(CFTypeRef);
    typedef kern_return_t (*fn_CtrlCreate)(CFTypeRef, IOUSBDeviceControllerRef *);
    typedef IOUSBDeviceDescriptionRef (*fn_DescType)(CFTypeRef, CFStringRef);
    typedef void (*fn_DescSer)(IOUSBDeviceDescriptionRef, CFStringRef);
    typedef kern_return_t (*fn_CtrlSet)(IOUSBDeviceControllerRef, IOUSBDeviceDescriptionRef);

    fn_CFStr pCFStr = (fn_CFStr)dlsym(cf, "CFStringCreateWithCString");
    fn_CFRel pCFRel = (fn_CFRel)dlsym(cf, "CFRelease");
    fn_CtrlCreate pCreate = (fn_CtrlCreate)dlsym(io, "IOUSBDeviceControllerCreate");
    fn_DescType pDesc = (fn_DescType)dlsym(io, "IOUSBDeviceDescriptionCreateWithType");
    fn_DescSer pSer = (fn_DescSer)dlsym(io, "IOUSBDeviceDescriptionSetSerialString");
    fn_CtrlSet pSet = (fn_CtrlSet)dlsym(io, "IOUSBDeviceControllerSetDescription");
    if (!pCFStr || !pCreate || !pDesc || !pSet) {
        log_diag("[ygr_a10_installer] ERROR: missing IOUSBDeviceController symbols (cfStr=%p create=%p desc=%p set=%p)\n",
                 (void *)pCFStr, (void *)pCreate, (void *)pDesc, (void *)pSet);
        return -2;
    }

    IOUSBDeviceControllerRef ctrl = NULL;
    kern_return_t last_create_kr = -1;
    int max_wait = quiet_retries ? 8 : 40;
    for (int i = 0; i < max_wait && !ctrl; i++) {
        last_create_kr = pCreate(NULL, &ctrl);
        if (last_create_kr == 0 && ctrl) break;
        ctrl = NULL;
        if (!quiet_retries && (i == 0 || i == 10 || i == 25)) {
            log_diag("[ygr_a10_installer] waiting for IOUSBDeviceControllerCreate (try %d/%d kr=0x%x)\n",
                     i + 1, max_wait, last_create_kr);
        }
        usleep(250000);
    }
    if (!ctrl) {
        log_diag("[ygr_a10_installer] ERROR: IOUSBDeviceControllerCreate failed after %d tries (last kr=0x%x)\n",
                 max_wait, last_create_kr);
        return -1;
    }

    const char *modes[2] = { "standardMuxOnly", "standardRestore" };
    kern_return_t last_set_kr = -1;
    for (int m = 0; m < 2; m++) {
        const char *chosen_mode = modes[m];
        CFStringRef mode_cf = pCFStr(NULL, chosen_mode, 0x08000100u);
        IOUSBDeviceDescriptionRef d = mode_cf ? pDesc(NULL, mode_cf) : NULL;
        if (pCFRel && mode_cf) pCFRel(mode_cf);
        if (!d) {
            log_diag("[ygr_a10_installer] USB description %s returned NULL\n", chosen_mode);
            continue;
        }
        if (pSer) {
            CFStringRef s = pCFStr(NULL, "yigitzra1n_A10_INSTALLER", 0x08000100u);
            if (s) { pSer(d, s); if (pCFRel) pCFRel(s); }
        }
        last_set_kr = pSet(ctrl, d);
        if (pCFRel) pCFRel(d);
        if (last_set_kr == 0) {
            log_diag("[ygr_a10_installer] USB %s initialized cleanly\n", chosen_mode);
            return 0;
        }
        log_diag("[ygr_a10_installer] IOUSBDeviceControllerSetDescription(%s) failed kr=0x%x\n",
                 chosen_mode, last_set_kr);
    }
    if (pCFRel) pCFRel(ctrl);
    log_diag("[ygr_a10_installer] ERROR: all USB mux modes failed (last kr=0x%x)\n", last_set_kr);
    return -1;
}

static int run_execv_capture(char *const argv[], char *out, size_t out_cap) {
    if (out && out_cap > 0) out[0] = '\0';
    int pfd[2];
    if (pipe(pfd) != 0) return -errno;
    pid_t pid = fork();
    if (pid < 0) {
        close(pfd[0]);
        close(pfd[1]);
        return -errno;
    }
    if (pid == 0) {
        close(pfd[0]);
        dup2(pfd[1], STDOUT_FILENO);
        dup2(pfd[1], STDERR_FILENO);
        close(pfd[1]);
        execv(argv[0], argv);
        _exit(127);
    }
    close(pfd[1]);
    size_t used = 0;
    while (used + 1 < out_cap) {
        ssize_t r = read(pfd[0], out + used, out_cap - 1 - used);
        if (r <= 0) break;
        used += (size_t)r;
    }

    char drain[1024];
    while (read(pfd[0], drain, sizeof(drain)) > 0) {}
    out[used] = '\0';
    close(pfd[0]);
    int st = 0;
    pid_t wr;
    do {
        wr = waitpid(pid, &st, 0);
    } while (wr < 0 && errno == EINTR);
    if (wr < 0) return -1;
    return WIFEXITED(st) ? WEXITSTATUS(st) : -1;
}

static int handle_put(int cfd, const char *dst_path, uint64_t total) {
    char parent[1024];
    snprintf(parent, sizeof(parent), "%s", dst_path);
    char *slash = strrchr(parent, '/');
    if (slash && slash != parent) {
        *slash = '\0';
        mkdir_p(parent, 0755);
    }
    char tmp_path[1088];
    int use_tmp = 0;
    int tn = snprintf(tmp_path, sizeof(tmp_path), "%s.ygrtmp", dst_path);
    if (tn > 0 && (size_t)tn < sizeof(tmp_path)) use_tmp = 1;
    const char *open_path = use_tmp ? tmp_path : dst_path;
    int fd = open(open_path, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (fd < 0) return -errno;

    static uint8_t chunk[262144];
    uint64_t rem = total;
    while (rem > 0) {
        size_t want = rem > sizeof(chunk) ? sizeof(chunk) : (size_t)rem;
        if (read_all(cfd, chunk, want) != 0) {
            close(fd);
            if (use_tmp) unlink(tmp_path);
            return -EIO;
        }
        if (write_all(fd, chunk, want) != 0) {
            int e = errno;
            close(fd);
            if (use_tmp) unlink(tmp_path);
            return -e;
        }
        rem -= want;
    }
    if (fsync(fd) != 0) {
        int e = errno;
        close(fd);
        if (use_tmp) unlink(tmp_path);
        return -e;
    }
    if (close(fd) != 0) {
        int e = errno;
        if (use_tmp) unlink(tmp_path);
        return -e;
    }
    if (use_tmp && rename(tmp_path, dst_path) != 0) {
        int e = errno;
        unlink(tmp_path);
        return -e;
    }
    return 0;
}

static uint64_t parse_tar_num(const char *p, size_t n) {
    if (n > 0 && ((unsigned char)p[0] & 0x80)) {

        uint64_t v = (unsigned char)p[0] & 0x7f;
        for (size_t i = 1; i < n; i++) v = (v << 8) | (unsigned char)p[i];
        return v;
    }
    uint64_t v = 0;
    size_t i = 0;
    while (i < n && (p[i] == ' ' || p[i] == '\0')) i++;
    while (i < n && p[i] >= '0' && p[i] <= '7') {
        v = (v << 3) | (uint64_t)(p[i] - '0');
        i++;
    }
    return v;
}

static int skip_fd(int fd, uint64_t n) {
    if (n == 0) return 0;
    if (lseek(fd, (off_t)n, SEEK_CUR) >= 0) return 0;
    static uint8_t trash[4096];
    while (n > 0) {
        size_t want = n > sizeof(trash) ? sizeof(trash) : (size_t)n;
        if (read_all(fd, trash, want) != 0) return -1;
        n -= want;
    }
    return 0;
}

static void parse_pax_records(const char *buf, size_t len,
                              char *pax_path, size_t path_cap,
                              char *pax_link, size_t link_cap,
                              int64_t *pax_size) {
    size_t pos = 0;
    while (pos < len) {
        size_t rec_len = 0;
        size_t start = pos;
        while (pos < len && buf[pos] >= '0' && buf[pos] <= '9') {
            rec_len = rec_len * 10 + (size_t)(buf[pos] - '0');
            pos++;
        }
        if (rec_len == 0 || start + rec_len > len || pos >= len || buf[pos] != ' ') break;
        pos++;
        const char *kv = buf + pos;
        size_t kv_len = (start + rec_len) - pos;
        if (kv_len > 0 && kv[kv_len - 1] == '\n') kv_len--;
        const char *eq = memchr(kv, '=', kv_len);
        if (eq) {
            size_t klen = (size_t)(eq - kv);
            const char *val = eq + 1;
            size_t vlen = kv_len - klen - 1;
            if (klen == 4 && !memcmp(kv, "path", 4)) {
                size_t c = vlen < path_cap - 1 ? vlen : path_cap - 1;
                memcpy(pax_path, val, c);
                pax_path[c] = '\0';
            } else if (klen == 8 && !memcmp(kv, "linkpath", 8)) {
                size_t c = vlen < link_cap - 1 ? vlen : link_cap - 1;
                memcpy(pax_link, val, c);
                pax_link[c] = '\0';
            } else if (klen == 4 && !memcmp(kv, "size", 4)) {
                char num[32];
                size_t c = vlen < sizeof(num) - 1 ? vlen : sizeof(num) - 1;
                memcpy(num, val, c);
                num[c] = '\0';
                *pax_size = strtoll(num, NULL, 10);
            }
        }
        pos = start + rec_len;
    }
}

static int extract_tar_native(const char *tar_path, const char *dest_dir, char *msg, size_t msg_cap) {
    int tfd = open(tar_path, O_RDONLY);
    if (tfd < 0) {
        snprintf(msg, msg_cap, "open(%s): %s", tar_path, strerror(errno));
        return -errno;
    }
    mkdir_p(dest_dir, 0755);

    uint8_t hdr[512];
    static uint8_t io_buf[65536];
    char pax_path[1024] = {0};
    char pax_link[1024] = {0};
    int64_t pax_size = -1;
    char gnu_longname[1024] = {0};
    char gnu_longlink[1024] = {0};
    uint64_t count = 0;

    for (;;) {
        ssize_t got = 0;
        while (got < 512) {
            ssize_t r = read(tfd, hdr + got, (size_t)(512 - got));
            if (r < 0) { if (errno == EINTR) continue; close(tfd); return -errno; }
            if (r == 0) break;
            got += r;
        }
        if (got == 0) {
            close(tfd);
            snprintf(msg, msg_cap, "premature EOF before tar end-of-archive marker");
            return -EIO;
        }
        if (got < 512) {
            close(tfd);
            snprintf(msg, msg_cap, "truncated tar header (%zd bytes)", got);
            return -EIO;
        }

        int all_zero = 1;
        for (int i = 0; i < 512; i++) {
            if (hdr[i] != 0) { all_zero = 0; break; }
        }
        if (all_zero) break;

        uint64_t want_ck = parse_tar_num((const char *)hdr + 148, 8);
        uint64_t usum = 0;
        int64_t ssum = 0;
        for (int i = 0; i < 512; i++) {
            uint8_t b = (i >= 148 && i < 156) ? (uint8_t)' ' : hdr[i];
            usum += b;
            ssum += (int8_t)b;
        }
        if (want_ck != usum && (int64_t)want_ck != ssum) {
            close(tfd);
            snprintf(msg, msg_cap, "tar checksum mismatch (want=%llu got=%llu)",
                     (unsigned long long)want_ck, (unsigned long long)usum);
            return -EINVAL;
        }

        char typeflag = (char)hdr[156];
        uint64_t fsize = parse_tar_num((const char *)hdr + 124, 12);
        if (pax_size >= 0 && typeflag != 'x' && typeflag != 'g') fsize = (uint64_t)pax_size;
        mode_t fmode = (mode_t)parse_tar_num((const char *)hdr + 100, 8);
        uid_t fuid = (uid_t)parse_tar_num((const char *)hdr + 108, 8);
        gid_t fgid = (gid_t)parse_tar_num((const char *)hdr + 116, 8);
        uint64_t pad = (512 - (fsize & 511)) & 511;

        if (typeflag == 'x' || typeflag == 'g') {
            size_t cap = (fsize < 65535) ? (size_t)fsize : 65535;
            char *pbuf = (char *)malloc(cap + 1);
            if (!pbuf) { close(tfd); return -ENOMEM; }
            if (read_all(tfd, pbuf, cap) != 0) { free(pbuf); close(tfd); return -EIO; }
            pbuf[cap] = '\0';
            if (fsize > cap) (void)skip_fd(tfd, fsize - cap);
            (void)skip_fd(tfd, pad);
            if (typeflag == 'x') {
                parse_pax_records(pbuf, cap, pax_path, sizeof(pax_path), pax_link, sizeof(pax_link), &pax_size);
            }
            free(pbuf);
            continue;
        }
        if (typeflag == 'L' || typeflag == 'K') {
            char *dst = (typeflag == 'L') ? gnu_longname : gnu_longlink;
            size_t cap = (fsize < 1023) ? (size_t)fsize : 1023;
            if (read_all(tfd, dst, cap) != 0) { close(tfd); return -EIO; }
            dst[cap] = '\0';
            if (fsize > cap) (void)skip_fd(tfd, fsize - cap);
            (void)skip_fd(tfd, pad);
            continue;
        }

        char rel[1024];
        if (pax_path[0]) {
            snprintf(rel, sizeof(rel), "%s", pax_path);
        } else if (gnu_longname[0]) {
            snprintf(rel, sizeof(rel), "%s", gnu_longname);
        } else {
            char name[101], prefix[156];
            memcpy(name, hdr, 100); name[100] = '\0';
            memcpy(prefix, hdr + 345, 155); prefix[155] = '\0';
            if (prefix[0]) snprintf(rel, sizeof(rel), "%s/%s", prefix, name);
            else snprintf(rel, sizeof(rel), "%s", name);
        }

        char linkname[1024];
        if (pax_link[0]) {
            snprintf(linkname, sizeof(linkname), "%s", pax_link);
        } else if (gnu_longlink[0]) {
            snprintf(linkname, sizeof(linkname), "%s", gnu_longlink);
        } else {
            memcpy(linkname, hdr + 157, 100); linkname[100] = '\0';
        }

        pax_path[0] = '\0'; pax_link[0] = '\0'; pax_size = -1;
        gnu_longname[0] = '\0'; gnu_longlink[0] = '\0';

        const char *rp = rel;
        while (*rp == '.' && rp[1] == '/') rp += 2;
        while (*rp == '/') rp++;

        if (!rp[0] || !strcmp(rp, ".")) {
            (void)skip_fd(tfd, fsize + pad);
            continue;
        }

        char clean_rel[1024];
        snprintf(clean_rel, sizeof(clean_rel), "%s", rp);
        size_t clen = strlen(clean_rel);
        while (clen > 0 && clean_rel[clen - 1] == '/') clean_rel[--clen] = '\0';

        if (!strcmp(clean_rel, "..") || !strncmp(clean_rel, "../", 3) ||
            strstr(clean_rel, "/../") != NULL ||
            (clen >= 3 && !strcmp(clean_rel + clen - 3, "/.."))) {
            close(tfd);
            snprintf(msg, msg_cap, "unsafe tar path traversal: %s", clean_rel);
            return -EINVAL;
        }

        char full[1400];
        snprintf(full, sizeof(full), "%s/%s", dest_dir, clean_rel);

        char parent[1400];
        snprintf(parent, sizeof(parent), "%s", full);
        char *sl = strrchr(parent, '/');
        if (sl && sl != parent) {
            *sl = '\0';
            int pmrc = mkdir_p(parent, 0755);
            if (pmrc != 0 && pmrc != -EEXIST) {
                close(tfd);
                snprintf(msg, msg_cap, "mkdir_p(%s): %s", parent, strerror(-pmrc));
                return pmrc;
            }
        }

        if (typeflag == '5') {

            struct stat st;
            if (lstat(full, &st) != 0) {
                if (mkdir(full, fmode ? (fmode & 07777) : 0755) != 0 && errno != EEXIST) {
                    int e = errno;
                    close(tfd);
                    snprintf(msg, msg_cap, "mkdir(%s): %s", full, strerror(e));
                    return -e;
                }
                if (lchown(full, fuid, fgid) != 0) {
                    int e = errno;
                    close(tfd);
                    snprintf(msg, msg_cap, "lchown(%s): %s", full, strerror(e));
                    return -e;
                }
            } else if (!S_ISDIR(st.st_mode) && !S_ISLNK(st.st_mode)) {
                if (unlink(full) != 0 || mkdir(full, fmode ? (fmode & 07777) : 0755) != 0) {
                    int e = errno;
                    close(tfd);
                    snprintf(msg, msg_cap, "replace-dir(%s): %s", full, strerror(e));
                    return -e;
                }
                if (lchown(full, fuid, fgid) != 0) {
                    int e = errno;
                    close(tfd);
                    snprintf(msg, msg_cap, "lchown(%s): %s", full, strerror(e));
                    return -e;
                }
            }
            if (skip_fd(tfd, fsize + pad) != 0) { close(tfd); snprintf(msg, msg_cap, "truncated dir payload"); return -EIO; }
            count++;
        } else if (typeflag == '2') {
            struct stat st;
            if (lstat(full, &st) == 0) {
                if (S_ISDIR(st.st_mode)) rm_rf(full);
                else unlink(full);
            }
            if (symlink(linkname, full) != 0) {
                int e = errno;
                close(tfd);
                snprintf(msg, msg_cap, "symlink(%s -> %s): %s", full, linkname, strerror(e));
                return -e;
            }
            if (lchown(full, fuid, fgid) != 0) {
                int e = errno;
                close(tfd);
                snprintf(msg, msg_cap, "lchown(%s): %s", full, strerror(e));
                return -e;
            }
            if (skip_fd(tfd, fsize + pad) != 0) { close(tfd); snprintf(msg, msg_cap, "truncated symlink payload"); return -EIO; }
            count++;
        } else if (typeflag == '1') {
            const char *lp = linkname;
            while (*lp == '.' && lp[1] == '/') lp += 2;
            while (*lp == '/') lp++;
            if (!*lp || strcmp(lp, "..") == 0 || strncmp(lp, "../", 3) == 0 || strstr(lp, "/../") != NULL ||
                (strlen(lp) >= 3 && strcmp(lp + strlen(lp) - 3, "/..") == 0)) {
                close(tfd);
                snprintf(msg, msg_cap, "unsafe hardlink path: %s", linkname);
                return -EPERM;
            }
            char lfull[1400];
            int ln = snprintf(lfull, sizeof(lfull), "%s/%s", dest_dir, lp);
            if (ln < 0 || (size_t)ln >= sizeof(lfull)) {
                close(tfd);
                snprintf(msg, msg_cap, "hardlink path too long");
                return -ENAMETOOLONG;
            }
            struct stat st;
            if (lstat(full, &st) == 0) {
                if (S_ISDIR(st.st_mode)) rm_rf(full);
                else unlink(full);
            }
            if (link(lfull, full) != 0) {
                int e = errno;
                close(tfd);
                snprintf(msg, msg_cap, "hardlink(%s -> %s): %s", full, lfull, strerror(e));
                return -e;
            }
            if (skip_fd(tfd, fsize + pad) != 0) { close(tfd); snprintf(msg, msg_cap, "truncated hardlink payload"); return -EIO; }
            count++;
        } else if (typeflag == '0' || typeflag == '\0') {
            struct stat st;
            if (lstat(full, &st) == 0) {
                if (S_ISDIR(st.st_mode)) rm_rf(full);
                else unlink(full);
            }
            int ofd = open(full, O_WRONLY | O_CREAT | O_TRUNC, fmode ? (fmode & 0777) : 0644);
            if (ofd < 0) {
                snprintf(msg, msg_cap, "create(%s): %s", full, strerror(errno));
                close(tfd);
                return -errno;
            }
            uint64_t rem = fsize;
            while (rem > 0) {
                size_t want = rem > sizeof(io_buf) ? sizeof(io_buf) : (size_t)rem;
                if (read_all(tfd, io_buf, want) != 0) {
                    close(ofd);
                    close(tfd);
                    snprintf(msg, msg_cap, "read tar payload failed at %s", full);
                    return -EIO;
                }
                if (write_all(ofd, io_buf, want) != 0) {
                    int e = errno;
                    close(ofd);
                    close(tfd);
                    snprintf(msg, msg_cap, "write(%s): %s", full, strerror(e));
                    return -e;
                }
                rem -= want;
            }
            if (fmode && fchmod(ofd, fmode & 07777) != 0) {
                int e = errno;
                close(ofd);
                close(tfd);
                snprintf(msg, msg_cap, "fchmod(%s): %s", full, strerror(e));
                return -e;
            }
            if (fchown(ofd, fuid, fgid) != 0) {
                int e = errno;
                close(ofd);
                close(tfd);
                snprintf(msg, msg_cap, "fchown(%s): %s", full, strerror(e));
                return -e;
            }
            close(ofd);
            if (skip_fd(tfd, pad) != 0) { close(tfd); snprintf(msg, msg_cap, "truncated file pad at %s", full); return -EIO; }
            count++;
        } else {
            if (skip_fd(tfd, fsize + pad) != 0) { close(tfd); snprintf(msg, msg_cap, "truncated skip"); return -EIO; }
        }
    }
    close(tfd);
    snprintf(msg, msg_cap, "extracted %llu entries", (unsigned long long)count);
    return 0;
}

static int is_valid_apfs_slice_name(const char *slice) {
    if (!slice || strncmp(slice, "disk", 4) != 0) return 0;
    const char *p = slice + 4;
    if (strncmp(slice, "disk0s1s", 8) == 0) {
        p = slice + 8;
        if (*p < '0' || *p > '9') return 0;
        while (*p >= '0' && *p <= '9') p++;
        return *p == '\0';
    }
    if (strncmp(slice, "disk0", 5) == 0) return 0;
    if (*p < '0' || *p > '9') return 0;
    while (*p >= '0' && *p <= '9') p++;
    if (*p++ != 's') return 0;
    if (*p < '0' || *p > '9') return 0;
    while (*p >= '0' && *p <= '9') p++;
    return *p == '\0';
}

static int delete_ygr_apfs_volume(const char *arg, char *out, size_t out_cap) {
    if (!arg || !arg[0]) {
        snprintf(out, out_cap, "missing device path");
        return -EINVAL;
    }
    const char *slice = arg;
    if (strncmp(slice, "/dev/", 5) == 0) slice += 5;
    if (!is_valid_apfs_slice_name(slice)) {
        snprintf(out, out_cap, "invalid APFS slice path: %s", arg);
        return -EINVAL;
    }
    char full_dev[64];
    snprintf(full_dev, sizeof(full_dev), "/dev/%s", slice);

    char probe_out[512];
    probe_out[0] = '\0';
    char *probe_av[] = { "/System/Library/Filesystems/apfs.fs/apfs.util", "-p", full_dev, NULL };
    int prc = run_execv_capture(probe_av, probe_out, sizeof(probe_out));
    char *nl = strpbrk(probe_out, "\r\n");
    if (nl) *nl = '\0';
    if ((prc != 0 && prc != 255) || !probe_out[0]) {
        snprintf(out, out_cap, "apfs.util -p %s failed (rc=%d): %s", full_dev, prc, probe_out);
        return -ENOENT;
    }
    /* Hard safety whitelist: NEVER allow deleting Data, User, Preboot, System, Hardware, or xART. */
    if (strcmp(probe_out, "YGRoot18") != 0 && strcmp(probe_out, "YGRoot26") != 0) {
        snprintf(out, out_cap, "refusing to delete protected volume '%s' (%s)", probe_out, full_dev);
        return -EPERM;
    }

    void *apfs_h = dlopen("/System/Library/PrivateFrameworks/APFS.framework/APFS", RTLD_LAZY);
    if (!apfs_h) {
        snprintf(out, out_cap, "dlopen APFS.framework failed: %s", dlerror() ? dlerror() : "unknown");
        return -ENOSYS;
    }
    typedef int (*apfs_vol_del_fn)(const char *);
    apfs_vol_del_fn fn = (apfs_vol_del_fn)dlsym(apfs_h, "APFSVolumeDelete");
    if (!fn) {
        snprintf(out, out_cap, "APFSVolumeDelete symbol not found");
        return -ENOSYS;
    }
    int kr = fn(full_dev);
    if (kr != 0) {
        int kr2 = fn(slice);
        if (kr2 == 0) kr = 0;
        else {
            snprintf(out, out_cap, "APFSVolumeDelete(%s) failed: kr=0x%x (retry=%s kr2=0x%x)", full_dev, kr, slice, kr2);
            return -EIO;
        }
    }
    sync();
    snprintf(out, out_cap, "deleted %s (%s)", probe_out, full_dev);
    return 0;
}

static int wait_client_ready(int cfd, int sfd4, int sfd6, int timeout_ms) {
    struct pollfd p[3];
    int n = 0;
    p[n].fd = cfd;
    p[n].events = POLLIN;
    p[n].revents = 0;
    n++;
    int idx4 = -1, idx6 = -1;
    if (sfd4 >= 0) {
        idx4 = n;
        p[n].fd = sfd4;
        p[n].events = POLLIN;
        p[n].revents = 0;
        n++;
    }
    if (sfd6 >= 0) {
        idx6 = n;
        p[n].fd = sfd6;
        p[n].events = POLLIN;
        p[n].revents = 0;
        n++;
    }
    for (;;) {
        int pr = poll(p, n, timeout_ms);
        if (pr < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        if (pr == 0) return -1;
        if (p[0].revents & POLLIN) return 0;
        if (p[0].revents & (POLLERR | POLLHUP | POLLNVAL)) return -1;
        if ((idx4 >= 0 && (p[idx4].revents & POLLIN)) ||
            (idx6 >= 0 && (p[idx6].revents & POLLIN))) {
            return -1;
        }
    }
}

static void configure_client_socket(int cfd) {
    int one = 1;
    setsockopt(cfd, SOL_SOCKET, SO_KEEPALIVE, &one, sizeof(one));
#ifdef TCP_KEEPALIVE
    int idle = 15;
    setsockopt(cfd, IPPROTO_TCP, TCP_KEEPALIVE, &idle, sizeof(idle));
#elif defined(TCP_KEEPIDLE)
    int idle = 15;
    setsockopt(cfd, IPPROTO_TCP, TCP_KEEPIDLE, &idle, sizeof(idle));
#endif
#ifdef TCP_KEEPINTVL
    int intvl = 5;
    setsockopt(cfd, IPPROTO_TCP, TCP_KEEPINTVL, &intvl, sizeof(intvl));
#endif
#ifdef TCP_KEEPCNT
    int cnt = 3;
    setsockopt(cfd, IPPROTO_TCP, TCP_KEEPCNT, &cnt, sizeof(cnt));
#endif
    struct timeval tv = { 45, 0 };
    setsockopt(cfd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    setsockopt(cfd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
}

static void handle_client(int cfd, int sfd4, int sfd6) {
    char argbuf[8192];
    char outbuf[32768];
    struct ygr_hdr h;

    configure_client_socket(cfd);

    while (wait_client_ready(cfd, sfd4, sfd6, 60000) == 0 && read_all(cfd, &h, sizeof(h)) == 0) {
        if (h.magic != YGR_MAGIC || h.arg_len >= sizeof(argbuf) - 1) {
            send_reply(cfd, -EINVAL, "bad header");
            break;
        }
        argbuf[0] = '\0';
        if (h.arg_len > 0) {
            if (read_all(cfd, argbuf, (size_t)h.arg_len) != 0) break;
            argbuf[h.arg_len] = '\0';
            argbuf[h.arg_len + 1] = '\0';
        }

        if (h.op == OP_PING) {
            send_reply(cfd, 0, "yigitzra1n-v5-a10-installer-native");
        } else if (h.op == OP_LISTDIR) {
            DIR *d = opendir(argbuf[0] ? argbuf : "/dev");
            if (!d) {
                send_reply(cfd, -errno, strerror(errno));
            } else {
                const size_t max_cap = 1024u * 1024u;
                size_t cap = 32768u;
                size_t used = 0;
                char *lbuf = (char *)malloc(cap);
                if (!lbuf) {
                    closedir(d);
                    send_reply(cfd, -ENOMEM, strerror(ENOMEM));
                } else {
                    struct dirent *de;
                    while ((de = readdir(d)) != NULL) {
                        if (!strcmp(de->d_name, ".") || !strcmp(de->d_name, "..")) continue;
                        size_t dlen = strlen(de->d_name);
                        if (used + dlen + 2 > cap) {
                            if (cap >= max_cap) break;
                            size_t ncap = cap * 2;
                            if (ncap > max_cap) ncap = max_cap;
                            while (used + dlen + 2 > ncap && ncap < max_cap) ncap *= 2;
                            if (used + dlen + 2 > ncap) break;
                            char *nb = (char *)realloc(lbuf, ncap);
                            if (!nb) break;
                            lbuf = nb;
                            cap = ncap;
                        }
                        memcpy(lbuf + used, de->d_name, dlen);
                        used += dlen;
                        lbuf[used++] = '\n';
                    }
                    closedir(d);
                    lbuf[used] = '\0';
                    send_reply_raw(cfd, 0, lbuf, used);
                    free(lbuf);
                }
            }
        } else if (h.op == OP_PUT) {
            int rc = handle_put(cfd, argbuf, h.data_len);
            send_reply(cfd, rc, rc == 0 ? "ok" : strerror(-rc));
        } else if (h.op == OP_EXEC) {
            char *argv[64];
            int argc = 0;
            size_t pos = 0;
            while (pos < h.arg_len && argc < 63) {
                if (!argbuf[pos]) { pos++; continue; }
                argv[argc++] = argbuf + pos;
                pos += strlen(argbuf + pos) + 1;
            }
            argv[argc] = NULL;
            if (argc == 0) {
                send_reply(cfd, -EINVAL, "empty argv");
            } else {
                int rc = run_execv_capture(argv, outbuf, sizeof(outbuf));
                send_reply(cfd, rc, outbuf);
            }
        } else if (h.op == OP_UNTAR) {
            const char *tar_p = argbuf;
            size_t l1 = strlen(tar_p);
            const char *dst_p = (l1 + 1 < h.arg_len) ? (argbuf + l1 + 1) : "/";
            int rc = extract_tar_native(tar_p, dst_p, outbuf, sizeof(outbuf));
            send_reply(cfd, rc, outbuf);
        } else if (h.op == OP_SPLIT) {
            char *av[] = { "/usr/local/bin/ygr_apfs_split", "--no-reboot", NULL };
            int rc = run_execv_capture(av, outbuf, sizeof(outbuf));
            send_reply(cfd, rc, outbuf);
        } else if (h.op == OP_RM) {
            int rc = rm_rf(argbuf);
            send_reply(cfd, rc, rc == 0 ? "ok" : strerror(-rc));
        } else if (h.op == OP_SYMLINK) {
            const char *tgt = argbuf;
            size_t l1 = strlen(tgt);
            const char *lnk = (l1 + 1 < h.arg_len) ? (argbuf + l1 + 1) : "";
            if (!lnk[0]) {
                send_reply(cfd, -EINVAL, "missing linkpath");
            } else {
                struct stat st;
                if (lstat(lnk, &st) == 0) {
                    if (S_ISLNK(st.st_mode)) {
                        char cur[1024];
                        ssize_t r = readlink(lnk, cur, sizeof(cur) - 1);
                        if (r >= 0) {
                            cur[r] = '\0';
                            if (strcmp(cur, tgt) == 0) {
                                send_reply(cfd, 0, "exists");
                                continue;
                            }
                        }
                        unlink(lnk);
                    } else {
                        send_reply(cfd, -EEXIST, "non-symlink exists at destination");
                        continue;
                    }
                }
                int rc = (symlink(tgt, lnk) == 0) ? 0 : -errno;
                send_reply(cfd, rc, rc == 0 ? "ok" : strerror(-rc));
            }
        } else if (h.op == OP_RENAME) {
            const char *oldp = argbuf;
            size_t l1 = strlen(oldp);
            const char *newp = (l1 + 1 < h.arg_len) ? (argbuf + l1 + 1) : "";
            if (!newp[0]) {
                send_reply(cfd, -EINVAL, "missing newpath");
            } else {
                int rc = (rename(oldp, newp) == 0) ? 0 : -errno;
                send_reply(cfd, rc, rc == 0 ? "ok" : strerror(-rc));
            }
        } else if (h.op == OP_READFILE) {
            int rfd = open(argbuf, O_RDONLY);
            if (rfd < 0) {
                send_reply(cfd, -errno, strerror(errno));
            } else {
                const size_t max_read = 4u * 1024u * 1024u;
                size_t cap = 65536;
                char *rbuf = (char *)malloc(cap);
                if (!rbuf) {
                    close(rfd);
                    send_reply(cfd, -ENOMEM, strerror(ENOMEM));
                } else {
                    size_t total = 0;
                    ssize_t r = 0;
                    int err_code = 0;
                    for (;;) {
                        if (total == cap) {
                            if (cap >= max_read) {
                                err_code = EFBIG;
                                break;
                            }
                            size_t ncap = cap * 2;
                            if (ncap > max_read) ncap = max_read;
                            char *nb = (char *)realloc(rbuf, ncap);
                            if (!nb) {
                                err_code = ENOMEM;
                                break;
                            }
                            rbuf = nb;
                            cap = ncap;
                        }
                        r = read(rfd, rbuf + total, cap - total);
                        if (r < 0) {
                            if (errno == EINTR) continue;
                            err_code = errno;
                            break;
                        }
                        if (r == 0) break;
                        total += (size_t)r;
                    }
                    close(rfd);
                    if (err_code != 0) send_reply(cfd, -err_code, strerror(err_code));
                    else send_reply_raw(cfd, 0, rbuf, total);
                    free(rbuf);
                }
            }
        } else if (h.op == OP_MKDIR) {
            int mrc = mkdir_p(argbuf, 0755);
            send_reply(cfd, mrc, mrc == 0 ? "ok" : strerror(-mrc));
        } else if (h.op == OP_APFS_DELETE) {
            int drc = delete_ygr_apfs_volume(argbuf, outbuf, sizeof(outbuf));
            send_reply(cfd, drc, outbuf);
        } else if (h.op == OP_REBOOT) {
            send_reply(cfd, 0, "rebooting");
            close(cfd);
            sync();
            sleep(1);
            typedef int (*reboot3_fn)(uint64_t howto);
            reboot3_fn r3 = (reboot3_fn)dlsym(RTLD_DEFAULT, "reboot3");
            if (r3) r3(0);
            reboot(0);
            syscall(SYS_reboot, 0);
            char *rb[] = { "/sbin/reboot", NULL };
            execv("/sbin/reboot", rb);
            _exit(1);
        } else {
            send_reply(cfd, -ENOSYS, "unknown op");
        }
    }
}

static int open_listen_v4(uint16_t port, int *out_err) {
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    if (fd < 0) {
        if (out_err) *out_err = errno;
        return -1;
    }
    fcntl(fd, F_SETFD, FD_CLOEXEC);
    int one = 1;
    setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    struct sockaddr_in sin;
    memset(&sin, 0, sizeof(sin));
    sin.sin_len = sizeof(sin);
    sin.sin_family = AF_INET;
    sin.sin_port = htons(port);
    sin.sin_addr.s_addr = htonl(INADDR_ANY);
    if (bind(fd, (struct sockaddr *)&sin, sizeof(sin)) != 0 || listen(fd, 8) != 0) {
        if (out_err) *out_err = errno;
        close(fd);
        return -1;
    }
    if (out_err) *out_err = 0;
    return fd;
}

static int open_listen_v6(uint16_t port, int *out_err) {
    int fd = socket(AF_INET6, SOCK_STREAM, 0);
    if (fd < 0) {
        if (out_err) *out_err = errno;
        return -1;
    }
    fcntl(fd, F_SETFD, FD_CLOEXEC);
    int one = 1;
    setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    setsockopt(fd, IPPROTO_IPV6, IPV6_V6ONLY, &one, sizeof(one));
    struct sockaddr_in6 sin6;
    memset(&sin6, 0, sizeof(sin6));
    sin6.sin6_len = sizeof(sin6);
    sin6.sin6_family = AF_INET6;
    sin6.sin6_port = htons(port);
    sin6.sin6_addr = in6addr_any;
    if (bind(fd, (struct sockaddr *)&sin6, sizeof(sin6)) != 0 || listen(fd, 8) != 0) {
        if (out_err) *out_err = errno;
        close(fd);
        return -1;
    }
    if (out_err) *out_err = 0;
    return fd;
}

static void handle_preflight_client(int cfd) {
    int one = 1;
#ifdef SO_NOSIGPIPE
    setsockopt(cfd, SOL_SOCKET, SO_NOSIGPIPE, &one, sizeof(one));
#endif
    struct timeval tv = { 2, 0 };
    setsockopt(cfd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    setsockopt(cfd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));

    static const char kReply[] =
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
        "<!DOCTYPE plist PUBLIC \"-//Apple//DTD PLIST 1.0//EN\" \"http://www.apple.com/DTDs/PropertyList-1.0.dtd\">\n"
        "<plist version=\"1.0\">\n"
        "<dict>\n"
        "<key>Request</key><string>QueryType</string>\n"
        "<key>Type</key><string>com.apple.mobile.restored</string>\n"
        "</dict>\n"
        "</plist>\n";

    for (int reqs = 0; reqs < 4; reqs++) {
        uint32_t net_len = 0;
        if (read_all(cfd, &net_len, sizeof(net_len)) != 0) break;
        uint32_t plen = ntohl(net_len);
        if (plen == 0 || plen > 65536) break;
        char *req_buf = (char *)malloc((size_t)plen + 1);
        if (!req_buf) break;
        if (read_all(cfd, req_buf, plen) != 0) {
            free(req_buf);
            return;
        }
        req_buf[plen] = '\0';
        int is_query_type = (strstr(req_buf, "QueryType") != NULL);
        free(req_buf);
        if (!is_query_type) break;
        uint32_t rlen = (uint32_t)(sizeof(kReply) - 1);
        uint32_t net_rlen = htonl(rlen);
        if (write_all(cfd, &net_rlen, sizeof(net_rlen)) != 0) break;
        if (write_all(cfd, kReply, rlen) != 0) break;
    }
}

int main(int argc, char **argv) {
    if (argc > 1 && !strcmp(argv[1], "noop")) return 0;
    signal(SIGPIPE, SIG_IGN);

    disable_iowatchdog();
    (void)bring_up_ifname("lo0", 1);

    int usb_ready = 0;
    int mux_rc = -1;
    for (int mt = 0; mt < 3; mt++) {
        mux_rc = init_usb_mux(mt > 0);
        if (mux_rc == 0) {
            usb_ready = 1;
            break;
        }
        if (mux_rc == -2) break;
        log_diag("[ygr_a10_installer] USB mux init attempt %d/3 failed (rc=%d); retrying\n", mt + 1, mux_rc);
        usleep(500000);
    }

    int sfd4 = -1, sfd6 = -1;
    int lfd4 = -1, lfd6 = -1;
    int err4 = 0, err6 = 0, lerr4 = 0, lerr6 = 0;
    for (int tries = 0; tries < 20; tries++) {
        if (sfd4 < 0) sfd4 = open_listen_v4(YGR_PORT, &err4);
        if (sfd6 < 0) sfd6 = open_listen_v6(YGR_PORT, &err6);
        if (lfd4 < 0) lfd4 = open_listen_v4(YGR_LOCKDOWN_PORT, &lerr4);
        if (lfd6 < 0) lfd6 = open_listen_v6(YGR_LOCKDOWN_PORT, &lerr6);
        if ((sfd4 >= 0 || sfd6 >= 0) && (lfd4 >= 0 || lfd6 >= 0)) break;
        if (tries == 0 && sfd4 < 0 && sfd6 < 0) {
            log_diag("[ygr_a10_installer] port %d bind retry (v4=%d:%s v6=%d:%s)\n",
                     YGR_PORT, err4, strerror(err4), err6, strerror(err6));
        }
        usleep(250000);
    }
    if (sfd4 < 0 && sfd6 < 0) {
        log_diag("[ygr_a10_installer] FATAL: failed to bind port %d (v4=%d:%s v6=%d:%s)\n",
                 YGR_PORT, err4, strerror(err4), err6, strerror(err6));
        sleep(2);
        return 2;
    }
    if (lfd4 < 0 && lfd6 < 0) {
        log_diag("[ygr_a10_installer] WARN: failed to bind preflight port %d (v4=%d:%s v6=%d:%s)\n",
                 YGR_LOCKDOWN_PORT, lerr4, strerror(lerr4), lerr6, strerror(lerr6));
    }

    if (!usb_ready) {
        log_diag("[ygr_a10_installer] WARN: USB mux not ready yet (last rc=%d); continuing to listen on :%d and retry in loop\n",
                 mux_rc, YGR_PORT);
    } else {
        for (int nw = 0; nw < 12; nw++) {
            if (config_usb_network_interfaces() > 0) break;
            usleep(200000);
        }
    }

    log_diag("[ygr_a10_installer] YGR1 native USB installer listening on :%d (v4=%d v6=%d) + preflight :%d (v4=%d v6=%d) usb_ready=%d\n",
             YGR_PORT, sfd4 >= 0, sfd6 >= 0, YGR_LOCKDOWN_PORT, lfd4 >= 0, lfd6 >= 0, usb_ready);
    struct pollfd pfds[4];
    int is_lockdown[4];
    int nfds = 0;
    if (sfd4 >= 0) { pfds[nfds].fd = sfd4; pfds[nfds].events = POLLIN; is_lockdown[nfds] = 0; nfds++; }
    if (sfd6 >= 0) { pfds[nfds].fd = sfd6; pfds[nfds].events = POLLIN; is_lockdown[nfds] = 0; nfds++; }
    if (lfd4 >= 0) { pfds[nfds].fd = lfd4; pfds[nfds].events = POLLIN; is_lockdown[nfds] = 1; nfds++; }
    if (lfd6 >= 0) { pfds[nfds].fd = lfd6; pfds[nfds].events = POLLIN; is_lockdown[nfds] = 1; nfds++; }

    int accepted_ygr = 0;
    int mux_bg_retries = 0;
    for (;;) {
        int pr = poll(pfds, nfds, accepted_ygr ? 5000 : 1000);
        if (pr < 0) {
            if (errno == EINTR) continue;
            usleep(100000);
            continue;
        }
        if (pr == 0) {
            if (!usb_ready) {
                mux_bg_retries++;
                if (init_usb_mux(1) == 0) {
                    usb_ready = 1;
                    log_diag("[ygr_a10_installer] USB mux recovered on background retry %d\n", mux_bg_retries);
                    (void)config_usb_network_interfaces();
                } else if (mux_bg_retries % 10 == 0) {
                    log_diag("[ygr_a10_installer] still waiting for USB mux (bg retry %d)\n", mux_bg_retries);
                }
            } else if (!accepted_ygr) {
                (void)config_usb_network_interfaces();
            }
            continue;
        }
        for (int i = 0; i < nfds; i++) {
            if (!(pfds[i].revents & POLLIN)) continue;
            int cfd = accept(pfds[i].fd, NULL, NULL);
            if (cfd < 0) continue;
            fcntl(cfd, F_SETFD, FD_CLOEXEC);
#ifdef SO_NOSIGPIPE
            int one = 1;
            setsockopt(cfd, SOL_SOCKET, SO_NOSIGPIPE, &one, sizeof(one));
#endif
            if (is_lockdown[i]) {
                handle_preflight_client(cfd);
            } else {
                accepted_ygr = 1;
                handle_client(cfd, sfd4, sfd6);
            }
            close(cfd);
        }
    }
    return 0;
}

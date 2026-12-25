#include <CoreFoundation/CoreFoundation.h>
#include <IOKit/IOReturn.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <mach/mach.h>
#include <mach/mach_time.h>
#include <notify.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/sysctl.h>
#include <sys/time.h>
#include <time.h>
#include <unistd.h>

typedef uint32_t io_object_t;
typedef io_object_t io_service_t;
typedef io_object_t io_connect_t;
typedef int kern_return_t;
typedef uint32_t IOPMAssertionID;
typedef uint32_t IOPMAssertionLevel;

static void *(*p_match)(const char *);
static void *(*p_name)(const char *);
static io_service_t (*p_get)(mach_port_t, void *);
static kern_return_t (*p_open)(io_service_t, task_port_t, uint32_t, io_connect_t *);
static kern_return_t (*p_sc)(io_connect_t, uint32_t, const uint64_t *, uint32_t, uint64_t *, uint32_t *);
static kern_return_t (*p_st)(io_connect_t, uint32_t, const void *, size_t, void *, size_t *);
static kern_return_t (*p_setprops)(io_object_t, CFTypeRef);
static kern_return_t (*p_getprops)(io_object_t, CFMutableDictionaryRef *, CFAllocatorRef, uint32_t);
static kern_return_t (*p_close)(io_connect_t);
static kern_return_t (*p_rel)(io_object_t);
static kern_return_t (*p_pm_create)(CFStringRef, IOPMAssertionLevel, CFStringRef, IOPMAssertionID *);
static kern_return_t (*p_pm_release)(IOPMAssertionID);

static volatile sig_atomic_t g_stop = 0;
static void on_sig(int s) { g_stop = s; }

static void diag_log(const char *msg) {
    int fd = open("/var/tmp/sn2400.log", O_WRONLY | O_CREAT | O_APPEND | O_NOFOLLOW | O_NONBLOCK, 0644);
    if (fd < 0) return;
    struct stat st;
    if (fstat(fd, &st) == 0 && S_ISREG(st.st_mode) && st.st_nlink == 1 && st.st_uid == geteuid() &&
        (st.st_size < 1024 * 1024 || ftruncate(fd, 0) == 0)) {
        dprintf(fd, "[%ld] %s\n", (long)time(NULL), msg);
    }
    close(fd);
}

static double monotonic_sec(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) return -1;
    return (double)ts.tv_sec + ts.tv_nsec / 1e9;
}

static void restart_proc_by_name(const char *target) {
    int mib[4] = { CTL_KERN, KERN_PROC, KERN_PROC_ALL, 0 };
    const size_t headroom = 16 * sizeof(struct kinfo_proc);
    for (int attempt = 0; attempt < 3; attempt++) {
        size_t sz = 0;
        if (sysctl(mib, 4, NULL, &sz, NULL, 0) != 0) {
            if (errno == ENOMEM) continue;
            return;
        }
        if (!sz || sz > SIZE_MAX - headroom) return;
        sz += headroom;
        struct kinfo_proc *procs = malloc(sz);
        if (!procs) return;
        if (sysctl(mib, 4, procs, &sz, NULL, 0) != 0) {
            int err = errno;
            free(procs);
            if (err == ENOMEM) continue;
            return;
        }
        size_t cnt = sz / sizeof(struct kinfo_proc);
        for (size_t i = 0; i < cnt; i++) {
            pid_t pid = procs[i].kp_proc.p_pid;
            if (pid <= 1) continue;
            if (strncmp(procs[i].kp_proc.p_comm, target, MAXCOMLEN) == 0) {
                if (kill(pid, SIGKILL) != 0) continue;
                char msg[128];
                snprintf(msg, sizeof(msg), "AOP: refreshed %s (pid=%d) after firmware bring-up", target, (int)pid);
                diag_log(msg);
            }
        }
        free(procs);
        return;
    }
    diag_log("AOP: process list still growing after three attempts");
}

#define CLOCK_FILE     "/var/db/n71m_last_clock"
#define CLOCK_FILE_TMP "/var/db/n71m_last_clock.tmp"
#define CLOCK_MIN_VALID 1700000000L
#define CLOCK_FALLBACK  1795353000L

static time_t g_last_clock_saved = 0;

static void save_clock(time_t now) {
    if (now < CLOCK_MIN_VALID) return;
    FILE *f = fopen(CLOCK_FILE_TMP, "w");
    if (!f) return;
    int ok = fprintf(f, "%ld\n", (long)now) > 0 && fflush(f) == 0 && fsync(fileno(f)) == 0;
    if (fclose(f) != 0) ok = 0;
    if (ok && rename(CLOCK_FILE_TMP, CLOCK_FILE) == 0) {
        g_last_clock_saved = now;
    } else {
        unlink(CLOCK_FILE_TMP);
        diag_log("CLOCK: durable save failed");
    }
}

static int clock_save_due(time_t now, time_t previous) {
    return now >= CLOCK_MIN_VALID && (!g_last_clock_saved || now - g_last_clock_saved >= 600 ||
           g_last_clock_saved - now >= 120 || previous - now >= 120);
}

static void restore_boot_clock(void) {
    time_t now = time(NULL);
    if (now >= CLOCK_MIN_VALID) {
        save_clock(now);
        char msg[128];
        snprintf(msg, sizeof(msg), "CLOCK: valid (%ld), last saved=%ld", (long)now, (long)g_last_clock_saved);
        diag_log(msg);
        return;
    }

    long target = CLOCK_FALLBACK;
    FILE *f = fopen(CLOCK_FILE, "r");
    if (f) {
        long saved = 0;
        if (fscanf(f, "%ld", &saved) == 1 && saved >= CLOCK_MIN_VALID && saved <= LONG_MAX - 30) {
            target = saved + 30;
        }
        fclose(f);
    }

    struct timeval tv;
    tv.tv_sec = (time_t)target;
    tv.tv_usec = 0;
    errno = 0;
    int rc = settimeofday(&tv, NULL);
    int err = errno;
    char msg[160];
    snprintf(msg, sizeof(msg), "CLOCK: boot time %ld < min -> settimeofday(%ld) rc=%d errno=%d",
             (long)now, target, rc, err);
    diag_log(msg);
    if (rc == 0) {
        g_last_clock_saved = (time_t)target;
    }
}

static int ensure_aop_firmware(void) {
    const char *fw_path = "/usr/local/share/firmware/s8000aop.bin";

    io_service_t active = p_get(0, p_match("AppleSPUHIDDevice"));
    if (active) {
        p_rel(active);
        diag_log("AOP: already active (AppleSPUHIDDevice present)");
        return 1;
    }

    char bootargs[512];
    size_t blen = sizeof(bootargs);
    memset(bootargs, 0, sizeof(bootargs));
    if (sysctlbyname("kern.bootargs", bootargs, &blen, NULL, 0) != 0 ||
        strstr(bootargs, "skipFWValidation=1") == NULL) {
        diag_log("AOP: skipFWValidation=1 not in kern.bootargs, skipping auto-load");
        return 0;
    }

    io_service_t svc = 0;
    for (int i = 0; i < 40 && !g_stop; i++) {
        svc = p_get(0, p_match("AppleFirmwareUpdateKext"));
        if (svc) break;
        active = p_get(0, p_match("AppleSPUHIDDevice"));
        if (active) {
            p_rel(active);
            diag_log("AOP: AppleSPUHIDDevice became active during wait");
            return 1;
        }
        usleep(250000);
    }
    if (!svc) {
        diag_log("AOP: AppleFirmwareUpdateKext not found after 10s, will retry");
        return 0;
    }

    FILE *f = fopen(fw_path, "rb");
    if (!f) {
        diag_log("AOP: firmware file missing (/usr/local/share/firmware/s8000aop.bin)");
        p_rel(svc);
        return 0;
    }
    fseek(f, 0, SEEK_END);
    long sz = ftell(f);
    fseek(f, 0, SEEK_SET);
    if (sz <= 0 || sz > (8 * 1024 * 1024)) {
        diag_log("AOP: invalid firmware size");
        fclose(f);
        p_rel(svc);
        return 0;
    }
    void *buf = malloc((size_t)sz);
    if (!buf || (long)fread(buf, 1, (size_t)sz, f) != sz) {
        diag_log("AOP: firmware read failed");
        free(buf);
        fclose(f);
        p_rel(svc);
        return 0;
    }
    fclose(f);

    io_connect_t conn = 0;
    kern_return_t rc = p_open(svc, mach_task_self(), 0, &conn);
    p_rel(svc);
    if (rc != 0) {
        char msg[96];
        snprintf(msg, sizeof(msg), "AOP: IOServiceOpen failed rc=0x%x", rc);
        diag_log(msg);
        free(buf);
        return 0;
    }

    uint64_t args[4] = { (uint64_t)(uintptr_t)buf, (uint64_t)sz, 1ULL, 0ULL };
    rc = p_sc(conn, 0, args, 4, NULL, NULL);
    p_close(conn);
    free(buf);

    char msg[128];
    snprintf(msg, sizeof(msg), "AOP: loadFirmware(%ld B, mode=1) rc=0x%x", sz, rc);
    diag_log(msg);
    if (rc == 0) {
        for (int i = 0; i < 20 && !g_stop; i++) {
            active = p_get(0, p_match("AppleSPUHIDDevice"));
            if (active) {
                p_rel(active);
                break;
            }
            usleep(100000);
        }
        if (!g_stop) restart_proc_by_name("mediaserverd");
        return 1;
    }
    return 0;
}

static int r8(io_connect_t tc, uint8_t reg, uint8_t *out) {
    if (p_st(tc, 0, &reg, 1, NULL, NULL) != 0) return -1;
    size_t sz = 1; uint8_t v = 0;
    if (p_st(tc, 2, NULL, 0, &v, &sz) != 0 || sz != 1) return -1;
    *out = v; return 0;
}

static int w8(io_connect_t tc, uint8_t reg, uint8_t val) {
    uint8_t b[2] = {reg, val};
    return p_st(tc, 0, b, 2, NULL, NULL);
}

static int read_sn2400_vbus_mv(io_connect_t tc, int *out_mv) {

    if (w8(tc, 0x11, 0x10u) != 0) return -1;
    for (int i = 0; i < 6; i++) {
        usleep(5000);
        uint8_t ctl = 0;
        if (r8(tc, 0x11, &ctl) != 0) return -1;
        if ((ctl & 0x10u) == 0) {
            uint8_t raw = 0;
            if (r8(tc, 0x12, &raw) != 0 || raw == 0xff) return -1;
            *out_mv = (int)raw * 25;
            return 0;
        }
    }
    return -1;
}

static int r16(io_connect_t c, uint16_t reg, uint8_t *out) {
    uint8_t a[2] = {(uint8_t)(reg >> 8), (uint8_t)(reg & 0xff)};
    if (p_st(c, 0, a, 2, NULL, NULL) != 0) return -1;
    size_t sz = 1; uint8_t v = 0;
    if (p_st(c, 2, NULL, 0, &v, &sz) != 0 || sz != 1) return -1;
    *out = v; return 0;
}

static int w16(io_connect_t c, uint16_t reg, uint8_t val) {
    uint8_t b[3] = {(uint8_t)(reg >> 8), (uint8_t)(reg & 0xff), val};
    return p_st(c, 0, b, 3, NULL, NULL);
}

static int d2255_write_checked(io_connect_t c, uint16_t reg, uint8_t value, useconds_t delay) {
    int wr = w16(c, reg, value);
    if (delay) usleep(delay);
    uint8_t actual = 0;
    int rd = r16(c, reg, &actual);
    if (!wr && !rd && actual == value) return 1;
    char msg[128];
    snprintf(msg, sizeof(msg), "D2255: 0x%04x UNVERIFIED write=%d read=%d expected=0x%02x actual=0x%02x",
             reg, wr, rd, value, actual);
    diag_log(msg);
    return 0;
}

static int d2255_enable(io_connect_t c, uint16_t reg) {
    uint8_t v;
    if (r16(c, reg, &v) != 0 || v == 0xff) {
        char msg[80];
        snprintf(msg, sizeof(msg), "D2255: 0x%04x invalid initial read", reg);
        diag_log(msg);
        return 0;
    }
    if (v & 1u) return 1;
    if (reg == 0x0910) {
        // Keep the original BT reset sequence, verifying both phases.
        v = (uint8_t)((v >= 0x40u ? v : 0x80u) & ~0x19u);
        if (!d2255_write_checked(c, reg, v, 20000)) return 0;
        return d2255_write_checked(c, reg, (uint8_t)(v | 1u), 50000);
    }
    return d2255_write_checked(c, reg, (uint8_t)(v | 1u), 0);
}

static void ensure_d2255_rails(void) {
    io_service_t pmu = p_get(0, p_name("pmu"));
    if (!pmu) {
        diag_log("D2255: pmu service not found");
        return;
    }
    io_connect_t c = 0;
    if (p_open(pmu, mach_task_self(), 0, &c) == 0 && c) {
        int bt = d2255_enable(c, 0x0910);
        int ldo8 = d2255_enable(c, 0x0311);
        int ldo21 = d2255_enable(c, 0x0306);
        // WLAN and codec are diagnostic reads only. No inferred rail state.
        uint8_t wlan = 0, codec = 0;
        int rw = r16(c, 0x0914, &wlan);
        int rc = r16(c, 0x0918, &codec);
        char msg[192];
        snprintf(msg, sizeof(msg),
                 "D2255: enable readback bt=%s ldo8=%s ldo21=%s raw wlan=%d codec_pd=%d (-1=read error)",
                 bt ? "set" : "UNVERIFIED", ldo8 ? "set" : "UNVERIFIED",
                 ldo21 ? "set" : "UNVERIFIED", rw ? -1 : wlan, rc ? -1 : codec);
        diag_log(msg);
        p_close(c);
    } else {
        diag_log("D2255: pmu open failed");
    }
    p_rel(pmu);
}

static void ensure_sleep_assertions(IOPMAssertionID *id_idle, IOPMAssertionID *id_sys) {
    if (!p_pm_create) return;
    if (*id_idle == 0) {
        kern_return_t rc = p_pm_create(
            CFSTR("NoIdleSleepAssertion"), 255,
            CFSTR("N71m Prevent Deep AP Sleep (Idle)"), id_idle);
        if (rc == 0) {
            char buf[96];
            snprintf(buf, sizeof(buf), "IOPMAssertion NoIdleSleepAssertion OK id=%u", *id_idle);
            diag_log(buf);
        } else {
            *id_idle = 0;
        }
    }
    if (*id_sys == 0) {
        kern_return_t rc = p_pm_create(
            CFSTR("PreventSystemSleep"), 255,
            CFSTR("N71m Prevent Deep AP Sleep (Sys)"), id_sys);
        if (rc == 0) {
            char buf[96];
            snprintf(buf, sizeof(buf), "IOPMAssertion PreventSystemSleep OK id=%u", *id_sys);
            diag_log(buf);
        } else {
            *id_sys = 0;
        }
    }
}

static CFDictionaryRef copy_properties(io_object_t service) CF_RETURNS_RETAINED {
    CFMutableDictionaryRef d = NULL;
    if (p_getprops(service, &d, kCFAllocatorDefault, 0) != 0) {
        if (d) CFRelease(d);
        return NULL;
    }
    return d;
}

static int boolean(CFDictionaryRef d, CFStringRef key) {
    CFTypeRef val = d ? CFDictionaryGetValue(d, key) : NULL;
    return val == kCFBooleanTrue ? 1 : val == kCFBooleanFalse ? 0 : -1;
}

#define SLEEP_PREF "/var/mobile/Library/Preferences/com.yigitzra1n.allow_deep_sleep"

static int sleep_preference(void) {
    int fd = open(SLEEP_PREF, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
    if (fd < 0) return 0;
    struct stat st;
    int enabled = 0;
    if (!fstat(fd, &st) && S_ISREG(st.st_mode) && (st.st_uid == 0 || st.st_uid == 501) &&
        st.st_size >= 0 && st.st_size <= 3) {
        char buf[4];
        ssize_t n = read(fd, buf, sizeof(buf));
        enabled = n == st.st_size && (n == 0 || (n == 1 && buf[0] == '1') ||
                  (n == 2 && !memcmp(buf, "1\n", 2)) || (n == 3 && !memcmp(buf, "1\r\n", 3)));
    }
    close(fd);
    return enabled;
}

typedef struct {
    IOPMAssertionID idle, system;
    int applied, allow;
    double next_check;
} sleep_policy_t;

static void release_assertion(IOPMAssertionID *id) {
    if (!*id || !p_pm_release) return;
    kern_return_t rc = p_pm_release(*id);
    char msg[96];
    snprintf(msg, sizeof(msg), "IOPMAssertion release id=%u rc=0x%x", *id, rc);
    diag_log(msg);
    // Keep a failed release for retry, unless powerd already lost the ID.
    if (rc == 0 || rc == (kern_return_t)kIOReturnNotFound) *id = 0;
}

static int sleep_disabled(io_service_t root) {
    CFDictionaryRef d = copy_properties(root);
    int disabled = boolean(d, CFSTR("SleepDisabled"));
    if (d) CFRelease(d);
    return disabled;
}

static void update_sleep_policy(sleep_policy_t *p, int allow) {
    int changed = !p->applied || p->allow != allow;
    io_service_t root = p_get(0, p_match("IOPMrootDomain"));
    int before = root ? sleep_disabled(root) : -1;
    int reset = !changed && !allow && before == 0;
    if (allow || reset) {
        release_assertion(&p->idle);
        release_assertion(&p->system);
    }
    if (!allow && p_pm_release) ensure_sleep_assertions(&p->idle, &p->system);
    if (!root) {
        if (changed) diag_log("IOPMrootDomain unavailable, retrying");
        p->applied = 0;
        return;
    }
    if (changed || before != !allow) {
        // Never take ownership of Standby Enabled or AutoPowerOff Enabled.
        const void *key = CFSTR("SleepDisabled");
        const void *value = allow ? kCFBooleanFalse : kCFBooleanTrue;
        CFDictionaryRef d = CFDictionaryCreate(NULL, &key, &value, 1,
            &kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);
        kern_return_t rc = d ? p_setprops(root, d) : -1;
        if (d) CFRelease(d);
        int after = sleep_disabled(root);
        char msg[180];
        snprintf(msg, sizeof(msg), "IOPMrootDomain allow_deep_sleep=%d SleepDisabled=%d rc=0x%x "
                 "readback=%d (-1=unknown) idle=%u system=%u", allow, !allow, rc, after, p->idle, p->system);
        diag_log(msg);
        p->applied = rc == 0 && after == !allow;
        p->allow = allow;
    }
    p_rel(root);
}

static int64_t number(CFDictionaryRef d, CFStringRef key) {
    CFTypeRef v = d ? CFDictionaryGetValue(d, key) : NULL;
    int64_t n;
    return v && CFGetTypeID(v) == CFNumberGetTypeID() && !CFNumberIsFloatType(v) &&
           CFNumberGetValue(v, kCFNumberSInt64Type, &n) ? n : INT64_MIN;
}

static int field(CFDictionaryRef d, CFStringRef key, int min, int max) {
    int64_t n = number(d, key);
    return n >= min && n <= max ? (int)n : INT_MIN;
}

static CFDictionaryRef nested(CFDictionaryRef d, CFStringRef key) {
    CFTypeRef v = CFDictionaryGetValue(d, key);
    return v && CFGetTypeID(v) == CFDictionaryGetTypeID() ? v : NULL;
}

enum { MIN_MA = 500, MID_MA = 750, MAX_MA = 1000, CRITICAL_MV = 3200, FRESH_SEC = 150,
       RAMP_COOLDOWN_SEC = 120, EXTERNAL_RETRY_SEC = 30, DROOP_MV = 4450, SEVERE_DROOP_MV = 4350,
       HDQ_SYNC_SEC = 55, HDQ_MIN_CHARGE_SEC = 45, HDQ_WINDOW_SEC = 15, HDQ_LATE_WINDOW_SEC = 20 };

typedef struct {
    int ok, soc, max, rem_mah, fcc_mah, volt_mv, temp_centi, instant_ma;
    int full, charging, external, resets, reason, status;
    int64_t updated;
} battery_t;

// All gauge fields, timestamps and derived charging state belong to the driver.
static battery_t read_battery(void) {
    battery_t b = { .external = -1, .charging = -1, .full = -1, .temp_centi = INT_MIN,
                    .reason = -1, .status = -1, .resets = -1 };
    io_service_t chg = p_get(0, p_match("AppleARMPMUCharger"));
    if (!chg) return b;
    CFDictionaryRef d = copy_properties(chg);
    p_rel(chg);
    if (!d) return b;
    b.soc = field(d, CFSTR("CurrentCapacity"), 0, 100);
    b.max = field(d, CFSTR("MaxCapacity"), 100, 100);
    b.fcc_mah = field(d, CFSTR("AppleRawMaxCapacity"), 300, 4000);
    b.rem_mah = field(d, CFSTR("AppleRawCurrentCapacity"), 0, b.fcc_mah);
    b.volt_mv = field(d, CFSTR("Voltage"), 2000, 5000);
    b.temp_centi = field(d, CFSTR("Temperature"), -4000, 8500);
    b.instant_ma = field(d, CFSTR("InstantAmperage"), -8000, 8000);
    b.updated = number(d, CFSTR("UpdateTime"));
    b.full = boolean(d, CFSTR("FullyCharged"));
    b.charging = boolean(d, CFSTR("IsCharging"));
    b.external = boolean(d, CFSTR("ExternalConnected"));
    CFDictionaryRef data = nested(d, CFSTR("BatteryData"));
    CFDictionaryRef charger = nested(d, CFSTR("ChargerData"));
    b.resets = field(data, CFSTR("GaugeResetCounter"), 0, INT_MAX);
    // Missing ChargerData is normal on this board. A malformed fault code
    // must not look like the missing (-1) sentinel.
    if (charger && CFDictionaryContainsKey(charger, CFSTR("NotChargingReason")))
        b.reason = field(charger, CFSTR("NotChargingReason"), -1, INT_MAX);
    else if (!charger && CFDictionaryContainsKey(d, CFSTR("ChargerData")))
        b.reason = INT_MIN;
    b.status = field(charger, CFSTR("ChargerStatus"), 0, INT_MAX);
    if (b.resets < 0) b.resets = -1;
    if (b.status < 0) b.status = -1;
    CFRelease(d);
    b.ok = b.soc >= 0 && b.max == 100 && b.rem_mah >= 0 && b.fcc_mah >= 300 &&
           b.volt_mv > 0 && b.temp_centi != INT_MIN && b.instant_ma != INT_MIN &&
           abs(100 * b.rem_mah - b.soc * b.fcc_mah) <= 5 * b.fcc_mah;
    return b;
}

static int fresh(const battery_t *b, time_t wall) {
    return b->updated >= CLOCK_MIN_VALID && b->updated <= wall && wall - b->updated <= FRESH_SEC;
}

typedef struct {
    battery_t last, pending;
    int jump_streak;
} gauge_t;

static int plausible_jump(const battery_t *last, const battery_t *pending, const battery_t *cur) {
    double elapsed = cur->updated - last->updated;
    if (elapsed <= 0) return 0;
    int direction = cur->soc > last->soc ? 1 : -1;
    // A confirmed collapse overrides the coulomb estimate. The very first
    // low-voltage sample already reaches the low-voltage alarm.
    if (direction < 0 && cur->volt_mv <= CRITICAL_MV && pending->volt_mv <= CRITICAL_MV)
        return 1;
    // Heuristic, not a voltage-to-SOC curve. Allow 150 mV load transients
    // and 5 percentage points of gauge error. Use the largest observed
    // current in the direction of the change, never the charger setpoint.
    if (direction * (cur->volt_mv - last->volt_mv) < -150) return 0;
    int ma = direction * last->instant_ma;
    if (direction * pending->instant_ma > ma) ma = direction * pending->instant_ma;
    if (direction * cur->instant_ma > ma) ma = direction * cur->instant_ma;
    int fcc = cur->fcc_mah < last->fcc_mah ? cur->fcc_mah : last->fcc_mah;
    double needed_mah = (abs(cur->soc - last->soc) - 5) * fcc / 100.0;
    return ma > 0 && ma * elapsed / 3600.0 >= needed_mah;
}

static int accept_battery(gauge_t *g, const battery_t *cur, time_t wall) {
    if (!cur->ok || !fresh(cur, wall) || (g->last.ok && cur->updated < g->last.updated)) {
        g->jump_streak = g->pending.ok = 0;
        return 0;
    }
    if (g->last.ok && abs(cur->soc - g->last.soc) >= 10) {
        // Count distinct native updates, never repeated polls of a cached snapshot.
        if (cur->updated <= g->last.updated) return 0;
        if (g->pending.ok && cur->updated == g->pending.updated) return 0;
        int64_t gap = cur->updated - g->pending.updated;
        int steady = g->pending.ok && gap > 0 && gap <= FRESH_SEC &&
                     abs(cur->soc - g->pending.soc) <= 1;
        g->jump_streak = steady ? g->jump_streak + 1 : 1;
        if (!(steady && plausible_jump(&g->last, &g->pending, cur)) && g->jump_streak < 4) {
            g->pending = *cur;
            return 0;
        }
        if (g->jump_streak >= 4) diag_log("PMU: SOC recalibration accepted after four native updates");
    }
    g->jump_streak = g->pending.ok = 0;
    g->last = *cur;
    return 1;
}

static int g_therm_tok = -1;
static uint64_t read_thermal_pressure_level(void) {
    if (g_therm_tok < 0) {
        int tok = -1;
        if (notify_register_check("com.apple.system.thermalpressurelevel", &tok) != NOTIFY_STATUS_OK)
            return UINT64_MAX;
        g_therm_tok = tok;
    }
    uint64_t state = 0;
    if (notify_get_state(g_therm_tok, &state) != NOTIFY_STATUS_OK) {
        notify_cancel(g_therm_tok);
        g_therm_tok = -1;
        return UINT64_MAX;
    }
    return state;
}

typedef enum { CHARGE_OK, CHARGE_MISMATCH, CHARGE_ZERO_INPUT, CHARGE_IO_ERROR } charge_result_t;

// Only Tigris register I/O here. The native driver owns all AP gauge reads.
static charge_result_t hdq_mode(io_connect_t tc, uint8_t *mode) {
    if (r8(tc, 0x1d, mode) || *mode == 0xff) {
        diag_log("HDQ: 0x1D read failed");
        return CHARGE_IO_ERROR;
    }
    return CHARGE_OK;
}

static charge_result_t hdq_write_mode(io_connect_t tc, uint8_t mode) {
    uint8_t actual;
    if (w8(tc, 0x1d, mode)) {
        diag_log("HDQ: 0x1D mode write failed");
        return CHARGE_IO_ERROR;
    }
    if (hdq_mode(tc, &actual)) return CHARGE_IO_ERROR;
    if ((actual & 0x06) != mode) {
        diag_log("HDQ: 0x1D mode readback mismatch");
        return CHARGE_MISMATCH;
    }
    return CHARGE_OK;
}

static charge_result_t hdq_release_to_ap(io_connect_t tc) {
    if (w8(tc, 0x1d, 0x04)) {
        diag_log("HDQ: 0x1D=0x04 handoff request failed");
        return CHARGE_IO_ERROR;
    }
    for (int i = 0; i < 50; ++i) {
        usleep(10000);
        uint8_t v;
        if (hdq_mode(tc, &v)) return CHARGE_IO_ERROR;
        if (v & 0x20) return hdq_write_mode(tc, 0x06);
    }
    diag_log("HDQ: 0x1D bit 5 timeout after 500ms, AP handoff unverified");
    return CHARGE_MISMATCH;
}

static charge_result_t hdq_enable_charging(io_connect_t tc) {
    charge_result_t result = hdq_write_mode(tc, 0x00);
    // A failed readback can follow a successful write. Reclaim the bus
    // before returning an error so an unverified BMU setting isn't left on.
    if (result != CHARGE_OK && hdq_release_to_ap(tc) == CHARGE_IO_ERROR)
        return CHARGE_IO_ERROR;
    return result;
}

static charge_result_t ensure_ap_mode(io_connect_t tc, int force) {
    uint8_t mode, current;
    if (!force) {
        if (hdq_mode(tc, &mode)) return CHARGE_IO_ERROR;
        force = (mode & 0x06) != 0x06;
    }
    if (force) {
        charge_result_t result = hdq_release_to_ap(tc);
        if (result != CHARGE_OK) return result;
    }
    if (r8(tc, 0x0e, &current)) {
        diag_log("HDQ: AP mode 0x0E read failed");
        return CHARGE_IO_ERROR;
    }
    if (current) {
        diag_log("HDQ: AP mode 0x0E still nonzero");
        return CHARGE_MISMATCH;
    }
    return CHARGE_OK;
}

typedef struct {
    int eff_ma, good_vbus_cnt, last_ext, verify_min;
    int vbus_mv, retry_sec, last_status, last_native_ext;
    double next_adc, next_retry, next_limit_log, next_battery_log, next_low_log;
    double next_ramp, next_external;
    int external_pending, external_target, high_limit_possible;
    int64_t last_native_ut, window_start_ut;
    double next_hdq_sync, window_deadline, earliest_sync, next_charge_log;
    int ap_verified, stop_verified;
    const char *alarm;
    gauge_t gauge;
    battery_t battery;
    int accepted;
} charger_t;

// The only PMU charger setter. Never mutate or send back a gauge snapshot.
static kern_return_t publish_external(int ext) {
    if (ext != 0 && ext != 1) return kIOReturnBadArgument;
    io_service_t chg = p_get(0, p_match("AppleARMPMUCharger"));
    if (!chg) return kIOReturnNotFound;
    const void *key = CFSTR("ExternalConnected");
    const void *value = ext ? kCFBooleanTrue : kCFBooleanFalse;
    CFDictionaryRef d = CFDictionaryCreate(NULL, &key, &value, 1,
        &kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);
    kern_return_t rc = d ? p_setprops(chg, d) : (kern_return_t)kIOReturnNoMemory;
    if (d) CFRelease(d);
    p_rel(chg);
    return rc;
}

// Report setter/readback failures separately from Tigris transport errors.
static int sync_external(charger_t *s, double now, int force) {
    int ext = s->last_ext;
    if (ext < 0) return 0;
    int observed = s->battery.external;
    char msg[144];
    // monitor_battery took this snapshot before this poll's cable check.
    int verify = s->external_pending && s->external_target == ext && !force;
    if (verify) {
        snprintf(msg, sizeof(msg), "PMU: ExternalConnected=%d readback=%d %s",
                 ext, observed, observed == ext ? "OK" : "unverified");
        diag_log(msg);
    }
    s->external_pending = 0;
    if (!force && observed == ext) {
        s->next_external = 0;
        return 1;
    }
    if (!force && s->external_target == ext && now < s->next_external) return 0;
    kern_return_t rc = publish_external(ext);
    s->external_target = ext;
    s->external_pending = rc == 0;
    s->next_external = now + EXTERNAL_RETRY_SEC;
    snprintf(msg, sizeof(msg), "PMU: set ExternalConnected=%d rc=0x%x%s",
             ext, rc, rc ? " retry deferred" : "");
    diag_log(msg);
    return rc == 0 && !verify;
}

static void monitor_battery(charger_t *s, double now) {
    s->battery = read_battery();
    const battery_t *b = &s->battery;
    int resets = s->gauge.last.ok ? s->gauge.last.resets : -1;
    int was_valid = s->accepted;
    time_t wall = time(NULL);
    s->accepted = accept_battery(&s->gauge, b, wall);
    if (s->accepted && b->updated != s->last_native_ut) {
        s->last_native_ut = b->updated;
        s->next_hdq_sync = now + HDQ_SYNC_SEC - difftime(wall, (time_t)b->updated);
    }
    if (b->volt_mv >= 2000 && b->volt_mv <= CRITICAL_MV && now >= s->next_low_log) {
        diag_log("PMU ALARM: critical low voltage");
        s->next_low_log = now + 60;
    }
    if (was_valid != s->accepted || (resets >= 0 && b->resets >= 0 && resets != b->resets && s->accepted) ||
        now >= s->next_battery_log) {
        char msg[320];
        snprintf(msg, sizeof(msg), "PMU: native accepted=%d jump_streak=%d UpdateTime=%lld SOC=%d/%d "
                 "raw=%d/%d Voltage=%d Temperature=%d InstantAmperage=%d IsCharging=%d FullyCharged=%d "
                 "ExternalConnected=%d GaugeResetCounter=%d NotChargingReason=%d ChargerStatus=%d",
                 s->accepted, s->gauge.jump_streak, (long long)b->updated, b->soc, b->max, b->rem_mah,
                 b->fcc_mah, b->volt_mv, b->temp_centi, b->instant_ma, b->charging, b->full, b->external,
                 b->resets, b->reason, b->status);
        diag_log(msg);
        s->next_battery_log = now + (s->last_ext == 0 ? 600 : 60);
    }
}

static void cable_state(charger_t *s, int ext) {
    if (ext == s->last_ext) return;
    s->last_ext = ext;
    if (ext == 0) s->high_limit_possible = 0;
    s->eff_ma = MIN_MA;
    s->verify_min = ext == 1;
    s->good_vbus_cnt = s->retry_sec = 0;
    s->next_retry = s->next_limit_log = s->next_battery_log = 0;
    s->window_deadline = s->next_charge_log = 0;
    s->ap_verified = s->stop_verified = 0;
    s->alarm = NULL;
    char msg[112];
    snprintf(msg, sizeof(msg), "SN2400: ext=%d 0x07=0x%02x VBUS=%dmV", ext, s->last_status, s->vbus_mv);
    diag_log(msg);
}

// Bit 5 is a hint only. In particular 0x58 can coincide with a real 5.2 V
// input. Probe on edges and infrequently in stable standby to catch silent plugs.
static int read_cable(io_connect_t tc, charger_t *s, double now) {
    uint8_t status;
    s->vbus_mv = -1;
    if (now < 0 || r8(tc, 0x07, &status) != 0 || status == 0xff) {
        s->last_status = -1;
        cable_state(s, -1);
        return 0;
    }
    int changed = s->last_status != status || s->last_native_ext != s->battery.external;
    s->last_native_ext = s->battery.external;
    s->last_status = status;
    int retry_sync = s->battery.external != 0 && now >= s->next_external;
    if (s->last_ext == 0 && !(status & 0x20) && !changed && !retry_sync && now < s->next_adc) return 1;
    if (read_sn2400_vbus_mv(tc, &s->vbus_mv) != 0) {
        cable_state(s, -1);
        return 0;
    }
    int ext = -1;
    if (s->vbus_mv >= 3800) ext = 1;
    else if (s->vbus_mv < 3200 && !(status & 0x20)) ext = 0;
    cable_state(s, ext);
    s->next_adc = ext == 0 ? now + 60 : 0;
    return 1;
}

static charge_result_t check_limits(io_connect_t tc, charger_t *s, int ma, int write, double now) {
    // On lost cable telemetry only roll back a previously attempted high limit.
    if ((s->last_ext != 1 || s->vbus_mv < 3800) &&
        !(s->last_ext == -1 && s->high_limit_possible && ma == MIN_MA && write))
        return CHARGE_IO_ERROR;
    uint8_t ichg = (uint8_t)(ma / 10);
    uint8_t iin = (uint8_t)((ma - 90) / 10);
    uint8_t charge = 0, input = 0;
    int wc = 0, wi = 0;
    if (write) {
        wc = w8(tc, 0x0d, ichg);
        wi = (wc == 0 || ma == MIN_MA) ? w8(tc, 0x09, iin) : -1;
    }
    int rc = r8(tc, 0x0d, &charge);
    int ri = r8(tc, 0x09, &input);
    if (!wc && !wi && !rc && !ri && charge == ichg && input == iin) {
        if (write) {
            char msg[120];
            snprintf(msg, sizeof(msg), "SN2400: 0x0D=0x%02x 0x09=0x%02x (%dmA) readback OK VBUS=%d",
                     charge, input, ma, s->vbus_mv);
            diag_log(msg);
        }
        return CHARGE_OK;
    }
    charge_result_t result = wc || wi || rc || ri ? CHARGE_IO_ERROR : CHARGE_MISMATCH;
    if (result == CHARGE_MISMATCH && ma == MIN_MA && charge == ichg && !input)
        result = CHARGE_ZERO_INPUT;
    if (now >= s->next_limit_log) {
        uint8_t ctl = 0;
        int ctrl_rc = r8(tc, 0x10, &ctl);
        char msg[384];
        snprintf(msg, sizeof(msg), "SN2400: %dmA %s %s 0x07=0x%02x 0x10=0x%02x(read=%d) VBUS=%d "
                 "NotChargingReason=%d (0x%x) ChargerStatus=%d 0x0D=0x%02x expected=0x%02x "
                 "0x09=0x%02x expected=0x%02x write=%d/%d read=%d/%d",
                 ma, write ? "program" : "drift", result == CHARGE_IO_ERROR ? "I/O error" :
                 input == 0 ? "IINLIM bounced to zero" : "readback mismatch",
                 s->last_status, ctl, ctrl_rc, s->vbus_mv, s->battery.reason, (unsigned)s->battery.reason,
                 s->battery.status, charge, ichg, input, iin, wc, wi, rc, ri);
        diag_log(msg);
        s->next_limit_log = now + 60;
    }
    return result;
}

static void defer_zero_input(charger_t *s, double now) {
    s->good_vbus_cnt = 0;
    s->verify_min = 1;
    s->retry_sec = !s->retry_sec ? 2 : s->retry_sec >= 16 ? 30 : 2 * s->retry_sec;
    s->next_retry = now + s->retry_sec;
}

static charge_result_t verify_minimum(io_connect_t tc, charger_t *s, double now) {
    s->eff_ma = MIN_MA;
    s->good_vbus_cnt = 0;
    charge_result_t result = check_limits(tc, s, MIN_MA, 1, now);
    if (result == CHARGE_OK || result == CHARGE_ZERO_INPUT) s->high_limit_possible = 0;
    s->verify_min = result != CHARGE_OK;
    s->next_retry = 0;
    if (result == CHARGE_ZERO_INPUT) defer_zero_input(s, now);
    return result;
}

static charge_result_t ensure_control(io_connect_t tc) {
    uint8_t ctl;
    if (r8(tc, 0x10, &ctl) != 0 || ctl == 0xff) return CHARGE_IO_ERROR;
    if ((ctl & 0x0cu) != 0x04u) {
        if (w8(tc, 0x10, (uint8_t)((ctl & ~0x08u) | 0x04u)) != 0 ||
            r8(tc, 0x10, &ctl) != 0 || ctl == 0xff) return CHARGE_IO_ERROR;
        if ((ctl & 0x0cu) != 0x04u) return CHARGE_MISMATCH;
    }
    return CHARGE_OK;
}

static const char *safety_alarm(const charger_t *s, int vreg, uint64_t pressure) {
    const battery_t *b = &s->battery;
    if (b->volt_mv >= 2000 && b->volt_mv <= CRITICAL_MV) return "critical low voltage";
    if (b->volt_mv >= 4370) return "battery overvoltage";
    if (b->temp_centi != INT_MIN && (b->temp_centi < 200 || b->temp_centi >= 4500))
        return "battery temperature";
    if (vreg <= 0 || 3000 + vreg * 10 > 4380) return "VREG invalid/unreadable";
    if (pressure >= 30) return pressure == UINT64_MAX ? "thermal pressure unavailable" : "thermal pressure";
    if (b->reason == INT_MIN) return "invalid native charger diagnostics";
    if (!s->accepted || !fresh(b, time(NULL))) return "native telemetry invalid, pending or stale";
    return NULL;
}

static int current_step(long cap) {
    return cap >= MAX_MA ? MAX_MA : cap >= MID_MA ? MID_MA : MIN_MA;
}

static int target_current(charger_t *s, int max_ma, uint64_t pressure, double now) {
    const battery_t *b = &s->battery;
    // Native charging/current may stay zero until input exceeds system load.
    max_ma = current_step(max_ma);
    if (s->last_ext != 1 || s->verify_min || s->alarm || !s->accepted ||
        b->full != 0 || b->soc >= 100 || b->reason > 0 ||
        pressure >= 20 || b->temp_centi >= 4000)
        max_ma = MIN_MA;
    else if (max_ma > MID_MA && (pressure >= 10 || b->temp_centi >= 3700))
        max_ma = MID_MA;

    if (s->vbus_mv < DROOP_MV) {
        int lower = s->vbus_mv < SEVERE_DROOP_MV || s->eff_ma <= MID_MA ? MIN_MA : MID_MA;
        if (max_ma > lower) max_ma = lower;
    }
    int threshold = s->eff_ma == MIN_MA ? 4700 : 4600;
    if (s->eff_ma < max_ma && now >= s->next_ramp && s->vbus_mv >= threshold) {
        if (++s->good_vbus_cnt < 2) return s->eff_ma;
        s->good_vbus_cnt = 0;
        return s->eff_ma == MIN_MA ? MID_MA : MAX_MA;
    }
    s->good_vbus_cnt = 0;
    return s->eff_ma > max_ma ? max_ma : s->eff_ma;
}

// Keep checking the live pair during backoff. Only 0x32/0x00 may wait.
static charge_result_t maintain_limits(io_connect_t tc, charger_t *s, double now, int *baseline) {
    *baseline = s->verify_min;
    if (s->verify_min) {
        if (now < s->next_retry && check_limits(tc, s, MIN_MA, 0, now) == CHARGE_ZERO_INPUT)
            return CHARGE_ZERO_INPUT;
        return verify_minimum(tc, s, now);
    }
    charge_result_t result = check_limits(tc, s, s->eff_ma, 0, now);
    if (result == CHARGE_ZERO_INPUT) {
        defer_zero_input(s, now);
        return result;
    }
    if (result != CHARGE_OK) {
        *baseline = 1;
        charge_result_t fallback = verify_minimum(tc, s, now);
        return result == CHARGE_IO_ERROR ? result : fallback;
    }
    // A later independent read confirms that a retry actually stuck.
    s->retry_sec = 0;
    s->next_limit_log = 0;
    return CHARGE_OK;
}

static charge_result_t stop_charging(io_connect_t tc, charger_t *s, double now, const char *reason) {
    int changed = !s->alarm || strcmp(s->alarm, reason);
    s->good_vbus_cnt = 0;
    s->window_deadline = 0;
    // Keep the native reader online even while 0x09 is in retry backoff.
    charge_result_t ap = ensure_ap_mode(tc, !s->ap_verified);
    int baseline;
    charge_result_t limits = s->eff_ma > MIN_MA || s->high_limit_possible
        ? verify_minimum(tc, s, now) : maintain_limits(tc, s, now, &baseline);
    int verified = ap == CHARGE_OK && limits == CHARGE_OK;
    if (changed || verified != s->stop_verified || (ap == CHARGE_OK) != s->ap_verified) {
        char msg[200];
        snprintf(msg, sizeof(msg), "SN2400 ALARM: %s, %s, 500mA limit %s", reason,
                 ap == CHARGE_OK ? "charge stop verified (0x1D mode=0x06 0x0E=0x00)" :
                                   "charge stop UNVERIFIED (0x1D/0x0E)",
                 limits == CHARGE_OK ? "verified" : "UNVERIFIED");
        diag_log(msg);
    }
    s->alarm = reason;
    s->ap_verified = ap == CHARGE_OK;
    s->stop_verified = verified;
    if (ap == CHARGE_IO_ERROR) return ap;
    return limits != CHARGE_OK ? limits : ap;
}

// A window ends only on a new accepted snapshot or its monotonic deadline.
// Keep window_start_ut until charge resumes, even if an alarm interrupted it.
static charge_result_t service_hdq(io_connect_t tc, charger_t *s, double now, int *resumed) {
    int64_t ut = s->last_native_ut;
    double age = difftime(time(NULL), (time_t)ut);
    if (s->window_deadline) {
        if (ut <= s->window_start_ut && now < s->window_deadline)
            return ensure_ap_mode(tc, 0);
        diag_log(ut > s->window_start_ut ? "HDQ: native UpdateTime advanced, resuming charge" :
                                         "HDQ: native sync timed out, resuming charge");
    } else if (!s->window_start_ut && now >= s->earliest_sync &&
               (now >= s->next_hdq_sync || age >= HDQ_SYNC_SEC)) {
        charge_result_t result = ensure_ap_mode(tc, 1);
        if (result != CHARGE_OK) return result;
        s->window_start_ut = ut;
        s->window_deadline = now + (age > 90 ? HDQ_LATE_WINDOW_SEC : HDQ_WINDOW_SEC);
        diag_log("HDQ: native sync window, 0x1D mode=0x06 0x0E=0x00");
        return CHARGE_OK;
    } else if (!s->window_start_ut) {
        uint8_t mode;
        if (hdq_mode(tc, &mode)) return CHARGE_IO_ERROR;
        if (!(mode & 0x06)) return CHARGE_OK;
    }
    charge_result_t result = hdq_enable_charging(tc);
    if (result == CHARGE_OK) {
        if (s->window_start_ut) s->earliest_sync = now + HDQ_MIN_CHARGE_SEC;
        s->window_start_ut = 0;
        s->window_deadline = 0;
        *resumed = 1;
    }
    return result;
}

static void log_charge(io_connect_t tc, int vreg) {
    uint8_t current, mode, status;
    if (r8(tc, 0x0e, &current) || r8(tc, 0x1d, &mode) || r8(tc, 0x07, &status) ||
        current == 0xff || mode == 0xff || status == 0xff) {
        diag_log("SN2400: charge diagnostics unavailable");
        return;
    }
    char msg[144];
    snprintf(msg, sizeof(msg), "SN2400: 0x0E=%dmA 0x0F=%dmV 0x1D=0x%02x 0x07=0x%02x active=%d",
             current * 10, 3000 + vreg * 10, mode, status, status & 1);
    diag_log(msg);
}

static charge_result_t poll_charger(io_connect_t tc, charger_t *s, int max_ma, double now) {
    int previous = s->last_ext;
    int ok = read_cable(tc, s, now);
    if (s->last_ext < 0) {
        charge_result_t ap = ensure_ap_mode(tc, previous == 1);
        if (s->high_limit_possible) {
            s->next_ramp = now + RAMP_COOLDOWN_SEC;
            charge_result_t fallback = verify_minimum(tc, s, now);
            if (!ok || fallback == CHARGE_IO_ERROR) return CHARGE_IO_ERROR;
            if (ap == CHARGE_OK) return fallback;
        }
        return ok ? ap : CHARGE_IO_ERROR;
    }
    if (!sync_external(s, now, previous >= 0 && previous != s->last_ext)) max_ma = MIN_MA;
    if (s->last_ext == 0) return ensure_ap_mode(tc, previous != 0);

    if (s->vbus_mv < DROOP_MV || s->battery.reason > 0) {
        if (now >= s->next_ramp) {
            char msg[128];
            snprintf(msg, sizeof(msg), "SN2400: ramp paused %ds VBUS=%dmV NotChargingReason=%d",
                     RAMP_COOLDOWN_SEC, s->vbus_mv, s->battery.reason);
            diag_log(msg);
        }
        s->next_ramp = now + RAMP_COOLDOWN_SEC;
    }
    uint8_t vreg = 0;
    int io_error = r8(tc, 0x0f, &vreg) != 0;
    uint64_t pressure = read_thermal_pressure_level();
    const char *stop = safety_alarm(s, io_error ? -1 : vreg, pressure);
    if (!stop && (s->battery.full == 1 || s->battery.soc >= 100)) stop = "battery full";
    if (g_stop) stop = "shutdown";
    if (stop) {
        charge_result_t result = stop_charging(tc, s, now, stop);
        return io_error ? CHARGE_IO_ERROR : result;
    }
    s->alarm = NULL;
    s->ap_verified = s->stop_verified = 0;
    int baseline, resumed = 0;
    charge_result_t result = maintain_limits(tc, s, now, &baseline);
    if (result == CHARGE_OK) result = ensure_control(tc);
    if (result != CHARGE_OK) {
        s->good_vbus_cnt = 0;
        if (ensure_ap_mode(tc, 0) == CHARGE_IO_ERROR) result = CHARGE_IO_ERROR;
        if (s->eff_ma > MIN_MA && verify_minimum(tc, s, now) == CHARGE_IO_ERROR)
            return CHARGE_IO_ERROR;
        return result;
    }
    result = service_hdq(tc, s, now, &resumed);
    if (result != CHARGE_OK) {
        s->good_vbus_cnt = 0;
        if (s->eff_ma > MIN_MA && verify_minimum(tc, s, now) == CHARGE_IO_ERROR)
            return CHARGE_IO_ERROR;
        return result;
    }
    if (resumed) {
        // The BMU can change VREG immediately on acquiring the bus.
        io_error = r8(tc, 0x0f, &vreg) != 0;
        stop = safety_alarm(s, io_error ? -1 : vreg, pressure);
        if (stop) {
            result = stop_charging(tc, s, now, stop);
            return io_error ? CHARGE_IO_ERROR : result;
        }
    }
    if (!s->window_deadline && (resumed || now >= s->next_charge_log)) {
        log_charge(tc, vreg);
        s->next_charge_log = now + 30;
    }
    // Attach and AP-window ADC samples are unloaded. Still honor all
    // downward adjustments, but require two loaded samples for each rise.
    if ((baseline || resumed || s->window_deadline) && max_ma > s->eff_ma) max_ma = s->eff_ma;
    int target = target_current(s, max_ma, pressure, now);
    if (target == s->eff_ma) return CHARGE_OK;
    if (target == MIN_MA) return verify_minimum(tc, s, now);
    s->next_charge_log = 0;
    s->high_limit_possible = 1;
    result = check_limits(tc, s, target, 1, now);
    if (result == CHARGE_OK) {
        s->eff_ma = target;
        return CHARGE_OK;
    }
    charge_result_t fallback = verify_minimum(tc, s, now);
    return fallback == CHARGE_IO_ERROR ? fallback : result;
}

#define CHARGER_CAP "/usr/local/share/yigitzra1n/.charger_cap_500"

static int charge_budget(void) {
    // .charger_full_1000 is now redundant and cannot override a lower cap.
    struct stat st;
    if (lstat(CHARGER_CAP, &st) != 0) return errno == ENOENT ? MAX_MA : MIN_MA;
    return S_ISREG(st.st_mode) && st.st_uid == 0 ? MIN_MA : MAX_MA;
}

typedef struct {
    io_connect_t tc;
    int io_errors, backoff_sec;
    double next_reset, next_open;
} tigris_t;

static int tigris_backoff(tigris_t *t) {
    int delay = t->backoff_sec ? 2 * t->backoff_sec : 10;
    t->backoff_sec = delay > 60 ? 60 : delay;
    return t->backoff_sec;
}

static void open_tigris(tigris_t *t) {
    io_service_t tig = p_get(0, p_name("tigris"));
    if (tig) {
        if (p_open(tig, mach_task_self(), 0, &t->tc) != 0) t->tc = 0;
        p_rel(tig);
    }
}

static int service_tigris(tigris_t *t, charger_t *s, int max_ma) {
    double now = monotonic_sec();
    monitor_battery(s, now);
    if (!t->tc) {
        if (now >= 0 && now < t->next_open) return 0;
        open_tigris(t);
        if (!t->tc) {
            t->next_open = now + tigris_backoff(t);
            return 0;
        }
        diag_log("Tigris: connected");
    }

    charge_result_t result = poll_charger(t->tc, s, max_ma, now);
    if (result == CHARGE_OK) {
        t->io_errors = 0;
        if (now >= t->next_reset) t->backoff_sec = 0;
        return 1;
    }
    if (result != CHARGE_IO_ERROR) {
        // Working transport, unverified programming. Keep polling and
        // enforcing 500 mA without cycling the connection.
        t->io_errors = 0;
        return 0;
    }
    s->good_vbus_cnt = 0;
    if (s->last_ext == 1) s->verify_min = 1;
    // Keep using the handle during cooldown so limit checks never wait
    // for a reconnect timer. After close, try opening on the next tick.
    if (t->io_errors < 3) t->io_errors++;
    if (t->io_errors == 3 && now >= t->next_reset) {
        int delay = tigris_backoff(t);
        char msg[128];
        snprintf(msg, sizeof(msg), "Tigris: >=3 consecutive I/O failures, reopening; cooldown=%ds, cable state retained", delay);
        diag_log(msg);
        p_close(t->tc);
        t->tc = 0;
        t->io_errors = 0;
        t->next_reset = now + delay;
    }
    return 0;
}


typedef struct {
    int aop_clock_only, allow_deep_sleep, max_ma, native_charger;
} options_t;

static options_t parse_options(int argc, char **argv) {
    options_t o = { .max_ma = MAX_MA };
    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--aop-clock-only")) o.aop_clock_only = 1;
        else if (!strcmp(argv[i], "--allow-deep-sleep")) o.allow_deep_sleep = 1;
        else {
            char *end;
            long cap = strtol(argv[i], &end, 10);
            int step = end != argv[i] && !*end ? current_step(cap) : MIN_MA;
            if (step < o.max_ma) o.max_ma = step;
        }
    }
    if (o.aop_clock_only || charge_budget() == MIN_MA) o.max_ma = MIN_MA;
    return o;
}

// Recheck before polling and shutdown in case registration lagged launchd.
// Once native ownership is observed, never reclaim Tigris on a wake gap.
static void check_native_charger(options_t *o, tigris_t *t, sleep_policy_t *power) {
    if (o->native_charger) return;
    void *match = p_match("AppleSN2400Charger");
    if (match) {
        io_service_t service = p_get(0, match); // consumes the matching dictionary
        if (!service) return;
        p_rel(service);
        diag_log("AppleSN2400Charger registered, using --aop-clock-only --allow-deep-sleep");
    } else {
        diag_log("Charger matching unavailable, using --aop-clock-only --allow-deep-sleep");
    }
    o->native_charger = 1;
    o->aop_clock_only = 1;
    o->allow_deep_sleep = 1;
    power->next_check = 0;
    if (t->tc) {
        p_close(t->tc);
        t->tc = 0;
    }
}

static double s2r_sleep_sec(void) {
    mach_timebase_info_data_t tb;
    if (mach_timebase_info(&tb) != KERN_SUCCESS || !tb.denom || !tb.numer) return -1;
    // Discard samples interrupted by scheduling between the two clocks.
    for (int i = 0; i < 3; i++) {
        uint64_t before = mach_absolute_time();
        uint64_t continuous = mach_continuous_time();
        uint64_t after = mach_absolute_time();
        if (after < before || (double)(after - before) * tb.numer > 1e6 * tb.denom) continue;
        uint64_t absolute = before + (after - before) / 2;
        return continuous > absolute ? (double)(continuous - absolute) * tb.numer / tb.denom / 1e9 : 0;
    }
    return -1;
}

typedef struct {
    double sec, sleep_sec;
    time_t wall;
} power_clock_t;

static void recover_wake(tigris_t *t, charger_t *s, sleep_policy_t *power, double s2r_delta) {
    char msg[144];
    snprintf(msg, sizeof(msg), "Power: wake/time gap s2r_delta=%.3fs, refreshing policy and invalidating cached readings",
             s2r_delta);
    diag_log(msg);
    power->next_check = 0;
    if (t->tc) p_close(t->tc);
    *t = (tigris_t){0};
    *s = (charger_t){ .last_ext = -1, .eff_ma = MIN_MA,
                     .next_ramp = s->next_ramp, .high_limit_possible = s->high_limit_possible };
}

static void check_wake(power_clock_t *prev, double sec, time_t wall,
                       tigris_t *t, charger_t *s, sleep_policy_t *power) {
    double slept = s2r_sleep_sec();
    double delta = slept >= 0 && prev->sleep_sec >= 0 ? slept - prev->sleep_sec : 0;
    if (prev->sec >= 0 && sec >= 0) {
        // Subtract actual elapsed time so a long scheduling delay is harmless.
        double jump = difftime(wall, prev->wall) - (sec - prev->sec);
        if (delta >= 2.0 || sec < prev->sec || jump > 60 || jump < -60)
            recover_wake(t, s, power, delta);
    }
    if (slept >= 0) prev->sleep_sec = slept;
    prev->sec = sec;
    prev->wall = wall;
}

static unsigned service_power(options_t *o, sleep_policy_t *power, tigris_t *t, charger_t *s, double sec) {
    check_native_charger(o, t, power);
    if (sec < 0 || sec >= power->next_check) {
        update_sleep_policy(power, o->allow_deep_sleep || sleep_preference());
        power->next_check = sec + 6;
    }
    if (o->aop_clock_only) return 6;
    if (o->max_ma > MIN_MA && charge_budget() == MIN_MA) {
        o->max_ma = MIN_MA;
        diag_log("SN2400: current cap active, ceiling 500mA until restart");
    }
    int ok = service_tigris(t, s, o->max_ma);
    if (s->window_deadline) return 1;
    return ok && s->last_ext == 0 ? 10 : 2;
}

static void shutdown_charger(tigris_t *t, charger_t *s) {
    if (!t->tc) open_tigris(t);
    if (!t->tc) {
        diag_log("SN2400: shutdown charge stop UNVERIFIED, Tigris unavailable");
        return;
    }
    double now = monotonic_sec();
    // Do not trust the last tick's cable state across SIGTERM.
    s->next_adc = 0;
    read_cable(t->tc, s, now);
    if (s->last_ext == 1) {
        s->ap_verified = 0;
        s->verify_min = 1;
        s->next_retry = 0;
        stop_charging(t->tc, s, now, "shutdown");
    } else {
        if (ensure_ap_mode(t->tc, 1) != CHARGE_OK)
            diag_log("SN2400: shutdown AP handoff or 0x0E=0x00 UNVERIFIED");
        if (s->last_ext == 0) sync_external(s, now, 1);
        else if (s->high_limit_possible) verify_minimum(t->tc, s, now);
    }
    p_close(t->tc);
    t->tc = 0;
}

int main(int argc, char **argv) {
    options_t options = parse_options(argc, argv);

    signal(SIGTERM, on_sig);
    signal(SIGINT, on_sig);

    restore_boot_clock();
    char lifecycle[160];

    void *ik = dlopen("/System/Library/Frameworks/IOKit.framework/IOKit", RTLD_NOW);
    if (!ik) {
        diag_log("IOKit: dlopen failed");
        return 1;
    }
    p_match      = dlsym(ik, "IOServiceMatching");
    p_name       = dlsym(ik, "IOServiceNameMatching");
    p_get        = dlsym(ik, "IOServiceGetMatchingService");
    p_open       = dlsym(ik, "IOServiceOpen");
    p_sc         = dlsym(ik, "IOConnectCallScalarMethod");
    p_st         = dlsym(ik, "IOConnectCallStructMethod");
    p_setprops   = dlsym(ik, "IORegistryEntrySetCFProperties");
    p_getprops   = dlsym(ik, "IORegistryEntryCreateCFProperties");
    p_close      = dlsym(ik, "IOServiceClose");
    p_rel        = dlsym(ik, "IOObjectRelease");
    p_pm_create  = dlsym(ik, "IOPMAssertionCreateWithName");
    p_pm_release = dlsym(ik, "IOPMAssertionRelease");

    if (!p_match || !p_name || !p_get || !p_open || !p_sc || !p_st || !p_setprops || !p_getprops || !p_close || !p_rel) {
        diag_log("IOKit: required symbol missing");
        return 1;
    }
    if (!p_pm_create || !p_pm_release) diag_log("IOKit: sleep assertion API incomplete");

    sleep_policy_t power = {0};
    tigris_t tigris = {0};
    check_native_charger(&options, &tigris, &power);
    snprintf(lifecycle, sizeof(lifecycle), "sn2400_charger_daemon v11.5 starting (%s) pid=%d ppid=%d",
             options.aop_clock_only ? "aop-clock-only" : "native PMU telemetry",
             getpid(), getppid());
    diag_log(lifecycle);
    if (!options.aop_clock_only) {
        snprintf(lifecycle, sizeof(lifecycle), "SN2400: stepped charging, ceiling %dmA", options.max_ma);
        diag_log(lifecycle);
    }

    ensure_d2255_rails();
    int aop_ready = ensure_aop_firmware();
    charger_t charger = { .last_ext = -1, .eff_ma = MIN_MA };
    double next_aop = 0;
    power_clock_t previous = { .sec = -1, .sleep_sec = -1, .wall = time(NULL) };
    while (!g_stop) {
        double sec = monotonic_sec();
        time_t wall = time(NULL);
        if (clock_save_due(wall, previous.wall)) save_clock(wall);
        check_wake(&previous, sec, wall, &tigris, &charger, &power);
        unsigned delay = service_power(&options, &power, &tigris, &charger, sec);
        if (!aop_ready && !g_stop && (options.aop_clock_only || !charger.window_deadline) &&
            (sec < 0 || sec >= next_aop)) {
            ensure_d2255_rails();
            aop_ready = ensure_aop_firmware();
            next_aop = monotonic_sec() + (options.aop_clock_only ? 25 : 10);
        }
        if (!g_stop) sleep(delay);
    }

    check_native_charger(&options, &tigris, &power);
    if (!options.aop_clock_only) shutdown_charger(&tigris, &charger);
    save_clock(time(NULL));
    release_assertion(&power.idle);
    release_assertion(&power.system);
    snprintf(lifecycle, sizeof(lifecycle), "sn2400_charger_daemon stopping pid=%d signal=%d", getpid(), (int)g_stop);
    diag_log(lifecycle);
    return 0;
}

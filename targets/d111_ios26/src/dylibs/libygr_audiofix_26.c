#include <errno.h>
#include <mach-o/dyld.h>
#include <os/log.h>
#include <os/workgroup.h>
#include <stdatomic.h>
#include <stdint.h>
#include <string.h>
#include <unistd.h>

static os_log_t g_audio_log = NULL;
static int g_passthrough = 0;
static int g_debug = 0;
static _Atomic uint64_t g_einval_start = 0;
static _Atomic uint64_t g_einval_update = 0;
static _Atomic uint64_t g_einval_finish = 0;

static void audio_trace_einval(const char *op, _Atomic uint64_t *counter) {
    if (!g_debug || !g_audio_log) return;
    uint64_t n = atomic_fetch_add_explicit(counter, 1, memory_order_relaxed) + 1;
    if (n == 1 || (n % 500) == 0) {
        os_log_with_type(g_audio_log, OS_LOG_TYPE_DEFAULT,
                         "wg_einval op=%{public}s count=%llu passthrough=%d",
                         op, (unsigned long long)n, g_passthrough);
    }
}

static void on_audio_image_added(const struct mach_header *mh, intptr_t slide) {
    (void)slide;
    if (!g_audio_log || !mh) return;
    uint32_t cnt = _dyld_image_count();
    for (uint32_t i = 0; i < cnt; i++) {
        if (_dyld_get_image_header(i) != mh) continue;
        const char *name = _dyld_get_image_name(i);
        if (!name) break;
        if (strstr(name, "VirtualAudio") || strstr(name, "Bluetooth") ||
            strstr(name, "BTAudio") || strstr(name, "AudioDSP")) {
            os_log_with_type(g_audio_log, OS_LOG_TYPE_DEFAULT, "audio_image_loaded=%{public}s", name);
        }
        break;
    }
}

__attribute__((constructor))
static void ygr_audiofix_26_init(void) {
    g_passthrough = (access("/var/yigitzra1n/audiofix_passthrough", F_OK) == 0);
    g_debug = (access("/var/yigitzra1n/audiofix_debug", F_OK) == 0);
    g_audio_log = os_log_create("com.yigitzra1n.audiofix", "ios26");
    if (g_audio_log) {
        int va_exists = (access("/Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin/VirtualAudio", F_OK) == 0);
        os_log_with_type(g_audio_log, OS_LOG_TYPE_DEFAULT,
                         "init26 passthrough=%d debug=%d virtualaudio_present=%d",
                         g_passthrough, g_debug, va_exists);
    }
    _dyld_register_func_for_add_image(on_audio_image_added);
}

static int ygr_wg_start_26(os_workgroup_interval_t wg, uint64_t start, uint64_t deadline,
                           os_workgroup_interval_data_t _Nullable data) {
    int r = os_workgroup_interval_start(wg, start, deadline, data);
    if (r == EINVAL) {
        audio_trace_einval("start", &g_einval_start);
        return g_passthrough ? r : 0;
    }
    return r;
}

static int ygr_wg_update_26(os_workgroup_interval_t wg, uint64_t deadline,
                            os_workgroup_interval_data_t _Nullable data) {
    int r = os_workgroup_interval_update(wg, deadline, data);
    if (r == EINVAL) {
        audio_trace_einval("update", &g_einval_update);
        return g_passthrough ? r : 0;
    }
    return r;
}

static int ygr_wg_finish_26(os_workgroup_interval_t wg, os_workgroup_interval_data_t _Nullable data) {
    int r = os_workgroup_interval_finish(wg, data);
    if (r == EINVAL) {
        audio_trace_einval("finish", &g_einval_finish);
        return g_passthrough ? r : 0;
    }
    return r;
}

typedef struct {
    const void *replacement;
    const void *original;
} ygr_wg_interpose_t;

__attribute__((used, section("__DATA,__interpose")))
static const ygr_wg_interpose_t kWgInterposes26[] = {
    { (const void *)ygr_wg_start_26, (const void *)os_workgroup_interval_start },
    { (const void *)ygr_wg_update_26, (const void *)os_workgroup_interval_update },
    { (const void *)ygr_wg_finish_26, (const void *)os_workgroup_interval_finish },
};

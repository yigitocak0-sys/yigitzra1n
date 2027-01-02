#include <dispatch/dispatch.h>
#include <CoreFoundation/CoreFoundation.h>
#include <dlfcn.h>
#include <errno.h>
#include <mach-o/dyld.h>
#include <mach-o/loader.h>
#include <os/log.h>
#include <os/workgroup.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include <sys/sysctl.h>
#include <unistd.h>

static os_log_t g_audio_log = NULL;
static int g_passthrough = 0;
static int g_debug = 0;
static bool g_is_a10_iphone = false;
static _Atomic bool g_vp_patched = false;
static _Atomic uint64_t g_einval_start = 0;
static _Atomic uint64_t g_einval_update = 0;
static _Atomic uint64_t g_einval_finish = 0;

static void audio_trace_einval(const char *op, _Atomic uint64_t *counter) {
    if (!g_debug || !g_audio_log) return;
    uint64_t n = atomic_fetch_add_explicit(counter, 1, memory_order_relaxed) + 1;
    if (n == 1 || (n % 500) == 0) {
        os_log_with_type(g_audio_log, OS_LOG_TYPE_DEFAULT, "wg_einval op=%{public}s count=%llu passthrough=%d", op, (unsigned long long)n, g_passthrough);
    }
}

static bool addr_in_writable_seg(const struct mach_header_64 *mh, intptr_t slide, uintptr_t addr, size_t len) {
    const uint8_t *p = (const uint8_t *)(mh + 1);
    for (uint32_t i = 0; i < mh->ncmds; i++) {
        const struct load_command *lc = (const struct load_command *)p;
        if (lc->cmd == LC_SEGMENT_64) {
            const struct segment_command_64 *sg = (const struct segment_command_64 *)lc;
            if ((sg->initprot & VM_PROT_WRITE) &&
                (strncmp(sg->segname, "__DATA", 16) == 0 || strncmp(sg->segname, "__DATA_DIRTY", 16) == 0)) {
                uintptr_t lo = (uintptr_t)sg->vmaddr + (uintptr_t)slide;
                uintptr_t hi = lo + (uintptr_t)sg->vmsize;
                if (addr >= lo && addr + len <= hi) return true;
            }
        }
        p += lc->cmdsize;
    }
    return false;
}

static uintptr_t decode_adrp_off(const uint32_t *pc, uint32_t adrp, uint32_t ldr, unsigned scale) {
    int64_t imm = (((int64_t)((adrp >> 5) & 0x7ffffu)) << 2) | ((adrp >> 29) & 3u);
    if (imm & (1LL << 20)) imm -= (1LL << 21);
    uint64_t page = ((uint64_t)(uintptr_t)pc & ~0xfffULL) + ((uint64_t)imm << 12);
    uint64_t off = (uint64_t)((ldr >> 10) & 0xfffu) * scale;
    return (uintptr_t)(page + off);
}

static void try_patch_audiodsp_image(const struct mach_header *raw_mh, intptr_t slide) {
    if (!g_is_a10_iphone || !raw_mh || raw_mh->magic != MH_MAGIC_64) return;
    if (atomic_load_explicit(&g_vp_patched, memory_order_acquire)) return;
    if (access("/var/yigitzra1n/vpfix_off", F_OK) == 0) return;

    const struct mach_header_64 *mh = (const struct mach_header_64 *)raw_mh;
    const uint8_t *text_ptr = NULL;
    size_t text_len = 0;
    const uint8_t *p = (const uint8_t *)(mh + 1);
    for (uint32_t i = 0; i < mh->ncmds; i++) {
        const struct load_command *lc = (const struct load_command *)p;
        if (lc->cmd == LC_SEGMENT_64) {
            const struct segment_command_64 *sg = (const struct segment_command_64 *)lc;
            if (strncmp(sg->segname, "__TEXT", 16) == 0) {
                const struct section_64 *sc = (const struct section_64 *)(sg + 1);
                for (uint32_t s = 0; s < sg->nsects; s++) {
                    if (strncmp(sc[s].sectname, "__text", 16) == 0) {
                        text_ptr = (const uint8_t *)((uintptr_t)sc[s].addr + (uintptr_t)slide);
                        text_len = (size_t)sc[s].size;
                        break;
                    }
                }
            }
        }
        if (text_ptr) break;
        p += lc->cmdsize;
    }
    if (!text_ptr || text_len < 28) return;

    const uint32_t *w = (const uint32_t *)text_ptr;
    size_t total = text_len / 4;
    const uint32_t *hit = NULL;
    for (size_t i = 0; i + 7 <= total; i++) {
        if ((w[i]     & 0x9f00001fu) == 0x90000008u &&
            (w[i + 1] & 0xffc003ffu) == 0x39400109u &&
             w[i + 2] == 0x7100053fu &&
             w[i + 3] == 0x54000081u &&
            (w[i + 4] & 0x9f00001fu) == 0x90000008u &&
            (w[i + 5] & 0xffc003ffu) == 0xb9400100u &&
             w[i + 6] == 0xd65f03c0u) {
            if (hit) return;
            hit = &w[i];
        }
    }
    if (!hit) return;

    uintptr_t flag_addr = decode_adrp_off(hit, hit[0], hit[1], 1u);
    uintptr_t enum_addr = decode_adrp_off(hit + 4, hit[4], hit[5], 4u);
    if (!addr_in_writable_seg(mh, slide, flag_addr, 1) ||
        !addr_in_writable_seg(mh, slide, enum_addr, 4)) {
        return;
    }

    if (atomic_exchange_explicit(&g_vp_patched, true, memory_order_acq_rel)) return;

    *(volatile uint32_t *)enum_addr = 0x1au;
    __atomic_store_n((uint8_t *)flag_addr, (uint8_t)1u, __ATOMIC_RELEASE);

    dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
        int32_t v5 = 5;
        CFNumberRef num = CFNumberCreate(kCFAllocatorDefault, kCFNumberSInt32Type, &v5);
        if (num) {
            CFPreferencesSetAppValue(CFSTR("vp_force_version"), num, CFSTR("com.apple.coreaudio"));
            CFRelease(num);
        }
    });

    if (g_audio_log) {
        os_log_with_type(g_audio_log, OS_LOG_TYPE_DEFAULT,
                         "vp_d79_patched enum=0x1a vp_force_version=5");
    }
}

static void on_audio_image_added(const struct mach_header *mh, intptr_t slide) {
    if (!mh) return;
    uint32_t cnt = _dyld_image_count();
    for (uint32_t i = 0; i < cnt; i++) {
        if (_dyld_get_image_header(i) != mh) continue;
        const char *name = _dyld_get_image_name(i);
        if (!name) break;
        if (strstr(name, "libAudioDSP.dylib")) {
            try_patch_audiodsp_image(mh, slide);
        }
        if (g_audio_log && (strstr(name, "VirtualAudio") || strstr(name, "Bluetooth") || strstr(name, "BTAudio") || strstr(name, "AudioDSP"))) {
            os_log_with_type(g_audio_log, OS_LOG_TYPE_DEFAULT, "audio_image_loaded=%{public}s", name);
        }
        break;
    }
}

__attribute__((constructor))
static void ygr_audiofix_init(void) {
    g_passthrough = (access("/var/yigitzra1n/audiofix_passthrough", F_OK) == 0);
    g_debug = (access("/var/yigitzra1n/audiofix_debug", F_OK) == 0);
    g_audio_log = os_log_create("com.yigitzra1n.audiofix", "routing");

    char hw[32] = {0};
    size_t sz = sizeof(hw);
    if (sysctlbyname("hw.model", hw, &sz, NULL, 0) == 0) {
        if (strcmp(hw, "D101AP") == 0 || strcmp(hw, "D111AP") == 0 ||
            strcmp(hw, "D10AP") == 0 || strcmp(hw, "D11AP") == 0) {
            g_is_a10_iphone = true;
        }
    }

    if (g_audio_log) {
        int va_exists = (access("/Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin/VirtualAudio", F_OK) == 0);
        os_log_with_type(g_audio_log, OS_LOG_TYPE_DEFAULT, "init passthrough=%d debug=%d a10=%d virtualaudio_present=%d", g_passthrough, g_debug, g_is_a10_iphone ? 1 : 0, va_exists);
    }

    _dyld_register_func_for_add_image(on_audio_image_added);
}

static int my_wg_start(os_workgroup_interval_t wg, uint64_t start, uint64_t deadline, os_workgroup_interval_data_t _Nullable data) {
    int r = os_workgroup_interval_start(wg, start, deadline, data);
    if (r == EINVAL) {
        audio_trace_einval("start", &g_einval_start);
        return g_passthrough ? r : 0;
    }
    return r;
}

static int my_wg_update(os_workgroup_interval_t wg, uint64_t deadline, os_workgroup_interval_data_t _Nullable data) {
    int r = os_workgroup_interval_update(wg, deadline, data);
    if (r == EINVAL) {
        audio_trace_einval("update", &g_einval_update);
        return g_passthrough ? r : 0;
    }
    return r;
}

static int my_wg_finish(os_workgroup_interval_t wg, os_workgroup_interval_data_t _Nullable data) {
    int r = os_workgroup_interval_finish(wg, data);
    if (r == EINVAL) {
        audio_trace_einval("finish", &g_einval_finish);
        return g_passthrough ? r : 0;
    }
    return r;
}

typedef struct { const void *replacement; const void *original; } Interpose;
__attribute__((used, section("__DATA,__interpose")))
static const Interpose kInterposes[] = {
    { (const void *)my_wg_start, (const void *)os_workgroup_interval_start },
    { (const void *)my_wg_update, (const void *)os_workgroup_interval_update },
    { (const void *)my_wg_finish, (const void *)os_workgroup_interval_finish },
};

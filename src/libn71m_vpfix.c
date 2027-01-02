#include <CoreFoundation/CoreFoundation.h>
#include <mach-o/dyld.h>
#include <mach-o/loader.h>
#include <dlfcn.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

static bool n71m_addr_in_seg(const struct mach_header_64 *mh, intptr_t slide,
                             const char *segname, uintptr_t addr, size_t len) {
    if (!mh || mh->magic != MH_MAGIC_64) return false;
    const uint8_t *p = (const uint8_t *)(mh + 1);
    for (uint32_t i = 0; i < mh->ncmds; i++) {
        const struct load_command *lc = (const struct load_command *)p;
        if (lc->cmd == LC_SEGMENT_64) {
            const struct segment_command_64 *sg = (const struct segment_command_64 *)lc;
            if (strncmp(sg->segname, segname, 16) == 0) {
                uintptr_t lo = (uintptr_t)sg->vmaddr + (uintptr_t)slide;
                uintptr_t hi = lo + (uintptr_t)sg->vmsize;
                if (addr >= lo && addr + len <= hi) return true;
            }
        }
        p += lc->cmdsize;
    }
    return false;
}

/*
 * VoiceProcessorV4 restoration for iPhone 6s (N71/N71m) & 6s Plus (N66/N66m)
 * on iOS 16.7.16 (20H392) mediaserverd:
 *   Apple removed N71 (0x6e) and N66 (0x6c) from libAudioDSP's GetFamilyTypeFromDevEnum,
 *   causing VoiceProcessor to fall back to Generic/VPV3 (0 dB gain, 1-mic, no AGC/AEC).
 *   Pre-populating libAudioDSP's writable __DATA_DIRTY device cache with d20 (0x0e,
 *   4-mic iPhone, family=1) and forcing vp_force_version=4 restores VoiceProcessorV4
 *   using the device's N71/N66 VPV4 tunings copied under d20-* filenames/names.
 */
__attribute__((constructor))
static void n71m_vp_init(void) {
    dlopen("/System/Library/Frameworks/AudioToolbox.framework/libAudioDSP.dylib", RTLD_NOW);

    uint32_t cnt = _dyld_image_count();
    for (uint32_t i = 0; i < cnt; i++) {
        const char *nm = _dyld_get_image_name(i);
        if (!nm || !strstr(nm, "libAudioDSP.dylib")) continue;

        const struct mach_header_64 *mh = (const struct mach_header_64 *)_dyld_get_image_header(i);
        intptr_t slide = _dyld_get_image_vmaddr_slide(i);

        uintptr_t fn_addr = (uintptr_t)0x1b016203cULL + (uintptr_t)slide;
        uintptr_t enum_addr = (uintptr_t)0x1e20b51d4ULL + (uintptr_t)slide;
        uintptr_t flag_addr = (uintptr_t)0x1e20b51d8ULL + (uintptr_t)slide;
        if (!n71m_addr_in_seg(mh, slide, "__TEXT", fn_addr, 24) ||
            !(n71m_addr_in_seg(mh, slide, "__DATA_DIRTY", enum_addr, 4) ||
              n71m_addr_in_seg(mh, slide, "__DATA", enum_addr, 4)) ||
            !(n71m_addr_in_seg(mh, slide, "__DATA_DIRTY", flag_addr, 1) ||
              n71m_addr_in_seg(mh, slide, "__DATA", flag_addr, 1))) {
            break;
        }

        const uint32_t *ins = (const uint32_t *)fn_addr;
        if (ins[4] == 0x7100053fU && ins[5] == 0x54000081U) {
            uint32_t *p_enum = (uint32_t *)enum_addr;
            uint8_t  *p_flag = (uint8_t  *)flag_addr;
            *p_enum = 0x0eU;
            __atomic_store_n(p_flag, (uint8_t)1U, __ATOMIC_RELEASE);

            int32_t v4 = 4;
            CFNumberRef num = CFNumberCreate(kCFAllocatorDefault, kCFNumberSInt32Type, &v4);
            if (num) {
                CFPreferencesSetAppValue(CFSTR("vp_force_version"), num, CFSTR("com.apple.coreaudio"));
                CFRelease(num);
            }
        }
        break;
    }
}

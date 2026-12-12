#include <CoreFoundation/CoreFoundation.h>
#include <mach-o/dyld.h>
#include <dlfcn.h>
#include <stdint.h>
#include <string.h>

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

        intptr_t slide = _dyld_get_image_vmaddr_slide(i);

        /* Verify GetDeviceEnum signature at 0x1b016204c (cmp w9, #1) & 0x1b0162050 (b.ne +0x10) */
        uintptr_t fn_addr = (uintptr_t)0x1b016203cULL + (uintptr_t)slide;
        const uint32_t *ins = (const uint32_t *)fn_addr;
        if (ins[4] == 0x7100053fU && ins[5] == 0x54000081U) {
            uint32_t *p_enum = (uint32_t *)((uintptr_t)0x1e20b51d4ULL + (uintptr_t)slide);
            uint8_t  *p_flag = (uint8_t  *)((uintptr_t)0x1e20b51d8ULL + (uintptr_t)slide);
            *p_enum = 0x0eU; /* d20: 4-mic iPhone, family=1 */
            *p_flag = 1U;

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

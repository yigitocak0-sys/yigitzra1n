#include <mach-o/dyld.h>
#include <mach-o/loader.h>
#include <mach/mach.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include <sys/sysctl.h>

#define YGR_AV_PROFILE_BYTES 0x1c0u

static const char kA10WideGroup[] = "D79-D101-D111-D10-D11";

static bool g_is_a10 = false;

static const uint8_t *locate_section(const struct mach_header_64 *mh, intptr_t slide,
                                     const char *seg, const char *sect, size_t *sz_out) {
    const uint8_t *p = (const uint8_t *)(mh + 1);
    for (uint32_t i = 0; i < mh->ncmds; i++) {
        const struct load_command *lc = (const struct load_command *)p;
        if (lc->cmd == LC_SEGMENT_64) {
            const struct segment_command_64 *sg = (const struct segment_command_64 *)lc;
            if (strncmp(sg->segname, seg, 16) == 0) {
                const struct section_64 *sc = (const struct section_64 *)(sg + 1);
                for (uint32_t j = 0; j < sg->nsects; j++) {
                    if (strncmp(sc[j].sectname, sect, 16) == 0) {
                        *sz_out = (size_t)sc[j].size;
                        return (const uint8_t *)(sc[j].addr + (uintptr_t)slide);
                    }
                }
            }
        }
        p += lc->cmdsize;
    }
    return NULL;
}

static const char *lookup_cstr(const uint8_t *pool, size_t pool_sz, const char *lit) {
    size_t need = strlen(lit) + 1;
    if (pool_sz < need) return NULL;
    for (size_t i = 0; i + need <= pool_sz; i++) {
        if ((i == 0 || pool[i - 1] == 0) && memcmp(pool + i, lit, need) == 0) {
            return (const char *)(pool + i);
        }
    }
    return NULL;
}

static bool unlock_pages(void *addr, size_t len) {
    uintptr_t lo = (uintptr_t)addr & ~(uintptr_t)0x3fff;
    uintptr_t hi = ((uintptr_t)addr + len + 0x3fff) & ~(uintptr_t)0x3fff;
    return vm_protect(mach_task_self(), (vm_address_t)lo, (vm_size_t)(hi - lo),
                      0, VM_PROT_READ | VM_PROT_WRITE | VM_PROT_COPY) == KERN_SUCCESS;
}

static void relock_pages(void *addr, size_t len) {
    uintptr_t lo = (uintptr_t)addr & ~(uintptr_t)0x3fff;
    uintptr_t hi = ((uintptr_t)addr + len + 0x3fff) & ~(uintptr_t)0x3fff;
    (void)vm_protect(mach_task_self(), (vm_address_t)lo, (vm_size_t)(hi - lo),
                     0, VM_PROT_READ);
}

static void apply_ios26_d79_profile(uintptr_t *entry, uint8_t *row) {
    /* iOS 26.7.5 AVFCapture / CMCapture D79 profile (0x1c0 bytes):
     * +0x140 = 240 (1080p slomo max fps -> 120 on A10)
     * +0x150 = 240 (720p slomo max fps -> 240 OK on A10)
     * +0x168/+0x170/+0x178 = 60 (4K60 -> 30 on A10)
     */
    if (*(int64_t *)(row + 0x140) != 240 || *(int64_t *)(row + 0x168) != 60) {
        /* Fallback: if iOS 18 layout (+0x110 == 240 && +0x140 == 60), handle cleanly too. */
        if (*(int64_t *)(row + 0x110) == 240 && *(int64_t *)(row + 0x140) == 60) {
            if (!unlock_pages(row, 0x190u) || !unlock_pages(entry, 16)) return;
            *(int64_t *)(row + 0x110) = 120;
            *(int64_t *)(row + 0x140) = 30;
            entry[0] = (uintptr_t)kA10WideGroup;
            relock_pages(row, 0x190u);
            relock_pages(entry, 16);
        }
        return;
    }
    if (!unlock_pages(row, YGR_AV_PROFILE_BYTES) || !unlock_pages(entry, 16)) return;
    *(int64_t *)(row + 0x140) = 120;
    *(int64_t *)(row + 0x168) = 30;
    *(int64_t *)(row + 0x170) = 30;
    if (*(int64_t *)(row + 0x178) == 60) {
        *(int64_t *)(row + 0x178) = 30;
    }
    entry[0] = (uintptr_t)kA10WideGroup;
    relock_pages(row, YGR_AV_PROFILE_BYTES);
    relock_pages(entry, 16);
}

static void on_avf_image(const struct mach_header *raw_mh, intptr_t slide) {
    if (!g_is_a10 || !raw_mh || raw_mh->magic != MH_MAGIC_64) return;
    const struct mach_header_64 *mh = (const struct mach_header_64 *)raw_mh;

    size_t cstr_sz = 0, const_sz = 0;
    const uint8_t *cstr = locate_section(mh, slide, "__TEXT", "__cstring", &cstr_sz);
    const uint8_t *cnst = locate_section(mh, slide, "__DATA_CONST", "__const", &const_sz);
    if (!cstr || !cnst || const_sz < YGR_AV_PROFILE_BYTES) return;
    const char *tag_wide = lookup_cstr(cstr, cstr_sz, "D79");
    if (!tag_wide) return;

    uintptr_t lo = (uintptr_t)cnst;
    uintptr_t hi = lo + const_sz;
    for (size_t off = 0; off + 16 <= const_sz; off += 8) {
        uintptr_t *entry = (uintptr_t *)(cnst + off);
        uintptr_t key_ptr = entry[0];
        uintptr_t val_ptr = entry[1];
        if (val_ptr < lo || val_ptr + YGR_AV_PROFILE_BYTES > hi) continue;
        if (key_ptr == (uintptr_t)tag_wide) {
            apply_ios26_d79_profile(entry, (uint8_t *)val_ptr);
        }
    }
}

__attribute__((constructor))
static void ygr_camera_26_bootstrap(void) {
    char hw[32] = {0};
    size_t sz = sizeof(hw);
    if (sysctlbyname("hw.model", hw, &sz, NULL, 0) != 0) return;
    if (strcmp(hw, "D111AP") == 0 || strcmp(hw, "D11AP") == 0 ||
        strcmp(hw, "D101AP") == 0 || strcmp(hw, "D10AP") == 0) {
        g_is_a10 = true;
    } else {
        return;
    }
    _dyld_register_func_for_add_image(on_avf_image);
}

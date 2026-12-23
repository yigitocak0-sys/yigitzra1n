#include <mach-o/dyld.h>
#include <mach-o/loader.h>
#include <mach/mach.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include <sys/sysctl.h>

#define YGR_AV_PROFILE_BYTES 0x190u

typedef struct {
    const char *donor_tag;
    const char *intel_group;
    const uint16_t *clear_flags;
    size_t clear_count;
    bool dual_only;
} ygr_cam_rule_t;

static const uint16_t kClearDualFlags[] = {
    0x0a, 0x19, 0x1c, 0x1d, 0x24, 0x25, 0x30, 0x34, 0x45, 0x47, 0x4c, 0x58, 0x59
};

static const uint16_t kClearWideFlags[] = {
    0x1c, 0x24, 0x25, 0x2c, 0x30, 0x34, 0x45, 0x46, 0x47, 0x58, 0x59
};

static const char kIntelWideGroup[] = "D79-D101-D111";
static const char kIntelDualGroup[] = "D321-D111";

static bool g_is_intel_a10 = false;
static bool g_has_telephoto = false;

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

static void apply_dual_profile(uintptr_t *entry, uint8_t *row) {
    for (size_t i = 0; i < sizeof(kClearDualFlags) / sizeof(kClearDualFlags[0]); i++) {
        if (row[kClearDualFlags[i]] != 1) return;
    }
    if (*(int64_t *)(row + 0xf0) != 60 || *(int64_t *)(row + 0x100) != 60 ||
        *(int64_t *)(row + 0x110) != 240 || *(int64_t *)(row + 0x140) != 60 ||
        *(int64_t *)(row + 0x158) != 52) {
        return;
    }
    if (!unlock_pages(row, YGR_AV_PROFILE_BYTES) || !unlock_pages(entry, 16)) return;
    for (size_t i = 0; i < sizeof(kClearDualFlags) / sizeof(kClearDualFlags[0]); i++) {
        row[kClearDualFlags[i]] = 0;
    }
    *(int64_t *)(row + 0xf0) = 30;
    *(int64_t *)(row + 0x100) = 30;
    *(int64_t *)(row + 0x110) = 120;
    *(int64_t *)(row + 0x140) = 30;
    *(int64_t *)(row + 0x158) = 56;
    entry[0] = (uintptr_t)kIntelDualGroup;
}

static void apply_wide_profile(uintptr_t *entry, uint8_t *row) {
    if (*(int64_t *)(row + 0x110) != 240 || *(int64_t *)(row + 0x140) != 60) return;
    if (!unlock_pages(row, YGR_AV_PROFILE_BYTES) || !unlock_pages(entry, 16)) return;
    for (size_t i = 0; i < sizeof(kClearWideFlags) / sizeof(kClearWideFlags[0]); i++) {
        row[kClearWideFlags[i]] = 0;
    }
    *(int64_t *)(row + 0x110) = 120;
    *(int64_t *)(row + 0x140) = 30;
    entry[0] = (uintptr_t)kIntelWideGroup;
}

static void on_avf_image(const struct mach_header *raw_mh, intptr_t slide) {
    if (!g_is_intel_a10 || !raw_mh || raw_mh->magic != MH_MAGIC_64) return;
    const struct mach_header_64 *mh = (const struct mach_header_64 *)raw_mh;

    size_t cstr_sz = 0, const_sz = 0;
    const uint8_t *cstr = locate_section(mh, slide, "__TEXT", "__cstring", &cstr_sz);
    const uint8_t *cnst = locate_section(mh, slide, "__DATA_CONST", "__const", &const_sz);
    if (!cstr || !cnst || const_sz < YGR_AV_PROFILE_BYTES) return;
    if (!lookup_cstr(cstr, cstr_sz, "J171-J172")) return;

    const char *tag_wide = lookup_cstr(cstr, cstr_sz, "D79");
    const char *tag_dual = g_has_telephoto ? lookup_cstr(cstr, cstr_sz, "D321") : NULL;
    if (!tag_wide && !tag_dual) return;

    uintptr_t lo = (uintptr_t)cnst;
    uintptr_t hi = lo + const_sz;
    for (size_t off = 0; off + 16 <= const_sz; off += 8) {
        uintptr_t *entry = (uintptr_t *)(cnst + off);
        uintptr_t key_ptr = entry[0];
        uintptr_t val_ptr = entry[1];
        if (val_ptr < lo || val_ptr + YGR_AV_PROFILE_BYTES > hi) continue;

        if (tag_dual && key_ptr == (uintptr_t)tag_dual) {
            apply_dual_profile(entry, (uint8_t *)val_ptr);
        } else if (tag_wide && key_ptr == (uintptr_t)tag_wide) {
            apply_wide_profile(entry, (uint8_t *)val_ptr);
        }
    }
}

__attribute__((constructor))
static void ygr_camera_bootstrap(void) {
    char hw[32] = {0};
    size_t sz = sizeof(hw);
    if (sysctlbyname("hw.model", hw, &sz, NULL, 0) != 0) return;
    if (strcmp(hw, "D111AP") == 0) {
        g_is_intel_a10 = true;
        g_has_telephoto = true;
    } else if (strcmp(hw, "D101AP") == 0) {
        g_is_intel_a10 = true;
        g_has_telephoto = false;
    } else {
        return;
    }
    _dyld_register_func_for_add_image(on_avf_image);
}

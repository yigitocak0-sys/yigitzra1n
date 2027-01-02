#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include <mach/mach.h>
#include <mach-o/dyld.h>
#include <mach-o/loader.h>

typedef struct {
    void *ptr;
    void *ctrl;
} shared_ptr_t;

uintptr_t g_create_internal = 0;

static bool bb_addr_in_seg(const struct mach_header_64 *mh, intptr_t slide,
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
 * Hybrid baseband capabilities patch for iPhone 6s (N71/N71m) & 6s Plus (N66/N66m)
 * Qualcomm Mav13 (MDM9635) running on iOS 16.7.16 (20H392) CommCenter:
 *   1. Construct the baseband capabilities object using D20 (iPhone 8, w1 = 5)
 *      so cellular voice & SMS fields (userDefaultVoice=1) are enabled.
 *   2. Restore Mav13 / J128 LTE bearer & hardware fields so mobile data (pdp_ip0)
 *      attaches and routes over LTE normally alongside voice & SMS.
 */
void patch_d20_v8(shared_ptr_t *sp);
void patch_d20_v8(shared_ptr_t *sp) {
    uint8_t *p = sp ? (uint8_t *)sp->ptr : NULL;
    if (!p) return;

    p[0x68]  = 1;
    p[0x10e] = 0;
    p[0x10f] = 0;
    p[0x120] = 0;
    *(uint32_t *)(p + 0x140) = 2;
    p[0x18b] = 1;
    p[0x1a8] = 0;
    p[0x1b0] = 1;
    p[0x1b4] = 0;
    *(uint32_t *)(p + 0x1d4) = 2;
    *(uint32_t *)(p + 0x1d8) = 2;
    *(uint32_t *)(p + 0x1dc) = 2;
    *(uint32_t *)(p + 0x1e0) = 2;
    p[0x1ee] = 0;
    p[0x1ef] = 1;
    p[0x1f0] = 1;
    *(uint32_t *)(p + 0x1f4) = 2;
    p[0x1f8] = 1;
    p[0x1fa] = 0;
}

extern void my_create_d20_j128(void);
__asm__(
    ".text\n"
    ".p2align 2\n"
    ".globl _my_create_d20_j128\n"
    "_my_create_d20_j128:\n"
    "stp x19, x20, [sp, #-0x20]!\n"
    "stp x29, x30, [sp, #0x10]\n"
    "add x29, sp, #0x10\n"
    "mov x19, x8\n"
    "mov x3, x2\n"
    "mov x2, x1\n"
    "mov w1, #5\n"
    "adrp x16, _g_create_internal@PAGE\n"
    "ldr x16, [x16, _g_create_internal@PAGEOFF]\n"
    "blr x16\n"
    "mov x0, x19\n"
    "bl _patch_d20_v8\n"
    "ldp x29, x30, [sp, #0x10]\n"
    "ldp x19, x20, [sp], #0x20\n"
    "ret\n"
);

__attribute__((constructor))
static void bbvoice_init(void) {
    uint32_t cnt = _dyld_image_count();
    const struct mach_header_64 *cc_mh = NULL;
    intptr_t cc_slide = 0;
    for (uint32_t i = 0; i < cnt; i++) {
        const struct mach_header *mh = _dyld_get_image_header(i);
        const char *nm = _dyld_get_image_name(i);
        if (mh && mh->magic == MH_MAGIC_64 && mh->filetype == MH_EXECUTE && nm && strstr(nm, "/CommCenter")) {
            cc_mh = (const struct mach_header_64 *)mh;
            cc_slide = _dyld_get_image_vmaddr_slide(i);
            break;
        }
    }
    if (!cc_mh) return;

    uintptr_t slot_addr = (uintptr_t)cc_mh + 0x15170f8ULL;
    if (!bb_addr_in_seg(cc_mh, cc_slide, "__DATA_CONST", slot_addr, sizeof(uintptr_t)) &&
        !bb_addr_in_seg(cc_mh, cc_slide, "__DATA", slot_addr, sizeof(uintptr_t))) {
        return;
    }

    uintptr_t *slot = (uintptr_t *)slot_addr;
    uintptr_t orig = *slot;
    if ((orig & 3ULL) != 0 || !bb_addr_in_seg(cc_mh, cc_slide, "__TEXT", orig, 20 * sizeof(uint32_t))) {
        return;
    }

    if (((const uint32_t *)orig)[0] == 0xa9bd57f6u &&
        ((const uint32_t *)orig)[18] == 0x14000001u) {
        g_create_internal = orig + 0x4c;
        uintptr_t page = (uintptr_t)slot & ~(uintptr_t)(vm_page_size - 1);
        if (vm_protect(mach_task_self(), (vm_address_t)page, vm_page_size, 0,
                       VM_PROT_READ | VM_PROT_WRITE | VM_PROT_COPY) == KERN_SUCCESS) {
            *slot = (uintptr_t)&my_create_d20_j128;
            (void)vm_protect(mach_task_self(), (vm_address_t)page, vm_page_size, 0, VM_PROT_READ);
        }
    }
}

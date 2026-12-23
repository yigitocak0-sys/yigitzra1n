#include <mach-o/dyld.h>
#include <mach-o/loader.h>
#include <mach/mach.h>
#include <stdint.h>
#include <string.h>

#define ROW_SIZE 0x190

static const uint8_t *find_section(const struct mach_header_64 *mh, intptr_t slide,
                                   const char *segname, const char *sectname, size_t *out_sz) {
    const uint8_t *p = (const uint8_t *)(mh + 1);
    for (uint32_t i = 0; i < mh->ncmds; i++) {
        const struct load_command *lc = (const struct load_command *)p;
        if (lc->cmd == LC_SEGMENT_64) {
            const struct segment_command_64 *sg = (const struct segment_command_64 *)lc;
            if (!strncmp(sg->segname, segname, 16)) {
                const struct section_64 *sc = (const struct section_64 *)(sg + 1);
                for (uint32_t j = 0; j < sg->nsects; j++) {
                    if (!strncmp(sc[j].sectname, sectname, 16)) {
                        *out_sz = (size_t)sc[j].size;
                        return (const uint8_t *)(sc[j].addr + (uintptr_t)slide);
                    }
                }
            }
        }
        p += lc->cmdsize;
    }
    return NULL;
}

static const char *find_cstr(const uint8_t *buf, size_t sz, const char *needle) {
    size_t n = strlen(needle) + 1;
    if (sz < n) return NULL;
    for (size_t i = 0; i + n <= sz; i++) {
        if ((i == 0 || buf[i - 1] == 0) && !memcmp(buf + i, needle, n)) {
            return (const char *)(buf + i);
        }
    }
    return NULL;
}

static int make_rw_copy(void *addr, size_t len) {
    uintptr_t page = (uintptr_t)addr & ~(uintptr_t)0x3fff;
    uintptr_t end  = ((uintptr_t)addr + len + 0x3fff) & ~(uintptr_t)0x3fff;
    return vm_protect(mach_task_self(), (vm_address_t)page, (vm_size_t)(end - page),
                      0, VM_PROT_READ | VM_PROT_WRITE | VM_PROT_COPY) == KERN_SUCCESS;
}

static const char kGroupD79[]  = "D79-D10-D101-D11-D111";
static const char kGroupD321[] = "D321-D11-D111";

static void patch_avfcapture(const struct mach_header *mh_raw, intptr_t slide) {
    if (!mh_raw || mh_raw->magic != MH_MAGIC_64) return;
    const struct mach_header_64 *mh = (const struct mach_header_64 *)mh_raw;

    size_t cstr_sz = 0, const_sz = 0;
    const uint8_t *cstr = find_section(mh, slide, "__TEXT", "__cstring", &cstr_sz);
    const uint8_t *cnst = find_section(mh, slide, "__DATA_CONST", "__const", &const_sz);
    if (!cstr || !cnst || const_sz < ROW_SIZE) return;

    if (!find_cstr(cstr, cstr_sz, "J171-J172")) return;
    const char *s_d79  = find_cstr(cstr, cstr_sz, "D79");
    const char *s_d321 = find_cstr(cstr, cstr_sz, "D321");
    if (!s_d79 && !s_d321) return;

    uintptr_t cnst_lo = (uintptr_t)cnst;
    uintptr_t cnst_hi = cnst_lo + const_sz;

    for (size_t off = 0; off + 16 <= const_sz; off += 8) {
        uintptr_t *pair = (uintptr_t *)(cnst + off);
        uintptr_t name_p = pair[0];
        uintptr_t row_p  = pair[1];
        if (row_p < cnst_lo || row_p + ROW_SIZE > cnst_hi) continue;

        if (s_d321 && name_p == (uintptr_t)s_d321) {
            uint8_t *row = (uint8_t *)row_p;
            static const uint16_t b_offs[] = {
                0x0a, 0x19, 0x1d, 0x4c, 0x1c, 0x24, 0x25, 0x30, 0x34, 0x45, 0x47, 0x58, 0x59
            };
            int ok = 1;
            for (size_t k = 0; k < sizeof(b_offs) / sizeof(b_offs[0]); k++) {
                if (row[b_offs[k]] != 1) { ok = 0; break; }
            }
            if (ok && *(int64_t *)(row + 0xf0) == 60 && *(int64_t *)(row + 0x100) == 60 &&
                *(int64_t *)(row + 0x110) == 240 && *(int64_t *)(row + 0x140) == 60 &&
                *(int64_t *)(row + 0x158) == 52) {
                if (make_rw_copy(row, ROW_SIZE) && make_rw_copy(pair, 16)) {
                    for (size_t k = 0; k < sizeof(b_offs) / sizeof(b_offs[0]); k++) row[b_offs[k]] = 0;
                    *(int64_t *)(row + 0xf0)  = 30;
                    *(int64_t *)(row + 0x100) = 30;
                    *(int64_t *)(row + 0x110) = 120;
                    *(int64_t *)(row + 0x140) = 30;
                    *(int64_t *)(row + 0x158) = 56;
                    pair[0] = (uintptr_t)kGroupD321;
                }
            }
        } else if (s_d79 && name_p == (uintptr_t)s_d79) {
            uint8_t *row = (uint8_t *)row_p;
            static const uint16_t b_offs[] = {
                0x1c, 0x24, 0x25, 0x2c, 0x30, 0x34, 0x45, 0x46, 0x47, 0x58, 0x59
            };
            if (*(int64_t *)(row + 0x110) == 240 && *(int64_t *)(row + 0x140) == 60) {
                if (make_rw_copy(row, ROW_SIZE) && make_rw_copy(pair, 16)) {
                    for (size_t k = 0; k < sizeof(b_offs) / sizeof(b_offs[0]); k++) row[b_offs[k]] = 0;
                    *(int64_t *)(row + 0x110) = 120;
                    *(int64_t *)(row + 0x140) = 30;
                    pair[0] = (uintptr_t)kGroupD79;
                }
            }
        }
    }
}

__attribute__((constructor))
static void ygr_camera_init(void) {
    _dyld_register_func_for_add_image(patch_avfcapture);
}

#ifndef YGR_MOBILEGESTALT_ARM64E_H
#define YGR_MOBILEGESTALT_ARM64E_H

/*
 * Dynamic arm64e capability patch for /usr/lib/libMobileGestalt.dylib in iOS 26 DSC.
 *
 * iOS 26 system apps, AppPlaceholders, app extensions, and App Store apps declare
 * UIRequiredDeviceCapabilities = [arm64e]. On A10 (T8010, hw.cpusubtype=1, FEAT_PAuth=0),
 * MobileInstallation rejects them with MismatchedCapabilities={arm64e=0} unless
 * libMobileGestalt's arm64e capability query returns true.
 *
 * Zero hardcoded addresses: resolves the CFConstantString for "arm64e" and its paired
 * obfuscated key "/ZdBovdn5DLfkQkSAuAskw" dynamically across mapped DSC subcaches,
 * locates the unique 3-instruction capability thunk, and patches it to:
 *   mov w0, #1   (0x52800020)
 *   ret          (0xD65F03C0)
 */

#include <stdint.h>
#include <stddef.h>
#include <string.h>

static const uint8_t *ygr_mg_va_ptr(DscFile *files, int nfiles, uint64_t va, size_t need) {
    for (int i = 0; i < nfiles; i++) {
        DscFile *df = &files[i];
        if (!df->buf || df->size < 0x100u) continue;
        if (memcmp(df->buf, "dyld_v1", 7) != 0) continue;
        uint32_t moff = rd_u32(df->buf + 0x10);
        uint32_t mcnt = rd_u32(df->buf + 0x14);
        for (uint32_t j = 0; j < mcnt && (size_t)moff + (size_t)(j + 1u) * 32u <= df->size; j++) {
            size_t me = (size_t)moff + (size_t)j * 32u;
            uint64_t addr = rd_u64(df->buf + me);
            uint64_t sz = rd_u64(df->buf + me + 8);
            uint64_t foff = rd_u64(df->buf + me + 16);
            if (va >= addr && va - addr + need <= sz && foff + (va - addr) + need <= df->size) {
                return df->buf + foff + (va - addr);
            }
        }
    }
    return NULL;
}

static uint64_t ygr_mg_decode_adrp_add(uint64_t pc, uint32_t w_adrp, uint32_t w_add, uint32_t reg) {
    if ((w_adrp & 0x9F00001Fu) != (0x90000000u | reg)) return 0;
    if ((w_add & 0xFFC003FFu) != (0x91000000u | (reg << 5) | reg)) return 0;
    uint32_t immlo = (w_adrp >> 29) & 3u;
    uint32_t immhi = (w_adrp >> 5) & 0x7FFFFu;
    int64_t imm = (int64_t)((immhi << 2) | immlo);
    if (imm & (1LL << 20)) imm -= (1LL << 21);
    uint64_t page = (pc & ~0xFFFULL) + (uint64_t)(imm << 12);
    uint64_t add_imm = (uint64_t)((w_add >> 10) & 0xFFFu);
    return page + add_imm;
}

static int ygr_mg_cfstr_eq(DscFile *files, int nfiles, uint64_t region_base,
                           uint64_t cf_va, const char *lit, size_t lit_len) {
    const uint8_t *cf = ygr_mg_va_ptr(files, nfiles, cf_va, 32u);
    if (!cf) return 0;
    uint64_t flags = rd_u64(cf + 8);
    uint64_t ptr = rd_u64(cf + 16);
    uint64_t slen = rd_u64(cf + 24);
    if ((flags & 0xFFu) != 0xC8u || slen != (uint64_t)lit_len) return 0;
    uint64_t cstr_va = ptr;
    if (cstr_va >= 0x200000000ULL) {
        cstr_va = region_base + (ptr & 0xFFFFFFFFULL);
    }
    const uint8_t *cs = ygr_mg_va_ptr(files, nfiles, cstr_va, lit_len + 1u);
    if (!cs) return 0;
    return memcmp(cs, lit, lit_len + 1u) == 0;
}

static int ygr_patch_mobilegestalt_arm64e(DscFile *files, int nfiles, DscFile *f,
                                          uint64_t text_vm, size_t text_off, size_t text_len,
                                          int verify_only) {
    static const char kArm64e[] = "arm64e";
    static const char kArm64eKey[] = "/ZdBovdn5DLfkQkSAuAskw";
    if (!text_off || text_len < 32u || text_off + text_len > f->size) return 1;

    uint64_t region_base = 0x180000000ULL;
    for (int i = 0; i < nfiles; i++) {
        if (files[i].buf && files[i].size >= 0x138u && memcmp(files[i].buf, "dyld_v1", 7) == 0) {
            uint64_t rb = rd_u64(files[i].buf + 0x130);
            if (rb >= 0x100000000ULL && rb < 0x400000000ULL) {
                region_base = rb;
                break;
            }
        }
    }

    int matches = 0;
    size_t match_off = 0;
    int already_patched = 0;

    for (size_t rel = 0; rel + 28u <= text_len; rel += 4u) {
        size_t off = text_off + rel;
        uint64_t pc = text_vm + (uint64_t)rel;
        uint32_t w_next0 = rd_u32(f->buf + off + 0x14u);
        uint32_t w_next1 = rd_u32(f->buf + off + 0x18u);
        uint64_t key_va = ygr_mg_decode_adrp_add(pc + 0x14u, w_next0, w_next1, 1u);
        if (!key_va) continue;
        if (!ygr_mg_cfstr_eq(files, nfiles, region_base, key_va, kArm64eKey, sizeof(kArm64eKey) - 1u)) {
            continue;
        }
        uint32_t w0 = rd_u32(f->buf + off);
        uint32_t w1 = rd_u32(f->buf + off + 4u);
        uint32_t w2 = rd_u32(f->buf + off + 8u);
        if ((w2 & 0xFC000000u) != 0x14000000u) continue; /* tail-call B */

        if (w0 == 0x52800020u && w1 == 0xD65F03C0u) {
            matches++;
            match_off = off;
            already_patched = 1;
        } else {
            uint64_t cap_va = ygr_mg_decode_adrp_add(pc, w0, w1, 0u);
            if (cap_va && ygr_mg_cfstr_eq(files, nfiles, region_base, cap_va, kArm64e, sizeof(kArm64e) - 1u)) {
                matches++;
                match_off = off;
                already_patched = 0;
            }
        }
    }

    if (matches != 1) return 1;
    if (verify_only) return already_patched ? 0 : 1;
    if (!already_patched) {
        write_u32_tracked(f, match_off, 0x52800020u);      /* mov w0, #1 */
        write_u32_tracked(f, match_off + 4u, 0xD65F03C0u); /* ret */
    }
    return 0;
}

#endif /* YGR_MOBILEGESTALT_ARM64E_H */

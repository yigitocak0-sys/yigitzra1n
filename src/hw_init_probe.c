#include <stdint.h>
#include <stddef.h>
#include "bootlogo_data.h"

struct pongo_boot_video {
    uint64_t v_baseAddr;
    uint64_t v_display;
    uint64_t v_rowBytes;
    uint64_t v_width;
    uint64_t v_height;
    uint64_t v_depth;
};

struct pongo_boot_args {
    uint16_t Revision;
    uint16_t Version;
    uint32_t _pad;
    uint64_t virtBase;
    uint64_t physBase;
    uint64_t memSize;
    uint64_t topOfKernelData;
    struct pongo_boot_video Video;
};

extern uint64_t gIOBase;
extern uint32_t *gFramebuffer;
extern uint32_t gWidth;
extern uint32_t gHeight;
extern uint32_t gRowPixels;
extern struct pongo_boot_args *gBootArgs;
extern void cache_clean_and_invalidate(void *address, size_t size);
extern void spin(uint32_t usec);
extern int printf(const char *fmt, ...);
extern void command_register(const char *name, const char *desc, void (*cb)(const char *cmd, char *args));
extern void *xnu_header(void);
extern void *xnu_pf_get_kext_header(void *kheader, const char *kext_bundle_id);
extern void free(void *ptr);
extern void *dt_get_prop(const char *device, const char *prop, size_t *size) __asm__("_dt_get_prop$64");

typedef struct {
    uint64_t va;
    uint64_t size;
    uint8_t *cacheable_base;
    uint8_t *device_base;
} xnu_pf_range_t;

extern xnu_pf_range_t *xnu_pf_section(void *header, const char *segment, const char *section);

struct pongo_exports {
    const char *name;
    void *value;
};

char *module_name = "yigitzra1n_hwinit";
struct pongo_exports exported_symbols[1];

#define I2C0_OFF        0x0a110000ULL
#define PMGR_I2C0_OFF   0x0e080198ULL

#define REG_MTXFIFO     0x00
#define REG_MRXFIFO     0x04
#define REG_XFSTA       0x0c
#define REG_SMSTA       0x14
#define REG_IMASK       0x18
#define REG_CTL         0x1c
#define REG_REV         0x28

#define MTXFIFO_START   (1u << 8)
#define MTXFIFO_STOP    (1u << 9)
#define MTXFIFO_READ    (1u << 10)
#define MRXFIFO_EMPTY   (1u << 8)

#define SMSTA_XIP       (1u << 28)
#define SMSTA_XEN       (1u << 27)
#define SMSTA_MTO       (1u << 23)
#define SMSTA_MTA       (1u << 22)
#define SMSTA_MTN       (1u << 21)
#define SMSTA_TOM       (1u << 6)

#define CTL_EN          (1u << 11)
#define CTL_MRR         (1u << 10)
#define CTL_MTR         (1u << 9)
#define CTL_UJM         (1u << 8)
#define CTL_CLK_M       0xffu

#define CHESTNUT_ADDR   0x27u
#define CHESTNUT_REG05  0x05u

#define D2255_ADDR                   0x74u
#define D2255_BT_REG                 0x0910u
#define D2255_WLAN_REG               0x0914u
#define D2255_CAM_AVDD_LDO_CTRL_REG  0x0311u
#define D2255_CAM0_LDO_CTRL_REG      0x0306u

static inline uint32_t mmio_read32(uint64_t addr) {
    uint32_t v = *(volatile uint32_t *)addr;
    __asm__ volatile("dmb ld" ::: "memory");
    return v;
}

static inline void mmio_write32(uint64_t addr, uint32_t val) {
    __asm__ volatile("dmb st" ::: "memory");
    *(volatile uint32_t *)addr = val;
    __asm__ volatile("dmb sy" ::: "memory");
}

static int i2c_ensure_clock(uint64_t pmgr_off, const char *tag) {
    uint64_t ps = gIOBase + pmgr_off;
    uint32_t before = mmio_read32(ps);
    if ((before & 0xfu) != 0xfu || ((before >> 4) & 0xfu) != 0xfu) {
        mmio_write32(ps, (before & ~0xfu) | 0xfu);
        for (int i = 0; i < 1000; i++) {
            uint32_t cur = mmio_read32(ps);
            if ((cur & 0xfu) == ((cur >> 4) & 0xfu)) {
                printf("[HWINIT] PMGR %s clock gated ON: 0x%08x -> 0x%08x\n", tag, before, cur);
                return 0;
            }
            spin(100);
        }
        printf("[HWINIT] PMGR %s clock timeout: 0x%08x\n", tag, mmio_read32(ps));
        return -1;
    }
    return 0;
}

static void i2c0_reset(uint64_t base, uint32_t rev, uint32_t clk_div) {
    uint32_t val = CTL_MTR | CTL_MRR | CTL_UJM | (clk_div & CTL_CLK_M);
    if (rev >= 6) val |= CTL_EN;
    mmio_write32(base + REG_CTL, val);
    mmio_write32(base + REG_IMASK, 0);
    mmio_write32(base + REG_SMSTA, 0xffffffffu);
    spin(500);
}

static int i2c0_wait_xen(uint64_t base, uint32_t *out_sta) {
    uint32_t sta = 0;
    for (int i = 0; i < 100; i++) {
        sta = mmio_read32(base + REG_SMSTA);
        if (sta & SMSTA_XEN) {
            *out_sta = sta;
            mmio_write32(base + REG_SMSTA, SMSTA_XEN);
            if (sta & (SMSTA_TOM | SMSTA_MTO | SMSTA_XIP | SMSTA_MTA | SMSTA_MTN)) {
                return -2;
            }
            return 0;
        }
        spin(1000);
    }
    *out_sta = sta;
    return -1;
}

static int i2c0_read_reg8(uint64_t base, uint32_t rev, uint32_t clk_div, uint8_t addr7, uint8_t reg, uint8_t *out_val) {
    uint32_t sta = 0;
    i2c0_reset(base, rev, clk_div);
    mmio_write32(base + REG_MTXFIFO, MTXFIFO_START | ((uint32_t)addr7 << 1));
    mmio_write32(base + REG_MTXFIFO, (uint32_t)reg);
    mmio_write32(base + REG_MTXFIFO, MTXFIFO_START | ((uint32_t)addr7 << 1) | 1u);
    mmio_write32(base + REG_MTXFIFO, MTXFIFO_READ | MTXFIFO_STOP | 1u);

    int rc = i2c0_wait_xen(base, &sta);
    if (rc != 0) {
        printf("[HWINIT] read8(0x%02x, 0x%02x) err=%d smsta=0x%08x\n", addr7, reg, rc, sta);
        i2c0_reset(base, rev, clk_div);
        return rc;
    }
    uint32_t rd = mmio_read32(base + REG_MRXFIFO);
    if (rd & MRXFIFO_EMPTY) {
        printf("[HWINIT] read8 RX empty rd=0x%08x\n", rd);
        return -3;
    }
    *out_val = (uint8_t)(rd & 0xffu);
    return 0;
}

static int i2c0_write_reg8(uint64_t base, uint32_t rev, uint32_t clk_div, uint8_t addr7, uint8_t reg, uint8_t val) {
    uint32_t sta = 0;
    i2c0_reset(base, rev, clk_div);
    mmio_write32(base + REG_MTXFIFO, MTXFIFO_START | ((uint32_t)addr7 << 1));
    mmio_write32(base + REG_MTXFIFO, (uint32_t)reg);
    mmio_write32(base + REG_MTXFIFO, MTXFIFO_STOP | (uint32_t)val);

    int rc = i2c0_wait_xen(base, &sta);
    if (rc != 0) {
        printf("[HWINIT] write8(0x%02x, 0x%02x, 0x%02x) err=%d smsta=0x%08x\n", addr7, reg, val, rc, sta);
        i2c0_reset(base, rev, clk_div);
        return rc;
    }
    return 0;
}

static int i2c0_read_reg16be(uint64_t base, uint32_t rev, uint32_t clk_div, uint8_t addr7, uint16_t reg16, uint8_t *out_val) {
    uint32_t sta = 0;
    i2c0_reset(base, rev, clk_div);
    mmio_write32(base + REG_MTXFIFO, MTXFIFO_START | ((uint32_t)addr7 << 1));
    mmio_write32(base + REG_MTXFIFO, (uint32_t)((reg16 >> 8) & 0xffu));
    mmio_write32(base + REG_MTXFIFO, (uint32_t)(reg16 & 0xffu));
    mmio_write32(base + REG_MTXFIFO, MTXFIFO_START | ((uint32_t)addr7 << 1) | 1u);
    mmio_write32(base + REG_MTXFIFO, MTXFIFO_READ | MTXFIFO_STOP | 1u);

    int rc = i2c0_wait_xen(base, &sta);
    if (rc != 0) {
        printf("[HWINIT] read16be(0x%02x, 0x%04x) err=%d smsta=0x%08x\n", addr7, reg16, rc, sta);
        i2c0_reset(base, rev, clk_div);
        return rc;
    }
    uint32_t rd = mmio_read32(base + REG_MRXFIFO);
    if (rd & MRXFIFO_EMPTY) {
        printf("[HWINIT] read16be RX empty rd=0x%08x\n", rd);
        return -3;
    }
    *out_val = (uint8_t)(rd & 0xffu);
    return 0;
}

static int i2c0_write_reg16be(uint64_t base, uint32_t rev, uint32_t clk_div, uint8_t addr7, uint16_t reg16, uint8_t val) {
    uint32_t sta = 0;
    i2c0_reset(base, rev, clk_div);
    mmio_write32(base + REG_MTXFIFO, MTXFIFO_START | ((uint32_t)addr7 << 1));
    mmio_write32(base + REG_MTXFIFO, (uint32_t)((reg16 >> 8) & 0xffu));
    mmio_write32(base + REG_MTXFIFO, (uint32_t)(reg16 & 0xffu));
    mmio_write32(base + REG_MTXFIFO, MTXFIFO_STOP | (uint32_t)val);

    int rc = i2c0_wait_xen(base, &sta);
    if (rc != 0) {
        printf("[HWINIT] write16be(0x%02x, 0x%04x, 0x%02x) err=%d smsta=0x%08x\n", addr7, reg16, val, rc, sta);
        i2c0_reset(base, rev, clk_div);
        return rc;
    }
    return 0;
}

static void hwinit_op(int do_enable) {
    uint64_t base = gIOBase + I2C0_OFF;
    if (i2c_ensure_clock(PMGR_I2C0_OFF, "I2C0") != 0) return;

    uint32_t rev = mmio_read32(base + REG_REV);
    uint32_t ctl = mmio_read32(base + REG_CTL);
    uint32_t clk_div = ctl & CTL_CLK_M;
    if (clk_div == 0) clk_div = 0x04;
    printf("[HWINIT] i2c0=0x%llx REV=0x%x CTL=0x%08x clk_div=0x%02x\n",
           (unsigned long long)base, rev, ctl, clk_div);

    uint8_t ch_old = 0;
    if (i2c0_read_reg8(base, rev, clk_div, CHESTNUT_ADDR, CHESTNUT_REG05, &ch_old) == 0) {
        printf("[HWINIT] CHESTNUT (0x27) reg 0x05 BEFORE = 0x%02x\n", ch_old);
        if (do_enable) {
            uint8_t ch_tgt = (uint8_t)(ch_old | 0x17u);
            if (ch_tgt != ch_old && i2c0_write_reg8(base, rev, clk_div, CHESTNUT_ADDR, CHESTNUT_REG05, ch_tgt) == 0) {
                spin(2000);
                uint8_t ch_new = 0;
                if (i2c0_read_reg8(base, rev, clk_div, CHESTNUT_ADDR, CHESTNUT_REG05, &ch_new) == 0) {
                    printf("[HWINIT] CHESTNUT (0x27) reg 0x05 AFTER  = 0x%02x (wrote 0x%02x)\n", ch_new, ch_tgt);
                }
            }
        }
    }

    uint8_t pm_old = 0;
    if (i2c0_read_reg16be(base, rev, clk_div, D2255_ADDR, D2255_WLAN_REG, &pm_old) == 0) {
        printf("[HWINIT] D2255 (0x74) reg 0x0914 (WLAN_REG_ON) BEFORE = 0x%02x\n", pm_old);
        if (do_enable) {
            uint8_t pm_base = (pm_old >= 0x40u) ? pm_old : 0x80u;
            uint8_t pm_tgt = (uint8_t)((pm_base & ~0x19u) | 0x01u);
            if (i2c0_write_reg16be(base, rev, clk_div, D2255_ADDR, D2255_WLAN_REG, pm_tgt) == 0) {
                spin(50000);
                uint8_t pm_new = 0;
                if (i2c0_read_reg16be(base, rev, clk_div, D2255_ADDR, D2255_WLAN_REG, &pm_new) == 0) {
                    printf("[HWINIT] D2255 (0x74) reg 0x0914 (WLAN_REG_ON) AFTER  = 0x%02x (wrote 0x%02x)\n", pm_new, pm_tgt);
                }
            }
        }
    }

    uint8_t bt_old = 0;
    if (i2c0_read_reg16be(base, rev, clk_div, D2255_ADDR, D2255_BT_REG, &bt_old) == 0) {
        printf("[HWINIT] D2255 (0x74) reg 0x0910 (BT_REG_ON) BEFORE = 0x%02x\n", bt_old);
        if (do_enable) {
            uint8_t bt_base = (bt_old >= 0x40u) ? bt_old : 0x80u;
            uint8_t bt_low  = (uint8_t)(bt_base & ~0x19u);
            uint8_t bt_high = (uint8_t)(bt_low | 0x01u);
            if (i2c0_write_reg16be(base, rev, clk_div, D2255_ADDR, D2255_BT_REG, bt_low) == 0) {
                spin(20000);
                if (i2c0_write_reg16be(base, rev, clk_div, D2255_ADDR, D2255_BT_REG, bt_high) == 0) {
                    spin(50000);
                    uint8_t bt_new = 0;
                    if (i2c0_read_reg16be(base, rev, clk_div, D2255_ADDR, D2255_BT_REG, &bt_new) == 0) {
                        printf("[HWINIT] D2255 (0x74) reg 0x0910 (BT_REG_ON) AFTER  = 0x%02x (0x%02x->0x%02x)\n",
                               bt_new, bt_low, bt_high);
                    }
                }
            }
        }
    }

    const uint16_t cam_regs[2] = { D2255_CAM_AVDD_LDO_CTRL_REG, D2255_CAM0_LDO_CTRL_REG };
    const char *cam_names[2] = { "LDO8(cam_avdd)", "LDO21(cam0)" };
    for (int i = 0; i < 2; i++) {
        uint8_t lv = 0;
        if (i2c0_read_reg16be(base, rev, clk_div, D2255_ADDR, cam_regs[i], &lv) == 0) {
            printf("[HWINIT] D2255 (0x74) reg 0x%04x (%s) BEFORE = 0x%02x\n", cam_regs[i], cam_names[i], lv);
            if (do_enable) {
                uint8_t ltgt = (uint8_t)(lv | 0x01u);
                if (ltgt != lv && i2c0_write_reg16be(base, rev, clk_div, D2255_ADDR, cam_regs[i], ltgt) == 0) {
                    spin(2000);
                    uint8_t lnew = 0;
                    if (i2c0_read_reg16be(base, rev, clk_div, D2255_ADDR, cam_regs[i], &lnew) == 0) {
                        printf("[HWINIT] D2255 (0x74) reg 0x%04x (%s) AFTER  = 0x%02x\n", cam_regs[i], cam_names[i], lnew);
                    }
                }
            }
        }
    }
}

static void draw_bootlogo(void) {
    if (!gFramebuffer || !gWidth || !gHeight || !gRowPixels) {
        printf("[LOGO] Framebuffer unavailable.\n");
        return;
    }

    uint64_t depth = gBootArgs ? (gBootArgs->Video.v_depth & 0xFFu) : 32u;
    int is_30bit = (depth == 30u);

    uint32_t *base_fb = *(uint32_t *volatile *)((uintptr_t)&gFramebuffer + 0x10u);
    int have_base_fb = (base_fb != NULL && base_fb != gFramebuffer && ((uintptr_t)base_fb >> 32) != 0);

    size_t fb_pixels = (size_t)gRowPixels * (size_t)gHeight;
    for (size_t i = 0; i < fb_pixels; i++) {
        gFramebuffer[i] = 0u;
    }
    if (have_base_fb) {
        for (size_t i = 0; i < fb_pixels; i++) {
            base_fb[i] = 0u;
        }
    }

#if BOOTLOGO_CORNER_MODE
    uint32_t ox = (gWidth > BOOTLOGO_W + 24u) ? (gWidth - BOOTLOGO_W - 24u) : 0u;
    uint32_t oy = (gHeight > BOOTLOGO_H + 140u) ? (gHeight - BOOTLOGO_H - 140u) : ((gHeight > BOOTLOGO_H) ? (gHeight - BOOTLOGO_H) : 0u);
#else
    uint32_t ox = (gWidth > BOOTLOGO_W) ? ((gWidth - BOOTLOGO_W) / 2u) : 0u;
    uint32_t oy = (gHeight > BOOTLOGO_H) ? ((gHeight - BOOTLOGO_H) / 2u) : 0u;
#endif

    uint32_t px = 0, py = 0;
    for (uint32_t i = 0; i + 1u < BOOTLOGO_RLE_LEN; i += 2u) {
        uint32_t count = g_bootlogo_rle[i];
        uint8_t luma = g_bootlogo_rle[i + 1u];
        uint32_t pix = 0u;
        if (luma) {
            if (is_30bit) {
                uint32_t c10 = ((uint32_t)luma << 2) | ((uint32_t)luma >> 6);
                pix = (c10 << 20) | (c10 << 10) | c10;
            } else {
                pix = 0xFF000000u | ((uint32_t)luma << 16) | ((uint32_t)luma << 8) | (uint32_t)luma;
            }
        }
        while (count--) {
            if (luma && py < BOOTLOGO_H) {
                uint32_t dx = ox + px;
                uint32_t dy = oy + py;
                if (dx < gWidth && dy < gHeight) {
                    size_t idx = (size_t)dy * (size_t)gRowPixels + (size_t)dx;
                    gFramebuffer[idx] = pix;
                    if (have_base_fb) {
                        base_fb[idx] = pix;
                    }
                }
            }
            px++;
            if (px >= BOOTLOGO_W) {
                px = 0;
                py++;
            }
        }
    }

    cache_clean_and_invalidate(gFramebuffer, fb_pixels * 4u);
    if (have_base_fb) {
        cache_clean_and_invalidate(base_fb, fb_pixels * 4u);
    }
    printf("[LOGO] yigitzra1n drawn cleanly (%ux%u stride=%u depth=%llu base_fb=%d)\n",
           gWidth, gHeight, gRowPixels, (unsigned long long)depth, have_base_fb);
}

static void apply_ssv_mode(int skip_ssv) {
    void *kh = xnu_header();
    if (!kh) {
        printf("[SSV] ERROR: xnu_header() returned NULL.\n");
        return;
    }
    void *apfs = xnu_pf_get_kext_header(kh, "com.apple.filesystems.apfs");
    if (!apfs) {
        printf("[SSV] ERROR: com.apple.filesystems.apfs kext header not found.\n");
        return;
    }
    xnu_pf_range_t *range = xnu_pf_section(apfs, "__TEXT_EXEC", "__text");
    if (!range || !range->cacheable_base || range->size < 32u) {
        printf("[SSV] ERROR: APFS __TEXT_EXEC.__text range unavailable.\n");
        if (range) free(range);
        return;
    }

    volatile uint32_t *w = (volatile uint32_t *)range->cacheable_base;
    size_t nw = (size_t)(range->size / 4u);

    size_t idx1 = 0, idx2 = 0, idx3 = 0;
    unsigned cnt1 = 0, cnt2 = 0, cnt3 = 0;
    for (size_t i = 3u; i + 4u <= nw; i++) {
        uint32_t cur = w[i];
        if (w[i - 2u] == 0x910e2400u &&
            (w[i - 1u] & 0xfc000000u) == 0x94000000u &&
            (cur == 0xf9424bfbu || cur == 0x14000020u) &&
            w[i + 1u] == 0xf94062e8u &&
            w[i + 2u] == 0xf941e508u &&
            w[i + 3u] == 0xb4000208u) {
            idx1 = i;
            cnt1++;
        }
        if ((w[i - 3u] & 0xfc000000u) == 0x14000000u &&
            w[i - 2u] == 0xf94062e8u &&
            w[i - 1u] == 0x3940e108u &&
            (cur == 0x372806a8u || cur == 0xd503201fu) &&
            w[i + 1u] == 0xf9002fffu &&
            w[i + 2u] == 0x36000418u &&
            w[i + 3u] == 0xf9402fe8u) {
            idx2 = i;
            cnt2++;
        }
        if (w[i - 3u] == 0x540000c3u &&
            w[i - 2u] == 0x36701ce0u &&
            w[i - 1u] == 0x14000004u &&
            (cur == 0x51000ea8u || cur == 0x140000cbu) &&
            w[i + 1u] == 0x71000d1fu &&
            w[i + 2u] == 0x54001c68u &&
            w[i + 3u] == 0xf9409e68u) {
            idx3 = i;
            cnt3++;
        }
    }

    if (cnt1 != 1u || cnt2 != 1u || cnt3 != 1u) {
        printf("[SSV] WARNING: unique site mismatch (c1=%u c2=%u c3=%u); skipping APFS modification.\n",
               cnt1, cnt2, cnt3);
        free(range);
        return;
    }

    uint32_t t1 = skip_ssv ? 0x14000020u : 0xf9424bfbu;
    uint32_t t2 = skip_ssv ? 0xd503201fu : 0x372806a8u;
    uint32_t t3 = skip_ssv ? 0x140000cbu : 0x51000ea8u;
    w[idx1] = t1;
    w[idx2] = t2;
    w[idx3] = t3;
    cache_clean_and_invalidate(range->cacheable_base, (size_t)range->size);
    free(range);

    if (skip_ssv) {
        printf("[SSV] skip-ssv ACTIVE (3 APFS sites patched -> livefs R/W enabled).\n");
    } else {
        printf("[SSV] stock SSV ACTIVE (3 APFS sites restored/verified -> sealed snapshot).\n");
    }
}

static void cmd_ssv(const char *cmd, char *args) {
    (void)cmd;
    const char *p = args ? args : "";
    while (*p == ' ' || *p == '\t') p++;
    int skip = 0;
    if ((p[0] == 's' && p[1] == 'k' && p[2] == 'i' && p[3] == 'p') ||
        (p[0] == 'o' && p[1] == 'f' && p[2] == 'f') ||
        (p[0] == 'd' && p[1] == 'i' && p[2] == 's') ||
        p[0] == '0') {
        skip = 1;
    }
    apply_ssv_mode(skip);
}

static int hex_nibble(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

static void print_hex_bytes(const uint8_t *buf, size_t len) {
    static const char hex[] = "0123456789ABCDEF";
    for (size_t i = 0; i < len; i++) {
        char pair[3];
        pair[0] = hex[(buf[i] >> 4) & 0xf];
        pair[1] = hex[buf[i] & 0xf];
        pair[2] = '\0';
        printf("%s", pair);
    }
}

static void cmd_boothash(const char *cmd, char *args) {
    (void)cmd;
    size_t len = 0;
    uint8_t *prop = (uint8_t *)dt_get_prop("/chosen", "boot-manifest-hash", &len);
    if (!prop || len == 0) {
        printf("[BOOTHASH] ERROR: /chosen/boot-manifest-hash not found in DeviceTree.\n");
        return;
    }

    printf("[BOOTHASH] current (len=%zu): ", len);
    print_hex_bytes(prop, len);
    printf("\n");

    const char *p = args ? args : "";
    while (*p == ' ' || *p == '\t' || *p == '\r' || *p == '\n') p++;
    if (*p == '\0') {
        return;
    }

    uint8_t target[20];
    for (size_t i = 0; i < 20; i++) {
        int hi = hex_nibble(p[i * 2]);
        int lo = (hi >= 0) ? hex_nibble(p[i * 2 + 1]) : -1;
        if (hi < 0 || lo < 0) {
            printf("[BOOTHASH] ERROR: expected 40-char hex SHA-1 digest.\n");
            return;
        }
        target[i] = (uint8_t)((hi << 4) | lo);
    }

    if (len < 20) {
        printf("[BOOTHASH] ERROR: property too short (len=%zu < 20).\n", len);
        return;
    }

    for (size_t i = 0; i < 20; i++) {
        prop[i] = target[i];
    }
    cache_clean_and_invalidate(prop, len);

    printf("[BOOTHASH] updated (/chosen/boot-manifest-hash): ");
    print_hex_bytes(prop, len);
    printf("\n");
}

static void cmd_bootlogo(const char *cmd, char *args) {
    (void)cmd;
    (void)args;
    draw_bootlogo();
}

static void cmd_hwinit(const char *cmd, char *args) {
    (void)cmd;
    if (args && args[0] == 'e') {
        hwinit_op(1);
    } else {
        hwinit_op(0);
    }
}

void module_entry(void) {
    command_register("hwinit", "N71m hwinit: Touch + WLAN + BT + CamLDO (usage: hwinit [read|enable])", cmd_hwinit);
    command_register("bootlogo", "Draw custom yigitzra1n framebuffer boot logo", cmd_bootlogo);
    command_register("ssv", "Toggle APFS SSV vs livefs R/W in RAM (usage: ssv [enable|skip])", cmd_ssv);
    command_register("boothash", "Read or override /chosen/boot-manifest-hash (usage: boothash [40-char-hex])", cmd_boothash);
    printf("[yigitzra1n] module ready (hwinit + custom bootlogo + ssv + boothash).\n");
}

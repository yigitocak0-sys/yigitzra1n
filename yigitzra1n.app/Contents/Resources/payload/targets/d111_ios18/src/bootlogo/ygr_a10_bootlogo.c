#include <stdint.h>
#include <stddef.h>
#include "../../../../src/bootlogo_data.h"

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

extern uint32_t *gFramebuffer;
extern uint32_t gWidth;
extern uint32_t gHeight;
extern uint32_t gRowPixels;
extern struct pongo_boot_args *gBootArgs;
extern void cache_clean_and_invalidate(void *address, size_t size);
extern int printf(const char *fmt, ...);
extern void command_register(const char *name, const char *desc, void (*cb)(const char *cmd, char *args));

struct pongo_exports {
    const char *name;
    void *value;
};

char *module_name = "yigitzra1n_a10_bootlogo";
struct pongo_exports exported_symbols[1];

static void draw_a10_bootlogo(void) {
    if (!gFramebuffer || !gWidth || !gHeight || !gRowPixels) {
        printf("[LOGO] Framebuffer unavailable.\n");
        return;
    }

    uint64_t depth = gBootArgs ? (gBootArgs->Video.v_depth & 0xFFu) : 32u;
    int is_30bit = (depth == 30u);

    size_t fb_pixels = (size_t)gRowPixels * (size_t)gHeight;
    for (size_t i = 0; i < fb_pixels; i++) {
        gFramebuffer[i] = 0u;
    }

    uint32_t ox = (gWidth > BOOTLOGO_W) ? ((gWidth - BOOTLOGO_W) / 2u) : 0u;
    uint32_t oy = (gHeight > BOOTLOGO_H) ? ((gHeight - BOOTLOGO_H) / 2u) : 0u;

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
    printf("[LOGO] yigitzra1n A10 drawn (%ux%u stride=%u depth=%llu)\n",
           gWidth, gHeight, gRowPixels, (unsigned long long)depth);
}

static void cmd_bootlogo(const char *cmd, char *args) {
    (void)cmd;
    (void)args;
    draw_a10_bootlogo();
}

void module_entry(void) {
    command_register("bootlogo", "Draw yigitzra1n A10 framebuffer boot logo", cmd_bootlogo);
    draw_a10_bootlogo();
}

/* Host unit tests for clean-room ygr_spu_button.c FSM & 5-phase ordering. */
#include "../src/kernel/ygr_spu_button.c"
#include <assert.h>
#include <stdio.h>
#include <string.h>

static char g_trace[256];
static size_t g_pos = 0;

static void push_tag(const char *tag) {
    size_t n = strlen(tag);
    assert(g_pos + n + 1 < sizeof(g_trace));
    memcpy(g_trace + g_pos, tag, n);
    g_pos += n;
    g_trace[g_pos] = '\0';
}

static void on_bio(void *ctx, ygr_u64 ts, ygr_u32 phase) {
    (void)ctx;
    (void)ts;
    char buf[16];
    snprintf(buf, sizeof(buf), "B%u;", phase);
    push_tag(buf);
}

static void on_key(void *ctx, ygr_u64 ts, ygr_u32 page, ygr_u32 usage,
                   ygr_u32 down, ygr_u32 pc, ygr_u32 lp, ygr_u32 cs, ygr_u32 flags) {
    (void)ctx;
    (void)ts;
    (void)page;
    (void)usage;
    char buf[32];
    snprintf(buf, sizeof(buf), "K%u:%u:%u:%u:%x;", down ? 1u : 0u, pc, lp, cs, flags >> 24);
    push_tag(buf);
}

static void on_force(void *ctx, ygr_u64 ts, ygr_u32 f1, ygr_u32 f2) {
    (void)ctx;
    (void)ts;
    char buf[24];
    snprintf(buf, sizeof(buf), "F%u,%u;", f1, f2);
    push_tag(buf);
}

int main(void) {
    ygr_spu_fsm_t fsm;
    memset(&fsm, 0, sizeof(fsm));
    const ygr_spu_emit_ops_t ops = {on_bio, on_key, on_force};

    /* 1. Raw press works even before maggie_ready / configured. */
    ygr_aux_sample_t aux = {
        .has_prox = 1, .prox_cur = 1, .prox_prev = 0, .prox_phase = 2,
        .has_force = 1, .force_a = 120, .force_a_prev = 0, .force_b = 5, .force_b_prev = 0,
    };
    ygr_btn_sample_t btn = {
        .page = YGR_HID_PAGE_CONSUMER, .usage = YGR_HID_USAGE_MENU,
        .value = 1, .prev_value = 0, .press_cnt = 1, .prev_press_cnt = 0,
        .click_stage = 0, .prev_click_stage = 0,
    };
    ygr_spu_fsm_dispatch(&fsm, &ops, NULL, 1000, &aux, &btn, 1);
    assert(strcmp(g_trace, "B2;K1:1:0:1:0;F120,5;") == 0);

    /* 2. Apply state config & verify enable propagation across all 3 speeds. */
    ygr_spu_state_msg_t msg;
    memset(&msg, 0, sizeof(msg));
    msg.state = 2;
    msg.speed = 1;
    msg.cfg.enable = 1;
    msg.cfg.gain = 0x100;
    ygr_bool en_changed = 0;
    assert(ygr_spu_fsm_apply_state(&fsm, &msg, 1, &en_changed));
    assert(en_changed == 1);
    assert(fsm.configured == 1);
    assert(fsm.table[2][0].enable == 1 && fsm.table[2][1].enable == 1 && fsm.table[2][2].enable == 1);

    /* 3. Release pass ordering: force -> key_up -> contact_leave. */
    g_pos = 0;
    g_trace[0] = '\0';
    ygr_aux_sample_t aux_rel = {
        .has_prox = 1, .prox_cur = 0, .prox_prev = 1, .prox_phase = 0,
        .has_force = 1, .force_a = 0, .force_a_prev = 120, .force_b = 0, .force_b_prev = 5,
    };
    ygr_btn_sample_t btn_rel = {
        .page = YGR_HID_PAGE_CONSUMER, .usage = YGR_HID_USAGE_MENU,
        .value = 0, .prev_value = 1, .press_cnt = 1, .prev_press_cnt = 1,
        .speed_click = 0, .prev_speed_click = 1,
    };
    ygr_spu_fsm_dispatch(&fsm, &ops, NULL, 2000, &aux_rel, &btn_rel, 1);
    assert(strcmp(g_trace, "F0,0;K0:1:0:1:1;B0;") == 0);

    /* 4. Reject out-of-range state/speed cleanly. */
    msg.state = 17;
    assert(!ygr_spu_fsm_apply_state(&fsm, &msg, 1, &en_changed));
    msg.state = 1;
    msg.speed = 3;
    assert(!ygr_spu_fsm_apply_state(&fsm, &msg, 1, &en_changed));

    printf("test_ygr_spu_button: PASS\n");
    return 0;
}

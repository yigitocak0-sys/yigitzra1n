/*
 * ygr_spu_button.c — Self-contained clean-room AppleSPUButtonDriver adapter
 * for yigitzra1n iOS 26.7.5 on Apple A10 (T8010 / iPhone 7 & 7 Plus).
 *
 * Design overview:
 * - Freestanding C11 core (testable on host) paired with a typed inline IOKit
 *   vtable adapter enabled via `-DYGR_KERNEL_ADAPTER`.
 * - Links into the repurposed AppleSPUALSSealionAccessoryDriver class slot
 *   (238 slots, superclass AppleSPUHIDDriver) through the `ygr_abi` table
 *   filled and KASLR-slid by build_kernel_a10_ios26.py.
 * - Zero function-like dispatch macros: every IOKit/OSObject call goes through
 *   an explicit typed inline helper (`ygr_vcall_*` / `ygr_super_*`).
 * - Declarative HID binding table maps `(usagePage, usage)` pairs directly to
 *   typed driver slots and per-element policy flags.
 *
 * Hardware invariants for A10 AOP button firmware:
 * - `kHIDPage_Consumer / Menu` (0x0C, 0x40) drives the press button list.
 * - `kHIDPage_Sensor` (0x20) carries auxiliary, proximity phase (0x4B4), and
 *   button/force metadata usages (0x544..0x549); raw proximity phases remain
 *   intact when relayed to backboardd.
 * - Interrupt dispatch always follows the 5-phase sequence:
 *     contact_enter -> key_down -> force_sample -> key_up -> contact_leave
 *   so raw button presses work before Maggie readiness completes.
 * - Omitted `GlobalNumStages` remains 0 in SPU property 0xDA writes; state
 *   config property 0xD8 writes propagate `StateEnable` across all 3 click
 *   speed profiles (0..2).
 */

typedef unsigned char ygr_u8;
typedef unsigned int ygr_u32;
typedef unsigned long long ygr_u64;
typedef _Bool ygr_bool;

/* IOKit status codes */
static const ygr_u32 kIOReturnSuccess = 0u;
static const ygr_u32 kIOReturnBadArgument = 0xE00002C2u;

/* Apple A10 aop-button HID usage pages and usages */
enum ygr_hid_usage_id {
    YGR_HID_PAGE_CONSUMER = 0x0Cu,
    YGR_HID_USAGE_MENU    = 0x40u,
    YGR_HID_PAGE_SENSOR   = 0x20u,
    YGR_HID_USAGE_AUX     = 0x494u,
    YGR_HID_USAGE_PROX    = 0x4B4u,
    YGR_HID_USAGE_PRESS   = 0x544u,
    YGR_HID_USAGE_LONGP   = 0x545u,
    YGR_HID_USAGE_SPEEDC  = 0x546u,
    YGR_HID_USAGE_CLICK   = 0x547u,
    YGR_HID_USAGE_FORCE1  = 0x548u,
    YGR_HID_USAGE_FORCE2  = 0x549u,
};

/* Apple SPU property IDs for button force/click-speed profiles & Maggie sync */
enum ygr_spu_property_id {
    YGR_SPU_PROP_MAGGIE_READY  = 0x26u,
    YGR_SPU_PROP_STATE_CONFIG  = 0xD8u,
    YGR_SPU_PROP_GLOBAL_CONFIG = 0xDAu,
};

/* Driver bounds for button states and click-speed tiers */
enum ygr_spu_limits {
    YGR_STATE_INDEX_MAX = 16u,
    YGR_SPEED_INDEX_MAX = 2u,
    YGR_SPEED_TIER_CNT  = 3u,
    YGR_MAX_BUTTON_LIST = 8u,
};

/* Wire payloads sent to the SPU firmware */
typedef struct __attribute__((packed)) {
    ygr_u8  enable;
    ygr_u32 gain;
    ygr_u64 min_time;
    ygr_u64 max_time;
    ygr_u32 slot;
    ygr_u32 reserved;
} ygr_spu_click_wire_t;

typedef struct __attribute__((packed)) {
    ygr_u32              state;
    ygr_u32              speed;
    ygr_spu_click_wire_t cfg;
} ygr_spu_state_msg_t;

typedef struct __attribute__((packed)) {
    ygr_u32 num_stages;
    ygr_u32 force_feel;
} ygr_spu_global_packet_t;

_Static_assert(sizeof(ygr_spu_click_wire_t) == 0x1Du, "click wire packet size must be 0x1D");
_Static_assert(sizeof(ygr_spu_state_msg_t) == 0x25u, "state config packet size must be 0x25");
_Static_assert(sizeof(ygr_spu_global_packet_t) == 0x08u, "global config packet size must be 0x08");

/* Per-report sample snapshots fed into the host-testable FSM */
typedef struct {
    ygr_u32 page;
    ygr_u32 usage;
    ygr_u32 value;
    ygr_u32 prev_value;
    ygr_u32 press_cnt;
    ygr_u32 prev_press_cnt;
    ygr_u32 long_press;
    ygr_u32 prev_long_press;
    ygr_u32 click_stage;
    ygr_u32 prev_click_stage;
    ygr_u32 speed_click;
    ygr_u32 prev_speed_click;
} ygr_btn_sample_t;

typedef struct {
    ygr_u32 has_prox;
    ygr_u32 prox_cur;
    ygr_u32 prox_prev;
    ygr_u32 prox_phase;
    ygr_u32 has_force;
    ygr_u32 force_a;
    ygr_u32 force_a_prev;
    ygr_u32 force_b;
    ygr_u32 force_b_prev;
} ygr_aux_sample_t;

typedef struct {
    void (*emit_biometric)(void *ctx, ygr_u64 ts, ygr_u32 phase);
    void (*emit_key)(void *ctx, ygr_u64 ts, ygr_u32 page, ygr_u32 usage,
                     ygr_u32 down, ygr_u32 press_cnt, ygr_u32 long_press,
                     ygr_u32 click_stage, ygr_u32 flags);
    void (*emit_force)(void *ctx, ygr_u64 ts, ygr_u32 f1, ygr_u32 f2);
} ygr_spu_emit_ops_t;

typedef struct {
    ygr_spu_click_wire_t table[YGR_STATE_INDEX_MAX + 1u][YGR_SPEED_TIER_CNT];
    ygr_bool             configured;
    ygr_bool             maggie_ready;
    ygr_u64              last_ts;
} ygr_spu_fsm_t;

/* Explicit 5-phase interrupt dispatch stages */
enum ygr_dispatch_phase {
    YGR_PHASE_CONTACT_ENTER = 0,
    YGR_PHASE_KEY_DOWN      = 1,
    YGR_PHASE_FORCE_SAMPLE  = 2,
    YGR_PHASE_KEY_UP        = 3,
    YGR_PHASE_CONTACT_LEAVE = 4,
};

static inline ygr_bool ygr_has_prox_transition(const ygr_aux_sample_t *aux) {
    return (aux->has_prox != 0u) && (aux->prox_cur != aux->prox_prev);
}

static inline ygr_bool ygr_has_force_transition(const ygr_aux_sample_t *aux) {
    return (aux->has_force != 0u) &&
           ((aux->force_a != aux->force_a_prev) || (aux->force_b != aux->force_b_prev));
}

static void ygr_emit_prox_for_phase(const ygr_spu_emit_ops_t *ops, void *ctx,
                                    ygr_u64 ts, const ygr_aux_sample_t *aux,
                                    enum ygr_dispatch_phase phase) {
    if (!ygr_has_prox_transition(aux)) {
        return;
    }
    const ygr_bool want_contact = (phase == YGR_PHASE_CONTACT_ENTER);
    const ygr_bool is_contact = (aux->prox_phase != 0u);
    if (want_contact == is_contact) {
        ops->emit_biometric(ctx, ts, aux->prox_phase);
    }
}

static void ygr_emit_keys_for_phase(const ygr_spu_fsm_t *fsm,
                                    const ygr_spu_emit_ops_t *ops, void *ctx,
                                    ygr_u64 ts, const ygr_btn_sample_t *btns,
                                    ygr_u32 count, enum ygr_dispatch_phase phase) {
    const ygr_bool want_down = (phase == YGR_PHASE_KEY_DOWN);

    for (ygr_u32 idx = 0u; idx < count; idx++) {
        const ygr_btn_sample_t *sample = &btns[idx];
        const ygr_bool is_down = (sample->value != 0u);
        if (is_down != want_down) {
            continue;
        }

        const ygr_u32 press_cnt = sample->press_cnt & 0xFFu;
        const ygr_u32 click_stage = sample->click_stage & 0xFFu;
        const ygr_u32 next_stage = (click_stage + 1u) & 0xFFu;

        ygr_u32 long_press = 0u;
        ygr_bool lp_changed = 0;
        ygr_bool sc_changed = 0;
        ygr_u32 click_flags = 0u;
        ygr_bool emit_speed_pulse = 0;

        if (fsm->configured) {
            long_press = sample->long_press & 0xFFu;
            lp_changed = (sample->prev_long_press != long_press);
            sc_changed = (sample->speed_click != sample->prev_speed_click);
            if (sc_changed) {
                if (sample->speed_click != 0u) {
                    emit_speed_pulse = 1;
                } else {
                    click_flags = (1u << 24);
                }
            }
        }

        const ygr_bool primary_changed = (sample->value != sample->prev_value) ||
                                         (press_cnt != sample->prev_press_cnt) ||
                                         lp_changed ||
                                         (click_stage != sample->prev_click_stage);
        if (primary_changed) {
            ops->emit_key(ctx, ts, sample->page, sample->usage, sample->value,
                          press_cnt, long_press, next_stage, click_flags);
        }
        if (emit_speed_pulse) {
            ops->emit_key(ctx, ts, sample->page, sample->usage, sample->value,
                          press_cnt, long_press, next_stage, (4u << 24));
        }
    }
}

void ygr_spu_fsm_dispatch(ygr_spu_fsm_t *fsm, const ygr_spu_emit_ops_t *ops,
                          void *ctx, ygr_u64 ts, const ygr_aux_sample_t *aux,
                          const ygr_btn_sample_t *btns, ygr_u32 btn_count) {
    if (!fsm || !ops || !aux) {
        return;
    }
    fsm->last_ts = ts;

    ygr_emit_prox_for_phase(ops, ctx, ts, aux, YGR_PHASE_CONTACT_ENTER);
    ygr_emit_keys_for_phase(fsm, ops, ctx, ts, btns, btn_count, YGR_PHASE_KEY_DOWN);
    if (ygr_has_force_transition(aux)) {
        ops->emit_force(ctx, ts, aux->force_a, aux->force_b);
    }
    ygr_emit_keys_for_phase(fsm, ops, ctx, ts, btns, btn_count, YGR_PHASE_KEY_UP);
    ygr_emit_prox_for_phase(ops, ctx, ts, aux, YGR_PHASE_CONTACT_LEAVE);
}

ygr_bool ygr_spu_fsm_apply_state(ygr_spu_fsm_t *fsm,
                                 const ygr_spu_state_msg_t *msg,
                                 ygr_bool has_enable,
                                 ygr_bool *out_enable_changed) {
    if (!fsm || !msg || msg->state > YGR_STATE_INDEX_MAX || msg->speed > YGR_SPEED_INDEX_MAX) {
        return 0;
    }

    const ygr_u8 new_enable = (ygr_u8)(msg->cfg.enable & 1u);
    ygr_bool enable_changed = 0;
    if (has_enable) {
        enable_changed = (fsm->table[msg->state][msg->speed].enable != new_enable);
    }

    fsm->table[msg->state][msg->speed] = msg->cfg;
    if (enable_changed) {
        for (ygr_u32 tier = 0u; tier < YGR_SPEED_TIER_CNT; tier++) {
            fsm->table[msg->state][tier].enable = new_enable;
        }
    }
    if (out_enable_changed) {
        *out_enable_changed = enable_changed;
    }
    fsm->configured = 1;
    return 1;
}

#ifdef YGR_KERNEL_ADAPTER
/*
 * Kernel-mode IOKit adapter for Apple A10 iOS 26.7.5 / tvOS 26 kernelcache.
 * All 28 kernel/kext pointers and 2 instance offsets inside `ygr_abi` are
 * filled dynamically by build_kernel_a10_ios26.py and relocated on boot.
 */
typedef void *ygr_id;

typedef struct {
    const ygr_u64 *parent_vtable;
    const void    *meta_hid_iface;
    const void    *meta_hid_elem;
    const void    *meta_spu_iface;
    const void    *meta_os_data;
    const void    *meta_os_dict;
    const void    *meta_os_num;
    const void    *meta_os_arr;
    const void    *meta_os_bool;
    const ygr_id  *sym_first_publish;
    const ygr_id  *sym_call_function;
    ygr_id  (*safe_meta_cast)(const void *, const void *);
    ygr_id  (*io_malloc_zero)(ygr_u64);
    void    (*io_free)(ygr_id, ygr_u64);
    ygr_id  (*os_array_with_capacity)(ygr_u32);
    void    (*io_log)(const char *, ...);
    ygr_u64 (*mach_abs_time)(void);
    void    (*abs_time_to_ns)(ygr_u64, ygr_u64 *);
    ygr_id  (*service_matching)(const char *, ygr_id);
    ygr_id  (*add_matching_notif)(ygr_id, ygr_id, ygr_id, ygr_id, ygr_id, int);
    ygr_u32 (*register_fn_parent)(ygr_id, ygr_id);
    ygr_u32 (*spu_set_prop)(ygr_id, ygr_u32, const void *, ygr_u64, ygr_u32);
    ygr_u32 (*spu_set_prop_async)(ygr_id, ygr_u32, const void *, ygr_u64, ygr_id, ygr_id, ygr_u32);
    ygr_u32 (*hid_handle_report)(ygr_id, ygr_u64, ygr_id, ygr_u32, ygr_u32);
    ygr_id  (*make_biometric_ev)(ygr_u64, ygr_u32, ygr_u32, ygr_u32);
    ygr_id  (*make_keyboard_ev)(ygr_u64, ygr_u32, ygr_u32, ygr_u32, ygr_u32);
    ygr_id  (*make_keyboard_press_ev)(ygr_u64, ygr_u32, ygr_u32, ygr_u32, ygr_u8, ygr_u32, ygr_u32, ygr_u32);
    ygr_id  (*make_ev_with_type)(ygr_u32, ygr_u32);
    ygr_u64 state_offset;
    ygr_u64 gate_offset;
} ygr_button_abi_t;

_Static_assert(sizeof(ygr_button_abi_t) == 30u * 8u, "ygr_button_abi_t must be 240 bytes");

__attribute__((section("__DATA_CONST,__const"), used))
const volatile ygr_button_abi_t ygr_abi = {0};

/* ---- Declarative HID (usagePage, usage) binding table ---- */

enum ygr_sensor_slot {
    YGR_SLOT_AUX_REPORT = 0,
    YGR_SLOT_PROXIMITY,
    YGR_SLOT_PRESS_COUNT,
    YGR_SLOT_LONG_PRESS,
    YGR_SLOT_SPEED_CLICK,
    YGR_SLOT_CLICK_STAGE,
    YGR_SLOT_FORCE_PRIMARY,
    YGR_SLOT_FORCE_SECONDARY,
    YGR_SLOT_COUNT,
};

enum ygr_binding_kind {
    YGR_BIND_NONE = 0,
    YGR_BIND_BUTTON_LIST,
    YGR_BIND_SENSOR_SLOT,
};

struct ygr_hid_binding_spec {
    ygr_u32 usage_page;
    ygr_u32 usage;
    ygr_u8  kind;
    ygr_u8  slot_index;
    ygr_u8  enable_policy;
    ygr_u8  reserved;
};

static const struct ygr_hid_binding_spec k_ygr_hid_bindings[] = {
    { YGR_HID_PAGE_CONSUMER, YGR_HID_USAGE_MENU,   YGR_BIND_BUTTON_LIST, 0u,                       0u, 0u },
    { YGR_HID_PAGE_SENSOR,   YGR_HID_USAGE_AUX,    YGR_BIND_SENSOR_SLOT, YGR_SLOT_AUX_REPORT,      0u, 0u },
    { YGR_HID_PAGE_SENSOR,   YGR_HID_USAGE_PROX,   YGR_BIND_SENSOR_SLOT, YGR_SLOT_PROXIMITY,       0u, 0u },
    { YGR_HID_PAGE_SENSOR,   YGR_HID_USAGE_PRESS,  YGR_BIND_SENSOR_SLOT, YGR_SLOT_PRESS_COUNT,     0u, 0u },
    { YGR_HID_PAGE_SENSOR,   YGR_HID_USAGE_LONGP,  YGR_BIND_SENSOR_SLOT, YGR_SLOT_LONG_PRESS,      0u, 0u },
    { YGR_HID_PAGE_SENSOR,   YGR_HID_USAGE_SPEEDC, YGR_BIND_SENSOR_SLOT, YGR_SLOT_SPEED_CLICK,     1u, 0u },
    { YGR_HID_PAGE_SENSOR,   YGR_HID_USAGE_CLICK,  YGR_BIND_SENSOR_SLOT, YGR_SLOT_CLICK_STAGE,     0u, 0u },
    { YGR_HID_PAGE_SENSOR,   YGR_HID_USAGE_FORCE1, YGR_BIND_SENSOR_SLOT, YGR_SLOT_FORCE_PRIMARY,   0u, 0u },
    { YGR_HID_PAGE_SENSOR,   YGR_HID_USAGE_FORCE2, YGR_BIND_SENSOR_SLOT, YGR_SLOT_FORCE_SECONDARY, 0u, 0u },
};

static const struct ygr_hid_binding_spec *ygr_lookup_hid_binding(ygr_u32 page, ygr_u32 usage) {
    const ygr_u32 n = (ygr_u32)(sizeof(k_ygr_hid_bindings) / sizeof(k_ygr_hid_bindings[0]));
    for (ygr_u32 i = 0u; i < n; i++) {
        if (k_ygr_hid_bindings[i].usage_page == page && k_ygr_hid_bindings[i].usage == usage) {
            return &k_ygr_hid_bindings[i];
        }
    }
    return 0;
}

/* ---- Typed inline IOKit / OSObject vtable & superclass helpers ---- */

static inline ygr_u64 ygr_vtable_entry(ygr_id obj, ygr_u32 byte_offset) {
    const ygr_u64 *const *vptr = (const ygr_u64 *const *)obj;
    return (*vptr)[byte_offset / 8u];
}

static inline ygr_u64 ygr_super_entry(ygr_u32 byte_offset) {
    return ygr_abi.parent_vtable[byte_offset / 8u];
}

static inline void ygr_vcall_retain(ygr_id obj) {
    typedef void (*fn_t)(ygr_id);
    if (obj) {
        ((fn_t)ygr_vtable_entry(obj, 0x20u))(obj);
    }
}

static inline void ygr_vcall_release(ygr_id obj) {
    typedef void (*fn_t)(ygr_id);
    if (obj) {
        ((fn_t)ygr_vtable_entry(obj, 0x28u))(obj);
    }
}

static inline void ygr_vcall_notifier_remove(ygr_id notifier) {
    typedef void (*fn_t)(ygr_id);
    ((fn_t)ygr_vtable_entry(notifier, 0x78u))(notifier);
}

static inline void ygr_vcall_notifier_disable(ygr_id notifier) {
    typedef void (*fn_t)(ygr_id);
    ((fn_t)ygr_vtable_entry(notifier, 0x80u))(notifier);
}

static inline ygr_u32 ygr_vcall_bool_value(ygr_id obj) {
    typedef ygr_u32 (*fn_t)(ygr_id);
    return ((fn_t)ygr_vtable_entry(obj, 0x88u))(obj);
}

static inline ygr_u32 ygr_vcall_collection_count(ygr_id col) {
    typedef ygr_u32 (*fn_t)(ygr_id);
    return ((fn_t)ygr_vtable_entry(col, 0x90u))(col);
}

static inline ygr_u32 ygr_vcall_number_u32(ygr_id num) {
    typedef ygr_u32 (*fn_t)(ygr_id);
    return ((fn_t)ygr_vtable_entry(num, 0xA8u))(num);
}

static inline ygr_u64 ygr_vcall_number_u64(ygr_id num) {
    typedef ygr_u64 (*fn_t)(ygr_id);
    return ((fn_t)ygr_vtable_entry(num, 0xB0u))(num);
}

static inline ygr_u32 ygr_vcall_report_length(ygr_id report) {
    typedef ygr_u32 (*fn_t)(ygr_id);
    return ((fn_t)ygr_vtable_entry(report, 0xC0u))(report);
}

static inline const char *ygr_vcall_data_bytes(ygr_id data) {
    typedef const char *(*fn_t)(ygr_id);
    return ((fn_t)ygr_vtable_entry(data, 0xD8u))(data);
}

static inline ygr_u32 ygr_vcall_set_prop_u64(ygr_id self, const char *key, ygr_u64 val, ygr_u32 bits) {
    typedef ygr_u32 (*fn_t)(ygr_id, const char *, ygr_u64, ygr_u32);
    return ((fn_t)ygr_vtable_entry(self, 0xE0u))(self, key, val, bits);
}

static inline ygr_u32 ygr_vcall_array_append(ygr_id arr, ygr_id elem) {
    typedef ygr_u32 (*fn_t)(ygr_id, ygr_id);
    return ((fn_t)ygr_vtable_entry(arr, 0xE8u))(arr, elem);
}

static inline ygr_u32 ygr_vcall_gate_run(ygr_id gate, ygr_id action, ygr_id a0, ygr_id a1, ygr_id a2, ygr_id a3) {
    typedef ygr_u32 (*fn_t)(ygr_id, ygr_id, ygr_id, ygr_id, ygr_id, ygr_id);
    return ((fn_t)ygr_vtable_entry(gate, 0xE8u))(gate, action, a0, a1, a2, a3);
}

static inline ygr_u32 ygr_vcall_elem_type(ygr_id elem) {
    typedef ygr_u32 (*fn_t)(ygr_id);
    return ((fn_t)ygr_vtable_entry(elem, 0xF0u))(elem);
}

static inline ygr_u32 ygr_vcall_elem_page(ygr_id elem) {
    typedef ygr_u32 (*fn_t)(ygr_id);
    return ((fn_t)ygr_vtable_entry(elem, 0xF8u))(elem);
}

static inline ygr_u32 ygr_vcall_elem_usage(ygr_id elem) {
    typedef ygr_u32 (*fn_t)(ygr_id);
    return ((fn_t)ygr_vtable_entry(elem, 0x100u))(elem);
}

static inline ygr_id ygr_vcall_array_at(ygr_id arr, ygr_u32 idx) {
    typedef ygr_id (*fn_t)(ygr_id, ygr_u32);
    return ((fn_t)ygr_vtable_entry(arr, 0x118u))(arr, idx);
}

static inline ygr_id ygr_vcall_reg_property(ygr_id entry, const char *key) {
    typedef ygr_id (*fn_t)(ygr_id, const char *);
    return ((fn_t)ygr_vtable_entry(entry, 0x118u))(entry, key);
}

static inline ygr_id ygr_vcall_dict_object(ygr_id dict, const char *key) {
    typedef ygr_id (*fn_t)(ygr_id, const char *);
    return ((fn_t)ygr_vtable_entry(dict, 0x138u))(dict, key);
}

static inline ygr_u64 ygr_vcall_elem_timestamp(ygr_id elem) {
    typedef ygr_u64 (*fn_t)(ygr_id);
    return ((fn_t)ygr_vtable_entry(elem, 0x158u))(elem);
}

static inline ygr_u32 ygr_vcall_elem_value(ygr_id elem) {
    typedef ygr_u32 (*fn_t)(ygr_id);
    return elem ? ((fn_t)ygr_vtable_entry(elem, 0x160u))(elem) : 0u;
}

static inline void ygr_vcall_elem_set_policy(ygr_id elem, ygr_u32 policy) {
    typedef void (*fn_t)(ygr_id, ygr_u32);
    ((fn_t)ygr_vtable_entry(elem, 0x170u))(elem, policy);
}

static inline ygr_u32 ygr_vcall_elem_phase_value(ygr_id elem) {
    typedef ygr_u32 (*fn_t)(ygr_id, ygr_u32);
    return elem ? ((fn_t)ygr_vtable_entry(elem, 0x198u))(elem, 1u) : 0u;
}

static inline ygr_u32 ygr_vcall_elem_prev_value(ygr_id elem) {
    typedef ygr_u32 (*fn_t)(ygr_id, ygr_u32);
    return elem ? ((fn_t)ygr_vtable_entry(elem, 0x1A0u))(elem, 2u) : 0u;
}

static inline ygr_id ygr_vcall_provider(ygr_id entry) {
    typedef ygr_id (*fn_t)(ygr_id);
    return ((fn_t)ygr_vtable_entry(entry, 0x370u))(entry);
}

static inline ygr_id ygr_vcall_copy_elements(ygr_id iface, ygr_id matching, ygr_u32 opts) {
    typedef ygr_id (*fn_t)(ygr_id, ygr_id, ygr_u32);
    return ((fn_t)ygr_vtable_entry(iface, 0x5A0u))(iface, matching, opts);
}

static inline void ygr_vcall_dispatch_event(ygr_id self, ygr_id ev, ygr_u32 opts) {
    typedef void (*fn_t)(ygr_id, ygr_id, ygr_u32);
    ((fn_t)ygr_vtable_entry(self, 0x630u))(self, ev, opts);
}

static inline void ygr_vcall_self_biometric(ygr_id self, ygr_u64 ts, ygr_u32 val, ygr_u32 type, ygr_u32 opts) {
    typedef void (*fn_t)(ygr_id, ygr_u64, ygr_u32, ygr_u32, ygr_u32);
    ((fn_t)ygr_vtable_entry(self, 0x660u))(self, ts, val, type, opts);
}

static inline void ygr_vcall_self_key(ygr_id self, ygr_u64 ts, ygr_u32 page, ygr_u32 usage,
                                      ygr_u32 down, ygr_u32 press_cnt, ygr_u32 long_press,
                                      ygr_u32 click_stage, ygr_u32 opts) {
    typedef void (*fn_t)(ygr_id, ygr_u64, ygr_u32, ygr_u32, ygr_u32, ygr_u32, ygr_u32, ygr_u32, ygr_u32);
    ((fn_t)ygr_vtable_entry(self, 0x6A8u))(self, ts, page, usage, down, press_cnt, long_press, click_stage, opts);
}

static inline void ygr_vcall_self_force(ygr_id self, ygr_u64 ts, ygr_u32 f1, ygr_u32 f2, ygr_u32 opts) {
    typedef void (*fn_t)(ygr_id, ygr_u64, ygr_u32, ygr_u32, ygr_u32);
    ((fn_t)ygr_vtable_entry(self, 0x768u))(self, ts, f1, f2, opts);
}

static inline void ygr_vcall_ev_set_timestamp(ygr_id ev, ygr_u64 ts) {
    typedef void (*fn_t)(ygr_id, ygr_u64);
    ((fn_t)ygr_vtable_entry(ev, 0x88u))(ev, ts);
}

static inline ygr_u32 ygr_vcall_ev_get_int(ygr_id ev, ygr_u32 field, ygr_u32 opts) {
    typedef ygr_u32 (*fn_t)(ygr_id, ygr_u32, ygr_u32);
    return ((fn_t)ygr_vtable_entry(ev, 0xB8u))(ev, field, opts);
}

static inline void ygr_vcall_ev_set_int(ygr_id ev, ygr_u32 field, ygr_u32 val, ygr_u32 opts) {
    typedef void (*fn_t)(ygr_id, ygr_u32, ygr_u32, ygr_u32);
    ((fn_t)ygr_vtable_entry(ev, 0xC0u))(ev, field, val, opts);
}

static inline void ygr_vcall_ev_set_float(ygr_id ev, ygr_u32 field, ygr_u32 val, ygr_u32 opts) {
    typedef void (*fn_t)(ygr_id, ygr_u32, ygr_u32, ygr_u32);
    ((fn_t)ygr_vtable_entry(ev, 0xD0u))(ev, field, val, opts);
}

static inline void ygr_super_free(ygr_id self) {
    typedef void (*fn_t)(ygr_id);
    ((fn_t)ygr_super_entry(0x70u))(self);
}

static inline ygr_u32 ygr_super_set_properties(ygr_id self, ygr_id props) {
    typedef ygr_u32 (*fn_t)(ygr_id, ygr_id);
    return ((fn_t)ygr_super_entry(0x160u))(self, props);
}

static inline ygr_u32 ygr_super_call_platform_fn(ygr_id self, ygr_id name, ygr_u32 wait,
                                                 ygr_id a, ygr_id b, ygr_id c, ygr_id d) {
    typedef ygr_u32 (*fn_t)(ygr_id, ygr_id, ygr_u32, ygr_id, ygr_id, ygr_id, ygr_id);
    return ((fn_t)ygr_super_entry(0x3A8u))(self, name, wait, a, b, c, d);
}

static inline ygr_u32 ygr_super_handle_start(ygr_id self, ygr_id provider) {
    typedef ygr_u32 (*fn_t)(ygr_id, ygr_id);
    return ((fn_t)ygr_super_entry(0x540u))(self, provider);
}

static inline void ygr_super_handle_stop(ygr_id self, ygr_id provider) {
    typedef void (*fn_t)(ygr_id, ygr_id);
    ((fn_t)ygr_super_entry(0x548u))(self, provider);
}

/* ---- Driver runtime context & internal helpers ---- */

typedef struct {
    ygr_id        spu;
    ygr_id        iface;
    ygr_id        notifier;
    ygr_id        sensor_slots[YGR_SLOT_COUNT];
    ygr_id        all_elements;
    ygr_id        button_elements;
    ygr_u64       stamp_ns;
    ygr_u8        stopping;
    ygr_spu_fsm_t fsm;
} ygr_driver_ctx_t;

static inline ygr_driver_ctx_t **ygr_ctx_slot(ygr_id self) {
    return (ygr_driver_ctx_t **)((ygr_u8 *)self + ygr_abi.state_offset);
}

static inline ygr_driver_ctx_t *ygr_ctx_acquire(ygr_id self) {
    return __atomic_load_n(ygr_ctx_slot(self), __ATOMIC_ACQUIRE);
}

static inline void ygr_ctx_release_resources(ygr_driver_ctx_t *ctx) {
    if (ctx->notifier) {
        ygr_vcall_notifier_remove(ctx->notifier);
        ctx->notifier = 0;
    }
    for (ygr_u32 i = 0u; i < YGR_SLOT_COUNT; i++) {
        ygr_vcall_release(ctx->sensor_slots[i]);
        ctx->sensor_slots[i] = 0;
    }
    ygr_vcall_release(ctx->all_elements);
    ctx->all_elements = 0;
    ygr_vcall_release(ctx->button_elements);
    ctx->button_elements = 0;
}

static inline ygr_id ygr_dict_typed_get(ygr_id dict, const char *key, const void *meta) {
    return ygr_abi.safe_meta_cast(ygr_vcall_dict_object(dict, key), meta);
}

static void ygr_stamp_property(ygr_id self, ygr_u64 *out_ns, const char *prop_name) {
    ygr_abi.abs_time_to_ns(ygr_abi.mach_abs_time(), out_ns);
    (void)ygr_vcall_set_prop_u64(self, prop_name, *out_ns, 64u);
}

static void ygr_bind_hid_elements(ygr_driver_ctx_t *ctx, ygr_id elem_array) {
    ctx->all_elements = ygr_abi.os_array_with_capacity(0u);
    ctx->button_elements = ygr_abi.os_array_with_capacity(0u);
    if (!ctx->all_elements || !ctx->button_elements) {
        return;
    }

    const ygr_u32 count = ygr_vcall_collection_count(elem_array);
    for (ygr_u32 i = 0u; i < count; i++) {
        ygr_id elem = ygr_abi.safe_meta_cast(ygr_vcall_array_at(elem_array, i), ygr_abi.meta_hid_elem);
        if (!elem || ygr_vcall_elem_type(elem) != 0u) {
            continue;
        }

        const struct ygr_hid_binding_spec *spec =
            ygr_lookup_hid_binding(ygr_vcall_elem_page(elem), ygr_vcall_elem_usage(elem));
        if (spec) {
            if (spec->kind == YGR_BIND_BUTTON_LIST) {
                (void)ygr_vcall_array_append(ctx->button_elements, elem);
            } else if (spec->kind == YGR_BIND_SENSOR_SLOT && spec->slot_index < YGR_SLOT_COUNT) {
                ygr_vcall_retain(elem);
                ygr_vcall_release(ctx->sensor_slots[spec->slot_index]);
                ctx->sensor_slots[spec->slot_index] = elem;
                if (spec->enable_policy) {
                    ygr_vcall_elem_set_policy(elem, 1u);
                }
            }
        }
        (void)ygr_vcall_array_append(ctx->all_elements, elem);
    }
}

static ygr_u32 ygr_maggie_ready_gated(ygr_id self, ygr_id notifier) {
    ygr_driver_ctx_t *ctx = ygr_ctx_acquire(self);
    if (ctx && !__atomic_load_n(&ctx->stopping, __ATOMIC_ACQUIRE) && ctx->spu) {
        const ygr_u8 ready_byte = 1u;
        ygr_stamp_property(self, &ctx->stamp_ns, "maggie_ready_ts");
        const ygr_u32 rc = ygr_abi.spu_set_prop_async(
            ctx->spu, YGR_SPU_PROP_MAGGIE_READY, &ready_byte, sizeof(ready_byte), 0, 0, 0u);
        if (rc != kIOReturnSuccess) {
            ygr_abi.io_log("ygr_spu_button: maggie ready notify failed 0x%x\n", rc);
        } else {
            ctx->fsm.maggie_ready = 1;
        }
    }
    if (notifier) {
        ygr_vcall_notifier_disable(notifier);
    }
    return kIOReturnSuccess;
}

static ygr_u32 ygr_maggie_published_cb(ygr_id target, ygr_id ref, ygr_id service, ygr_id notifier) {
    (void)ref;
    (void)service;
    if (!target) {
        if (notifier) {
            ygr_vcall_notifier_disable(notifier);
        }
        return 1u;
    }
    ygr_id gate = *(ygr_id *)((ygr_u8 *)target + ygr_abi.gate_offset);
    if (gate) {
        (void)ygr_vcall_gate_run(gate, (ygr_id)ygr_maggie_ready_gated, notifier, 0, 0, 0);
    } else if (notifier) {
        ygr_vcall_notifier_disable(notifier);
    }
    return 1u;
}

static void ygr_cb_emit_biometric(void *ctx, ygr_u64 ts, ygr_u32 phase) {
    ygr_vcall_self_biometric((ygr_id)ctx, ts, phase, 1u, 0u);
}

static void ygr_cb_emit_key(void *ctx, ygr_u64 ts, ygr_u32 page, ygr_u32 usage,
                            ygr_u32 down, ygr_u32 press_cnt, ygr_u32 long_press,
                            ygr_u32 click_stage, ygr_u32 flags) {
    ygr_vcall_self_key((ygr_id)ctx, ts, page, usage, down, press_cnt, long_press, click_stage, flags);
}

static void ygr_cb_emit_force(void *ctx, ygr_u64 ts, ygr_u32 f1, ygr_u32 f2) {
    ygr_vcall_self_force((ygr_id)ctx, ts, f1, f2, 0u);
}

static const ygr_spu_emit_ops_t k_ygr_emit_ops = {
    ygr_cb_emit_biometric,
    ygr_cb_emit_key,
    ygr_cb_emit_force,
};

static ygr_u32 ygr_apply_global_config(ygr_driver_ctx_t *ctx, ygr_id gdict) {
    ygr_id feel_num = ygr_dict_typed_get(gdict, "GlobalForceFeel", ygr_abi.meta_os_num);
    if (!feel_num) {
        return kIOReturnBadArgument;
    }

    ygr_spu_global_packet_t pkt = {0u, 0u};
    pkt.force_feel = ygr_vcall_number_u32(feel_num);

    ygr_id stages_num = ygr_dict_typed_get(gdict, "GlobalNumStages", ygr_abi.meta_os_num);
    if (stages_num) {
        pkt.num_stages = ygr_vcall_number_u32(stages_num);
    }

    const ygr_u32 rc = ygr_abi.spu_set_prop(
        ctx->spu, YGR_SPU_PROP_GLOBAL_CONFIG, &pkt, sizeof(pkt), 0u);
    if (rc != kIOReturnSuccess) {
        ygr_abi.io_log("ygr_spu_button: global config failed 0x%x\n", rc);
    }
    return rc;
}

static ygr_bool ygr_parse_state_entry(ygr_id entry, ygr_spu_state_msg_t *out_msg, ygr_bool *out_has_enable) {
    __builtin_memset(out_msg, 0, sizeof(*out_msg));
    *out_has_enable = 0;

    ygr_id num = ygr_dict_typed_get(entry, "StateButtonState", ygr_abi.meta_os_num);
    if (num) {
        out_msg->state = ygr_vcall_number_u32(num);
        if (out_msg->state > YGR_STATE_INDEX_MAX) {
            return 0;
        }
    }
    if ((num = ygr_dict_typed_get(entry, "StateSlot", ygr_abi.meta_os_num))) {
        out_msg->cfg.slot = ygr_vcall_number_u32(num);
    }
    if ((num = ygr_dict_typed_get(entry, "StateGain", ygr_abi.meta_os_num))) {
        out_msg->cfg.gain = ygr_vcall_number_u32(num);
    }
    if ((num = ygr_dict_typed_get(entry, "StateSpeed", ygr_abi.meta_os_num))) {
        out_msg->speed = ygr_vcall_number_u32(num);
        if (out_msg->speed > YGR_SPEED_INDEX_MAX) {
            return 0;
        }
    }
    if ((num = ygr_dict_typed_get(entry, "StateMinTime", ygr_abi.meta_os_num))) {
        out_msg->cfg.min_time = ygr_vcall_number_u64(num);
    }
    if ((num = ygr_dict_typed_get(entry, "StateMaxTime", ygr_abi.meta_os_num))) {
        out_msg->cfg.max_time = ygr_vcall_number_u64(num);
    }

    ygr_id enable_obj = ygr_dict_typed_get(entry, "StateEnable", ygr_abi.meta_os_bool);
    if (enable_obj) {
        out_msg->cfg.enable = (ygr_u8)(ygr_vcall_bool_value(enable_obj) & 1u);
        *out_has_enable = 1;
    }
    return 1;
}

static ygr_u32 ygr_sync_click_speed_enable(ygr_driver_ctx_t *ctx, ygr_u32 state_idx) {
    ygr_u32 last_rc = kIOReturnSuccess;
    for (ygr_u32 tier = 0u; tier < YGR_SPEED_TIER_CNT; tier++) {
        ygr_spu_state_msg_t sync_pkt;
        sync_pkt.state = state_idx;
        sync_pkt.speed = tier;
        sync_pkt.cfg = ctx->fsm.table[state_idx][tier];
        last_rc = ygr_abi.spu_set_prop(
            ctx->spu, YGR_SPU_PROP_STATE_CONFIG, &sync_pkt, sizeof(sync_pkt), 0u);
        if (last_rc != kIOReturnSuccess) {
            ygr_abi.io_log("ygr_spu_button: enable sync state %u speed %u failed 0x%x\n",
                           state_idx, tier, last_rc);
        }
    }
    return last_rc;
}

static ygr_u32 ygr_apply_config_gated(ygr_id self, ygr_id props) {
    ygr_driver_ctx_t *ctx = *ygr_ctx_slot(self);
    ygr_id dict = ygr_abi.safe_meta_cast(props, ygr_abi.meta_os_dict);
    if (!ctx || !dict) {
        return kIOReturnBadArgument;
    }

    ygr_u32 rc = kIOReturnBadArgument;
    ygr_id global_dict = ygr_dict_typed_get(dict, "GlobalConfig", ygr_abi.meta_os_dict);
    if (global_dict) {
        rc = ygr_apply_global_config(ctx, global_dict);
        if (rc == kIOReturnBadArgument) {
            return rc;
        }
    }

    ygr_id raw_states = ygr_vcall_dict_object(dict, "StateConfig");
    if (!raw_states) {
        return rc;
    }
    ygr_id state_arr = ygr_abi.safe_meta_cast(raw_states, ygr_abi.meta_os_arr);
    const ygr_u32 entry_cnt = state_arr ? ygr_vcall_collection_count(state_arr) : 0u;
    if (entry_cnt == 0u) {
        return kIOReturnBadArgument;
    }
    if (!ctx->fsm.configured) {
        ygr_stamp_property(self, &ctx->stamp_ns, "first_bhfassets_ts");
    }

    for (ygr_u32 i = 0u; i < entry_cnt; i++) {
        ygr_id entry = ygr_abi.safe_meta_cast(ygr_vcall_array_at(state_arr, i), ygr_abi.meta_os_dict);
        if (!entry) {
            continue;
        }

        ygr_spu_state_msg_t msg;
        ygr_bool has_enable = 0;
        if (!ygr_parse_state_entry(entry, &msg, &has_enable)) {
            return kIOReturnBadArgument;
        }

        rc = ygr_abi.spu_set_prop(ctx->spu, YGR_SPU_PROP_STATE_CONFIG, &msg, sizeof(msg), 0u);
        if (rc != kIOReturnSuccess) {
            ygr_abi.io_log("ygr_spu_button: state %u speed %u failed 0x%x\n", msg.state, msg.speed, rc);
        }

        ygr_bool enable_changed = 0;
        ygr_spu_fsm_apply_state(&ctx->fsm, &msg, has_enable, &enable_changed);
        if (enable_changed) {
            rc = ygr_sync_click_speed_enable(ctx, msg.state);
        }
    }
    return rc;
}

static inline void ygr_submit_and_release(ygr_id self, ygr_id ev) {
    if (ev) {
        ygr_vcall_dispatch_event(self, ev, 0u);
        ygr_vcall_release(ev);
    }
}

/* ==================== Exported IOKit Vtable Hooks ==================== */

ygr_u32 ygr_spu_handle_start(ygr_id self, ygr_id provider) {
    if (!(ygr_super_handle_start(self, provider) & 1u)) {
        return 0u;
    }

    ygr_driver_ctx_t *ctx = ygr_abi.io_malloc_zero(sizeof(*ctx));
    if (!ctx) {
        return 0u;
    }

    ctx->iface = ygr_abi.safe_meta_cast(provider, ygr_abi.meta_hid_iface);
    ygr_id elems = 0;
    ygr_bool started = 0;

    if (ctx->iface) {
        ygr_id parent = ygr_vcall_provider(provider);
        if (parent) {
            parent = ygr_vcall_provider(parent);
        }
        ctx->spu = ygr_abi.safe_meta_cast(parent, ygr_abi.meta_spu_iface);
        if (ctx->spu) {
            elems = ygr_vcall_copy_elements(ctx->iface, 0, 0u);
        }
    }

    if (elems) {
        ygr_bind_hid_elements(ctx, elems);
        started = (ctx->all_elements != 0) &&
                  (ctx->button_elements != 0) &&
                  (ygr_abi.register_fn_parent(ctx->spu, self) == kIOReturnSuccess);
        ygr_vcall_release(elems);
    }

    if (!started) {
        ygr_ctx_release_resources(ctx);
        ygr_abi.io_free(ctx, sizeof(*ctx));
        ygr_abi.io_log("ygr_spu_button: start failed\n");
        return 0u;
    }

    __atomic_store_n(ygr_ctx_slot(self), ctx, __ATOMIC_RELEASE);

    ygr_id dep_data = ygr_abi.safe_meta_cast(
        ygr_vcall_reg_property(ctx->spu, "dependency-name"),
        ygr_abi.meta_os_data);
    const char *dep_name = dep_data ? ygr_vcall_data_bytes(dep_data) : 0;
    if (dep_name && *dep_name) {
        ygr_id matching = ygr_abi.service_matching(dep_name, 0);
        if (matching) {
            ctx->notifier = ygr_abi.add_matching_notif(
                *ygr_abi.sym_first_publish,
                matching,
                (ygr_id)ygr_maggie_published_cb,
                self, 0, 0);
        }
    }
    return 1u;
}

void ygr_spu_handle_stop(ygr_id self, ygr_id provider) {
    ygr_driver_ctx_t *ctx = ygr_ctx_acquire(self);
    if (ctx) {
        __atomic_store_n(&ctx->stopping, 1u, __ATOMIC_RELEASE);
        if (ctx->notifier) {
            ygr_vcall_notifier_disable(ctx->notifier);
            ygr_vcall_notifier_remove(ctx->notifier);
            ctx->notifier = 0;
        }
    }
    ygr_super_handle_stop(self, provider);
}

void ygr_spu_free(ygr_id self) {
    ygr_driver_ctx_t *ctx = *ygr_ctx_slot(self);
    if (ctx) {
        *ygr_ctx_slot(self) = 0;
        ygr_ctx_release_resources(ctx);
        ygr_abi.io_free(ctx, sizeof(*ctx));
    }
    ygr_super_free(self);
}

ygr_u32 ygr_spu_call_platform_fn(ygr_id self, ygr_id name, ygr_u32 wait,
                                 ygr_id a, ygr_id b, ygr_id c, ygr_id d) {
    if (ygr_abi.sym_call_function && name == *ygr_abi.sym_call_function) {
        return kIOReturnBadArgument;
    }
    return ygr_super_call_platform_fn(self, name, wait, a, b, c, d);
}

ygr_u32 ygr_spu_set_properties(ygr_id self, ygr_id props) {
    ygr_id gate = *(ygr_id *)((ygr_u8 *)self + ygr_abi.gate_offset);
    if (gate) {
        (void)ygr_vcall_gate_run(gate, (ygr_id)ygr_apply_config_gated, props, 0, 0, 0);
    }
    return ygr_super_set_properties(self, props);
}

void ygr_spu_handle_report(ygr_id self, ygr_u64 ts, ygr_id report, ygr_u32 type, ygr_u32 rid) {
    const ygr_u32 handled = ygr_abi.hid_handle_report(self, ts, report, type, rid);
    ygr_driver_ctx_t *ctx = ygr_ctx_acquire(self);
    if (type != 0u || !handled || !ctx || !report || ygr_vcall_report_length(report) == 1u) {
        return;
    }

    ygr_aux_sample_t aux;
    __builtin_memset(&aux, 0, sizeof(aux));

    ygr_id prox = ctx->sensor_slots[YGR_SLOT_PROXIMITY];
    if (prox) {
        aux.has_prox = 1u;
        aux.prox_cur = ygr_vcall_elem_value(prox);
        aux.prox_prev = ygr_vcall_elem_prev_value(prox);
        if (aux.prox_cur != aux.prox_prev) {
            aux.prox_phase = ygr_vcall_elem_phase_value(prox);
        }
    }

    ygr_id force_a = ctx->sensor_slots[YGR_SLOT_FORCE_PRIMARY];
    ygr_id force_b = ctx->sensor_slots[YGR_SLOT_FORCE_SECONDARY];
    if (force_a && force_b) {
        aux.has_force = 1u;
        aux.force_a = ygr_vcall_elem_value(force_a);
        aux.force_a_prev = ygr_vcall_elem_prev_value(force_a);
        aux.force_b = ygr_vcall_elem_value(force_b);
        aux.force_b_prev = ygr_vcall_elem_prev_value(force_b);
    }

    ygr_btn_sample_t samples[YGR_MAX_BUTTON_LIST];
    ygr_u32 sample_cnt = 0u;
    if (ctx->button_elements) {
        ygr_u32 btn_cnt = ygr_vcall_collection_count(ctx->button_elements);
        if (btn_cnt > YGR_MAX_BUTTON_LIST) {
            btn_cnt = YGR_MAX_BUTTON_LIST;
        }

        const ygr_u32 press_cur = ygr_vcall_elem_value(ctx->sensor_slots[YGR_SLOT_PRESS_COUNT]);
        const ygr_u32 press_prev = ygr_vcall_elem_prev_value(ctx->sensor_slots[YGR_SLOT_PRESS_COUNT]);
        const ygr_u32 lp_cur = ygr_vcall_elem_value(ctx->sensor_slots[YGR_SLOT_LONG_PRESS]);
        const ygr_u32 lp_prev = ygr_vcall_elem_prev_value(ctx->sensor_slots[YGR_SLOT_LONG_PRESS]);
        const ygr_u32 stage_cur = ygr_vcall_elem_value(ctx->sensor_slots[YGR_SLOT_CLICK_STAGE]);
        const ygr_u32 stage_prev = ygr_vcall_elem_prev_value(ctx->sensor_slots[YGR_SLOT_CLICK_STAGE]);
        const ygr_u32 speed_cur = ygr_vcall_elem_value(ctx->sensor_slots[YGR_SLOT_SPEED_CLICK]);
        const ygr_u32 speed_prev = ygr_vcall_elem_prev_value(ctx->sensor_slots[YGR_SLOT_SPEED_CLICK]);

        for (ygr_u32 i = 0u; i < btn_cnt; i++) {
            ygr_id elem = ygr_abi.safe_meta_cast(
                ygr_vcall_array_at(ctx->button_elements, i),
                ygr_abi.meta_hid_elem);
            if (!elem) {
                continue;
            }
            ygr_btn_sample_t *dst = &samples[sample_cnt++];
            dst->page = ygr_vcall_elem_page(elem);
            dst->usage = ygr_vcall_elem_usage(elem);
            dst->value = ygr_vcall_elem_value(elem);
            dst->prev_value = ygr_vcall_elem_prev_value(elem);
            dst->press_cnt = press_cur;
            dst->prev_press_cnt = press_prev;
            dst->long_press = lp_cur;
            dst->prev_long_press = lp_prev;
            dst->click_stage = stage_cur;
            dst->prev_click_stage = stage_prev;
            dst->speed_click = speed_cur;
            dst->prev_speed_click = speed_prev;
        }
    }

    ygr_spu_fsm_dispatch(&ctx->fsm, &k_ygr_emit_ops, self, ts, &aux, samples, sample_cnt);
}

void ygr_spu_dispatch_biometric(ygr_id self, ygr_u64 ts, ygr_u32 val, ygr_u32 type, ygr_u32 opts) {
    (void)opts;
    ygr_submit_and_release(self, ygr_abi.make_biometric_ev(ts, val, type, 0u));
}

void ygr_spu_dispatch_key(ygr_id self, ygr_u64 ts, ygr_u32 page, ygr_u32 usage,
                          ygr_u32 down, ygr_u32 press_cnt, ygr_u32 long_press,
                          ygr_u32 click_stage, ygr_u32 opts) {
    ygr_id ev = ygr_abi.make_keyboard_press_ev(
        ts, page, usage, down != 0u, (ygr_u8)press_cnt,
        long_press != 0u, click_stage, opts | 0x1000u);
    ygr_submit_and_release(self, ev);
}

void ygr_spu_dispatch_force(ygr_id self, ygr_u64 ts, ygr_u32 f1, ygr_u32 f2, ygr_u32 opts) {
    ygr_id ev = ygr_abi.make_ev_with_type(0x20u, opts);
    if (!ev) {
        return;
    }
    ygr_vcall_ev_set_timestamp(ev, ts);
    ygr_vcall_ev_set_int(ev, 0x200002u, f1, 0u);
    ygr_vcall_ev_set_float(ev, 0x200001u, f2, 0u);
    ygr_submit_and_release(self, ev);
}

ygr_id ygr_spu_copy_event(ygr_id self, ygr_u32 type, ygr_id match, ygr_u32 opts) {
    (void)opts;
    ygr_driver_ctx_t *ctx = ygr_ctx_acquire(self);
    if (type != 3u || !match || !ctx || !ctx->button_elements) {
        return 0;
    }

    const ygr_u32 want_page = ygr_vcall_ev_get_int(match, 0x30000u, 0u);
    const ygr_u32 want_usage = ygr_vcall_ev_get_int(match, 0x30001u, 0u);
    const ygr_u32 btn_cnt = ygr_vcall_collection_count(ctx->button_elements);

    for (ygr_u32 i = 0u; i < btn_cnt; i++) {
        ygr_id elem = ygr_abi.safe_meta_cast(
            ygr_vcall_array_at(ctx->button_elements, i),
            ygr_abi.meta_hid_elem);
        if (!elem) {
            continue;
        }
        if (ygr_vcall_elem_page(elem) == want_page && ygr_vcall_elem_usage(elem) == want_usage) {
            return ygr_abi.make_keyboard_ev(
                ygr_vcall_elem_timestamp(elem),
                want_page,
                want_usage,
                ygr_vcall_elem_value(elem) != 0u,
                0u);
        }
    }
    return 0;
}

ygr_u32 ygr_spu_power_noop(ygr_id self) {
    (void)self;
    return kIOReturnSuccess;
}
#endif

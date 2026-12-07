/*
 * Host unit tests for firmware/components/coop_core (software only; no hardware).
 * Build and run:  make -C firmware/test/host
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "coop_config.h"
#include "door_fsm.h"
#include "energy_policy.h"
#include "motion_profile.h"
#include "tmc2209_proto.h"

static int s_fail, s_pass;
#define CHECK(c)                                                                \
    do {                                                                        \
        if (c) {                                                                \
            s_pass++;                                                           \
        } else {                                                                \
            s_fail++;                                                           \
            fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #c);        \
        }                                                                       \
    } while (0)

/* ---------------- config ---------------- */
static void test_config(void)
{
    coop_config_t c;
    coop_config_defaults(&c);
    CHECK(coop_config_validate(&c) == NULL);
    uint32_t m = coop_config_missing(&c);
    CHECK(m & CFG_MISSING_HALL_POLARITY);
    CHECK(m & CFG_MISSING_DIRECTION);
    CHECK(m & CFG_MISSING_SHAFT);
    CHECK(m & CFG_MISSING_TRAVEL);
    CHECK(m & CFG_MISSING_RELEASE);
    CHECK(m & CFG_MISSING_MOTION_VERIFY);

    CHECK(coop_config_set(&c, "hall_l_active_level", "0"));
    CHECK(coop_config_set(&c, "dir_open_level", "1"));
    CHECK(coop_config_set(&c, "shaft_mode", "3"));
    CHECK(coop_config_set(&c, "travel_steps_left", "30000"));
    CHECK(coop_config_set(&c, "travel_steps_right", "29000"));
    CHECK(coop_config_set(&c, "release_steps", "1600"));
    CHECK(coop_config_set(&c, "motion_verified", "1"));
    CHECK(coop_config_missing(&c) == 0);
    CHECK(coop_config_validate(&c) == NULL);
    CHECK(coop_config_master_travel(&c) == 30000);

    CHECK(!coop_config_set(&c, "no_such_key", "1"));
    CHECK(!coop_config_set(&c, "hall_l_active_level", "256"));
    CHECK(!coop_config_set(&c, "microsteps", "-1"));
    CHECK(!coop_config_set(&c, "microsteps", "12x"));

    CHECK(coop_config_set(&c, "run_current_ma_rms", "900"));
    CHECK(coop_config_validate(&c) != NULL); /* above motor rating */
    coop_config_defaults(&c);
    CHECK(coop_config_set(&c, "microsteps", "12"));
    CHECK(coop_config_validate(&c) != NULL);

    const char *k;
    uint32_t    v;
    unsigned    n = 0;
    while (coop_config_get(&c, n, &k, &v)) n++;
    CHECK(n > 20);
}

/* ---------------- TMC2209 ---------------- */
static uint8_t bitrev8(uint8_t b)
{
    uint8_t r = 0;
    for (int i = 0; i < 8; i++) r |= (uint8_t)(((b >> i) & 1) << (7 - i));
    return r;
}

/* Independent formulation: CRC-8 poly 0x07, init 0, MSB-first over bit-reversed bytes. */
static uint8_t crc_ref(const uint8_t *d, unsigned n)
{
    uint8_t crc = 0;
    for (unsigned i = 0; i < n; i++) {
        crc ^= bitrev8(d[i]);
        for (int j = 0; j < 8; j++) crc = (crc & 0x80) ? (uint8_t)((crc << 1) ^ 0x07) : (uint8_t)(crc << 1);
    }
    return crc;
}

static void test_tmc(void)
{
    srand(1);
    for (int t = 0; t < 2000; t++) {
        uint8_t buf[7];
        for (int i = 0; i < 7; i++) buf[i] = (uint8_t)rand();
        CHECK(tmc_crc8(buf, 7) == crc_ref(buf, 7));
    }

    uint8_t w[8];
    tmc_build_write(w, 1, TMC_REG_GCONF, 0x000001C4);
    CHECK(w[0] == 0x05 && w[1] == 1 && w[2] == 0x80);
    CHECK(w[3] == 0x00 && w[4] == 0x00 && w[5] == 0x01 && w[6] == 0xC4);
    CHECK(w[7] == tmc_crc8(w, 7));

    uint8_t r[4];
    tmc_build_read_req(r, 0, TMC_REG_IOIN);
    CHECK(r[0] == 0x05 && r[1] == 0 && r[2] == 0x06 && r[3] == tmc_crc8(r, 3));

    uint8_t reply[8] = {0x05, 0xFF, 0x06, 0x21, 0x00, 0x01, 0x40, 0};
    reply[7] = tmc_crc8(reply, 7);
    uint32_t v = 0;
    CHECK(tmc_parse_reply(reply, 0x06, &v) && v == 0x21000140);
    CHECK((v >> 24) == TMC_IOIN_VERSION_2209);
    CHECK(!tmc_parse_reply(reply, 0x00, &v));
    reply[5] ^= 1;
    CHECK(!tmc_parse_reply(reply, 0x06, &v));

    tmc_current_t cur;
    CHECK(tmc_current_from_ma(450, 110, &cur));
    CHECK(cur.actual_ma_rms <= 450 && cur.actual_ma_rms > 380);
    CHECK(cur.vsense == true && cur.cs == 13);
    CHECK(tmc_current_from_ma(670, 110, &cur) && cur.actual_ma_rms <= 670);
    CHECK(!tmc_current_from_ma(5, 110, &cur)); /* below the smallest step */

    uint8_t mres;
    CHECK(tmc_mres_from_microsteps(16, &mres) && mres == 4);
    CHECK(tmc_mres_from_microsteps(256, &mres) && mres == 0);
    CHECK(tmc_mres_from_microsteps(1, &mres) && mres == 8);
    CHECK(!tmc_mres_from_microsteps(3, &mres));

    uint32_t g = tmc_gconf_value(true, true);
    CHECK(g & TMC_GCONF_PDN_DISABLE);
    CHECK(g & TMC_GCONF_MSTEP_REG_SEL);
    CHECK(g & TMC_GCONF_SHAFT);
    CHECK(g & TMC_GCONF_EN_SPREADCYCLE);
    CHECK(!(g & TMC_GCONF_I_SCALE_ANALOG));
    CHECK(!(tmc_gconf_value(false, false) & TMC_GCONF_SHAFT));

    uint32_t ch = tmc_chopconf_value(4, true);
    CHECK(((ch >> 24) & 0xF) == 4);
    CHECK(ch & (1u << 17));
    CHECK((ch & 0xF) == 3);
    CHECK(tmc_ihold_irun_value(13, 13, 1) == (13u | (13u << 8) | (1u << 16)));
}

/* ---------------- motion profile ---------------- */
typedef struct {
    uint64_t ticks;
    uint32_t m, s;
    uint32_t min_gap_m;
    uint32_t max_v_seen;
} sim_t;

static sim_t run(mp_state_t *mp, uint64_t stop_at_tick)
{
    sim_t    r       = {0, 0, 0, 0xFFFFFFFF, 0};
    uint64_t last_m  = 0;
    int      first_m = 1;
    while (!mp->finished && r.ticks < 100000000ull) {
        if (stop_at_tick && r.ticks == stop_at_tick) mp_request_stop(mp);
        uint32_t o = mp_tick(mp);
        if (mp->v > r.max_v_seen) r.max_v_seen = mp->v;
        if (o & MP_STEP_MASTER) {
            if (!first_m && r.ticks - last_m < r.min_gap_m) r.min_gap_m = (uint32_t)(r.ticks - last_m);
            first_m = 0;
            last_m  = r.ticks;
            r.m++;
        }
        if (o & MP_STEP_SLAVE) r.s++;
        r.ticks++;
    }
    return r;
}

static void test_motion(void)
{
    mp_state_t mp;
    const uint32_t tick = 25000;

    CHECK(!mp_plan(&mp, 0, 0, 200, 1600, 1600, tick));
    CHECK(!mp_plan(&mp, 10, 11, 200, 1600, 1600, tick));     /* slave > master */
    CHECK(!mp_plan(&mp, 10, 10, 200, 20000, 1600, tick));    /* above tick/2 */
    CHECK(!mp_plan(&mp, 10, 10, 2000, 1600, 1600, tick));    /* start > max */

    CHECK(mp_plan(&mp, 30000, 29000, 200, 1600, 1600, tick));
    uint64_t bound = mp_worst_case_ticks(&mp);
    sim_t    r     = run(&mp, 0);
    CHECK(r.m == 30000);
    CHECK(r.s == 29000);
    CHECK(r.min_gap_m >= 2);
    CHECK(r.max_v_seen <= mp.v_max);
    CHECK(r.ticks <= bound);
    /* Roughly: 30000 steps at <=1600 sps takes >= 18.75 s */
    CHECK(r.ticks >= (uint64_t)30000 * tick / 1600);
    /* ends near start speed (decelerated) */
    CHECK((uint64_t)mp.v * 100 <= (uint64_t)mp.v_start * 105);

    /* Equal travel: both channels step identically. */
    CHECK(mp_plan(&mp, 5000, 5000, 200, 3000, 4000, tick));
    r = run(&mp, 0);
    CHECK(r.m == 5000 && r.s == 5000);

    /* Very short move. */
    CHECK(mp_plan(&mp, 1, 1, 200, 1600, 1600, tick));
    r = run(&mp, 0);
    CHECK(r.m == 1 && r.s == 1);

    /* Controlled stop part way: finishes early, after decelerating. */
    CHECK(mp_plan(&mp, 30000, 30000, 200, 1600, 1600, tick));
    r = run(&mp, 5ull * tick); /* request stop after 5 s */
    CHECK(mp.finished);
    CHECK(r.m < 30000 && r.m > 0);
    CHECK(mp.master_done == r.m && mp.slave_done == r.s);
    CHECK(r.s <= r.m && r.m - r.s <= 1);

    /* Max speed is reached on a long move at 16 microsteps, 1600 sps. */
    CHECK(mp_plan(&mp, 30000, 30000, 200, 1600, 1600, tick));
    r = run(&mp, 0);
    CHECK(r.max_v_seen == mp.v_max);
}

/* ---------------- energy ---------------- */
static void test_energy(void)
{
    batt_thresholds_t t = {.critical_mv = 3300, .low_mv = 3500, .hyst_mv = 100};
    CHECK(energy_update(BATT_NORMAL, false, 4000, &t) == BATT_UNKNOWN);
    CHECK(energy_update(BATT_UNKNOWN, true, 4000, &t) == BATT_NORMAL);
    CHECK(energy_update(BATT_NORMAL, true, 3499, &t) == BATT_LOW);
    CHECK(energy_update(BATT_LOW, true, 3550, &t) == BATT_LOW);   /* within hysteresis */
    CHECK(energy_update(BATT_LOW, true, 3600, &t) == BATT_NORMAL);
    CHECK(energy_update(BATT_LOW, true, 3299, &t) == BATT_CRITICAL);
    CHECK(energy_update(BATT_CRITICAL, true, 3350, &t) == BATT_CRITICAL);
    CHECK(energy_update(BATT_CRITICAL, true, 3400, &t) == BATT_LOW);
    CHECK(energy_update(BATT_CRITICAL, true, 3700, &t) == BATT_NORMAL);

    /* 4.2 V battery -> ~737 mV at ADC node (reference section 9) */
    CHECK(energy_batt_mv_from_adc_mv(737, 10000) == 4200);
    CHECK(energy_batt_mv_from_adc_mv(737, 10100) == 4242);
    CHECK(energy_percent_estimate(3000) == 0);
    CHECK(energy_percent_estimate(4200) == 100);
    CHECK(energy_percent_estimate(3725) == 50);
}

/* ---------------- door FSM ---------------- */
static const door_guards_t G_OK = {.commissioned = true, .battery_ok_to_move = true, .obstruction_input_active = false};

static door_action_t ev(door_fsm_t *f, door_event_type_t t, int32_t pos, const door_guards_t *g)
{
    door_event_t e = {.type = t, .source = SRC_INTERNAL, .pos = pos};
    return door_fsm_handle(f, &e, g);
}

static void test_fsm(void)
{
    door_fsm_t    f;
    door_action_t a;
    const int32_t T = 30000;

    /* Boot: unknown position, every move rejected, no automatic movement. */
    door_fsm_init(&f, T, 0);
    CHECK(f.state == DOOR_UNKNOWN && !f.pos_valid);
    a = ev(&f, DEV_CMD_CLOSE, 0, &G_OK);
    CHECK(a.type == DACT_REJECT && a.reject == REJ_POSITION_UNKNOWN);
    a = ev(&f, DEV_CMD_TOGGLE, 0, &G_OK);
    CHECK(a.type == DACT_REJECT);
    CHECK(door_fsm_lift_pct(&f) == 0xFF);

    /* Not commissioned blocks moves even with a reference. */
    door_guards_t g = G_OK;
    g.commissioned  = false;
    a = ev(&f, DEV_CMD_REF_CLOSED, 0, &g);
    CHECK(a.type == DACT_NONE && f.state == DOOR_CLOSED && f.pos_valid);
    a = ev(&f, DEV_CMD_OPEN, 0, &g);
    CHECK(a.type == DACT_REJECT && a.reject == REJ_NOT_COMMISSIONED);

    /* Normal open. */
    a = ev(&f, DEV_CMD_OPEN, 0, &G_OK);
    CHECK(a.type == DACT_MOVE && a.target == T && f.state == DOOR_OPENING);
    a = ev(&f, DEV_CMD_OPEN, 0, &G_OK); /* duplicate coalesced */
    CHECK(a.type == DACT_NONE);
    a = ev(&f, DEV_MOTION_DONE, T, &G_OK);
    CHECK(f.state == DOOR_OPEN && door_fsm_lift_pct(&f) == 0);

    /* Battery guard. */
    g = G_OK;
    g.battery_ok_to_move = false;
    a = ev(&f, DEV_CMD_CLOSE, 0, &g);
    CHECK(a.type == DACT_REJECT && a.reject == REJ_BATTERY);

    /* Obstruction present blocks close. */
    g = G_OK;
    g.obstruction_input_active = true;
    a = ev(&f, DEV_CMD_CLOSE, 0, &g);
    CHECK(a.type == DACT_REJECT && a.reject == REJ_OBSTRUCTION_PRESENT);

    /* Close, obstruction mid-way -> release, latched. */
    a = ev(&f, DEV_CMD_CLOSE, 0, &G_OK);
    CHECK(a.type == DACT_MOVE && a.target == 0 && f.state == DOOR_CLOSING);
    a = ev(&f, DEV_OBSTRUCTION, 12000, &G_OK);
    CHECK(a.type == DACT_RELEASE && f.state == DOOR_OBSTRUCTION && f.obstruction_latched);
    CHECK(door_fsm_is_moving(&f));
    a = ev(&f, DEV_CMD_CLOSE, 0, &G_OK);
    CHECK(a.type == DACT_REJECT && a.reject == REJ_BUSY);
    a = ev(&f, DEV_MOTION_DONE, 13600, &G_OK);
    CHECK(f.state == DOOR_OBSTRUCTION && !door_fsm_is_moving(&f) && f.pos == 13600);
    /* No reclose until recovery. */
    a = ev(&f, DEV_CMD_CLOSE, 0, &G_OK);
    CHECK(a.type == DACT_REJECT && a.reject == REJ_OBSTRUCTION_LATCHED);
    a = ev(&f, DEV_CMD_TOGGLE, 0, &G_OK);  /* button in obstruction -> open */
    CHECK(a.type == DACT_MOVE && a.target == T);
    a = ev(&f, DEV_MOTION_DONE, T, &G_OK);
    CHECK(f.state == DOOR_OPEN && !f.obstruction_latched);

    /* ACK path instead of reopening. */
    ev(&f, DEV_CMD_CLOSE, 0, &G_OK);
    ev(&f, DEV_OBSTRUCTION, 5000, &G_OK);
    ev(&f, DEV_MOTION_DONE, 6600, &G_OK);
    g = G_OK;
    g.obstruction_input_active = true;
    a = ev(&f, DEV_CMD_ACK, 0, &g);
    CHECK(a.type == DACT_REJECT && a.reject == REJ_OBSTRUCTION_PRESENT);
    a = ev(&f, DEV_CMD_ACK, 0, &G_OK);
    CHECK(f.state == DOOR_STOPPED && !f.obstruction_latched);
    a = ev(&f, DEV_CMD_CLOSE, 0, &G_OK);
    CHECK(a.type == DACT_MOVE);
    ev(&f, DEV_MOTION_DONE, 0, &G_OK);
    CHECK(f.state == DOOR_CLOSED && door_fsm_lift_pct(&f) == 100);

    /* Reversal: stop first, then the pending move starts. */
    a = ev(&f, DEV_CMD_OPEN, 0, &G_OK);
    CHECK(a.type == DACT_MOVE);
    a = ev(&f, DEV_CMD_CLOSE, 0, &G_OK);
    CHECK(a.type == DACT_STOP && f.pending_valid && f.pending_target == 0);
    a = ev(&f, DEV_MOTION_STOPPED, 8000, &G_OK);
    CHECK(a.type == DACT_MOVE && a.target == 0 && f.state == DOOR_CLOSING);
    /* Stop clears pending. */
    a = ev(&f, DEV_CMD_OPEN, 0, &G_OK);
    CHECK(a.type == DACT_STOP);
    a = ev(&f, DEV_CMD_STOP, 0, &G_OK);
    CHECK(a.type == DACT_STOP && !f.pending_valid);
    a = ev(&f, DEV_MOTION_STOPPED, 4000, &G_OK);
    CHECK(a.type == DACT_NONE && f.state == DOOR_STOPPED);
    /* Toggle from stopped after closing goes open (safer). */
    a = ev(&f, DEV_CMD_TOGGLE, 0, &G_OK);
    CHECK(a.type == DACT_MOVE && a.target == T);
    a = ev(&f, DEV_CMD_TOGGLE, 0, &G_OK); /* toggle while moving = stop */
    CHECK(a.type == DACT_STOP);
    ev(&f, DEV_MOTION_STOPPED, 9000, &G_OK);

    /* GOTO uses ZCL lift percentage (0 open, 100 closed). */
    a = ev(&f, DEV_CMD_REF_OPEN, 0, &G_OK);
    CHECK(f.state == DOOR_OPEN && f.pos == T);
    door_event_t e = {.type = DEV_CMD_GOTO, .lift_pct = 50};
    a = door_fsm_handle(&f, &e, &G_OK);
    CHECK(a.type == DACT_MOVE && a.target == T / 2 && f.state == DOOR_CLOSING);
    ev(&f, DEV_MOTION_DONE, T / 2, &G_OK);
    CHECK(f.state == DOOR_STOPPED && door_fsm_lift_pct(&f) == 50);

    /* Fault invalidates position and blocks moves until ACK + reference. */
    a = ev(&f, DEV_CMD_CLOSE, 0, &G_OK);
    e = (door_event_t){.type = DEV_FAULT, .fault = FAULT_MOTION_TIMEOUT};
    door_fsm_handle(&f, &e, &G_OK);
    CHECK(f.state == DOOR_FAULT && !f.pos_valid && f.fault == FAULT_MOTION_TIMEOUT);
    a = ev(&f, DEV_CMD_OPEN, 0, &G_OK);
    CHECK(a.type == DACT_REJECT && a.reject == REJ_FAULT);
    a = ev(&f, DEV_CMD_REF_CLOSED, 0, &G_OK);
    CHECK(a.type == DACT_REJECT && a.reject == REJ_FAULT);
    ev(&f, DEV_CMD_ACK, 0, &G_OK);
    CHECK(f.state == DOOR_UNKNOWN);
    a = ev(&f, DEV_CMD_OPEN, 0, &G_OK);
    CHECK(a.type == DACT_REJECT && a.reject == REJ_POSITION_UNKNOWN);

    /* Closure zone: tab compressed at normal closure is not an obstruction. */
    door_fsm_init(&f, T, 400);
    ev(&f, DEV_CMD_REF_OPEN, 0, &G_OK);
    ev(&f, DEV_CMD_CLOSE, 0, &G_OK);
    a = ev(&f, DEV_OBSTRUCTION, 300, &G_OK);
    CHECK(a.type == DACT_NONE && f.state == DOOR_CLOSED && !f.obstruction_latched);
    ev(&f, DEV_CMD_OPEN, 0, &G_OK);
    ev(&f, DEV_MOTION_DONE, T, &G_OK);
    ev(&f, DEV_CMD_CLOSE, 0, &G_OK);
    a = ev(&f, DEV_OBSTRUCTION, 401, &G_OK);
    CHECK(a.type == DACT_RELEASE && f.obstruction_latched);
}

int main(void)
{
    test_config();
    test_tmc();
    test_motion();
    test_energy();
    test_fsm();
    printf("%d checks passed, %d failed\n", s_pass, s_fail);
    return s_fail ? 1 : 0;
}

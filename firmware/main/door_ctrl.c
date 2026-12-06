#include "door_ctrl.h"

#include <string.h>

#include "board.h"
#include "esp_attr.h"
#include "esp_check.h"
#include "esp_rom_sys.h"
#include "esp_log.h"
#include "esp_pm.h"
#include "esp_task_wdt.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"
#include "motion_profile.h"
#include "motor_power.h"
#include "power_mon.h"
#include "stepgen.h"
#include "tmc2209_proto.h"
#include "tmc_uart.h"
#include "zb_app.h"

static const char *TAG = "door";

#if CONFIG_SOC_CPU_CORES_NUM > 1
#error "execute() relies on a single core: a stopped step generator means its ISR already stored the result"
#endif

#define IDLE_WAIT_MS           2000
#define MOTION_WAIT_MS         250
#define BATT_CHECK_MAX_AGE_US  (10LL * 1000 * 1000)
#define LOW_BATT_ABORT_SAMPLES 3

typedef enum { MSG_EVENT, MSG_SG_END, MSG_JOG, MSG_DRVCHECK, MSG_CONFIG } msg_kind_t;

typedef struct {
    msg_kind_t kind;
    union {
        door_event_t  ev;
        struct {
            uint8_t  which, dir;
            uint32_t steps;
        } jog;
        coop_config_t cfg;
    } u;
} msg_t;

typedef enum { MK_NONE, MK_DOOR, MK_RELEASE, MK_JOG } motion_kind_t;

static QueueHandle_t      s_q;
static coop_config_t      s_cfg;
static door_fsm_t         s_fsm;
static door_snapshot_cb_t s_on_snap;
static esp_pm_lock_handle_t s_pm_lock;
static portMUX_TYPE       s_mux = portMUX_INITIALIZER_UNLOCKED;
static door_snapshot_t    s_snap;

/* The step generator's end-of-motion result. The ISR stores it here rather
 * than only in the shared command queue, so it can never be dropped when the
 * queue is full; the queue message is just a wake-up. One motion at a time,
 * so one slot is enough. */
static portMUX_TYPE  s_sg_mux = portMUX_INITIALIZER_UNLOCKED;
static sg_result_t   s_sg_res;
static volatile bool s_sg_pending;

static struct {
    motion_kind_t kind;
    int32_t       start_pos;
    int           dir; /* +1 opening, -1 closing */
    bool          master_left;
    int64_t       deadline_us;
    uint8_t       low_batt_count;
    uint8_t       abort_fault;
} s_mot;

static struct {
    batt_state_t state;
    bool         valid;
    uint32_t     mv;
    int64_t      at_us;
    bool         light_valid;
    uint32_t     light_mv;
    int64_t      telemetry_at_us;
} s_pwr;

/* ------------------------------------------------------------------ helpers */

static bool hall_configured(void)
{
    return s_cfg.hall_l_active_level <= 1;
}

static bool hall_active(void)
{
    return hall_configured() && gpio_get_level(PIN_HALL_L) == s_cfg.hall_l_active_level;
}

static batt_thresholds_t thresholds(void)
{
    batt_thresholds_t t = {
        .critical_mv = s_cfg.batt_critical_mv,
        .low_mv      = s_cfg.batt_low_mv,
        .hyst_mv     = s_cfg.batt_hyst_mv,
    };
    return t;
}

/* Rest measurement (motors off): updates the energy state. */
static void sample_rest(bool with_light)
{
    uint32_t mv    = 0;
    bool     valid = power_mon_battery_mv(s_cfg.batt_adc_corr_x10000, &mv);
    batt_thresholds_t t = thresholds();
    s_pwr.state = energy_update(s_pwr.state, valid, mv, &t);
    s_pwr.valid = valid;
    s_pwr.mv    = valid ? mv : 0;
    s_pwr.at_us = esp_timer_get_time();
    if (with_light) s_pwr.light_valid = power_mon_light_mv(&s_pwr.light_mv);
}

static door_guards_t guards(void)
{
    door_guards_t g = {
        .commissioned             = coop_config_missing(&s_cfg) == 0,
        .battery_ok_to_move       = s_pwr.valid && (s_pwr.state == BATT_NORMAL || s_pwr.state == BATT_LOW) &&
                              s_pwr.mv >= s_cfg.batt_move_min_mv,
        .obstruction_input_active = hall_active(),
    };
    return g;
}

static void publish(bool telemetry)
{
    door_snapshot_t s = {
        .state               = s_fsm.state,
        .lift_pct            = door_fsm_lift_pct(&s_fsm),
        .pos_valid           = s_fsm.pos_valid,
        .pos_steps           = s_fsm.pos,
        .obstruction_latched = s_fsm.obstruction_latched,
        .hall_active         = hall_active(),
        .fault               = s_fsm.fault,
        .batt_state          = s_pwr.state,
        .batt_valid          = s_pwr.valid,
        .batt_mv             = s_pwr.mv,
        .light_valid         = s_pwr.light_valid,
        .light_mv            = s_pwr.light_mv,
        .missing             = coop_config_missing(&s_cfg),
        .telemetry_due       = telemetry,
    };
    portENTER_CRITICAL(&s_mux);
    s_snap = s;
    portEXIT_CRITICAL(&s_mux);
    if (s_on_snap) s_on_snap(&s);
}

static void IRAM_ATTR on_sg_end(const sg_result_t *res, BaseType_t *woken)
{
    portENTER_CRITICAL_ISR(&s_sg_mux);
    s_sg_res     = *res;
    s_sg_pending = true;
    portEXIT_CRITICAL_ISR(&s_sg_mux);
    msg_t m = {.kind = MSG_SG_END};
    (void)xQueueSendFromISR(s_q, &m, woken); /* wake-up only; if full, the task polls the slot */
}

/* ---------------------------------------------------------- power sequence */

static void power_down(void)
{
    if (stepgen_running()) {
        stepgen_abort();
        vTaskDelay(pdMS_TO_TICKS(2));
    }
    stepgen_finish();
    motor_power_off(); /* enables HIGH, then GPIO4 LOW */
    tmc_uart_deinit();
    if (s_pm_lock) esp_pm_lock_release(s_pm_lock);
    zb_app_set_poll_interval(s_cfg.zb_poll_ms);
    s_mot.kind = MK_NONE;
}

static esp_err_t power_up_and_configure(bool shaft_from_cfg)
{
    if (motor_power_is_on()) return ESP_OK;
    if (s_pm_lock) esp_pm_lock_acquire(s_pm_lock); /* no light sleep while the rail is on */
    zb_app_set_poll_interval(s_cfg.zb_poll_motion_ms);
    motor_power_on(s_cfg.motor_settle_ms);
    esp_err_t err = tmc_uart_init();
    tmc_report_t rl, rr;
    bool shaft_l = shaft_from_cfg && s_cfg.shaft_mode == SHAFT_INVERT_LEFT;
    bool shaft_r = shaft_from_cfg && s_cfg.shaft_mode == SHAFT_INVERT_RIGHT;
    if (err == ESP_OK) err = tmc_configure(TMC_ADDR_LEFT, &s_cfg, shaft_l, &rl);
    if (err == ESP_OK) err = tmc_configure(TMC_ADDR_RIGHT, &s_cfg, shaft_r, &rr);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "driver configuration failed (%s): motor power off", esp_err_to_name(err));
        power_down();
    }
    return err;
}

/* ------------------------------------------------------------------ motion */

static int32_t slave_of(int32_t master_pos)
{
    uint32_t mt = coop_config_master_travel(&s_cfg);
    uint32_t st = s_cfg.travel_steps_left >= s_cfg.travel_steps_right ? s_cfg.travel_steps_right
                                                                         : s_cfg.travel_steps_left;
    if (mt == 0) return 0;
    return (int32_t)(((int64_t)master_pos * st + mt / 2) / mt);
}

static esp_err_t start_motion(motion_kind_t kind, int dir, uint32_t master_steps, uint32_t slave_steps,
                              uint32_t speed, bool use_left, bool use_right, bool master_left, uint8_t dir_level,
                              bool monitor_hall)
{
    mp_state_t plan;
    uint32_t   start = s_cfg.start_speed_sps < speed ? s_cfg.start_speed_sps : speed;
    if (!mp_plan(&plan, master_steps, slave_steps, start, speed, s_cfg.accel_sps2, STEPGEN_TICK_HZ)) {
        ESP_LOGE(TAG, "invalid motion plan");
        return ESP_ERR_INVALID_ARG;
    }
    motor_set_dir(dir_level);
    esp_rom_delay_us(5); /* DIR setup before the first STEP edge */
    motor_enable(use_left, use_right);
    esp_rom_delay_us(100);

    sg_options_t opt = {
        .master_is_left    = master_left,
        .use_left          = use_left,
        .use_right         = use_right,
        .monitor_hall      = monitor_hall,
        .hall_active_level = s_cfg.hall_l_active_level,
        .monitor_diag      = s_cfg.diag_stop,
    };
    uint64_t ticks       = mp_worst_case_ticks(&plan);
    int64_t  expected_us = (int64_t)(ticks * 1000000ull / STEPGEN_TICK_HZ);
    s_mot.kind           = kind;
    s_mot.dir            = dir;
    s_mot.start_pos      = s_fsm.pos;
    s_mot.master_left    = master_left;
    s_mot.deadline_us    = esp_timer_get_time() + expected_us + expected_us / 2 + 2000000;
    s_mot.low_batt_count = 0;
    s_mot.abort_fault    = FAULT_NONE;
    esp_err_t err        = stepgen_start(&plan, &opt);
    if (err != ESP_OK) {
        motor_enable(false, false);
        s_mot.kind = MK_NONE;
    }
    return err;
}

/* dir_open_level is commissioned with raw single-motor jogs (no GCONF.shaft).
 * When the LEFT driver is configured inverted, the level that opens the left
 * leaf flips; the right leaf then follows through its own (non-)inversion. */
static uint8_t open_level(void)
{
    uint8_t lvl = s_cfg.dir_open_level & 1;
    if (s_cfg.shaft_mode == SHAFT_INVERT_LEFT) lvl ^= 1;
    return lvl;
}

static esp_err_t start_door_move(int32_t target)
{
    int32_t pos = s_fsm.pos;
    int     dir = target > pos ? +1 : -1;
    uint32_t m  = (uint32_t)(dir > 0 ? target - pos : pos - target);
    int32_t  sd = slave_of(target) - slave_of(pos);
    uint32_t s  = (uint32_t)(sd < 0 ? -sd : sd);
    if (s > m) s = m;
    bool master_left = s_cfg.travel_steps_left >= s_cfg.travel_steps_right;

    ESP_RETURN_ON_ERROR(power_up_and_configure(true), TAG, "power");
    ESP_LOGI(TAG, "%s %ld -> %ld (%lu/%lu steps)", dir > 0 ? "opening" : "closing", (long)pos, (long)target,
             (unsigned long)m, (unsigned long)s);
    return start_motion(MK_DOOR, dir, m, s, s_cfg.max_speed_sps, true, true, master_left,
                        dir > 0 ? open_level() : !open_level(), dir < 0 /* anti-crush while closing */);
}

static esp_err_t start_release(void)
{
    int32_t room = s_fsm.travel - s_fsm.pos;
    uint32_t m   = s_cfg.release_steps;
    if (room <= 0) return ESP_ERR_INVALID_STATE;
    if ((int32_t)m > room) m = (uint32_t)room;
    int32_t  sd = slave_of(s_fsm.pos + (int32_t)m) - slave_of(s_fsm.pos);
    uint32_t s  = (uint32_t)(sd < 0 ? -sd : sd);
    if (s > m) s = m;
    bool master_left = s_cfg.travel_steps_left >= s_cfg.travel_steps_right;
    ESP_LOGW(TAG, "obstruction: releasing %lu steps", (unsigned long)m);
    return start_motion(MK_RELEASE, +1, m, s, s_cfg.release_speed_sps, true, true, master_left, open_level(), false);
}

/* ------------------------------------------------------------------ events */

static void handle_event(const door_event_t *ev);
static void handle_sg_end(const sg_result_t *r);
static bool take_sg_end(sg_result_t *out);

static void execute(door_action_t a)
{
    switch (a.type) {
    case DACT_MOVE:
        if (start_door_move(a.target) != ESP_OK) {
            door_event_t f = {.type = DEV_FAULT, .source = SRC_INTERNAL, .fault = FAULT_DRIVER_UART};
            handle_event(&f);
            return;
        }
        break;
    case DACT_STOP:
        if (stepgen_running()) stepgen_request_stop();
        break;
    case DACT_RELEASE:
        if (!motor_power_is_on() || start_release() != ESP_OK) {
            /* Cannot drive back: at least remove winding current. */
            ESP_LOGE(TAG, "release not possible: drivers disabled");
            door_event_t  d = {.type = DEV_RELEASE_DONE, .source = SRC_INTERNAL, .pos = s_fsm.pos};
            door_guards_t g = guards();
            power_down();
            door_fsm_handle(&s_fsm, &d, &g);
        }
        break;
    case DACT_REJECT:
        ESP_LOGW(TAG, "command rejected: %s (state %s)", door_reject_name(a.reject), door_state_name(s_fsm.state));
        break;
    case DACT_NONE:
        break;
    }
    if (!stepgen_running() && motor_power_is_on()) {
        /* The generator may have just finished with its result not yet handled
         * (single core: once running is false, the ISR has already stored it).
         * Account for it first; powering down here would clear s_mot and make
         * handle_sg_end() discard it, leaving the FSM in OPENING/CLOSING. */
        sg_result_t r;
        if (take_sg_end(&r)) {
            handle_sg_end(&r); /* updates the FSM, powers down, publishes */
            return;
        }
        power_down();
    }
    publish(false);
}

static void handle_event(const door_event_t *ev)
{
    if (ev->type <= DEV_CMD_REF_OPEN && esp_timer_get_time() - s_pwr.at_us > BATT_CHECK_MAX_AGE_US &&
        !motor_power_is_on()) {
        sample_rest(false); /* fresh rest voltage before deciding */
    }
    if (s_mot.kind == MK_JOG && ev->type <= DEV_CMD_REF_OPEN) {
        /* A service jog runs outside the FSM (which may be UNKNOWN or idle), so
         * the FSM would ignore Stop. Any operator command stops the jog instead
         * of being dispatched; the jog end is handled in handle_sg_end(). */
        if (stepgen_running()) {
            ESP_LOGW(TAG, "command during jog: stopping jog");
            stepgen_request_stop();
        }
        return;
    }
    door_guards_t g = guards();
    door_state_t  before = s_fsm.state;
    door_action_t a      = door_fsm_handle(&s_fsm, ev, &g);
    if (s_fsm.state != before) {
        ESP_LOGI(TAG, "state %s -> %s", door_state_name(before), door_state_name(s_fsm.state));
    }
    execute(a);
}

static void handle_sg_end(const sg_result_t *r)
{
    stepgen_finish();
    if (s_mot.kind == MK_NONE) {
        /* End of a motion power_down() already aborted and accounted for. */
        ESP_LOGD(TAG, "late motion end %d ignored", r->end);
        return;
    }
    int32_t pos = s_mot.start_pos + s_mot.dir * (int32_t)r->master_done;
    motion_kind_t kind = s_mot.kind;
    s_mot.kind = MK_NONE;
    ESP_LOGI(TAG, "motion end %d after %lu/%lu steps, pos %ld", r->end, (unsigned long)r->master_done,
             (unsigned long)r->slave_done, (long)pos);

    if (kind == MK_JOG) {
        power_down();
        /* Leaves may have moved independently: position is no longer known. */
        bool latched = s_fsm.obstruction_latched;
        door_fsm_init(&s_fsm, (int32_t)coop_config_master_travel(&s_cfg), (int32_t)s_cfg.hall_closure_zone_steps);
        s_fsm.obstruction_latched = latched;
        if (r->end == SG_END_OBSTRUCTION) ESP_LOGW(TAG, "jog stopped by anti-crush input");
        if (r->end == SG_END_DIAG) ESP_LOGE(TAG, "jog stopped by DIAG");
        publish(false);
        return;
    }

    door_event_t ev = {.source = SRC_INTERNAL, .pos = pos};
    switch (r->end) {
    case SG_END_DONE: ev.type = DEV_MOTION_DONE; break;
    case SG_END_STOPPED: ev.type = DEV_MOTION_STOPPED; break;
    case SG_END_OBSTRUCTION:
        ev.type = kind == MK_RELEASE ? DEV_MOTION_DONE : DEV_OBSTRUCTION;
        ESP_LOGW(TAG, "anti-crush input at pos %ld", (long)pos);
        break;
    case SG_END_DIAG:
        ev.type  = DEV_FAULT;
        ev.fault = FAULT_DRIVER_DIAG;
        break;
    case SG_END_ABORT:
    default:
        ev.type  = DEV_FAULT;
        ev.fault = s_mot.abort_fault ? s_mot.abort_fault : FAULT_INTERNAL;
        break;
    }
    if (ev.type == DEV_FAULT) power_down(); /* never leave windings energized on a fault */
    handle_event(&ev);
}

static void handle_jog(uint8_t which, uint8_t dir, uint32_t steps)
{
    uint32_t missing = coop_config_missing(&s_cfg);
    if (door_fsm_is_moving(&s_fsm) || motor_power_is_on()) {
        ESP_LOGW(TAG, "jog: busy");
        return;
    }
    if (missing & CFG_MISSING_HALL_POLARITY) {
        ESP_LOGW(TAG, "jog refused: set hall_l_active_level first (anti-crush must be active for every move)");
        return;
    }
    if (hall_active()) {
        ESP_LOGW(TAG, "jog refused: anti-crush input is active");
        return;
    }
    if (s_fsm.state == DOOR_FAULT) {
        ESP_LOGW(TAG, "jog refused: acknowledge fault first");
        return;
    }
    uint8_t level;
    if (dir <= 1) {
        if (which == JOG_BOTH) {
            ESP_LOGW(TAG, "jog: raw DIR levels are for single-motor jogs; use open/close for both");
            return;
        }
        level = dir;
    } else {
        if (missing & CFG_MISSING_DIRECTION) {
            ESP_LOGW(TAG, "jog: dir_open_level not set; use a raw level 0/1");
            return;
        }
        level = dir == JOG_DIR_OPEN ? open_level() : !open_level();
    }
    bool semantic = dir > 1; /* open/close rather than a raw DIR level */
    if ((which == JOG_BOTH || (which == JOG_RIGHT && semantic)) && (missing & CFG_MISSING_SHAFT)) {
        ESP_LOGW(TAG, "jog refused: set shaft_mode first (the right leaf's open direction is not known yet)");
        return;
    }
    uint32_t limit = coop_config_master_travel(&s_cfg);
    if (limit == 0) limit = (uint32_t)s_cfg.microsteps * 200u * 2u; /* 2 revolutions */
    if (steps == 0 || steps > limit) {
        ESP_LOGW(TAG, "jog: steps must be 1..%lu", (unsigned long)limit);
        return;
    }
    s_pwr.at_us = 0;
    sample_rest(false);
    if (!s_pwr.valid || s_pwr.mv < s_cfg.batt_move_min_mv) {
        ESP_LOGW(TAG, "jog refused: battery %s (%lu mV)", s_pwr.valid ? "low" : "unknown", (unsigned long)s_pwr.mv);
        return;
    }
    /* Raw-level jogs run without GCONF.shaft so DIR levels can be measured. */
    if (power_up_and_configure(semantic) != ESP_OK) return;
    bool left  = which != JOG_RIGHT;
    bool right = which != JOG_LEFT;
    uint32_t speed = s_cfg.max_speed_sps / 2;
    if (speed < s_cfg.start_speed_sps) speed = s_cfg.start_speed_sps;
    ESP_LOGI(TAG, "jog %s DIR=%u %lu steps (anti-crush monitored)", which == JOG_LEFT ? "left" : which == JOG_RIGHT ? "right" : "both",
             level, (unsigned long)steps);
    if (start_motion(MK_JOG, 0, steps, left && right ? steps : 0, speed, left, right, left, level, true) != ESP_OK) {
        power_down();
    }
}

static void handle_driver_check(void)
{
    if (motor_power_is_on()) {
        ESP_LOGW(TAG, "driver check: busy");
        return;
    }
    if (power_up_and_configure(s_cfg.shaft_mode != SHAFT_UNSET) == ESP_OK) {
        uint32_t ds = 0;
        if (tmc_read(TMC_ADDR_LEFT, TMC_REG_DRV_STATUS, &ds) == ESP_OK) ESP_LOGI(TAG, "left DRV_STATUS 0x%08lx", (unsigned long)ds);
        if (tmc_read(TMC_ADDR_RIGHT, TMC_REG_DRV_STATUS, &ds) == ESP_OK) ESP_LOGI(TAG, "right DRV_STATUS 0x%08lx", (unsigned long)ds);
        ESP_LOGI(TAG, "driver check passed: both drivers answered and verified");
    }
    power_down();
}

static void handle_config(const coop_config_t *cfg)
{
    if (motor_power_is_on() || door_fsm_is_moving(&s_fsm)) {
        ESP_LOGW(TAG, "config not applied: motion in progress");
        return;
    }
    bool travel_changed = cfg->travel_steps_left != s_cfg.travel_steps_left ||
                          cfg->travel_steps_right != s_cfg.travel_steps_right;
    portENTER_CRITICAL(&s_mux);
    s_cfg = *cfg;
    portEXIT_CRITICAL(&s_mux);
    board_config_hall(s_cfg.hall_l_pull);
    if (travel_changed) {
        door_fsm_init(&s_fsm, (int32_t)coop_config_master_travel(&s_cfg), (int32_t)s_cfg.hall_closure_zone_steps);
    } else {
        s_fsm.closure_zone = (int32_t)s_cfg.hall_closure_zone_steps;
    }
    ESP_LOGI(TAG, "config applied, missing commissioning items: 0x%02lx", (unsigned long)coop_config_missing(&s_cfg));
    publish(false);
}

/* -------------------------------------------------------------------- task */

static void check_motion_limits(void)
{
    int64_t now = esp_timer_get_time();
    if (now > s_mot.deadline_us) {
        ESP_LOGE(TAG, "motion timeout");
        s_mot.abort_fault = FAULT_MOTION_TIMEOUT;
        stepgen_abort();
        return;
    }
    /* Loaded battery voltage, bounded rate. */
    uint32_t mv;
    if (power_mon_battery_mv(s_cfg.batt_adc_corr_x10000, &mv)) {
        if (mv < s_cfg.batt_critical_mv) {
            if (++s_mot.low_batt_count >= LOW_BATT_ABORT_SAMPLES) {
                ESP_LOGE(TAG, "loaded battery %lu mV below cutoff: stopping", (unsigned long)mv);
                s_mot.abort_fault = FAULT_BATTERY_CRITICAL;
                s_pwr.state       = BATT_CRITICAL;
                stepgen_abort();
            }
        } else {
            s_mot.low_batt_count = 0;
        }
    }
}

static bool take_sg_end(sg_result_t *out)
{
    bool got = false;
    portENTER_CRITICAL(&s_sg_mux);
    if (s_sg_pending) {
        *out         = s_sg_res;
        s_sg_pending = false;
        got          = true;
    }
    portEXIT_CRITICAL(&s_sg_mux);
    return got;
}

static void door_task(void *arg)
{
    ESP_ERROR_CHECK(esp_task_wdt_add(NULL));
    sample_rest(true);
    s_pwr.telemetry_at_us = esp_timer_get_time();
    publish(true);

    for (;;) {
        msg_t m;
        TickType_t wait = pdMS_TO_TICKS(stepgen_running() ? MOTION_WAIT_MS : IDLE_WAIT_MS);
        bool have_msg = xQueueReceive(s_q, &m, wait) == pdTRUE;
        sg_result_t sg;
        if (take_sg_end(&sg)) handle_sg_end(&sg); /* before anything that could start a new motion */
        if (have_msg) {
            switch (m.kind) {
            case MSG_EVENT: handle_event(&m.u.ev); break;
            case MSG_SG_END: break; /* wake-up; result taken from the slot above */
            case MSG_JOG: handle_jog(m.u.jog.which, m.u.jog.dir, m.u.jog.steps); break;
            case MSG_DRVCHECK: handle_driver_check(); break;
            case MSG_CONFIG: handle_config(&m.u.cfg); break;
            }
        }
        esp_task_wdt_reset();

        if (stepgen_running()) {
            check_motion_limits();
        } else if (motor_power_is_on() && s_mot.kind == MK_NONE) {
            power_down(); /* safety net: rail never stays on while idle */
        } else if (!motor_power_is_on()) {
            int64_t now = esp_timer_get_time();
            if (now - s_pwr.telemetry_at_us >= (int64_t)s_cfg.telemetry_period_s * 1000000LL) {
                s_pwr.telemetry_at_us = now;
                sample_rest(true);
                publish(true);
            }
        }
    }
}

void door_ctrl_start(const coop_config_t *cfg, door_snapshot_cb_t on_snapshot)
{
    s_cfg     = *cfg;
    s_on_snap = on_snapshot;
    s_q       = xQueueCreate(8, sizeof(msg_t));
    door_fsm_init(&s_fsm, (int32_t)coop_config_master_travel(&s_cfg), (int32_t)s_cfg.hall_closure_zone_steps);
#if CONFIG_PM_ENABLE
    ESP_ERROR_CHECK(esp_pm_lock_create(ESP_PM_NO_LIGHT_SLEEP, 0, "motion", &s_pm_lock));
#endif
    ESP_ERROR_CHECK(stepgen_init(on_sg_end));
    xTaskCreate(door_task, "door", 4096, NULL, 6, NULL);
}

static bool post(const msg_t *m)
{
    return s_q && xQueueSend(s_q, m, 0) == pdTRUE;
}

bool door_ctrl_post(const door_event_t *ev)
{
    msg_t m = {.kind = MSG_EVENT};
    m.u.ev = *ev;
    return post(&m);
}

bool door_ctrl_jog(jog_which_t which, uint8_t dir, uint32_t steps)
{
    msg_t m = {.kind = MSG_JOG};
    m.u.jog.which = (uint8_t)which;
    m.u.jog.dir   = dir;
    m.u.jog.steps = steps;
    return post(&m);
}

bool door_ctrl_driver_check(void)
{
    msg_t m = {.kind = MSG_DRVCHECK};
    return post(&m);
}

bool door_ctrl_apply_config(const coop_config_t *cfg)
{
    msg_t m = {.kind = MSG_CONFIG};
    m.u.cfg = *cfg;
    return post(&m);
}

void door_ctrl_snapshot(door_snapshot_t *out)
{
    portENTER_CRITICAL(&s_mux);
    *out = s_snap;
    portEXIT_CRITICAL(&s_mux);
}

void door_ctrl_get_config(coop_config_t *out)
{
    /* s_cfg only changes in the door task via MSG_CONFIG; a torn read is
     * avoided by copying under the same lock used for snapshots. */
    portENTER_CRITICAL(&s_mux);
    *out = s_cfg;
    portEXIT_CRITICAL(&s_mux);
}

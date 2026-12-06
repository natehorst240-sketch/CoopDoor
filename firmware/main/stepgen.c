#include "stepgen.h"

#include <string.h>

#include "board.h"
#include "driver/gpio.h"
#include "driver/gptimer.h"
#include "esp_attr.h"
#include "esp_check.h"
#include "esp_log.h"

static const char *TAG = "stepgen";

/* Two consecutive samples (80 us) to reject single-sample glitches; this is
 * not a general-purpose debounce. */
#define HALL_FILTER_TICKS 2
/* DIAG must stay asserted for 2 ms before it stops motion. */
#define DIAG_FILTER_TICKS (STEPGEN_TICK_HZ / 500)

static gptimer_handle_t s_timer;
static sg_end_cb_t      s_on_end;

static mp_state_t           s_mp;
static sg_options_t         s_opt;
static gpio_num_t           s_pin_master, s_pin_slave;
static volatile bool        s_running;
static volatile bool        s_stop_req;
static volatile bool        s_abort_req;
static volatile bool        s_finishing;
static uint32_t             s_low_mask;
static uint32_t             s_hall_cnt, s_diag_cnt;
static sg_end_t             s_end;

static void IRAM_ATTR end_now(sg_end_t why, BaseType_t *woken)
{
    s_running = false;
    sg_result_t r = {.end = why, .master_done = s_mp.master_done, .slave_done = s_mp.slave_done};
    if (s_on_end) s_on_end(&r, woken);
}

static bool IRAM_ATTR on_alarm(gptimer_handle_t timer, const gptimer_alarm_event_data_t *edata, void *ctx)
{
    BaseType_t woken = pdFALSE;

    /* Complete pulses started on the previous tick (rising edge = step). */
    if (s_low_mask) {
        if (s_low_mask & MP_STEP_MASTER) gpio_set_level(s_pin_master, 1);
        if (s_low_mask & MP_STEP_SLAVE) gpio_set_level(s_pin_slave, 1);
        s_low_mask = 0;
    }
    if (!s_running) return false;

    if (s_finishing) {
        end_now(s_end, &woken);
        return woken == pdTRUE;
    }

    /* Safety inputs first: anti-crush stops immediately. */
    if (s_opt.monitor_hall) {
        if (gpio_get_level(PIN_HALL_L) == s_opt.hall_active_level) {
            if (++s_hall_cnt >= HALL_FILTER_TICKS) {
                end_now(SG_END_OBSTRUCTION, &woken);
                return woken == pdTRUE;
            }
        } else {
            s_hall_cnt = 0;
        }
    }
    if (s_opt.monitor_diag) {
        bool diag = (s_opt.use_left && gpio_get_level(PIN_DIAG_L)) || (s_opt.use_right && gpio_get_level(PIN_DIAG_R));
        if (diag) {
            if (++s_diag_cnt >= DIAG_FILTER_TICKS) {
                end_now(SG_END_DIAG, &woken);
                return woken == pdTRUE;
            }
        } else {
            s_diag_cnt = 0;
        }
    }
    if (s_abort_req) {
        end_now(SG_END_ABORT, &woken);
        return woken == pdTRUE;
    }
    if (s_stop_req) {
        s_stop_req = false;
        mp_request_stop(&s_mp);
    }

    uint32_t o = mp_tick(&s_mp);
    if (o & MP_STEP_MASTER) gpio_set_level(s_pin_master, 0);
    if (o & MP_STEP_SLAVE) gpio_set_level(s_pin_slave, 0);
    s_low_mask = o;

    if (s_mp.finished) {
        /* Let this tick's pulses complete, then report on the next tick. */
        s_end       = s_mp.stopping ? SG_END_STOPPED : SG_END_DONE;
        s_finishing = true;
    }
    return false;
}

esp_err_t stepgen_init(sg_end_cb_t on_end)
{
    s_on_end = on_end;
    gptimer_config_t tc = {
        .clk_src       = GPTIMER_CLK_SRC_DEFAULT,
        .direction     = GPTIMER_COUNT_UP,
        .resolution_hz = 1000000,
    };
    ESP_RETURN_ON_ERROR(gptimer_new_timer(&tc, &s_timer), TAG, "timer");
    gptimer_event_callbacks_t cbs = {.on_alarm = on_alarm};
    ESP_RETURN_ON_ERROR(gptimer_register_event_callbacks(s_timer, &cbs, NULL), TAG, "cb");
    static gptimer_alarm_config_t alarm = {
        .alarm_count                = 1000000 / STEPGEN_TICK_HZ,
        .reload_count               = 0,
        .flags.auto_reload_on_alarm = true,
    };
    ESP_RETURN_ON_ERROR(gptimer_set_alarm_action(s_timer, &alarm), TAG, "alarm");
    return ESP_OK;
}

esp_err_t stepgen_start(const mp_state_t *plan, const sg_options_t *opt)
{
    ESP_RETURN_ON_FALSE(!s_running, ESP_ERR_INVALID_STATE, TAG, "busy");
    ESP_RETURN_ON_FALSE(opt->use_left || opt->use_right, ESP_ERR_INVALID_ARG, TAG, "no channel");
    s_mp          = *plan;
    s_opt         = *opt;
    s_pin_master  = opt->master_is_left ? PIN_STEP_L : PIN_STEP_R;
    s_pin_slave   = opt->master_is_left ? PIN_STEP_R : PIN_STEP_L;
    if (!(opt->use_left && opt->use_right)) {
        s_mp.slave_total = 0; /* single-channel move */
    }
    s_stop_req    = false;
    s_abort_req   = false;
    s_finishing   = false;
    s_low_mask    = 0;
    s_hall_cnt    = 0;
    s_diag_cnt    = 0;
    gpio_set_level(PIN_STEP_L, 1);
    gpio_set_level(PIN_STEP_R, 1);
    s_running = true;
    ESP_RETURN_ON_ERROR(gptimer_enable(s_timer), TAG, "enable");
    ESP_RETURN_ON_ERROR(gptimer_set_raw_count(s_timer, 0), TAG, "count");
    ESP_RETURN_ON_ERROR(gptimer_start(s_timer), TAG, "start");
    return ESP_OK;
}

void stepgen_request_stop(void)
{
    s_stop_req = true;
}

void stepgen_abort(void)
{
    s_abort_req = true;
}

bool stepgen_running(void)
{
    return s_running;
}

void stepgen_finish(void)
{
    s_running = false;
    if (gptimer_stop(s_timer) == ESP_OK) {
        gptimer_disable(s_timer);
    }
    gpio_set_level(PIN_STEP_L, 1);
    gpio_set_level(PIN_STEP_R, 1);
}

void stepgen_progress(uint32_t *master_done, uint32_t *slave_done)
{
    *master_done = s_mp.master_done;
    *slave_done  = s_mp.slave_done;
}

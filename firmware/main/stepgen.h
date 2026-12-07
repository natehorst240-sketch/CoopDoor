/*
 * Timed STEP generation for both drivers from one GPTimer ISR, with the
 * anti-crush input and DIAG lines sampled in the same ISR so a stop does not
 * depend on any task, queue or radio activity.
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#include "esp_err.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "motion_profile.h"

#define STEPGEN_TICK_HZ 25000

typedef enum {
    SG_END_DONE,        /* planned steps completed */
    SG_END_STOPPED,     /* controlled stop completed */
    SG_END_OBSTRUCTION, /* anti-crush input asserted: stopped immediately */
    SG_END_DIAG,        /* driver DIAG asserted: stopped immediately */
    SG_END_ABORT,       /* stepgen_abort(): stopped immediately */
} sg_end_t;

typedef struct {
    sg_end_t end;
    uint32_t master_done;
    uint32_t slave_done;
} sg_result_t;

typedef struct {
    bool    master_is_left;
    bool    use_left;
    bool    use_right;
    bool    monitor_hall;
    uint8_t hall_active_level;
    bool    monitor_diag;
} sg_options_t;

/* on_end is called from the ISR (must be ISR-safe, e.g. xQueueSendFromISR). */
typedef void (*sg_end_cb_t)(const sg_result_t *res, BaseType_t *hp_task_woken);

esp_err_t stepgen_init(sg_end_cb_t on_end);
esp_err_t stepgen_start(const mp_state_t *plan, const sg_options_t *opt);
void      stepgen_request_stop(void);
void      stepgen_abort(void);
bool      stepgen_running(void);
/* Stop the timer after completion (task context). */
void      stepgen_finish(void);
/* Progress snapshot (task context, approximate while running). */
void      stepgen_progress(uint32_t *master_done, uint32_t *slave_done);

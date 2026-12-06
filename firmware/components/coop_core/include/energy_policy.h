/*
 * Battery state with hysteresis. Pure C.
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef enum {
    BATT_UNKNOWN  = 0, /* no valid measurement yet, or ADC failure */
    BATT_NORMAL   = 1,
    BATT_LOW      = 2,
    BATT_CRITICAL = 3,
} batt_state_t;

typedef struct {
    uint16_t critical_mv;
    uint16_t low_mv;
    uint16_t hyst_mv;
} batt_thresholds_t;

batt_state_t energy_update(batt_state_t prev, bool valid, uint32_t mv, const batt_thresholds_t *t);

/* Battery voltage computed from the module divider (4.7 MOhm over 1 MOhm, ratio 5.7). */
uint32_t energy_batt_mv_from_adc_mv(uint32_t adc_mv, uint16_t corr_x10000);

/* Rough linear estimate for display only (Li-ion, 3.30 V..4.15 V). Not a fuel gauge. */
uint8_t energy_percent_estimate(uint32_t mv);

const char *energy_state_name(batt_state_t s);

#ifdef __cplusplus
}
#endif

/*
 * Battery (GPIO2, module divider 5.7:1) and light (GPIO1, TEPT4400) ADC.
 * There is no fuel gauge, current sensor, charger status or panel sense on
 * this carrier: only battery voltage and a relative light reading exist.
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#include "esp_err.h"

esp_err_t power_mon_init(void);
/* Returns false if the reading is not valid (settling, ADC/calibration error). */
bool      power_mon_battery_mv(uint16_t corr_x10000, uint32_t *mv);
bool      power_mon_light_mv(uint32_t *mv);

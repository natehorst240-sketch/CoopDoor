/*
 * 12 V motor subsystem power sequencing (reference section 7).
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#include "esp_err.h"

/* Minimum time the rail stays off before it may be switched on again, so
 * driver logic fully resets and C4/C8/C9 discharge. Placeholder: measure. */
#define MOTOR_MIN_OFF_MS 1500

/* Enables off, STEP lines driven HIGH, DIR driven, GPIO4 HIGH, wait settle_ms. */
esp_err_t motor_power_on(uint16_t settle_ms);
/* Enables HIGH first, then GPIO4 LOW, then release STEP/DIR/UART pins. */
void      motor_power_off(void);
bool      motor_power_is_on(void);
void      motor_enable(bool left, bool right);
void      motor_set_dir(int level);

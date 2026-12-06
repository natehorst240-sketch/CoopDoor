/*
 * TMC2209 single-wire UART on the shared TMC_UART bus (TX GPIO25 via U3/R6,
 * RX GPIO13 via R7). Our own transmission echoes back on RX and is checked.
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#include "coop_config.h"
#include "esp_err.h"

typedef struct {
    bool     present;
    uint8_t  version;
    uint32_t gconf;
    uint32_t chopconf;
    uint32_t drv_status;
    uint8_t  cs;
    bool     vsense;
    uint32_t actual_ma_rms;
} tmc_report_t;

esp_err_t tmc_uart_init(void);   /* only while motor power (VIO_SW) is on */
void      tmc_uart_deinit(void);
esp_err_t tmc_write(uint8_t addr, uint8_t reg, uint32_t value);
esp_err_t tmc_read(uint8_t addr, uint8_t reg, uint32_t *value);

/* Program current, microsteps, chopper, shaft and verify by readback/IFCNT.
 * Must be called after EVERY motor power-up (registers are lost when off). */
esp_err_t tmc_configure(uint8_t addr, const coop_config_t *cfg, bool shaft, tmc_report_t *rep);

/*
 * Coop Carrier Rev D pin map (ESP32-H2 GPIO numbers), from
 * Coop_Carrier_RevD_Firmware_Reference.txt section 4. Do not change without
 * re-checking the KiCad netlist.
 */
#pragma once

#include "driver/gpio.h"

#define PIN_DIAG_L       GPIO_NUM_0   /* left TMC2209 DIAG input */
#define PIN_LIGHT_ADC    GPIO_NUM_1   /* TEPT4400 emitter, ADC1 ch0 */
#define PIN_BATT_ADC     GPIO_NUM_2   /* module divider (5.7:1), ADC1 ch1; needs BAT_SENS_E1 bridged */
#define PIN_DIAG_R       GPIO_NUM_3   /* right TMC2209 DIAG input */
#define PIN_MOTOR_PWR_EN GPIO_NUM_4   /* HIGH = Q1 on = boost + motor rail on */
#define PIN_EN_R_N       GPIO_NUM_5   /* LOW enables right driver */
#define PIN_LED_N        GPIO_NUM_8   /* module user LED, active LOW, strapping pin */
#define PIN_BOOT_BTN     GPIO_NUM_9   /* module BOOT button, active LOW, strapping pin */
#define PIN_HALL_L       GPIO_NUM_10  /* original left Hall sensor (anti-crush), J5 */
#define PIN_HALL_R       GPIO_NUM_11  /* J6: function not established, unused */
#define PIN_STEP_L       GPIO_NUM_12  /* via U3; module has 2.2k pull-up: idle HIGH */
#define PIN_UART_RX      GPIO_NUM_13  /* shared TMC_UART bus via R7 */
#define PIN_EN_L_N       GPIO_NUM_14  /* LOW enables left driver */
#define PIN_STEP_R       GPIO_NUM_22  /* via U4; module has 2.2k pull-up: idle HIGH */
#define PIN_MAN_SW       GPIO_NUM_23  /* local button, active LOW, external pull-up + RC */
#define PIN_DIR          GPIO_NUM_24  /* shared DIR via U3/U4 (UART0 TX on ROM boot) */
#define PIN_UART_TX      GPIO_NUM_25  /* TMC UART TX via U3 + R6 (strapping pin) */

#define TMC_ADDR_LEFT    0
#define TMC_ADDR_RIGHT   1

/* Put every carrier signal into its safe, low-consumption state.
 * Called first thing in app_main. Motor power OFF, both drivers disabled. */
void board_early_init(void);

/* Configure the Hall input pull according to config (hall_pull_t). */
void board_config_hall(uint8_t pull);

/* Keep pins in their active configuration during light sleep. */
void board_disable_sleep_select(void);

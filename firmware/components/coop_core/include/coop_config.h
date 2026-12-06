/*
 * Persistent configuration for Coop Carrier Rev D.
 *
 * Pure C (no ESP-IDF dependency) so it can be unit tested on a host.
 * Values marked UNSET must be filled in during hardware commissioning; until
 * they are, motion is restricted (see coop_config_missing()).
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define COOP_CONFIG_VERSION 1u
#define CFG_UNSET_U8        0xFFu

typedef enum {
    HALL_PULL_NONE = 0,
    HALL_PULL_UP   = 1,
    HALL_PULL_DOWN = 2,
} hall_pull_t;

/* How the opposing rotation of the two leaves is achieved (reference section 6).
 * Commission with raw single-motor jogs (no firmware inversion):
 *   the raw DIR level that opens the right leaf == dir_open_level
 *       -> SHAFT_WIRING_SWAP (wiring already provides it; no GCONF.shaft)
 *   it is the opposite level
 *       -> SHAFT_INVERT_RIGHT (GCONF.shaft on the right driver), or
 *          SHAFT_INVERT_LEFT (on the left driver; firmware flips DIR to match). */
typedef enum {
    SHAFT_UNSET        = 0,
    SHAFT_WIRING_SWAP  = 1,
    SHAFT_INVERT_LEFT  = 2,
    SHAFT_INVERT_RIGHT = 3,
} shaft_mode_t;

typedef struct {
    uint16_t version;

    /* --- Anti-crush (original left Hall sensor on J5 / GPIO10) --- */
    uint8_t  hall_l_active_level;   /* 0 or 1; CFG_UNSET_U8 until verified */
    uint8_t  hall_l_pull;           /* hall_pull_t */
    uint32_t hall_closure_zone_steps; /* 0: any activation while closing is an obstruction.
                                         >0: activation within this many steps of fully
                                         closed is treated as reaching closed (only if
                                         normal closure compresses the tab). */

    /* --- Motors / drivers --- */
    uint8_t  dir_open_level;        /* raw DIR_SHARED level (no shaft inversion) that opens the LEFT leaf; CFG_UNSET_U8 until verified */
    uint8_t  shaft_mode;            /* shaft_mode_t */
    uint16_t microsteps;            /* external microsteps per full step */
    uint16_t run_current_ma_rms;    /* per driver, RMS */
    uint16_t rsense_mohm;           /* driver module sense resistor: VERIFY on the actual module */
    uint8_t  spreadcycle;           /* 1 = SpreadCycle, 0 = StealthChop */
    uint32_t travel_steps_left;     /* full travel in microsteps; 0 = not calibrated */
    uint32_t travel_steps_right;
    uint32_t start_speed_sps;
    uint32_t max_speed_sps;
    uint32_t accel_sps2;
    uint32_t release_steps;         /* bounded reopening after obstruction; 0 = not set */
    uint32_t release_speed_sps;
    uint16_t motor_settle_ms;       /* GPIO4 HIGH -> drivers usable; must be measured */
    uint8_t  diag_stop;             /* 1 = DIAG high during motion stops motion */
    uint8_t  motion_verified;       /* 1 = opposing rotation verified on hardware */

    /* --- Battery policy (provisional until measured with the real pack) --- */
    uint16_t batt_critical_mv;      /* loaded-voltage motor cutoff */
    uint16_t batt_low_mv;           /* warning threshold */
    uint16_t batt_hyst_mv;
    uint16_t batt_move_min_mv;      /* minimum rest voltage to start a move */
    uint16_t batt_adc_corr_x10000;  /* meter-calibrated correction, 10000 = 1.0 */

    /* --- Zigbee --- */
    uint32_t zb_poll_ms;            /* SED poll interval at rest */
    uint32_t zb_poll_motion_ms;     /* SED poll interval while moving */
    uint32_t telemetry_period_s;    /* battery/light sampling + report period */
} coop_config_t;

/* Bits returned by coop_config_missing(). */
#define CFG_MISSING_HALL_POLARITY  (1u << 0)
#define CFG_MISSING_DIRECTION      (1u << 1)
#define CFG_MISSING_SHAFT          (1u << 2)
#define CFG_MISSING_TRAVEL         (1u << 3)
#define CFG_MISSING_RELEASE        (1u << 4)
#define CFG_MISSING_MOTION_VERIFY  (1u << 5)

void     coop_config_defaults(coop_config_t *cfg);
/* Returns a bitmask of commissioning items still missing (0 = commissioned). */
uint32_t coop_config_missing(const coop_config_t *cfg);
/* Range-checks fields. Returns NULL if OK, else a static description of the first problem. */
const char *coop_config_validate(const coop_config_t *cfg);
/* Master channel = the leaf with the longer travel. */
uint32_t coop_config_master_travel(const coop_config_t *cfg);

/* Set one field by name from a decimal string. Returns false on unknown key / bad value. */
bool coop_config_set(coop_config_t *cfg, const char *key, const char *value);
/* Iterate fields for display: returns false past the end. */
bool coop_config_get(const coop_config_t *cfg, unsigned index, const char **key, uint32_t *value);

#ifdef __cplusplus
}
#endif

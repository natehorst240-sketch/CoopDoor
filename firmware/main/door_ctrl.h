/*
 * The single task that owns actuation: command arbitration (door_fsm),
 * motor power sequencing, driver configuration, motion and battery policy.
 * Zigbee, button and console only post requests here and return.
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#include "coop_config.h"
#include "door_fsm.h"
#include "energy_policy.h"

typedef struct {
    door_state_t state;
    uint8_t      lift_pct; /* ZCL: 0 open .. 100 closed; 0xFF unknown */
    bool         pos_valid;
    int32_t      pos_steps;
    bool         obstruction_latched;
    bool         hall_active;
    uint8_t      fault;
    batt_state_t batt_state;
    bool         batt_valid;
    uint32_t     batt_mv;
    bool         light_valid;
    uint32_t     light_mv;
    uint32_t     missing; /* CFG_MISSING_* bits */
    bool         telemetry_due; /* periodic battery/light report */
} door_snapshot_t;

typedef void (*door_snapshot_cb_t)(const door_snapshot_t *snap);

typedef enum { JOG_LEFT = 0, JOG_RIGHT = 1, JOG_BOTH = 2 } jog_which_t;
/* dir: 0/1 = raw DIR level (single motor, commissioning), 2 = open, 3 = close */
#define JOG_DIR_OPEN  2
#define JOG_DIR_CLOSE 3

void door_ctrl_start(const coop_config_t *cfg, door_snapshot_cb_t on_snapshot);
/* Thread-safe, non-blocking. Returns false if the queue is full. */
bool door_ctrl_post(const door_event_t *ev);
bool door_ctrl_jog(jog_which_t which, uint8_t dir, uint32_t steps);
bool door_ctrl_driver_check(void);
bool door_ctrl_apply_config(const coop_config_t *cfg);
void door_ctrl_snapshot(door_snapshot_t *out);
void door_ctrl_get_config(coop_config_t *out);

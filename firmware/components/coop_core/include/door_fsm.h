/*
 * Door state machine / command arbiter. Pure C, no I/O.
 *
 * Position is counted in master-channel microsteps: 0 = fully closed,
 * travel = fully open. It is ALWAYS an estimate derived from step counts;
 * there is no absolute position sensor. pos_valid becomes true only after an
 * explicit reference command (door visually confirmed at an end) and is
 * cleared by faults, reboot (fresh init) or interrupted motion.
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef enum {
    DOOR_UNKNOWN     = 0, /* uncalibrated / position unknown */
    DOOR_OPEN        = 1,
    DOOR_CLOSED      = 2,
    DOOR_OPENING     = 3,
    DOOR_CLOSING     = 4,
    DOOR_STOPPED     = 5,
    DOOR_OBSTRUCTION = 6,
    DOOR_FAULT       = 7,
} door_state_t;

typedef enum {
    FAULT_NONE             = 0,
    FAULT_DRIVER_UART      = 1, /* driver did not answer / readback mismatch */
    FAULT_DRIVER_DIAG      = 2, /* DIAG asserted during motion */
    FAULT_MOTION_TIMEOUT   = 3,
    FAULT_BATTERY_CRITICAL = 4, /* loaded voltage below cutoff during motion */
    FAULT_INTERNAL         = 5,
    FAULT_POWER_SEQUENCE   = 6,
} door_fault_t;

typedef enum {
    DEV_CMD_OPEN,
    DEV_CMD_CLOSE,
    DEV_CMD_STOP,
    DEV_CMD_TOGGLE,     /* local button */
    DEV_CMD_GOTO,       /* lift_pct: ZCL convention, 0 = open, 100 = closed */
    DEV_CMD_ACK,        /* acknowledge obstruction / fault */
    DEV_CMD_REF_CLOSED, /* user confirms door is fully closed */
    DEV_CMD_REF_OPEN,   /* user confirms door is fully open */
    DEV_MOTION_DONE,    /* reached target; pos = final position */
    DEV_MOTION_STOPPED, /* controlled stop finished early; pos = final position */
    DEV_OBSTRUCTION,    /* anti-crush tripped while closing; pos = position at stop */
    DEV_RELEASE_DONE,   /* bounded reopening after obstruction finished; pos */
    DEV_FAULT,          /* fault = door_fault_t; motion already stopped */
} door_event_type_t;

typedef enum {
    SRC_ZIGBEE,
    SRC_BUTTON,
    SRC_CONSOLE,
    SRC_INTERNAL,
} door_source_t;

typedef struct {
    door_event_type_t type;
    door_source_t     source;
    int32_t           pos;
    uint8_t           lift_pct;
    uint8_t           fault;
} door_event_t;

typedef struct {
    bool commissioned;             /* all commissioning items complete */
    bool battery_ok_to_move;       /* energy policy allows starting a move */
    bool obstruction_input_active; /* anti-crush input currently asserted */
} door_guards_t;

typedef enum {
    DACT_NONE,
    DACT_MOVE,    /* start a move to target (door_ctrl: only when idle) */
    DACT_STOP,    /* controlled deceleration */
    DACT_RELEASE, /* move open by release distance, obstruction stays latched */
    DACT_REJECT,  /* command refused, see reject */
} door_action_type_t;

typedef enum {
    REJ_NONE,
    REJ_NOT_COMMISSIONED,
    REJ_POSITION_UNKNOWN,
    REJ_FAULT,
    REJ_BATTERY,
    REJ_OBSTRUCTION_LATCHED,
    REJ_OBSTRUCTION_PRESENT,
    REJ_BUSY,
    REJ_BAD_STATE,
} door_reject_t;

typedef struct {
    door_action_type_t type;
    int32_t            target;
    door_reject_t      reject;
} door_action_t;

typedef struct {
    door_state_t state;
    int32_t      pos;
    bool         pos_valid;
    int32_t      travel;
    int32_t      closure_zone;   /* see coop_config_t.hall_closure_zone_steps */
    bool         obstruction_latched;
    bool         releasing;
    uint8_t      fault;
    int8_t       last_dir;       /* +1 opening, -1 closing, 0 none */
    int32_t      move_target;    /* target of the move in progress */
    bool         pending_valid;  /* move to start after the current stop completes */
    int32_t      pending_target;
} door_fsm_t;

void          door_fsm_init(door_fsm_t *f, int32_t travel, int32_t closure_zone);
door_action_t door_fsm_handle(door_fsm_t *f, const door_event_t *ev, const door_guards_t *g);
bool          door_fsm_is_moving(const door_fsm_t *f);
/* ZCL CurrentPositionLiftPercentage (0 = open, 100 = closed); 0xFF if unknown. */
uint8_t       door_fsm_lift_pct(const door_fsm_t *f);

const char *door_state_name(door_state_t s);
const char *door_reject_name(door_reject_t r);
const char *door_fault_name(uint8_t f);

#ifdef __cplusplus
}
#endif

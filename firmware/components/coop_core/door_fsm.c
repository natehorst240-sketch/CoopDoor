#include "door_fsm.h"

#include <string.h>

static door_action_t act(door_action_type_t t, int32_t target)
{
    door_action_t a = {.type = t, .target = target, .reject = REJ_NONE};
    return a;
}

static door_action_t reject(door_reject_t r)
{
    door_action_t a = {.type = DACT_REJECT, .target = 0, .reject = r};
    return a;
}

void door_fsm_init(door_fsm_t *f, int32_t travel, int32_t closure_zone)
{
    memset(f, 0, sizeof(*f));
    f->state        = DOOR_UNKNOWN;
    f->travel       = travel;
    f->closure_zone = closure_zone;
}

bool door_fsm_is_moving(const door_fsm_t *f)
{
    return f->state == DOOR_OPENING || f->state == DOOR_CLOSING || f->releasing;
}

uint8_t door_fsm_lift_pct(const door_fsm_t *f)
{
    if (!f->pos_valid || f->travel <= 0) return 0xFF;
    int32_t p = f->pos;
    if (p < 0) p = 0;
    if (p > f->travel) p = f->travel;
    /* round to nearest */
    int64_t open_pct = ((int64_t)p * 100 + f->travel / 2) / f->travel;
    return (uint8_t)(100 - open_pct);
}

static door_state_t rest_state(const door_fsm_t *f, int32_t pos)
{
    if (pos >= f->travel) return DOOR_OPEN;
    if (pos <= 0) return DOOR_CLOSED;
    return DOOR_STOPPED;
}

/* Common checks for starting a move to target. While moving, the request is
 * queued behind a controlled stop and fully re-checked when it starts. */
static door_action_t request_move(door_fsm_t *f, int32_t target, const door_guards_t *g)
{
    if (f->state == DOOR_FAULT) return reject(REJ_FAULT);
    if (!g->commissioned) return reject(REJ_NOT_COMMISSIONED);
    if (!f->pos_valid) return reject(REJ_POSITION_UNKNOWN);
    if (f->releasing) return reject(REJ_BUSY);
    if (target < 0) target = 0;
    if (target > f->travel) target = f->travel;

    bool moving  = door_fsm_is_moving(f);
    bool closing = moving ? target < f->move_target : target < f->pos;

    if (closing) {
        if (f->obstruction_latched) return reject(REJ_OBSTRUCTION_LATCHED);
        if (g->obstruction_input_active) return reject(REJ_OBSTRUCTION_PRESENT);
    }

    if (moving) {
        int32_t current = f->pending_valid ? f->pending_target : f->move_target;
        if (target == current) return act(DACT_NONE, target); /* duplicate: coalesce */
        /* Stop the existing trajectory before reversing / retargeting. */
        f->pending_valid  = true;
        f->pending_target = target;
        return act(DACT_STOP, 0);
    }

    if (target == f->pos) return act(DACT_NONE, target);
    if (!g->battery_ok_to_move) return reject(REJ_BATTERY);

    f->state         = closing ? DOOR_CLOSING : DOOR_OPENING;
    f->last_dir      = closing ? -1 : +1;
    f->pending_valid = false;
    f->move_target   = target;
    return act(DACT_MOVE, target);
}

door_action_t door_fsm_handle(door_fsm_t *f, const door_event_t *ev, const door_guards_t *g)
{
    switch (ev->type) {
    case DEV_CMD_OPEN:
        return request_move(f, f->travel, g);

    case DEV_CMD_CLOSE:
        return request_move(f, 0, g);

    case DEV_CMD_GOTO: {
        if (ev->lift_pct > 100) return reject(REJ_BAD_STATE);
        int32_t target = (int32_t)(((int64_t)f->travel * (100 - ev->lift_pct)) / 100);
        return request_move(f, target, g);
    }

    case DEV_CMD_STOP:
        f->pending_valid = false;
        if (door_fsm_is_moving(f)) return act(DACT_STOP, 0);
        return act(DACT_NONE, 0);

    case DEV_CMD_TOGGLE:
        if (door_fsm_is_moving(f)) {
            f->pending_valid = false;
            return act(DACT_STOP, 0);
        }
        switch (f->state) {
        case DOOR_OPEN: return request_move(f, 0, g);
        case DOOR_CLOSED: return request_move(f, f->travel, g);
        case DOOR_OBSTRUCTION: return request_move(f, f->travel, g); /* safe direction */
        case DOOR_STOPPED: return request_move(f, f->last_dir < 0 ? f->travel : 0, g);
        case DOOR_FAULT: return reject(REJ_FAULT);
        default: return reject(REJ_POSITION_UNKNOWN);
        }

    case DEV_CMD_ACK:
        if (door_fsm_is_moving(f)) return reject(REJ_BUSY);
        if (f->state == DOOR_OBSTRUCTION) {
            if (g->obstruction_input_active) return reject(REJ_OBSTRUCTION_PRESENT);
            f->obstruction_latched = false;
            f->state = f->pos_valid ? rest_state(f, f->pos) : DOOR_UNKNOWN;
            return act(DACT_NONE, 0);
        }
        if (f->state == DOOR_FAULT) {
            f->fault = FAULT_NONE;
            f->state = f->obstruction_latched ? DOOR_OBSTRUCTION
                                              : (f->pos_valid ? rest_state(f, f->pos) : DOOR_UNKNOWN);
            return act(DACT_NONE, 0);
        }
        return act(DACT_NONE, 0);

    case DEV_CMD_REF_CLOSED:
    case DEV_CMD_REF_OPEN:
        if (door_fsm_is_moving(f)) return reject(REJ_BUSY);
        if (f->state == DOOR_FAULT) return reject(REJ_FAULT);
        if (f->travel <= 0) return reject(REJ_NOT_COMMISSIONED);
        f->pos       = ev->type == DEV_CMD_REF_CLOSED ? 0 : f->travel;
        f->pos_valid = true;
        if (f->state != DOOR_OBSTRUCTION) f->state = rest_state(f, f->pos);
        return act(DACT_NONE, 0);

    case DEV_MOTION_DONE:
    case DEV_MOTION_STOPPED: {
        bool was_release = f->releasing;
        f->pos       = ev->pos;
        f->releasing = false;
        if (was_release) {
            f->state = DOOR_OBSTRUCTION;
            f->pending_valid = false;
            return act(DACT_NONE, 0);
        }
        if (f->obstruction_latched && f->pos >= f->travel) {
            f->obstruction_latched = false; /* completed reopening clears the latch */
        }
        f->state = f->obstruction_latched ? DOOR_OBSTRUCTION : rest_state(f, f->pos);
        if (f->pending_valid) {
            f->pending_valid = false;
            return request_move(f, f->pending_target, g);
        }
        return act(DACT_NONE, 0);
    }

    case DEV_OBSTRUCTION:
        f->pos           = ev->pos;
        f->pending_valid = false;
        if (f->closure_zone > 0 && f->pos <= f->closure_zone) {
            /* Normal closure compresses the tab (commissioned behaviour). */
            f->state = DOOR_CLOSED;
            return act(DACT_NONE, 0);
        }
        f->state               = DOOR_OBSTRUCTION;
        f->obstruction_latched = true;
        f->releasing           = true;
        return act(DACT_RELEASE, 0);

    case DEV_RELEASE_DONE:
        f->pos       = ev->pos;
        f->releasing = false;
        f->state     = DOOR_OBSTRUCTION;
        return act(DACT_NONE, 0);

    case DEV_FAULT:
        f->state         = DOOR_FAULT;
        f->fault         = ev->fault ? ev->fault : FAULT_INTERNAL;
        f->pos_valid     = false; /* interrupted / untrusted motion */
        f->releasing     = false;
        f->pending_valid = false;
        return act(DACT_NONE, 0);
    }
    return reject(REJ_BAD_STATE);
}

const char *door_state_name(door_state_t s)
{
    static const char *n[] = {"unknown", "open", "closed", "opening", "closing", "stopped", "obstruction", "fault"};
    return (unsigned)s < sizeof(n) / sizeof(n[0]) ? n[s] : "?";
}

const char *door_reject_name(door_reject_t r)
{
    static const char *n[] = {"none", "not_commissioned", "position_unknown", "fault", "battery",
                              "obstruction_latched", "obstruction_present", "busy", "bad_state"};
    return (unsigned)r < sizeof(n) / sizeof(n[0]) ? n[r] : "?";
}

const char *door_fault_name(uint8_t f)
{
    static const char *n[] = {"none", "driver_uart", "driver_diag", "motion_timeout", "battery_critical",
                              "internal", "power_sequence"};
    return f < sizeof(n) / sizeof(n[0]) ? n[f] : "?";
}

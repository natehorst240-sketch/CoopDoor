/*
 * Coordinated two-channel trapezoidal step generator.
 *
 * mp_tick() is called from a fixed-rate timer ISR. It uses integer math only
 * (the ESP32-H2 has no FPU). The master channel follows a trapezoidal velocity
 * profile; the slave channel is spread over the master steps with a Bresenham
 * ratio so both leaves start, accelerate, decelerate and stop together even if
 * their calibrated travel differs.
 *
 * Velocity is held as a Q0.32 fraction of a step per tick. A step is emitted
 * when the 32-bit phase accumulator overflows. Speed is capped at 1/2 step per
 * tick so every STEP pulse gets at least one tick low and one tick high.
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define MP_STEP_MASTER 0x1u
#define MP_STEP_SLAVE  0x2u

typedef struct {
    /* plan */
    uint32_t master_total;
    uint32_t slave_total;
    uint32_t v_start;   /* Q0.32 steps/tick */
    uint32_t v_max;     /* Q0.32 steps/tick */
    uint32_t dv;        /* Q0.32 steps/tick per tick */
    /* state */
    uint32_t v;
    uint32_t phase;
    uint32_t master_done;
    uint32_t slave_done;
    uint32_t slave_acc;
    uint32_t accel_steps; /* master steps taken while accelerating */
    bool     stopping;    /* decelerate to v_start, then finish early */
    bool     finished;
} mp_state_t;

/* Plan a move. Returns false if parameters are out of range.
 * master_steps must be >= slave_steps. */
bool mp_plan(mp_state_t *mp, uint32_t master_steps, uint32_t slave_steps, uint32_t start_sps,
             uint32_t max_sps, uint32_t accel_sps2, uint32_t tick_hz);

/* Advance one tick. Returns MP_STEP_* bits for the steps to emit this tick. */
uint32_t mp_tick(mp_state_t *mp);

/* Request a controlled (decelerating) stop. */
void mp_request_stop(mp_state_t *mp);

/* Upper bound on ticks the planned move can take (for timeouts). */
uint64_t mp_worst_case_ticks(const mp_state_t *mp);

#ifdef __cplusplus
}
#endif

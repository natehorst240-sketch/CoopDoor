#include "motion_profile.h"

#include <string.h>

#ifdef ESP_PLATFORM
#include "esp_attr.h"
#define MP_ISR_ATTR IRAM_ATTR
#else
#define MP_ISR_ATTR
#endif

#define Q32_HALF 0x80000000ull

static uint32_t sps_to_q32(uint32_t sps, uint32_t tick_hz)
{
    uint64_t q = ((uint64_t)sps << 32) / tick_hz;
    return q >= Q32_HALF ? (uint32_t)(Q32_HALF - 1) : (uint32_t)q;
}

bool mp_plan(mp_state_t *mp, uint32_t master_steps, uint32_t slave_steps, uint32_t start_sps,
             uint32_t max_sps, uint32_t accel_sps2, uint32_t tick_hz)
{
    memset(mp, 0, sizeof(*mp));
    mp->finished = true;
    if (tick_hz < 1000 || master_steps == 0 || slave_steps > master_steps) return false;
    if (start_sps == 0 || max_sps < start_sps || accel_sps2 == 0) return false;
    if ((uint64_t)max_sps * 2 > tick_hz) return false; /* >= 1 tick low + 1 tick high */

    mp->master_total = master_steps;
    mp->slave_total  = slave_steps;
    mp->v_start      = sps_to_q32(start_sps, tick_hz);
    mp->v_max        = sps_to_q32(max_sps, tick_hz);
    uint64_t dv      = ((uint64_t)accel_sps2 << 32) / ((uint64_t)tick_hz * tick_hz);
    mp->dv           = dv == 0 ? 1 : (uint32_t)dv;
    mp->v            = mp->v_start;
    mp->finished     = false;
    return true;
}

uint32_t MP_ISR_ATTR mp_tick(mp_state_t *mp)
{
    if (mp->finished) return 0;

    uint32_t remaining = mp->master_total - mp->master_done;
    bool decel = mp->stopping || remaining <= mp->accel_steps;

    if (decel) {
        if (mp->v > mp->v_start + mp->dv) {
            mp->v -= mp->dv;
        } else {
            mp->v = mp->v_start;
            if (mp->stopping) {
                mp->finished = true; /* controlled stop complete */
                return 0;
            }
        }
    } else if (mp->v < mp->v_max) {
        uint32_t nv = mp->v + mp->dv;
        mp->v = (nv > mp->v_max || nv < mp->v) ? mp->v_max : nv;
    }

    uint32_t out = 0;
    uint32_t np  = mp->phase + mp->v;
    if (np < mp->phase) { /* overflow: one master step */
        out |= MP_STEP_MASTER;
        mp->master_done++;
        if (!decel && mp->v < mp->v_max) mp->accel_steps++;
        mp->slave_acc += mp->slave_total;
        if (mp->slave_acc >= mp->master_total && mp->slave_done < mp->slave_total) {
            mp->slave_acc -= mp->master_total;
            mp->slave_done++;
            out |= MP_STEP_SLAVE;
        }
        if (mp->master_done >= mp->master_total) mp->finished = true;
    }
    mp->phase = np;
    return out;
}

void MP_ISR_ATTR mp_request_stop(mp_state_t *mp) /* called from the step ISR */
{
    mp->stopping = true;
}

uint64_t mp_worst_case_ticks(const mp_state_t *mp)
{
    if (mp->v_start == 0) return 0;
    /* Every step happens no slower than v_start: ticks <= steps / v_start. */
    return ((uint64_t)mp->master_total << 32) / mp->v_start + 1;
}

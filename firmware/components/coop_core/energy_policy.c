#include "energy_policy.h"

batt_state_t energy_update(batt_state_t prev, bool valid, uint32_t mv, const batt_thresholds_t *t)
{
    if (!valid) return BATT_UNKNOWN;

    if (mv < t->critical_mv) return BATT_CRITICAL;

    switch (prev) {
    case BATT_CRITICAL:
        if (mv < (uint32_t)t->critical_mv + t->hyst_mv) return BATT_CRITICAL;
        /* recovered above critical+hyst: at best LOW until low+hyst */
        return mv >= (uint32_t)t->low_mv + t->hyst_mv ? BATT_NORMAL : BATT_LOW;
    case BATT_LOW:
        return mv >= (uint32_t)t->low_mv + t->hyst_mv ? BATT_NORMAL : BATT_LOW;
    case BATT_NORMAL:
        return mv < t->low_mv ? BATT_LOW : BATT_NORMAL;
    case BATT_UNKNOWN:
    default:
        return mv < t->low_mv ? BATT_LOW : BATT_NORMAL;
    }
}

uint32_t energy_batt_mv_from_adc_mv(uint32_t adc_mv, uint16_t corr_x10000)
{
    /* battery = adc * 5.7 * corr */
    uint64_t v = (uint64_t)adc_mv * 57u * corr_x10000;
    return (uint32_t)(v / 100000u);
}

uint8_t energy_percent_estimate(uint32_t mv)
{
    if (mv <= 3300) return 0;
    if (mv >= 4150) return 100;
    return (uint8_t)(((mv - 3300) * 100u) / (4150 - 3300));
}

const char *energy_state_name(batt_state_t s)
{
    switch (s) {
    case BATT_NORMAL: return "normal";
    case BATT_LOW: return "low";
    case BATT_CRITICAL: return "critical";
    default: return "unknown";
    }
}

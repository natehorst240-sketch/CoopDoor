#include "coop_config.h"

#include <stddef.h>
#include <stdlib.h>
#include <string.h>

void coop_config_defaults(coop_config_t *cfg)
{
    memset(cfg, 0, sizeof(*cfg));
    cfg->version = COOP_CONFIG_VERSION;

    cfg->hall_l_active_level     = CFG_UNSET_U8;
    cfg->hall_l_pull             = HALL_PULL_UP;
    cfg->hall_closure_zone_steps = 0;

    cfg->dir_open_level     = CFG_UNSET_U8;
    cfg->shaft_mode         = SHAFT_UNSET;
    cfg->microsteps         = 16;   /* reference section 6, proposed */
    cfg->run_current_ma_rms = 450;  /* reference section 6, proposed */
    cfg->rsense_mohm        = 110;  /* VERIFY against the installed BTT module */
    cfg->spreadcycle        = 1;
    cfg->travel_steps_left  = 0;
    cfg->travel_steps_right = 0;
    cfg->start_speed_sps    = 200;
    cfg->max_speed_sps      = 1600; /* 0.5 rev/s at 16 microsteps: conservative start */
    cfg->accel_sps2         = 1600;
    cfg->release_steps      = 0;
    cfg->release_speed_sps  = 400;
    cfg->motor_settle_ms    = 500;  /* conservative placeholder; measure VM12/VIO_SW rise */
    cfg->diag_stop          = 1;
    cfg->motion_verified    = 0;

    cfg->batt_critical_mv     = 3300; /* schematic note; provisional */
    cfg->batt_low_mv          = 3500; /* provisional */
    cfg->batt_hyst_mv         = 100;
    cfg->batt_move_min_mv     = 3450; /* provisional */
    cfg->batt_adc_corr_x10000 = 10000;

    cfg->zb_poll_ms         = 1000;
    cfg->zb_poll_motion_ms  = 250;
    cfg->telemetry_period_s = 600;
}

uint32_t coop_config_missing(const coop_config_t *cfg)
{
    uint32_t m = 0;
    if (cfg->hall_l_active_level > 1) m |= CFG_MISSING_HALL_POLARITY;
    if (cfg->dir_open_level > 1) m |= CFG_MISSING_DIRECTION;
    if (cfg->shaft_mode == SHAFT_UNSET || cfg->shaft_mode > SHAFT_INVERT_RIGHT) m |= CFG_MISSING_SHAFT;
    if (cfg->travel_steps_left == 0 || cfg->travel_steps_right == 0) m |= CFG_MISSING_TRAVEL;
    if (cfg->release_steps == 0) m |= CFG_MISSING_RELEASE;
    if (!cfg->motion_verified) m |= CFG_MISSING_MOTION_VERIFY;
    return m;
}

uint32_t coop_config_master_travel(const coop_config_t *cfg)
{
    return cfg->travel_steps_left >= cfg->travel_steps_right ? cfg->travel_steps_left : cfg->travel_steps_right;
}

const char *coop_config_validate(const coop_config_t *cfg)
{
    if (cfg->version != COOP_CONFIG_VERSION) return "version";
    if (cfg->hall_l_active_level > 1 && cfg->hall_l_active_level != CFG_UNSET_U8) return "hall_l_active_level";
    if (cfg->hall_l_pull > HALL_PULL_DOWN) return "hall_l_pull";
    if (cfg->dir_open_level > 1 && cfg->dir_open_level != CFG_UNSET_U8) return "dir_open_level";
    if (cfg->shaft_mode > SHAFT_INVERT_RIGHT) return "shaft_mode";
    switch (cfg->microsteps) {
    case 1: case 2: case 4: case 8: case 16: case 32: case 64: case 128: case 256: break;
    default: return "microsteps";
    }
    /* 11HS20-0674S datasheet: 0.67 A/phase. Do not allow more than that. */
    if (cfg->run_current_ma_rms < 50 || cfg->run_current_ma_rms > 670) return "run_current_ma_rms";
    if (cfg->rsense_mohm < 50 || cfg->rsense_mohm > 500) return "rsense_mohm";
    if (cfg->spreadcycle > 1) return "spreadcycle";
    if (cfg->start_speed_sps < 10 || cfg->start_speed_sps > cfg->max_speed_sps) return "start_speed_sps";
    if (cfg->max_speed_sps > 10000) return "max_speed_sps";
    if (cfg->accel_sps2 < 10 || cfg->accel_sps2 > 100000) return "accel_sps2";
    if (cfg->release_speed_sps < cfg->start_speed_sps || cfg->release_speed_sps > cfg->max_speed_sps)
        return "release_speed_sps";
    if (cfg->travel_steps_left > 2000000 || cfg->travel_steps_right > 2000000) return "travel_steps";
    if (cfg->release_steps > coop_config_master_travel(cfg) && cfg->release_steps != 0 &&
        coop_config_master_travel(cfg) != 0)
        return "release_steps";
    if (cfg->hall_closure_zone_steps > coop_config_master_travel(cfg)) return "hall_closure_zone_steps";
    if (cfg->motor_settle_ms < 20 || cfg->motor_settle_ms > 5000) return "motor_settle_ms";
    if (cfg->diag_stop > 1 || cfg->motion_verified > 1) return "flag";
    if (cfg->batt_critical_mv < 2800 || cfg->batt_critical_mv >= cfg->batt_low_mv) return "batt_critical_mv";
    if (cfg->batt_low_mv > 4200) return "batt_low_mv";
    if (cfg->batt_hyst_mv > 500) return "batt_hyst_mv";
    if (cfg->batt_move_min_mv < cfg->batt_critical_mv || cfg->batt_move_min_mv > 4200) return "batt_move_min_mv";
    if (cfg->batt_adc_corr_x10000 < 9000 || cfg->batt_adc_corr_x10000 > 11000) return "batt_adc_corr_x10000";
    if (cfg->zb_poll_ms < 100 || cfg->zb_poll_ms > 60000) return "zb_poll_ms";
    if (cfg->zb_poll_motion_ms < 100 || cfg->zb_poll_motion_ms > cfg->zb_poll_ms) return "zb_poll_motion_ms";
    if (cfg->telemetry_period_s < 60 || cfg->telemetry_period_s > 86400) return "telemetry_period_s";
    return NULL;
}

/* ---- name table for console get/set ---- */

typedef struct {
    const char *name;
    size_t      offset;
    uint8_t     size;
} field_t;

#define F(n) {#n, offsetof(coop_config_t, n), sizeof(((coop_config_t *)0)->n)}
static const field_t s_fields[] = {
    F(hall_l_active_level), F(hall_l_pull), F(hall_closure_zone_steps),
    F(dir_open_level), F(shaft_mode), F(microsteps), F(run_current_ma_rms), F(rsense_mohm),
    F(spreadcycle), F(travel_steps_left), F(travel_steps_right), F(start_speed_sps),
    F(max_speed_sps), F(accel_sps2), F(release_steps), F(release_speed_sps), F(motor_settle_ms),
    F(diag_stop), F(motion_verified),
    F(batt_critical_mv), F(batt_low_mv), F(batt_hyst_mv), F(batt_move_min_mv), F(batt_adc_corr_x10000),
    F(zb_poll_ms), F(zb_poll_motion_ms), F(telemetry_period_s),
};
#undef F

static uint32_t read_field(const coop_config_t *cfg, const field_t *f)
{
    const uint8_t *p = (const uint8_t *)cfg + f->offset;
    switch (f->size) {
    case 1: return *p;
    case 2: { uint16_t v; memcpy(&v, p, 2); return v; }
    default: { uint32_t v; memcpy(&v, p, 4); return v; }
    }
}

bool coop_config_set(coop_config_t *cfg, const char *key, const char *value)
{
    if (!key || !value || !*value) return false;
    char *end = NULL;
    unsigned long v = strtoul(value, &end, 0);
    if (!end || *end != '\0' || value[0] == '-') return false;
    for (size_t i = 0; i < sizeof(s_fields) / sizeof(s_fields[0]); i++) {
        const field_t *f = &s_fields[i];
        if (strcmp(f->name, key) != 0) continue;
        uint8_t *p = (uint8_t *)cfg + f->offset;
        switch (f->size) {
        case 1: if (v > 0xFF) return false; *p = (uint8_t)v; return true;
        case 2: { if (v > 0xFFFF) return false; uint16_t x = (uint16_t)v; memcpy(p, &x, 2); return true; }
        default: { if (v > 0xFFFFFFFFul) return false; uint32_t x = (uint32_t)v; memcpy(p, &x, 4); return true; }
        }
    }
    return false;
}

bool coop_config_get(const coop_config_t *cfg, unsigned index, const char **key, uint32_t *value)
{
    if (index >= sizeof(s_fields) / sizeof(s_fields[0])) return false;
    *key   = s_fields[index].name;
    *value = read_field(cfg, &s_fields[index]);
    return true;
}

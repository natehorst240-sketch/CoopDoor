#pragma once

#include "coop_config.h"
#include "esp_err.h"

/* Load from NVS; falls back to defaults if missing or invalid. */
void      config_store_load(coop_config_t *cfg);
/* Validate, then write to NVS. Not called during motion (no per-step writes). */
esp_err_t config_store_save(const coop_config_t *cfg);

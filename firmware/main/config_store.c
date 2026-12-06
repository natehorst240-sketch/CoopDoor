#include "config_store.h"

#include "esp_log.h"
#include "nvs.h"

static const char *TAG = "config";
#define NS  "coop"
#define KEY "cfg"

void config_store_load(coop_config_t *cfg)
{
    nvs_handle_t h;
    coop_config_t tmp;
    size_t        len = sizeof(tmp);
    if (nvs_open(NS, NVS_READONLY, &h) == ESP_OK) {
        esp_err_t err = nvs_get_blob(h, KEY, &tmp, &len);
        nvs_close(h);
        if (err == ESP_OK && len == sizeof(tmp)) {
            const char *bad = coop_config_validate(&tmp);
            if (!bad) {
                *cfg = tmp;
                ESP_LOGI(TAG, "loaded");
                return;
            }
            ESP_LOGW(TAG, "stored config invalid (%s): using defaults", bad);
        } else {
            ESP_LOGW(TAG, "no stored config: using defaults");
        }
    }
    coop_config_defaults(cfg);
}

esp_err_t config_store_save(const coop_config_t *cfg)
{
    const char *bad = coop_config_validate(cfg);
    if (bad) {
        ESP_LOGE(TAG, "refusing to save: %s out of range", bad);
        return ESP_ERR_INVALID_ARG;
    }
    nvs_handle_t h;
    esp_err_t    err = nvs_open(NS, NVS_READWRITE, &h);
    if (err != ESP_OK) return err;
    err = nvs_set_blob(h, KEY, cfg, sizeof(*cfg));
    if (err == ESP_OK) err = nvs_commit(h);
    nvs_close(h);
    return err;
}

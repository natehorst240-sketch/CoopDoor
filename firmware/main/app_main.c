/*
 * Coop Carrier Rev D firmware: Olimex ESP32-H2-DevKit-LiPo Rev A.
 */
#include "board.h"
#include "config_store.h"
#include "console.h"
#include "door_ctrl.h"
#include "esp_log.h"
#include "esp_pm.h"
#include "inputs.h"
#include "nvs_flash.h"
#include "power_mon.h"
#include "zb_app.h"

static const char *TAG = "app";

void app_main(void)
{
    /* Motor rail off and both drivers disabled before anything else. */
    board_early_init();
    board_disable_sleep_select();

    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        err = nvs_flash_init();
    }
    ESP_ERROR_CHECK(err);

    coop_config_t cfg;
    config_store_load(&cfg);
    board_config_hall(cfg.hall_l_pull);
    uint32_t missing = coop_config_missing(&cfg);
    if (missing) {
        ESP_LOGW(TAG, "commissioning incomplete (0x%02lx): door motion restricted to service jogs",
                 (unsigned long)missing);
    }

#if CONFIG_PM_ENABLE
    esp_pm_config_t pm = {
        .max_freq_mhz       = CONFIG_ESP_DEFAULT_CPU_FREQ_MHZ,
        .min_freq_mhz       = CONFIG_ESP_DEFAULT_CPU_FREQ_MHZ,
        .light_sleep_enable = true,
    };
    ESP_ERROR_CHECK(esp_pm_configure(&pm));
#endif

    if (power_mon_init() != ESP_OK) ESP_LOGE(TAG, "ADC init failed: battery reported as unknown");

    door_ctrl_start(&cfg, zb_app_publish);
    inputs_start();
    zb_app_start(cfg.zb_poll_ms);
    console_start();
}

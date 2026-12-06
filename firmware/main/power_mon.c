#include "power_mon.h"

#include "board.h"
#include "energy_policy.h"
#include "esp_adc/adc_cali.h"
#include "esp_adc/adc_cali_scheme.h"
#include "esp_adc/adc_oneshot.h"
#include "esp_check.h"
#include "esp_log.h"
#include "esp_timer.h"

static const char *TAG = "power_mon";

/* The module divider (4.7M/1M, 100 nF) has a ~82 ms time constant: ignore
 * readings until it has settled after boot. */
#define BATT_SETTLE_US (500 * 1000)
#define SAMPLES        16

static adc_oneshot_unit_handle_t s_adc;
static adc_cali_handle_t         s_cali_batt, s_cali_light;
static adc_channel_t             s_ch_batt, s_ch_light;
static bool                      s_ok;

static esp_err_t make_cali(adc_channel_t ch, adc_atten_t atten, adc_cali_handle_t *out)
{
    adc_cali_curve_fitting_config_t c = {
        .unit_id  = ADC_UNIT_1,
        .chan     = ch,
        .atten    = atten,
        .bitwidth = ADC_BITWIDTH_DEFAULT,
    };
    return adc_cali_create_scheme_curve_fitting(&c, out);
}

esp_err_t power_mon_init(void)
{
    adc_unit_t unit;
    ESP_RETURN_ON_ERROR(adc_oneshot_io_to_channel(PIN_BATT_ADC, &unit, &s_ch_batt), TAG, "batt io");
    ESP_RETURN_ON_ERROR(adc_oneshot_io_to_channel(PIN_LIGHT_ADC, &unit, &s_ch_light), TAG, "light io");

    adc_oneshot_unit_init_cfg_t uc = {.unit_id = ADC_UNIT_1};
    ESP_RETURN_ON_ERROR(adc_oneshot_new_unit(&uc, &s_adc), TAG, "unit");

    /* Battery node is <= ~737 mV at 4.2 V: 2.5 dB attenuation keeps it in range
     * with margin. Light can reach 3.3 V: 12 dB. */
    adc_oneshot_chan_cfg_t cb = {.atten = ADC_ATTEN_DB_2_5, .bitwidth = ADC_BITWIDTH_DEFAULT};
    adc_oneshot_chan_cfg_t cl = {.atten = ADC_ATTEN_DB_12, .bitwidth = ADC_BITWIDTH_DEFAULT};
    ESP_RETURN_ON_ERROR(adc_oneshot_config_channel(s_adc, s_ch_batt, &cb), TAG, "batt ch");
    ESP_RETURN_ON_ERROR(adc_oneshot_config_channel(s_adc, s_ch_light, &cl), TAG, "light ch");
    ESP_RETURN_ON_ERROR(make_cali(s_ch_batt, ADC_ATTEN_DB_2_5, &s_cali_batt), TAG, "batt cali");
    ESP_RETURN_ON_ERROR(make_cali(s_ch_light, ADC_ATTEN_DB_12, &s_cali_light), TAG, "light cali");
    s_ok = true;
    return ESP_OK;
}

static bool read_mv(adc_channel_t ch, adc_cali_handle_t cali, uint32_t *mv)
{
    if (!s_ok) return false;
    int32_t sum = 0;
    for (int i = 0; i < SAMPLES; i++) {
        int raw = 0, v = 0;
        if (adc_oneshot_read(s_adc, ch, &raw) != ESP_OK) return false;
        if (adc_cali_raw_to_voltage(cali, raw, &v) != ESP_OK) return false;
        sum += v;
    }
    *mv = (uint32_t)(sum / SAMPLES);
    return true;
}

bool power_mon_battery_mv(uint16_t corr_x10000, uint32_t *mv)
{
    if (esp_timer_get_time() < BATT_SETTLE_US) return false;
    uint32_t adc_mv;
    if (!read_mv(s_ch_batt, s_cali_batt, &adc_mv)) return false;
    /* An open BAT_SENS_E1 jumper or broken divider reads ~0. */
    if (adc_mv < 300) {
        ESP_LOGW(TAG, "battery ADC node %lu mV: implausible (is BAT_SENS_E1 bridged?)", (unsigned long)adc_mv);
        return false;
    }
    *mv = energy_batt_mv_from_adc_mv(adc_mv, corr_x10000);
    return true;
}

bool power_mon_light_mv(uint32_t *mv)
{
    return read_mv(s_ch_light, s_cali_light, mv);
}

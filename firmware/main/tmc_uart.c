#include "tmc_uart.h"

#include <string.h>

#include "board.h"
#include "driver/uart.h"
#include "esp_check.h"
#include "esp_log.h"
#include "tmc2209_proto.h"

static const char *TAG = "tmc";

#define TMC_UART_NUM   UART_NUM_1
#define TMC_BAUD       115200
#define TMC_TIMEOUT_MS 20
#define TMC_RETRIES    3

static bool s_inited;

esp_err_t tmc_uart_init(void)
{
    if (s_inited) return ESP_OK;
    uart_config_t c = {
        .baud_rate  = TMC_BAUD,
        .data_bits  = UART_DATA_8_BITS,
        .parity     = UART_PARITY_DISABLE,
        .stop_bits  = UART_STOP_BITS_1,
        .flow_ctrl  = UART_HW_FLOWCTRL_DISABLE,
        .source_clk = UART_SCLK_DEFAULT,
    };
    ESP_RETURN_ON_ERROR(uart_driver_install(TMC_UART_NUM, 256, 0, 0, NULL, 0), TAG, "install");
    ESP_RETURN_ON_ERROR(uart_param_config(TMC_UART_NUM, &c), TAG, "param");
    ESP_RETURN_ON_ERROR(uart_set_pin(TMC_UART_NUM, PIN_UART_TX, PIN_UART_RX, UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE),
                        TAG, "pins");
    /* No internal pull on RX: the bus is driven through R6/R7. */
    gpio_set_pull_mode(PIN_UART_RX, GPIO_FLOATING);
    s_inited = true;
    return ESP_OK;
}

void tmc_uart_deinit(void)
{
    if (!s_inited) return;
    uart_driver_delete(TMC_UART_NUM);
    s_inited = false;
    /* Back to high-impedance, no pulls. */
    gpio_set_direction(PIN_UART_TX, GPIO_MODE_INPUT);
    gpio_set_pull_mode(PIN_UART_TX, GPIO_FLOATING);
    gpio_set_direction(PIN_UART_RX, GPIO_MODE_INPUT);
    gpio_set_pull_mode(PIN_UART_RX, GPIO_FLOATING);
}

static esp_err_t send_with_echo(const uint8_t *buf, size_t len)
{
    uint8_t echo[8];
    uart_flush_input(TMC_UART_NUM);
    if (uart_write_bytes(TMC_UART_NUM, buf, len) != (int)len) return ESP_FAIL;
    if (uart_wait_tx_done(TMC_UART_NUM, pdMS_TO_TICKS(TMC_TIMEOUT_MS)) != ESP_OK) return ESP_ERR_TIMEOUT;
    int n = uart_read_bytes(TMC_UART_NUM, echo, len, pdMS_TO_TICKS(TMC_TIMEOUT_MS));
    if (n != (int)len || memcmp(echo, buf, len) != 0) {
        ESP_LOGW(TAG, "bus echo mismatch (%d/%u bytes)", n, (unsigned)len);
        return ESP_ERR_INVALID_RESPONSE;
    }
    return ESP_OK;
}

esp_err_t tmc_write(uint8_t addr, uint8_t reg, uint32_t value)
{
    if (!s_inited) return ESP_ERR_INVALID_STATE;
    uint8_t d[8];
    tmc_build_write(d, addr, reg, value);
    return send_with_echo(d, sizeof(d));
}

esp_err_t tmc_read(uint8_t addr, uint8_t reg, uint32_t *value)
{
    if (!s_inited) return ESP_ERR_INVALID_STATE;
    uint8_t req[4], rsp[8];
    tmc_build_read_req(req, addr, reg);
    esp_err_t err = ESP_FAIL;
    for (int attempt = 0; attempt < TMC_RETRIES; attempt++) {
        err = send_with_echo(req, sizeof(req));
        if (err != ESP_OK) continue;
        int n = uart_read_bytes(TMC_UART_NUM, rsp, sizeof(rsp), pdMS_TO_TICKS(TMC_TIMEOUT_MS));
        if (n == (int)sizeof(rsp) && tmc_parse_reply(rsp, reg, value)) return ESP_OK;
        err = ESP_ERR_INVALID_RESPONSE;
    }
    return err;
}

esp_err_t tmc_configure(uint8_t addr, const coop_config_t *cfg, bool shaft, tmc_report_t *rep)
{
    memset(rep, 0, sizeof(*rep));
    tmc_current_t cur;
    uint8_t       mres;
    ESP_RETURN_ON_FALSE(tmc_current_from_ma(cfg->run_current_ma_rms, cfg->rsense_mohm, &cur), ESP_ERR_INVALID_ARG,
                        TAG, "current");
    ESP_RETURN_ON_FALSE(tmc_mres_from_microsteps(cfg->microsteps, &mres), ESP_ERR_INVALID_ARG, TAG, "microsteps");

    uint32_t ioin = 0, ifcnt0 = 0, ifcnt1 = 0;
    ESP_RETURN_ON_ERROR(tmc_read(addr, TMC_REG_IOIN, &ioin), TAG, "addr %u: no reply to IOIN", addr);
    rep->present = true;
    rep->version = (uint8_t)(ioin >> 24);
    ESP_RETURN_ON_FALSE(rep->version == TMC_IOIN_VERSION_2209, ESP_ERR_NOT_SUPPORTED, TAG,
                        "addr %u: unexpected version 0x%02x", addr, rep->version);
    ESP_RETURN_ON_ERROR(tmc_read(addr, TMC_REG_IFCNT, &ifcnt0), TAG, "ifcnt");

    const uint32_t gconf    = tmc_gconf_value(cfg->spreadcycle, shaft);
    const uint32_t chopconf = tmc_chopconf_value(mres, cur.vsense);
    /* IHOLD = IRUN: drivers are only enabled during motion and the short pause
     * before an obstruction release; they are disabled (and unpowered) at rest. */
    const uint32_t ihold_irun = tmc_ihold_irun_value(cur.cs, cur.cs, 1);

    ESP_RETURN_ON_ERROR(tmc_write(addr, TMC_REG_GCONF, gconf), TAG, "gconf");
    ESP_RETURN_ON_ERROR(tmc_write(addr, TMC_REG_CHOPCONF, chopconf), TAG, "chopconf");
    ESP_RETURN_ON_ERROR(tmc_write(addr, TMC_REG_IHOLD_IRUN, ihold_irun), TAG, "ihold_irun");
    ESP_RETURN_ON_ERROR(tmc_write(addr, TMC_REG_GSTAT, 0x7), TAG, "gstat clear");

    ESP_RETURN_ON_ERROR(tmc_read(addr, TMC_REG_IFCNT, &ifcnt1), TAG, "ifcnt");
    ESP_RETURN_ON_ERROR(tmc_read(addr, TMC_REG_GCONF, &rep->gconf), TAG, "gconf rb");
    ESP_RETURN_ON_ERROR(tmc_read(addr, TMC_REG_CHOPCONF, &rep->chopconf), TAG, "chopconf rb");
    tmc_read(addr, TMC_REG_DRV_STATUS, &rep->drv_status);

    rep->cs            = cur.cs;
    rep->vsense        = cur.vsense;
    rep->actual_ma_rms = cur.actual_ma_rms;

    uint8_t writes = (uint8_t)((ifcnt1 - ifcnt0) & 0xFF);
    if (writes != 4 || (rep->gconf & 0x3FF) != (gconf & 0x3FF) || rep->chopconf != chopconf) {
        ESP_LOGE(TAG, "addr %u verify failed: writes=%u gconf=0x%08lx/0x%08lx chop=0x%08lx/0x%08lx", addr, writes,
                 (unsigned long)rep->gconf, (unsigned long)gconf, (unsigned long)rep->chopconf,
                 (unsigned long)chopconf);
        return ESP_ERR_INVALID_RESPONSE;
    }
    ESP_LOGI(TAG, "addr %u ok: CS=%u vsense=%d (~%lu mA RMS with Rsense %u mOhm), mres=%u, shaft=%d", addr, cur.cs,
             cur.vsense, (unsigned long)cur.actual_ma_rms, cfg->rsense_mohm, mres, shaft);
    return ESP_OK;
}

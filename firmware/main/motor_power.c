#include "motor_power.h"

#include "board.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

static const char *TAG = "motor_pwr";
static bool        s_on;
static int64_t     s_off_at_us;

static void drive(gpio_num_t pin, int level)
{
    gpio_set_level(pin, level);
    gpio_set_direction(pin, GPIO_MODE_OUTPUT);
    gpio_set_level(pin, level);
}

static void release(gpio_num_t pin)
{
    gpio_set_direction(pin, GPIO_MODE_INPUT);
    gpio_set_pull_mode(pin, GPIO_FLOATING);
}

esp_err_t motor_power_on(uint16_t settle_ms)
{
    if (s_on) return ESP_OK;

    int64_t since_off_ms = (esp_timer_get_time() - s_off_at_us) / 1000;
    if (s_off_at_us != 0 && since_off_ms < MOTOR_MIN_OFF_MS) {
        vTaskDelay(pdMS_TO_TICKS(MOTOR_MIN_OFF_MS - since_off_ms));
    }

    /* Enables stay HIGH (disabled) throughout. */
    gpio_set_level(PIN_EN_L_N, 1);
    gpio_set_level(PIN_EN_R_N, 1);
    /* STEP idle level is HIGH (rising edge = step): pin already pulled HIGH, so
     * switching to output HIGH causes no edge. */
    drive(PIN_STEP_L, 1);
    drive(PIN_STEP_R, 1);
    drive(PIN_DIR, 0);

    gpio_set_level(PIN_MOTOR_PWR_EN, 1);
    s_on = true;
    ESP_LOGI(TAG, "motor rail on, settling %u ms (no VM12 power-good signal exists)", settle_ms);
    vTaskDelay(pdMS_TO_TICKS(settle_ms));
    return ESP_OK;
}

void motor_power_off(void)
{
    /* Both enables HIGH BEFORE the rail goes down. */
    gpio_set_level(PIN_EN_L_N, 1);
    gpio_set_level(PIN_EN_R_N, 1);
    gpio_set_level(PIN_MOTOR_PWR_EN, 0);
    if (s_on) s_off_at_us = esp_timer_get_time();
    s_on = false;
    /* Low-consumption idle: STEP lines released to the module pull-ups (HIGH),
     * DIR/UART/DIAG high-impedance with no internal pulls. */
    release(PIN_STEP_L);
    release(PIN_STEP_R);
    release(PIN_DIR);
    release(PIN_UART_TX);
    release(PIN_UART_RX);
    release(PIN_DIAG_L);
    release(PIN_DIAG_R);
}

bool motor_power_is_on(void)
{
    return s_on;
}

void motor_enable(bool left, bool right)
{
    if (!s_on) {
        left = right = false;
    }
    gpio_set_level(PIN_EN_L_N, left ? 0 : 1);
    gpio_set_level(PIN_EN_R_N, right ? 0 : 1);
}

void motor_set_dir(int level)
{
    gpio_set_level(PIN_DIR, level ? 1 : 0);
}

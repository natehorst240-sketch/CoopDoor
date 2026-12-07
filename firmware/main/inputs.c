#include "inputs.h"

#include "board.h"
#include "door_ctrl.h"
#include "esp_attr.h"
#include "esp_log.h"
#include "esp_sleep.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "zb_app.h"

static const char *TAG = "inputs";

#define POLL_MS          10
#define DEBOUNCE_SAMPLES 3
#define SHORT_MAX_MS     3000
#define LONG_MIN_MS      5000
#define BOOT_RESET_MS    10000

static TaskHandle_t s_task;

static void IRAM_ATTR btn_isr(void *arg)
{
    gpio_num_t pin = (gpio_num_t)(intptr_t)arg;
    gpio_intr_disable(pin); /* re-enabled by the task after release */
    BaseType_t woken = pdFALSE;
    xTaskNotifyFromISR(s_task, 1u << pin, eSetBits, &woken);
    portYIELD_FROM_ISR(woken);
}

/* Returns press duration in ms, or 0 if it was a glitch. */
static uint32_t measure_press(gpio_num_t pin)
{
    int low = 0;
    for (int i = 0; i < DEBOUNCE_SAMPLES; i++) {
        vTaskDelay(pdMS_TO_TICKS(POLL_MS));
        if (gpio_get_level(pin) == 0) low++;
    }
    if (low < DEBOUNCE_SAMPLES) return 0;
    uint32_t ms = DEBOUNCE_SAMPLES * POLL_MS;
    int      high_count = 0;
    while (high_count < DEBOUNCE_SAMPLES && ms < 60000) {
        vTaskDelay(pdMS_TO_TICKS(POLL_MS));
        ms += POLL_MS;
        high_count = gpio_get_level(pin) ? high_count + 1 : 0;
    }
    return ms;
}

static void rearm(gpio_num_t pin)
{
    gpio_wakeup_enable(pin, GPIO_INTR_LOW_LEVEL);
    gpio_intr_enable(pin);
}

static void inputs_task(void *arg)
{
    for (;;) {
        uint32_t bits = 0;
        xTaskNotifyWait(0, UINT32_MAX, &bits, portMAX_DELAY);

        if (bits & (1u << PIN_MAN_SW)) {
            gpio_wakeup_disable(PIN_MAN_SW);
            uint32_t ms = measure_press(PIN_MAN_SW);
            if (ms > 0) {
                door_event_t ev = {.source = SRC_BUTTON};
                if (ms < SHORT_MAX_MS) {
                    ev.type = DEV_CMD_TOGGLE;
                } else if (ms >= LONG_MIN_MS) {
                    ev.type = DEV_CMD_ACK;
                } else {
                    ESP_LOGI(TAG, "button %lu ms: ignored (between short and long)", (unsigned long)ms);
                    rearm(PIN_MAN_SW);
                    continue;
                }
                ESP_LOGI(TAG, "button %lu ms -> %s", (unsigned long)ms, ev.type == DEV_CMD_TOGGLE ? "toggle" : "ack");
                if (!door_ctrl_post(&ev)) ESP_LOGW(TAG, "door queue full");
            }
            rearm(PIN_MAN_SW);
        }
        if (bits & (1u << PIN_BOOT_BTN)) {
            gpio_wakeup_disable(PIN_BOOT_BTN);
            uint32_t ms = measure_press(PIN_BOOT_BTN);
            if (ms >= BOOT_RESET_MS) {
                ESP_LOGW(TAG, "BOOT held %lu ms: Zigbee factory reset", (unsigned long)ms);
                zb_app_factory_reset(); /* restarts */
            }
            rearm(PIN_BOOT_BTN);
        }
    }
}

void inputs_start(void)
{
    xTaskCreate(inputs_task, "inputs", 3072, NULL, 5, &s_task);
    gpio_install_isr_service(0);
    const gpio_num_t pins[] = {PIN_MAN_SW, PIN_BOOT_BTN};
    for (size_t i = 0; i < 2; i++) {
        gpio_set_intr_type(pins[i], GPIO_INTR_LOW_LEVEL);
        gpio_isr_handler_add(pins[i], btn_isr, (void *)(intptr_t)pins[i]);
        rearm(pins[i]);
    }
    esp_sleep_enable_gpio_wakeup();
}

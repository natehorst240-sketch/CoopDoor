#include "board.h"

#include "coop_config.h"

static void out_level(gpio_num_t pin, int level)
{
    /* Latch the level before enabling the output driver so there is no glitch. */
    gpio_set_level(pin, level);
    gpio_config_t c = {
        .pin_bit_mask = 1ULL << pin,
        .mode         = GPIO_MODE_OUTPUT,
        .pull_up_en   = GPIO_PULLUP_DISABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type    = GPIO_INTR_DISABLE,
    };
    gpio_config(&c);
    gpio_set_level(pin, level);
}

static void in_nopull(uint64_t mask)
{
    gpio_config_t c = {
        .pin_bit_mask = mask,
        .mode         = GPIO_MODE_INPUT,
        .pull_up_en   = GPIO_PULLUP_DISABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type    = GPIO_INTR_DISABLE,
    };
    gpio_config(&c);
}

void board_early_init(void)
{
    /* 1. Motor rail off (R2 already pulls this low; drive it explicitly). */
    out_level(PIN_MOTOR_PWR_EN, 0);
    /* 2. Both drivers disabled. */
    out_level(PIN_EN_L_N, 1);
    out_level(PIN_EN_R_N, 1);
    /* 3. STEP/DIR high-impedance while unpowered: STEP held HIGH by the module's
     *    2.2k pull-ups (no 1.5 mA waste). Never start I2C on GPIO12/22.
     *    DIAG and UART RX connect to unpowered driver circuitry: no internal pulls.
     *    GPIO25 (UART TX) is a strapping pin: configure UART only after boot. */
    in_nopull((1ULL << PIN_STEP_L) | (1ULL << PIN_STEP_R) | (1ULL << PIN_DIR) | (1ULL << PIN_DIAG_L) |
              (1ULL << PIN_DIAG_R) | (1ULL << PIN_UART_RX) | (1ULL << PIN_UART_TX) | (1ULL << PIN_HALL_R));
    /* 4. Manual button has an external pull-up and RC filter. */
    in_nopull(1ULL << PIN_MAN_SW);
    /* 5. Module BOOT button: input with pull-up (only read at runtime). */
    gpio_config_t b = {
        .pin_bit_mask = 1ULL << PIN_BOOT_BTN,
        .mode         = GPIO_MODE_INPUT,
        .pull_up_en   = GPIO_PULLUP_ENABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type    = GPIO_INTR_DISABLE,
    };
    gpio_config(&b);
    /* 6. User LED off (active low). */
    out_level(PIN_LED_N, 1);
    /* Hall input: pulls applied once config is loaded. */
    in_nopull(1ULL << PIN_HALL_L);
}

void board_config_hall(uint8_t pull)
{
    gpio_config_t c = {
        .pin_bit_mask = 1ULL << PIN_HALL_L,
        .mode         = GPIO_MODE_INPUT,
        .pull_up_en   = pull == HALL_PULL_UP ? GPIO_PULLUP_ENABLE : GPIO_PULLUP_DISABLE,
        .pull_down_en = pull == HALL_PULL_DOWN ? GPIO_PULLDOWN_ENABLE : GPIO_PULLDOWN_DISABLE,
        .intr_type    = GPIO_INTR_DISABLE,
    };
    gpio_config(&c);
}

void board_disable_sleep_select(void)
{
    static const gpio_num_t pins[] = {PIN_DIAG_L, PIN_DIAG_R, PIN_MOTOR_PWR_EN, PIN_EN_R_N, PIN_EN_L_N,
                                      PIN_LED_N,  PIN_BOOT_BTN, PIN_HALL_L, PIN_HALL_R, PIN_STEP_L,
                                      PIN_UART_RX, PIN_STEP_R, PIN_MAN_SW, PIN_DIR, PIN_UART_TX};
    for (size_t i = 0; i < sizeof(pins) / sizeof(pins[0]); i++) {
        gpio_sleep_sel_dis(pins[i]);
    }
}

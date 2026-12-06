idf_component_register(
    SRCS "app_main.c" "board.c" "motor_power.c" "tmc_uart.c" "stepgen.c" "power_mon.c"
         "config_store.c" "door_ctrl.c" "inputs.c" "zb_app.c" "console.c"
    INCLUDE_DIRS "."
    PRIV_REQUIRES coop_core esp_driver_gpio esp_driver_gptimer esp_driver_uart esp_adc esp_pm
                  esp_timer nvs_flash console esp_driver_usb_serial_jtag)
target_compile_options(${COMPONENT_LIB} PRIVATE -Wall -Wextra -Werror -Wno-unused-parameter)

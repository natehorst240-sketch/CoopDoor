#include "console.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "board.h"
#include "config_store.h"
#include "door_ctrl.h"
#include "esp_console.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "zb_app.h"

static coop_config_t s_work; /* staged configuration edited by `set` */

static void print_missing(uint32_t m)
{
    if (!m) {
        printf("commissioning: complete\n");
        return;
    }
    printf("commissioning: INCOMPLETE (motion restricted):%s%s%s%s%s%s\n",
           (m & CFG_MISSING_HALL_POLARITY) ? " hall_l_active_level" : "",
           (m & CFG_MISSING_DIRECTION) ? " dir_open_level" : "", (m & CFG_MISSING_SHAFT) ? " shaft_mode" : "",
           (m & CFG_MISSING_TRAVEL) ? " travel_steps_left/right" : "",
           (m & CFG_MISSING_RELEASE) ? " release_steps" : "", (m & CFG_MISSING_MOTION_VERIFY) ? " motion_verified" : "");
}

static int cmd_status(int argc, char **argv)
{
    door_snapshot_t s;
    door_ctrl_snapshot(&s);
    printf("door: %s  position: %s", door_state_name(s.state), s.pos_valid ? "estimated " : "UNKNOWN");
    if (s.pos_valid) printf("%ld steps (%u%% closed)", (long)s.pos_steps, s.lift_pct);
    printf("\nobstruction latched: %s  anti-crush input: %s  fault: %s\n", s.obstruction_latched ? "yes" : "no",
           s.hall_active ? "ACTIVE" : "inactive", door_fault_name(s.fault));
    printf("battery: %s", energy_state_name(s.batt_state));
    if (s.batt_valid) printf(" %lu mV (rest)", (unsigned long)s.batt_mv);
    printf("  light: ");
    if (s.light_valid) printf("%lu mV (relative, not lux)\n", (unsigned long)s.light_mv);
    else printf("n/a\n");
    print_missing(s.missing);
    return 0;
}

static int cmd_cfg(int argc, char **argv)
{
    const char *k;
    uint32_t    v;
    for (unsigned i = 0; coop_config_get(&s_work, i, &k, &v); i++) {
        printf("  %-24s %lu%s\n", k, (unsigned long)v, v == CFG_UNSET_U8 && strstr(k, "level") ? "  (unset)" : "");
    }
    const char *bad = coop_config_validate(&s_work);
    printf("validation: %s\n", bad ? bad : "ok");
    print_missing(coop_config_missing(&s_work));
    return 0;
}

static int cmd_set(int argc, char **argv)
{
    if (argc != 3) {
        printf("usage: set <key> <value>   (see `cfg`)\n");
        return 1;
    }
    coop_config_t tmp = s_work;
    if (!coop_config_set(&tmp, argv[1], argv[2])) {
        printf("unknown key or bad value\n");
        return 1;
    }
    const char *bad = coop_config_validate(&tmp);
    if (bad) {
        printf("rejected: %s out of range\n", bad);
        return 1;
    }
    s_work = tmp;
    door_ctrl_apply_config(&s_work);
    printf("applied (not saved; run `save` to persist)\n");
    return 0;
}

static int cmd_save(int argc, char **argv)
{
    esp_err_t err = config_store_save(&s_work);
    printf("save: %s\n", esp_err_to_name(err));
    return err == ESP_OK ? 0 : 1;
}

static int cmd_defaults(int argc, char **argv)
{
    coop_config_defaults(&s_work);
    door_ctrl_apply_config(&s_work);
    printf("defaults applied (not saved)\n");
    return 0;
}

static int cmd_hall(int argc, char **argv)
{
    int secs = argc > 1 ? atoi(argv[1]) : 10;
    if (secs < 1 || secs > 120) secs = 10;
    printf("raw levels every 200 ms for %d s: HALL_L (GPIO10, J5)  HALL_R (GPIO11, J6, unused)\n", secs);
    for (int i = 0; i < secs * 5; i++) {
        printf("  %d  %d\n", gpio_get_level(PIN_HALL_L), gpio_get_level(PIN_HALL_R));
        vTaskDelay(pdMS_TO_TICKS(200));
    }
    return 0;
}

static int cmd_drivers(int argc, char **argv)
{
    printf(door_ctrl_driver_check() ? "driver check queued (see log)\n" : "busy\n");
    return 0;
}

static int cmd_jog(int argc, char **argv)
{
    if (argc != 4) {
        printf("usage: jog <left|right|both> <0|1|open|close> <steps>\n");
        return 1;
    }
    jog_which_t w;
    if (!strcmp(argv[1], "left")) w = JOG_LEFT;
    else if (!strcmp(argv[1], "right")) w = JOG_RIGHT;
    else if (!strcmp(argv[1], "both")) w = JOG_BOTH;
    else return 1;
    uint8_t d;
    if (!strcmp(argv[2], "0")) d = 0;
    else if (!strcmp(argv[2], "1")) d = 1;
    else if (!strcmp(argv[2], "open")) d = JOG_DIR_OPEN;
    else if (!strcmp(argv[2], "close")) d = JOG_DIR_CLOSE;
    else return 1;
    uint32_t steps = (uint32_t)strtoul(argv[3], NULL, 10);
    printf(door_ctrl_jog(w, d, steps) ? "jog queued (see log)\n" : "busy\n");
    return 0;
}

static int post(door_event_type_t t)
{
    door_event_t ev = {.type = t, .source = SRC_CONSOLE};
    printf(door_ctrl_post(&ev) ? "queued\n" : "queue full\n");
    return 0;
}

static int cmd_open(int argc, char **argv) { return post(DEV_CMD_OPEN); }
static int cmd_close(int argc, char **argv) { return post(DEV_CMD_CLOSE); }
static int cmd_stop(int argc, char **argv) { return post(DEV_CMD_STOP); }
static int cmd_ack(int argc, char **argv) { return post(DEV_CMD_ACK); }

static int cmd_ref(int argc, char **argv)
{
    if (argc == 2 && !strcmp(argv[1], "closed")) return post(DEV_CMD_REF_CLOSED);
    if (argc == 2 && !strcmp(argv[1], "open")) return post(DEV_CMD_REF_OPEN);
    printf("usage: ref <closed|open>   (only after visually confirming the door position)\n");
    return 1;
}

static int cmd_zb_reset(int argc, char **argv)
{
    printf("leaving network and restarting\n");
    zb_app_factory_reset();
    return 0;
}

void console_start(void)
{
    door_ctrl_get_config(&s_work);

    esp_console_repl_t       *repl = NULL;
    esp_console_repl_config_t rc   = ESP_CONSOLE_REPL_CONFIG_DEFAULT();
    rc.prompt                      = "coop>";
    rc.max_cmdline_length          = 128;
    esp_console_dev_usb_serial_jtag_config_t hw = ESP_CONSOLE_DEV_USB_SERIAL_JTAG_CONFIG_DEFAULT();
    if (esp_console_new_repl_usb_serial_jtag(&hw, &rc, &repl) != ESP_OK) return;

    const esp_console_cmd_t cmds[] = {
        {.command = "status", .help = "door, battery, light and commissioning status", .func = cmd_status},
        {.command = "cfg", .help = "show staged configuration", .func = cmd_cfg},
        {.command = "set", .help = "set <key> <value>: stage and apply a config value", .func = cmd_set},
        {.command = "save", .help = "persist staged configuration to NVS", .func = cmd_save},
        {.command = "defaults", .help = "stage default configuration", .func = cmd_defaults},
        {.command = "hall", .help = "hall [seconds]: print raw Hall input levels", .func = cmd_hall},
        {.command = "drivers", .help = "power up, configure and verify both TMC2209, power down", .func = cmd_drivers},
        {.command = "jog", .help = "jog <left|right|both> <0|1|open|close> <steps>", .func = cmd_jog},
        {.command = "open", .help = "open door", .func = cmd_open},
        {.command = "close", .help = "close door", .func = cmd_close},
        {.command = "stop", .help = "stop door", .func = cmd_stop},
        {.command = "ack", .help = "acknowledge obstruction/fault", .func = cmd_ack},
        {.command = "ref", .help = "ref <closed|open>: set position reference", .func = cmd_ref},
        {.command = "zb_reset", .help = "leave Zigbee network (factory-reset network data)", .func = cmd_zb_reset},
    };
    for (size_t i = 0; i < sizeof(cmds) / sizeof(cmds[0]); i++) esp_console_cmd_register(&cmds[i]);
    esp_console_register_help_command();
    esp_console_start_repl(repl);
}

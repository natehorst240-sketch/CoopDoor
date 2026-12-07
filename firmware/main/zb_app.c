#include "zb_app.h"

#include <string.h>

#include "esp_check.h"
#include "esp_log.h"
#include "esp_zigbee.h"
#include "ezbee/platform/radio.h"
#include "ezbee/zha.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/timers.h"

static const char *TAG = "zb";

#define MANUFACTURER_NAME "\x0B" "CoopCarrier"
#define MODEL_IDENTIFIER  "\x0C" "CoopDoorRevD"
#define SW_BUILD_ID       "\x05" "0.1.0"

#define RETRY_MIN_MS 1000
#define RETRY_MAX_MS (5 * 60 * 1000)

#define NOTIFY_SNAPSHOT (1u << 0)
#define NOTIFY_POLL     (1u << 1)

static TaskHandle_t    s_reporter;
static TimerHandle_t   s_retry_timer;
static uint32_t        s_retry_ms = RETRY_MIN_MS;
static uint8_t         s_retry_mode;
static volatile bool   s_joined;
static volatile bool   s_stack_ready; /* esp_zigbee_init() done: lock exists */
static uint32_t        s_poll_ms_initial;
static volatile uint32_t s_poll_ms_pending;
static portMUX_TYPE    s_mux = portMUX_INITIALIZER_UNLOCKED;
static door_snapshot_t s_pending;
static door_snapshot_t s_last;
static bool            s_last_valid;

/* ------------------------------------------------------------ commissioning */

static void retry_timer_cb(TimerHandle_t t)
{
    if (esp_zigbee_lock_acquire(pdMS_TO_TICKS(1000))) {
        ezb_bdb_start_top_level_commissioning(s_retry_mode);
        esp_zigbee_lock_release();
    } else {
        xTimerStart(s_retry_timer, 0);
    }
}

/* Bounded exponential backoff: rejoin attempts never run continuously. */
static void schedule_retry(uint8_t mode)
{
    s_retry_mode = mode;
    xTimerChangePeriod(s_retry_timer, pdMS_TO_TICKS(s_retry_ms), 0);
    ESP_LOGW(TAG, "commissioning retry in %lu ms", (unsigned long)s_retry_ms);
    s_retry_ms = s_retry_ms * 2 > RETRY_MAX_MS ? RETRY_MAX_MS : s_retry_ms * 2;
}

static void request_full_report(void)
{
    s_last_valid = false;
    if (s_reporter) xTaskNotify(s_reporter, NOTIFY_SNAPSHOT, eSetBits);
}

static bool app_signal_handler(const ezb_app_signal_t *sig)
{
    ezb_app_signal_type_t type = ezb_app_signal_get_type(sig);
    switch (type) {
    case EZB_ZDO_SIGNAL_SKIP_STARTUP:
        ezb_bdb_start_top_level_commissioning(EZB_BDB_MODE_INITIALIZATION);
        break;
    case EZB_BDB_SIGNAL_DEVICE_FIRST_START:
    case EZB_BDB_SIGNAL_DEVICE_REBOOT: {
        ezb_bdb_comm_status_t st = *((ezb_bdb_comm_status_t *)ezb_app_signal_get_params(sig));
        if (st == EZB_BDB_STATUS_SUCCESS) {
            s_retry_ms = RETRY_MIN_MS;
            if (ezb_bdb_is_factory_new()) {
                ESP_LOGI(TAG, "factory new: start network steering (permit join on the coordinator)");
                ezb_bdb_start_top_level_commissioning(EZB_BDB_MODE_NETWORK_STEERING);
            } else {
                ESP_LOGI(TAG, "rejoined stored network");
                s_joined = true;
                request_full_report();
            }
        } else {
            schedule_retry(EZB_BDB_MODE_INITIALIZATION);
        }
    } break;
    case EZB_BDB_SIGNAL_STEERING: {
        ezb_bdb_comm_status_t st = *((ezb_bdb_comm_status_t *)ezb_app_signal_get_params(sig));
        if (st == EZB_BDB_STATUS_SUCCESS) {
            ESP_LOGI(TAG, "joined PAN 0x%04hx channel %d short 0x%04hx", ezb_nwk_get_panid(),
                     ezb_nwk_get_current_channel(), ezb_nwk_get_short_address());
            s_retry_ms = RETRY_MIN_MS;
            s_joined   = true;
            request_full_report();
        } else {
            schedule_retry(EZB_BDB_MODE_NETWORK_STEERING);
        }
    } break;
    case EZB_ZDO_SIGNAL_LEAVE:
        ESP_LOGW(TAG, "left network");
        s_joined = false;
        schedule_retry(EZB_BDB_MODE_NETWORK_STEERING);
        break;
    default:
        ESP_LOGD(TAG, "signal %s (0x%02x)", ezb_app_signal_to_string(type), type);
        break;
    }
    return true;
}

/* ----------------------------------------------------------- ZCL callbacks */

/* Runs in the Zigbee stack context: only enqueue and return. */
static void post_cmd(door_event_type_t type, uint8_t pct, ezb_zcl_status_t *result)
{
    door_event_t ev = {.type = type, .source = SRC_ZIGBEE, .lift_pct = pct};
    *result         = door_ctrl_post(&ev) ? EZB_ZCL_STATUS_SUCCESS : EZB_ZCL_STATUS_FAIL;
}

static void zcl_action_handler(ezb_zcl_core_action_callback_id_t id, void *message)
{
    switch (id) {
    case EZB_ZCL_CORE_WINDOW_COVERING_MOVEMENT_CB_ID: {
        ezb_zcl_window_covering_movement_message_t *m = message;
        uint8_t cmd = m->in.header ? m->in.header->cmd_id : 0xFF;
        switch (cmd) {
        case EZB_ZCL_CMD_WINDOW_COVERING_UP_OPEN_ID: post_cmd(DEV_CMD_OPEN, 0, &m->out.result); break;
        case EZB_ZCL_CMD_WINDOW_COVERING_DOWN_CLOSE_ID: post_cmd(DEV_CMD_CLOSE, 0, &m->out.result); break;
        case EZB_ZCL_CMD_WINDOW_COVERING_STOP_ID: post_cmd(DEV_CMD_STOP, 0, &m->out.result); break;
        case EZB_ZCL_CMD_WINDOW_COVERING_GO_TO_LIFT_PERCENTAGE_ID:
            if (m->in.payload.lift_percentage > 100) {
                m->out.result = EZB_ZCL_STATUS_INVALID_VALUE;
            } else {
                post_cmd(DEV_CMD_GOTO, m->in.payload.lift_percentage, &m->out.result);
            }
            break;
        default: m->out.result = EZB_ZCL_STATUS_UNSUP_CMD; break;
        }
        ESP_LOGI(TAG, "window covering cmd 0x%02x -> status 0x%02x", cmd, m->out.result);
    } break;
    case EZB_ZCL_CORE_SET_ATTR_VALUE_CB_ID: {
        ezb_zcl_set_attr_value_message_t *m = message;
        if (m->info.cluster_id == EZB_ZCL_CLUSTER_ID_MULTISTATE_VALUE &&
            m->in.attribute.id == EZB_ZCL_ATTR_MULTISTATE_VALUE_PRESENT_VALUE_ID && m->in.attribute.data.value) {
            uint16_t v = *(uint16_t *)m->in.attribute.data.value;
            switch (v) {
            case ZB_SERVICE_ACK: post_cmd(DEV_CMD_ACK, 0, &m->out.result); break;
            case ZB_SERVICE_REF_CLOSED: post_cmd(DEV_CMD_REF_CLOSED, 0, &m->out.result); break;
            case ZB_SERVICE_REF_OPEN: post_cmd(DEV_CMD_REF_OPEN, 0, &m->out.result); break;
            case ZB_SERVICE_IDLE: m->out.result = EZB_ZCL_STATUS_SUCCESS; break;
            default: m->out.result = EZB_ZCL_STATUS_INVALID_VALUE; break;
            }
            ESP_LOGI(TAG, "service command %u -> 0x%02x", v, m->out.result);
        } else if (m->info.cluster_id == EZB_ZCL_CLUSTER_ID_MULTISTATE_OUTPUT) {
            m->out.result = EZB_ZCL_STATUS_READ_ONLY; /* fault code is device-owned */
        }
    } break;
    default:
        ESP_LOGD(TAG, "ZCL action 0x%04lx", (unsigned long)id);
        break;
    }
}

/* ------------------------------------------------------------ data model */

static esp_err_t create_device(void)
{
    ezb_zha_window_covering_config_t wc = EZB_ZHA_WINDOW_COVERING_CONFIG();
    wc.basic_cfg.power_source = EZB_ZCL_BASIC_POWER_SOURCE_BATTERY;
    wc.window_covering_cfg.window_covering_type = EZB_ZCL_WINDOW_COVERING_WINDOW_COVERING_TYPE_DRAPERY;

    ezb_af_device_desc_t dev = ezb_af_create_device_desc();
    ezb_af_ep_desc_t     ep  = ezb_zha_create_window_covering(COOP_ZB_ENDPOINT, &wc);

    ezb_zcl_cluster_desc_t basic = ezb_af_endpoint_get_cluster_desc(ep, EZB_ZCL_CLUSTER_ID_BASIC, EZB_ZCL_CLUSTER_SERVER);
    ezb_zcl_basic_cluster_desc_add_attr(basic, EZB_ZCL_ATTR_BASIC_MANUFACTURER_NAME_ID, MANUFACTURER_NAME);
    ezb_zcl_basic_cluster_desc_add_attr(basic, EZB_ZCL_ATTR_BASIC_MODEL_IDENTIFIER_ID, MODEL_IDENTIFIER);
    ezb_zcl_basic_cluster_desc_add_attr(basic, EZB_ZCL_ATTR_BASIC_SW_BUILD_ID_ID, SW_BUILD_ID);

    ezb_zcl_cluster_desc_t wcd = ezb_af_endpoint_get_cluster_desc(ep, EZB_ZCL_CLUSTER_ID_WINDOW_COVERING,
                                                                  EZB_ZCL_CLUSTER_SERVER);
    uint8_t pct = 0;
    ezb_zcl_window_covering_cluster_desc_add_attr(wcd, EZB_ZCL_ATTR_WINDOW_COVERING_CURRENT_POSITION_LIFT_PERCENTAGE_ID,
                                                  &pct);

    ezb_zcl_cluster_desc_t pwr = ezb_zcl_power_config_create_cluster_desc(NULL, EZB_ZCL_CLUSTER_SERVER);
    uint8_t zero = 0;
    ezb_zcl_power_config_cluster_desc_add_attr(pwr, EZB_ZCL_ATTR_POWER_CONFIG_BATTERY_VOLTAGE_ID, &zero);
    ezb_zcl_power_config_cluster_desc_add_attr(pwr, EZB_ZCL_ATTR_POWER_CONFIG_BATTERY_PERCENTAGE_REMAINING_ID, &zero);
    ESP_RETURN_ON_ERROR(esp_zigbee_err_to_esp(ezb_af_endpoint_add_cluster_desc(ep, pwr)), TAG, "power cfg");

    ezb_zcl_multistate_input_cluster_server_config_t msi = {.number_of_states = 8, .present_value = 1};
    ESP_RETURN_ON_ERROR(esp_zigbee_err_to_esp(ezb_af_endpoint_add_cluster_desc(
                            ep, ezb_zcl_multistate_input_create_cluster_desc(&msi, EZB_ZCL_CLUSTER_SERVER))),
                        TAG, "msi");
    ezb_zcl_binary_input_cluster_server_config_t bi = {0};
    ESP_RETURN_ON_ERROR(esp_zigbee_err_to_esp(ezb_af_endpoint_add_cluster_desc(
                            ep, ezb_zcl_binary_input_create_cluster_desc(&bi, EZB_ZCL_CLUSTER_SERVER))),
                        TAG, "bi");
    ezb_zcl_analog_input_cluster_server_config_t ai = {0};
    ESP_RETURN_ON_ERROR(esp_zigbee_err_to_esp(ezb_af_endpoint_add_cluster_desc(
                            ep, ezb_zcl_analog_input_create_cluster_desc(&ai, EZB_ZCL_CLUSTER_SERVER))),
                        TAG, "ai");
    ezb_zcl_multistate_output_cluster_server_config_t mso = {.number_of_states = 7, .present_value = 1};
    ESP_RETURN_ON_ERROR(esp_zigbee_err_to_esp(ezb_af_endpoint_add_cluster_desc(
                            ep, ezb_zcl_multistate_output_create_cluster_desc(&mso, EZB_ZCL_CLUSTER_SERVER))),
                        TAG, "mso");
    ezb_zcl_multistate_value_cluster_server_config_t msv = {.number_of_states = 4, .present_value = 1};
    ESP_RETURN_ON_ERROR(esp_zigbee_err_to_esp(ezb_af_endpoint_add_cluster_desc(
                            ep, ezb_zcl_multistate_value_create_cluster_desc(&msv, EZB_ZCL_CLUSTER_SERVER))),
                        TAG, "msv");

    ESP_RETURN_ON_ERROR(esp_zigbee_err_to_esp(ezb_af_device_add_endpoint_desc(dev, ep)), TAG, "ep");
    ESP_RETURN_ON_ERROR(esp_zigbee_err_to_esp(ezb_af_device_desc_register(dev)), TAG, "register");
    ezb_zcl_core_action_handler_register(zcl_action_handler);
    return ESP_OK;
}

/* ------------------------------------------------------------- reporting */

static void set_and_report(uint16_t cluster, uint16_t attr, void *value)
{
    ezb_zcl_set_attr_value(COOP_ZB_ENDPOINT, cluster, EZB_ZCL_CLUSTER_SERVER, attr, EZB_ZCL_STD_MANUF_CODE, value,
                           false);
    if (!s_joined) return;
    /* Unsolicited report straight to the coordinator (short address 0x0000);
     * does not depend on binding or reporting configuration. */
    ezb_zcl_report_attr_cmd_t r = {
        .cmd_ctrl =
            {
                .dst_addr     = {.addr_mode = EZB_ADDR_MODE_SHORT, .u.short_addr = 0x0000},
                .dst_ep       = 1,
                .src_ep       = COOP_ZB_ENDPOINT,
                .cluster_id   = cluster,
                .fc.direction = EZB_ZCL_CMD_DIRECTION_TO_CLI,
            },
        .payload = {.attr_id = attr},
    };
    ezb_err_t err = ezb_zcl_report_attr_cmd_req(&r);
    if (err != EZB_ERR_NONE) ESP_LOGW(TAG, "report 0x%04x/0x%04x failed 0x%04x", cluster, attr, err);
}

static void apply_snapshot(const door_snapshot_t *s, bool full)
{
    const door_snapshot_t *p = &s_last;
    if (full || p->state != s->state) {
        uint16_t v = (uint16_t)s->state + 1;
        set_and_report(EZB_ZCL_CLUSTER_ID_MULTISTATE_INPUT, EZB_ZCL_ATTR_MULTISTATE_INPUT_PRESENT_VALUE_ID, &v);
    }
    if ((full || p->lift_pct != s->lift_pct) && s->lift_pct <= 100) {
        /* Unknown position is not reported as a percentage; state carries "unknown". */
        uint8_t v = s->lift_pct;
        set_and_report(EZB_ZCL_CLUSTER_ID_WINDOW_COVERING,
                       EZB_ZCL_ATTR_WINDOW_COVERING_CURRENT_POSITION_LIFT_PERCENTAGE_ID, &v);
    }
    if (full || p->obstruction_latched != s->obstruction_latched) {
        bool v = s->obstruction_latched;
        set_and_report(EZB_ZCL_CLUSTER_ID_BINARY_INPUT, EZB_ZCL_ATTR_BINARY_INPUT_PRESENT_VALUE_ID, &v);
    }
    if (full || p->fault != s->fault) {
        uint16_t v = (uint16_t)s->fault + 1;
        set_and_report(EZB_ZCL_CLUSTER_ID_MULTISTATE_OUTPUT, EZB_ZCL_ATTR_MULTISTATE_OUTPUT_PRESENT_VALUE_ID, &v);
    }
    if ((full || s->telemetry_due) && s->batt_valid) {
        uint8_t v100 = (uint8_t)((s->batt_mv + 50) / 100);
        set_and_report(EZB_ZCL_CLUSTER_ID_POWER_CONFIG, EZB_ZCL_ATTR_POWER_CONFIG_BATTERY_VOLTAGE_ID, &v100);
        uint8_t half_pct = (uint8_t)(energy_percent_estimate(s->batt_mv) * 2);
        set_and_report(EZB_ZCL_CLUSTER_ID_POWER_CONFIG, EZB_ZCL_ATTR_POWER_CONFIG_BATTERY_PERCENTAGE_REMAINING_ID,
                       &half_pct);
    }
    if ((full || s->telemetry_due) && s->light_valid) {
        float v = (float)s->light_mv;
        set_and_report(EZB_ZCL_CLUSTER_ID_ANALOG_INPUT, EZB_ZCL_ATTR_ANALOG_INPUT_PRESENT_VALUE_ID, &v);
    }
}

static void reporter_task(void *arg)
{
    for (;;) {
        uint32_t bits = 0;
        xTaskNotifyWait(0, UINT32_MAX, &bits, portMAX_DELAY);
        while (!s_stack_ready) vTaskDelay(pdMS_TO_TICKS(100));
        if (!esp_zigbee_lock_acquire(portMAX_DELAY)) continue;
        if (bits & NOTIFY_POLL) {
            ezb_nwk_set_keepalive_interval(s_poll_ms_pending);
        }
        if (bits & NOTIFY_SNAPSHOT) {
            door_snapshot_t s;
            portENTER_CRITICAL(&s_mux);
            s = s_pending;
            portEXIT_CRITICAL(&s_mux);
            apply_snapshot(&s, !s_last_valid);
            if (s_joined) {
                s_last       = s;
                s_last_valid = true;
            }
        }
        esp_zigbee_lock_release();
    }
}

void zb_app_publish(const door_snapshot_t *snap)
{
    portENTER_CRITICAL(&s_mux);
    s_pending = *snap;
    portEXIT_CRITICAL(&s_mux);
    if (s_reporter) xTaskNotify(s_reporter, NOTIFY_SNAPSHOT, eSetBits);
}

void zb_app_set_poll_interval(uint32_t ms)
{
    s_poll_ms_pending = ms;
    if (s_reporter) xTaskNotify(s_reporter, NOTIFY_POLL, eSetBits);
}

void zb_app_factory_reset(void)
{
    while (!s_stack_ready) vTaskDelay(pdMS_TO_TICKS(100));
    esp_zigbee_lock_acquire(portMAX_DELAY);
    esp_zigbee_factory_reset();
}

/* ------------------------------------------------------------------ main */

static void zigbee_task(void *arg)
{
    esp_zigbee_config_t cfg = {
        .device_config =
            {
                .device_type         = EZB_NWK_DEVICE_TYPE_END_DEVICE,
                .install_code_policy = false,
                .zed_config =
                    {
                        /* Parent ages us out after this long without keepalive. */
                        .ed_timeout = EZB_NWK_ED_TIMEOUT_64MIN,
                        /* In SDK 2.x this is the SED keepalive/data-poll interval
                         * (the 1.x long-poll setter maps to it): it bounds how long
                         * a buffered command waits at the parent. */
                        .keep_alive = s_poll_ms_initial,
                    },
            },
        .platform_config =
            {
                .storage_partition_name = "nvs",
                .radio_config           = {.radio_mode = ESP_ZIGBEE_RADIO_MODE_NATIVE},
            },
    };
    ESP_ERROR_CHECK(esp_zigbee_init(&cfg));
    s_stack_ready = true;
    ezb_aps_secur_enable_distributed_security(false);
    ESP_ERROR_CHECK(esp_zigbee_err_to_esp(ezb_bdb_set_primary_channel_set(EZB_RADIO_2P4GHZ_ALL_CHANNEL_MASK)));
    ESP_ERROR_CHECK(esp_zigbee_err_to_esp(ezb_app_signal_add_handler(app_signal_handler)));
    ezb_nwk_set_rx_on_when_idle(false); /* sleepy end device */
    ESP_ERROR_CHECK(create_device());
    ESP_ERROR_CHECK(esp_zigbee_start(false));
    esp_zigbee_launch_mainloop();
    esp_zigbee_deinit();
    vTaskDelete(NULL);
}

void zb_app_start(uint32_t poll_ms)
{
    s_poll_ms_initial = poll_ms;
    s_poll_ms_pending = poll_ms;
    s_retry_timer     = xTimerCreate("zb_retry", pdMS_TO_TICKS(RETRY_MIN_MS), pdFALSE, NULL, retry_timer_cb);
    xTaskCreate(reporter_task, "zb_report", 3072, NULL, 4, &s_reporter);
    xTaskCreate(zigbee_task, "zigbee", 6144, NULL, 5, NULL);
}

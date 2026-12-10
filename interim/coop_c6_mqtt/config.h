// Settings for the interim XIAO ESP32-C6 door button.
// The press timings, pin, wake interval and quiet windows below are
// PLACEHOLDERS: copy the values from your working Arduino IoT config.h.
#pragma once
#include <stdint.h>

#define DEBUG_SERIAL 0

// ---- door button (PC817 optocoupler across the panel's OK button) ----
#define PIN_OK_BUTTON   D0      // placeholder: use your current pin
// The panel needs a tap to wake, then OK held 4 s to run the door.
#define WAKE_TAP_MS     200     // wake tap (placeholder length: copy yours; must stay > 0)
#define WAKE_GAP_MS     800     // pause between tap and hold (placeholder: copy yours)
#define OK_HOLD_MS      4000    // hold that commands open/close

// ---- sleep / clock ----
#define WAKE_INTERVAL_S     120     // placeholder: how often it checks for a command
#define CONNECT_TIMEOUT_MS  15000
#define NTP_TIMEOUT_MS      5000
#define TZ_INFO "MST7MDT,M3.2.0,M11.1.0"   // America/Denver
// Inside a quiet window, still wake every QUIET_CHECK_S for a quick check
// (connect, pick up a waiting command and run it, report battery; no clock
// sync, short listen). So an unplanned Open/Close runs within ~10 min instead
// of waiting for the window to end. 0 = sleep straight through the window.
#define QUIET_CHECK_S   600
#define QUICK_LISTEN_MS 1000    // a waiting command arrives right after connecting
// Only used when QUIET_CHECK_S is 0: drop a command that waited out a whole window.
#define DROP_PRESS_AFTER_QUIET 1

struct QuietWindow { uint8_t startHour, endHour; };   // local hours, start < end
static const QuietWindow QUIET_WINDOWS[] = {
  {0, 5},                                              // placeholder
};

// ---- MQTT (the Mosquitto broker on the home server) ----
#define MQTT_HOST       "192.168.68.61"
#define MQTT_PORT       1883
#define MQTT_CLIENT_ID  "coop-c6"          // fixed: the broker keeps commands for this id while it sleeps
#define DEVICE_TOPIC    "zigbee2mqtt/coop_door"   // what the dashboard reads; commands arrive on DEVICE_TOPIC "/set"
#define MQTT_LISTEN_MS  2500               // how long to wait for queued commands after connecting

// ---- battery (optional) ----
// The XIAO ESP32-C6 has no built-in battery sense. Battery on the BAT+/BAT- pads:
// BAT+ -> R -> pin -> R -> GND (Seeed's guide: R = 200 kOhm, ~10 uA always drawn;
// 1 MOhm + 100 nF pin-to-GND draws ~2 uA). Seeed uses A0 (= D0); use A1/A2 if
// D0 drives the OK button.
// -1 = not wired: no battery reading is published.
#define BATT_PIN        -1
#define BATT_DIV_RATIO  2.0f    // (R_top + R_bottom) / R_bottom, e.g. 2.0 for two equal resistors
#define BATT_EMPTY_MV   3300    // 0 %   (1-cell lithium-ion; change for other batteries)
#define BATT_FULL_MV    4150    // 100 %

// ---- USB / solar input (optional) ----
// 5V pin -> R -> pin -> R -> GND (same divider). The 5V pin only has voltage when
// USB (the solar charger) is supplying power, so this shows "power in" / "NO POWER".
// -1 = not wired.
#define USB_PIN         -1
#define USB_DIV_RATIO   2.0f

// ---- stay connected (experimental) ----
// 1 = stay on Wi-Fi all the time: commands run within seconds, the dashboard's
// STATUS really means online, and Wi-Fi uploads work without Update mode.
// Costs more power than the deep-sleep cycle; the battery guard below drops back
// to the deep-sleep cycle (quiet windows and all) when the battery runs low and
// returns once solar has charged it. Needs BATT_PIN wired for the guard to work.
// 0 = the deep-sleep wake cycle only.
#define STAY_CONNECTED   0       // turn on only once the battery reading matches a multimeter
#define STAY_LOW_MV      3650    // below this: back to the deep-sleep cycle
#define STAY_RESUME_MV   3900    // stay connected again once charged to this
#define STATUS_EVERY_S   300     // battery report interval while connected
#define MQTT_LOST_S      300     // broker/Wi-Fi unreachable this long: sleep a cycle and retry

// ---- Wi-Fi firmware update ("Update mode" button on the dashboard) ----
// The board stays awake this long, listening for an upload from the Arduino IDE
// (network port OTA_HOSTNAME; password SECRET_OTA_PASS in arduino_secrets.h).
#define OTA_WINDOW_S    600
#define OTA_HOSTNAME    "coop-door"

// Settings for the interim XIAO ESP32-C6 door button.
// The press timings, pin, wake interval and quiet windows below are
// PLACEHOLDERS: copy the values from your working Arduino IoT config.h.
#pragma once
#include <stdint.h>

#define DEBUG_SERIAL 0

// ---- door button (PC817 optocoupler across the panel's OK button) ----
#define PIN_OK_BUTTON   D0      // placeholder: use your current pin
#define WAKE_TAP_MS     200     // placeholder: 0 = no wake tap
#define WAKE_GAP_MS     800     // placeholder
#define OK_HOLD_MS      1500    // placeholder

// ---- sleep / clock ----
#define WAKE_INTERVAL_S     120     // placeholder: how often it checks for a command
#define CONNECT_TIMEOUT_MS  15000
#define NTP_TIMEOUT_MS      5000
#define TZ_INFO "MST7MDT,M3.2.0,M11.1.0"   // America/Denver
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
// Wire the battery to an ADC pin through a resistor divider, then set the pin.
// -1 = not wired: no battery reading is published.
#define BATT_PIN        -1
#define BATT_DIV_RATIO  2.0f    // (R_top + R_bottom) / R_bottom, e.g. 2.0 for two equal resistors
#define BATT_EMPTY_MV   3300    // 0 %   (1-cell lithium-ion; change for other batteries)
#define BATT_FULL_MV    4150    // 100 %

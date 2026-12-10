/*
  Interim coop door button: XIAO ESP32-C6 on Wi-Fi + MQTT (home server)
  ---------------------------------------------------------------------
  Same wake / quiet-window / press behaviour as the Arduino IoT Cloud
  version, but commands come from the coop dashboard through the Mosquitto
  broker on the home server instead of from Arduino Cloud.

  Each wake cycle:
    1. Inside a quiet window (config.h)? Either sleep until it ends, or
       (QUIET_CHECK_S > 0) do a quick check-only wake every QUIET_CHECK_S.
    2. Read the battery (before Wi-Fi, so radio current doesn't sag it).
    3. Connect to Wi-Fi and the broker with a fixed client id and a
       persistent session: the broker has kept any dashboard commands sent
       while we slept (QoS 1) and delivers them now.
    4. OPEN or CLOSE -> press the panel's OK button (wake tap + hold), once,
       for the newest command. The panel has one OK button, so this only
       makes sense if OK toggles the door. STOP is ignored: by the time we
       wake, the door has finished moving.
    5. Publish status (retained) to the topic the dashboard reads.
    6. Re-sync the clock over NTP, then deep-sleep.

  STAY_CONNECTED (config.h): instead of deep-sleeping between wakes, stay on
  Wi-Fi with the radio in power-save mode, so commands run within seconds
  and Wi-Fi uploads work any time. If the battery drops below STAY_LOW_MV the
  board falls back to the wake cycle above until solar brings it back to
  STAY_RESUME_MV. The status message says which mode it is in ("power_mode").

  The dashboard reads zigbee2mqtt/coop_door and publishes commands to
  zigbee2mqtt/coop_door/set. Zigbee2MQTT is not running yet, so nothing else
  uses these topics. When the real board arrives, retire this one.

  Libraries: PubSubClient (Nick O'Leary). Board: XIAO_ESP32C6 (esp32 core 3.x).
*/

#include <WiFi.h>
#include <PubSubClient.h>
#include <ArduinoOTA.h>
#include <esp_sleep.h>
#include <esp_pm.h>
#include <esp_wifi.h>
#include <esp_sntp.h>
#include <time.h>
#include "config.h"
#include "arduino_secrets.h"

// Defaults, so a config.h from before these settings existed still builds.
#ifndef STAY_CONNECTED
  #define STAY_CONNECTED 0   // off unless config.h turns it on
#endif
#ifndef STAY_LOW_MV
  #define STAY_LOW_MV 3650
#endif
#ifndef STAY_RESUME_MV
  #define STAY_RESUME_MV 3900
#endif
#ifndef STATUS_EVERY_S
  #define STATUS_EVERY_S 300
#endif
#ifndef MQTT_LOST_S
  #define MQTT_LOST_S 300
#endif

#if DEBUG_SERIAL
  #define LOG_BEGIN() Serial.begin(115200)
  #define LOGF(...)   Serial.printf(__VA_ARGS__)
  #define LOG_FLUSH() Serial.flush()
#else
  #define LOG_BEGIN()
  #define LOGF(...)
  #define LOG_FLUSH()
#endif

// ---- survives deep sleep ----
RTC_DATA_ATTR bool     sleptThroughQuiet = false;
RTC_DATA_ATTR char     lastAction[48]    = "none yet";
// Explicit acknowledgement for the dashboard's "waiting / done / failed" display.
RTC_DATA_ATTR char     ackCmd[8]         = "";   // open / close / stop
RTC_DATA_ATTR char     ackResult[8]      = "";   // done / dropped / ignored
RTC_DATA_ATTR time_t   ackAt             = 0;    // 0 if the clock was not set
RTC_DATA_ATTR uint32_t refMv             = 0;   // battery reading at the start of the trend window
RTC_DATA_ATTR time_t   refTime           = 0;
RTC_DATA_ATTR int32_t  trendMvPerH       = 0;
RTC_DATA_ATTR bool     trendValid        = false;
RTC_DATA_ATTR bool     batteryLow        = false;  // stay-connected mode paused until solar recharges
const char *powerMode = "sleep cycle";              // reported as power_mode
const char *wifiPhy = nullptr;                      // Wi-Fi mode the router accepted, reported as wifi_phy
esp_pm_lock_handle_t noLightSleep = nullptr;        // held while pressing OK (only with auto light sleep)

WiFiClient   net;
PubSubClient mqtt(net);

enum Cmd : uint8_t { CMD_NONE, CMD_OPEN, CMD_CLOSE, CMD_STOP };
volatile Cmd newestCmd = CMD_NONE;
// A command that arrives after this wake's decision (during the press, the
// status publish or the clock sync) has already been taken from the broker,
// so keep it here and run it on the next wake.
RTC_DATA_ATTR Cmd carriedCmd = CMD_NONE;
// "Update mode" from the dashboard: stay awake OTA_WINDOW_S for a Wi-Fi upload.
volatile bool otaRequested = false;
RTC_DATA_ATTR bool carriedOta = false;

// ---------- clock / quiet windows ----------

bool clockValid() { return time(nullptr) > 1700000000; }

int32_t secondsIntoDay() {
  time_t now = time(nullptr);
  struct tm t;
  localtime_r(&now, &t);
  return t.tm_hour * 3600 + t.tm_min * 60 + t.tm_sec;
}

uint32_t quietSecondsLeft() {
  int32_t s = secondsIntoDay();
  for (const QuietWindow &w : QUIET_WINDOWS) {
    int32_t start = w.startHour * 3600, end = w.endHour * 3600;
    if (s >= start && s < end) return end - s;
  }
  return 0;
}

uint32_t secondsToNextQuiet() {
  int32_t s = secondsIntoDay();
  uint32_t best = 86400;
  for (const QuietWindow &w : QUIET_WINDOWS) {
    uint32_t d = (w.startHour * 3600 - s + 86400) % 86400;
    if (d > 0 && d < best) best = d;
  }
  return best;
}

void syncClock() {
  configTzTime(TZ_INFO, "pool.ntp.org", "time.nist.gov");
  unsigned long t0 = millis();
  while (millis() - t0 < NTP_TIMEOUT_MS) {
    if (sntp_get_sync_status() == SNTP_SYNC_STATUS_COMPLETED) break;
    mqtt.loop();
    delay(50);
  }
}

// ---------- sleep ----------

void sleepFor(uint32_t seconds, bool quiet) {
  digitalWrite(PIN_OK_BUTTON, LOW);
  sleptThroughQuiet = quiet;
  carriedCmd = newestCmd;                    // received but not acted on yet
  carriedOta = otaRequested;
  if (mqtt.connected()) mqtt.disconnect();   // clean disconnect: no "offline" will message
  WiFi.disconnect(true);
  LOGF("Sleeping %lu s%s\n", (unsigned long)seconds, quiet ? " (quiet window)" : "");
  LOG_FLUSH();
  esp_sleep_enable_timer_wakeup((uint64_t)seconds * 1000000ULL);
  esp_deep_sleep_start();
}

void goToSleep() {
  if (!clockValid()) sleepFor(WAKE_INTERVAL_S, false);
  uint32_t left = quietSecondsLeft();
  if (left) {
    if (QUIET_CHECK_S > 0 && QUIET_CHECK_S < left + 30) sleepFor(QUIET_CHECK_S, true);
    sleepFor(left + 30, true);
  }
  uint32_t next = secondsToNextQuiet();
  if (next < WAKE_INTERVAL_S) sleepFor(next + 5, false);
  sleepFor(WAKE_INTERVAL_S, false);
}

// ---------- battery ----------

// Returns millivolts at the battery, or 0 if no battery pin is configured.
uint32_t readBatteryMv() {
#if BATT_PIN >= 0
  uint32_t sum = 0;
  for (int i = 0; i < 16; i++) sum += analogReadMilliVolts(BATT_PIN);
  return (uint32_t)((sum / 16) * BATT_DIV_RATIO);
#else
  return 0;
#endif
}

uint32_t readUsbMv() {
#if USB_PIN >= 0
  uint32_t sum = 0;
  for (int i = 0; i < 16; i++) sum += analogReadMilliVolts(USB_PIN);
  return (uint32_t)((sum / 16) * USB_DIV_RATIO);
#else
  return 0;
#endif
}

int batteryPercent(uint32_t mv) {
  if (mv <= BATT_EMPTY_MV) return 0;
  if (mv >= BATT_FULL_MV) return 100;
  return (int)((mv - BATT_EMPTY_MV) * 100 / (BATT_FULL_MV - BATT_EMPTY_MV));
}

// Voltage change over roughly the last hour: rising = charging.
void updateTrend(uint32_t mv) {
  if (!mv || !clockValid()) return;
  time_t now = time(nullptr);
  if (refTime == 0 || now < refTime) { refMv = mv; refTime = now; return; }
  if (now - refTime >= 3600) {
    trendMvPerH = (int32_t)(((int64_t)mv - (int64_t)refMv) * 3600 / (now - refTime));
    trendValid  = true;
    refMv = mv;
    refTime = now;
  }
}

// ---------- MQTT ----------

void onMessage(char *topic, byte *payload, unsigned int len) {
  char buf[96];
  unsigned int n = len < sizeof(buf) - 1 ? len : sizeof(buf) - 1;
  memcpy(buf, payload, n);
  buf[n] = 0;
  LOGF("cmd %s: %s\n", topic, buf);
  // The dashboard sends {"state":"OPEN"} / "CLOSE" / "STOP"; the newest one wins.
  if (strstr(buf, "\"OPEN\""))       newestCmd = CMD_OPEN;
  else if (strstr(buf, "\"CLOSE\"")) newestCmd = CMD_CLOSE;
  else if (strstr(buf, "\"STOP\""))  newestCmd = CMD_STOP;
  // {"maintenance":"ota"}: open a Wi-Fi update window (see otaWindow()).
  if (strstr(buf, "\"ota\"")) otaRequested = true;
}

bool connectMqtt();

bool connectAll() {
  WiFi.mode(WIFI_STA);
  WiFi.begin(SECRET_SSID, SECRET_OPTIONAL_PASS);
  unsigned long t0 = millis();
  while (WiFi.status() != WL_CONNECTED) {
    if (millis() - t0 > CONNECT_TIMEOUT_MS) return false;
    delay(50);
  }
  wifi_phy_mode_t phy;                         // which Wi-Fi generation we got (11ax = Wi-Fi 6, needed for TWT)
  if (esp_wifi_sta_get_negotiated_phymode(&phy) == ESP_OK) {
    switch (phy) {
      case WIFI_PHY_MODE_HE20: wifiPhy = "Wi-Fi 6 (802.11ax)"; break;
      case WIFI_PHY_MODE_HT20:
      case WIFI_PHY_MODE_HT40: wifiPhy = "Wi-Fi 4 (802.11n)"; break;
      case WIFI_PHY_MODE_11G:  wifiPhy = "802.11g"; break;
      case WIFI_PHY_MODE_11B:  wifiPhy = "802.11b"; break;
      default:                 wifiPhy = "other"; break;
    }
  }
  return connectMqtt();
}

bool connectMqtt() {
  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setCallback(onMessage);
  mqtt.setBufferSize(512);                     // default 256 B is too small for the status message
  // cleanSession = false: the broker queues QoS 1 commands for this client id while we sleep.
  // The will marks us offline only if the connection drops while awake.
  if (!mqtt.connect(MQTT_CLIENT_ID, nullptr, nullptr, DEVICE_TOPIC "/availability", 1, true,
                    "{\"state\":\"offline\"}", false)) {
    LOGF("MQTT connect failed, state %d\n", mqtt.state());
    return false;
  }
  mqtt.subscribe(DEVICE_TOPIC "/set", 1);
  mqtt.publish(DEVICE_TOPIC "/availability", "{\"state\":\"online\"}", true);
  return true;
}

void listen(unsigned long ms) {
  unsigned long t0 = millis();
  while (millis() - t0 < ms) {
    mqtt.loop();
    delay(10);
  }
}

void publishStatus(uint32_t mv, uint32_t usbMv) {
  char msg[400];
  int n = snprintf(msg, sizeof(msg), "{\"door_state\":\"%s\"", lastAction);
  if (ackCmd[0]) {
    n += snprintf(msg + n, sizeof(msg) - n, ",\"ack\":\"%s\",\"ack_result\":\"%s\",\"ack_at\":%lld",
                  ackCmd, ackResult, (long long)ackAt);
  }
  if (mv) {
    n += snprintf(msg + n, sizeof(msg) - n, ",\"voltage\":%lu,\"battery\":%d",
                  (unsigned long)mv, batteryPercent(mv));
    if (trendValid) n += snprintf(msg + n, sizeof(msg) - n, ",\"battery_trend_mv_h\":%ld", (long)trendMvPerH);
  }
#if USB_PIN >= 0
  n += snprintf(msg + n, sizeof(msg) - n, ",\"usb_in_mv\":%lu", (unsigned long)usbMv);
#endif
  n += snprintf(msg + n, sizeof(msg) - n, ",\"power_mode\":\"%s\"", powerMode);
  if (wifiPhy) n += snprintf(msg + n, sizeof(msg) - n, ",\"wifi_phy\":\"%s\"", wifiPhy);
  snprintf(msg + n, sizeof(msg) - n, "}");
  mqtt.publish(DEVICE_TOPIC, msg, true);       // retained: the dashboard sees it after a restart too
  listen(200);
}

// ---------- button ----------

void pressOk() {
  if (noLightSleep) esp_pm_lock_acquire(noLightSleep);   // keep the output steady for the whole press
  if (WAKE_TAP_MS > 0) {
    digitalWrite(PIN_OK_BUTTON, HIGH);         // short tap wakes the panel
    listen(WAKE_TAP_MS);
    digitalWrite(PIN_OK_BUTTON, LOW);
    listen(WAKE_GAP_MS);
  }
  digitalWrite(PIN_OK_BUTTON, HIGH);           // optocoupler LED on = button held
  listen(OK_HOLD_MS);
  digitalWrite(PIN_OK_BUTTON, LOW);
  if (noLightSleep) esp_pm_lock_release(noLightSleep);
}

void setAck(const char *cmd, const char *result) {
  snprintf(ackCmd, sizeof(ackCmd), "%s", cmd);
  snprintf(ackResult, sizeof(ackResult), "%s", result);
  ackAt = clockValid() ? time(nullptr) : 0;
}

void stampAction(const char *what) {
  char when[16] = "";
  if (clockValid()) {
    time_t now = time(nullptr);
    struct tm t;
    localtime_r(&now, &t);
    strftime(when, sizeof(when), " %H:%M", &t);
  }
  snprintf(lastAction, sizeof(lastAction), "%s%s", what, when);
}

// Runs the door command in `cmd` (shared by the normal wake and the OTA window).
void runCommand(Cmd cmd, bool cameFromQuiet) {
  // With quiet-window checks a command never waits out a whole window, so
  // nothing is stale; without them, a command that did may be dropped.
  if ((cmd == CMD_OPEN || cmd == CMD_CLOSE) && cameFromQuiet && DROP_PRESS_AFTER_QUIET && QUIET_CHECK_S == 0) {
    stampAction("dropped stale command");
    setAck(cmd == CMD_OPEN ? "open" : "close", "dropped");
  } else if (cmd == CMD_OPEN || cmd == CMD_CLOSE) {
    pressOk();
    stampAction(cmd == CMD_OPEN ? "pressed OK (open)" : "pressed OK (close)");
    setAck(cmd == CMD_OPEN ? "open" : "close", "done");
  } else if (cmd == CMD_STOP) {
    stampAction("stop ignored");
    setAck("stop", "ignored");
  }
}

// Stay awake for OTA_WINDOW_S with ArduinoOTA listening (password protected).
// A successful upload reboots into the new sketch; otherwise we go back to the
// normal sleep cycle, so a forgotten update mode cannot drain the battery.
// Door commands keep working during the window.
void otaWindow(uint32_t mv, uint32_t usbMv) {
  otaRequested = false;
  ArduinoOTA.setHostname(OTA_HOSTNAME);
  ArduinoOTA.setPassword(SECRET_OTA_PASS);
  ArduinoOTA.onStart([]() {
    stampAction("updating firmware");
    publishStatus(0, 0);
  });
  ArduinoOTA.begin();

  char until[16] = "";
  if (clockValid()) {
    time_t end = time(nullptr) + OTA_WINDOW_S;
    struct tm t;
    localtime_r(&end, &t);
    strftime(until, sizeof(until), " until %H:%M", &t);
  }
  char what[40];
  snprintf(what, sizeof(what), "update mode%s", until);
  stampAction(what);
  setAck("update_mode", "ready");
  publishStatus(mv, usbMv);
  LOGF("OTA window open: %s / %s\n", OTA_HOSTNAME, WiFi.localIP().toString().c_str());

  unsigned long t0 = millis();
  while (millis() - t0 < (unsigned long)OTA_WINDOW_S * 1000UL) {
    ArduinoOTA.handle();
    mqtt.loop();
    if (newestCmd != CMD_NONE) {
      Cmd c = newestCmd;
      newestCmd = CMD_NONE;
      runCommand(c, false);
      publishStatus(mv, usbMv);
    }
    otaRequested = false;                      // a repeat request while open changes nothing
    delay(10);
  }
  ArduinoOTA.end();
  stampAction("update mode ended");
}

// ---------- stay connected ----------

// Automatic light sleep keeps Wi-Fi connected at well under 1 mA (ESP-IDF's
// figures), but only if the Arduino core was built with power management;
// otherwise this falls back to modem sleep (radio power-save, CPU idling at
// 80 MHz), which draws much more. Which one we got is reported as power_mode.
void setupPowerSave() {
  esp_pm_config_t pm = {};
  pm.max_freq_mhz = 80;
  pm.min_freq_mhz = 40;
  pm.light_sleep_enable = true;
  if (esp_pm_configure(&pm) == ESP_OK) {
    esp_pm_lock_create(ESP_PM_NO_LIGHT_SLEEP, 0, "press", &noLightSleep);
    powerMode = "connected, light sleep";
    return;
  }
  pm.light_sleep_enable = false;
  if (esp_pm_configure(&pm) == ESP_OK) {
    powerMode = "connected, modem sleep";
    return;
  }
  setCpuFrequencyMhz(80);
  powerMode = "connected, modem sleep";
}

// Runs until the battery gets low (then returns, and setup() carries on into the
// normal wake cycle) or the broker stays unreachable (then sleeps a cycle).
void stayConnected(uint32_t mv, uint32_t usbMv) {
  setupPowerSave();
  if (!connectAll()) goToSleep();             // try again after one wake interval
  WiFi.setSleep(true);                        // radio power-save between router beacons
  WiFi.setAutoReconnect(true);

  ArduinoOTA.setHostname(OTA_HOSTNAME);       // uploads work any time, no Update mode needed
  ArduinoOTA.setPassword(SECRET_OTA_PASS);
  ArduinoOTA.onStart([]() {
    if (noLightSleep) esp_pm_lock_acquire(noLightSleep);
    stampAction("updating firmware");
    publishStatus(0, 0);
  });
  ArduinoOTA.begin();

  listen(MQTT_LISTEN_MS);                     // commands queued while we were off
  syncClock();
  stampAction(clockValid() ? "connected" : "connected (clock not set)");
  publishStatus(mv, usbMv);

  unsigned long lastStatus = millis(), lastClock = millis(), lostSince = 0, lastTry = 0;
  unsigned long awakeUntil = 0;               // Update mode: no light sleep until then
  while (true) {
    ArduinoOTA.handle();
    if (mqtt.connected()) {
      lostSince = 0;
      mqtt.loop();
    } else {
      if (!lostSince) lostSince = millis();
      if (WiFi.status() == WL_CONNECTED && millis() - lastTry > 5000) {   // Wi-Fi reconnects by itself
        lastTry = millis();
        if (connectMqtt()) publishStatus(mv, usbMv);
      }
      if (millis() - lostSince > MQTT_LOST_S * 1000UL) goToSleep();
    }

    if (newestCmd != CMD_NONE) {
      Cmd c = newestCmd;
      newestCmd = CMD_NONE;
      runCommand(c, false);
      publishStatus(mv, usbMv);
    }
    if (otaRequested) {
      // Uploads work any time, but in light sleep the Arduino IDE can be slow to
      // find the board; Update mode keeps it fully awake for OTA_WINDOW_S.
      otaRequested = false;
      if (noLightSleep && !awakeUntil) esp_pm_lock_acquire(noLightSleep);
      awakeUntil = millis() + OTA_WINDOW_S * 1000UL;
      if (!awakeUntil) awakeUntil = 1;
      setAck("update_mode", "ready");
      publishStatus(mv, usbMv);
    }
    if (awakeUntil && (long)(millis() - awakeUntil) > 0) {
      awakeUntil = 0;
      if (noLightSleep) esp_pm_lock_release(noLightSleep);
    }

    if (millis() - lastStatus > STATUS_EVERY_S * 1000UL) {
      lastStatus = millis();
      mv = readBatteryMv();                   // reads a little low with the radio on
      usbMv = readUsbMv();
      updateTrend(mv);
      if (mv && mv < STAY_LOW_MV) {
        batteryLow = true;
        powerMode = "sleep cycle (battery low)";
        stampAction("battery low: back to sleep cycle");
        publishStatus(mv, usbMv);
        return;
      }
      publishStatus(mv, usbMv);
    }
    if (millis() - lastClock > 6UL * 3600UL * 1000UL) {
      lastClock = millis();
      syncClock();
    }
    delay(100);                               // idle time: the radio and CPU can doze
  }
}

void setup() {
  pinMode(PIN_OK_BUTTON, OUTPUT);              // LOW before anything else: no press at boot
  digitalWrite(PIN_OK_BUTTON, LOW);
  LOG_BEGIN();
  setenv("TZ", TZ_INFO, 1);
  tzset();
  newestCmd = carriedCmd;                      // a command left over from the last wake
  carriedCmd = CMD_NONE;
  otaRequested = carriedOta;
  carriedOta = false;

#if STAY_CONNECTED
  {
    // Battery guard with hysteresis: pause below STAY_LOW_MV, resume at STAY_RESUME_MV.
    uint32_t mv = readBatteryMv(), usbMv = readUsbMv();
    if (mv) batteryLow = batteryLow ? (mv < STAY_RESUME_MV) : (mv < STAY_LOW_MV);
    else batteryLow = false;                  // no battery pin: no guard
    if (!batteryLow) {
      updateTrend(mv);
      sleptThroughQuiet = false;
      stayConnected(mv, usbMv);               // returns only when the battery got low
      goToSleep();
    }
    powerMode = "sleep cycle (battery low)";
  }
#endif

  // Inside a quiet window: sleep through it, or do a quick check-only wake.
  bool quick = false;
  if (clockValid() && quietSecondsLeft()) {
    if (QUIET_CHECK_S == 0) sleepFor(quietSecondsLeft() + 30, true);
    quick = true;
  }
  bool cameFromQuiet = sleptThroughQuiet;
  sleptThroughQuiet = false;

  uint32_t mv = readBatteryMv();               // before the radio starts
  uint32_t usbMv = readUsbMv();
  updateTrend(mv);

  if (!connectAll()) goToSleep();
  listen(quick ? QUICK_LISTEN_MS : MQTT_LISTEN_MS);  // queued commands arrive now

  Cmd cmd = newestCmd;
  newestCmd = CMD_NONE;                        // anything arriving from here on is carried to the next wake
  runCommand(cmd, cameFromQuiet);

  publishStatus(mv, usbMv);
  if (otaRequested) otaWindow(mv, usbMv);
  if (!quick) syncClock();                     // check-only wakes skip the clock sync
  goToSleep();
}

void loop() {}

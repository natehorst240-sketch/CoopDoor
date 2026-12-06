// CoopUartSniffer - passive 2-line UART logger for the Chickcozy main board <-> motor drive board link
// Board: Adafruit Feather ESP32-S3 TFT (or Reverse TFT). Arduino-ESP32 core, "USB CDC On Boot: Enabled".
// Libraries: Adafruit ST7735 and ST7789, Adafruit GFX (only needed for the screen).
//
// Wiring (listen only - never drive these lines):
//   GPIO5 -> main board "Tx" wire    GPIO6 -> main board "Rx" wire
//   GND        -> blue/brown NEGATIVE wire
//   If a line is above 3.3 V, add a divider per line: 10k series, 20k to GND.
//
// At the coop: power on, screen shows ARMED. Do ONE door action, wait 3 s for "SAVED capN",
// then do the next action (open, close, safety-switch trip). Each action is its own file in flash.
// At the desk, over USB serial (115200):  l = list   d N = decode capture N   r N = raw edges   x = erase all

#include <LittleFS.h>
#include "soc/soc.h"
#include "soc/gpio_reg.h"
#include "esp_timer.h"
#if defined(TFT_CS)
#include <Adafruit_GFX.h>
#include <Adafruit_ST7789.h>
Adafruit_ST7789 tft(TFT_CS, TFT_DC, TFT_RST);
#define HAVE_TFT 1
#endif

static const int PIN_CH[2] = {5, 6};             // GPIO5 / GPIO6 (soldered leads)
static const char *CH_NAME[2] = {"TX(main)", "RX(main)"};
static const uint32_t QUIET_US = 3000000;           // capture ends after 3 s with no edges

struct Edge { uint32_t t; uint8_t ch; uint8_t lvl; uint16_t pad; };
struct Track { int ch; uint32_t idx; uint8_t lvl; };
static const uint32_t NEDGE = 12000;
static Edge edges[NEDGE];
static volatile uint32_t nEdges = 0;
static volatile bool overflow = false;
static uint8_t startLvl[2];
static uint32_t tStart = 0;
static int capCount = 0;

static inline void IRAM_ATTR rec(uint8_t ch) {
  uint32_t i = nEdges;
  if (i >= NEDGE) { overflow = true; return; }
  edges[i].t = (uint32_t)esp_timer_get_time();
  edges[i].ch = ch;
  edges[i].lvl = (REG_READ(GPIO_IN_REG) >> PIN_CH[ch]) & 1;
  nEdges = i + 1;
}
void IRAM_ATTR isr0() { rec(0); }
void IRAM_ATTR isr1() { rec(1); }

void show(const String &a, const String &b = "") {
  Serial.println(a + (b.length() ? "  " + b : ""));
#ifdef HAVE_TFT
  tft.fillScreen(ST77XX_BLACK); tft.setCursor(4, 10); tft.setTextSize(3);
  tft.setTextColor(ST77XX_GREEN); tft.println(a);
  tft.setTextSize(2); tft.setTextColor(ST77XX_WHITE); tft.println(b);
  tft.setTextColor(ST77XX_YELLOW); tft.println(String("saved: ") + capCount);
#endif
}

void arm() {
  detachInterrupt(PIN_CH[0]); detachInterrupt(PIN_CH[1]);
  nEdges = 0; overflow = false;
  tStart = (uint32_t)esp_timer_get_time();
  for (int c = 0; c < 2; c++) startLvl[c] = digitalRead(PIN_CH[c]);
  attachInterrupt(PIN_CH[0], isr0, CHANGE);
  attachInterrupt(PIN_CH[1], isr1, CHANGE);
  show("ARMED", String("TX=") + startLvl[0] + " RX=" + startLvl[1]);
}

int countCaps() { int n = 0; for (int i = 1; i <= 99; i++) if (LittleFS.exists(String("/cap") + i + ".bin")) n = i; return n; }  // highest saved index

void saveCapture() {
  detachInterrupt(PIN_CH[0]); detachInterrupt(PIN_CH[1]);
  capCount++;
  String name = String("/cap") + capCount + ".bin";
  File f = LittleFS.open(name, "w");
  if (!f) { show("SAVE FAIL", name); capCount--; delay(3000); arm(); return; }
  uint32_t n = nEdges; uint8_t ov = overflow;
  f.write((uint8_t *)&n, 4); f.write((uint8_t *)&tStart, 4); f.write(startLvl, 2); f.write(&ov, 1);
  size_t w = f.write((uint8_t *)edges, n * sizeof(Edge));
  f.close();
  if (w != n * sizeof(Edge)) { show("SAVE FAIL", "flash full?"); delay(3000); arm(); return; }
  show(String("SAVED cap") + capCount, String(n) + " edges" + (ov ? " FULL" : ""));
  delay(1500);
  arm();
}

bool loadCapture(int idx) {
  File f = LittleFS.open(String("/cap") + idx + ".bin", "r");
  if (!f) { Serial.println("no such capture"); return false; }
  detachInterrupt(PIN_CH[0]); detachInterrupt(PIN_CH[1]);
  uint32_t n; uint8_t ov;
  f.read((uint8_t *)&n, 4); f.read((uint8_t *)&tStart, 4); f.read(startLvl, 2); f.read(&ov, 1);
  if (n > NEDGE) n = NEDGE;
  f.read((uint8_t *)edges, n * sizeof(Edge)); f.close();
  nEdges = n; overflow = ov; return true;
}

static const uint32_t STD_BAUD[] = {1200, 2400, 4800, 9600, 14400, 19200, 38400, 57600, 115200, 230400, 250000, 460800};

uint32_t estimateBaud(int ch, uint32_t &minPulse) {
  minPulse = 0xFFFFFFFF; uint32_t last = 0; bool have = false;
  for (uint32_t i = 0; i < nEdges; i++) {
    if (edges[i].ch != ch) continue;
    if (have) { uint32_t d = edges[i].t - last; if (d >= 2 && d < minPulse) minPulse = d; }
    last = edges[i].t; have = true;
  }
  if (minPulse == 0xFFFFFFFF) return 0;
  float raw = 1e6f / minPulse; uint32_t best = 0; float bestErr = 1e9;
  for (uint32_t b : STD_BAUD) { float e = fabsf(raw - b) / b; if (e < bestErr) { bestErr = e; best = b; } }
  return bestErr < 0.2f ? best : (uint32_t)raw;
}

uint8_t levelAt(Track &k, uint32_t t) {
  while (k.idx < nEdges && edges[k.idx].t <= t) { if (edges[k.idx].ch == k.ch) k.lvl = edges[k.idx].lvl; k.idx++; }
  return k.lvl;
}

void decodeCh(int ch) {
  uint32_t minP; uint32_t baud = estimateBaud(ch, minP);
  Serial.printf("=== %s (GPIO%d) start level %d  shortest pulse %u us  baud %u\n",
                CH_NAME[ch], PIN_CH[ch], startLvl[ch], minP == 0xFFFFFFFF ? 0 : minP, baud);
  if (!baud) { Serial.println("no edges"); return; }
  const float bt = 1e6f / baud;
  Track k{ch, 0, startLvl[ch]};
  uint32_t lastByteT = 0; bool open = false; int nb = 0, nerr = 0;
  for (uint32_t i = 0; i < nEdges; i++) {
    if (edges[i].ch != ch || edges[i].t < lastByteT || edges[i].lvl == 1) continue;  // start bit = high->low
    uint32_t t0 = edges[i].t; uint8_t v = 0;
    for (int b = 0; b < 8; b++) if (levelAt(k, t0 + (uint32_t)((1.5f + b) * bt))) v |= (1 << b);
    bool ferr = !levelAt(k, t0 + (uint32_t)(9.5f * bt));
    if (!open || (t0 - lastByteT) > (uint32_t)(30 * bt)) { Serial.printf("\n%10.3f ms: ", (t0 - tStart) / 1000.0f); open = true; }
    Serial.printf("%02X%s ", v, ferr ? "!" : "");
    nb++; if (ferr) nerr++;
    lastByteT = t0 + (uint32_t)(9.0f * bt);
  }
  Serial.printf("\n%d bytes, %d framing errors (! = framing error)\n\n", nb, nerr);
}

void setup() {
  Serial.begin(115200);
  // weak (~45k) pull-downs keep a line from floating and logging noise while the drive board is unpowered
  pinMode(PIN_CH[0], INPUT_PULLDOWN); pinMode(PIN_CH[1], INPUT_PULLDOWN);
#ifdef HAVE_TFT
#ifdef TFT_I2C_POWER
  pinMode(TFT_I2C_POWER, OUTPUT); digitalWrite(TFT_I2C_POWER, HIGH); delay(10);
#endif
#ifdef TFT_BACKLITE
  pinMode(TFT_BACKLITE, OUTPUT); digitalWrite(TFT_BACKLITE, HIGH);
#endif
  tft.init(135, 240); tft.setRotation(3);
#endif
  // This board's partition table has no "spiffs" partition, only "ffat": mount LittleFS there.
  if (!LittleFS.begin(true, "/littlefs", 10, "ffat")) { show("FLASH ERR", "no ffat partition"); while (true) delay(1000); }
  capCount = countCaps();
  arm();
}

void loop() {
  uint32_t n = nEdges;
  if (n && (overflow || (uint32_t)esp_timer_get_time() - edges[n - 1].t > QUIET_US)) saveCapture();

  static uint32_t lastShown = 0;
  if (n != lastShown && millis() % 500 < 5) { lastShown = n; show("CAPTURING", String(n) + " edges"); }

  if (Serial.available()) {
    String cmd = Serial.readStringUntil('\n'); cmd.trim();
    int idx = cmd.length() > 1 ? cmd.substring(1).toInt() : 0;
    if (cmd == "l") { File d = LittleFS.open("/"); File f; while ((f = d.openNextFile())) Serial.printf("%s  %u bytes\n", f.name(), (unsigned)f.size()); }
    else if (cmd.startsWith("d") && loadCapture(idx)) {
      Serial.printf("capture %d: %u edges%s\n", idx, nEdges, overflow ? " (BUFFER FULL)" : "");
      decodeCh(0); decodeCh(1); arm();
    }
    else if (cmd.startsWith("r") && loadCapture(idx)) {
      Serial.printf("t_us,ch,level\nstart,TX,%d\nstart,RX,%d\n", startLvl[0], startLvl[1]);
      for (uint32_t i = 0; i < nEdges; i++) Serial.printf("%u,%s,%d\n", edges[i].t - tStart, edges[i].ch ? "RX" : "TX", edges[i].lvl);
      arm();
    }
    else if (cmd == "x") { for (int i = 1; i <= 99; i++) LittleFS.remove(String("/cap") + i + ".bin"); capCount = 0; Serial.println("erased"); arm(); }
  }
}

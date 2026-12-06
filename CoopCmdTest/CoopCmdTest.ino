// CoopCmdTest - send the decoded Chickcozy door commands to the motor drive board
// Board: Adafruit Feather ESP32-S3 Reverse TFT. Libraries: Adafruit ST7735 and ST7789, Adafruit GFX.
//
// Front push-buttons:  D1 -> sends command byte 0xA1   D2 -> sends command byte 0xA2
// (Not the A1/A2 header pins - those are unused here.)
//
// Wiring (uses your soldered leads):
//   GPIO5 -> drive board serial wire that the main board's "Tx" fed  (this sketch DRIVES it)
//   GPIO6 -> drive board's other serial wire (listen only, shows any reply on screen)
//   GND   -> blue/brown negative
//   Unplug the main board's serial pair first so two transmitters don't fight on the same wire.
//   Drive board needs its 5.3 V on blue/brown to move the door.
//
// Frame (9600 8N1): 7E 5A 03 <cmd> <0xFF-cmd> DA, sent 5 times ~506 ms apart like the stock main board.

#include <Adafruit_GFX.h>
#include <Adafruit_ST7789.h>

static const int PIN_TX = 5, PIN_RX = 6;
static const int BTN_D1 = 1, BTN_D2 = 2;     // Reverse TFT buttons D1/D2: read HIGH when pressed

Adafruit_ST7789 tft(TFT_CS, TFT_DC, TFT_RST);
String lastReply;

void show(const String &a, const String &b = "", const String &c = "") {
  tft.fillScreen(ST77XX_BLACK); tft.setCursor(4, 8);
  tft.setTextSize(3); tft.setTextColor(ST77XX_GREEN);  tft.println(a);
  tft.setTextSize(2); tft.setTextColor(ST77XX_WHITE);  tft.println(b);
  tft.setTextColor(ST77XX_YELLOW); tft.println(c);
}

void pollReply() {
  while (Serial1.available()) {
    char h[4]; snprintf(h, sizeof h, "%02X ", Serial1.read());
    lastReply += h;
    if (lastReply.length() > 54) lastReply.remove(0, 3);
  }
}

void sendCmd(uint8_t cmd) {
  uint8_t f[6] = {0x7E, 0x5A, 0x03, cmd, (uint8_t)(0xFF - cmd), 0xDA};
  lastReply = "";
  for (int i = 1; i <= 5; i++) {
    Serial1.write(f, sizeof f); Serial1.flush();
    show(String("CMD ") + String(cmd, HEX), String("sent ") + i + "/5", "reply: " + (lastReply.length() ? lastReply : String("none")));
    uint32_t t = millis(); while (millis() - t < 506) pollReply();
  }
  show(String("DONE ") + String(cmd, HEX), "D1=A1  D2=A2", "reply: " + (lastReply.length() ? lastReply : String("none")));
}

void setup() {
#ifdef TFT_I2C_POWER
  pinMode(TFT_I2C_POWER, OUTPUT); digitalWrite(TFT_I2C_POWER, HIGH); delay(10);
#endif
#ifdef TFT_BACKLITE
  pinMode(TFT_BACKLITE, OUTPUT); digitalWrite(TFT_BACKLITE, HIGH);
#endif
  tft.init(135, 240); tft.setRotation(3);
  pinMode(BTN_D1, INPUT_PULLDOWN); pinMode(BTN_D2, INPUT_PULLDOWN);
  Serial1.begin(9600, SERIAL_8N1, PIN_RX, PIN_TX);   // TX idles high like the stock link
  show("READY", "D1=A1  D2=A2");
}

void loop() {
  pollReply();
  if (digitalRead(BTN_D1) == HIGH) { sendCmd(0xA1); while (digitalRead(BTN_D1) == HIGH) delay(10); }
  if (digitalRead(BTN_D2) == HIGH) { sendCmd(0xA2); while (digitalRead(BTN_D2) == HIGH) delay(10); }
}

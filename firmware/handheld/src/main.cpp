// Handheld RFID reader: ESP32 + YRM100 UHF module.
// Hold trigger = read. Short press MODE = switch SCAN <-> FIND.
#include <Arduino.h>
#include <WiFi.h>
#include <HTTPClient.h>
#include "config.h"
#include "yrm100.h"

const int PIN_RX = 16, PIN_TX = 17;   // UART2 <-> module TX / RX
const int PIN_EN = 4;                 // module enable
const int PIN_TRIGGER = 32, PIN_MODE = 33;  // buttons to GND
const int PIN_BUZZER = 25, PIN_LED = 2;

HardwareSerial rfid(2);
Yrm100Parser parser;

// Shared with the network task, so slow Wi-Fi never stalls tag reading.
QueueHandle_t readQueue;
portMUX_TYPE targetMux = portMUX_INITIALIZER_UNLOCKED;
char target[63] = "";

bool findMode = false, reading = false;
float smooth = -90;
uint32_t lastHit = 0, lastBeep = 0;

void send(uint8_t cmd, const uint8_t *p, size_t n) {
  uint8_t f[32];
  rfid.write(f, yrmFrame(cmd, p, n, f));
}

void setupReader() {
  const uint8_t region[] = {0x01};      // China 900 band = 920-925 MHz (Thailand)
  send(0x07, region, 1); delay(100);
  uint16_t p = TX_POWER_DBM * 100;
  const uint8_t power[] = {uint8_t(p >> 8), uint8_t(p)};
  send(0xB6, power, 2); delay(100);
}

void startRead() {
  const uint8_t p[] = {0x22, 0xFF, 0xFF};  // multi-inventory, 65535 rounds
  send(0x27, p, 3);
}
void stopRead() { send(0x28, nullptr, 0); }

void beep(int ms) { tone(PIN_BUZZER, 2700, ms); }

// Send up to 50 unique tags per request; keep the batch until the server has it.
void netTask(void *) {
  static TagRead batch[50];
  size_t n = 0;
  uint32_t lastSend = 0, lastPoll = 0;
  for (;;) {
    TagRead t;
    while (n < 50 && xQueueReceive(readQueue, &t, pdMS_TO_TICKS(20)) == pdTRUE) {
      size_t i = 0;
      while (i < n && strcmp(batch[i].epc, t.epc)) i++;
      batch[i] = t;
      if (i == n) n++;
    }
    if (WiFi.status() != WL_CONNECTED) { vTaskDelay(pdMS_TO_TICKS(200)); continue; }
    HTTPClient http;
    http.setTimeout(3000);
    if (n && (millis() - lastSend > 500 || n == 50)) {
      String body = String("{\"device\":\"" DEVICE_ID "\",\"reads\":[");
      for (size_t i = 0; i < n; i++)
        body += String(i ? "," : "") + "{\"epc\":\"" + batch[i].epc +
                "\",\"rssi\":" + batch[i].rssi + "}";
      body += "]}";
      http.begin(SERVER_URL "/api/reads");
      http.addHeader("Content-Type", "application/json");
      http.addHeader("X-Api-Key", API_KEY);
      if (http.POST(body) == 200) n = 0;
      else vTaskDelay(pdMS_TO_TICKS(500));
      http.end();
      lastSend = millis();
    }
    if (millis() - lastPoll > 2000) {
      lastPoll = millis();
      http.begin(SERVER_URL "/api/devices/" DEVICE_ID "/target");
      http.addHeader("X-Api-Key", API_KEY);
      if (http.GET() == 200) {
        String r = http.getString();           // {"epc":"..."}
        int a = r.indexOf(":\"") + 2, b = r.indexOf('"', a);
        if (a >= 2 && b >= a) {
          String e = r.substring(a, b);
          portENTER_CRITICAL(&targetMux);
          strlcpy(target, e.c_str(), sizeof(target));
          portEXIT_CRITICAL(&targetMux);
        }
      }
      http.end();
    }
  }
}

void setup() {
  Serial.begin(115200);
  pinMode(PIN_TRIGGER, INPUT_PULLUP);
  pinMode(PIN_MODE, INPUT_PULLUP);
  pinMode(PIN_LED, OUTPUT);
  pinMode(PIN_EN, OUTPUT);
  digitalWrite(PIN_EN, HIGH);
  rfid.setRxBufferSize(2048);
  rfid.begin(115200, SERIAL_8N1, PIN_RX, PIN_TX);
  delay(500);
  setupReader();
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  readQueue = xQueueCreate(200, sizeof(TagRead));
  xTaskCreatePinnedToCore(netTask, "net", 8192, nullptr, 1, nullptr, 0);
  beep(100);
}

void loop() {
  static bool lastMode = HIGH;
  bool mode = digitalRead(PIN_MODE);
  if (lastMode == HIGH && mode == LOW) {
    findMode = !findMode;
    beep(findMode ? 300 : 80);
    smooth = -90;
  }
  lastMode = mode;

  bool pull = digitalRead(PIN_TRIGGER) == LOW;
  if (pull != reading) {
    reading = pull;
    reading ? startRead() : stopRead();
    digitalWrite(PIN_LED, reading);
  }

  TagRead t;
  while (rfid.available()) {
    if (!parser.feed(rfid.read(), t)) continue;
    xQueueSend(readQueue, &t, 0);
    if (!findMode) continue;
    portENTER_CRITICAL(&targetMux);
    bool hit = !strcmp(t.epc, target);
    portEXIT_CRITICAL(&targetMux);
    if (hit) {
      smooth = (millis() - lastHit > 1000) ? t.rssi : 0.6f * smooth + 0.4f * t.rssi;
      lastHit = millis();
    }
  }

  if (findMode && reading && millis() - lastHit < 600 &&
      millis() - lastBeep >= uint32_t(beepGapMs(smooth))) {
    beep(30);
    lastBeep = millis();
  }
  delay(5);
}

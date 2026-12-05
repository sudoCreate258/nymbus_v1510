// SPDX-License-Identifier: AGPL-3.0-or-later
// Nymbus insole (K1): read 2 FSRs at 50 Hz, send one UDP packet per sample to the tablet relay,
// or print the same packet on USB serial (bench mode).
// Wiring per FSR: 3.3V -> FSR -> ADC pin -> 10k -> GND. ADC1 pins only (GPIO 32-35): ADC2 stops working with Wi-Fi on.
#include <Arduino.h>
#include <WiFi.h>
#include <WiFiUdp.h>

#include "insole_config.h"
#include "insole_packet.h"

static const uint8_t PINS[] = {32, 33};  // phase 1: heel = GPIO32, ball = GPIO33 (spare ADC1: GPIO34, GPIO35)
static const uint8_t N = sizeof PINS / sizeof PINS[0];
static const uint32_t PERIOD_MS = 1000 / INSOLE_RATE_HZ;

static WiFiUDP udp;
static IPAddress relay;
static char device[16];
static bool serial_mode = INSOLE_SERIAL_MODE;
static uint32_t seq = 0, next_ms = 0, last_wifi_try = 0;

static void wifi_start() {
    WiFi.mode(WIFI_STA);
    WiFi.setSleep(false);  // steady 50 Hz; modem sleep delays packets
    WiFi.begin(INSOLE_WIFI_SSID, INSOLE_WIFI_PASS);
    last_wifi_try = millis();
}

void setup() {
    Serial.begin(115200);
    analogReadResolution(12);
    for (uint8_t i = 0; i < N; i++) analogSetPinAttenuation(PINS[i], ADC_11db);  // full 0..3.3 V range
    uint64_t mac = ESP.getEfuseMac();
    snprintf(device, sizeof device, "esp32-%02x%02x%02x", (unsigned)(mac >> 24) & 0xff, (unsigned)(mac >> 32) & 0xff,
             (unsigned)(mac >> 40) & 0xff);
    relay.fromString(INSOLE_RELAY_IP);
    Serial.printf("\nnymbus insole %s foot=%c fw=%s mode=%s ('s' toggles serial/UDP)\n", device, INSOLE_FOOT_CHAR,
                  INSOLE_FW_VERSION, serial_mode ? "serial" : "udp");
    if (!serial_mode) wifi_start();
    next_ms = millis();
}

void loop() {
    while (Serial.available()) {
        if (Serial.read() == 's') {
            serial_mode = !serial_mode;
            Serial.printf("mode=%s\n", serial_mode ? "serial" : "udp");
            if (!serial_mode && WiFi.status() != WL_CONNECTED) wifi_start();
        }
    }
    if (!serial_mode && WiFi.status() != WL_CONNECTED && millis() - last_wifi_try > 10000) {
        WiFi.disconnect();
        wifi_start();  // hotspot back after a drop
    }

    uint32_t now = millis();
    if ((int32_t)(now - next_ms) < 0) return;
    next_ms += PERIOD_MS;  // fixed-rate schedule, not delay(): no drift from the send time
    if ((int32_t)(now - next_ms) > (int32_t)(10 * PERIOD_MS)) next_ms = now + PERIOD_MS;  // fell far behind: resync

    InsoleSample s{};
    s.foot = INSOLE_FOOT_CHAR;
    s.seq = seq++;
    s.t_ms = now;
    s.n = N;
    for (uint8_t i = 0; i < N; i++) s.raw[i] = analogRead(PINS[i]);

    char buf[INSOLE_PACKET_MAX];
    size_t len = insole_encode(s, device, INSOLE_FW_VERSION, buf, sizeof buf);
    if (len == 0) return;
    if (serial_mode) {
        Serial.println(buf);
    } else if (WiFi.status() == WL_CONNECTED) {
        udp.beginPacket(relay, INSOLE_RELAY_PORT);
        udp.write((const uint8_t *)buf, len);
        udp.endPacket();
    }
}

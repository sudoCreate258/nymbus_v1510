// SPDX-License-Identifier: AGPL-3.0-or-later
// Insole packet encoder: plain C++, no Arduino, so it is unit-tested on the host (pio test -e native).
// One packet = one sample of every sensor on one foot, as one line of JSON (schema in docs/insole-quickstart.md):
//   {"foot":"L","seq":12,"t_ms":3456,"raw":[812,4095],"sat":[0,1],"device":"esp32-a1b2c3","fw_version":"0.1.0"}
// raw = ADC counts (12 bit, 0..4095); sat = 1 when the reading is at ADC max (the FSR's ~10 N range is exceeded,
// so the value is not a force). device and fw_version tag every value downstream.
#pragma once
#include <stddef.h>
#include <stdint.h>

#define INSOLE_ADC_MAX 4095
#define INSOLE_MAX_SENSORS 4
#define INSOLE_PACKET_MAX 192  // bytes, enough for 4 sensors with the longest device/version strings

struct InsoleSample {
    char foot;      // 'L' or 'R'
    uint32_t seq;   // counts up from 0 at boot, one per sample
    uint32_t t_ms;  // board clock (millis since boot) at the sample
    uint8_t n;      // sensors in raw[]: 1..INSOLE_MAX_SENSORS (phase 1: 2 = heel, ball)
    uint16_t raw[INSOLE_MAX_SENSORS];
};

// True when a reading is at ADC max ("saturated", not a value).
bool insole_saturated(uint16_t raw);

// Writes the packet JSON (NUL-terminated, no newline) into buf. Returns its length, or 0 if the sample is invalid
// (foot not L/R, n out of range, raw above ADC max, device/fw_version empty or not [A-Za-z0-9._-]{1,32})
// or buf is too small. Never writes past cap.
size_t insole_encode(const InsoleSample &s, const char *device, const char *fw_version, char *buf, size_t cap);

// SPDX-License-Identifier: AGPL-3.0-or-later
#include "insole_packet.h"

#include <stdarg.h>
#include <stdio.h>
#include <string.h>

bool insole_saturated(uint16_t raw) { return raw >= INSOLE_ADC_MAX; }

static bool safe_token(const char *s) {
    if (s == nullptr) return false;
    size_t n = strlen(s);
    if (n == 0 || n > 32) return false;
    for (size_t i = 0; i < n; i++) {
        char c = s[i];
        bool ok = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '.' ||
                  c == '_' || c == '-';
        if (!ok) return false;
    }
    return true;
}

namespace {
struct Out {
    char *buf;
    size_t cap, len;
    bool ok;
    void put(const char *fmt, ...) {
        if (!ok) return;
        va_list ap;
        va_start(ap, fmt);
        int w = vsnprintf(buf + len, cap - len, fmt, ap);
        va_end(ap);
        if (w < 0 || (size_t)w >= cap - len) {
            ok = false;
            return;
        }
        len += (size_t)w;
    }
};
}  // namespace

size_t insole_encode(const InsoleSample &s, const char *device, const char *fw_version, char *buf, size_t cap) {
    if (buf == nullptr || cap == 0) return 0;
    buf[0] = '\0';
    if (s.foot != 'L' && s.foot != 'R') return 0;
    if (s.n < 1 || s.n > INSOLE_MAX_SENSORS) return 0;
    for (uint8_t i = 0; i < s.n; i++)
        if (s.raw[i] > INSOLE_ADC_MAX) return 0;
    if (!safe_token(device) || !safe_token(fw_version)) return 0;

    Out o{buf, cap, 0, true};
    o.put("{\"foot\":\"%c\",\"seq\":%lu,\"t_ms\":%lu,\"raw\":[", s.foot, (unsigned long)s.seq, (unsigned long)s.t_ms);
    for (uint8_t i = 0; i < s.n; i++) o.put(i ? ",%u" : "%u", (unsigned)s.raw[i]);
    o.put("],\"sat\":[");
    for (uint8_t i = 0; i < s.n; i++) o.put(i ? ",%d" : "%d", insole_saturated(s.raw[i]) ? 1 : 0);
    o.put("],\"device\":\"%s\",\"fw_version\":\"%s\"}", device, fw_version);
    if (!o.ok) {
        buf[0] = '\0';
        return 0;
    }
    return o.len;
}

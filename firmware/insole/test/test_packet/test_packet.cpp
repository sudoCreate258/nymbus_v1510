// SPDX-License-Identifier: AGPL-3.0-or-later
// Host unit tests for the packet encoder: pio test -e native
#include <string.h>
#include <unity.h>

#include "insole_packet.h"

static InsoleSample sample(char foot, uint16_t heel, uint16_t ball) {
    InsoleSample s{};
    s.foot = foot;
    s.seq = 12;
    s.t_ms = 3456;
    s.n = 2;
    s.raw[0] = heel;
    s.raw[1] = ball;
    return s;
}

void setUp() {}
void tearDown() {}

void test_encodes_the_packet_fields() {
    char buf[INSOLE_PACKET_MAX];
    size_t n = insole_encode(sample('L', 812, 30), "esp32-a1b2c3", "0.1.0", buf, sizeof buf);
    TEST_ASSERT_EQUAL_STRING(
        "{\"foot\":\"L\",\"seq\":12,\"t_ms\":3456,\"raw\":[812,30],\"sat\":[0,0],"
        "\"device\":\"esp32-a1b2c3\",\"fw_version\":\"0.1.0\"}",
        buf);
    TEST_ASSERT_EQUAL(strlen(buf), n);
}

void test_flags_only_adc_max_as_saturated() {
    char buf[INSOLE_PACKET_MAX];
    insole_encode(sample('R', 4094, 4095), "esp32-a1b2c3", "0.1.0", buf, sizeof buf);
    TEST_ASSERT_NOT_NULL(strstr(buf, "\"raw\":[4094,4095],\"sat\":[0,1]"));
    TEST_ASSERT_FALSE(insole_saturated(0));
    TEST_ASSERT_FALSE(insole_saturated(4094));
    TEST_ASSERT_TRUE(insole_saturated(4095));
}

void test_full_range_counters() {
    char buf[INSOLE_PACKET_MAX];
    InsoleSample s = sample('L', 0, 0);
    s.seq = 4294967295u;
    s.t_ms = 4294967295u;
    TEST_ASSERT_TRUE(insole_encode(s, "d", "v", buf, sizeof buf) > 0);
    TEST_ASSERT_NOT_NULL(strstr(buf, "\"seq\":4294967295,\"t_ms\":4294967295"));
}

void test_four_sensors_with_longest_strings_fit() {
    char buf[INSOLE_PACKET_MAX];
    InsoleSample s = sample('R', 4095, 4095);
    s.n = 4;
    s.raw[2] = 4095;
    s.raw[3] = 4095;
    s.seq = s.t_ms = 4294967295u;
    const char *long32 = "abcdefghijklmnopqrstuvwxyz012345";
    TEST_ASSERT_TRUE(insole_encode(s, long32, long32, buf, sizeof buf) > 0);
}

void test_rejects_invalid_samples() {
    char buf[INSOLE_PACKET_MAX];
    TEST_ASSERT_EQUAL(0, insole_encode(sample('X', 1, 1), "d", "v", buf, sizeof buf));
    TEST_ASSERT_EQUAL_STRING("", buf);
    InsoleSample s = sample('L', 4096, 1);  // above 12-bit ADC max
    TEST_ASSERT_EQUAL(0, insole_encode(s, "d", "v", buf, sizeof buf));
    s = sample('L', 1, 1);
    s.n = 0;
    TEST_ASSERT_EQUAL(0, insole_encode(s, "d", "v", buf, sizeof buf));
    s.n = INSOLE_MAX_SENSORS + 1;
    TEST_ASSERT_EQUAL(0, insole_encode(s, "d", "v", buf, sizeof buf));
    s.n = 2;
    TEST_ASSERT_EQUAL(0, insole_encode(s, "bad\"id", "v", buf, sizeof buf));  // never needs JSON escaping
    TEST_ASSERT_EQUAL(0, insole_encode(s, "d", "", buf, sizeof buf));
    TEST_ASSERT_EQUAL(0, insole_encode(s, nullptr, "v", buf, sizeof buf));
    TEST_ASSERT_EQUAL(0, insole_encode(s, "abcdefghijklmnopqrstuvwxyz0123456", "v", buf, sizeof buf));  // 33 chars
}

void test_never_writes_past_the_buffer() {
    char buf[40];
    memset(buf, '#', sizeof buf);
    TEST_ASSERT_EQUAL(0, insole_encode(sample('L', 812, 30), "esp32-a1b2c3", "0.1.0", buf, 32));
    TEST_ASSERT_EQUAL_STRING("", buf);
    for (size_t i = 32; i < sizeof buf; i++) TEST_ASSERT_EQUAL_CHAR('#', buf[i]);
}

int main(int, char **) {
    UNITY_BEGIN();
    RUN_TEST(test_encodes_the_packet_fields);
    RUN_TEST(test_flags_only_adc_max_as_saturated);
    RUN_TEST(test_full_range_counters);
    RUN_TEST(test_four_sensors_with_longest_strings_fit);
    RUN_TEST(test_rejects_invalid_samples);
    RUN_TEST(test_never_writes_past_the_buffer);
    return UNITY_END();
}

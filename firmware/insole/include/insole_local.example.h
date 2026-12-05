// SPDX-License-Identifier: AGPL-3.0-or-later
// Insole settings. Copy this file to include/config.h (gitignored) and fill it in; without insole_local.h the build
// uses these placeholders, which compile but join no network (serial-print mode still works).
// Which foot is set by the build: pio run -e left / -e right.
#pragma once

#define INSOLE_WIFI_SSID "your-tablet-hotspot"
#define INSOLE_WIFI_PASS "hotspot-password"
#define INSOLE_RELAY_IP "192.168.43.1"  // the tablet on its own hotspot (Termux relay); see docs/insole-quickstart.md
#define INSOLE_RELAY_PORT 9750           // UDP port tools/insole_relay.py listens on

// 1 = start in serial-print mode (bench test: packets go to the USB serial monitor, no Wi-Fi). Type 's' in the
// serial monitor to switch modes at any time.
#define INSOLE_SERIAL_MODE 0

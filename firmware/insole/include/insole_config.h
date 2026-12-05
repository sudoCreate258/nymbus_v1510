// SPDX-License-Identifier: AGPL-3.0-or-later
#pragma once
#if __has_include("insole_local.h")
#include "insole_local.h"  // your Wi-Fi and relay settings (gitignored)
#else
#include "insole_local.example.h"
#endif

#if defined(INSOLE_FOOT_RIGHT) && INSOLE_FOOT_RIGHT
#define INSOLE_FOOT_CHAR 'R'
#else
#define INSOLE_FOOT_CHAR 'L'
#endif
#define INSOLE_FW_VERSION "0.1.0"
#define INSOLE_RATE_HZ 50

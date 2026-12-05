"""Insole firmware (K1): repo-level rules the compiler can't check. The build and the packet encoder's unit tests
run in scripts/firmware-check.sh (CI job "firmware" and the local gate)."""
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "firmware" / "insole"


def test_sensors_use_adc1_pins_only():
    """ADC2 stops working while Wi-Fi is on: every sensor pin must be GPIO 32-35. Phase 1: heel=32, ball=33."""
    src = (FW / "src" / "main.cpp").read_text()
    pins = [int(p) for p in re.search(r"PINS\[\] = \{([^}]*)\}", src).group(1).split(",")]
    assert pins == [32, 33] and all(32 <= p <= 35 for p in pins)
    assert "ADC_11db" in src and "analogReadResolution(12)" in src


def test_wifi_secrets_stay_out_of_git():
    assert "include/insole_local.h" in (FW / ".gitignore").read_text().split()
    example = (FW / "include" / "insole_local.example.h").read_text()
    assert '"your-tablet-hotspot"' in example and '"hotspot-password"' in example  # placeholders only


def test_both_feet_build_and_encoder_is_host_tested_in_ci():
    ini = (FW / "platformio.ini").read_text()
    assert "[env:left]" in ini and "[env:right]" in ini and "[env:native]" in ini
    assert re.search(r"platform = espressif32@\d", ini)  # pinned platform
    jobs = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text())["jobs"]
    assert any("scripts/firmware-check.sh --direct" in str(s.get("run", "")) for s in jobs["firmware"]["steps"])
    check = (ROOT / "scripts" / "firmware-check.sh").read_text()
    assert "pio run -e left -e right" in check and "pio test -e native" in check
    assert "docker compose" not in check  # never the live Compose project
    assert "sh scripts/firmware-check.sh" in (ROOT / "scripts" / "ci-local.sh").read_text()


def test_packet_fields_match_the_brief():
    """{foot, seq, t_ms, raw[], fw_version} + device and sat (saturated at ADC max), at 50 Hz."""
    test = (FW / "test" / "test_packet" / "test_packet.cpp").read_text()
    for key in ("foot", "seq", "t_ms", "raw", "sat", "device", "fw_version"):
        assert f'\\"{key}\\":' in test, key
    assert "#define INSOLE_RATE_HZ 50" in (FW / "include" / "insole_config.h").read_text()
    assert "#define INSOLE_ADC_MAX 4095" in (FW / "lib" / "insole_packet" / "src" / "insole_packet.h").read_text()

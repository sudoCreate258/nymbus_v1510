"""K4: the insole quickstart is one page for the owner: every command block says where it runs, and the pin map and
commands match the firmware, relay and calibration command."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOC = (ROOT / "docs" / "insole-quickstart.md").read_text(encoding="utf-8")
PLACES = ("Runs on: **lazarus bash**", "Runs on: **tablet Termux**")


def test_every_command_block_is_labeled_with_where_it_runs():
    lines = DOC.splitlines()
    blocks = [i for i, line in enumerate(lines) if re.fullmatch(r"```bash", line)]
    assert len(blocks) >= 6
    for i in blocks:
        label = next(line for line in reversed(lines[:i]) if line.strip())
        assert label in PLACES, f"block at line {i + 1} has no 'Runs on:' label (found {label!r})"
    assert all(re.fullmatch(r"```(bash)?", line) for line in lines if line.startswith("```"))  # no other languages


def test_pin_map_is_adc1_heel_32_ball_33_with_10k_to_ground():
    assert "| Heel FSR | **GPIO32** (D32) | 3V3 → FSR → GPIO32 → 10 kΩ → GND |" in DOC
    assert "| Ball FSR | **GPIO33** (D33) | 3V3 → FSR → GPIO33 → 10 kΩ → GND |" in DOC
    assert "GPIO 32–35" in DOC and "no soldering" in DOC.lower()


def test_commands_match_the_code():
    ini = (ROOT / "firmware" / "insole" / "platformio.ini").read_text()
    assert "[env:left]" in ini and "[env:right]" in ini and "monitor_speed = 115200" in ini
    assert "pio run -e left -t upload" in DOC and "pio run -e right -t upload" in DOC
    pio = (ROOT / "firmware" / "insole" / "requirements-pio.txt").read_text().strip()
    assert f"pip install {pio}" in DOC and "insole_local.example.h include/insole_local.h" in DOC
    assert "--lazarus https://100.110.12.91:8443 --cafile ~/.nymbus/phone.crt" in DOC
    assert "chmod 600 ~/.nymbus/token" in DOC
    assert "--dry-run" in DOC and "add_insole_calibration" in DOC
    for load in ("none:0:", "phone:2.0:", "bottle_500ml:4.9:", "bottle_1l:9.8:"):  # T-INS-1
        assert load in DOC


def test_the_token_is_never_shown_on_screen():
    for line in DOC.splitlines():
        if "DTOM_INGEST_TOKEN" in line and line.startswith(("grep", "cat", "echo", "umask")):
            assert "> /tmp/token" in line and "rm /tmp/token" in line
    assert "cat ~/.nymbus/token" not in DOC and "echo $DTOM_INGEST_TOKEN" not in DOC

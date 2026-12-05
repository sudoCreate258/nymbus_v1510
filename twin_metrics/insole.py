# SPDX-License-Identifier: AGPL-3.0-or-later
"""Insole data (K3): strict checks for relay batches and force estimates from calibration. Plain Python, no Django.

Insoles are their own stream and record type (insole_batch), never minute fields. Stored values are raw ADC counts
as the board sent them; a force is computed on read from an insole_calibration record and is always returned with
`estimate: True`, the device and the firmware version. No value is invented: a saturated reading, a reading outside
the calibrated range or a sensor without calibration gives `value_n: None` and says why (rules.md: store/return
null, never fill in).
"""
import datetime
import re

BATCH_SCHEMA = "nymbus.insole_batch.v1"
ADC_MAX = 4095
MAX_SENSORS = 4
MAX_PACKETS = 500
SENSORS = ("heel", "ball", "spare1", "spare2")  # position in raw[]: phase 1 wires heel (GPIO32) and ball (GPIO33)
SAFE = re.compile(r"^[A-Za-z0-9._-]{1,32}$")
# T-INS-1 bench loads (docs/insole-quickstart.md). Nominal; the owner records the actual load of each object.
T_INS_1 = {"none": 0.0, "phone": 2.0, "bottle_500ml": 4.9, "bottle_1l": 9.8}


class InsoleError(ValueError):
    pass


def _int(v, path, lo, hi):
    if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
        raise InsoleError(f"{path}: must be an integer from {lo} to {hi}")


def _safe(v, path):
    if not isinstance(v, str) or not SAFE.match(v):
        raise InsoleError(f"{path}: must be 1-32 characters of A-Z a-z 0-9 . _ -")


def check_packet(p, path):
    if not isinstance(p, dict):
        raise InsoleError(f"{path}: must be an object")
    if p.get("foot") not in ("L", "R"):
        raise InsoleError(f"{path}.foot: must be 'L' or 'R'")
    _int(p.get("seq"), f"{path}.seq", 0, 2**32 - 1)
    _int(p.get("t_ms"), f"{path}.t_ms", 0, 2**32 - 1)
    _int(p.get("t_recv"), f"{path}.t_recv", 1_000_000_000_000, 9_999_999_999_999)  # epoch ms, 2001..2286
    raw, sat = p.get("raw"), p.get("sat")
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_SENSORS:
        raise InsoleError(f"{path}.raw: must be a list of 1 to {MAX_SENSORS} ADC counts")
    for i, v in enumerate(raw):
        _int(v, f"{path}.raw[{i}]", 0, ADC_MAX)
    if sat != [1 if v >= ADC_MAX else 0 for v in raw]:
        raise InsoleError(f"{path}.sat: must flag exactly the readings at ADC max ({ADC_MAX})")
    _safe(p.get("device"), f"{path}.device")
    _safe(p.get("fw_version"), f"{path}.fw_version")


def check_batch(doc):
    """Validate a relay batch; returns [(fw_version, packets sorted by t_recv)], one group per firmware version
    (a board flashed mid-batch gives two records, each with one version)."""
    if not isinstance(doc, dict):
        raise InsoleError("batch: must be an object")
    if doc.get("schema") != BATCH_SCHEMA:
        raise InsoleError(f"schema: must be {BATCH_SCHEMA!r}")
    _safe(doc.get("device"), "device")
    if doc.get("foot") not in ("L", "R"):
        raise InsoleError("foot: must be 'L' or 'R'")
    packets = doc.get("packets")
    if not isinstance(packets, list) or not 1 <= len(packets) <= MAX_PACKETS:
        raise InsoleError(f"packets: must be a list of 1 to {MAX_PACKETS} packets")
    groups = {}
    for i, p in enumerate(packets):
        check_packet(p, f"packets[{i}]")
        if (p["device"], p["foot"]) != (doc["device"], doc["foot"]):
            raise InsoleError(f"packets[{i}]: device and foot must equal the batch's")
        if len(p["raw"]) != len(packets[0]["raw"]):
            raise InsoleError(f"packets[{i}].raw: every packet needs the same number of sensors")
        groups.setdefault(p["fw_version"], []).append(
            {k: p[k] for k in ("seq", "t_ms", "t_recv", "raw", "sat")})  # device/foot/fw live on the record
    return [(fw, sorted(g, key=lambda q: (q["t_recv"], q["seq"]))) for fw, g in sorted(groups.items())]


def ms_to_dt(ms):
    return datetime.datetime.fromtimestamp(ms / 1000, tz=datetime.timezone.utc)


def check_points(points):
    """Calibration points [{"load_n", "raw", "label"}]: at least 2, loads 0..50 N, raw 0..4094 (not saturated),
    raw strictly increasing with load (3.3V -> FSR -> pin -> 10k -> GND: more force, higher reading)."""
    if not isinstance(points, list) or len(points) < 2:
        raise InsoleError("points: need at least 2 calibration points")
    for i, p in enumerate(points):
        if not isinstance(p, dict) or set(p) - {"load_n", "raw", "label"}:
            raise InsoleError(f"points[{i}]: must have load_n, raw and an optional label")
        load = p.get("load_n")
        if not isinstance(load, (int, float)) or isinstance(load, bool) or not 0 <= load <= 50:
            raise InsoleError(f"points[{i}].load_n: must be a number of newtons from 0 to 50")
        _int(p.get("raw"), f"points[{i}].raw", 0, ADC_MAX - 1)
        if "label" in p and not (isinstance(p["label"], str) and len(p["label"]) <= 32):
            raise InsoleError(f"points[{i}].label: must be text (at most 32 characters)")
    ordered = sorted(points, key=lambda p: p["load_n"])
    for a, b in zip(ordered, ordered[1:]):
        if not (b["load_n"] > a["load_n"] and b["raw"] > a["raw"]):
            raise InsoleError("points: raw must rise strictly with load (check the wiring or re-measure)")
    return ordered


def force_estimate(raw, points, device, fw_version, calibration_cid=None):
    """Force on one sensor from its calibration points, by straight lines between neighbouring points.

    Always tagged {"estimate": True, "device", "fw_version"}. value_n is None (with `flag`) when the reading is
    saturated (ADC max), outside the calibrated range (no extrapolation) or there is no calibration."""
    out = {"value_n": None, "estimate": True, "device": device, "fw_version": fw_version, "raw": raw,
           "calibration_cid": calibration_cid, "flag": None}
    if raw >= ADC_MAX:
        out["flag"] = "saturated"
        return out
    if not points:
        out["flag"] = "uncalibrated"
        return out
    ordered = sorted(points, key=lambda p: p["raw"])
    if raw < ordered[0]["raw"]:
        out["flag"] = "below_calibration"
        return out
    if raw > ordered[-1]["raw"]:
        out["flag"] = "above_calibration"
        return out
    for a, b in zip(ordered, ordered[1:]):
        if a["raw"] <= raw <= b["raw"]:
            out["value_n"] = round(a["load_n"] + (raw - a["raw"]) * (b["load_n"] - a["load_n"]) / (b["raw"] - a["raw"]), 2)
            return out
    out["value_n"] = float(ordered[0]["load_n"])  # single matching point (raw == the only point's raw)
    return out

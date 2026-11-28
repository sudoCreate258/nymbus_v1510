# SPDX-License-Identifier: AGPL-3.0-or-later
"""Samsung Health "Download personal data" CSVs -> wearable_day fields (031 Part C). Standard library only.

Export layout this reads (checked against no real export yet; see DECISIONS):
- Each CSV: line 1 is a metadata line ("com.samsung.shealth.sleep,<n>,<n>"), line 2 the header, then rows.
  Column names carry a namespace prefix ("com.samsung.health.sleep.start_time"); only the part after the
  last dot is used, so either form works. Trailing empty columns are ignored.
- Times: "YYYY-MM-DD HH:MM:SS.fff" in UTC, with the local offset in `time_offset` ("UTC-0500").
- com.samsung.shealth.sleep.*        start_time, end_time, time_offset (datauuid)
- com.samsung.health.sleep_stage.*   start_time, end_time, stage (40001 awake, 40002 light, 40003 deep,
                                     40004 REM), sleep_id (= the sleep's datauuid)
- com.samsung.shealth.step_daily_trend.*  day_time (epoch ms of the local day), count, source_type
                                     (-2 = all devices combined; used when present, else the largest count)
- resting heart rate: a column named resting_heart_rate in any file with start_time or day_time
- HRV: a file whose name contains "hrv", column rmssd (ms)
Anything missing is null. Nothing is estimated or filled in.
"""
import csv
import datetime
import io
import re

STAGES = {"40001": "awake", "40002": "light", "40003": "deep", "40004": "rem"}
_OFFSET = re.compile(r"^UTC([+-])(\d{2})(\d{2})$")


def _rows(text):
    """Rows of one export CSV as {short column name: value}, skipping the metadata line."""
    lines = text.splitlines()
    if lines and not any(c in lines[0] for c in ("start_time", "day_time", "end_time")):
        lines = lines[1:]  # the "com.samsung...,n,n" metadata line
    out = []
    for row in csv.DictReader(io.StringIO("\n".join(lines))):
        out.append({(k or "").rsplit(".", 1)[-1].strip(): (v or "").strip() for k, v in row.items() if k})
    return out


def _tz(offset):
    m = _OFFSET.match(offset or "")
    if not m:
        return datetime.timezone.utc
    sign = 1 if m.group(1) == "+" else -1
    return datetime.timezone(sign * datetime.timedelta(hours=int(m.group(2)), minutes=int(m.group(3))))


def _time(value):
    """UTC "YYYY-MM-DD HH:MM:SS[.fff]" -> aware datetime, or None."""
    if not value:
        return None
    try:
        return datetime.datetime.fromisoformat(value.replace(" ", "T")).replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        return None


def _int(value):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _num(value):
    try:
        return round(float(value), 1)
    except (TypeError, ValueError):
        return None


def _day_of(row, default_tz):
    if row.get("day_time"):
        ms = _int(row["day_time"])
        return None if ms is None else datetime.datetime.fromtimestamp(ms / 1000, datetime.timezone.utc).date()
    t = _time(row.get("start_time"))
    return None if t is None else t.astimezone(_tz(row.get("time_offset")) if row.get("time_offset") else default_tz).date()


def parse_export(files, default_tz):
    """files: {file name: CSV text}. Returns (list of WearableDay field dicts sorted by date, notes)."""
    days, notes = {}, []

    def day(d):
        return days.setdefault(d, {"date": d, "source": "samsung_health", "sleep_start": None, "sleep_end": None,
                                   "sleep_total_min": None, "stages_min": None, "resting_hr": None, "hrv_ms": None,
                                   "steps": None})

    by_prefix = lambda p: [r for name, text in files.items() if name.startswith(p) for r in _rows(text)]  # noqa: E731
    sleeps = by_prefix("com.samsung.shealth.sleep.") + by_prefix("com.samsung.health.sleep.")
    stages = by_prefix("com.samsung.health.sleep_stage.") + by_prefix("com.samsung.shealth.sleep_stage.")
    stage_rows = {}
    for s in stages:
        stage_rows.setdefault(s.get("sleep_id"), []).append(s)
    nights = {}
    for s in sleeps:
        start, end = _time(s.get("start_time")), _time(s.get("end_time"))
        if start is None or end is None or end <= start:
            continue
        local = _tz(s.get("time_offset")) if s.get("time_offset") else default_tz
        d = end.astimezone(local).date()
        if d not in nights or (end - start) > (nights[d][1] - nights[d][0]):
            nights[d] = (start, end, s.get("datauuid"))
    for d, (start, end, uuid) in nights.items():
        rec = day(d)
        rec["sleep_start"], rec["sleep_end"] = start, end
        mins = {}
        for st in stage_rows.get(uuid, []) if uuid else []:
            name, a, b = STAGES.get(st.get("stage")), _time(st.get("start_time")), _time(st.get("end_time"))
            if name and a and b and b > a:
                mins[name] = mins.get(name, 0) + round((b - a).total_seconds() / 60)
        rec["stages_min"] = mins or None
        total = round((end - start).total_seconds() / 60) - mins.get("awake", 0)
        rec["sleep_total_min"] = max(total, 0)

    steps = {}
    for r in by_prefix("com.samsung.shealth.step_daily_trend.") + by_prefix("com.samsung.health.step_daily_trend."):
        d, n = _day_of(r, default_tz), _int(r.get("count"))
        if d is None or n is None:
            continue
        combined = r.get("source_type") == "-2"
        best = steps.get(d)
        if best is None or (combined and not best[0]) or (combined == best[0] and n > best[1]):
            steps[d] = (combined, n)
    for d, (_, n) in steps.items():
        day(d)["steps"] = n

    for name, text in files.items():
        for r in _rows(text):
            if r.get("resting_heart_rate"):
                d, v = _day_of(r, default_tz), _int(r["resting_heart_rate"])
                if d is not None and v is not None:
                    day(d)["resting_hr"] = v
            if "hrv" in name.lower() and r.get("rmssd"):
                d, v = _day_of(r, default_tz), _num(r["rmssd"])
                if d is not None and v is not None:
                    day(d)["hrv_ms"] = v
    if not any(d["resting_hr"] for d in days.values()):
        notes.append("no resting heart rate column in this export; resting_hr stays empty")
    if not any(d["hrv_ms"] for d in days.values()):
        notes.append("no HRV (rmssd) file in this export; hrv_ms stays empty")
    return [days[d] for d in sorted(days)], notes

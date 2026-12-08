# SPDX-License-Identifier: AGPL-3.0-or-later
"""The read-only tools of the Nymbus MCP server, as plain functions over an Export (store.py).

Every tool returns a JSON-able dict with "status": ok | no_data | no_export | invalid. Nothing is filled in:
a value nobody measured is null. dtom values come from a pose model on the owner's cameras: they are estimates,
and their keys end in "_est". No raw capture content, video or frames ever leave a tool: outputs are built from
named aggregate fields only, and scrub() removes anything media-like as a last guard.
Plain Python, no Django imports.
"""
import datetime
import statistics

from twin_metrics.dtom import GAP_REASONS, LOAD_THRESHOLD_PCT, REGIONS, summarize_day

from .store import ExportError, parse_time

ESTIMATE_NOTE = ("Fields ending in _est are estimates from dtom's pose model on the owner's cameras, not "
                 "measurements. Not a medical assessment.")
CHESS_EMPTY = ("No chess data yet. Import games with `python manage.py import_chess_games --file <export.json>`, "
               "then refresh the export this server reads.")
SMALL_SAMPLE_N = 10
MAX_WINDOW_DAYS, MAX_WEEKS, MAX_GAMES = 366, 104, 100
MEDIA_KEYS = {"image", "images", "video", "frame", "frames_b64", "frame_data", "jpeg", "png", "webm", "snapshot",
              "thumbnail", "blob"}
MAX_TEXT = 500


# --- helpers -------------------------------------------------------------------------------------------------------

class Invalid(ValueError):
    pass


def _r(v, nd=1):
    return None if v is None else round(v, nd)


def _rd(d, nd=1):
    return {k: _r(v, nd) for k, v in d.items()}


def _mean(values):
    values = [v for v in values if isinstance(v, (int, float)) and not isinstance(v, bool)]
    return sum(values) / len(values) if values else None


def _days(window, default=None):
    """A window in days from an int or '14', '14d', '4w'. 1..366."""
    if window is None or window == "":
        if default is None:
            raise Invalid("window is required (days, e.g. 14 or '14d' or '4w')")
        window = default
    if isinstance(window, bool):
        raise Invalid("window must be a number of days")
    if isinstance(window, (int, float)):
        days = int(window)
    else:
        text = str(window).strip().lower()
        try:
            days = int(text[:-1]) * 7 if text.endswith("w") else int(text[:-1] if text.endswith("d") else text)
        except ValueError:
            raise Invalid(f"window {window!r}: use days, e.g. 14, '14d' or '4w'") from None
    if not 1 <= days <= MAX_WINDOW_DAYS:
        raise Invalid(f"window must be 1 to {MAX_WINDOW_DAYS} days")
    return days


def _window(ex, days):
    end = ex.anchor_date()
    return end - datetime.timedelta(days=days - 1), end


def _envelope(ex, **body):
    out = {"status": "ok", "source": ex.source, "export_date": ex.anchor_date().isoformat()}
    out.update(body)
    return out


def scrub(obj):
    """Last guard: drop media-like keys and data: URLs, cap long strings."""
    if isinstance(obj, dict):
        return {k: scrub(v) for k, v in obj.items() if str(k).lower() not in MEDIA_KEYS}
    if isinstance(obj, (list, tuple)):
        return [scrub(v) for v in obj]
    if isinstance(obj, str):
        if obj.lstrip().lower().startswith("data:"):
            return "[removed: embedded media]"
        return obj if len(obj) <= MAX_TEXT else obj[:MAX_TEXT] + "…"
    return obj


def run(tool, ex, *args, **kwargs):
    """Call a tool with the loaded export (or None), turning bad input into status 'invalid'."""
    if ex is None:
        return {"status": "no_export",
                "message": "No export to read yet. Put a nymbus-jsonl export at data/mcp/scratch.jsonl (default) "
                           "or data/mcp/main.jsonl (NYMBUS_MCP_SOURCE=main): "
                           "`python manage.py export_my_data --out data/mcp/main.jsonl`."}
    try:
        return scrub(tool(ex, *args, **kwargs))
    except (Invalid, ExportError) as exc:
        return {"status": "invalid", "message": str(exc)}


# --- dtom ----------------------------------------------------------------------------------------------------------

def _minutes(ex):
    out = []
    for f in ex.kind("twin_minute"):
        doc = f.get("data")
        if isinstance(doc, dict) and doc.get("t_start"):
            out.append(doc)
    return sorted(out, key=lambda m: m["t_start"])


def _versions_note(minutes):
    versions = sorted({str(m.get("version")) for m in minutes})
    note = None
    if len(versions) > 1:
        note = ("These minutes span several dtom minute versions; a value's meaning can differ between versions, "
                "so compare within one version.")
    return versions, note


def _summary_est(s):
    return {
        "sitting_min_est": _r(s["sitting_min"]),
        "load_avg_pct_est": _rd(s["load_avg"]),
        "load_max_pct_est": _rd(s["load_max"]),
        "minutes_above_threshold_est": s["minutes_above"],
        "fatigue_max_est": _rd(s["fatigue_max"]),
        "blinks_per_min_est": _r(s["blinks_per_min"]),
        "screen_pct_est": _r(s["screen_pct"]),
    }


def latest_minute_date(ex):
    """The most recent local date with at least one measured (non-gap) minute, or None."""
    days = [ex.local_date(m["t_start"]) for m in _minutes(ex) if m.get("gap_reason") not in GAP_REASONS]
    return max(days) if days else None


def session_summary(ex, date):
    all_minutes = _minutes(ex)
    if str(date).strip().lower() == "latest":
        day = latest_minute_date(ex)
        if day is None:
            return {"status": "no_data", "date": "latest", "message": "No measured dtom minutes yet."}
    else:
        try:
            day = datetime.date.fromisoformat(str(date).strip())
        except ValueError:
            raise Invalid(f"date {date!r}: use YYYY-MM-DD or 'latest'") from None
    minutes = [m for m in all_minutes if ex.local_date(m["t_start"]) == day]
    if not minutes:
        dates = sorted({ex.local_date(m["t_start"]) for m in all_minutes})
        return {"status": "no_data", "date": day.isoformat(),
                "message": f"No dtom minutes on {day.isoformat()}.",
                "minutes_from": dates[0].isoformat() if dates else None,
                "minutes_to": dates[-1].isoformat() if dates else None}
    s = summarize_day(minutes)
    measured = [m for m in minutes if m.get("gap_reason") not in GAP_REASONS]
    versions, note = _versions_note(minutes)
    return _envelope(
        ex, date=day.isoformat(), timezone=str(ex.tz), minutes=s["minutes"], gap_minutes=s["gap_minutes"],
        first_minute=_hhmm(ex, minutes[0]["t_start"]), last_minute=_hhmm(ex, minutes[-1]["t_end"]),
        no_detection_minutes=sum(1 for m in measured if m.get("gap_reason") == "no_detection"),
        threshold_pct=s["threshold_pct"], **_summary_est(s), minute_versions=versions, version_note=note,
        estimate_note=ESTIMATE_NOTE)


def _hhmm(ex, value):
    return parse_time(value).astimezone(ex.tz).strftime("%H:%M")


def _flat_rom(rom, prefix=""):
    out = {}
    for name, v in (rom or {}).items():
        key = f"{prefix}{name}"
        if isinstance(v, dict):
            out.update(_flat_rom(v, key + "."))
        elif isinstance(v, (int, float)) and not isinstance(v, bool):
            out[key] = float(v)
        else:
            out.setdefault(key, None)
    return out


def _monday(day):
    return day - datetime.timedelta(days=day.weekday())


def rom_trend(ex, joint, weeks=8):
    try:
        weeks = int(weeks)
    except (TypeError, ValueError):
        raise Invalid("weeks must be a whole number") from None
    if not 1 <= weeks <= MAX_WEEKS:
        raise Invalid(f"weeks must be 1 to {MAX_WEEKS}")
    captures = []
    for f in ex.kind("twin_capture"):
        raw = f.get("raw") if isinstance(f.get("raw"), dict) else {}
        rom = (raw.get("body_model") or {}).get("range_of_motion_deg") if isinstance(raw.get("body_model"), dict) else None
        if isinstance(rom, dict) and f.get("exported_at"):
            captures.append((ex.local_date(f["exported_at"]), _flat_rom(rom)))
    joints = sorted({k for _, rom in captures for k in rom})
    if not captures:
        return {"status": "no_data", "message": "No dtom capture with a range-of-motion body model yet.",
                "joints": []}
    joint = str(joint or "").strip()
    if joint not in joints:
        raise Invalid(f"unknown joint {joint!r}; available: {', '.join(joints)}")
    last_monday = _monday(ex.anchor_date())
    rows = []
    for i in range(weeks - 1, -1, -1):
        start = last_monday - datetime.timedelta(weeks=i)
        values = [rom[joint] for day, rom in captures
                  if start <= day < start + datetime.timedelta(days=7) and rom.get(joint) is not None]
        rows.append({"week": start.isoformat(), "captures": len(values), "mean_deg_est": _r(_mean(values)),
                     "min_deg_est": _r(min(values)) if values else None,
                     "max_deg_est": _r(max(values)) if values else None})
    filled = [r["mean_deg_est"] for r in rows if r["mean_deg_est"] is not None]
    return _envelope(
        ex, joint=joint, weeks=rows, weeks_with_data=len(filled),
        change_deg_est=_r(filled[-1] - filled[0]) if len(filled) >= 2 else None,
        source_note="Range of motion from each dtom capture's body model (one value per capture export), "
                    "grouped by ISO week (Monday start). Minutes carry no range of motion.",
        estimate_note=ESTIMATE_NOTE)


SIDES = {"L": ("l ", "left ", "left_"), "R": ("r ", "right ", "right_")}
LOAD_REGIONS = {"shoulder": ("shL", "shR")}  # minutes carry left/right load for the shoulders only


def _side_ranges(rom, joint):
    """{"L": deg, "R": deg} range of motion for a joint name ('shoulder', 'elbow'...) from one capture's body
    model. The page stores "L shoulder": {"min", "max"} (range = max - min); a plain number is taken as the range."""
    out = {}
    for side, prefixes in SIDES.items():
        for name, v in (rom or {}).items():
            low = str(name).strip().lower()
            if not any(low == p + joint for p in prefixes):
                continue
            if isinstance(v, dict) and all(isinstance(v.get(k), (int, float)) and not isinstance(v.get(k), bool)
                                           for k in ("min", "max")):
                out[side] = float(v["max"] - v["min"])
            elif isinstance(v, (int, float)) and not isinstance(v, bool):
                out[side] = float(v)
    return out


def _sided_joints(ex):
    names = set()
    for f in ex.kind("twin_capture"):
        rom = ((f.get("raw") or {}).get("body_model") or {}).get("range_of_motion_deg") if isinstance(f.get("raw"), dict) else None
        for name in (rom or {}) if isinstance(rom, dict) else ():
            low = str(name).strip().lower()
            for prefixes in SIDES.values():
                for p in prefixes:
                    if low.startswith(p):
                        names.add(low[len(p):])
    return names


def asymmetry(ex, joint, weeks=8):
    """Left vs right per ISO week for one joint: range of motion when captures have it, else shoulder load."""
    try:
        weeks = int(weeks)
    except (TypeError, ValueError):
        raise Invalid("weeks must be a whole number") from None
    if not 1 <= weeks <= MAX_WEEKS:
        raise Invalid(f"weeks must be 1 to {MAX_WEEKS}")
    joint = str(joint or "").strip().lower()
    known = sorted(_sided_joints(ex) | set(LOAD_REGIONS))
    if joint not in known:
        raise Invalid(f"unknown joint {joint!r}; left/right joints: {', '.join(known)}")
    last_monday = _monday(ex.anchor_date())
    starts = [last_monday - datetime.timedelta(weeks=i) for i in range(weeks - 1, -1, -1)]
    first = starts[0]

    def week_of(day):
        return _monday(day) if first <= day <= last_monday + datetime.timedelta(days=6) else None

    rom_rows = {s: {"L": [], "R": []} for s in starts}
    for f in ex.kind("twin_capture"):
        raw = f.get("raw") if isinstance(f.get("raw"), dict) else {}
        rom = (raw.get("body_model") or {}).get("range_of_motion_deg") if isinstance(raw.get("body_model"), dict) else None
        if not isinstance(rom, dict) or not f.get("exported_at"):
            continue
        w = week_of(ex.local_date(f["exported_at"]))
        if w is not None:
            for side, deg in _side_ranges(rom, joint).items():
                rom_rows[w][side].append(deg)
    use_rom = any(r["L"] and r["R"] for r in rom_rows.values())

    if use_rom:
        basis, unit, values = "rom", "deg", rom_rows
        source_note = ("Range of motion (max - min, degrees) from each dtom capture's body model, left vs right, "
                       "grouped by ISO week (Monday start).")
    elif joint in LOAD_REGIONS:
        left, right = LOAD_REGIONS[joint]
        values = {s: {"L": [], "R": []} for s in starts}
        for m in _minutes(ex):
            if m.get("gap_reason") in GAP_REASONS:
                continue
            w = week_of(ex.local_date(m["t_start"]))
            loads = m.get("load_pct_avg") or {}
            if w is not None:
                for side, region in (("L", left), ("R", right)):
                    v = loads.get(region)
                    if isinstance(v, (int, float)) and not isinstance(v, bool):
                        values[w][side].append(float(v))
        if not any(v["L"] or v["R"] for v in values.values()):
            return {"status": "no_data", "joint": joint,
                    "message": f"No left/right range of motion for {joint} and no measured minutes with "
                               f"{left}/{right} load in the last {weeks} week(s)."}
        basis, unit = "load", "pct"
        source_note = (f"No left/right range of motion for {joint} in these weeks, so this compares load instead: "
                       f"mean of the minutes' load_pct_avg {left} vs {right} (measured minutes only), per ISO week.")
    else:
        return {"status": "no_data", "joint": joint,
                "message": f"No left/right range of motion for {joint} in the last {weeks} week(s), and minutes "
                           "carry left/right load for the shoulders only."}

    rows = []
    for s in starts:
        lv, rv = _mean(values[s]["L"]), _mean(values[s]["R"])
        both = lv is not None and rv is not None
        bigger = max(abs(lv), abs(rv)) if both else None
        rows.append({"week": s.isoformat(), "n_left": len(values[s]["L"]), "n_right": len(values[s]["R"]),
                     f"left_{unit}_est": _r(lv), f"right_{unit}_est": _r(rv),
                     f"diff_right_minus_left_{unit}_est": _r(rv - lv) if both else None,
                     "asymmetry_pct_est": _r(100 * abs(rv - lv) / bigger) if both and bigger else (0.0 if both else None)})
    filled = [r for r in rows if r["asymmetry_pct_est"] is not None]
    return _envelope(
        ex, joint=joint, basis=basis, basis_label={"rom": "range of motion", "load": "load"}[basis],
        weeks=rows, weeks_with_both_sides=len(filled),
        larger_side_latest=None if not filled else (
            "equal" if filled[-1][f"diff_right_minus_left_{unit}_est"] == 0
            else "right" if filled[-1][f"diff_right_minus_left_{unit}_est"] > 0 else "left"),
        source_note=source_note,
        note="asymmetry_pct = |right - left| / larger side x 100. Small differences are within camera noise.",
        estimate_note=ESTIMATE_NOTE)


def overuse_hotspots(ex, window=7):
    days = _days(window, default=7)
    start, end = _window(ex, days)
    minutes = [m for m in _minutes(ex)
               if m.get("gap_reason") not in GAP_REASONS and start <= ex.local_date(m["t_start"]) <= end]
    if not minutes:
        return {"status": "no_data", "message": f"No measured dtom minutes from {start} to {end}.",
                "from": start.isoformat(), "to": end.isoformat()}
    regions, by_hour = [], {}
    for region in REGIONS:
        loads = [((m.get("load_pct_avg") or {}).get(region), m) for m in minutes]
        measured = [(v, m) for v, m in loads if isinstance(v, (int, float)) and not isinstance(v, bool)]
        above = [m for v, m in measured if v > LOAD_THRESHOLD_PCT]
        longest = run = 0
        prev_end = None
        for v, m in measured:
            hot = v > LOAD_THRESHOLD_PCT
            follows = prev_end is not None and abs((parse_time(m["t_start"]) - prev_end).total_seconds()) <= 5
            run = run + 1 if hot and follows and run else (1 if hot else 0)
            longest = max(longest, run)
            prev_end = parse_time(m["t_end"]) if m.get("t_end") else None
        for m in above:
            hour = _hhmm(ex, m["t_start"])[:2]
            by_hour[hour] = by_hour.get(hour, 0) + 1
        peaks = [(m.get("load_pct_max") or {}).get(region) for m in minutes]
        fatigue = [(m.get("fatigue_max") or {}).get(region) for m in minutes]
        regions.append({
            "region": region, "measured_minutes": len(measured), "minutes_above_threshold_est": len(above),
            "share_above_pct_est": _r(100 * len(above) / len(measured)) if measured else None,
            "longest_streak_min_est": longest, "load_avg_pct_est": _r(_mean([v for v, _ in measured])),
            "load_peak_pct_est": _r(max([p for p in peaks if isinstance(p, (int, float))], default=None)),
            "fatigue_max_est": _r(max([p for p in fatigue if isinstance(p, (int, float))], default=None)),
        })
    regions.sort(key=lambda r: (-r["minutes_above_threshold_est"], r["region"]))
    hours = sorted(by_hour.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
    versions, note = _versions_note(minutes)
    same_pos = [m.get("same_position_max_min") for m in minutes]
    return _envelope(
        ex, **{"from": start.isoformat(), "to": end.isoformat()}, measured_minutes=len(minutes),
        threshold_pct=LOAD_THRESHOLD_PCT, regions=regions,
        top_hours_est=[{"hour": f"{h}:00", "minutes_above_threshold": n} for h, n in hours],
        same_position_max_min_est=_r(max([v for v in same_pos if isinstance(v, (int, float))], default=None)),
        minute_versions=versions, version_note=note, estimate_note=ESTIMATE_NOTE)


# --- chess ---------------------------------------------------------------------------------------------------------

def _games(ex):
    return list(ex.kind("chess_game"))


def _no_chess():
    return {"status": "no_data", "message": CHESS_EMPTY}


COLORS = {"w": "white", "b": "black"}


def recent_games(ex, n=10):
    try:
        n = int(n)
    except (TypeError, ValueError):
        raise Invalid("n must be a whole number") from None
    if not 1 <= n <= MAX_GAMES:
        raise Invalid(f"n must be 1 to {MAX_GAMES}")
    games = _games(ex)
    if not games:
        return _no_chess()
    dated = sorted((g for g in games if g.get("played_on")), key=lambda g: (g["played_on"], g.get("game_id") or ""),
                   reverse=True)
    undated = sorted((g for g in games if not g.get("played_on")), key=lambda g: g.get("game_id") or "")
    rows = [{
        "game_id": g.get("game_id"), "played_on": g.get("played_on"), "color": COLORS.get(g.get("user_color")),
        "result": g.get("result"), "time_control": g.get("time_control"), "opening": g.get("opening"),
        "plies": g.get("plies"), "termination": g.get("termination"),
        "user_costly_blunders": g.get("user_costly_blunders"), "opp_costly_blunders": g.get("opp_costly_blunders"),
        "first_user_costly_blunder_move": g.get("first_user_costly_blunder_move"),
    } for g in (dated + undated)[:n]]
    return _envelope(ex, games=rows, total_games=len(games), undated_games=len(undated),
                     note="Newest dated games first, undated after. Blunder counts come from the Twin Coach export.")


def opening_stats(ex):
    games = _games(ex)
    if not games:
        return _no_chess()
    groups = {}
    for g in games:
        groups.setdefault(g.get("opening") or "(unknown)", []).append(g)
    rows = []
    for opening, gs in groups.items():
        res = [g.get("result") for g in gs]
        w, d, lo = res.count("win"), res.count("draw"), res.count("loss")
        decided = w + d + lo
        rows.append({"opening": opening, "games": len(gs), "wins": w, "draws": d, "losses": lo,
                     "unknown_result": len(gs) - decided,
                     "as_white": sum(1 for g in gs if g.get("user_color") == "w"),
                     "as_black": sum(1 for g in gs if g.get("user_color") == "b"),
                     "score_pct": _r(100 * (w + 0.5 * d) / decided) if decided else None,
                     "costly_blunders_per_game": _r(_mean([g.get("user_costly_blunders") for g in gs]), 2),
                     "small_sample": len(gs) < 5})
    rows.sort(key=lambda r: (-r["games"], r["opening"]))
    return _envelope(ex, openings=rows, total_games=len(games),
                     note="score_pct = (wins + draws/2) / decided games. small_sample: fewer than 5 games.")


PHASES = (("opening (moves 1-10)", 1, 10), ("middlegame (moves 11-30)", 11, 30), ("endgame (move 31+)", 31, 10**6))


def blunder_profile(ex, window=30):
    days = _days(window, default=30)
    games = _games(ex)
    if not games:
        return _no_chess()
    start, end = _window(ex, days)
    gs = [g for g in games if g.get("played_on") and start <= datetime.date.fromisoformat(g["played_on"]) <= end]
    if not gs:
        latest = max((g["played_on"] for g in games if g.get("played_on")), default=None)
        return {"status": "no_data", "message": f"No dated chess games from {start} to {end}.",
                "latest_game": latest, "undated_games": sum(1 for g in games if not g.get("played_on"))}
    known = [g for g in gs if g.get("user_costly_blunders") is not None]
    blundered = [g for g in known if g["user_costly_blunders"] > 0]
    clean = [g for g in known if g["user_costly_blunders"] == 0]
    firsts = [g.get("first_user_costly_blunder_move") for g in gs if g.get("first_user_costly_blunder_move")]

    def win_rate(group):
        decided = [g for g in group if g.get("result") in ("win", "draw", "loss")]
        return _r(100 * sum(1 for g in decided if g["result"] == "win") / len(decided)) if decided else None

    return _envelope(
        ex, **{"from": start.isoformat(), "to": end.isoformat()}, games=len(gs), games_with_blunder_data=len(known),
        costly_blunders_per_game=_r(_mean([g["user_costly_blunders"] for g in known]), 2),
        games_with_costly_blunder_pct=_r(100 * len(blundered) / len(known)) if known else None,
        opp_costly_blunders_per_game=_r(_mean([g.get("opp_costly_blunders") for g in gs]), 2),
        first_blunder_move_mean=_r(_mean(firsts)),
        first_blunder_phase={name: sum(1 for m in firsts if lo <= m <= hi) for name, lo, hi in PHASES},
        win_rate_pct_with_costly_blunder=win_rate(blundered), win_rate_pct_without=win_rate(clean),
        small_sample=len(gs) < SMALL_SAMPLE_N,
        note="Blunders as counted by the Twin Coach export. Phase buckets by move number are a rough heuristic.")


# --- twin ----------------------------------------------------------------------------------------------------------

def _dtom_daily(ex):
    days = {}
    for m in _minutes(ex):
        days.setdefault(ex.local_date(m["t_start"]), []).append(m)
    return {d: summarize_day(ms) for d, ms in days.items()}


def _chess_daily(ex):
    days = {}
    for g in _games(ex):
        if g.get("played_on"):
            days.setdefault(datetime.date.fromisoformat(g["played_on"]), []).append(g)
    return days


def _metric_series(ex, name):
    """{date: value} for a metric name, and whether it is an estimate."""
    parts = name.split(".")
    if parts[0] == "dtom":
        daily = _dtom_daily(ex)
        if len(parts) == 2 and parts[1] in ("sitting_min", "blinks_per_min", "screen_pct"):
            return {d: s[parts[1]] for d, s in daily.items()}, True
        keys = {"load_avg": "load_avg", "load_max": "load_max", "fatigue_max": "fatigue_max",
                "minutes_above": "minutes_above"}
        if len(parts) == 3 and parts[1] in keys and parts[2] in REGIONS:
            return {d: s[keys[parts[1]]][parts[2]] for d, s in daily.items() if s["minutes"]}, True
    if parts[0] == "chess" and len(parts) == 2:
        daily = _chess_daily(ex)
        if parts[1] == "games":
            return {d: len(gs) for d, gs in daily.items()}, False
        if parts[1] == "win_rate":
            out = {}
            for d, gs in daily.items():
                decided = [g for g in gs if g.get("result") in ("win", "draw", "loss")]
                out[d] = 100 * sum(1 for g in decided if g["result"] == "win") / len(decided) if decided else None
            return out, False
        if parts[1] == "costly_blunders_per_game":
            return {d: _mean([g.get("user_costly_blunders") for g in gs]) for d, gs in daily.items()}, False
        if parts[1] == "first_blunder_move":
            return {d: _mean([g.get("first_user_costly_blunder_move") for g in gs]) for d, gs in daily.items()}, False
    if name == "sleep.score":
        out = {}
        for f in ex.kind("daily_snapshot"):  # creation order: a later snapshot for the same day wins
            if f.get("date") and f.get("sleep_score") is not None:
                out[datetime.date.fromisoformat(f["date"])] = f["sleep_score"]
        return out, False
    raise Invalid(f"unknown metric {name!r}; available: {', '.join(METRICS)}")


METRICS = (["dtom.sitting_min", "dtom.blinks_per_min", "dtom.screen_pct"]
           + [f"dtom.{k}.{r}" for k in ("load_avg", "load_max", "fatigue_max", "minutes_above") for r in REGIONS]
           + ["chess.games", "chess.win_rate", "chess.costly_blunders_per_game", "chess.first_blunder_move",
              "sleep.score"])


def correlate(ex, metric_a, metric_b, window=30):
    days = _days(window, default=30)
    a, a_est = _metric_series(ex, str(metric_a).strip())
    b, b_est = _metric_series(ex, str(metric_b).strip())
    start, end = _window(ex, days)
    pairs = [(a[d], b[d]) for d in sorted(set(a) & set(b))
             if start <= d <= end and isinstance(a[d], (int, float)) and isinstance(b[d], (int, float))]
    n = len(pairs)
    r, message = None, None
    if n < 3:
        message = f"Only {n} day(s) have both metrics; at least 3 are needed for a correlation."
    else:
        try:
            r = statistics.correlation([p[0] for p in pairs], [p[1] for p in pairs])
        except statistics.StatisticsError:
            message = "One of the metrics is constant over these days, so the correlation is undefined."
    warning = None
    if n < SMALL_SAMPLE_N:
        warning = (f"Small sample: {n} paired day(s) (fewer than {SMALL_SAMPLE_N}). Treat r as anecdotal, "
                   "not a trend.")
    return _envelope(
        ex, metric_a=metric_a, metric_b=metric_b, **{"from": start.isoformat(), "to": end.isoformat()},
        method="Pearson r over days where both metrics have a value (local dates)", n=n,
        pearson_r=_r(r, 3), small_sample=n < SMALL_SAMPLE_N, warning=warning, message=message,
        estimates=[m for m, est in ((metric_a, a_est), (metric_b, b_est)) if est],
        note="Correlation is not causation." + (" " + ESTIMATE_NOTE if a_est or b_est else ""))

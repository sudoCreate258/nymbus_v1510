# SPDX-License-Identifier: AGPL-3.0-or-later
"""Region insights v0 (028 Part C): the owner's own baseline per body region and activity, and a day compared to it.
Plain Python, no Django imports.

- A minute counts only if dtom measured it: gap records (minute v5 gap_reason hidden / stopped / no_detection) do not.
- Versions (owner, 3 Dec 2026; field table in .planner/dtom-minute-versions.md): the load regions (neck, back,
  shoulders: load_pct_avg, meaning unchanged since v3) use v3-v5 minutes; the seated-time / lower-body regions (hip
  flexors, calves, lumbar) and any fatigue comparison use v5 only. Other minutes are counted, never mixed in.
- Until BASELINE_DAYS earlier days with measured minutes exist for a region's versions, that region says
  "baseline forming: N of 3 days" and compares nothing.
- The flag rule is the one written in draft 028 (median + 2 spreads for 10+ minutes in a row). Its numbers are
  NOT tuned: synthetic data cannot tune them. They live here, in one place, to be set on real data later.
- Wording: "hypothesis", evidence counts, no diagnosis.
"""
import datetime
import statistics

BASELINE_DAYS = 3        # days of the owner's own data before anything is compared (owner, 3 Dec 2026)
WINDOW_DAYS = 28         # baseline looks back this far
# draft 028 rule, untuned placeholders:
SPREADS = 2              # above baseline = above median + SPREADS x spread (MAD)
RUN_MIN = 10             # ... for at least RUN_MIN measured minutes in a row
GAP_REASONS = ("hidden", "stopped", "no_detection")
# which minute versions may be compared with each other, per group of regions (owner, 3 Dec 2026)
VERSION_GROUPS = {"load": ("v3", "v4", "v5"), "seated": ("v5",)}
FATIGUE_VERSIONS = ("v5",)  # for a fatigue_max comparison (none in v0)

# region -> how one minute is read (None = not measured that minute)
REGIONS = {
    "neck": ("load", "neck"),
    "back": ("load", "back"),
    "shoulders": ("load_max2", ("shL", "shR")),
    "hip_flexors": ("lower", "hip_flexor_pct"),
    "calves": ("lower", "legs_still_pct"),
    "lumbar": ("lower", "rounded_s"),
}
REGION_GROUP = {"neck": "load", "back": "load", "shoulders": "load",
                "hip_flexors": "seated", "calves": "seated", "lumbar": "seated"}
REGION_LABELS = {"neck": "Neck", "back": "Low back load", "shoulders": "Shoulders", "hip_flexors": "Hip flexors",
                 "calves": "Calves (legs still)", "lumbar": "Lumbar (rounded, s/min)"}
RELIEF_REGIONS = {"neck": ("neck",), "back": ("back",), "shoulders": ("shL", "shR")}  # dtom relief event regions


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def region_value(doc, region):
    kind, key = REGIONS[region]
    if kind == "load":
        return _num((doc.get("load_pct_avg") or {}).get(key))
    if kind == "load_max2":
        vals = [_num((doc.get("load_pct_avg") or {}).get(k)) for k in key]
        vals = [v for v in vals if v is not None]
        return max(vals) if vals else None
    return _num((doc.get("lower_body") or {}).get(key))


def measured(doc):
    return doc.get("gap_reason") not in GAP_REASONS


def activity(doc):
    return doc.get("activity") or "unknown"


def _spread(values, med):
    return statistics.median(abs(v - med) for v in values) if values else None


def _day(doc, tz):
    t = datetime.datetime.fromisoformat(doc["t_start"].replace("Z", "+00:00"))
    return t.astimezone(tz).date()


def baseline(docs, tz):
    """{(region, activity): {"median", "spread", "minutes", "days"}} from measured minutes."""
    cells = {}
    for d in docs:
        day = _day(d, tz)
        for r in REGIONS:
            v = region_value(d, r)
            if v is None:
                continue
            c = cells.setdefault((r, activity(d)), {"values": [], "days": set()})
            c["values"].append(v)
            c["days"].add(day)
    out = {}
    for key, c in cells.items():
        med = statistics.median(c["values"])
        out[key] = {"median": med, "spread": _spread(c["values"], med), "minutes": len(c["values"]),
                    "days": len(c["days"])}
    return out


def _runs_above(values, limit):
    """Lengths of runs of consecutive minutes above limit (None breaks a run)."""
    runs, cur = [], 0
    for v in values:
        if v is not None and v > limit:
            cur += 1
        else:
            if cur:
                runs.append(cur)
            cur = 0
    if cur:
        runs.append(cur)
    return runs


def _relief_count(docs, region):
    names = RELIEF_REGIONS.get(region, ())
    return sum(1 for d in docs for e in (d.get("relief") or []) if isinstance(e, dict) and e.get("region") in names)


def insights(all_docs, day, tz):
    """Compare `day` with the owner's earlier days (up to WINDOW_DAYS back). all_docs: minute documents as stored."""
    docs = [d for d in all_docs if measured(d)]
    first = day - datetime.timedelta(days=WINDOW_DAYS)
    groups = {}
    for g, versions in VERSION_GROUPS.items():
        same = [d for d in docs if (d.get("version") or "v0") in versions]
        before = [d for d in same if first <= _day(d, tz) < day]
        groups[g] = {"versions": versions, "before": before, "today": [d for d in same if _day(d, tz) == day],
                     "days": len({_day(d, tz) for d in before})}
    usable = {(d.get("version") or "v0") for d in docs} & {v for vs in VERSION_GROUPS.values() for v in vs}
    state = {"groups": {g: {"versions": "–".join([v["versions"][0], v["versions"][-1]]) if len(v["versions"]) > 1
                            else v["versions"][0], "baseline_days": v["days"], "forming": v["days"] < BASELINE_DAYS}
                        for g, v in groups.items()},
             "needed_days": BASELINE_DAYS, "other_version_minutes": sum(1 for d in docs if (d.get("version") or "v0")
                                                                       not in usable),
             "gap_minutes": len(all_docs) - len(docs),
             "rule": {"spreads": SPREADS, "run_min": RUN_MIN, "tuned": False}}
    state["baseline_days"] = groups["load"]["days"]
    state["forming"] = all(g["forming"] for g in state["groups"].values())
    rows = []
    for region in REGIONS:
        G = groups[REGION_GROUP[region]]
        if G["days"] < BASELINE_DAYS:
            continue
        base = baseline(G["before"], tz)
        today = G["today"]
        for act in sorted({activity(d) for d in today}):
            b = base.get((region, act))
            vals = [region_value(d, region) for d in today if activity(d) == act]
            seen = [v for v in vals if v is not None]
            if not seen:
                continue
            row = {"region": region, "label": REGION_LABELS[region], "activity": act, "versions": state["groups"][
                REGION_GROUP[region]]["versions"], "today_median": statistics.median(seen), "today_minutes": len(seen),
                   "baseline": b, "flag": None}
            if b and b["days"] >= BASELINE_DAYS and b["spread"] is not None:
                limit = b["median"] + SPREADS * b["spread"]
                runs = _runs_above(vals, limit)
                above = sum(runs)
                row.update(limit=limit, minutes_above=above, longest_run=max(runs, default=0))
                if runs and max(runs) >= RUN_MIN:
                    row["flag"] = {"label": "hypothesis", "text": (
                        f"{REGION_LABELS[region]} ({act}) was above your own usual level for {max(runs)} minutes in a row"),
                        "evidence": {"minutes_above": above, "baseline_minutes": b["minutes"],
                                     "baseline_days": b["days"], "relief_events_today": _relief_count(today, region)}}
            else:
                row["note"] = "no baseline for this region and activity yet"
            rows.append(row)
    return {**state, "rows": rows}

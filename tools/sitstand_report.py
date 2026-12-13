# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sit/stand validation (bug 12): dtom's per-minute posture against the owner's ground-truth taps.

Usage:  python -m tools.sitstand_report <export.jsonl> [--date YYYY-MM-DD] [--window 2] [--hold-max 120] [--json]

Reads one "my data" export (nymbus-jsonl, `manage.py export_my_data`): twin_minute records (dtom) and
ground_truth_event records (the Sit / Stand / Stop taps on the dtom page). Plain Python, no Django, no database.

Truth: a "sit" or "stand" tap holds until the next tap (any label), or at most --hold-max minutes (a forgotten
Stop). "off" (Stop) ends labelling.
Per minute: the truth is the label with most seconds in that minute, if taps cover at least 30 s of it; minutes
covered less are not scored. dtom's label is "sit" if posture.sitting_s > standing_s, "stand" if the reverse,
otherwise "none" (gap minute, nobody seen, or a tie).
Agreement = minutes where dtom's label equals the truth / all scored minutes. A "none" minute counts against
dtom. PASS needs agreement >= 90 % over at least --min-minutes scored minutes.
Transitions: each sit->stand or stand->sit tap (no Stop in between) is "missed" when none of the minute holding
the tap and the next --window minutes has dtom's label equal to the new position.

dtom values are camera estimates; the ground truth is the owner's own labelling. Prints no raw readings beyond
the per-transition timestamps and labels.
"""
import argparse
import datetime
import json
import sys
from pathlib import Path

from modules.mcp.store import ExportError, parse_lines, parse_time

PASS_AGREEMENT = 0.90
MIN_COVER_S = 30
LABELS = ("sit", "stand")
GAP_REASONS = ("hidden", "stopped", "no_detection")


def truth_segments(events, hold_max_min=120):
    """[(start, end, label)] from taps sorted by time; only sit/stand segments."""
    taps = sorted((parse_time(e["at"]), e["label"]) for e in events if e.get("label") in (*LABELS, "off"))
    cap = datetime.timedelta(minutes=hold_max_min)
    out = []
    for i, (at, label) in enumerate(taps):
        if label == "off":
            continue
        end = at + cap
        if i + 1 < len(taps):
            end = min(end, taps[i + 1][0])
        if end > at:
            out.append((at, end, label))
    return out


def dtom_label(doc):
    if doc.get("gap_reason") in GAP_REASONS:
        return "none"
    posture = doc.get("posture") if isinstance(doc.get("posture"), dict) else {}
    sit, stand = posture.get("sitting_s") or 0, posture.get("standing_s") or 0
    return "sit" if sit > stand else "stand" if stand > sit else "none"


def minute_truth(start, end, segments):
    secs = {k: 0.0 for k in LABELS}
    for s, e, label in segments:
        lo, hi = max(start, s), min(end, e)
        if hi > lo:
            secs[label] += (hi - lo).total_seconds()
    if sum(secs.values()) < MIN_COVER_S or secs["sit"] == secs["stand"]:
        return None
    return max(LABELS, key=secs.get)


def transitions(events):
    """[(at, from, to)]: consecutive taps that switch between sit and stand with no Stop in between."""
    taps = sorted((parse_time(e["at"]), e["label"]) for e in events if e.get("label") in (*LABELS, "off"))
    return [(at, prev, label) for (_, prev), (at, label) in zip(taps, taps[1:])
            if prev in LABELS and label in LABELS and prev != label]


def report(minutes, events, tz, day=None, window=2, hold_max_min=120, min_minutes=10):
    def local(t):
        return t.astimezone(tz)

    rows = []
    for doc in minutes:
        try:
            start, end = parse_time(doc["t_start"]), parse_time(doc["t_end"])
        except (KeyError, ValueError):
            continue
        if day is None or local(start).date() == day:
            rows.append((start, end, dtom_label(doc)))
    rows.sort()
    if day is not None:
        events = [e for e in events if local(parse_time(e["at"])).date() == day]
    segments = truth_segments(events, hold_max_min)

    confusion = {t: {d: 0 for d in (*LABELS, "none")} for t in LABELS}
    scored = agree = 0
    for start, end, label in rows:
        truth = minute_truth(start, end, segments)
        if truth is None:
            continue
        scored += 1
        agree += label == truth
        confusion[truth][label] += 1
    seen = sum(confusion[t][d] for t in LABELS for d in LABELS)
    seen_agree = sum(confusion[t][t] for t in LABELS)

    by_minute = {start.replace(second=0, microsecond=0): label for start, _, label in rows}
    missed, found = [], 0
    for at, prev, new in transitions(events):
        first = at.replace(second=0, microsecond=0)
        labels = [by_minute.get(first + datetime.timedelta(minutes=k)) for k in range(window + 1)]
        if new in labels:
            found += 1
        else:
            missed.append({"at": local(at).isoformat(timespec="seconds"), "from": prev, "to": new,
                           "dtom": [lab or "no minute" for lab in labels]})

    agreement = agree / scored if scored else None
    if scored < min_minutes:
        verdict = "INSUFFICIENT"
    else:
        verdict = "PASS" if agreement >= PASS_AGREEMENT else "FAIL"
    return {"date": day.isoformat() if day else None, "taps": len(events), "minutes": len(rows),
            "scored_minutes": scored, "agreement": round(agreement, 4) if agreement is not None else None,
            "agreement_when_seen": round(seen_agree / seen, 4) if seen else None,
            "confusion": confusion, "transitions": found + len(missed), "missed_transitions": missed,
            "window_min": window, "pass_threshold": PASS_AGREEMENT, "min_minutes": min_minutes, "verdict": verdict}


def render(r):
    pct = lambda v: "—" if v is None else f"{100 * v:.1f} %"
    c = r["confusion"]
    lines = [f"Sit/stand validation (bug 12){' · ' + r['date'] if r['date'] else ''}",
             f"taps {r['taps']} · dtom minutes {r['minutes']} · scored minutes {r['scored_minutes']}",
             f"agreement {pct(r['agreement'])} (pass >= {pct(r['pass_threshold'])}, "
             f"at least {r['min_minutes']} scored minutes) · when dtom saw you {pct(r['agreement_when_seen'])}",
             "",
             "truth \\ dtom   sit  stand  none",
             *[f"{t:<13}{c[t]['sit']:>5}{c[t]['stand']:>7}{c[t]['none']:>6}" for t in LABELS],
             "",
             f"transitions {r['transitions']} · missed {len(r['missed_transitions'])} "
             f"(dtom must show the new position within the tap's minute + {r['window_min']})"]
    lines += [f"  missed {m['at']}  {m['from']} -> {m['to']}  dtom: {', '.join(m['dtom'])}"
              for m in r["missed_transitions"]]
    lines += ["", f"verdict: {r['verdict']}", "dtom values are camera estimates; truth is the owner's own taps."]
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("export", help="nymbus-jsonl export (manage.py export_my_data)")
    ap.add_argument("--date", help="local date YYYY-MM-DD (default: everything in the export)")
    ap.add_argument("--window", type=int, default=2, help="minutes after the tap's minute to find a switch")
    ap.add_argument("--hold-max", type=int, default=120, help="a tap holds at most this many minutes")
    ap.add_argument("--min-minutes", type=int, default=10, help="scored minutes needed for a verdict")
    ap.add_argument("--json", action="store_true", help="print JSON instead of text")
    a = ap.parse_args(argv)
    if a.window < 0 or a.hold_max < 1 or a.min_minutes < 1:
        ap.error("--window >= 0, --hold-max >= 1, --min-minutes >= 1")
    try:
        day = datetime.date.fromisoformat(a.date) if a.date else None
        path = Path(a.export)
        with path.open(encoding="utf-8") as f:
            ex = parse_lines(f, str(path))
    except (OSError, ValueError, ExportError) as exc:
        print(f"sitstand_report: {exc}", file=sys.stderr)
        return 2
    minutes = [f["data"] for f in ex.kind("twin_minute") if isinstance(f.get("data"), dict)]
    events = [f for f in ex.kind("ground_truth_event") if f.get("at") and f.get("label")]
    r = report(minutes, events, ex.tz, day, a.window, a.hold_max, a.min_minutes)
    print(json.dumps(r, indent=2) if a.json else render(r))
    return {"PASS": 0, "FAIL": 1}.get(r["verdict"], 3)


if __name__ == "__main__":
    sys.exit(main())

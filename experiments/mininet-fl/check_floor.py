# SPDX-License-Identifier: AGPL-3.0-or-later
"""E1 shaping check (036): minimum possible round time for every row (stdlib only).

    python experiments/mininet-fl/check_floor.py

floor_s = (server_link_bytes / rounds / 2) * 8 / (bw_mbit * 1e6) + 2 * latency_ms / 1000

TCLink shapes each direction of a link separately and server_link_bytes counts tx + rx together, so the
busier direction carries at least half of it; one round trip is added on top. A row faster than this
floor cannot have run on the shaped link. Passing is necessary, not sufficient: it does not prove that
shaping was on, it only rules out runs faster than the link allows.

Prints floor, measured round_s_mean, ratio and PASS/FAIL for results/e1.csv and results/rejected.csv.
Exits 1 if any row of e1.csv fails (rejected.csv rows are reported only).
"""
import csv
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
RESULTS = os.path.join(HERE, "results")
E1, REJECTED = os.path.join(RESULTS, "e1.csv"), os.path.join(RESULTS, "rejected.csv")

FIELDS = ["switch", "clients", "pattern", "bw_mbit", "latency_ms", "model_bytes", "rounds", "bytes_on_wire",
          "server_link_bytes", "round_s_mean", "round_s_max"]
PROBE_FIELDS = ["probe_mbit", "probe_rtt_ms"]
REJECTED_FIELDS = FIELDS + PROBE_FIELDS + ["reason"]


def floor_s(row):
    """Minimum round time in seconds, or None when the row has no traffic counts (probe rejects)."""
    if not row.get("server_link_bytes"):
        return None
    per_dir = int(row["server_link_bytes"]) / int(row["rounds"]) / 2
    return per_dir * 8 / (float(row["bw_mbit"]) * 1e6) + 2 * float(row["latency_ms"]) / 1000


def read_rejected(path=REJECTED):
    """rejected.csv has no header. A '# ...' line is the reason for the next data row; columns are
    REJECTED_FIELDS by position (older rows stop after round_s_max)."""
    rows, note = [], ""
    if not os.path.exists(path):
        return rows
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.rstrip("\n")
            if not line.strip():
                continue
            if line.startswith("#"):
                note = line.lstrip("#").strip()
                continue
            values = next(csv.reader([line]))
            row = dict(zip(REJECTED_FIELDS, values))
            row["reason"] = row.get("reason") or note
            rows.append(row)
            note = ""
    return rows


def check(row):
    f = floor_s(row)
    m = float(row["round_s_mean"]) if row.get("round_s_mean") else None
    if f is None or m is None:
        return f, m, None, "-"
    return f, m, m / f, "PASS" if m >= f else "FAIL"


def label(row):
    return f"{row['clients']:>2} {row['pattern']:<9} {row['bw_mbit']:>3} Mbit/s {row['latency_ms']:>3} ms"


def report(title, rows):
    print(f"{title} ({len(rows)} rows)")
    print(f"   {'config':<30} {'floor s':>8} {'measured s':>10} {'ratio':>6}  result")
    fails = 0
    for i, row in enumerate(rows, 1):
        f, m, ratio, verdict = check(row)
        fails += verdict == "FAIL"
        cell = lambda v, fmt: format(v, fmt) if v is not None else "-"  # noqa: E731
        extra = f"  ({row['reason']})" if row.get("reason") else ""
        print(f"{i:>2} {label(row):<30} {cell(f, '8.3f')} {cell(m, '10.3f')} {cell(ratio, '6.2f')}  {verdict}{extra}")
    return fails


def main():
    rows = list(csv.DictReader(open(E1, encoding="utf-8")))
    fails = report("results/e1.csv", rows)
    print()
    report("results/rejected.csv (reported only)", read_rejected())
    print()
    print(f"e1.csv: {len(rows) - fails}/{len(rows)} rows above the minimum round time, {fails} FAIL.")
    print("This is a floor only: passing does not prove shaping was on, it rules out runs faster than the link allows.")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())

# SPDX-License-Identifier: AGPL-3.0-or-later
"""P1 network overhead: summarise dtom session exports by link (topology) and camera.

Usage:  python -m tools.p1_latency twin-capture-*.json [--csv out.csv]

Each export (apps/dtom "Export session JSON") carries `net_session`: one row per joint sample received
from a phone camera — page receive time, capture->page delay (e2e), capture->server delay, sequence
number and the link label chosen in the page (T1..T5). Delays use the phone's clock offset from the
minimum round trip, so they are comparable across devices.

Output per (link, camera): samples, minutes, rate, loss %, p50/p95/p99 end-to-end delay, p50 capture->
server, p50 server->page, and estimated payload data per hour (joints-only JSON, ~1.6 KB per sample).
"""
import argparse
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

BYTES_PER_SAMPLE = 1600  # 33 points x (3 world + 4 image) numbers as JSON; see research-map-2026-11-18
FIELDS = ["link", "camera", "files", "samples", "minutes", "rate_hz", "loss_pct",
          "e2e_p50_ms", "e2e_p95_ms", "e2e_p99_ms", "cap_to_server_p50_ms", "server_to_page_p50_ms", "mb_per_hour"]


def pct(values, q):
    if not values:
        return None
    s = sorted(values)
    return s[min(len(s) - 1, int(q * len(s)))]


def load_rows(paths):
    """Yield (file, camera, row-dict) for every logged sample, and per-camera loss counters."""
    groups = defaultdict(lambda: {"files": set(), "e2e": [], "srv": [], "s2p": [], "t": [], "n": 0, "lost": 0})
    for path in paths:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        net = data.get("net_session") or {}
        if net.get("schema") != "nymbus.net_log.v1":
            print(f"skip {path}: no net_session (export from an older dtom page?)", file=sys.stderr)
            continue
        cols = net["columns"]
        for cam, rec in net.get("cams", {}).items():
            rows = [dict(zip(cols, r)) for r in rec.get("log", [])]
            links = {r["link"] for r in rows} or {"unknown"}
            for link in links:
                g = groups[(link, cam)]
                g["files"].add(str(path))
                mine = [r for r in rows if r["link"] == link]
                g["n"] += len(mine)
                # loss is counted per camera over the whole file; attribute it to the link used most
                if link == max(links, key=lambda lk: sum(r["link"] == lk for r in rows)):
                    g["lost"] += int(rec.get("lost") or 0)
                for r in mine:
                    g["t"].append(r["t_page_ms"])
                    g["e2e"].append(r["e2e_ms"])
                    if r["cap_to_server_ms"] is not None:
                        g["srv"].append(r["cap_to_server_ms"])
                        g["s2p"].append(r["e2e_ms"] - r["cap_to_server_ms"])
    return groups


def summarise(groups):
    out = []
    for (link, cam), g in sorted(groups.items()):
        span_s = (max(g["t"]) - min(g["t"])) / 1000 if len(g["t"]) > 1 else 0
        rate = (len(g["t"]) - 1) / span_s if span_s else None  # intervals over the span
        out.append({
            "link": link, "camera": cam, "files": len(g["files"]), "samples": g["n"],
            "minutes": round(span_s / 60, 1),
            "rate_hz": round(rate, 1) if rate else None,
            "loss_pct": round(100 * g["lost"] / max(1, g["lost"] + g["n"]), 2),
            "e2e_p50_ms": pct(g["e2e"], .5), "e2e_p95_ms": pct(g["e2e"], .95), "e2e_p99_ms": pct(g["e2e"], .99),
            "cap_to_server_p50_ms": pct(g["srv"], .5), "server_to_page_p50_ms": pct(g["s2p"], .5),
            "mb_per_hour": round(rate * 3600 * BYTES_PER_SAMPLE / 1e6, 1) if rate else None,
        })
    return out


def markdown(rows):
    head = "| " + " | ".join(FIELDS) + " |\n|" + "---|" * len(FIELDS) + "\n"
    return head + "".join("| " + " | ".join("–" if r[f] is None else str(r[f]) for f in FIELDS) + " |\n" for r in rows)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("exports", nargs="+")
    ap.add_argument("--csv")
    a = ap.parse_args(argv)
    rows = summarise(load_rows(a.exports))
    if not rows:
        print("No network samples found. Pair a phone camera, pick the link (T1..T5) in the page, then export.")
        return 1
    print(markdown(rows))
    if a.csv:
        with open(a.csv, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS)
            w.writeheader()
            w.writerows(rows)
    return 0


if __name__ == "__main__":
    sys.exit(main())

# SPDX-License-Identifier: AGPL-3.0-or-later
"""P1 network overhead: summarise dtom session exports by link (topology) and camera.

Usage:  python -m tools.p1_latency twin-capture-*.json [--csv out.csv]

Each export (apps/dtom "Export session JSON") carries `net_session`: one row per joint sample received
from a phone camera — page receive time, capture->page delay (e2e), capture->server delay, sequence
number and the link label (T1..T5). Delays use the phone's clock offset from the minimum round trip.

Schemas: `nymbus.net_log.v2` adds per row the clock offset (off_ms), best round trip (rtt_ms) and the
request body size measured by the server (bytes). `nymbus.net_log.v1` exports lack them: their rows
are reported with offset "unknown" (the preregistered exclusion rule drops them) and an estimated size.

Output per (link, camera): offset known/unknown, samples, minutes, rate, loss %, p50/p95/p99 end-to-end
delay, p50 capture->server, p50 server->page, bytes per sample (measured mean, or the 1600-byte estimate)
and data per hour.
"""
import argparse
import csv
import json
import random
import sys
from collections import defaultdict
from pathlib import Path

BYTES_PER_SAMPLE = 1600  # estimate for v1 exports only: 33 points x (3 world + 4 image) numbers as JSON
SCHEMAS = ("nymbus.net_log.v1", "nymbus.net_log.v2")
BOOT_N, BOOT_SEED = 10_000, 1510  # preregistered bootstrap: resamples and fixed seed
FIELDS = ["link", "camera", "offset", "files", "samples", "minutes", "rate_hz", "loss_pct",
          "e2e_p50_ms", "e2e_p95_ms", "e2e_p99_ms", "cap_to_server_p50_ms", "server_to_page_p50_ms",
          "bytes_per_sample", "bytes_src", "mb_per_hour"]


def pct(values, q):
    if not values:
        return None
    s = sorted(values)
    return s[min(len(s) - 1, int(q * len(s)))]


def bootstrap_ci(values, qs=(.5, .95), n=None, seed=None, level=.95):
    """Percentile bootstrap: resample `values` with replacement n times (fixed seed) and return
    {q: (low, high)} for each quantile q, using the same quantile rule as pct()."""
    n, seed = n or BOOT_N, BOOT_SEED if seed is None else seed
    if not values:
        return {q: (None, None) for q in qs}
    rng, k = random.Random(seed), len(values)
    stats = {q: [] for q in qs}
    for _ in range(n):
        s = sorted(rng.choices(values, k=k))
        for q in qs:
            stats[q].append(s[min(k - 1, int(q * k))])
    lo_q, hi_q = (1 - level) / 2, 1 - (1 - level) / 2
    return {q: (pct(v, lo_q), pct(v, hi_q)) for q, v in stats.items()}


def load_rows(paths):
    """Group every logged sample by (link, camera, offset known?); also per-camera loss counters."""
    groups = defaultdict(lambda: {"files": set(), "e2e": [], "srv": [], "s2p": [], "t": [], "bytes": [],
                                  "n": 0, "lost": 0})
    for path in paths:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        net = data.get("net_session") or {}
        if net.get("schema") not in SCHEMAS:
            print(f"skip {path}: no net_session (export from an older dtom page?)", file=sys.stderr)
            continue
        if net["schema"] == "nymbus.net_log.v1":
            print(f"note {path}: net_log.v1, clock offset not recorded: offset unknown", file=sys.stderr)
        cols = net["columns"]
        for cam, rec in net.get("cams", {}).items():
            rows = [dict(zip(cols, r)) for r in rec.get("log", [])]
            for r in rows:
                r["offset"] = "known" if r.get("off_ms") is not None else "unknown"
            keys = {(r["link"], r["offset"]) for r in rows} or {("unknown", "unknown")}
            # loss is counted per camera over the whole file; attribute it to the (link, offset) used most
            top = max(keys, key=lambda kk: sum((r["link"], r["offset"]) == kk for r in rows))
            for link, off in keys:
                g = groups[(link, cam, off)]
                g["files"].add(str(path))
                mine = [r for r in rows if (r["link"], r["offset"]) == (link, off)]
                g["n"] += len(mine)
                if (link, off) == top:
                    g["lost"] += int(rec.get("lost") or 0)
                for r in mine:
                    g["t"].append(r["t_page_ms"])
                    g["e2e"].append(r["e2e_ms"])
                    if r.get("bytes") is not None:
                        g["bytes"].append(r["bytes"])
                    if r["cap_to_server_ms"] is not None:
                        g["srv"].append(r["cap_to_server_ms"])
                        g["s2p"].append(r["e2e_ms"] - r["cap_to_server_ms"])
    return groups


def summarise(groups):
    out = []
    for (link, cam, off), g in sorted(groups.items()):
        span_s = (max(g["t"]) - min(g["t"])) / 1000 if len(g["t"]) > 1 else 0
        rate = (len(g["t"]) - 1) / span_s if span_s else None  # intervals over the span
        measured = bool(g["bytes"])
        bps = sum(g["bytes"]) / len(g["bytes"]) if measured else BYTES_PER_SAMPLE
        out.append({
            "link": link, "camera": cam, "offset": off, "files": len(g["files"]), "samples": g["n"],
            "minutes": round(span_s / 60, 1),
            "rate_hz": round(rate, 1) if rate else None,
            "loss_pct": round(100 * g["lost"] / max(1, g["lost"] + g["n"]), 2),
            "e2e_p50_ms": pct(g["e2e"], .5), "e2e_p95_ms": pct(g["e2e"], .95), "e2e_p99_ms": pct(g["e2e"], .99),
            "cap_to_server_p50_ms": pct(g["srv"], .5), "server_to_page_p50_ms": pct(g["s2p"], .5),
            "bytes_per_sample": round(bps), "bytes_src": "measured" if measured else "estimated",
            "mb_per_hour": round(rate * 3600 * bps / 1e6, 1) if rate else None,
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

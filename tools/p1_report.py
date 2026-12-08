# SPDX-License-Identifier: AGPL-3.0-or-later
"""P1 report: per-link table plus an SVG ECDF of end-to-end delay, from dtom session exports.

Usage:  python -m tools.p1_report twin-capture-*.json [--out p1-report.md]

Writes p1-report.md and p1-ecdf.svg (next to it). Standard library only.
"""
import argparse
import sys
from collections import defaultdict
from pathlib import Path

from tools import p1_latency

# Overhead model (research-map-2026-11-18; modelled, not measured): 720p video is about 15-30x joints-only JSON.
VIDEO_FACTOR_LOW, VIDEO_FACTOR_HIGH = 15, 30
COLORS = ["#1b9e77", "#d95f02", "#7570b3", "#e7298a", "#66a61e"]


def e2e_by_link(groups, offset=None):
    """{link: sorted delays}. offset="known" keeps only rows whose clock offset was recorded (net_log.v2);
    with offset=None, rows of unknown offset are kept under "<link> (offset unknown)"."""
    out = defaultdict(list)
    for (link, _cam, off), g in groups.items():
        if offset is not None and off != offset:
            continue
        out[link if off == "known" else f"{link} (offset unknown)"].extend(g["e2e"])
    return {k: sorted(v) for k, v in sorted(out.items())}


def ci_table(groups):
    """Preregistered analysis: per link, p50 and p95 end-to-end delay with percentile-bootstrap 95% CIs,
    offset-known rows only (the exclusion rule)."""
    series = e2e_by_link(groups, offset="known")
    head = (f"| link | n | e2e_p50_ms | p50 95% CI | e2e_p95_ms | p95 95% CI |\n|---|---|---|---|---|---|\n")
    if not series:
        return head + "| – | 0 | – | – | – | – |\n"
    body = ""
    for link, v in series.items():
        ci = p1_latency.bootstrap_ci(v)
        body += (f"| {link} | {len(v)} | {p1_latency.pct(v, .5)} | {ci[.5][0]}–{ci[.5][1]} "
                 f"| {p1_latency.pct(v, .95)} | {ci[.95][0]}–{ci[.95][1]} |\n")
    return head + body


def ecdf_svg(series, w=640, h=360, pad=48):
    """series: {link: sorted delays in ms}. Returns an SVG string."""
    allv = [v for s in series.values() for v in s]
    lo, hi = (min(allv), max(allv)) if allv else (0, 1)
    span = (hi - lo) or 1
    x = lambda v: pad + (v - lo) / span * (w - 2 * pad)
    y = lambda p: h - pad - p * (h - 2 * pad)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
             f'font-family="sans-serif" font-size="11">',
             f'<rect width="{w}" height="{h}" fill="white"/>',
             f'<line x1="{pad}" y1="{y(0)}" x2="{w - pad}" y2="{y(0)}" stroke="black"/>',
             f'<line x1="{pad}" y1="{y(0)}" x2="{pad}" y2="{y(1)}" stroke="black"/>',
             f'<text x="{w / 2}" y="{h - 8}" text-anchor="middle">end-to-end delay (ms)</text>',
             f'<text x="{pad - 6}" y="{y(1) + 4}" text-anchor="end">1</text>',
             f'<text x="{pad - 6}" y="{y(0) + 4}" text-anchor="end">0</text>',
             f'<text x="{pad}" y="{y(0) + 14}" text-anchor="middle">{lo:g}</text>',
             f'<text x="{w - pad}" y="{y(0) + 14}" text-anchor="middle">{hi:g}</text>']
    for i, (link, s) in enumerate(series.items()):
        c, n = COLORS[i % len(COLORS)], len(s)
        pts = " ".join(f"{x(v):.1f},{y((j + 1) / n):.1f}" for j, v in enumerate(s))
        parts.append(f'<polyline fill="none" stroke="{c}" stroke-width="1.5" points="{pts}"/>')
        parts.append(f'<text x="{w - pad - 40}" y="{pad + 14 * i}" fill="{c}">{link} (n={n})</text>')
    parts.append("</svg>")
    return "\n".join(parts)


def comparison_row(rows):
    rated = [r for r in rows if r["mb_per_hour"] is not None]
    if not rated:
        return "| joints vs 720p video | – | – | – |\n"
    top = max(rated, key=lambda r: r["mb_per_hour"])
    j = top["mb_per_hour"]
    return (f"| joints (max link; bytes/sample {top['bytes_src']}: {top['bytes_per_sample']}) | {j} MB/h "
            f"| 720p video, modelled {VIDEO_FACTOR_LOW}–{VIDEO_FACTOR_HIGH}× larger (not measured) "
            f"| {round(j * VIDEO_FACTOR_LOW)}–{round(j * VIDEO_FACTOR_HIGH)} MB/h (modelled) |\n")


def build_report(paths, svg_name="p1-ecdf.svg"):
    groups = p1_latency.load_rows(paths)
    rows = p1_latency.summarise(groups)
    if not rows:
        return None, None
    md = ("# P1 network report\n\n## Per-link summary\n\n" + p1_latency.markdown(rows) +
          "\nRows with offset `unknown` come from net_log.v1 exports (clock offset not recorded); the "
          "preregistered exclusion rule drops them from the analysis below.\n"
          f"\n## End-to-end delay with bootstrap 95% CI (offset known only; {p1_latency.BOOT_N} resamples, "
          f"seed {p1_latency.BOOT_SEED})\n\n" + ci_table(groups) +
          "\n## Overhead (modelled estimate)\n\nThe video side is a model, not a measurement.\n\n"
          "| joints | value | comparison | estimate |\n|---|---|---|---|\n" +
          comparison_row(rows) +
          f"\n## End-to-end delay ECDF\n\n![ECDF of end-to-end delay per link]({svg_name})\n")
    return md, ecdf_svg(e2e_by_link(groups))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("exports", nargs="+")
    ap.add_argument("--out", default="p1-report.md")
    a = ap.parse_args(argv)
    out = Path(a.out)
    svg_path = out.with_name("p1-ecdf.svg")
    md, svg = build_report(a.exports, svg_path.name)
    if md is None:
        print("No network samples found.", file=sys.stderr)
        return 1
    out.write_text(md, encoding="utf-8")
    svg_path.write_text(svg, encoding="utf-8")
    print(f"wrote {out} and {svg_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

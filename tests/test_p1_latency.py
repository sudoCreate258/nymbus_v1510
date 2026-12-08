# SPDX-License-Identifier: AGPL-3.0-or-later
"""P1 latency summary (tools/p1_latency.py) on synthetic dtom exports."""
import json

from tools import p1_latency as p1

COLS = ["t_page_ms", "e2e_ms", "cap_to_server_ms", "seq", "link"]
COLS2 = COLS + ["off_ms", "rtt_ms", "bytes"]


def export(tmp_path, name, cams, v2=False):
    path = tmp_path / name
    net = {"schema": "nymbus.net_log.v2" if v2 else "nymbus.net_log.v1", "columns": COLS2 if v2 else COLS, "cams": cams}
    path.write_text(json.dumps({"schema": "nymbus.twin_capture.v1", "net_session": net}))
    return path


def log(link, n, e2e, srv, t0=0, step=100):
    return [[t0 + i * step, e2e + (i % 10), srv, i, link] for i in range(n)]


def log2(link, n, e2e, srv, nbytes=(1500, 1520), t0=0, step=100):
    """net_log.v2 rows: offset and round trip recorded, body size alternating between the two given sizes."""
    return [r + [-3, 12, nbytes[i % 2]] for i, r in enumerate(log(link, n, e2e, srv, t0, step))]


def test_summary_per_link_and_camera(tmp_path):
    a = export(tmp_path, "t1.json", {"C": {"n": 600, "lost": 6, "log": log("T1", 600, 40, 20)}})
    b = export(tmp_path, "t3.json", {"C": {"n": 600, "lost": 0, "log": log("T3", 600, 90, 60)}})
    rows = {r["link"]: r for r in p1.summarise(p1.load_rows([a, b]))}
    t1, t3 = rows["T1"], rows["T3"]
    assert t1["samples"] == 600 and t1["rate_hz"] == 10.0 and t1["minutes"] == 1.0
    assert t1["loss_pct"] == round(100 * 6 / 606, 2) and t3["loss_pct"] == 0
    assert t1["e2e_p50_ms"] == 45 and t1["e2e_p95_ms"] == 49
    assert t1["cap_to_server_p50_ms"] == 20 and t1["server_to_page_p50_ms"] == 25
    assert t1["mb_per_hour"] == round(10 * 3600 * 1600 / 1e6, 1)
    assert t3["e2e_p50_ms"] > t1["e2e_p50_ms"]


def test_old_exports_are_skipped_and_cli_writes_csv(tmp_path, capsys):
    old = tmp_path / "old.json"
    old.write_text(json.dumps({"schema": "nymbus.twin_capture.v1", "samples": []}))
    assert p1.main([str(old)]) == 1
    new = export(tmp_path, "t4.json", {"D": {"n": 50, "lost": 0, "log": log("T4", 50, 200, None)}})
    out = tmp_path / "p1.csv"
    assert p1.main([str(new), "--csv", str(out)]) == 0
    assert "| T4 | D |" in capsys.readouterr().out
    assert out.read_text().splitlines()[0].startswith("link,camera,")


def test_v1_offset_unknown_and_estimated_bytes(tmp_path, capsys):
    a = export(tmp_path, "t1.json", {"C": {"n": 600, "lost": 6, "log": log("T1", 600, 40, 20)}})
    (row,) = p1.summarise(p1.load_rows([a]))
    assert row["offset"] == "unknown" and row["bytes_src"] == "estimated" and row["bytes_per_sample"] == 1600
    assert "offset unknown" in capsys.readouterr().err


def test_v2_offset_known_and_measured_bytes(tmp_path):
    a = export(tmp_path, "t5.json", {"E": {"n": 600, "lost": 0, "log": log2("T5", 600, 70, 30)}}, v2=True)
    (row,) = p1.summarise(p1.load_rows([a]))
    assert row["offset"] == "known" and row["bytes_src"] == "measured" and row["bytes_per_sample"] == 1510
    assert row["mb_per_hour"] == round(10 * 3600 * 1510 / 1e6, 1)


def test_bootstrap_ci_is_fixed_seed_and_brackets_the_estimate():
    v = [40 + (i * 7) % 23 for i in range(400)]
    a = p1.bootstrap_ci(v, n=300)
    assert a == p1.bootstrap_ci(v, n=300)  # same seed, same interval
    for q in (.5, .95):
        lo, hi = a[q]
        assert lo <= p1.pct(v, q) <= hi
    assert p1.bootstrap_ci([], n=10) == {.5: (None, None), .95: (None, None)}
    assert (p1.BOOT_N, p1.BOOT_SEED) == (10_000, 1510)

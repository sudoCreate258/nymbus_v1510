# SPDX-License-Identifier: AGPL-3.0-or-later
"""P1 latency summary (tools/p1_latency.py) on synthetic dtom exports."""
import json

from tools import p1_latency as p1

COLS = ["t_page_ms", "e2e_ms", "cap_to_server_ms", "seq", "link"]


def export(tmp_path, name, cams):
    path = tmp_path / name
    path.write_text(json.dumps({"schema": "nymbus.twin_capture.v1",
                                "net_session": {"schema": "nymbus.net_log.v1", "columns": COLS, "cams": cams}}))
    return path


def log(link, n, e2e, srv, t0=0, step=100):
    return [[t0 + i * step, e2e + (i % 10), srv, i, link] for i in range(n)]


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

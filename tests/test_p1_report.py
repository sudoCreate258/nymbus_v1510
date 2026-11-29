# SPDX-License-Identifier: AGPL-3.0-or-later
"""P1 report generator (tools/p1_report.py) on synthetic dtom exports."""
import xml.etree.ElementTree as ET

from tests.test_p1_latency import export, log
from tools import p1_report


def test_report_has_table_comparison_and_valid_svg(tmp_path):
    a = export(tmp_path, "t1.json", {"C": {"n": 600, "lost": 6, "log": log("T1", 600, 40, 20)}})
    b = export(tmp_path, "t3.json", {"C": {"n": 600, "lost": 0, "log": log("T3", 600, 90, 60)}})
    out = tmp_path / "p1-report.md"
    assert p1_report.main([str(a), str(b), "--out", str(out)]) == 0
    md = out.read_text()
    assert "| T1 | C |" in md and "| T3 | C |" in md
    assert "720p video, model 15–30×" in md and "864–1728 MB/h" in md  # 57.6 MB/h x 15..30
    root = ET.fromstring((tmp_path / "p1-ecdf.svg").read_text())
    assert len(root.findall(".//{http://www.w3.org/2000/svg}polyline")) == 2


def test_no_samples_returns_1(tmp_path):
    old = tmp_path / "old.json"
    old.write_text("{}")
    assert p1_report.main([str(old), "--out", str(tmp_path / "r.md")]) == 1

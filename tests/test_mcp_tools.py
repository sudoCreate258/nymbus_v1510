# SPDX-License-Identifier: AGPL-3.0-or-later
"""modules/mcp: export store and every read-only tool, against tests/fixtures/twin_export.SYNTHETIC.jsonl.
No MCP SDK, no database."""
import hashlib
import json
import os
from pathlib import Path

import pytest

from modules.mcp import store, tools as T

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "twin_export.SYNTHETIC.jsonl"


def lines(drop_kinds=()):
    out = []
    for line in FIXTURE.read_text(encoding="utf-8").splitlines():
        if json.loads(line).get("kind") not in drop_kinds:
            out.append(line)
    return out


@pytest.fixture
def ex():
    return store.parse_lines(lines(), str(FIXTURE))


def call(fn, ex, *args):
    return T.run(fn, ex, *args)


# --- store ---------------------------------------------------------------------------------------------------------

def test_store_drops_superseded_records_and_keeps_header(ex):
    peaks = [m["data"]["load_pct_max"]["neck"] for m in ex.kind("twin_minute")]
    assert 104.0 not in peaks and len(ex.kind("twin_minute")) == 7 * 7 + 1 + 1
    assert str(ex.tz) == "America/New_York" and ex.anchor_date().isoformat() == "2026-11-20"


def test_store_refuses_a_file_that_is_not_an_export():
    with pytest.raises(store.ExportError, match="not a nymbus-jsonl v1 export"):
        store.parse_lines(['{"type": "record"}'])
    with pytest.raises(store.ExportError, match="empty"):
        store.parse_lines([])


def test_resolve_defaults_to_scratch_and_main_only_by_flag(tmp_path):
    assert store.resolve(tmp_path, {}) == ("scratch", tmp_path / "data" / "mcp" / "scratch.jsonl")
    assert store.resolve(tmp_path, {"NYMBUS_MCP_SOURCE": "main"}) == ("main", tmp_path / "data" / "mcp" / "main.jsonl")
    assert store.resolve(tmp_path, {"NYMBUS_MCP_EXPORT": "/x.jsonl"}) == ("custom", Path("/x.jsonl"))
    with pytest.raises(store.ExportError, match="NYMBUS_MCP_SOURCE"):
        store.resolve(tmp_path, {"NYMBUS_MCP_SOURCE": "twin"})


def test_loader_reads_without_writing_and_reloads_a_changed_file(tmp_path):
    path = tmp_path / "data" / "mcp" / "scratch.jsonl"
    loader = store.Loader(tmp_path, {})
    assert loader.get() is None
    path.parent.mkdir(parents=True)
    path.write_text("\n".join(lines(drop_kinds=("chess_game",))) + "\n", encoding="utf-8")
    before = (hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns)
    assert loader.get().kind("chess_game") == []
    assert (hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns) == before
    path.write_text("\n".join(lines()) + "\n", encoding="utf-8")
    os.utime(path, ns=(before[1] + 10**9, before[1] + 10**9))
    assert len(loader.get().kind("chess_game")) == 13


def test_every_tool_says_no_export_when_there_is_no_file():
    for fn, args in ((T.session_summary, ("2026-11-20",)), (T.opening_stats, ()), (T.correlate, ("a", "b", 7))):
        out = T.run(fn, None, *args)
        assert out["status"] == "no_export" and "export_my_data" in out["message"]


# --- dtom ----------------------------------------------------------------------------------------------------------

def test_session_summary_for_a_day(ex):
    out = call(T.session_summary, ex, "2026-11-20")
    assert out["status"] == "ok" and out["minutes"] == 7 and out["gap_minutes"] == 1
    assert out["first_minute"] == "14:00" and out["last_minute"] == "15:01"  # local time, corrected minute 15:00
    assert out["minutes_above_threshold_est"]["neck"] == 6 and out["load_max_pct_est"]["neck"] == 22.0
    assert out["minute_versions"] == ["v5"] and out["version_note"] is None
    assert "estimate" in out["estimate_note"]


def test_session_summary_labels_every_measured_value_as_estimate(ex):
    out = call(T.session_summary, ex, "2026-11-20")
    measured = {"sitting_min", "load_avg_pct", "load_max_pct", "fatigue_max", "blinks_per_min", "screen_pct"}
    assert all(f"{k}_est" in out for k in measured) and not any(k in out for k in measured)


def test_session_summary_no_data_and_bad_date(ex):
    out = call(T.session_summary, ex, "2026-12-01")
    assert out["status"] == "no_data" and out["minutes_from"] == "2026-11-13" and out["minutes_to"] == "2026-11-20"
    assert call(T.session_summary, ex, "20 Nov")["status"] == "invalid"


def test_rom_trend_weekly_means(ex):
    out = call(T.rom_trend, ex, "neck_flexion", 4)
    assert [w["week"] for w in out["weeks"]] == ["2026-10-26", "2026-11-02", "2026-11-09", "2026-11-16"]
    assert [w["mean_deg_est"] for w in out["weeks"]] == [None, 40.0, 43.0, 47.0]
    assert out["weeks"][2]["captures"] == 2 and out["change_deg_est"] == 7.0 and out["weeks_with_data"] == 3


def test_rom_trend_nested_joint_skips_nulls(ex):
    out = call(T.rom_trend, ex, "shoulder.flexion", 2)
    assert [(w["captures"], w["mean_deg_est"]) for w in out["weeks"]] == [(1, 165.0), (1, 170.0)]


def test_rom_trend_unknown_joint_lists_the_available_ones(ex):
    out = call(T.rom_trend, ex, "knee", 4)
    assert out["status"] == "invalid" and "neck_flexion, shoulder.abduction, shoulder.flexion" in out["message"]
    assert call(T.rom_trend, ex, "neck_flexion", 0)["status"] == "invalid"
    assert call(T.rom_trend, ex, "neck_flexion", 999)["status"] == "invalid"


def test_rom_trend_without_captures():
    ex = store.parse_lines(lines(drop_kinds=("twin_capture",)))
    assert call(T.rom_trend, ex, "neck_flexion", 4)["status"] == "no_data"


def test_overuse_hotspots_ranks_regions(ex):
    out = call(T.overuse_hotspots, ex, 7)
    assert out["from"] == "2026-11-14" and out["to"] == "2026-11-20" and out["measured_minutes"] == 43
    neck = out["regions"][0]
    assert neck["region"] == "neck" and neck["minutes_above_threshold_est"] == 24
    assert neck["longest_streak_min_est"] == 6 and neck["share_above_pct_est"] == 55.8
    assert out["top_hours_est"][0] == {"hour": "14:00", "minutes_above_threshold": 24}
    assert out["version_note"] is None


def test_overuse_hotspots_window_forms_and_mixed_versions(ex):
    assert call(T.overuse_hotspots, ex, "1w")["measured_minutes"] == call(T.overuse_hotspots, ex, "7d")["measured_minutes"]
    wider = call(T.overuse_hotspots, ex, 8)
    assert wider["minute_versions"] == ["v4", "v5"] and "versions" in wider["version_note"]
    for bad in (0, "x", "400d", True):
        assert call(T.overuse_hotspots, ex, bad)["status"] == "invalid"


def test_overuse_hotspots_no_minutes_in_window():
    ex = store.parse_lines(lines(drop_kinds=("twin_minute",)))
    assert call(T.overuse_hotspots, ex, 7)["status"] == "no_data"


# --- chess ---------------------------------------------------------------------------------------------------------

def test_recent_games_newest_first_without_private_fields(ex):
    out = call(T.recent_games, ex, 3)
    assert [g["game_id"] for g in out["games"]] == ["synthetic-11", "synthetic-10", "synthetic-09"]
    assert out["games"][0]["color"] == "black" and out["total_games"] == 13 and out["undated_games"] == 1
    assert "synthetic-hash" not in json.dumps(out) and "san" not in out["games"][0]
    assert call(T.recent_games, ex, 100)["games"][-1]["game_id"] == "synthetic-undated"
    assert call(T.recent_games, ex, 0)["status"] == "invalid"


def test_opening_stats(ex):
    out = call(T.opening_stats, ex)
    first = out["openings"][0]
    assert (first["opening"], first["games"], first["wins"], first["draws"], first["losses"]) == (
        "Synthetic Opening A", 8, 4, 2, 2)
    assert first["score_pct"] == 62.5 and first["small_sample"] is False
    assert {o["opening"] for o in out["openings"]} == {"Synthetic Opening A", "Synthetic Opening B", "(unknown)"}


def test_blunder_profile(ex):
    out = call(T.blunder_profile, ex, 30)
    assert out["games"] == 12 and out["costly_blunders_per_game"] == 1.0
    assert out["games_with_costly_blunder_pct"] == 66.7 and out["first_blunder_move_mean"] == 26.0
    assert out["first_blunder_phase"] == {"opening (moves 1-10)": 0, "middlegame (moves 11-30)": 5,
                                          "endgame (move 31+)": 3}
    short = call(T.blunder_profile, ex, 3)
    assert short["games"] == 3 and short["small_sample"] is True


def test_blunder_profile_window_without_games():
    ex = store.parse_lines([l.replace("2026-11-20T23:00:00+00:00", "2027-06-01T12:00:00+00:00", 1) if i == 0 else l
                            for i, l in enumerate(lines())])
    out = call(T.blunder_profile, ex, 7)
    assert out["status"] == "no_data" and out["latest_game"] == "2026-11-20"


def test_chess_tools_say_no_chess_data_yet():
    ex = store.parse_lines(lines(drop_kinds=("chess_game",)))
    for fn, args in ((T.recent_games, (5,)), (T.opening_stats, ()), (T.blunder_profile, (30,))):
        out = call(fn, ex, *args)
        assert out["status"] == "no_data" and out["message"].startswith("No chess data yet")


# --- twin.correlate ------------------------------------------------------------------------------------------------

def test_correlate_pearson_with_n_and_small_sample_warning(ex):
    out = call(T.correlate, ex, "dtom.load_avg.neck", "sleep.score", 7)
    assert out["status"] == "ok" and out["n"] == 7 and out["pearson_r"] == -0.988
    assert out["small_sample"] is True and "Small sample" in out["warning"]
    assert out["estimates"] == ["dtom.load_avg.neck"]


def test_correlate_across_dtom_and_chess(ex):
    out = call(T.correlate, ex, "chess.costly_blunders_per_game", "sleep.score", 30)
    assert out["n"] == 7 and out["pearson_r"] is not None and out["estimates"] == []


def test_correlate_needs_three_pairs_and_varying_values(ex):
    out = call(T.correlate, ex, "dtom.load_avg.neck", "sleep.score", 2)
    assert out["n"] == 2 and out["pearson_r"] is None and "at least 3" in out["message"]
    flat = call(T.correlate, ex, "dtom.load_avg.shL", "sleep.score", 7)
    assert flat["pearson_r"] is None and "constant" in flat["message"]


def test_correlate_unknown_metric_lists_the_metrics(ex):
    out = call(T.correlate, ex, "dtom.rom", "sleep.score", 7)
    assert out["status"] == "invalid" and "dtom.load_avg.neck" in out["message"]


# --- no media ------------------------------------------------------------------------------------------------------

def test_no_tool_returns_embedded_media_or_raw_capture(ex):
    calls = [(T.session_summary, ("2026-11-18",)), (T.rom_trend, ("neck_flexion", 8)), (T.overuse_hotspots, (30,)),
             (T.recent_games, (100,)), (T.opening_stats, ()), (T.blunder_profile, (30,)),
             (T.correlate, ("dtom.sitting_min", "sleep.score", 30))]
    for fn, args in calls:
        text = json.dumps(call(fn, ex, *args))
        assert "data:" not in text and "SYNTHETICNOTANIMAGE" not in text and "posture_samples" not in text


def test_scrub_removes_media_keys_data_urls_and_long_text():
    out = T.scrub({"frame": "x", "a": ["data:video/webm;base64,AAA", "ok"], "b": "y" * 2000})
    assert "frame" not in out and out["a"] == ["[removed: embedded media]", "ok"] and len(out["b"]) < 600


# --- v2: latest day, asymmetry -------------------------------------------------------------------------------------

ASYM = ROOT / "tests" / "fixtures" / "twin_asymmetry.SYNTHETIC.jsonl"


@pytest.fixture
def asym():
    return store.parse_lines(ASYM.read_text(encoding="utf-8").splitlines(), str(ASYM))


def test_session_summary_latest_is_the_newest_day_with_measured_minutes(ex):
    out = call(T.session_summary, ex, "latest")
    assert out["status"] == "ok" and out["date"] == "2026-11-20" and out["minutes"] == 7
    assert call(T.session_summary, ex, " LATEST ")["date"] == "2026-11-20"


def test_session_summary_latest_ignores_gap_only_days_and_empty_exports():
    keep = []
    for line in lines():
        item = json.loads(line)
        data = (item.get("fields") or {}).get("data") or {}
        if item.get("kind") != "twin_minute" or data.get("gap_reason") or data["t_start"] < "2026-11-20":
            keep.append(line)
    gaps_last = keep + [l for l in lines() if '"gap_reason": "hidden"' in l and "2026-11-20" in l]
    ex = store.parse_lines(gaps_last)
    assert call(T.session_summary, ex, "latest")["date"] == "2026-11-19"
    empty = store.parse_lines(lines(drop_kinds=("twin_minute",)))
    assert call(T.session_summary, empty, "latest")["status"] == "no_data"


def test_asymmetry_uses_range_of_motion_when_both_sides_exist(asym):
    out = call(T.asymmetry, asym, "shoulder", 3)
    assert out["status"] == "ok" and out["basis"] == "rom" and out["basis_label"] == "range of motion"
    rows = {r["week"]: r for r in out["weeks"]}
    assert (rows["2026-11-02"]["left_deg_est"], rows["2026-11-02"]["right_deg_est"]) == (160.0, 150.0)
    assert rows["2026-11-09"]["n_left"] == 2 and rows["2026-11-09"]["left_deg_est"] == 150.0
    assert rows["2026-11-09"]["right_deg_est"] == 125.0 and rows["2026-11-09"]["diff_right_minus_left_deg_est"] == -25.0
    assert rows["2026-11-09"]["asymmetry_pct_est"] == 16.7
    assert rows["2026-11-16"]["n_left"] == 0 and rows["2026-11-16"]["asymmetry_pct_est"] is None
    assert out["weeks_with_both_sides"] == 2 and out["larger_side_latest"] == "left"
    assert "range of motion" in out["source_note"].lower() and "estimate" in out["estimate_note"]


def test_asymmetry_equal_sides(asym):
    out = call(T.asymmetry, asym, "Elbow", 3)
    week = out["weeks"][0]
    assert week["asymmetry_pct_est"] == 0.0 and out["larger_side_latest"] == "equal"


def test_asymmetry_falls_back_to_shoulder_load_and_says_so(ex):
    out = call(T.asymmetry, ex, "shoulder", 1)
    assert out["status"] == "ok" and out["basis"] == "load" and "load" in out["source_note"]
    week = out["weeks"][0]
    assert week["week"] == "2026-11-16" and week["n_left"] == 31 and week["n_right"] == 31
    assert (week["left_pct_est"], week["right_pct_est"]) == (3.0, 4.0)
    assert week["diff_right_minus_left_pct_est"] == 1.0 and week["asymmetry_pct_est"] == 25.0
    assert out["larger_side_latest"] == "right" and "left_deg_est" not in week


def test_asymmetry_without_both_sides_or_load(asym):
    assert call(T.asymmetry, asym, "knee", 4)["status"] == "no_data"          # left only, no load for knees
    assert call(T.asymmetry, asym, "shoulder", 1)["status"] == "no_data"      # right only that week, no minutes
    out = call(T.asymmetry, asym, "neck", 4)
    assert out["status"] == "invalid" and "elbow, knee, shoulder" in out["message"]
    assert call(T.asymmetry, asym, "shoulder", 0)["status"] == "invalid"


def test_asymmetry_returns_no_raw_capture(asym):
    text = json.dumps(call(T.asymmetry, asym, "shoulder", 8))
    assert "SYNTHETIC" not in text and "posture_samples" not in text and "body_model" not in text

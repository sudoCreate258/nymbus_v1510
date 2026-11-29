"""040: chess games -> chess_game records. Synthetic fixtures only, no network."""
import json
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from core.models import ChessGame, Contributor, Supersession
from core.services.chess import flags, hash_opponent

FIX = Path(__file__).resolve().parent / "fixtures" / "chess_games.SYNTHETIC.json"


@pytest.fixture
def mike(db):
    return Contributor.objects.get(handle="mike")


def run(path, **kw):
    out, err = StringIO(), StringIO()
    call_command("import_chess_games", file=str(path), stdout=out, stderr=err, **kw)
    return out.getvalue(), err.getvalue()


def row(gid, date="2026.10.01", opp="synthetic_opp"):
    return [gid, date, "W", "L", "resign", "15+10", "Synthetic Opening", 1, 2, 0, 0, 0, "e4 e5 Nf3", opp]


def write(tmp_path, rows, wrap=True, name="rows.json"):
    p = tmp_path / name
    p.write_text(json.dumps({"json": json.dumps(rows)} if wrap else rows))
    return p


def test_import_objects_keeps_missing_values_null(mike):
    out, _ = run(FIX)
    assert "25 games" in out and "25 new" in out
    assert ChessGame.objects.count() == 25
    g = ChessGame.objects.get(game_id="synthetic-04")  # no blunder, so no first-blunder move
    assert g.first_user_costly_blunder_move is None and g.user_costly_blunders == 0
    assert g.played_on is None and g.source == "chess" and g.cid.startswith("bafkrei")
    assert ChessGame.objects.get(game_id="synthetic-00").castle_move is None


def test_reimport_is_idempotent(mike):
    run(FIX)
    cids = set(ChessGame.objects.values_list("cid", flat=True))
    out, _ = run(FIX)
    assert "0 new" in out and "25 unchanged" in out
    assert set(ChessGame.objects.values_list("cid", flat=True)) == cids and Supersession.objects.count() == 0


def test_rows_shape_wrapped_and_plain(mike, tmp_path, settings):
    settings.TWIN_HASH_SALT = "s"
    run(write(tmp_path, [row("a1", "2026.10.03"), row("a2", "2026.10.04")]))
    run(write(tmp_path, [row("a3", "2026.10.05")], wrap=False, name="plain.json"))
    a1 = ChessGame.objects.get(game_id="a1")
    assert str(a1.played_on) == "2026-10-03" and a1.result == "loss" and a1.user_color == "w"
    assert a1.san == ["e4", "e5", "Nf3"] and a1.time_control == "15+10" and a1.plies is None
    assert ChessGame.objects.count() == 3


def test_changed_game_is_a_supersession_that_keeps_old_values(mike, tmp_path):
    run(FIX)
    old = ChessGame.objects.get(game_id="synthetic-00")
    p = tmp_path / "fix.json"
    p.write_text(json.dumps([{"id": "synthetic-00", "user_result": "win", "castle_move": 9}]))
    out, _ = run(p)
    assert "1 updated" in out
    new = ChessGame.objects.current().get(game_id="synthetic-00")
    assert new.cid != old.cid and new.result == "win" and new.castle_move == 9
    assert new.plies == old.plies and new.opening == old.opening  # old values kept
    assert Supersession.objects.get().old_cid == old.cid and ChessGame.objects.filter(game_id="synthetic-00").count() == 2


def test_dated_row_then_metrics_object_merge(mike, tmp_path):
    run(write(tmp_path, [row("m1", "2026.10.03")]))
    p = tmp_path / "m.json"
    p.write_text(json.dumps([{"id": "m1", "plies": 41, "user_costly_blunders": 2}]))
    run(p)
    g = ChessGame.objects.current().get(game_id="m1")
    assert g.plies == 41 and str(g.played_on) == "2026-10-03" and g.san == ["e4", "e5", "Nf3"]


def test_opponent_never_stored_in_clear(mike, tmp_path, settings):
    settings.TWIN_HASH_SALT = "salt"
    run(write(tmp_path, [row("h1", opp="secret_name")]))
    g = ChessGame.objects.get(game_id="h1")
    assert g.opponent_hash == hash_opponent("secret_name", "salt") and len(g.opponent_hash) == 64
    assert "secret_name" not in json.dumps(g.domain_fields(), default=str)
    assert hash_opponent("secret_name", "other") != g.opponent_hash


def test_unset_salt_stores_null_and_warns(mike, tmp_path, settings):
    settings.TWIN_HASH_SALT = ""
    _, err = run(write(tmp_path, [row("h2", opp="secret_name")]))
    assert ChessGame.objects.get(game_id="h2").opponent_hash is None and err.count("TWIN_HASH_SALT") == 1


def test_bad_files_are_refused(mike, tmp_path):
    for text in ("not json", "{}", json.dumps([[1, 2]])):
        p = tmp_path / "bad.json"
        p.write_text(text)
        with pytest.raises(CommandError):
            run(p)
    assert ChessGame.objects.count() == 0


def import_series(tmp_path, series, dated=True):
    objs = []
    for i, (b, f) in enumerate(series):
        o = {"id": f"f{i:03d}", "user_costly_blunders": b, "first_user_costly_blunder_move": f}
        objs.append(o)
    p = tmp_path / "s.json"
    p.write_text(json.dumps(objs))
    run(p)
    if dated:  # a later dated row for each game adds played_on as a supersession (the two shapes merge)
        rows = [row(o["id"], f"2026.{1 + i // 28:02d}.{1 + i % 28:02d}") for i, o in enumerate(objs)]
        run(write(tmp_path, rows))


def test_flags_on_a_synthetic_decline(mike, tmp_path):
    stable = [(1 + i % 2, 20 + i % 3) for i in range(10)]  # baseline: 1-2 blunders, first at 20-22
    decline = [(6, 8)] * 3  # more blunders, earlier
    import_series(tmp_path, stable + decline)
    r = flags(mike)
    assert r["status"] == "ok" and r["n_baseline"] == 10 and r["n_scored"] == 3 and r["level"] in ("amber", "red")


def test_steady_series_raises_no_flag(mike, tmp_path):
    import_series(tmp_path, [(1 + i % 2, 20 + i % 3) for i in range(13)])
    assert flags(mike)["level"] == "none"


def test_undated_games_are_counted_but_kept_out_of_flags(mike, tmp_path):
    import_series(tmp_path, [(1 + i % 2, 20 + i % 3) for i in range(10)] + [(9, 3)] * 5, dated=False)
    r = flags(mike)
    assert r["n_undated"] == 15 and r["status"] == "insufficient_baseline" and r["level"] == "none"
    assert ChessGame.objects.filter(played_on__isnull=True).count() == 15

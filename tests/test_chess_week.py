"""044: weekly chess view and the chess/dtom manifests. Synthetic data only."""
import datetime

import pytest
from django.contrib.auth import get_user_model

from core.models import ChessGame, Contributor, DailySnapshot
from ui.models import ModuleSetting
from ui.modules import registry
from twin_metrics.chess_week import monday_of, weekly

D = datetime.date


def g(day, result="win", n=1, first=20):
    return {"played_on": day, "result": result, "user_costly_blunders": n, "first_user_costly_blunder_move": first}


def test_weeks_group_across_a_year_boundary():
    out = weekly([g(D(2025, 12, 29)), g(D(2026, 1, 1)), g(D(2026, 1, 5))], {})
    assert [(w["week"], w["games"]) for w in out] == [(D(2025, 12, 29), 2), (D(2026, 1, 5), 1)]
    assert monday_of(D(2026, 1, 4)) == D(2025, 12, 29)


def test_blunder_free_games_leave_the_first_blunder_mean():
    out = weekly([g(D(2026, 3, 2), n=0, first=None), g(D(2026, 3, 3), n=2, first=30),
                  g(D(2026, 3, 4), "loss", n=1, first=10)], {})[0]
    assert out["first_blunder_mean"] == 20 and out["blunders_per_game"] == 1 and round(out["win_rate"]) == 67


def test_sleep_blank_without_snapshots_and_mean_with_them():
    games = [g(D(2026, 3, 2))]
    assert weekly(games, {})[0]["sleep_mean"] is None
    assert weekly(games, {D(2026, 3, 2): 80, D(2026, 3, 3): 70, D(2026, 3, 4): None})[0]["sleep_mean"] == 75


def test_flag_lands_on_the_week_it_falls_in():
    stable = [g(D(2026, 1, 5) + datetime.timedelta(days=i), n=1 + i % 2, first=20 + i % 3) for i in range(10)]
    bad = [g(D(2026, 3, 2) + datetime.timedelta(days=i), n=6, first=8) for i in range(3)]
    out = weekly(stable + bad, {})
    assert out[-1]["week"] == D(2026, 3, 2) and out[-1]["flag"] in ("amber", "red")
    assert all(w["flag"] == "none" for w in out[:-1])


@pytest.fixture
def client_in(client, db):
    client.force_login(get_user_model().objects.create_user("owner", password="a-long-test-password"))
    return client


def add(mike, gid, day, **kw):
    r = ChessGame(contributor=mike, game_id=gid, played_on=day, result="win", opponent_hash="x" * 64, **kw)
    r.validate()
    r.cid = r.compute_cid()
    r.save()


def test_page_counts_undated_and_hides_opponent(client_in, db):
    mike = Contributor.objects.get(handle="mike")
    add(mike, "a", D(2026, 3, 2), user_costly_blunders=1, first_user_costly_blunder_move=12)
    add(mike, "b", None)
    html = client_in.get("/chess/").content.decode()
    assert "2 games stored, 1 undated (not in the weekly view)" in html
    assert "x" * 64 not in html and 'href="/chess/"' in html and "2 Mar 2026" in html


def test_module_off_hides_page_and_nav_but_keeps_games(client_in, db):
    mike = Contributor.objects.get(handle="mike")
    add(mike, "a", D(2026, 3, 2))
    ModuleSetting.objects.update_or_create(module_id="chess", defaults={"enabled": False})
    assert client_in.get("/chess/").status_code == 404
    assert 'href="/chess/"' not in client_in.get("/").content.decode()
    assert ChessGame.objects.count() == 1


def test_manifests_load():
    reg = registry()
    assert {"chess", "dtom"} <= set(reg)
    assert {r["kind"] for r in reg["dtom"]["reads"]} == {"twin_minute", "posture_sample", "twin_capture"}

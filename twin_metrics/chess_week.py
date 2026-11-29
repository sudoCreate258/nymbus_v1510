# SPDX-License-Identifier: AGPL-3.0-or-later
"""Weekly chess view (026 R18). Plain Python, no Django. Dated games only, grouped by ISO week (Monday start).

A game is a dict with played_on, result, user_costly_blunders, first_user_costly_blunder_move.
Nothing is filled in: a mean over no values is None.
"""
import datetime

from . import probes

RANK = {"none": 0, "amber": 1, "red": 2}


def monday_of(day):
    year, week, _ = day.isocalendar()  # ISO year, so 29 Dec 2025 and 1 Jan 2026 land in the same week
    return datetime.date.fromisocalendar(year, week, 1)


def _mean(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def game_levels(games):
    """Flag level per dated game (date order): 'none' for baseline games and while no flag is raised."""
    rows = [{m: g.get(m) for m, _ in probes.METRICS["chess_game"]} for g in games]
    n = probes.MIN_BASELINE
    if len(rows) < n:
        return ["none"] * len(rows)
    metrics = probes.METRICS["chess_game"]
    stats = probes.baseline_stats(rows[:n], metrics)
    z = probes.rolling_z(rows[n:], stats, metrics)
    return ["none"] * n + [probes.flag(z[:i + 1])[0] for i in range(len(z))]


def weekly(games, sleep_by_day):
    """[{week, games, win_rate, first_blunder_mean, blunders_per_game, sleep_mean, flag}] oldest first.

    games: dated games in date order. sleep_by_day: {date: sleep_score or None}."""
    levels = game_levels(games)
    weeks = {}
    for game, level in zip(games, levels):
        weeks.setdefault(monday_of(game["played_on"]), []).append((game, level))
    out = []
    for monday, items in sorted(weeks.items()):
        gs = [g for g, _ in items]
        sleeps = [sleep_by_day.get(monday + datetime.timedelta(days=i)) for i in range(7)]
        counted = [g["user_costly_blunders"] for g in gs if g.get("user_costly_blunders") is not None]
        out.append({
            "week": monday, "games": len(gs),
            "win_rate": 100 * sum(g.get("result") == "win" for g in gs) / len(gs),
            "first_blunder_mean": _mean([g.get("first_user_costly_blunder_move") for g in gs]),
            "blunders_per_game": sum(counted) / len(counted) if counted else None,
            "sleep_mean": _mean(sleeps),
            "flag": max((lv for _, lv in items), key=RANK.get),
        })
    return out

# SPDX-License-Identifier: AGPL-3.0-or-later
"""Weekly chess view (026 R18): /chess/. Chess module only. No opponent data is read or shown."""
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import render
from django.views.decorators.http import require_GET

from core.models import ChessGame, DailySnapshot
from twin_metrics import chess_week
from twin_metrics.svg import bar_chart, line_chart

from .modules import enabled_ids
from .today import contributor_for

FIELDS = ("played_on", "result", "user_costly_blunders", "first_user_costly_blunder_move")


def build(contributor):
    current = ChessGame.objects.current().filter(contributor=contributor)
    dated = [{f: getattr(g, f) for f in FIELDS} for g in
             current.filter(played_on__isnull=False).order_by("played_on", "game_id")]
    sleep = {s.date: s.sleep_score for s in DailySnapshot.objects.current().filter(contributor=contributor)}
    weeks = chess_week.weekly(dated, sleep)

    def pts(key, scale=1):
        return [(w["week"].strftime("%d %b"), None if w[key] is None else round(w[key] * scale, 2)) for w in weeks]

    charts = [
        ("Win rate (% of games)", bar_chart("Win rate", pts("win_rate"), "%")),
        ("Costly blunders per game", bar_chart("Costly blunders per game", pts("blunders_per_game"))),
        ("Mean first costly blunder move", line_chart("First costly blunder move", pts("first_blunder_mean"))),
        ("Mean sleep score", line_chart("Mean sleep score", pts("sleep_mean"))),
    ]
    return {"weeks": weeks, "charts": charts, "n_games": current.count(),
            "n_undated": current.filter(played_on__isnull=True).count()}


@login_required
@require_GET
def chess_page(request):
    from .views import _context

    if "chess" not in enabled_ids():
        raise Http404
    return render(request, "ui/chess.html", _context(contributor_for(request.user), c=build(contributor_for(request.user))))

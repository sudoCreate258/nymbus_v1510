# SPDX-License-Identifier: AGPL-3.0-or-later
"""Chess games from the Twin Coach export -> chess_game records (040, spec 026 R16/R17).

Two input shapes, both read locally:
 (a) game rows: {"json": "<string>"} (or the list itself) of 14-column rows
     0 id, 1 date YYYY.MM.DD, 2 color W/B, 3 result W/L/D, 4 termination, 5 time control, 6 opening,
     12 moves (SAN, space separated), 13 opponent name. Columns 7-11 are numbers whose meaning the
     spec does not give; they are not stored.
 (b) per-game metric objects: id, user_color, user_result, opening_name, plies, castle_move,
     first_user_costly_blunder_move, user_costly_blunders, opp_costly_blunders, max_lead, max_deficit, san[].
A value the file lacks is None. Nothing is derived (plies is not counted from the moves).
"""
import datetime
import hashlib
import hmac
import json

from twin_metrics import probes

ROW_COLUMNS = 14
RESULTS = {"W": "win", "L": "loss", "D": "draw"}
FIELDS = ("played_on", "time_control", "user_color", "result", "termination", "opening", "plies", "castle_move",
          "first_user_costly_blunder_move", "user_costly_blunders", "opp_costly_blunders", "max_lead",
          "max_deficit", "san", "opponent_hash")


class ChessFileError(ValueError):
    pass


def hash_opponent(name, salt):
    """HMAC-SHA256 hex of the opponent's name under salt; None without a name or a salt."""
    if not name or not salt:
        return None
    return hmac.new(salt.encode(), str(name).encode(), hashlib.sha256).hexdigest()


def _text(value):
    value = None if value is None else str(value).strip()
    return value or None


def _int(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _color(value):
    value = (_text(value) or "").lower()
    return value if value in ("w", "b") else None


def _date(value):
    try:
        return datetime.datetime.strptime(value, "%Y.%m.%d").date()
    except (TypeError, ValueError):
        return None


def _base(game_id):
    return {"game_id": str(game_id), **{f: None for f in FIELDS}}


def parse_row(row, salt):
    out = _base(row[0])
    out.update(played_on=_date(row[1]), user_color=_color(row[2]), result=RESULTS.get(_text(row[3])),
               termination=_text(row[4]), time_control=_text(row[5]), opening=_text(row[6]),
               san=str(row[12]).split() or None if row[12] else None, opponent_hash=hash_opponent(row[13], salt))
    return out


def parse_object(obj, salt):
    out = _base(obj["id"])
    san = obj.get("san")
    out.update(user_color=_color(obj.get("user_color")), result=_text(obj.get("user_result")),
               opening=_text(obj.get("opening_name")), san=san if isinstance(san, list) and san else None,
               opponent_hash=hash_opponent(obj.get("opponent"), salt))
    for name in ("plies", "castle_move", "first_user_costly_blunder_move", "user_costly_blunders",
                 "opp_costly_blunders", "max_lead", "max_deficit"):
        out[name] = _int(obj.get(name))
    return out


def parse_games(text, salt=""):
    """List of chess_game field dicts (each with game_id) from the file's text; ChessFileError if unreadable."""
    try:
        data = json.loads(text)
        if isinstance(data, dict) and isinstance(data.get("json"), str):
            data = json.loads(data["json"])
    except json.JSONDecodeError as exc:
        raise ChessFileError(f"not valid JSON: {exc}") from exc
    if not isinstance(data, list):
        raise ChessFileError("expected a list of games (rows or objects)")
    games = []
    for i, item in enumerate(data):
        if isinstance(item, list) and len(item) == ROW_COLUMNS and item[0] not in (None, ""):
            games.append(parse_row(item, salt))
        elif isinstance(item, dict) and item.get("id") not in (None, ""):
            games.append(parse_object(item, salt))
        else:
            raise ChessFileError(f"item {i} is neither a {ROW_COLUMNS}-column row nor an object with an id")
    return games


def store_games(contributor, games):
    """{"created", "superseded", "skipped"} counts. Same game_id, same content: skipped. A game that
    exists already is superseded by the stored values plus the new non-null ones (nothing is lost)."""
    from django.db import transaction

    from ..models import ChessGame, Contributor, Supersession

    out = {"created": 0, "superseded": 0, "skipped": 0}
    with transaction.atomic():
        Contributor.objects.select_for_update().get(pk=contributor.pk)
        for fields in games:
            current = ChessGame.objects.current().filter(contributor=contributor, game_id=fields["game_id"]).first()
            if current is not None:
                fields = {k: (getattr(current, k) if v is None else v) for k, v in fields.items()}
            record = ChessGame(contributor=contributor, **fields)
            record.validate()
            cid = record.compute_cid()
            if current is not None and current.cid == cid:
                out["skipped"] += 1
                continue
            existing = ChessGame.objects.filter(cid=cid).first()
            if existing is not None:  # a revert to an earlier version of this game
                Supersession.record(current, existing, reason="chess re-import")
                out["superseded"] += 1
                continue
            record.save()
            if current is not None:
                Supersession.record(current, record, reason="chess re-import")
                out["superseded"] += 1
            else:
                out["created"] += 1
    return out


def flags(contributor):
    """Baseline and amber/red flag over current DATED games in date order (M2 logic, `twin_metrics.probes`).

    The first MIN_BASELINE dated games are the baseline, the rest are scored. Undated games are left out."""
    from ..models import ChessGame

    games = list(ChessGame.objects.current().filter(contributor=contributor, played_on__isnull=False)
                 .order_by("played_on", "game_id"))
    rows = [{m: getattr(g, m) for m, _ in probes.METRICS["chess_game"]} for g in games]
    n = probes.MIN_BASELINE
    result = probes.evaluate_kind("chess_game", rows[:n], rows[n:])
    result["n_undated"] = ChessGame.objects.current().filter(contributor=contributor, played_on__isnull=True).count()
    return result

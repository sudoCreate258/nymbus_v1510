# SPDX-License-Identifier: AGPL-3.0-or-later
"""Import chess games from the Twin Coach export as chess_game records (040).

    python manage.py import_chess_games --file data/inbox/chess-game-metrics.json

Both shapes of spec 026 R16 (game rows or per-game metric objects). Local file, no network. Re-import:
an unchanged game is skipped, a changed one supersedes the stored game.
"""
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core.models import Contributor
from core.services.chess import ChessFileError, flags, parse_games, store_games


class Command(BaseCommand):
    help = "Import chess games (rows or metric objects, JSON) as chess_game records."

    def add_arguments(self, parser):
        parser.add_argument("path", nargs="?", help="the JSON file (same as --file)")
        parser.add_argument("--file", dest="file", default=None, help="the JSON file")
        parser.add_argument("--contributor", default=None, help="default: TWIN_CONTRIBUTOR")

    def handle(self, *args, path, file, contributor, **options):
        path = file or path
        if not path:
            raise CommandError("Give the JSON file: --file <path>")
        handle = contributor or settings.TWIN_CONTRIBUTOR
        who = Contributor.objects.filter(handle=handle).first()
        if who is None:
            raise CommandError(f"Unknown contributor: {handle}")
        if not Path(path).is_file():
            raise CommandError(f"Not found: {path}")
        salt = settings.TWIN_HASH_SALT
        try:
            games = parse_games(Path(path).read_text(encoding="utf-8-sig"), salt)
        except ChessFileError as exc:
            raise CommandError(str(exc)) from exc
        if not salt:
            self.stderr.write("Warning: TWIN_HASH_SALT is not set; opponent_hash is stored empty.")
        counts = store_games(who, games)
        self.stdout.write(f"Chess: {len(games)} games for {who.handle}: {counts['created']} new, "
                          f"{counts['superseded']} updated (superseded), {counts['skipped']} unchanged.")
        result = flags(who)
        self.stdout.write(f"  dated games scored: {result['n_baseline'] + result['n_scored']} "
                          f"(undated, not scored: {result['n_undated']}); flag: {result['level']}.")

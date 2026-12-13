# SPDX-License-Identifier: AGPL-3.0-or-later
"""Owner erasure of dtom records in a time window (031 Part A). Dry run unless --yes.

    python manage.py erase_dtom --since 2026-11-28T09:00-05:00 --until 2026-11-28T12:00-05:00
    python manage.py erase_dtom --since ... --until ... --kinds twin_minute --yes

With --yes it also removes the erased records from the export copies in data/mcp/*.jsonl (the MCP server's
snapshots); the dry run lists them. Other copies (backups, files elsewhere) are not touched: see the output.
"""
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core.models import Contributor
from core.services.erasure import ERASABLE, ErasureError, erase, scrub_exports
from twin_metrics.dtom import DtomError, parse_time


class Command(BaseCommand):
    help = "Erase TWIN_CONTRIBUTOR's dtom records in [since, until). Dry run unless --yes."

    def add_arguments(self, parser):
        parser.add_argument("--since", required=True, help="ISO date-time with a time zone")
        parser.add_argument("--until", required=True, help="ISO date-time with a time zone (not included)")
        parser.add_argument("--kinds", default=",".join(ERASABLE))
        parser.add_argument("--dry-run", action="store_true", help="the default; shows what would be erased")
        parser.add_argument("--yes", action="store_true", help="really delete (and log one Erasure event per kind)")
        parser.add_argument("--exports-dir", default=None, help="export copies to scrub (default: data/mcp)")

    def handle(self, *args, since, until, kinds, dry_run, yes, exports_dir, **options):
        try:
            start, end = parse_time(since, "--since"), parse_time(until, "--until")
        except DtomError as exc:
            raise CommandError(str(exc))
        who = Contributor.objects.filter(handle=settings.TWIN_CONTRIBUTOR).first()
        if who is None:
            raise CommandError(f"Unknown contributor: {settings.TWIN_CONTRIBUTOR}")
        confirm = yes and not dry_run
        cids = []
        try:
            counts = erase(who, start, end, kinds=[k.strip() for k in kinds.split(",") if k.strip()], confirm=confirm,
                           cids_out=cids)
        except ErasureError as exc:
            raise CommandError(str(exc))
        listed = ", ".join(f"{n} {k}" for k, n in counts.items())
        folder = Path(exports_dir) if exports_dir else Path(settings.BASE_DIR) / "data" / "mcp"
        files = scrub_exports(cids, folder, apply=confirm)
        copies = ", ".join(f"{name} ({n} lines)" for name, n in files) or "none"
        if confirm:
            self.stdout.write(f"Erased for {who.handle} from {start.isoformat()} to {end.isoformat()}: {listed}. "
                              "One Erasure event per kind was logged.")
            self.stdout.write(f"Export copies in {folder} cleaned: {copies}.")
        else:
            self.stdout.write(f"DRY RUN, nothing deleted. Would erase for {who.handle}: {listed}. Add --yes to delete.")
            self.stdout.write(f"Export copies in {folder} that would be cleaned: {copies}.")
        self.stdout.write("Not touched: encrypted backup sets (kept up to 4 weeks by retention) and export or capture "
                          "files elsewhere (e.g. data/inbox, Downloads).")

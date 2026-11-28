# SPDX-License-Identifier: AGPL-3.0-or-later
"""Owner erasure of dtom records in a time window (031 Part A). Dry run unless --yes.

    python manage.py erase_dtom --since 2026-11-28T09:00-05:00 --until 2026-11-28T12:00-05:00
    python manage.py erase_dtom --since ... --until ... --kinds twin_minute --yes
"""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core.models import Contributor
from core.services.erasure import ERASABLE, ErasureError, erase
from twin_metrics.dtom import DtomError, parse_time


class Command(BaseCommand):
    help = "Erase TWIN_CONTRIBUTOR's dtom records in [since, until). Dry run unless --yes."

    def add_arguments(self, parser):
        parser.add_argument("--since", required=True, help="ISO date-time with a time zone")
        parser.add_argument("--until", required=True, help="ISO date-time with a time zone (not included)")
        parser.add_argument("--kinds", default=",".join(ERASABLE))
        parser.add_argument("--dry-run", action="store_true", help="the default; shows what would be erased")
        parser.add_argument("--yes", action="store_true", help="really delete (and log one Erasure event per kind)")

    def handle(self, *args, since, until, kinds, dry_run, yes, **options):
        try:
            start, end = parse_time(since, "--since"), parse_time(until, "--until")
        except DtomError as exc:
            raise CommandError(str(exc))
        who = Contributor.objects.filter(handle=settings.TWIN_CONTRIBUTOR).first()
        if who is None:
            raise CommandError(f"Unknown contributor: {settings.TWIN_CONTRIBUTOR}")
        confirm = yes and not dry_run
        try:
            counts = erase(who, start, end, kinds=[k.strip() for k in kinds.split(",") if k.strip()], confirm=confirm)
        except ErasureError as exc:
            raise CommandError(str(exc))
        listed = ", ".join(f"{n} {k}" for k, n in counts.items())
        if confirm:
            self.stdout.write(f"Erased for {who.handle} from {start.isoformat()} to {end.isoformat()}: {listed}. "
                              "One Erasure event per kind was logged.")
        else:
            self.stdout.write(f"DRY RUN, nothing deleted. Would erase for {who.handle}: {listed}. Add --yes to delete.")

# SPDX-License-Identifier: AGPL-3.0-or-later
"""Import daily summaries from Samsung Health's "Download personal data" export (031 Part C).

    python manage.py import_samsung_health data/inbox/samsunghealth_name_20261128/      (or the .zip)

Reads the CSV files only, locally (no network). One wearable_day per local date: the night is the
longest sleep that ended on that date. Re-import: an identical day is skipped; a different one
supersedes the stored day. A value the export does not contain is null, never derived.
"""
import zipfile
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core.models import Contributor, Supersession, WearableDay
from core.services.wearable import parse_export


def store_days(contributor, days):
    """{"created": n, "superseded": n, "skipped": n} for the parsed days (dicts of WearableDay fields)."""
    out = {"created": 0, "superseded": 0, "skipped": 0}
    with transaction.atomic():
        Contributor.objects.select_for_update().get(pk=contributor.pk)
        for fields in days:
            record = WearableDay(contributor=contributor, **fields)
            record.validate()
            cid = record.compute_cid()
            current = WearableDay.objects.current().filter(contributor=contributor, date=fields["date"]).first()
            if current is not None and current.cid == cid:
                out["skipped"] += 1
                continue
            existing = WearableDay.objects.filter(cid=cid).first()  # a revert to an earlier import of this date
            if existing is not None:
                Supersession.record(current, existing, reason="samsung health re-import")
                out["superseded"] += 1
                continue
            record.save()
            if current is not None:
                Supersession.record(current, record, reason="samsung health re-import")
                out["superseded"] += 1
            else:
                out["created"] += 1
    return out


def read_files(path):
    """{file name: text} of the CSV files in a folder (recursively) or a zip."""
    path = Path(path)
    if path.is_dir():
        return {p.name: p.read_text(encoding="utf-8-sig") for p in path.rglob("*.csv")}
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            return {Path(n).name: z.read(n).decode("utf-8-sig") for n in z.namelist() if n.endswith(".csv")}
    raise CommandError(f"{path} is neither a folder nor a zip file")


class Command(BaseCommand):
    help = "Import Samsung Health daily summaries (sleep, resting HR, HRV, steps) as wearable_day records."

    def add_arguments(self, parser):
        parser.add_argument("path", help="the unpacked export folder or its .zip")
        parser.add_argument("--contributor", default=None, help="default: TWIN_CONTRIBUTOR")

    def handle(self, *args, path, contributor, **options):
        handle = contributor or settings.TWIN_CONTRIBUTOR
        who = Contributor.objects.filter(handle=handle).first()
        if who is None:
            raise CommandError(f"Unknown contributor: {handle}")
        if not Path(path).exists():
            raise CommandError(f"Not found: {path}")
        days, notes = parse_export(read_files(path), who.tzinfo)
        if not days:
            raise CommandError("No sleep or step data found (expected com.samsung.* CSV files).")
        counts = store_days(who, days)
        self.stdout.write(f"Samsung Health: {len(days)} days for {who.handle}: {counts['created']} new, "
                          f"{counts['superseded']} updated (superseded), {counts['skipped']} unchanged.")
        for note in notes:
            self.stdout.write(f"  note: {note}")

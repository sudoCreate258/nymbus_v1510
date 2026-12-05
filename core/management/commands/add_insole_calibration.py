# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add one insole sensor calibration from bench test T-INS-1 (K3).

    python manage.py add_insole_calibration --device esp32-a1b2c3 --foot L --sensor heel --fw 0.1.0 \\
        --point none:0:310 --point phone:2.0:1850 --point bottle_500ml:4.9:2610 --point bottle_1l:9.8:3420

Each --point is LABEL:LOAD_N:RAW: the object, its load in newtons (weigh it: grams x 0.0098) and the raw reading in
serial-print mode with the object resting on the sensor. Nominal T-INS-1 loads: phone ~2 N, 500 ml bottle ~4.9 N,
1 L bottle ~9.8 N. At least 2 points; raw must rise with load. Writes one immutable insole_calibration record
(a re-calibration is a new record; the newest is used). --dry-run shows it without writing.
"""
import datetime

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from core.models import Contributor, InsoleCalibration
from core.services.records import save_record
from twin_metrics.insole import SENSORS


def parse_point(text):
    try:
        label, load, raw = text.split(":")
        return {"label": label, "load_n": float(load), "raw": int(raw)}
    except ValueError:
        raise CommandError(f"--point {text!r}: use LABEL:LOAD_N:RAW, e.g. bottle_1l:9.8:3420") from None


class Command(BaseCommand):
    help = "Add an insole sensor calibration (T-INS-1 loads and raw readings) as an insole_calibration record."

    def add_arguments(self, parser):
        parser.add_argument("--device", required=True)
        parser.add_argument("--foot", required=True, choices=["L", "R"])
        parser.add_argument("--sensor", required=True, choices=SENSORS)
        parser.add_argument("--fw", required=True, help="firmware version shown at boot, e.g. 0.1.0")
        parser.add_argument("--point", action="append", required=True, help="LABEL:LOAD_N:RAW (repeat)")
        parser.add_argument("--measured-at", help="ISO time (default: now)")
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **o):
        who = Contributor.objects.get(handle=settings.TWIN_CONTRIBUTOR)
        when = datetime.datetime.fromisoformat(o["measured_at"]) if o["measured_at"] else timezone.now()
        if timezone.is_naive(when):
            raise CommandError("--measured-at needs a time zone, e.g. 2026-12-05T15:00:00-05:00")
        cal = InsoleCalibration(contributor=who, device=o["device"], foot=o["foot"], sensor=o["sensor"],
                                fw_version=o["fw"], measured_at=when, points=[parse_point(p) for p in o["point"]])
        try:
            cal.full_clean(exclude=["cid"])
        except ValidationError as exc:
            raise CommandError(" ".join(exc.messages)) from None
        points = ", ".join(f"{p['label']} {p['load_n']} N = raw {p['raw']}" for p in cal.points)
        if o["dry_run"]:
            self.stdout.write(f"dry run, nothing written: {o['device']} {o['foot']} {o['sensor']}: {points}")
            return
        stored, _ = save_record(cal)
        self.stdout.write(f"calibration stored ({stored.cid[:16]}): {o['device']} {o['foot']} {o['sensor']}: {points}")

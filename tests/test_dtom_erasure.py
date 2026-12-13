"""031 Part A: owner erasure of dtom records. Synthetic fixtures only."""
import copy
import datetime
import json
from io import StringIO
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError, connection, transaction
from django.urls import reverse

from core.models import (Contributor, DailySnapshot, Erasure, ImmutableRecordError, PostureSample, Supersession,
                         TwinCapture, TwinMinute)
from core.services.erasure import erase
from core.services.records import save_record
from tests.test_export import seed

FIX = Path(__file__).resolve().parent / "fixtures"
MINUTE = json.loads((FIX / "twin_minute.SYNTHETIC.json").read_text("utf-8"))
CAPTURE = json.loads((FIX / "twin_capture.SYNTHETIC.json").read_text("utf-8"))
UTC = datetime.timezone.utc
T = datetime.datetime(2026, 11, 13, 15, 0, tzinfo=UTC)
MIN = datetime.timedelta(minutes=1)


def add_minute(who, start):
    doc = copy.deepcopy(MINUTE)
    doc["t_start"], doc["t_end"] = start.isoformat(), (start + MIN).isoformat()
    save_record(TwinMinute(contributor=who, source="dtom", t_start=start, t_end=start + MIN, data=doc))


@pytest.fixture
def people(db):
    from core.management.commands.import_twin_capture import import_capture
    mike = Contributor.objects.get(handle="mike")
    sam = Contributor.objects.create(handle="sam")
    for who in (mike, sam):
        for i in range(10):
            add_minute(who, T + i * MIN)  # 15:00 .. 15:09
        import_capture(CAPTURE, who)  # capture 15:30, samples 15:05 and 15:20
    seed(mike)  # other record kinds
    return mike, sam


def state(who):
    return {m.record_kind: m.objects.filter(contributor=who).count() for m in (TwinMinute, PostureSample, TwinCapture)}


def test_dry_run_deletes_nothing(people):
    mike, _ = people
    before = state(mike)
    assert erase(mike, T, T + 5 * MIN) == {"twin_minute": 5, "posture_sample": 0, "twin_capture": 0,
                                           "ground_truth_event": 0}  # bug 12: taps are erasable too
    out = StringIO()
    call_command("erase_dtom", "--since", T.isoformat(), "--until", (T + 5 * MIN).isoformat(), stdout=out)
    assert out.getvalue().startswith("DRY RUN, nothing deleted. Would erase for mike: 5 twin_minute")
    assert state(mike) == before and not Erasure.objects.exists()


def test_deletes_only_the_window_and_only_that_contributor(people):
    mike, sam = people
    sam_before = state(sam)
    out = StringIO()
    call_command("erase_dtom", "--since", (T + 2 * MIN).isoformat(), "--until", (T + 6 * MIN).isoformat(),
                 "--kinds", "twin_minute,posture_sample", "--yes", stdout=out)
    assert "Erased for mike" in out.getvalue() and "4 twin_minute, 1 posture_sample" in out.getvalue()
    left = sorted(m.t_start for m in TwinMinute.objects.filter(contributor=mike))
    assert left == [T, T + MIN] + [T + i * MIN for i in range(6, 10)]  # [since, until): 15:06 stays
    assert [s.label for s in PostureSample.objects.filter(contributor=mike)] == ["standing"]  # 15:20 stays
    assert TwinCapture.objects.filter(contributor=mike).count() == 1  # kind not asked for
    assert state(sam) == sam_before


def test_other_record_kinds_untouched(people):
    mike, _ = people
    snapshots = sorted(DailySnapshot.objects.values_list("cid", flat=True))
    corrections = Supersession.objects.count()
    erase(mike, T - datetime.timedelta(days=30), T + datetime.timedelta(days=30), confirm=True)
    assert state(mike) == {"twin_minute": 0, "posture_sample": 0, "twin_capture": 0}
    assert sorted(DailySnapshot.objects.values_list("cid", flat=True)) == snapshots
    assert Supersession.objects.count() == corrections


def test_the_erasure_event_is_written_without_content(people):
    mike, _ = people
    erase(mike, T, T + 3 * MIN, kinds=["twin_minute"], confirm=True)
    e = Erasure.objects.get()
    assert (e.contributor, e.kind, e.since, e.until, e.count) == (mike, "twin_minute", T, T + 3 * MIN, 3)
    assert {f.name for f in Erasure._meta.get_fields()} == {"id", "contributor", "at", "kind", "since", "until", "count"}
    with pytest.raises(ImmutableRecordError):
        e.delete()
    with pytest.raises(DatabaseError, match="append-only"):
        with transaction.atomic(), connection.cursor() as cur:
            cur.execute("UPDATE core_erasure SET count = 0")


def test_ordinary_delete_is_still_refused_everywhere_else(people):
    mike, _ = people
    for model in (TwinMinute, PostureSample, TwinCapture, DailySnapshot):
        with pytest.raises(ImmutableRecordError):
            model.objects.all().delete()
        with pytest.raises(ImmutableRecordError):
            model.objects.filter(contributor=mike).first().delete()
    # Raw SQL: without the erasure flag every table refuses; with it, a non-dtom table still refuses.
    for sql in ("DELETE FROM core_twinminute", "UPDATE core_twinminute SET source = 'x'"):
        with pytest.raises(DatabaseError, match="append-only"):
            with transaction.atomic(), connection.cursor() as cur:
                cur.execute(sql)
    for sql in ("DELETE FROM core_dailysnapshot", "UPDATE core_twinminute SET source = 'x'"):
        with pytest.raises(DatabaseError, match="append-only"):
            with transaction.atomic(), connection.cursor() as cur:
                cur.execute("SET LOCAL nymbus.erasure = 'on'")
                cur.execute(sql)
    assert TwinMinute.objects.filter(contributor=mike).count() == 10


def test_bad_arguments(people):
    with pytest.raises(CommandError, match="time zone"):
        call_command("erase_dtom", "--since", "2026-11-13T15:00", "--until", "2026-11-13T16:00", stdout=StringIO())
    with pytest.raises(CommandError, match="until must be after since"):
        call_command("erase_dtom", "--since", T.isoformat(), "--until", T.isoformat(), stdout=StringIO())
    with pytest.raises(CommandError, match="not erasable: daily_snapshot"):
        call_command("erase_dtom", "--since", T.isoformat(), "--until", (T + MIN).isoformat(),
                     "--kinds", "daily_snapshot", "--yes", stdout=StringIO())


def test_twin_page_button_has_a_confirm_step(client, people):
    mike, _ = people
    client.force_login(get_user_model().objects.create_user("owner", password="a-long-test-password"))
    local = T.astimezone(mike.tzinfo)  # 10:00 New York
    window = {"since": local.strftime("%Y-%m-%dT%H:%M"), "until": (local + 3 * MIN).strftime("%Y-%m-%dT%H:%M")}
    assert "Delete my minutes…" in client.get(reverse("ui:twin")).content.decode()
    confirm = client.post(reverse("ui:twin_erase"), window).content.decode()
    assert "Delete your dtom data?" in confirm and "3 twinminute" in confirm and "Delete 3 records" in confirm
    assert TwinMinute.objects.filter(contributor=mike).count() == 10  # the first POST changes nothing
    done = client.post(reverse("ui:twin_erase"), {**window, "confirm": "1"}, follow=True).content.decode()
    assert "Deleted: 3 twin minute" in done and TwinMinute.objects.filter(contributor=mike).count() == 7
    assert client.get(reverse("ui:twin_erase")).status_code == 405
    bad = client.post(reverse("ui:twin_erase"), {"since": "", "until": ""}, follow=True).content.decode()
    assert "Nothing deleted: pick a start and an end." in bad

"""031 Part C: Samsung Health daily summaries -> wearable_day. Synthetic CSV fixtures only, no network."""
import datetime
import shutil
import socket
import zipfile
from decimal import Decimal
from io import StringIO
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import reverse

from core.models import Contributor, Supersession, WearableDay

FIX = Path(__file__).resolve().parent / "fixtures" / "samsung_health.SYNTHETIC"
UTC = datetime.timezone.utc


@pytest.fixture
def mike(db):
    return Contributor.objects.get(handle="mike")


def run(path):
    out = StringIO()
    call_command("import_samsung_health", str(path), stdout=out)
    return out.getvalue()


def test_import_reads_sleep_stages_hrv_resting_hr_and_steps(mike):
    out = run(FIX)
    assert "Samsung Health: 2 days for mike: 2 new, 0 updated (superseded), 0 unchanged." in out
    night = WearableDay.objects.get(date=datetime.date(2026, 11, 28))
    assert night.sleep_start == datetime.datetime(2026, 11, 28, 4, 10, tzinfo=UTC)  # the night, not the nap
    assert night.sleep_end == datetime.datetime(2026, 11, 28, 11, 40, tzinfo=UTC)
    assert night.stages_min == {"awake": 20, "light": 180, "deep": 90, "rem": 160}
    assert night.sleep_total_min == 450 - 20 and night.steps == 8800
    assert night.resting_hr == 54 and night.hrv_ms == Decimal("48.2")  # 48.25 kept to one decimal as Python rounds it
    first = WearableDay.objects.get(date=datetime.date(2026, 11, 27))
    assert first.steps == 7400  # source_type -2 (all devices) wins over a single device
    assert first.stages_min is None and first.resting_hr is None and first.hrv_ms is None  # not exported for that day
    assert first.sleep_total_min == 450


def test_reimport_is_idempotent_and_a_changed_day_supersedes(mike, tmp_path):
    run(FIX)
    cids = sorted(WearableDay.objects.values_list("cid", flat=True))
    assert "0 new, 0 updated (superseded), 2 unchanged." in run(FIX)
    assert sorted(WearableDay.objects.values_list("cid", flat=True)) == cids
    changed = tmp_path / "export"
    shutil.copytree(FIX, changed)
    steps = changed / "com.samsung.shealth.step_daily_trend.20261128120000.csv"
    steps.write_text(steps.read_text(encoding="utf-8").replace("8800", "9100"), encoding="utf-8")
    assert "0 new, 1 updated (superseded), 1 unchanged." in run(changed)
    current = WearableDay.objects.current().get(date=datetime.date(2026, 11, 28))
    assert current.steps == 9100 and WearableDay.objects.count() == 3 and Supersession.objects.count() == 1
    assert WearableDay.objects.current().count() == 2  # still one current record per date


def test_missing_columns_and_files_become_null(mike, tmp_path):
    only_sleep = tmp_path / "export"
    only_sleep.mkdir()
    (only_sleep / "com.samsung.shealth.sleep.1.csv").write_text(
        "com.samsung.shealth.sleep,6311007,3\nstart_time,end_time\n2026-11-28 04:00:00.000,2026-11-28 11:00:00.000\n",
        encoding="utf-8")
    out = run(only_sleep)
    assert "note: no resting heart rate column" in out and "note: no HRV (rmssd) file" in out
    d = WearableDay.objects.get()
    assert (d.stages_min, d.resting_hr, d.hrv_ms, d.steps) == (None, None, None, None)
    assert d.sleep_total_min == 420 and d.date == datetime.date(2026, 11, 28)  # 06:00 New York (no offset: contributor zone)
    empty = tmp_path / "nothing"
    empty.mkdir()
    with pytest.raises(CommandError, match="No sleep or step data"):
        run(empty)
    with pytest.raises(CommandError, match="Not found"):
        run(tmp_path / "missing")


def test_zip_works_and_no_network(mike, tmp_path, monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("network call")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    archive = tmp_path / "samsunghealth_SYNTHETIC.zip"
    with zipfile.ZipFile(archive, "w") as z:
        for p in FIX.iterdir():
            z.write(p, f"samsunghealth_SYNTHETIC/{p.name}")
    assert "2 new" in run(archive)


def test_twin_page_shows_the_night_before(client, mike):
    run(FIX)
    client.force_login(get_user_model().objects.create_user("owner", password="a-long-test-password"))
    html = client.get(reverse("ui:twin") + "?day=2026-11-28").content.decode()
    assert "Night before" in html and "7 h 10 min" in html and "resting heart rate 54" in html
    assert "HRV 48" in html and "23:10" in html and "06:40" in html
    other = client.get(reverse("ui:twin") + "?day=2026-11-20").content.decode()
    assert "No watch night recorded for this day." in other

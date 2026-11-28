"""031 Part B: /twin/ refreshes from /twin/data.json. Synthetic fixtures only."""
import copy
import datetime
import json
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse

from core.models import Contributor, TwinMinute
from core.services.records import save_record

MINUTE = json.loads((Path(__file__).resolve().parent / "fixtures" / "twin_minute.SYNTHETIC.json").read_text("utf-8"))
UTC = datetime.timezone.utc
T = datetime.datetime(2026, 11, 13, 15, 5, tzinfo=UTC)  # 10:05 New York
DAY = "2026-11-13"
EXTRAS = {"activity": "typing", "lower_body": {"knee_angle": None, "crossed": True}, "relief": [1, None],
          "free_stretch": {"ham": 62.5}, "net": {"rtt_ms": 18}, "drive": None}


def add(who, start, **extra):
    doc = copy.deepcopy(MINUTE)
    doc["t_start"], doc["t_end"] = start.isoformat(), (start + datetime.timedelta(minutes=1)).isoformat()
    doc.update(extra)
    save_record(TwinMinute(contributor=who, source="dtom", t_start=start, t_end=start + datetime.timedelta(minutes=1),
                           data=doc))


@pytest.fixture
def client_in(client, db):
    client.force_login(get_user_model().objects.create_user("owner", password="a-long-test-password"))
    return client


def data(client):
    resp = client.get(reverse("ui:twin_data") + f"?day={DAY}")
    assert resp.status_code == 200 and resp["Cache-Control"] == "no-store"
    return resp.json()


def test_only_the_owners_contributor(client_in):
    mike = Contributor.objects.get(handle="mike")
    sam = Contributor.objects.create(handle="sam")
    add(mike, T)
    for i in range(3):
        add(sam, T + datetime.timedelta(minutes=i))
    d = data(client_in)
    assert d["contributor"] == "mike" and d["summary"]["minutes"] == 1 and len(d["rows"]) == 1
    assert d["rows"][0]["time"] == "10:05" and d["label"] == "estimated by dtom, not a clinical measurement"
    assert Client().get(reverse("ui:twin_data")).status_code == 403  # same login as the page


def test_extra_fields_pass_through(client_in):
    mike = Contributor.objects.get(handle="mike")
    add(mike, T, activity="reading", net={"rtt_ms": 40})
    add(mike, T + datetime.timedelta(minutes=1), **EXTRAS)
    d = data(client_in)
    assert d["rows"][0]["extras"] == {"activity": "reading", "net": {"rtt_ms": 40}}
    assert d["rows"][1]["extras"] == EXTRAS and d["extras"] == EXTRAS  # newest value of each, as given
    html = client_in.get(reverse("ui:twin") + f"?day={DAY}").content.decode()
    assert "<dt>free_stretch</dt><dd><code>{&quot;ham&quot;: 62.5}</code></dd>" in html
    assert "<dt>drive</dt><dd><code>null</code></dd>" in html
    assert 'id="twin-live"' in html and '/static/ui/twin.js' in html and f"/twin/data.json?day={DAY}" in html


def test_nulls_stay_nulls(client_in):
    mike = Contributor.objects.get(handle="mike")
    add(mike, T, **EXTRAS)
    d = data(client_in)
    row = d["rows"][0]
    assert row["load_pct_avg"]["back"] is None and d["summary"]["load_avg"]["back"] is None
    assert row["extras"]["lower_body"]["knee_angle"] is None and row["extras"]["drive"] is None
    assert d["summary"]["fatigue_max"]["back"] is None and d["spark"]["back"] == []


def test_empty_day_and_bad_day(client_in):
    d = data(client_in)
    assert d["summary"]["minutes"] == 0 and d["rows"] == [] and d["extras"] == {}
    assert client_in.get(reverse("ui:twin_data") + "?day=nope").status_code == 200
    assert client_in.post(reverse("ui:twin_data")).status_code == 405

"""028 Part C v0: region insights against the owner's own baseline. Synthetic minutes only (generated here);
the tests check plumbing and states, never tune the rule's numbers."""
import copy
import datetime
import json
from pathlib import Path

from django.urls import reverse

from core.models import Contributor
from tests.test_twin_page import client_in, store  # noqa: F401  (fixture + helper)
from twin_metrics import insights as ins

MINUTE = json.loads((Path(__file__).resolve().parent / "fixtures" / "twin_minute.SYNTHETIC.json").read_text("utf-8"))
UTC = datetime.timezone.utc
DAY = datetime.date(2026, 1, 10)


def minute(t, neck=10.0, version="v5", act="sitting", **extra):
    d = copy.deepcopy(MINUTE)
    d.update(t_start=t.isoformat().replace("+00:00", "Z"),
             t_end=(t + datetime.timedelta(minutes=1)).isoformat().replace("+00:00", "Z"), version=version, activity=act)
    d["load_pct_avg"]["neck"] = neck
    d.update(extra)
    return d


def day_of(date, n=30, start_h=14, **kw):
    t0 = datetime.datetime.combine(date, datetime.time(start_h), tzinfo=UTC)
    return [minute(t0 + datetime.timedelta(minutes=i), **kw) for i in range(n)]


def baseline_days(k, neck_cycle=(9.0, 10.0, 11.0)):
    out = []
    for i in range(k):
        for j, m in enumerate(day_of(DAY - datetime.timedelta(days=i + 1))):
            m["load_pct_avg"]["neck"] = neck_cycle[j % len(neck_cycle)]
            out.append(m)
    return out


def test_forming_until_three_earlier_days():
    r = ins.insights(baseline_days(2) + day_of(DAY), DAY, UTC)
    assert r["forming"] is True and r["baseline_days"] == 2 and r["needed_days"] == 3 and r["rows"] == []
    assert r["groups"]["load"]["forming"] and r["groups"]["seated"]["baseline_days"] == 2
    assert ins.insights([], DAY, UTC)["baseline_days"] == 0


def test_gap_records_never_count_and_versions_follow_the_region():
    gaps = [minute(datetime.datetime.combine(DAY - datetime.timedelta(days=d), datetime.time(9), tzinfo=UTC),
                   gap_reason=reason) for d, reason in ((1, "stopped"), (2, "hidden"), (3, "no_detection"))]
    v2 = day_of(DAY - datetime.timedelta(days=6), version="v2")
    v3 = day_of(DAY - datetime.timedelta(days=5), version="v3")
    v4 = day_of(DAY - datetime.timedelta(days=4), version="v4")
    r = ins.insights(baseline_days(2) + gaps + v2 + v3 + v4 + day_of(DAY), DAY, UTC)
    assert r["gap_minutes"] == 3 and r["other_version_minutes"] == 30  # v2 only
    assert r["groups"]["load"] == {"versions": "v3–v5", "baseline_days": 4, "forming": False}  # 2 v5 days + v3 + v4
    assert r["groups"]["seated"] == {"versions": "v5", "baseline_days": 2, "forming": True}  # v5 only
    assert {row["region"] for row in r["rows"]} <= {"neck", "back", "shoulders"} and r["rows"]


def test_hip_flexors_use_v5_minutes_only():
    lb = {"hip_flexor_pct": 20, "legs_still_pct": None, "rounded_s": None}
    old = [m for k in (1, 2, 3) for m in day_of(DAY - datetime.timedelta(days=k), version="v4", lower_body=lb)]
    new = [m for k in (4, 5, 6) for m in day_of(DAY - datetime.timedelta(days=k), lower_body={**lb, "hip_flexor_pct": 50})]
    today = day_of(DAY, lower_body={**lb, "hip_flexor_pct": 50})
    hip = next(row for row in ins.insights(old + new + today, DAY, UTC)["rows"] if row["region"] == "hip_flexors")
    assert hip["versions"] == "v5" and hip["baseline"]["median"] == 50 and hip["baseline"]["days"] == 3


def test_comparison_per_region_and_activity_and_hypothesis_after_a_long_run():
    today = day_of(DAY, n=12, neck=30.0) + day_of(DAY, n=5, start_h=16, neck=10.0, act="standdesk")
    r = ins.insights(baseline_days(3) + today, DAY, UTC)
    assert r["forming"] is False and r["rule"] == {"spreads": 2, "run_min": 10, "tuned": False}
    neck = {row["activity"]: row for row in r["rows"] if row["region"] == "neck"}
    sit = neck["sitting"]
    assert sit["baseline"]["median"] == 10.0 and sit["baseline"]["days"] == 3 and sit["limit"] == 12.0
    assert sit["today_median"] == 30.0 and sit["longest_run"] == 12
    assert sit["flag"]["label"] == "hypothesis" and "12 minutes in a row" in sit["flag"]["text"]
    assert sit["flag"]["evidence"]["baseline_minutes"] == 90
    assert neck["standdesk"]["baseline"] is None and neck["standdesk"]["flag"] is None  # no standing baseline
    assert "no baseline" in neck["standdesk"]["note"]


def test_a_short_run_is_not_a_hypothesis_and_nulls_break_runs():
    today = day_of(DAY, n=9, neck=30.0) + [minute(datetime.datetime(2026, 1, 10, 14, 9, tzinfo=UTC), neck=None)] \
        + day_of(DAY, n=9, start_h=15, neck=30.0)
    sit = next(row for row in ins.insights(baseline_days(3) + today, DAY, UTC)["rows"]
               if row["region"] == "neck" and row["activity"] == "sitting")
    assert sit["minutes_above"] == 18 and sit["longest_run"] == 9 and sit["flag"] is None


def test_regions_read_from_the_minute():
    d = minute(datetime.datetime(2026, 1, 10, 14, tzinfo=UTC),
               lower_body={"hip_flexor_pct": 80, "legs_still_pct": None, "rounded_s": 12})
    d["load_pct_avg"].update(shL=3.0, shR=7.5)
    assert ins.region_value(d, "shoulders") == 7.5 and ins.region_value(d, "hip_flexors") == 80
    assert ins.region_value(d, "calves") is None and ins.region_value(d, "lumbar") == 12
    assert ins.region_value(minute(datetime.datetime(2026, 1, 10, tzinfo=UTC)), "hip_flexors") is None


def test_page_shows_forming_state_then_comparison(client_in):  # noqa: F811
    mike = Contributor.objects.get(handle="mike")
    url = reverse("ui:twin_insights") + f"?day={DAY.isoformat()}"
    for d in day_of(DAY, n=12, neck=30.0):
        store(mike, d)
    html = client_in.get(url).content.decode()
    assert "baseline forming: 0 of 3 days." in html and "not a diagnosis" in html and "v3–v5" in html
    for d in baseline_days(3):
        store(mike, d)
    html = client_in.get(url).content.decode()
    assert 'id="insights-table"' in html and "hypothesis:" in html and "not tuned yet" in html
    for word in ("diagnos", "injur", "disease"):
        assert word not in html.replace("not a diagnosis", "")
    assert reverse("ui:twin_insights") in client_in.get(reverse("ui:twin") + f"?day={DAY.isoformat()}").content.decode()

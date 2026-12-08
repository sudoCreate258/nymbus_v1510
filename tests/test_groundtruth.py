"""Bug 12: sit/stand ground truth. ground_truth_event records, POST /api/twin/groundtruth, erasure and export, and
tools.sitstand_report (per-minute agreement, confusion matrix, missed transitions). Synthetic values only."""
import datetime
import json
from pathlib import Path

import pytest
from django.db import DatabaseError, connection, transaction
from django.test import Client

from core.models import Contributor, GroundTruthEvent, ImmutableRecordError, TwinMinute
from core.services.erasure import erase
from core.services.export import export_lines
from core.services.groundtruth import store_event
from tools import sitstand_report as ssr
from twin_metrics import groundtruth as gt

URL = "/api/twin/groundtruth"
TOKEN = "test-only-token-" + "g" * 30
UTC = datetime.timezone.utc
NY = __import__("zoneinfo").ZoneInfo("America/New_York")
T0 = datetime.datetime(2026, 11, 20, 15, 0, tzinfo=UTC)  # 10:00 in New York


def tap(label, minutes=0.0, seconds=0):
    return {"schema": gt.SCHEMA, "source": "dtom", "label": label,
            "at": (T0 + datetime.timedelta(minutes=minutes, seconds=seconds)).isoformat()}


def minute(i, sit, stand, gap=None):
    start = T0 + datetime.timedelta(minutes=i)
    doc = {"t_start": start.isoformat(), "t_end": (start + datetime.timedelta(minutes=1)).isoformat(),
           "posture": {"sitting_s": sit, "standing_s": stand}}
    if gap:
        doc["gap_reason"] = gap
    return doc


@pytest.fixture
def on(settings, db):
    settings.DTOM_INGEST_TOKEN = TOKEN
    return Client(enforce_csrf_checks=True)


def post(client, doc, token=TOKEN, origin=None, raw=None, content_type="application/json"):
    headers = {"HTTP_X_NYMBUS_TOKEN": token} if token is not None else {}
    if origin:
        headers["HTTP_ORIGIN"] = origin
    return client.post(URL, raw if raw is not None else json.dumps(doc), content_type=content_type, **headers)


# --- plain checks (no database) ----------------------------------------------------------------------------------

def test_valid_tap():
    assert gt.check_event(tap("stand")) == ("stand", T0)


@pytest.mark.parametrize("change", [
    {"schema": "nymbus.twin_minute.v1"}, {"source": "phone"}, {"label": "lying"}, {"at": "2026-11-20T15:00:00"},
    {"at": "yesterday"}, {"at": "2025-06-01T00:00:00+00:00"}, {"at": "2099-01-01T00:00:00+00:00"}, {"extra": 1},
])
def test_invalid_taps_are_refused(change):
    with pytest.raises(gt.GroundTruthError):
        gt.check_event({**tap("sit"), **change})


# --- records and the endpoint ------------------------------------------------------------------------------------

def test_tap_is_stored_as_its_own_record_and_no_minute(on):
    r = post(on, tap("sit"), origin="http://127.0.0.1:8765")
    assert r.status_code == 201 and r["Access-Control-Allow-Origin"] == "http://127.0.0.1:8765"
    ev = GroundTruthEvent.objects.get()
    assert (ev.label, ev.at, ev.source, ev.cid) == ("sit", T0, "dtom", r.json()["cid"])
    assert TwinMinute.objects.count() == 0


def test_resend_is_a_duplicate_and_another_label_a_conflict(on):
    assert post(on, tap("sit")).status_code == 201
    assert post(on, tap("sit")).json()["outcome"] == "duplicate"
    assert post(on, tap("stand")).status_code == 409
    assert GroundTruthEvent.objects.count() == 1


def test_auth_origin_size_type_and_preflight(on, settings):
    assert post(on, tap("sit"), token="wrong").status_code == 401
    assert post(on, tap("sit"), token=None).status_code == 401
    assert post(on, tap("sit"), origin="https://evil.example").status_code == 403
    assert post(on, None, raw="x" * 5000).status_code == 413
    assert post(on, tap("sit"), content_type="text/plain").status_code == 415
    assert post(on, None, raw="{").status_code == 400
    assert post(on, {**tap("sit"), "label": "nap"}).status_code == 400
    assert on.get(URL).status_code == 405
    pre = on.options(URL, HTTP_ORIGIN="http://localhost:8765")
    assert pre.status_code == 204 and "X-Nymbus-Token" in pre["Access-Control-Allow-Headers"]
    settings.DTOM_INGEST_TOKEN = ""
    assert post(on, tap("sit")).status_code == 503
    assert GroundTruthEvent.objects.count() == 0


def test_records_are_immutable_and_erasable_by_the_owner(db):
    mike = Contributor.objects.get(handle="mike")
    store_event(tap("sit"), mike)
    store_event(tap("stand", 5), mike)
    ev = GroundTruthEvent.objects.first()
    with pytest.raises(ImmutableRecordError):
        ev.delete()
    with pytest.raises(DatabaseError, match="append-only"):
        with transaction.atomic(), connection.cursor() as cur:
            cur.execute('DELETE FROM "core_groundtruthevent"')
    since, until = T0 - datetime.timedelta(hours=1), T0 + datetime.timedelta(hours=1)
    assert erase(mike, since, until, kinds=["ground_truth_event"]) == {"ground_truth_event": 2}  # dry run
    assert GroundTruthEvent.objects.count() == 2
    erase(mike, since, until, kinds=["ground_truth_event"], confirm=True)
    assert GroundTruthEvent.objects.count() == 0


def test_export_carries_taps_and_the_report_reads_it(db, tmp_path, capsys):
    mike = Contributor.objects.get(handle="mike")
    from core.services.records import save_record
    base = json.loads((Path(__file__).resolve().parent / "fixtures" / "twin_minute.SYNTHETIC.json").read_text("utf-8"))
    for i in range(12):
        doc = {**base, **minute(i, 60, 0)}
        save_record(TwinMinute(contributor=mike, source="dtom", t_start=datetime.datetime.fromisoformat(doc["t_start"]),
                               t_end=datetime.datetime.fromisoformat(doc["t_end"]), data=doc))
    store_event(tap("sit"), mike)
    store_event(tap("off", 12), mike)
    path = tmp_path / "export.jsonl"
    path.write_text("\n".join(export_lines(mike)) + "\n", encoding="utf-8")
    assert sum('"ground_truth_event"' in line for line in path.read_text().splitlines()) == 2
    assert ssr.main([str(path), "--date", "2026-11-20"]) == 0
    out = capsys.readouterr().out
    assert "agreement 100.0 %" in out and "verdict: PASS" in out and "scored minutes 12" in out


# --- tools.sitstand_report ---------------------------------------------------------------------------------------

def run(minutes, taps, **kw):
    return ssr.report(minutes, taps, NY, **kw)


def test_all_agree_passes():
    r = run([minute(i, 60, 0) for i in range(10)] + [minute(i, 0, 60) for i in range(10, 20)],
            [tap("sit"), tap("stand", 10), tap("off", 20)])
    assert r["verdict"] == "PASS" and r["agreement"] == 1.0 and r["scored_minutes"] == 20
    assert r["confusion"] == {"sit": {"sit": 10, "stand": 0, "none": 0}, "stand": {"sit": 0, "stand": 10, "none": 0}}
    assert r["transitions"] == 1 and r["missed_transitions"] == []


def test_stuck_seated_fails_and_lists_the_missed_transition():
    # bug 12: dtom stays "sitting" after the owner stands up at 10:10:20
    r = run([minute(i, 60, 0) for i in range(20)], [tap("sit"), tap("stand", 10, 20), tap("off", 20)])
    assert r["verdict"] == "FAIL" and r["agreement"] == 0.5
    assert r["confusion"]["stand"]["sit"] == 10
    assert r["missed_transitions"] == [{"at": "2026-11-20T10:10:20-05:00", "from": "sit", "to": "stand",
                                        "dtom": ["sit", "sit", "sit"]}]
    assert "missed 2026-11-20T10:10:20-05:00  sit -> stand" in ssr.render(r)


def test_late_switch_within_the_window_is_found():
    mins = [minute(i, 60, 0) for i in range(12)] + [minute(i, 0, 60) for i in range(12, 20)]
    r = run(mins, [tap("sit"), tap("stand", 10), tap("off", 20)], window=2)
    assert r["missed_transitions"] == [] and r["agreement"] == 0.9 and r["verdict"] == "PASS"
    assert run(mins, [tap("sit"), tap("stand", 10), tap("off", 20)], window=1)["missed_transitions"]


def test_gap_and_unseen_minutes_count_against_dtom_and_untapped_minutes_are_not_scored():
    mins = [minute(0, 60, 0), minute(1, 0, 0), minute(2, 0, 0, gap="hidden"), minute(3, 60, 0), minute(4, 60, 0)]
    r = run(mins, [tap("sit"), tap("off", 3)], min_minutes=1)
    assert r["scored_minutes"] == 3 and r["confusion"]["sit"] == {"sit": 1, "stand": 0, "none": 2}
    assert r["agreement"] == round(1 / 3, 4) and r["agreement_when_seen"] == 1.0


def test_minute_needs_30_s_of_truth_and_the_majority_wins():
    assert run([minute(0, 60, 0)], [tap("sit", 0, 40), tap("off", 1)], min_minutes=1)["scored_minutes"] == 0
    r = run([minute(0, 20, 40)], [tap("sit"), tap("stand", 0, 20), tap("off", 1)], min_minutes=1)
    assert r["confusion"]["stand"]["stand"] == 1


def test_forgotten_stop_holds_at_most_hold_max_and_few_minutes_is_insufficient():
    r = run([minute(i, 60, 0) for i in range(30)], [tap("sit")], hold_max_min=5, min_minutes=10)
    assert r["scored_minutes"] == 5 and r["verdict"] == "INSUFFICIENT"


def test_date_filter_uses_local_days():
    r = run([minute(0, 60, 0)], [tap("sit"), tap("off", 1)], day=datetime.date(2026, 11, 21), min_minutes=1)
    assert r["minutes"] == 0 and r["taps"] == 0


def test_cli_errors(tmp_path, capsys):
    assert ssr.main([str(tmp_path / "missing.jsonl")]) == 2
    bad = tmp_path / "bad.jsonl"
    bad.write_text('{"type": "nope"}\n')
    assert ssr.main([str(bad)]) == 2
    assert "sitstand_report:" in capsys.readouterr().err


def test_p1_checklist_requires_the_rom_body_model():
    text = (Path(__file__).resolve().parent.parent / "docs" / "research" / "p1-capture.md").read_text("utf-8")
    assert "ROM body model on" in text and "range_of_motion_deg" in text and "ROM joints" in text


def test_minute_version_untouched_by_ground_truth():
    html = (Path(__file__).resolve().parent.parent / "apps" / "dtom" / "index.html").read_text("utf-8")
    assert "const MINUTE_VERSION='v5';" in html
    assert "api/twin/groundtruth" in html and "nymbus.ground_truth.v1" in html

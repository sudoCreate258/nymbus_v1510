"""K3 insole adapter: insole_batch / insole_calibration records, POST /api/twin/insole, dtom's /api/insole forward,
force estimates from T-INS-1 calibration. Synthetic values only (fixtures/insole_batch.SYNTHETIC.json)."""
import copy
import importlib.util
import json
import threading
from http.server import ThreadingHTTPServer
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import CommandError, call_command
from django.test import Client

from core.models import Contributor, InsoleBatch, InsoleCalibration, TwinMinute
from core.services.insole import batch_forces, store_batch
from twin_metrics import insole as ins

ROOT = Path(__file__).resolve().parent.parent
BATCH = json.loads((ROOT / "tests" / "fixtures" / "insole_batch.SYNTHETIC.json").read_text("utf-8"))
URL = "/api/twin/insole"
TOKEN = "test-only-token-" + "y" * 30
POINTS = [{"label": "none", "load_n": 0.0, "raw": 300}, {"label": "phone", "load_n": 2.0, "raw": 1800},
          {"label": "bottle_500ml", "load_n": 4.9, "raw": 2600}, {"label": "bottle_1l", "load_n": 9.8, "raw": 3400}]


@pytest.fixture
def on(settings, db):
    settings.DTOM_INGEST_TOKEN = TOKEN
    return Client(enforce_csrf_checks=True)


def post(client, doc=BATCH, token=TOKEN, origin=None, raw=None, content_type="application/json"):
    headers = {"HTTP_X_NYMBUS_TOKEN": token} if token is not None else {}
    if origin:
        headers["HTTP_ORIGIN"] = origin
    return client.post(URL, raw if raw is not None else json.dumps(doc), content_type=content_type, **headers)


# --- plain checks (no database) ----------------------------------------------------------------------------------
def test_fixture_is_a_valid_batch():
    [(fw, packets)] = ins.check_batch(BATCH)
    assert fw == "0.1.0" and [p["seq"] for p in packets] == [0, 1, 2, 3, 4]
    assert set(packets[0]) == {"seq", "t_ms", "t_recv", "raw", "sat"}  # device/foot/fw are on the record


@pytest.mark.parametrize("change, error", [
    (lambda d: d.update(schema="x"), "schema"),
    (lambda d: d.update(foot="X"), "foot"),
    (lambda d: d.update(packets=[]), "packets"),
    (lambda d: d["packets"][0].update(raw=[4096, 1]), "raw"),
    (lambda d: d["packets"][0].update(sat=[0, 0], raw=[4095, 1]), "sat"),
    (lambda d: d["packets"][0].update(device="esp32-other"), "device and foot"),
    (lambda d: d["packets"][0].update(raw=[1], sat=[0]), "same number"),
    (lambda d: d["packets"][0].pop("t_recv"), "t_recv"),
    (lambda d: d["packets"][0].update(fw_version='0.1"0'), "fw_version"),
])
def test_invalid_batches_are_refused(change, error):
    doc = copy.deepcopy(BATCH)
    change(doc)
    with pytest.raises(ins.InsoleError, match=error):
        ins.check_batch(doc)


def test_a_board_flashed_mid_batch_gives_one_group_per_firmware():
    doc = copy.deepcopy(BATCH)
    for p in doc["packets"][3:]:
        p["fw_version"] = "0.2.0"
    assert [(fw, len(g)) for fw, g in ins.check_batch(doc)] == [("0.1.0", 3), ("0.2.0", 2)]


def test_force_is_an_estimate_by_straight_lines_and_never_extrapolated():
    f = ins.force_estimate(2200, POINTS, "esp32-a1b2c3", "0.1.0", "cid-x")
    assert f == {"value_n": 3.45, "estimate": True, "device": "esp32-a1b2c3", "fw_version": "0.1.0", "raw": 2200,
                 "calibration_cid": "cid-x", "flag": None}
    assert ins.force_estimate(3400, POINTS, "d", "v")["value_n"] == 9.8
    for raw, flag in ((4095, "saturated"), (3500, "above_calibration"), (100, "below_calibration")):
        out = ins.force_estimate(raw, POINTS, "d", "v")
        assert out["value_n"] is None and out["flag"] == flag and out["estimate"] is True
    assert ins.force_estimate(1000, None, "d", "v")["flag"] == "uncalibrated"


def test_calibration_points_must_rise_with_load():
    assert [p["load_n"] for p in ins.check_points(list(reversed(POINTS)))] == [0.0, 2.0, 4.9, 9.8]
    for bad in ([POINTS[0]], [POINTS[0], {**POINTS[1], "raw": 200}], [POINTS[0], {**POINTS[1], "raw": 4095}],
                [POINTS[0], {**POINTS[1], "load_n": -1}], [POINTS[0], {**POINTS[1], "extra": 1}]):
        with pytest.raises(ins.InsoleError):
            ins.check_points(bad)
    assert set(ins.T_INS_1) == {"none", "phone", "bottle_500ml", "bottle_1l"}  # the T-INS-1 bench loads


# --- POST /api/twin/insole ----------------------------------------------------------------------------------------
def test_good_post_stores_an_estimate_tagged_record_and_no_minute(on):
    resp = post(on)
    assert resp.status_code == 201 and resp.json()["outcome"] == "created" and resp["Cache-Control"] == "no-store"
    b = InsoleBatch.objects.get()
    assert (b.device, b.foot, b.fw_version, b.estimate, b.source) == ("esp32-a1b2c3", "L", "0.1.0", True, "insole_relay")
    assert b.contributor.handle == "mike" and b.cid == resp.json()["cids"][0]
    assert b.t_first.isoformat() == "2026-01-12T15:00:00+00:00" and len(b.packets) == 5
    assert not TwinMinute.objects.exists()  # insoles are their own stream, never minutes


def test_resend_is_a_duplicate_and_different_content_a_conflict(on):
    assert post(on).status_code == 201
    again = post(on)
    assert again.status_code == 200 and again.json()["outcome"] == "duplicate"
    other = copy.deepcopy(BATCH)
    other["packets"][1]["raw"] = [1111, 2222]
    assert post(on, doc=other).status_code == 409
    assert InsoleBatch.objects.count() == 1


def test_auth_origin_size_and_type(on, settings):
    assert post(on, token="wrong").status_code == 401
    assert post(on, token=None).status_code == 401
    assert post(on, origin="http://127.0.0.1:8765").status_code == 403  # no browser, not even dtom's page
    assert post(on, raw="x" * (64 * 1024 + 1)).status_code == 413
    assert post(on, content_type="text/plain").status_code == 415
    assert post(on, raw="{not json").status_code == 400
    bad = copy.deepcopy(BATCH)
    bad["packets"][0]["raw"] = [5000, 1]
    assert post(on, doc=bad).status_code == 400
    assert on.get(URL, HTTP_X_NYMBUS_TOKEN=TOKEN).status_code == 405
    settings.DTOM_INGEST_TOKEN = ""
    assert post(on, token="").status_code == 503
    assert not InsoleBatch.objects.exists()


def test_bad_token_is_logged_without_the_token(on, caplog):
    post(on, token="SYNTHETIC-wrong-token-abcdef")
    assert "bad token" in caplog.text and "SYNTHETIC-wrong-token-abcdef" not in caplog.text and TOKEN not in caplog.text


# --- calibration --------------------------------------------------------------------------------------------------
def cal_args(*extra):
    return ["add_insole_calibration", "--device", "esp32-a1b2c3", "--foot", "L", "--sensor", "heel", "--fw", "0.1.0",
            "--point", "none:0:300", "--point", "phone:2.0:1800", "--point", "bottle_500ml:4.9:2600",
            "--point", "bottle_1l:9.8:3400", *extra]


def test_calibration_command_dry_run_then_store_then_forces(on):
    out = StringIO()
    call_command(*cal_args("--dry-run"), stdout=out)
    assert "dry run, nothing written" in out.getvalue() and not InsoleCalibration.objects.exists()
    call_command(*cal_args("--measured-at", "2026-01-12T09:00:00-05:00"), stdout=StringIO())
    cal = InsoleCalibration.objects.get()
    assert cal.method == "T-INS-1" and cal.points[3] == {"label": "bottle_1l", "load_n": 9.8, "raw": 3400}
    post(on)
    rows = batch_forces(InsoleBatch.objects.get())
    heel, ball = rows[0]["sensors"]["heel"], rows[0]["sensors"]["ball"]
    assert heel["estimate"] is True and heel["device"] == "esp32-a1b2c3" and heel["fw_version"] == "0.1.0"
    assert heel["calibration_cid"] == cal.cid and heel["value_n"] is not None
    assert ball["value_n"] is None and ball["flag"] == "uncalibrated"  # ball not calibrated yet
    assert rows[4]["sensors"]["heel"]["flag"] == "saturated"  # the fixture's last heel reading is 4095


def test_newest_calibration_wins_and_bad_points_are_refused(on):
    call_command(*cal_args("--measured-at", "2026-01-10T09:00:00-05:00"), stdout=StringIO())
    newer = ["add_insole_calibration", "--device", "esp32-a1b2c3", "--foot", "L", "--sensor", "heel", "--fw", "0.1.0",
             "--point", "none:0:200", "--point", "bottle_1l:9.8:3000", "--measured-at", "2026-01-11T09:00:00-05:00"]
    call_command(*newer, stdout=StringIO())
    post(on)
    heel = batch_forces(InsoleBatch.objects.get())[0]["sensors"]["heel"]
    assert heel["calibration_cid"] == InsoleCalibration.objects.get(measured_at__day=11).cid
    with pytest.raises(CommandError, match="rise"):
        call_command(*cal_args()[:9], "--point", "a:2:2000", "--point", "b:4:1000", stdout=StringIO())
    with pytest.raises(CommandError, match="LABEL:LOAD_N:RAW"):
        call_command(*cal_args()[:9], "--point", "nonsense", stdout=StringIO())


def test_store_batch_service_splits_firmware_versions(db):
    mike = Contributor.objects.get(handle="mike")
    doc = copy.deepcopy(BATCH)
    for p in doc["packets"][3:]:
        p["fw_version"] = "0.2.0"
    assert [o for o, _ in store_batch(doc, mike)] == ["created", "created"]
    assert sorted(InsoleBatch.objects.values_list("fw_version", flat=True)) == ["0.1.0", "0.2.0"]
    assert [o for o, _ in store_batch(doc, mike)] == ["duplicate", "duplicate"]


# --- end to end: relay (tablet) -> dtom :8443 /api/insole -> app -------------------------------------------------
def _dtom_server_module():
    spec = importlib.util.spec_from_file_location("dtom_server_k3", ROOT / "apps" / "dtom" / "server.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_relay_through_dtom_forward_into_the_app(live_server, settings, tmp_path, capsys):
    from tools import insole_relay

    settings.DTOM_INGEST_TOKEN = TOKEN
    dtom = _dtom_server_module()
    dtom.APP_INSOLE_URL = live_server.url + URL
    srv = ThreadingHTTPServer(("127.0.0.1", 0), dtom.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        relay = insole_relay.Relay(f"http://127.0.0.1:{srv.server_address[1]}", TOKEN, tmp_path / "spool",
                                   allow_http=True)
        for p in BATCH["packets"]:
            pkt = {k: v for k, v in p.items() if k != "t_recv"}
            relay.take(json.dumps(pkt).encode())
        relay.cut_due(force=True)
        relay.drain()
        assert relay.stats["sent"] == 1 and relay.spooled() == []
        assert InsoleBatch.objects.get().packets[0]["raw"] == BATCH["packets"][0]["raw"]
        wrong = insole_relay.Relay(f"http://127.0.0.1:{srv.server_address[1]}", "wrong", tmp_path / "s2",
                                   allow_http=True)
        wrong.take(json.dumps({k: v for k, v in BATCH["packets"][0].items() if k != "t_recv"}).encode())
        wrong.cut_due(force=True)
        wrong.drain()
        assert "401" in wrong.last_error and len(wrong.spooled()) == 1  # app's answer passed back; batch kept
        # the app unreachable from dtom: 502, the relay keeps the batch
        dtom.APP_INSOLE_URL = "http://127.0.0.1:9/api/twin/insole"
        relay.take(json.dumps({k: v for k, v in BATCH["packets"][0].items() if k != "t_recv"}).encode())
        relay.cut_due(force=True)
        relay.drain()
        assert "502" in relay.last_error and len(relay.spooled()) == 1
    finally:
        srv.shutdown()
        srv.server_close()
    err = capsys.readouterr()
    assert TOKEN not in err.out + err.err and "/api/insole" not in err.err  # the 50 Hz stream isn't logged


def test_dtom_forward_route_comes_before_the_pairing_code_check():
    src = (ROOT / "apps" / "dtom" / "server.py").read_text()
    body = src[src.index("    def do_POST(self):"):]
    assert body.index('path == "/api/insole"') < body.index('str(data.get("code")) != CODE')
    assert 'os.environ.get("NYMBUS_APP_URL", "http://127.0.0.1:8000")' in src  # the app stays on 127.0.0.1

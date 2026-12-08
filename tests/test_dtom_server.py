"""dtom pairing server (apps/dtom/server.py): pairing, landmark validation, timing fields, and the
PC-only / never-served paths. Stdlib only; no database, no browser, no certificate."""
import importlib.util
import json
import socket
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

SERVER = Path(__file__).resolve().parent.parent / "apps" / "dtom" / "server.py"


@pytest.fixture
def srv():
    spec = importlib.util.spec_from_file_location("dtom_server_under_test", SERVER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # fresh module: fresh pairing code and an empty PHONES table
    mod.IP = "192.0.2.10"  # set by __main__ in real runs
    servers = []

    def start(port=0):
        s = ThreadingHTTPServer(("127.0.0.1", port), mod.Handler)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        servers.append(s)
        return f"http://127.0.0.1:{s.server_address[1]}"

    mod.start = start
    yield mod
    for s in servers:
        s.shutdown()
        s.server_close()


def call(url, body=None, raw=None):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        text = e.read()
        try:
            return e.code, json.loads(text)
        except ValueError:
            return e.code, None


def pose(n=33):
    return {"world": [[0.1, 0.2, 0.3]] * n, "img": [[0.5, 0.5, 0.0, 0.9]] * n}


def test_wrong_or_missing_code_is_refused(srv):
    base = srv.start()
    assert call(base + "/api/pair", {"code": "000000"})[0] == 403
    assert call(base + "/api/pair", raw=b"not json")[0] == 403
    too_big = json.dumps({"code": srv.CODE, "pad": "x" * (srv.MAX_BODY + 1)}).encode()
    assert call(base + "/api/pair", raw=too_big)[0] == 403
    assert srv.PHONES == {}


def test_pairing_gives_camera_c_and_is_stable_per_phone(srv):
    base = srv.start()
    assert call(base + "/api/pair", {"code": srv.CODE}) == (200, {"ok": True, "cam": "C"})
    assert call(base + "/api/pair", {"code": srv.CODE}) == (200, {"ok": True, "cam": "C"})
    assert len(srv.PHONES) == 1


def test_a_seventh_phone_is_refused(srv):
    base = srv.start()
    for i, cam in enumerate("CDEFGH"):
        srv.PHONES[f"10.0.0.{i}"] = {"cam": cam, "last": None}
    status, body = call(base + "/api/pair", {"code": srv.CODE})
    assert status == 409 and "6 phones" in body["error"]


def test_landmarks_need_pairing_and_exactly_33_numeric_points(srv):
    base = srv.start()
    url = base + "/api/landmarks"
    assert call(url, {"code": srv.CODE, **pose()})[0] == 409  # not paired yet
    call(base + "/api/pair", {"code": srv.CODE})
    assert call(url, {"code": srv.CODE, **pose(32)})[0] == 400
    bad = pose()
    bad["world"][5] = ["a", "b", "c"]
    assert call(url, {"code": srv.CODE, **bad})[0] == 400
    assert srv.STATE["seq"] == 0  # nothing stored


def test_landmarks_store_timing_fields_and_ignore_non_numbers(srv):
    base = srv.start()
    call(base + "/api/pair", {"code": srv.CODE})
    status, body = call(base + "/api/landmarks", {"code": srv.CODE, **pose(), "facing": "user" * 10,
                                                  "seq": 7, "t_cap": 1000.5, "off": -3, "rtt": "12"})
    assert status == 200 and body["ok"] is True and isinstance(body["t"], float)
    last = srv.PHONES["127.0.0.1"]["last"]
    assert (last["seq"], last["t_cap"], last["off"], last["rtt"]) == (7, 1000.5, -3, None)
    assert len(last["facing"]) == 12 and len(last["world"][0]) == 3 and len(last["img"][0]) == 4
    assert last["t_recv"] > 0 and srv.STATE["seq"] == 1
    sent = len(json.dumps({"code": srv.CODE, **pose(), "facing": "user" * 10,
                           "seq": 7, "t_cap": 1000.5, "off": -3, "rtt": "12"}).encode())
    assert last["bytes"] == sent  # P1 v2: the request body size, measured on arrival


def test_pc_only_endpoints_are_refused_on_the_phone_port(srv):
    base = srv.start()  # any port other than 8765 counts as the phone port
    assert call(base + "/api/info")[0] == 403
    assert call(base + "/api/stream")[0] == 403


def test_pairing_info_on_the_pc_port(srv):
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", 8765)) == 0:
            pytest.skip("port 8765 is in use (a dtom server is running)")
    base = srv.start(8765)
    srv.PHONES["10.0.0.9"] = {"cam": "D", "last": None}
    status, body = call(base + "/api/info")
    assert status == 200 and body["code"] == srv.CODE and body["paired"] is True
    assert body["phone_url"] == "https://192.0.2.10:8443/phone"
    assert body["phones"] == [{"cam": "D", "ip": "10.0.0.9", "age": None, "state": "waiting", "rtt_ms": None}]


@pytest.mark.parametrize("path", ["/server.py", "/certs/", "/certs/phone.key", "/certs/phone.crt"])
def test_source_and_certificates_are_never_served(srv, path):
    assert call(srv.start() + path)[0] == 404


def test_phone_page_is_served(srv):
    with urllib.request.urlopen(srv.start() + "/phone", timeout=5) as r:
        assert r.status == 200 and b"<html" in r.read().lower()


def info(base):
    return call(base + "/api/info")[1]["phones"][0]


def test_heartbeat_marks_connected_without_storing_joints(srv):
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", 8765)) == 0:
            pytest.skip("port 8765 is in use (a dtom server is running)")
    base = srv.start(8765)  # /api/info answers only on the PC port
    code = {"code": srv.CODE}
    call(base + "/api/pair", code)
    assert info(base)["state"] == "waiting"
    assert call(base + "/api/landmarks", {**code, "hb": True, "rtt_ms": 42})[0] == 200
    p = info(base)
    assert p["state"] == "connected" and p["rtt_ms"] == 42 and p["age"] is None
    assert all(v["last"] is None for v in srv.PHONES.values())  # no fake joints
    assert call(base + "/api/landmarks", {**code, "hb": True, **pose()})[0] == 200  # joints win over the flag
    assert call(base + "/api/landmarks", {**code, **pose(), "rtt_ms": 30})[0] == 200
    assert info(base)["state"] == "streaming"
    srv.PHONES[next(iter(srv.PHONES))]["last"]["t"] -= 3  # joints stale, heartbeat-fresh
    assert info(base)["state"] == "connected"
    for p in srv.PHONES.values():
        p["seen"] -= 10
    assert info(base)["state"] == "waiting"


def test_heartbeat_requires_pairing_and_code(srv):
    base = srv.start()
    assert call(base + "/api/landmarks", {"code": srv.CODE, "hb": True})[0] == 409
    assert call(base + "/api/landmarks", {"code": "000000", "hb": True})[0] == 403


@pytest.mark.parametrize("ip,link", [
    ("127.0.0.1", "usb-adb"), ("::1", "usb-adb"), ("::ffff:127.0.0.1", "usb-adb"),   # adb reverse arrives on localhost (T1)
    ("192.168.42.129", "usb-tether"),                                                    # Android USB tether (T2)
    ("192.168.1.23", "wifi"), ("10.0.0.7", "wifi"), ("172.16.5.4", "wifi"),              # LAN (T3)
    ("192.168.43.12", "hotspot"), ("172.20.10.3", "hotspot"),                            # Android / iPhone hotspot (T4)
    ("100.101.102.103", "cloud"),                                                        # Tailscale (T5)
    ("1.1.1.1", None), ("not-an-ip", None),                                              # unknown: the page uses its selector
])
def test_link_label_from_the_sender_address(srv, ip, link):
    assert srv.link_for(ip, in_docker=False) == link


def test_link_label_unknown_in_docker_and_extra_hotspot_nets(srv, monkeypatch):
    assert srv.link_for("127.0.0.1", in_docker=True) is None   # Docker NAT hides the real path
    monkeypatch.setenv("NYMBUS_HOTSPOT_NETS", "10.20.30.0/24")
    spec = importlib.util.spec_from_file_location("dtom_server_hotspot", SERVER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.link_for("10.20.30.4", in_docker=False) == "hotspot" and mod.link_for("10.20.31.4", in_docker=False) == "wifi"


def test_landmarks_carry_the_link_label(srv, monkeypatch):
    monkeypatch.delenv("NYMBUS_IN_DOCKER", raising=False)
    base = srv.start()
    assert call(base + "/api/pair", {"code": srv.CODE})[0] == 200
    assert call(base + "/api/landmarks", {"code": srv.CODE, **pose(), "seq": 1, "t_cap": 1.0, "off": 0})[0] == 200
    assert srv.PHONES["127.0.0.1"]["last"]["link"] == "usb-adb"

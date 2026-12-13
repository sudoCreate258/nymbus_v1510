"""Insole relay (K2): a fake UDP sender (the insoles) and a fake HTTP server (lazarus). Synthetic values only."""
import json
import logging
import os
import socket
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from tools import insole_relay as ir

TOKEN = "SYNTHETIC-insole-token-0123456789"


def packet(seq, foot="L", raw=(812, 30), device="esp32-a1b2c3"):
    return {"foot": foot, "seq": seq, "t_ms": 1000 + 20 * seq, "raw": list(raw),
            "sat": [1 if v >= 4095 else 0 for v in raw], "device": device, "fw_version": "0.1.0"}


class FakeLazarus:
    """Records every POST; answers with `status` (201 = created; a known first t_recv = 200 duplicate)."""

    def __init__(self, status=201):
        self.status, self.posts, self.seen = status, [], set()
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.posts.append({"path": self.path, "token": self.headers.get("X-Nymbus-Token"), "body": body})
                code = outer.status
                key = (body["device"], body["foot"], body["packets"][0]["t_recv"])
                if code == 201 and key in outer.seen:
                    code = 200
                outer.seen.add(key)
                reply = json.dumps({"outcome": "created" if code == 201 else "x", "error": "synthetic"}).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(reply)))
                self.end_headers()
                self.wfile.write(reply)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def lazarus():
    srv = FakeLazarus()
    yield srv
    srv.close()


class Clock:
    def __init__(self):
        self.t = 1_765_000_000.0

    def __call__(self):
        return self.t


def make(tmp_path, url, **kw):
    return ir.Relay(url, TOKEN, tmp_path / "spool", allow_http=True, **kw)


def test_udp_packets_reach_lazarus_in_batches_with_receive_time_and_token(tmp_path, lazarus):
    relay = make(tmp_path, lazarus.url)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    sock.setblocking(False)
    stop = threading.Event()
    t = threading.Thread(target=ir.run, args=(relay, sock, stop), daemon=True)
    t.start()
    sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)  # the fake insoles
    for i in range(10):
        sender.sendto(json.dumps(packet(i, "L")).encode(), sock.getsockname())
        sender.sendto(json.dumps(packet(i, "R", device="esp32-d4e5f6")).encode(), sock.getsockname())
    sender.sendto(b"not json", sock.getsockname())
    deadline = time.time() + 10
    while sum(len(p["body"]["packets"]) for p in lazarus.posts) < 20 and time.time() < deadline:
        time.sleep(0.1)
    stop.set()
    t.join(5)
    sock.close()
    assert sum(len(p["body"]["packets"]) for p in lazarus.posts) == 20
    for post in lazarus.posts:
        assert post["path"] == "/api/insole" and post["token"] == TOKEN
        body = post["body"]
        assert body["schema"] == "nymbus.insole_batch.v1"
        assert {(p["device"], p["foot"]) for p in body["packets"]} == {(body["device"], body["foot"])}
        assert all(isinstance(p["t_recv"], int) for p in body["packets"])
    assert relay.stats["invalid"] == 1 and relay.spooled() == []


def test_buffers_on_disk_while_lazarus_is_down_and_sends_in_order_later(tmp_path):
    clock = Clock()
    down = "http://127.0.0.1:9"  # nothing listens: connection refused
    relay = make(tmp_path, down, clock=clock)
    for i in range(250):  # 2 full batches of 100 + 50 pending
        clock.t += 0.02
        relay.take(json.dumps(packet(i)).encode())
    clock.t += 2
    relay.cut_due()
    relay.drain()
    assert len(relay.spooled()) == 3 and "unreachable" in relay.last_error
    # a restart of the relay keeps the buffer
    srv = FakeLazarus()
    try:
        relay2 = make(tmp_path, srv.url, clock=clock)
        relay2.drain()
        seqs = [p["seq"] for post in srv.posts for p in post["body"]["packets"]]
        assert seqs == list(range(250)) and relay2.spooled() == []
        relay2.drain()
        assert len(srv.posts) == 3  # nothing sent twice
    finally:
        srv.close()


def test_resending_a_batch_lazarus_already_has_counts_as_done(tmp_path, lazarus):
    relay = make(tmp_path, lazarus.url)
    relay.take(json.dumps(packet(0)).encode())
    relay.cut_due(force=True)
    batch = relay.spooled()[0].read_bytes()
    relay.drain()
    (relay.spool / "000000000000001-again.json").write_bytes(batch)  # e.g. lost reply, file kept
    relay.drain()
    assert relay.stats["sent"] == 1 and relay.stats["duplicate"] == 1 and relay.spooled() == []


def test_token_refused_keeps_batches_and_never_logs_the_token(tmp_path, caplog, capsys):
    srv = FakeLazarus(status=401)
    try:
        relay = make(tmp_path, srv.url)
        relay.take(json.dumps(packet(0)).encode())
        relay.cut_due(force=True)
        with caplog.at_level(logging.DEBUG):
            relay.drain()
            logging.getLogger("insole_relay").info(relay.status_line())
        assert len(relay.spooled()) == 1 and "401" in relay.last_error
        relay.drain()
        assert len(srv.posts) == 1  # paused, not hammering lazarus
    finally:
        srv.close()
    out = capsys.readouterr()
    everything = caplog.text + out.out + out.err + "".join(
        p.read_text() for p in (tmp_path / "spool").rglob("*") if p.is_file())
    assert TOKEN not in everything and "X-Nymbus-Token" not in caplog.text


def test_a_rejected_batch_is_kept_aside_not_retried(tmp_path):
    srv = FakeLazarus(status=400)
    try:
        relay = make(tmp_path, srv.url)
        relay.take(json.dumps(packet(0)).encode())
        relay.cut_due(force=True)
        relay.drain()
        relay.drain()
        assert len(srv.posts) == 1 and relay.spooled() == []
        assert len(list((relay.spool / "rejected").glob("*.json"))) == 1
    finally:
        srv.close()


def test_invalid_packets_are_dropped():
    good = packet(0, raw=(4095, 0))
    assert ir.check_packet(good) is not None
    for bad in ({**good, "foot": "X"}, {**good, "raw": [4096, 0]}, {**good, "sat": [0, 0]},  # sat must match
                {**good, "raw": []}, {**good, "seq": -1}, {**good, "seq": True}, {**good, "device": 'a"b'},
                {**good, "raw": [1, 2, 3, 4, 5], "sat": [0] * 5}, [good]):
        assert ir.check_packet(bad) is None, bad
    assert set(ir.check_packet({**good, "extra": 1})) == set(good)  # unknown fields are not forwarded


def test_full_disk_buffer_drops_new_batches_and_says_so(tmp_path):
    # A clock that moves on, as in real use (a batch per second). With the wall clock, a fast CI runner cut several
    # batches in the same millisecond; they share a spool file name (first t_recv), so they replaced each other,
    # the buffer never filled and nothing was dropped (flaked on run 49058161899, attempt 1).
    ticks = iter(range(1, 10_000))
    relay = make(tmp_path, "http://127.0.0.1:9", max_spool_bytes=600, clock=lambda: 1_700_000_000.0 + next(ticks))
    for i in range(6):
        relay.take(json.dumps(packet(i)).encode())
        relay.cut_due(force=True)
    assert len(relay.spooled()) == relay.stats["batches"]  # every kept batch is its own file
    assert relay.stats["dropped_full"] > 0 and "full" in relay.status_line()
    assert relay.spool_bytes() <= 600


def test_token_file_must_be_private(tmp_path):
    f = tmp_path / "token"
    f.write_text(TOKEN + "\n")
    os.chmod(f, 0o644)
    with pytest.raises(ir.RelayError, match="chmod 600"):
        ir.read_token(f)
    os.chmod(f, 0o600)
    assert ir.read_token(f) == TOKEN
    with pytest.raises(ir.RelayError, match="no token file"):
        ir.read_token(tmp_path / "missing")


def test_https_pins_the_certificate_and_plain_http_needs_a_flag(tmp_path):
    with pytest.raises(ir.RelayError, match="https"):
        ir.Relay("http://100.110.12.91:8443", TOKEN, tmp_path / "s")
    with pytest.raises(ir.RelayError, match="cafile"):
        ir.Relay("https://100.110.12.91:8443", TOKEN, tmp_path / "s")
    ctx = ir.tls_context(ssl.get_default_verify_paths().openssl_cafile or _any_ca(tmp_path))
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname is False


def _any_ca(tmp_path):
    import certifi  # noqa: PLC0415 (only if the system bundle path is missing)
    return certifi.where()

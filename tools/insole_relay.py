# SPDX-License-Identifier: AGPL-3.0-or-later
"""Insole relay (K2), runs in Termux on the tablet: ESP32 insoles -> UDP -> this relay -> lazarus over Tailscale.

Usage (tablet Termux):
    python insole_relay.py --lazarus https://100.110.12.91:8443 --cafile ~/.nymbus/phone.crt

- Listens for insole packets on UDP (default 0.0.0.0:9750; the insoles join the tablet's hotspot), one JSON
  packet per sample: {"foot","seq","t_ms","raw","sat","device","fw_version"} (firmware/insole). Invalid
  packets are counted and dropped.
- Stamps each packet with the tablet's wall clock on arrival (`t_recv`, epoch ms) before anything else, so a
  batch keeps its identity through the disk buffer and lazarus can store it idempotently.
- Every second, the packets of each (device, foot) become one batch file in the disk buffer (--spool,
  default ~/.nymbus/insole-spool). The sender posts the buffer oldest first to {lazarus}/api/insole and
  deletes a file only after lazarus accepted it (201 created or 200 duplicate). Lazarus unreachable or
  answering 5xx: the files stay and are retried with backoff. 400/413: the batch is moved to rejected/ (kept,
  not retried). 401: the token was refused; sending pauses (files kept) and retries every minute.
- Auth: the existing dtom ingest token (DTOM_INGEST_TOKEN in lazarus's .env), read from --token-file
  (default ~/.nymbus/token, must be private: chmod 600). It is sent only in the X-Nymbus-Token header and
  is never logged, printed or written to the buffer.
- TLS: lazarus's dtom server (port 8443) has a self-signed certificate; --cafile pins it (the certificate,
  not the host name, is checked: its names don't include the Tailscale address). Tailscale encrypts too.
Standard library only (Termux: pkg install python).
"""
import argparse
import json
import logging
import os
import re
import select
import socket
import ssl
import stat
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

log = logging.getLogger("insole_relay")
SCHEMA = "nymbus.insole_batch.v1"
ADC_MAX = 4095
MAX_SENSORS = 4
SAFE = re.compile(r"^[A-Za-z0-9._-]{1,32}$")
BATCH_S = 1.0          # cut a batch per (device, foot) every second
MAX_BATCH = 100        # packets per batch (2 s at 50 Hz); well under lazarus's 64 KB body limit
MAX_SPOOL_BYTES = 500 * 1024 * 1024  # ~8 h of two insoles; beyond it new batches are dropped (counted)


class RelayError(Exception):
    pass


def read_token(path):
    """The ingest token from a private file (owner-only). Never logged."""
    p = Path(path).expanduser()
    try:
        st = p.stat()
    except OSError:
        raise RelayError(f"no token file at {p}: put the dtom ingest token there (chmod 600)") from None
    if st.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise RelayError(f"{p} is readable by others: chmod 600 {p}")
    token = p.read_text(encoding="utf-8").strip()
    if not token:
        raise RelayError(f"{p} is empty")
    return token


def check_packet(obj):
    """The packet if it is a valid insole packet, else None."""
    if not isinstance(obj, dict):
        return None
    raw, sat = obj.get("raw"), obj.get("sat")
    ok = (obj.get("foot") in ("L", "R")
          and all(isinstance(obj.get(k), int) and not isinstance(obj.get(k), bool) and 0 <= obj[k] < 2**32
                  for k in ("seq", "t_ms"))
          and isinstance(raw, list) and 1 <= len(raw) <= MAX_SENSORS
          and all(isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= ADC_MAX for v in raw)
          and isinstance(sat, list) and len(sat) == len(raw)
          and all(s == (1 if v >= ADC_MAX else 0) for s, v in zip(sat, raw))
          and all(isinstance(obj.get(k), str) and SAFE.match(obj[k]) for k in ("device", "fw_version")))
    if not ok:
        return None
    return {k: obj[k] for k in ("foot", "seq", "t_ms", "raw", "sat", "device", "fw_version")}


def tls_context(cafile):
    ctx = ssl.create_default_context(cafile=str(Path(cafile).expanduser()))
    ctx.check_hostname = False           # the pinned certificate's names don't include the Tailscale IP
    ctx.verify_mode = ssl.CERT_REQUIRED  # but the certificate itself must be the pinned one
    return ctx


class Relay:
    def __init__(self, lazarus, token, spool, cafile=None, allow_http=False, max_spool_bytes=MAX_SPOOL_BYTES,
                 clock=time.time):
        if lazarus.startswith("http://") and not allow_http:
            raise RelayError("lazarus URL must be https:// (dtom's port 8443)")
        if lazarus.startswith("https://") and not cafile:
            raise RelayError("--cafile is required for https (copy dtom's certs/phone.crt to the tablet)")
        self.url = lazarus.rstrip("/") + "/api/insole"
        self._token = token
        self.ctx = tls_context(cafile) if lazarus.startswith("https://") else None
        self.spool = Path(spool).expanduser()
        (self.spool / "rejected").mkdir(parents=True, exist_ok=True)
        self.max_spool_bytes = max_spool_bytes
        self.clock = clock
        self.pending = {}    # (device, foot) -> [packets]
        self.started = {}    # (device, foot) -> clock time of its first pending packet
        self.stats = {"received": 0, "invalid": 0, "batches": 0, "sent": 0, "duplicate": 0, "rejected": 0,
                      "dropped_full": 0}
        self.paused_until = 0.0
        self.backoff = 1.0
        self.last_error = ""

    # --- in: UDP packets -------------------------------------------------------------------------------
    def take(self, datagram):
        t_recv = int(self.clock() * 1000)
        try:
            pkt = check_packet(json.loads(datagram.decode("utf-8")))
        except (UnicodeDecodeError, ValueError):
            pkt = None
        if pkt is None:
            self.stats["invalid"] += 1
            return
        pkt["t_recv"] = t_recv
        self.stats["received"] += 1
        key = (pkt["device"], pkt["foot"])
        self.pending.setdefault(key, []).append(pkt)
        self.started.setdefault(key, self.clock())
        if len(self.pending[key]) >= MAX_BATCH:
            self._cut(key)

    def cut_due(self, force=False):
        now = self.clock()
        for key in [k for k, t in self.started.items() if force or now - t >= BATCH_S]:
            self._cut(key)

    def _cut(self, key):
        packets = self.pending.pop(key)
        self.started.pop(key, None)
        device, foot = key
        body = json.dumps({"schema": SCHEMA, "device": device, "foot": foot, "packets": packets},
                          separators=(",", ":")).encode()
        if self.spool_bytes() + len(body) > self.max_spool_bytes:
            self.stats["dropped_full"] += len(packets)
            self.last_error = "disk buffer full: new packets dropped"
            return
        name = f"{packets[0]['t_recv']:015d}-{device}-{foot}.json"
        tmp = self.spool / (name + ".tmp")
        tmp.write_bytes(body)
        os.replace(tmp, self.spool / name)  # atomic: a crash never leaves half a batch
        self.stats["batches"] += 1

    def spool_bytes(self):
        return sum(p.stat().st_size for p in self.spool.glob("*.json"))

    def spooled(self):
        return sorted(self.spool.glob("*.json"))

    # --- out: POST to lazarus --------------------------------------------------------------------------
    def post(self, body):
        """(status, reply dict). Raises OSError when lazarus is unreachable."""
        req = urllib.request.Request(self.url, data=body, method="POST",
                                     headers={"Content-Type": "application/json", "X-Nymbus-Token": self._token})
        try:
            with urllib.request.urlopen(req, timeout=5, context=self.ctx) as resp:
                return resp.status, _json(resp.read())
        except urllib.error.HTTPError as e:
            return e.code, _json(e.read())

    def drain(self, limit=50):
        """Send buffered batches oldest first. Stops at the first failure (order is kept)."""
        if self.clock() < self.paused_until:
            return
        for path in self.spooled()[:limit]:
            try:
                status, reply = self.post(path.read_bytes())
            except (OSError, ssl.SSLError) as e:  # URLError is an OSError: lazarus unreachable
                self._fail(f"lazarus unreachable ({type(e).__name__})")
                return
            if status in (200, 201):
                self.stats["sent" if status == 201 else "duplicate"] += 1
                path.unlink()
                self.backoff = 1.0
                self.last_error = ""
            elif status == 401:
                self.paused_until = self.clock() + 60
                self.last_error = "lazarus refused the token (401): batches kept; check ~/.nymbus/token"
                return
            elif status in (400, 409, 413, 415):
                os.replace(path, self.spool / "rejected" / path.name)
                self.stats["rejected"] += 1
                self.last_error = f"batch rejected ({status}): {str(reply.get('error', ''))[:120]}"
            else:
                self._fail(f"lazarus answered {status}")
                return

    def _fail(self, why):
        self.last_error = why
        self.paused_until = self.clock() + self.backoff
        self.backoff = min(self.backoff * 2, 60.0)

    def status_line(self):
        s = self.stats
        return (f"received {s['received']} invalid {s['invalid']} | batches {s['batches']} sent {s['sent']} "
                f"dup {s['duplicate']} rejected {s['rejected']} buffered {len(self.spooled())}"
                + (f" dropped(full) {s['dropped_full']}" if s["dropped_full"] else "")
                + (f" | {self.last_error}" if self.last_error else ""))


def _json(raw):
    try:
        out = json.loads(raw or b"{}")
        return out if isinstance(out, dict) else {}
    except ValueError:
        return {}


def run(relay, sock, stop=None, status_every=10.0):
    """UDP in on this thread; sending on a second one, so a slow or unreachable lazarus never delays reading
    (the disk buffer is the hand-off: only complete batch files are sent)."""
    stop = stop or threading.Event()

    def sender():
        while not stop.is_set():
            relay.drain()
            stop.wait(0.5)

    out = threading.Thread(target=sender, name="insole-sender", daemon=True)
    out.start()
    next_status = time.monotonic() + status_every
    try:
        while not stop.is_set():
            ready, _, _ = select.select([sock], [], [], 0.2)
            while ready:
                try:
                    data, _ = sock.recvfrom(2048)
                except BlockingIOError:
                    break
                relay.take(data)
                ready, _, _ = select.select([sock], [], [], 0)
            relay.cut_due()
            if time.monotonic() >= next_status:
                log.info(relay.status_line())
                next_status = time.monotonic() + status_every
    finally:
        stop.set()
        out.join(timeout=15)
        relay.cut_due(force=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Insole relay: ESP32 UDP packets -> lazarus /api/insole (buffered).")
    ap.add_argument("--lazarus", required=True, help="e.g. https://100.110.12.91:8443 (lazarus's Tailscale IP)")
    ap.add_argument("--cafile", help="dtom's certificate (certs/phone.crt from lazarus), pinned")
    ap.add_argument("--token-file", default="~/.nymbus/token", help="dtom ingest token, chmod 600")
    ap.add_argument("--spool", default="~/.nymbus/insole-spool", help="disk buffer")
    ap.add_argument("--listen", default="0.0.0.0:9750", help="UDP host:port the insoles send to")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    try:
        relay = Relay(args.lazarus, read_token(args.token_file), args.spool, cafile=args.cafile)
    except RelayError as e:
        sys.exit(f"insole relay: {e}")
    host, port = args.listen.rsplit(":", 1)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
    sock.bind((host, int(port)))
    sock.setblocking(False)
    log.info("listening on udp %s, sending to %s, buffer %s (%d waiting)", args.listen, relay.url, relay.spool,
             len(relay.spooled()))
    try:
        run(relay, sock)
    except KeyboardInterrupt:
        pass
    log.info("stopped; %s", relay.status_line())


if __name__ == "__main__":
    main()

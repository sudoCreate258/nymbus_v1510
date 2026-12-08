"""Nymbus twin capture - local pairing server (stdlib only).

PC page : http://localhost:8765            (this computer only)
Phone   : https://<this-PC-LAN-IP>:8443/phone   (same Wi-Fi; enter the 6-digit code)

The phone runs pose estimation in its own browser and sends ONLY joint positions
(33 points x 4 numbers, ~10 times a second). No video or images leave the phone.
Nothing is written to disk except a self-signed certificate in ./certs/.
"""
import ipaddress, json, os, secrets, socket, ssl, subprocess, sys, threading, time, urllib.error, urllib.request
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from pathlib import Path

HERE = Path(__file__).resolve().parent
CERTS = HERE / "certs"
CODE = f"{secrets.randbelow(900000) + 100000}"
STATE = {"seq": 0}
PHONES = {}          # phone IP -> {"cam": "C", "last": {...}}; up to 6 phones (C..H)
LETTERS = "CDEFGH"
LOCK = threading.Condition()
MAX_BODY = 64 * 1024
# Insole relay (K2/K3): POST /api/insole on this server's phone port (8443; lazarus's Tailscale IP) is forwarded,
# unread except for its size, to the app's insole ingest, which stays on 127.0.0.1. The app checks the token
# (X-Nymbus-Token = DTOM_INGEST_TOKEN); this server passes it on and never logs or stores it.
APP_INSOLE_URL = os.environ.get("NYMBUS_APP_URL", "http://127.0.0.1:8000").rstrip("/") + "/api/twin/insole"

# P1 link label from the path a phone's samples actually arrive on (values match the page's "phone link" selector).
# adb reverse arrives from localhost; Android USB tether 192.168.42.x; hotspots: Android 192.168.43.x,
# iPhone 172.20.10.0/28 (add others with NYMBUS_HOTSPOT_NETS="10.20.30.0/24,..."); Tailscale 100.64.0.0/10;
# any other private address = Wi-Fi/LAN. None = unknown: the page falls back to its selector.
TETHER_NETS = [ipaddress.ip_network("192.168.42.0/24")]
HOTSPOT_NETS = [ipaddress.ip_network("192.168.43.0/24"), ipaddress.ip_network("172.20.10.0/28")] + [
    ipaddress.ip_network(n.strip(), strict=False) for n in os.environ.get("NYMBUS_HOTSPOT_NETS", "").split(",") if n.strip()]
TAILSCALE_NET = ipaddress.ip_network("100.64.0.0/10")


def link_for(ip, in_docker=None):
    """T1 usb-adb · T2 usb-tether · T3 wifi · T4 hotspot · T5 cloud, from the sender's address; None if unknown.
    In Docker every published-port connection may arrive from the bridge gateway, so the address says nothing."""
    if in_docker if in_docker is not None else os.environ.get("NYMBUS_IN_DOCKER"):
        return None
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return None
    if a.version == 6 and a.ipv4_mapped:
        a = a.ipv4_mapped
    if a.is_loopback:
        return "usb-adb"
    if a in TAILSCALE_NET:
        return "cloud"
    if any(a in n for n in HOTSPOT_NETS):
        return "hotspot"
    if any(a in n for n in TETHER_NETS):
        return "usb-tether"
    if a.is_private:
        return "wifi"
    return None


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))  # no packet is sent; picks the LAN interface
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def ensure_cert(ip):
    CERTS.mkdir(exist_ok=True)
    key, crt = CERTS / "phone.key", CERTS / "phone.crt"
    if key.exists() and crt.exists():
        return str(crt), str(key)
    subj = "/CN=nymbus-twin-local"
    san = f"subjectAltName=IP:{ip},IP:127.0.0.1,DNS:localhost"
    local = os.environ.get("LOCALAPPDATA", "")
    candidates = ["openssl",  # Linux/macOS: system openssl
                  os.path.join(local, r"Programs\Git\usr\bin\openssl.exe"),
                  os.path.join(local, r"Programs\Git\mingw64\bin\openssl.exe"),
                  r"C:\Program Files\Git\usr\bin\openssl.exe",
                  r"C:\Program Files\Git\mingw64\bin\openssl.exe"]
    args = ["req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "365", "-subj", subj, "-addext", san]
    for exe in candidates:
        try:
            subprocess.run([exe, *args, "-keyout", str(key), "-out", str(crt)], check=True, capture_output=True)
            print(f"Certificate created with {exe}")
            return str(crt), str(key)
        except (OSError, subprocess.CalledProcessError):
            continue
    # Fallback: official alpine image's openssl writes into ./certs (Docker Desktop must be running)
    try:
        subprocess.run(["docker", "run", "--rm", "-v", f"{CERTS}:/c", "alpine:3.20", "sh", "-c",
                        "apk add --no-cache openssl >/dev/null && openssl " + " ".join(
                            f"'{a}'" for a in args) + " -keyout /c/phone.key -out /c/phone.crt"],
                       check=True, capture_output=True)
        print("Certificate created with Docker (alpine:3.20)")
        return str(crt), str(key)
    except (OSError, subprocess.CalledProcessError) as e:
        detail = getattr(e, "stderr", b"") or b""
        sys.exit("Could not create a certificate. Start Docker Desktop and run again.\n"
                 + detail.decode(errors="replace")[-400:])


def phone_state(p, now):
    """streaming = joints in the last 2 s; connected = heard from the phone (joints or heartbeat) in the last 5 s,
    no person in view; waiting = paired, nothing recent."""
    if p["last"] and now - p["last"]["t"] < 2:
        return "streaming"
    if p.get("seen") and now - p["seen"] < 5:
        return "connected"
    return "waiting"


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(HERE), **kw)

    def log_message(self, fmt, *args):
        if not any(k in str(args[0] if args else "") for k in ("/api/landmarks", "/api/insole")):  # 10-50 Hz streams
            sys.stderr.write("%s - %s\n" % (self.client_address[0], fmt % args))

    def local(self):
        # PC-only endpoints are served only on the PC port (published on 127.0.0.1 only)
        return self.server.server_address[1] == 8765

    def json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0 or n > MAX_BODY:
            return None
        try:
            return json.loads(self.rfile.read(n))
        except ValueError:
            return None

    def do_GET(self):
        path = self.path.split("?")[0]
        if path in ("/certs", "/certs/") or path.startswith("/certs/") or path.endswith(".py"):
            return self.send_error(404)
        if path == "/phone":
            self.path = "/phone.html"
            return super().do_GET()
        if path == "/api/info":
            if not self.local():
                return self.send_error(403)
            now = time.time()
            with LOCK:
                phones = [{"cam": p["cam"], "ip": ip, "age": round(now - p["last"]["t"], 1) if p["last"] else None,
                           "state": phone_state(p, now), "rtt_ms": p.get("rtt_ms")}
                          for ip, p in sorted(PHONES.items(), key=lambda kv: kv[1]["cam"])]
            return self.json(200, {"code": CODE, "phone_url": f"https://{IP}:8443/phone",
                                   "paired": bool(phones), "phones": phones})
        if path == "/api/stream":
            if not self.local():
                return self.send_error(403)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            seen = -1
            try:
                while True:
                    with LOCK:
                        LOCK.wait_for(lambda: STATE["seq"] != seen, timeout=5)
                        seen, now = STATE["seq"], time.time()
                        cams = {p["cam"]: p["last"] for p in PHONES.values() if p["last"] and now - p["last"]["t"] < 2}
                    payload = json.dumps({"phones": cams})
                    self.wfile.write(f"data: {payload}\n\n".encode())
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ssl.SSLError, OSError):
                return
        return super().do_GET()

    def do_POST(self):
        path = self.path.split("?")[0]
        if path == "/api/insole":  # before the pairing-code check: the relay uses the ingest token, not the code
            return self.forward_insole()
        data = self.read_json()
        if data is None or str(data.get("code")) != CODE:
            return self.json(403, {"ok": False, "error": "wrong pairing code"})
        ip = self.client_address[0]
        if path == "/api/pair":
            with LOCK:
                if ip not in PHONES:
                    free = [c for c in LETTERS if c not in {p["cam"] for p in PHONES.values()}]
                    if not free:
                        return self.json(409, {"ok": False, "error": "already 6 phones paired"})
                    PHONES[ip] = {"cam": free[0], "last": None}
                cam = PHONES[ip]["cam"]
            print(f"Phone paired from {ip} as camera {cam}")
            return self.json(200, {"ok": True, "cam": cam})
        if path == "/api/landmarks":
            if ip not in PHONES:
                return self.json(409, {"ok": False, "error": "pair this phone first"})
            world, img = data.get("world"), data.get("img")
            rtt_ms = data.get("rtt_ms") if isinstance(data.get("rtt_ms"), (int, float)) else None
            if data.get("hb") is True and not world and not img:
                with LOCK:  # heartbeat: the phone is alive but sees no person; never stores joints
                    PHONES[ip]["seen"] = time.time()
                    PHONES[ip]["rtt_ms"] = rtt_ms
                return self.json(200, {"ok": True, "t": time.time() * 1000})
            if not (isinstance(world, list) and isinstance(img, list) and len(world) == 33 and len(img) == 33):
                return self.json(400, {"ok": False})
            try:
                world = [[float(v) for v in p[:3]] for p in world]
                img = [[float(v) for v in p[:4]] for p in img]
            except (TypeError, ValueError):
                return self.json(400, {"ok": False})
            with LOCK:
                num = lambda k: data.get(k) if isinstance(data.get(k), (int, float)) else None
                PHONES[ip]["seen"] = time.time()
                PHONES[ip]["rtt_ms"] = rtt_ms
                PHONES[ip]["last"] = {"t": time.time(), "world": world, "img": img,
                                      "facing": str(data.get("facing", ""))[:12],
                                      # timing for the network study: capture time (device clock), device->PC clock offset,
                                      # sequence number, best round trip, PC receive time (all ms), and the size of
                                      # this request's JSON body (bytes on the wire, without HTTP/TLS headers)
                                      "seq": num("seq"), "t_cap": num("t_cap"), "off": num("off"), "rtt": num("rtt"),
                                      "t_recv": time.time() * 1000, "link": link_for(ip),
                                      "bytes": int(self.headers.get("Content-Length") or 0) or None}
                STATE["seq"] += 1
                LOCK.notify_all()
            return self.json(200, {"ok": True, "t": time.time() * 1000})
        return self.send_error(404)


def forward_insole(handler, url=None):
    """Pass one insole batch to the app unchanged (body, Content-Type, X-Nymbus-Token) and its answer back."""
    try:
        n = int(handler.headers.get("Content-Length") or 0)
    except ValueError:
        n = -1
    if n <= 0 or n > MAX_BODY:
        return handler.json(413, {"ok": False, "error": f"1 to {MAX_BODY} bytes"})
    body = handler.rfile.read(n)
    req = urllib.request.Request(url or APP_INSOLE_URL, data=body, method="POST", headers={
        "Content-Type": handler.headers.get("Content-Type", ""),
        "X-Nymbus-Token": handler.headers.get("X-Nymbus-Token", "")})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            code, reply = resp.status, resp.read()
    except urllib.error.HTTPError as e:
        code, reply = e.code, e.read()
    except OSError:
        return handler.json(502, {"ok": False, "error": "the Nymbus app is not reachable from dtom"})
    handler.send_response(code)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Content-Length", str(len(reply)))
    handler.end_headers()
    handler.wfile.write(reply)


Handler.forward_insole = forward_insole


def serve(server):
    server.serve_forever()


if __name__ == "__main__":
    IP = os.environ.get("NYMBUS_LAN_IP") or lan_ip()
    crt, key = ensure_cert(IP)
    pc_bind = "0.0.0.0" if os.environ.get("NYMBUS_IN_DOCKER") else "127.0.0.1"
    pc = ThreadingHTTPServer((pc_bind, 8765), Handler)
    phone = ThreadingHTTPServer(("0.0.0.0", 8443), Handler)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(crt, key)
    phone.socket = ctx.wrap_socket(phone.socket, server_side=True)
    for s in (pc, phone):
        threading.Thread(target=serve, args=(s,), daemon=True).start()
    print("\n  PC page    : http://localhost:8765")
    print(f"  Phone page : https://{IP}:8443/phone   (same Wi-Fi)")
    print(f"  Pair code  : {CODE}\n")
    print("  The phone will warn about the certificate (it is self-signed on this PC):")
    print("  tap Advanced -> Proceed. Each phone that pairs becomes the next camera (C, D, E ...).")
    print("  If the firewall asks, allow PRIVATE networks only (Ubuntu: sudo ufw allow from 192.168.0.0/16 to any port 8443).\n")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass

"""dtom capture page (apps/dtom/index.html) in a headless browser, offline.

Every request off this machine is blocked, so the pose models never load. The test checks that the
page boots without a JavaScript error, says plainly that it could not start, and only ever tries to
reach the two model hosts (no other third party sees the page). Skipped when Playwright or a
Chromium is not installed (CI installs both from requirements-dev.txt)."""
import functools
import shutil
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

DTOM = Path(__file__).resolve().parent.parent / "apps" / "dtom"
MODEL_HOSTS = {"cdn.jsdelivr.net", "storage.googleapis.com"}


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@pytest.fixture
def page_url():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(DTOM)))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def launch(p):
    try:
        return p.chromium.launch(args=["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"])
    except Exception:
        chrome = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
        if not chrome:
            pytest.skip("no Chromium for Playwright")
        return p.chromium.launch(executable_path=chrome,
                                 args=["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"])


def test_page_boots_offline_without_errors_and_contacts_only_model_hosts(page_url):
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        try:
            page = browser.new_page()
            errors, outside = [], set()
            page.on("pageerror", lambda e: errors.append(str(e)))

            def gate(route):
                url = route.request.url
                host = urlparse(url).hostname
                if url.startswith(page_url):
                    return route.continue_()
                if host not in ("127.0.0.1", "localhost"):  # this machine's own twin API is fine
                    outside.add(host)
                return route.abort()

            page.route("**/*", gate)
            page.goto(page_url + "/index.html")
            page.wait_for_function("document.querySelector('#status')?.textContent.includes('Could not start')",
                                   timeout=15000)
            assert errors == []
            assert outside and outside <= MODEL_HOSTS, outside
            assert page.locator("button").count() > 10  # the controls rendered
        finally:
            browser.close()


def test_calibration_export_import_roundtrip_and_bad_file_rejected(page_url, tmp_path):
    import json
    twin = {"v": 3, "savedAt": 1700000000000, "set": {"massKg": "77.7", "cTurn": "90", "zC": "1", "zD": "2"},
            "scan": {"done": True, "len": {"femur": [0.41]}}}
    yaw = {"C": 12.5, "D": -3}
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        try:
            ctx = browser.new_context(accept_downloads=True)
            page = ctx.new_page()
            page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(page_url) else r.abort())
            page.goto(page_url + "/index.html")
            page.evaluate("([t,y])=>{window.__noSave=true;localStorage.setItem('nymbus.twin.v1',JSON.stringify(t));"
                          "localStorage.setItem('nymbus.yawoff',JSON.stringify(y));"
                          "localStorage.setItem('nymbus.token','SYNTH');}", [twin, yaw])
            with page.expect_download() as d:
                page.click("#calExport")
            out = tmp_path / "cal.json"
            d.value.save_as(out)
            assert d.value.suggested_filename.startswith("dtom-calibration-")
            data = json.loads(out.read_text())
            assert data["format"] == "dtom-calibration" and data["version"] == 2
            assert "nymbus.token" not in data["keys"]
            page.evaluate("localStorage.clear()")
            page.set_input_files("#calFile", str(out))
            page.wait_for_function("document.getElementById('calInfo').textContent.startsWith('Import preview')")
            info = page.inner_text("#calInfo")
            assert "scan from 2023-11-14" in info and "cameras C, D" in info and "mass set" in info
            assert page.evaluate("localStorage.getItem('nymbus.twin.v1')") is None  # not applied before confirm
            page.evaluate("window.__noSave=true")
            page.click("#calApply")
            page.wait_for_load_state("load")
            page.wait_for_timeout(1200)
            got = page.evaluate("[localStorage.getItem('nymbus.twin.v1'),localStorage.getItem('nymbus.yawoff')]")
            assert json.loads(got[0])["set"]["massKg"] == "77.7" and json.loads(got[1]) == yaw
            # bad files change nothing
            before = page.evaluate("localStorage.getItem('nymbus.yawoff')")
            for name, body in {"a.json": "not json", "b.json": json.dumps({"format": "dtom-calibration", "version": 3, "keys": {}}),
                               "c.json": json.dumps({"format": "dtom-calibration", "version": 1, "keys": {"nymbus.yawoff": "x"}})}.items():
                f = tmp_path / name
                f.write_text(body)
                page.set_input_files("#calFile", str(f))
                page.wait_for_function("document.getElementById('calInfo').textContent.startsWith('Import rejected')")
                assert page.is_hidden("#calApply")
            assert page.evaluate("localStorage.getItem('nymbus.yawoff')") == before
        finally:
            browser.close()


def _fs_run(page_url, script):
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        try:
            page = browser.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(page_url) else r.abort())
            page.goto(page_url + "/index.html")
            out = page.evaluate(script)
            assert errors == []
            return out
        finally:
            browser.close()


# synthetic angle stream: seg = [(seconds, {joint: degrees}, ctx)], fed every 50 ms through the page's fsFeed
FS_STREAM = """(segs)=>{window.__noSave=true;localStorage.removeItem('nymbus.fs.best.v1');__fs.start();let t=1000;
  for(const [sec,v,c] of segs){for(let i=0;i<sec*20;i++){__fs.feed(t,v,c||{});t+=50;}}
  __fs.stop();return {s:__fs.FS.summary,html:document.getElementById('fsPanel').innerHTML};}"""


def test_free_stretch_ignores_short_spike_and_counts_1_2s_hold(page_url):
    r = _fs_run(page_url, f"({FS_STREAM})([[2,{{hamL:20}}],[0.5,{{hamL:90}}],[2,{{hamL:20}}],"
                          f"[1.2,{{hamR:60}}]])")
    assert r["s"]["held_peak_deg"]["hamL"] == 20  # 0.5 s spike ignored
    assert r["s"]["held_peak_deg"]["hamR"] == 60  # 1.2 s hold counts
    assert "relative to your best" in r["html"]


def test_free_stretch_gap_flag_over_10_percent(page_url):
    r = _fs_run(page_url, f"({FS_STREAM})([[1.5,{{hamL:80,hamR:70,kneeFlexL:100,kneeFlexR:95}}]])")
    ham = next(e for e in r["s"]["sides"] if e["joint"] == "ham")
    knee = next(e for e in r["s"]["sides"] if e["joint"] == "kneeFlex")
    assert ham["gap_deg"] == 10 and ham["gap_pct"] == 12.5 and ham["flag"] is True
    assert knee["flag"] is False  # 5% gap


def test_free_stretch_compensation_note_when_trunk_leans_over_10(page_url):
    r = _fs_run(page_url, f"({FS_STREAM})([[1.5,{{hamL:70}},{{trunk:14}}],[1.5,{{hamR:70}},{{trunk:6}}]])")
    notes = r["s"]["compensation"]
    assert notes == [{"joint": "hamL", "segment": "trunk", "max_deg": 14}]


def _phone_page(p, page_url, info, stream):
    import json
    browser = launch(p)
    page = browser.new_page(viewport={"width": 1000, "height": 900})
    page.on("pageerror", lambda e: pytest.fail(str(e)))

    def route(r):
        url = r.request.url
        if url.endswith("/api/info"):
            return r.fulfill(json={"code": "000000", "phone_url": "https://x/phone", "phones": info})
        if url.endswith("/api/stream"):
            return r.fulfill(body=f"data: {json.dumps({'phones': stream})}\n\n", content_type="text/event-stream")
        return r.continue_() if url.startswith(page_url) else r.abort()

    page.route("**/*", route)
    page.goto(page_url + "/index.html")
    return browser, page


def test_pc_page_phone_tile_draws_stick_figure_and_heartbeat_state(page_url):
    img = [[0.5, 0.5, 0.0, 0.0]] * 33
    img = [list(q) for q in img]
    for i, (x, y) in {11: (0.4, 0.3), 12: (0.6, 0.3), 23: (0.42, 0.6), 24: (0.58, 0.6)}.items():
        img[i] = [x, y, 0.0, 0.99]
    info = [{"cam": "C", "age": 0.1, "state": "streaming", "rtt_ms": 12},
            {"cam": "D", "age": None, "state": "connected", "rtt_ms": 7}]
    stream = {"C": {"world": [[0, 0, 0]] * 33, "img": img, "t": 1}}
    with sync_api.sync_playwright() as p:
        browser, page = _phone_page(p, page_url, info, stream)
        try:
            page.wait_for_selector('.phonetile[data-cam="C"]')
            tile_c, tile_d = page.locator('.phonetile[data-cam="C"]'), page.locator('.phonetile[data-cam="D"]')
            assert "Camera C · phone (joints only)" in tile_c.inner_text()
            assert "streaming" in tile_c.inner_text() and "12 ms" in tile_c.inner_text()
            assert "connected, no person" in tile_d.inner_text() and "7 ms" in tile_d.inner_text()
            assert tile_c.bounding_box()["width"] == tile_d.bounding_box()["width"]
            page.wait_for_function(
                "(()=>{const c=document.querySelector('.phonetile[data-cam=C] canvas');"
                "return c.getContext('2d').getImageData(0,0,c.width,c.height).data.some((v,i)=>i%4==3&&v>0)})()", timeout=5000)
            blank = page.evaluate(  # the heartbeat-only tile stays empty: no joints are invented
                "(()=>{const c=document.querySelector('.phonetile[data-cam=D] canvas');"
                "return !c.getContext('2d').getImageData(0,0,c.width,c.height).data.some((v,i)=>i%4==3&&v>0)})()")
            assert blank
        finally:
            browser.close()


def test_phone_page_hint_and_camera_fallback_order(page_url):
    """Back camera: exact facingMode fails (as on some tablets), then the preference, then plain video."""
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        try:
            page = browser.new_page()
            page.add_init_script("""window.__calls=[];const g=navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
              navigator.mediaDevices.getUserMedia=async c=>{window.__calls.push(c.video);
              if(c.video.facingMode&&c.video.facingMode.exact)throw new Error('OverconstrainedError');return g({video:true})};""")

            def route(r):
                if r.request.url.endswith("/api/pair"):
                    return r.fulfill(json={"ok": True, "cam": "C"})
                return r.continue_() if r.request.url.startswith(page_url) else r.abort()

            page.route("**/*", route)
            page.goto(page_url + "/phone.html")
            assert "Side view: 90 degrees to your side, chest height, 1.5-2 m, upright." in page.inner_text("#hint")
            page.fill("#code", "123456")
            page.click("#go")
            page.wait_for_function("window.__calls.length>=2")
            calls = page.evaluate("window.__calls")
            assert calls[0]["facingMode"] == {"exact": "environment"}
            assert calls[1]["facingMode"] == "environment"
            page.wait_for_function("document.querySelectorAll('#facing option').length>=1")
        finally:
            browser.close()


def _view_page(p, page_url, size=(1280, 900)):
    browser = launch(p)
    page = browser.new_page(viewport={"width": size[0], "height": size[1]})
    page.on("pageerror", lambda e: pytest.fail(str(e)))
    page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(page_url) else r.abort())
    page.goto(page_url + "/index.html")
    return browser, page


def _drag(page, dx, dy):
    b = page.locator("#twin").bounding_box()
    x, y = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + dx / 2, y + dy / 2)
    page.mouse.move(x + dx, y + dy)
    page.mouse.up()


PROJ = "JSON.stringify(__view.project({x:.3,y:.2,z:.1},960,720))"


def test_twin_view_drag_wheel_reset_persist_and_export(page_url, tmp_path):
    import json
    with sync_api.sync_playwright() as p:
        browser, page = _view_page(p, page_url)
        try:
            page.evaluate("window.__noSave=true")
            before = page.evaluate(PROJ)
            _drag(page, 100, 40)
            stored = json.loads(page.evaluate("localStorage.getItem('nymbus.view.v1')"))
            assert abs(stored["yaw"] - (0.6 + 100 / 200)) < 0.05 and abs(stored["pitch"] - (0.2 + 40 / 200)) < 0.05
            assert page.evaluate(PROJ) != before
            _drag(page, 0, 4000)   # tilt clamps to 60 degrees
            assert abs(json.loads(page.evaluate("localStorage.getItem('nymbus.view.v1')"))["pitch"] - 1.0472) < 0.01
            _drag(page, 0, -8000)  # and -10 degrees
            assert abs(json.loads(page.evaluate("localStorage.getItem('nymbus.view.v1')"))["pitch"] + 0.1745) < 0.01
            page.locator("#twin").hover()
            page.mouse.wheel(0, -100000)
            assert page.evaluate("__view.state().zoom") == 2.5
            page.mouse.wheel(0, 100000)
            assert page.evaluate("__view.state().zoom") == 0.6
            page.mouse.wheel(0, -500)
            assert json.loads(page.evaluate("localStorage.getItem('nymbus.view.v1')"))["zoom"] > 0.6
            with page.expect_download() as d:
                page.click("#calExport")
            out = tmp_path / "cal.json"
            d.value.save_as(out)
            assert "nymbus.view.v1" in json.loads(out.read_text())["keys"]
            page.reload()   # persisted view is restored
            assert abs(page.evaluate("__view.state().pitch") + 0.1745) < 0.01
            page.click("#resetView")
            assert page.evaluate("(()=>{const s=__view.state();return [s.yaw,s.pitch,s.zoom]})()") == [0.6, 0.2, 1]
            assert page.evaluate(PROJ) == before
        finally:
            browser.close()


def test_twin_pinch_zoom_clamps(page_url):
    with sync_api.sync_playwright() as p:
        browser, page = _view_page(p, page_url)
        try:
            page.evaluate("""()=>{const t=document.getElementById('twin');
              const ev=(type,id,x)=>t.dispatchEvent(new PointerEvent(type,{pointerId:id,pointerType:'touch',clientX:x,clientY:100,bubbles:true}));
              t.setPointerCapture=()=>{};ev('pointerdown',1,100);ev('pointerdown',2,200);ev('pointermove',2,2000);ev('pointerup',2,2000);ev('pointerup',1,100);
              window.__z1=__view.state().zoom;ev('pointerdown',1,100);ev('pointerdown',2,1000);ev('pointermove',2,101);ev('pointerup',2,101);ev('pointerup',1,100);}""")
            assert page.evaluate("window.__z1") == 2.5
            assert page.evaluate("__view.state().zoom") == 0.6
        finally:
            browser.close()


def test_twin_draw_frame_time(page_url):
    import os
    limit = 8 if os.environ.get("CI") else 4
    with sync_api.sync_playwright() as p:
        browser, page = _view_page(p, page_url, (1280, 720))
        try:
            page.evaluate("()=>{twin.width=1280;twin.height=720;document.getElementById('solid').checked=true;document.getElementById('avatar').value='human';}")
            page.evaluate("__benchDraw(5)")
            ms = page.evaluate("__benchDraw(60)")
            print(f"drawBody mean {ms:.2f} ms at 1280x720 (limit {limit})")
            assert ms < limit
        finally:
            browser.close()


def test_camera_tiles_fit_the_window_at_1080p(page_url):
    info = [{"cam": "C", "age": 0.1, "state": "streaming", "rtt_ms": 12}]
    with sync_api.sync_playwright() as p:
        browser, page = _phone_page(p, page_url, info, {})
        try:
            page.set_viewport_size({"width": 1920, "height": 1080})
            page.wait_for_selector('.phonetile[data-cam="C"]')
            page.locator(".cams").scroll_into_view_if_needed()
            boxes = [t.bounding_box() for t in page.locator(".cams .cam").all()]
            assert len(boxes) == 3
            assert "Camera C · phone (joints only)" in page.locator(".phonetile").inner_text()
            for b in boxes:
                assert b["x"] >= 0 and b["y"] >= 0 and b["x"] + b["width"] <= 1920 and b["y"] + b["height"] <= 1080
            assert len({round(b["width"]) for b in boxes}) == 1 and len({round(b["height"]) for b in boxes}) == 1
            assert abs(boxes[0]["width"] / boxes[0]["height"] - 4 / 3) < 0.02
        finally:
            browser.close()


def _demo_visible(page):
    return {i: page.locator(i).is_visible() for i in ("#demoBanner", "#sendNymbus", "#nymbusToken", "#phoneBox", "#netRow")}


def test_demo_mode_banner_hides_nymbus_and_calls_no_api(page_url):
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        try:
            page = browser.new_page()
            seen = []
            page.on("request", lambda r: seen.append(r.url))
            page.goto(page_url + "/index.html?demo=1")
            page.wait_for_timeout(2500)
            v = _demo_visible(page)
            assert v == {"#demoBanner": True, "#sendNymbus": False, "#nymbusToken": False, "#phoneBox": False,
                         "#netRow": False}  # bug 22: no phone-link picker in the demo
            assert "Runs on this device. No video or data leaves your browser." in page.locator("#demoBanner").inner_text()
            assert not [u for u in seen if "127.0.0.1:8000" in u or "/api/" in urlparse(u).path]
        finally:
            browser.close()


VENDOR = DTOM / "vendor" / "mediapipe"


def _demo_requests(page_url, until_js, timeout=15000):
    """Open the demo and record every request it makes. Anything that is not a GET for this site's own
    static files (another host, or /api/ on this host) is aborted and recorded as foreign."""
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        try:
            page = browser.new_page()
            own, foreign = [], []

            def gate(route):
                r = route.request
                if r.url.startswith(page_url + "/") and r.method == "GET" and not urlparse(r.url).path.startswith("/api/"):
                    own.append(urlparse(r.url).path)
                    return route.continue_()
                foreign.append(f"{r.method} {r.url}")
                return route.abort()

            page.route("**/*", gate)
            page.goto(page_url + "/index.html?demo=1")
            page.wait_for_function(until_js, timeout=timeout)
            page.wait_for_timeout(3000)  # anything requested after load counts too
            return own, foreign, page.inner_text("#status")
        finally:
            browser.close()


def test_demo_requests_only_its_own_static_assets(page_url):
    """M3 Pages demo: after load the page asks only its own site for files (page, pose library, wasm, models).
    No CDN, no model host, no API. Without the fetched models (CI) the start fails cleanly; the requests still count."""
    own, foreign, _ = _demo_requests(
        page_url, "/Could not start|Tracking/.test(document.querySelector('#status')?.textContent||'')")
    assert foreign == [], foreign
    assert "/vendor/mediapipe/vision_bundle.mjs" in own, own


@pytest.mark.skipif(not (VENDOR / "models" / "pose_landmarker_lite.task").exists(),
                    reason="run scripts/fetch-dtom-models.sh to test the self-hosted models end to end")
def test_demo_tracks_with_self_hosted_models_and_no_outside_request(page_url):
    own, foreign, st = _demo_requests(page_url, "document.querySelector('#status')?.textContent.startsWith('Tracking')",
                                      timeout=60000)
    assert foreign == [], foreign
    assert "/vendor/mediapipe/models/pose_landmarker_lite.task" in own, own
    assert any(u.startswith("/vendor/mediapipe/wasm/") and u.endswith(".wasm") for u in own), own


def test_localhost_keeps_nymbus_controls_and_no_banner(page_url):
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        try:
            page = browser.new_page()
            page.goto(page_url + "/index.html")
            page.wait_for_timeout(1500)
            v = _demo_visible(page)
            assert v == {"#demoBanner": False, "#sendNymbus": True, "#nymbusToken": True, "#phoneBox": True,
                         "#netRow": True}
        finally:
            browser.close()


def test_marked_monitors_persist_show_and_clear(page_url):
    """Several screens: a monitor marked earlier is loaded, listed with its angle, and Forget clears it."""
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        try:
            page = browser.new_page()
            page.goto(page_url + "/index.html")
            page.evaluate("""localStorage.setItem('nymbus.screens', JSON.stringify([{name:'monitor 2', gp:5, gy:-30}]))""")
            page.reload()
            page.wait_for_timeout(1500)
            info = page.inner_text("#screensInfo")
            assert "monitor 2" in info and "eye level" in info
            page.click("#clearScreens")
            assert page.inner_text("#screensInfo") == "laptop only"
            assert page.evaluate("localStorage.getItem('nymbus.screens')") is None
        finally:
            browser.close()


POSTURE_HOLD = """()=>{window.__noSave=true;const H=__posture.hold,out=[];
  for(const [p,t] of [['sitting',0],['standing',1000],['standing',9000],['–',9500],['standing',11001],
                      ['sitting',12000],['standing',13000],['sitting',14000],['sitting',23999],['sitting',24000]])out.push(H(p,t));
  return out;}"""


def test_posture_switches_only_after_10_s(page_url):
    assert _fs_run(page_url, POSTURE_HOLD) == [
        "sitting", "sitting", "sitting", "–", "standing",  # standing held 10 s from t=1 s: switches at 11 s
        "standing", "standing", "standing", "standing", "sitting"]  # back to sitting only after 10 s more


DRIVE_AND_SEAT = """()=>{window.__noSave=true;const P=__posture,L=document.getElementById('legsHidden'),day=24*3600*1000,out={};
  P.shadow.seat={x:0,y:0,z:0,at:new Date(Date.now()-3600*1000).toISOString()};P.seatExpire();out.kept1h=!!P.shadow.seat;
  P.shadow.seat.at=new Date(Date.now()-day-3600*1000).toISOString();P.seatExpire();out.kept25h=!!P.shadow.seat;
  L.value='auto';P.driveLegs(true);out.driving=L.value;P.driveLegs(false);out.afterDrive=L.value;
  L.value='standing';P.driveLegs(false);out.userChoiceKept=L.value;       // no drive in progress: a user's choice stays
  for(const id of ['driveCancel','drivePark']){P.driveLegs(true);document.getElementById(id).click();out[id]=L.value;}
  P.shadow.seat={x:0,y:0,z:0,at:new Date().toISOString()};L.value='seated';
  document.getElementById('resetAlign').click();out.resetSeat=P.shadow.seat;out.resetLegs=L.value;
  return out;}"""


def test_drive_legs_reset_and_seat_marker_expires(page_url):
    r = _fs_run(page_url, DRIVE_AND_SEAT)
    assert r["kept1h"] is True and r["kept25h"] is False  # seat marker expires after 24 h
    assert r["driving"] == "seated" and r["afterDrive"] == "auto"
    assert r["userChoiceKept"] == "standing"
    assert r["driveCancel"] == "auto" and r["drivePark"] == "auto"
    assert r["resetSeat"] is None and r["resetLegs"] == "auto"  # Reset camera alignment = cameras moved


def test_reload_after_a_drive_and_an_old_seat_marker(page_url):
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        try:
            page = browser.new_page()
            page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(page_url) else r.abort())
            page.goto(page_url + "/index.html")
            page.evaluate("""()=>{window.__noSave=true;const old=new Date(Date.now()-2*24*3600*1000).toISOString();
              localStorage.setItem('nymbus.twin.v1',JSON.stringify({v:3,savedAt:Date.now(),set:{activity:'driving',legsHidden:'seated'},
                seat:{x:0,y:0,z:0,at:old}}));}""")
            page.reload()
            got = page.evaluate("[document.getElementById('legsHidden').value,document.getElementById('activity').value,"
                                "__posture.shadow.seat,document.getElementById('seatBtn').textContent]")
            assert got == ["auto", "auto", None, "Mark my seat"]
        finally:
            browser.close()


FATIGUE_RUN = """()=>{window.__noSave=true;const F=__fatigue,step=F.step,trace=[];let fat=0;
  for(let s=0;s<20*60;s+=.5)fat=step(fat,.20,.5);        // high load (20% of max) for 20 min
  trace.push(fat);
  for(let m=1;m<=5;m++){for(let s=0;s<60;s+=.5)fat=step(fat,.02,.5);trace.push(fat);}   // then low load (2%) for 5 min
  // a 15 min break off camera in good light (presence 'away', v5): the next pose counts it as rest, not a 0.5 s step
  const M=__minute,t0=performance.now();M.run(true);M.CAMS[0].off=false;M.CAMS[0].luma=.6;M.reset();
  F.strain.fat.back=1.2;F.strain.fat.neck=1.2;F.strain.last=t0-900000;F.strain.seenT=F.strain.last;M.PRESENCE.lastT=0;
  for(let s=900;s>=0;s--)M.presence(t0-s*1000);F.compute();M.run(false);
  return {trace,rate:F.FATIGUE.BUILD_RATE,afterBreak:[F.strain.fat.back,F.strain.fat.neck]};}"""


def test_fatigue_builds_under_high_load_then_falls_when_load_is_low(page_url):
    r = _fs_run(page_url, FATIGUE_RUN)
    t = r["trace"]
    assert r["rate"] == 0.5  # build rate unchanged (named constant)
    assert t[0] >= 1.0  # 20 min at 20% reaches the 'take a break' point
    assert all(b < a for a, b in zip(t, t[1:]))  # falls every minute once the load is low
    assert t[-1] < 0.35 * t[0]  # 4 min recovery time constant: about 70% gone after 5 min
    assert all(v < 0.1 for v in r["afterBreak"])  # 15 min away from the cameras: recovered, not frozen at 100%


FATIGUE_FACE_ONLY = """()=>{window.__noSave=true;const F=__fatigue,S=F.strain,t0=performance.now();
  // camera A lost the body 10 min ago; camera B kept seeing the face the whole time (last seen just now)
  S.fat.back=.8;S.fat.neck=.8;S.last=t0-600000;
  for(let s=600;s>=0;s-=1)F.seen(t0-s*1000);
  F.compute();return [S.fat.back,S.fat.neck];}"""


def test_fatigue_holds_while_a_camera_still_sees_the_face(page_url):
    back, neck = _fs_run(page_url, FATIGUE_FACE_ONLY)
    assert abs(back - 0.8) < 0.01 and abs(neck - 0.8) < 0.01  # held: no 10-min rest credit, no build


SMALL_FIXES = """()=>{window.__noSave=true;const S=__small,out={};
  // bug 13: a fresh low-back state reads in seconds, never 'for 0 min'
  S.LOWER.lumbar.state='rounded';S.LOWER.lumbar.s=20;out.lumbar20=S.lowerLine().map(l=>l[0]).join(' | ');
  S.LOWER.lumbar.s=180;out.lumbar180=S.lowerLine().map(l=>l[0]).join(' | ');S.LOWER.lumbar.state='';
  // bug 1: calves unseen, or capped at 100%
  S.LOWER.pct.calf=null;out.calfNull=S.lowerLineBase()[0][0];S.LOWER.pct.calf=1500;out.calfBig=S.lowerLineBase()[0][0];
  // bug 2: 'zoomed in' only when the crop really is zoomed
  const k=Object.keys(S.REGION)[0];S.FOCUS.region=k;S.FOCUS.cam='A';S.strain.metric={[k]:0};S.CAMS[0].zs={cx:0,cy:0,z:1,auto:1,miss:0};
  out.zoom1=S.focusLines()[0][0];S.CAMS[0].zs.z=2;out.zoom2=S.focusLines()[0][0];S.FOCUS.region=null;
  // bug 6: off by default; with it on, covers go the moment the camera stops seeing your torso
  const cb=document.getElementById('blurOthers');out.coverDefault=cb.checked;cb.checked=true;
  const pt=(x,y)=>({x,y,z:0,visibility:.9}),me=Array.from({length:33},()=>pt(.5,.3));
  me[11]=pt(.45,.3);me[12]=pt(.55,.3);me[23]=pt(.46,.55);me[24]=pt(.54,.55);me[25]=pt(.46,.75);me[26]=pt(.54,.75);
  const c=S.CAMS[0],box=[.0,.2,.2,.9];
  c.res={landmarks:[me]};c.others={t:performance.now(),boxes:[box]};out.trustedCovers=S.coverBoxes(c).length;
  c.res={landmarks:[]};out.lostCovers=S.coverBoxes(c).length;out.othersAfterLost=c.others;
  cb.checked=false;return out;}"""


def test_small_text_and_cover_fixes(page_url):
    r = _fs_run(page_url, SMALL_FIXES)
    assert "for 20 s" in r["lumbar20"] and "0 min" not in r["lumbar20"]  # bug 13
    assert "for 3 min" in r["lumbar180"]
    assert "calves unseen" in r["calfNull"]  # bug 1
    assert "calves 100%" in r["calfBig"] and "999" not in r["calfBig"]
    assert "zoomed in" not in r["zoom1"] and r["zoom2"].endswith("camera A zoomed in")  # bug 2
    assert r["coverDefault"] is False  # bug 6: cover off by default
    assert r["trustedCovers"] == 1 and r["lostCovers"] == 0 and r["othersAfterLost"] is None


LAPTOP = """()=>{const f=__laptopTop,eye={x:0,y:-.6,z:0},out={};
  const near=(r,fwd)=>{const l=Math.hypot(fwd.x,fwd.z);return (r.T.x-eye.x)*fwd.x/l+(r.T.z-eye.z)*fwd.z/l;};
  for(const [name,cam,fwd] of [['close',{x:0,y:.05,z:-.08},{x:0,y:0,z:-1}],     // raised laptop, distance read short
                               ['level',{x:.02,y:-.01,z:-.03},{x:0,y:0,z:-1}],   // camera almost at the eye
                               ['turned',{x:.06,y:.08,z:-.06},{x:.6,y:0,z:-.8}], // facing off-axis
                               ['normal',{x:.03,y:.12,z:-.55},{x:0,y:0,z:-1}]]){ // a usual 55 cm laptop: left alone
    const r=f(eye,cam,fwd);out[name]={top:near(r,fwd),screenNear:near(r,fwd)-.05,deckNear:near(r,fwd)-r.deck,
      dy:r.T.y-(eye.y+cam.y),moved:Math.hypot(r.T.x-(eye.x+cam.x),r.T.z-(eye.z+cam.z))};}
  return out;}"""


def test_laptop_prop_stays_in_front_of_the_face(page_url):
    r = _fs_run(page_url, LAPTOP)
    for name in ("close", "level", "turned"):
        assert r[name]["screenNear"] >= 0.25 - 1e-9, name  # whole screen >= 25 cm in front of the eye
        assert r[name]["deckNear"] >= 0.10 - 1e-9, name  # keyboard stops >= 10 cm in front of the eye
        assert abs(r[name]["dy"]) < 1e-9, name  # height as measured
    assert r["normal"]["moved"] < 1e-9 and abs(r["normal"]["top"] - 0.55) < 1e-9  # a real distance is not touched


def test_new_minute_carries_current_version(page_url):
    """The minute log's version value: v5 = v4 plus wall-clock minutes with gap records and one presence state
    (051 PR A)."""
    doc = _fs_run(page_url, "()=>{window.__noSave=true;__minute.flush();return __minute.log[__minute.log.length-1];}")
    assert doc["version"] == "v5"
    assert doc["schema"] == "nymbus.twin_minute.v1" and doc["source"] == "dtom"


def _cal_import(page, tmp_path, name, body):
    import json
    f = tmp_path / name
    f.write_text(json.dumps(body))
    page.set_input_files("#calFile", str(f))
    page.wait_for_function("/^Import (preview|rejected)/.test(document.getElementById('calInfo').textContent)")
    return page.inner_text("#calInfo")


def test_calibration_v2_carries_standing_eye_height_and_v1_falls_back(page_url, tmp_path):
    """Bug 12 part B: v2 files carry nymbus.standeye; a v1 file imports without it and clears a stale value."""
    import json
    eye = {"B": {"h": 0.42, "at": "2026-11-01T10:00:00Z", "n": 30}}   # synthetic
    twin = {"v": 3, "savedAt": 1700000000000, "set": {"massKg": "70"}}
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        try:
            ctx = browser.new_context(accept_downloads=True)
            page = ctx.new_page()
            page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(page_url) else r.abort())
            page.goto(page_url + "/index.html")
            page.evaluate("([t,e])=>{window.__noSave=true;localStorage.setItem('nymbus.twin.v1',JSON.stringify(t));"
                          "localStorage.setItem('nymbus.standeye',JSON.stringify(e));}", [twin, eye])
            with page.expect_download() as d:
                page.click("#calExport")
            out = tmp_path / "cal2.json"
            d.value.save_as(out)
            data = json.loads(out.read_text())
            assert data["version"] == 2 and data["keys"]["nymbus.standeye"] == eye
            # v2 round trip keeps it
            page.evaluate("localStorage.clear()")
            info = _cal_import(page, tmp_path, "v2.json", data)
            assert "standing eye height camera B" in info
            page.evaluate("window.__noSave=true")
            page.click("#calApply")
            page.wait_for_load_state("load")
            page.wait_for_timeout(1200)
            assert page.evaluate("__standEye.get()") == eye
            # an old v1 file: accepted, no eye height, and the stored one is cleared (also if a v1 file smuggles the key)
            v1 = {"format": "dtom-calibration", "version": 1, "exported_at": "2026-11-13T09:00:00Z",
                  "keys": {"nymbus.twin.v1": twin, "nymbus.standeye": {"B": {"h": 9}}}}
            info = _cal_import(page, tmp_path, "v1.json", v1)
            assert info.startswith("Import preview") and "standing eye height none" in info
            page.evaluate("window.__noSave=true")
            page.click("#calApply")
            page.wait_for_load_state("load")
            page.wait_for_timeout(1200)
            assert page.evaluate("localStorage.getItem('nymbus.standeye')") is None
            assert page.evaluate("__standEye.get()") == {}
            # fallback = part A: knees unseen, face seen, no eye height → head says nothing, posture stays '–'
            got = page.evaluate("""()=>{window.__noSave=true;const S=__standEye;Object.assign(S.FACE,{camKey:'B',cam:{x:0,y:.05,z:.6},t:performance.now()});
              S.render({'L hip':100,'R hip':100});return [S.head(),document.getElementById('posture').textContent];}""")
            assert got == [None, "–"]
            # a bad eye-height value is rejected and changes nothing
            info = _cal_import(page, tmp_path, "bad.json", {"format": "dtom-calibration", "version": 2,
                                                            "keys": {"nymbus.standeye": {"B": {"h": "tall"}}}})
            assert info.startswith("Import rejected") and page.is_hidden("#calApply")
        finally:
            browser.close()


STAND_EYE_RUN = """()=>{window.__noSave=true;const S=__standEye,F=S.FACE,H=__posture.PHOLD,out=[];
  const at=(key,y)=>{Object.assign(F,{camKey:key,cam:{x:0,y,z:.6},t:performance.now()});S.render({'L hip':100,'R hip':100});
    return document.getElementById('posture').textContent;};
  S.set({B:{h:.40,at:'2026-12-01T09:00:00Z',n:20}});
  out.push(at('B',.05));                 // eye .35 m below standing height: sitting
  out.push(at('B',.38));                 // back up at standing height: held for 10 s
  H.candT-=10001;out.push(at('B',.38));  // ...then standing
  out.push(at('B',.20));                 // in between (.20 m drop): no head verdict, stays standing
  out.push(S.head());
  out.push(at('A',.05),S.head());        // camera A has no eye height: no head verdict
  F.t=performance.now()-2000;F.camKey='B';out.push(S.head());   // face not seen for 2 s: no head verdict
  const eyes=Array.from({length:12},(_,i)=>({k:'B',y:.40+(i%3)*.01}));
  out.push(S.from(eyes,'2026-12-01T10:00:00Z'),S.get().B.h);
  S.set({});out.push(S.from(eyes.slice(0,3),'x'),Object.keys(S.get()).length);
  S.set({B:{h:.4,at:'x'}});document.getElementById('resetAlign').click();
  out.push(Object.keys(S.get()).length,localStorage.getItem(S.KEY));
  return out;}"""


def test_hidden_knees_use_standing_eye_height(page_url):
    """Bug 12 part B: with the knees unseen, head height in the face camera vs its standing eye height decides."""
    out = _fs_run(page_url, STAND_EYE_RUN)
    assert out[0:4] == ["sitting", "sitting", "standing", "standing"]
    assert out[4] is None
    assert out[6] is None and out[7] is None
    assert out[8] == " Standing eye height saved for camera B." and out[9] == 0.41
    assert out[10].startswith(" Face not seen") and out[11] == 0
    assert out[12:14] == [0, None]


LINK_RUN = """()=>{window.__noSave=true;const M=__minute,out={};
  M.flush();M.views([{c:{key:'C'}},{c:{key:'A'}}]);M.run(true);M.tick();M.views([]);M.tick();M.run(false);   // A and C sent joints; B ran but saw no one
  const base={off:0,t_recv:null};
  M.netSample('C',{...base,seq:1,t_cap:Date.now()-40,link:'hotspot',rtt:12.4,bytes:1517});    // server knew the path
  M.netSample('D',{...base,seq:1,t_cap:Date.now()-40});                   // older server / Docker: no link → selector
  out.log={C:M.NET.C.log[0][4],D:M.NET.D.log[0][4]};out.v2={C:M.NET.C.log[0].slice(5),D:M.NET.D.log[0].slice(5)};
  M.flush();const d=M.log[M.log.length-1];out.joint=d.joint_cameras;out.net=d.net;out.version=d.version;return out;}"""


def test_minute_records_joint_cameras_and_link_from_path(page_url):
    """Item d: minutes list the cameras whose joints went into the body; each phone sample's link label comes
    from the server (actual path), the page selector only as a fallback."""
    out = _fs_run(page_url, LINK_RUN)
    assert out["joint"] == ["A", "C"]
    assert out["log"] == {"C": "hotspot", "D": "wifi"}   # wifi = the selector's default
    assert out["net"]["C"]["link"] == "hotspot" and out["net"]["C"]["link_src"] == "ip"
    assert out["net"]["D"]["link"] == "wifi" and out["net"]["D"]["link_src"] == "selector"
    assert out["version"] == "v5"
    # net_log.v2 columns off_ms, rtt_ms, bytes (P1 exclusion rule and measured payload)
    assert out["v2"] == {"C": [0, 12, 1517], "D": [0, None, None]}


# ---- 051 PR B: bugs 19-23 (synthetic values only) ----

HOLD_RUN = """()=>{window.__noSave=true;const H=__hold,min=60000,out={};
  H.strain.posStart=Date.now()-3*60*min;H.setSession(Date.now()-5*min);out.capped=H.held();     // 3 h old clock, 5 min session
  H.setSession(Date.now());H.restart();out.atStart=H.held();
  H.strain.posStart=Date.now()-20*min;H.setSession(Date.now()-60*min);out.before=H.held();
  H.PHOLD.stable=null;H.PHOLD.cand=null;H.hold('sitting',0);H.hold('standing',1000);out.pending=H.held();
  H.hold('standing',11000);out.afterSwitch=H.held();                                              // switch accepted at 10 s
  return out;}"""


def test_same_position_restarts_on_session_and_posture_switch(page_url):
    """Bug 19: the hold clock restarts at Start and on a sit/stand switch; never more than this session's time."""
    out = _fs_run(page_url, HOLD_RUN)
    assert 4.9 < out["capped"] <= 5.01
    assert out["atStart"] < 0.01
    assert 19.9 < out["before"] < 20.1 and 19.9 < out["pending"] < 20.1  # a pending switch does not restart it
    assert out["afterSwitch"] < 0.01


def test_minute_caps_hip_flexors_at_100(page_url):
    """Bug 20: three hours seated is 450% of the 40-min limit internally, 100 in the minute and on screen."""
    out = _fs_run(page_url, """()=>{window.__noSave=true;const S=__small;S.strain.sitStart=Date.now()-3*3600*1000;
      S.LOWER.pct.hipflex=450;__minute.flush();const d=__minute.log[__minute.log.length-1];
      return {pct:d.lower_body.hip_flexor_pct,line:S.lowerLineBase()[0][0]};}""")
    assert out["pct"] == 100
    assert "hip flexors 100%" in out["line"] and "450" not in out["line"]


# a synthetic two-dimensional "image" pose: side view = shoulders and hips almost on top of each other
AUTO_RUN = """()=>{window.__noSave=true;const A=__autoscan,out={};
  const img=(side,vis)=>Array.from({length:33},(_,i)=>{const x=[11,23].includes(i)?(side?.50:.40):[12,24].includes(i)?(side?.51:.60):.5;
    const y=i<11?.15:i<23?.3:i<25?.6:i<29?.8:.95;return {x,y,visibility:vis(i)};});
  const all=()=>1,noFeet=i=>[27,28,31,32].includes(i)?0:1;
  A.setSide(-1e9);
  out.ok=A.gate([{c:{luma:.6},img:img(true,all)}]);
  out.dark=A.gate([{c:{luma:.2},img:img(true,all)}]);
  out.feet=A.gate([{c:{luma:.6},img:img(true,noFeet)}]);
  out.front=A.gate([{c:{luma:.6},img:img(false,all)}]);
  out.phoneOnly=A.gate([{c:{},img:img(true,all)}]);
  const DEF={pelvis:.26,shoulders:.36,torsoL:.5,torsoR:.5,uarmL:.29,uarmR:.29,farmL:.26,farmR:.26,thighL:.43,thighR:.43,shinL:.42,shinR:.42};
  const fill=(k,n=40)=>Object.fromEntries(Object.entries(DEF).map(([b,v])=>[b,Array(n).fill(v*(k[b]||1))]));
  // first model, left/right thighs 10% apart: rejected, no model
  A.scan.done=false;A.scan.len={};A.AUTO.prev=null;A.AUTO.stage=fill({thighL:1.1});
  out.firstLR=A.commit();out.doneAfterLR=A.scan.done;
  // first model, consistent: accepted
  A.AUTO.stage=fill({});out.first=A.commit();out.thigh0=A.boneLen('thighL');
  // +3% everywhere: accepted, previous model kept
  A.AUTO.stage=fill(Object.fromEntries(Object.keys(DEF).map(b=>[b,1.03])));out.small=A.commit();
  out.hasPrev=!!A.AUTO.prev;out.thigh1=A.boneLen('thighL');
  // both shins 10% longer (no left/right gap, but > 5% from the model): rejected, model unchanged
  A.AUTO.stage=fill({shinL:1.1,shinR:1.1});out.big=A.commit();out.thigh2=A.boneLen('thighL');out.stageCleared=!Object.keys(A.AUTO.stage).length;
  // roll back the accepted +3% update
  out.undo=A.undo();out.thigh3=A.boneLen('thighL');out.undoAgain=A.undo();
  return out;}"""


def test_auto_scan_accepts_only_checked_updates_and_rolls_back(page_url):
    """Bug 21: staging only in a full view, good light and a side view; reject > 5% bone change or > 8% left/right
    gap; the model before an accepted update is kept for rollback."""
    out = _fs_run(page_url, AUTO_RUN)
    assert out["ok"] == ""
    assert out["dark"] == "waiting for good light"
    assert out["feet"] == "waiting for a full view (head to feet)"
    assert out["front"] == "waiting for a side view"
    assert out["phoneOnly"] == "waiting for good light"  # no light reading at all: no update
    assert out["firstLR"]["ok"] is False and "left/right" in out["firstLR"]["why"] and out["doneAfterLR"] is False
    assert out["first"]["ok"] is True and abs(out["thigh0"] - 0.43) < 1e-9
    assert out["small"]["ok"] is True and out["hasPrev"] is True
    assert out["thigh1"] > out["thigh0"]  # the accepted samples moved the median
    assert out["big"]["ok"] is False and "shin" in out["big"]["why"] and "> 5%" in out["big"]["why"]
    assert out["thigh2"] == out["thigh1"] and out["stageCleared"] is True
    assert out["undo"] is True and abs(out["thigh3"] - 0.43) < 1e-9 and out["undoAgain"] is False


INGEST = "http://127.0.0.1:8000/api/twin/minute"


def test_token_rejected_banner_persists_with_queued_count_until_stored(page_url):
    """Bug 23: after the first 401 a red banner says minutes are queued, not saved, with the count; it survives a
    reload and goes away once Nymbus stores a minute."""
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        try:
            page = browser.new_page()
            errors, answer, posts = [], {"status": 401}, []
            page.on("pageerror", lambda e: errors.append(str(e)))
            cors = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "Content-Type, X-Nymbus-Token",
                    "Access-Control-Allow-Methods": "POST"}

            def route(r):
                if r.request.url == INGEST:
                    if r.request.method == "OPTIONS":
                        return r.fulfill(status=204, headers=cors)
                    posts.append(r.request.headers.get("x-nymbus-token"))
                    return r.fulfill(status=answer["status"], headers=cors, json={})
                return r.continue_() if r.request.url.startswith(page_url) else r.abort()

            page.route("**/*", route)
            page.goto(page_url + "/index.html")
            assert page.locator("#tokenBanner").is_visible() is False
            page.evaluate("""()=>{localStorage.setItem('nymbus.token','synthetic-wrong-token');
              for(let i=0;i<3;i++)__send.queue.push({schema:'nymbus.twin_minute.v1',source:'dtom',synthetic:i});}""")
            page.evaluate("__send.send()")
            page.wait_for_function("!document.getElementById('tokenBanner').hidden")
            text = page.inner_text("#tokenBanner")
            assert "Nymbus rejected the token — minutes are queued, not saved" in text and "3 queued" in text
            assert posts == ["synthetic-wrong-token"]  # stops at the first 401
            page.reload()
            page.wait_for_function("!document.getElementById('tokenBanner').hidden")
            assert "3 queued" in page.inner_text("#tokenBanner")
            answer["status"] = 201
            page.evaluate("__send.send()")
            page.wait_for_function("document.getElementById('tokenBanner').hidden")
            assert page.evaluate("__send.queue.length") == 0 and page.evaluate("__send.rejected()") is False
            page.reload()
            page.wait_for_timeout(500)
            assert page.locator("#tokenBanner").is_visible() is False
            assert errors == []
        finally:
            browser.close()


def test_demo_never_shows_the_token_banner(page_url):
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        try:
            page = browser.new_page()
            page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(page_url) else r.abort())
            page.goto(page_url + "/index.html")
            page.evaluate("localStorage.setItem('nymbus.tokenRejected','1')")
            page.goto(page_url + "/index.html?demo=1")
            page.wait_for_timeout(500)
            assert page.locator("#tokenBanner").is_visible() is False
        finally:
            browser.close()


# ---- 051 PR A: bugs 17-18, minute v5 (synthetic values only) ----

GAP_RUN = """(hidden)=>{window.__noSave=true;const M=__minute,T0=Date.UTC(2026,0,5,8,11,11),min=60000;
  M.run(true);M.strain.seenT=performance.now();M.reset(T0);M.tick(T0+1000);   // tracking you at 08:11:12, last tick before the stall
  M.setHidden(hidden);                                                         // the tab is hidden (or not) during the stall
  const n0=M.log.length;M.tick(Date.UTC(2026,0,5,8,55,5));             // loop runs again at 08:55:05
  const out=M.log.slice(n0).map(d=>({s:d.t_start,e:d.t_end,gap:d.gap_reason||null,pres:d.presence,v:d.version}));
  M.run(false);return {out,next:M.M.start.toISOString(),doc:M.log[M.log.length-1]};}"""


def test_43_min_stall_gives_43_gap_minutes(page_url):
    """Bug 17: a 43-min stall inside a session is 43 one-minute records with gap_reason, not one long minute."""
    r = _fs_run(page_url, f"({GAP_RUN})(false)")
    out = r["out"]
    assert out[0]["s"] == "2026-01-05T08:11:11.000Z" and out[0]["e"] == "2026-01-05T08:12:00.000Z"  # ends on the boundary
    assert out[0]["gap"] is None
    gaps = out[1:]
    assert len(gaps) == 43 and {g["gap"] for g in gaps} == {"stopped"}
    assert gaps[0]["s"] == "2026-01-05T08:12:00.000Z" and gaps[-1]["e"] == "2026-01-05T08:55:00.000Z"
    assert all(g["pres"] == {"seen_s": 0, "away_s": 0, "unknown_s": 60} and g["v"] == "v5" for g in gaps)
    assert r["next"] == "2026-01-05T08:55:00.000Z"  # the next minute starts on the clock minute
    from twin_metrics.dtom import check_minute  # stdlib only: the ingest endpoint accepts a gap record as written
    check_minute(r["doc"])
    hidden = _fs_run(page_url, f"({GAP_RUN})(true)")["out"][1:]
    assert len(hidden) == 43 and {g["gap"] for g in hidden} == {"hidden"}


def test_no_detection_minute_is_marked_and_stop_writes_no_gaps(page_url):
    r = _fs_run(page_url, """()=>{window.__noSave=true;const M=__minute,T0=Date.UTC(2026,0,5,9,0,0);
      M.run(true);M.strain.seenT=-1e12;M.reset(T0);for(let s=1;s<60;s++)M.tick(T0+s*1000);
      const n0=M.log.length;M.tick(T0+60000);const d=M.log[n0];
      M.run(false);const n1=M.log.length;M.tick(T0+3*3600000);   // after Stop: no catch-up records
      return {gap:d.gap_reason,len:M.log.length-n1};}""")
    assert r["gap"] == "no_detection"
    assert r["len"] <= 1  # a flush of the open minute at most, never 180 gap records


PRESENCE_RUN = """(luma)=>{window.__noSave=true;const M=__minute,F=__fatigue,S=F.strain,t0=performance.now();
  M.run(true);M.CAMS[0].off=false;M.CAMS[0].luma=luma;M.CAMS[1].off=true;M.reset();
  S.fat.back=.8;S.fat.neck=.8;S.sitStart=Date.now()-3600000;S.sitAcc=600;S.seatedNow=true;   // 10 min seen sitting so far
  S.last=t0-600000;S.seenT=t0-600000;M.PRESENCE.lastT=0;M.PRESENCE.awayAcc=0;
  const states=new Set();for(let s=599;s>=1;s--)states.add(M.presence(t0-s*1000));   // 10 min, nobody detected
  const pres={...M.M.pres};F.compute();M.run(false);
  return {states:[...states],back:S.fat.back,neck:S.fat.neck,sitAcc:S.sitAcc,pres};}"""


def test_dark_room_user_present_is_unknown_fatigue_held_seated_unchanged(page_url):
    """Bug 18: no detection in dim light = unknown: fatigue holds, seated time does not grow."""
    r = _fs_run(page_url, f"({PRESENCE_RUN})(0.1)")
    assert r["states"] == ["unknown"]
    assert r["back"] > 0.79 and r["neck"] > 0.79  # held: only the one 0.5 s step of the pose itself, no 10-min rest
    assert r["sitAcc"] == 600
    assert r["pres"]["away"] == 0 and r["pres"]["unknown"] > 590


def test_walking_away_in_good_light_is_away_and_fatigue_recovers(page_url):
    """Bug 18: no detection in good light = away: fatigue rests (10 min at the 4-min time constant)."""
    r = _fs_run(page_url, f"({PRESENCE_RUN})(0.6)")
    assert r["states"] == ["away"]
    assert r["back"] < 0.8 * 0.1 and r["neck"] < 0.8 * 0.1
    assert r["sitAcc"] == 600  # away is not sitting
    assert r["pres"]["away"] > 590


def test_seated_time_grows_only_while_seen_sitting(page_url):
    r = _fs_run(page_url, """()=>{window.__noSave=true;const M=__minute,S=__fatigue.strain,t0=performance.now();
      M.run(true);M.reset();S.sitStart=Date.now();S.sitAcc=0;S.seatedNow=true;M.PRESENCE.lastT=0;
      for(let s=120;s>=1;s--){S.seenT=t0-s*1000;M.presence(t0-s*1000);}   // seen sitting for 2 min
      M.run(false);return S.sitAcc;}""")
    assert 118 <= r <= 120


def test_camera_labels_are_short_and_see_through(page_url):
    """Camera preview labels: just "A" / "B" on the video, semi-transparent; the device name is on hover."""
    out = _fs_run(page_url, """()=>{const r={};for(const id of ['tagA','tagB']){const e=document.getElementById(id),
      bg=getComputedStyle(e).backgroundColor,a=+(bg.match(/rgba?\\(([^)]+)\\)/)[1].split(',')[3]??1);
      r[id]={text:e.textContent,title:e.title,alpha:a};}return r;}""")
    assert out["tagA"]["text"] == "A" and out["tagB"]["text"] == "B"
    assert out["tagA"]["title"].startswith("Camera A") and out["tagB"]["title"].startswith("Camera B")
    assert out["tagA"]["alpha"] <= 0.4 and out["tagB"]["alpha"] <= 0.4


DRIVE_SESSION = """()=>{window.__noSave=true;const P=__posture,$=id=>document.getElementById(id),out={};localStorage.removeItem('dtom.drive_sessions.v1');
  const acc=(v)=>({n:2,sum:v*2,max:v+1});
  const doc=P.driveSessionDoc(1000000,1600000,{head_pitch_deg:acc(4),neck_load_pct:acc(10),upper_back_load_pct:acc(20),shoulders_load_pct:acc(5)},{glances:3,long:1,max:2.5,mirror:2});
  out.doc=doc;
  $('driveParked').checked=false;$('driveGo').click();out.startUnparked=P.DRIVE.phase;
  $('driveParked').checked=true;$('driveGo').click();out.startParked=P.DRIVE.phase;
  let spoke=0;const real=window.speechSynthesis&&speechSynthesis.speak;
  try{speechSynthesis.speak=()=>{spoke++;};}catch(e){}
  P.DRIVE.phase='';P.setDrive(true);P.speak('x');out.spokeWhileOn=spoke;
  $('drivePark').click();out.afterTap1=P.DRIVE.on;out.stored1=P.driveSessions().length;
  $('drivePark').click();out.afterTap2=P.DRIVE.on;out.stored2=P.driveSessions().length;
  P.speak('x');out.spokeAfter=spoke;
  out.minutesTouched=typeof MINLOG!=='undefined'?MINLOG.length:0;
  return out;}"""


def test_drive_session_is_own_record_all_estimates_and_parked_only(page_url):
    r = _fs_run(page_url, DRIVE_SESSION)
    d = r["doc"]
    assert d["schema"] == "nymbus.drive_session.v1" and d["context"] == "drive"
    assert d["posture_model"] == "sitting-only" and d["all_values"] == "estimate"
    assert set(d["posture"]) == {"head", "neck", "upper_back", "shoulders"}
    assert all(v["estimate"] is True for v in d["posture"].values())
    assert d["posture"]["neck"]["mean"] == 10 and d["duration_s"] == 600
    assert "twin_minute" not in str(d)
    assert r["startUnparked"] == "" and r["startParked"] == "drive"
    assert r["spokeWhileOn"] == 0 and r["spokeAfter"] == 1  # silent while recording
    assert r["afterTap1"] is True and r["stored1"] == 0  # one tap does not stop a drive
    assert r["afterTap2"] is False and r["stored2"] == 1
    assert r["minutesTouched"] == 0


def test_pages_build_exports_session_json_without_a_token():
    html = (DTOM / "index.html").read_text(encoding="utf-8")
    assert 'id="exportBtn"' in html and 'id="driveExport"' in html
    assert "X-Nymbus-Token" in html and "driveSessionSave" in html
    assert "fetch(" not in html[html.index("const DRIVE_KEY"):html.index("const STRETCH")]


def test_sit_stand_tap_bar_sends_ground_truth_and_leaves_minutes_alone(page_url):
    """Bug 12: Sit / Stand / Stop taps go to /api/twin/groundtruth as nymbus.ground_truth.v1, never into the
    minute queue; the minute version stays v5. The bar is hidden in the demo and taps do nothing there."""
    import json
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        try:
            page = browser.new_page()
            errors, posts = [], []
            page.on("pageerror", lambda e: errors.append(str(e)))

            cors = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "Content-Type, X-Nymbus-Token",
                    "Access-Control-Allow-Methods": "POST"}

            def route(r):
                if r.request.url == "http://127.0.0.1:8000/api/twin/groundtruth":
                    if r.request.method == "OPTIONS":
                        return r.fulfill(status=204, headers=cors)
                    posts.append(json.loads(r.request.post_data))
                    return r.fulfill(status=201, headers=cors, json={"outcome": "created"})
                return r.continue_() if r.request.url.startswith(page_url) else r.abort()

            page.route("**/*", route)
            page.goto(page_url + "/index.html")
            page.evaluate("()=>{window.__noSave=true;localStorage.setItem('nymbus.token','test-only')}")
            assert page.locator("#gtRow").is_visible()
            page.click("#gtStand")
            page.wait_for_function("document.getElementById('gtState').textContent.includes('1 sent')")
            assert "standing since" in page.inner_text("#gtState")
            page.click("#gtOff")
            page.wait_for_function("document.getElementById('gtState').textContent.includes('2 sent')")
            assert [d["label"] for d in posts] == ["stand", "off"]
            assert all(set(d) == {"schema", "source", "label", "at"} and d["schema"] == "nymbus.ground_truth.v1"
                       and d["source"] == "dtom" for d in posts)
            minute = page.evaluate("()=>{__minute.flush();return {doc:__minute.log[__minute.log.length-1],"
                                   "q:JSON.parse(localStorage.getItem('nymbus.queue')||'[]')}}")
            assert minute["doc"]["version"] == "v5" and "label" not in minute["doc"]
            assert not any(d.get("schema") == "nymbus.ground_truth.v1" for d in minute["q"])
            assert errors == []

            demo = browser.new_page()
            demo.route("**/*", lambda r: r.continue_() if r.request.url.startswith(page_url) else r.abort())
            demo.goto(page_url + "/index.html?demo=1")
            assert not demo.locator("#gtRow").is_visible()
            assert demo.evaluate("()=>__gt.tap('sit')") is None
        finally:
            browser.close()


DESK_ADVICE = """()=>{window.__noSave=true;const {camAdvice,CAMS}=__advice,out={};
  const pt=(x,y,v)=>({x,y,z:0,visibility:v}),body=lower=>{const L=Array.from({length:33},(_,i)=>pt(.5,.2+i*.02,i<23?.9:lower));
    L[0]=pt(.5,.15,.9);L[11]=pt(.42,.35,.9);L[12]=pt(.58,.35,.9);return L;};
  const cam=(key,lm)=>({key,off:false,video:{videoWidth:640},res:{landmarks:[lm]},lastSeen:performance.now(),crop:null,luma:.6,bodyLuma:null});
  const B=cam('B',body(.05));const saved=CAMS.slice();
  CAMS.length=0;CAMS.push(B);out.alone=camAdvice(B).join(' | ');                  // front camera, desk hides hips and legs
  const A=cam('A',body(.9));CAMS.push(A);out.withSide=camAdvice(B).join(' | ');   // camera A sees the hips
  out.sideOwn=camAdvice(A).join(' | ');                                          // the side camera gets no desk tip
  const Bfar=cam('B',body(.05));Bfar.res.landmarks[0][11]=pt(.42,.35,.1);Bfar.res.landmarks[0][12]=pt(.58,.35,.1);
  CAMS.length=0;CAMS.push(Bfar);out.noShoulders=camAdvice(Bfar).join(' | ');      // not the desk pattern: old text
  CAMS.length=0;CAMS.push(...saved);return out;}"""


def test_desk_hiding_hips_names_the_desk_and_the_side_camera(page_url):
    """Bug 7: a front camera behind a desk says the desk hides hips and legs and points at a side camera
    (advice text only; minutes unchanged)."""
    r = _fs_run(page_url, DESK_ADVICE)
    assert "a desk or table hides your hips and legs" in r["alone"] and "beside you at hip height" in r["alone"]
    assert "something blocks most of you" not in r["alone"]
    assert "camera A sees them" in r["withSide"]
    assert "desk or table" not in r["sideOwn"]
    assert "desk or table hides your hips" not in r["noShoulders"]


FORGET = """()=>{window.__noSave=true;
  for(const k of ['nymbus.queue','nymbus.token','dtom.drive_sessions.v1','other.app.key'])localStorage.setItem(k,'[]');
  const gone=__forget().sort();return {gone,left:Object.keys(localStorage).sort()};}"""


def test_delete_my_dtom_data_clears_every_dtom_key_including_drive_sessions(page_url):
    """Foundation v1: the browser erasure button also removes drive sessions (dtom.drive_sessions.v1), not only
    nymbus.* keys; keys of other apps on the same origin stay."""
    r = _fs_run(page_url, FORGET)
    assert "dtom.drive_sessions.v1" in r["gone"] and "nymbus.queue" in r["gone"] and "nymbus.token" in r["gone"]
    assert not any(k.startswith(("nymbus.", "dtom.")) for k in r["left"]) and "other.app.key" in r["left"]


BYSTANDER = """(scene)=>{window.__noSave=true;
  // synthetic person on the right half of camera A's picture (image coords 0..1): head, shoulders, hips, knees
  const pt=(x,y)=>({x,y,z:0,visibility:.95}),lm=Array.from({length:33},()=>pt(.75,.5));
  for(const i of [0,2,5,7,8])lm[i]=pt(.75,.15);lm[11]=pt(.68,.35);lm[12]=pt(.82,.35);lm[13]=pt(.66,.5);lm[14]=pt(.84,.5);
  lm[15]=pt(.67,.6);lm[16]=pt(.83,.6);lm[23]=pt(.7,.65);lm[24]=pt(.8,.65);lm[25]=pt(.7,.8);lm[26]=pt(.8,.8);
  const W=640,H=480,box=([x0,y0,x1,y1])=>({categories:[{categoryName:'person',score:.9}],
    boundingBox:{originX:x0*W,originY:y0*H,width:(x1-x0)*W,height:(y1-y0)*H}});
  const c={key:'A',flip:false,video:{videoWidth:W,videoHeight:H},res:{landmarks:[lm]},
    od:{detectForVideo:()=>({detections:[box(scene.me),box(scene.other)]})}};
  document.getElementById('aBack').checked=true;   // "sees my back" on: flips only the 3D twin, never this check
  for(let i=0;i<3;i++)__bystander.detect(c,i);      // a cover needs three detection passes in a row
  const same=(p,q)=>p.every((v,j)=>Math.abs(v-q[j])<1e-6);
  return {meCovered:c.others.boxes.some(b=>same(b,scene.me)),otherCovered:c.others.boxes.some(b=>same(b,scene.other))};}"""


def test_sees_my_back_never_turns_the_user_into_a_bystander(page_url):
    """Bug 5: the bystander check (isMe / meBox) runs on the camera's unflipped image coordinates, so ticking
    "sees my back" can't make dtom cover the user as "not you". Synthetic scenes, camera A, back view on."""
    # a nearer (bigger) person on the left: never covered (the biggest box never is), and neither are you. With
    # flipped joints your box would look like a stranger's and be covered.
    near = _fs_run(page_url, f"({BYSTANDER})({{me:[.6,.2,.9,.9],other:[.05,.05,.5,.95]}})")
    assert near == {"meCovered": False, "otherCovered": False}
    # a smaller person on the left: covered after three passes; you are not
    far = _fs_run(page_url, f"({BYSTANDER})({{me:[.6,.1,.9,.95],other:[.1,.3,.3,.8]}})")
    assert far == {"meCovered": False, "otherCovered": True}

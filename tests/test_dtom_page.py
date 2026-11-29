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
            assert data["format"] == "dtom-calibration" and data["version"] == 1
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
            for name, body in {"a.json": "not json", "b.json": json.dumps({"format": "dtom-calibration", "version": 2, "keys": {}}),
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

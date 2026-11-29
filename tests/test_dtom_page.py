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

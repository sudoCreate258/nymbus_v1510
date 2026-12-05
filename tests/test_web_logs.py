"""Web logs survive restarts and recreation; doctor.sh reports web restarts in the last 24 h with the reason.
Also: per-day buckets use the contributor's time zone (America/New_York), so evenings stay on their own day."""
import datetime
import logging
import shutil
import subprocess
import zoneinfo
from pathlib import Path

import pytest
import yaml
from django.urls import reverse

from core.models import Contributor
from tests.test_twin_page import client_in, minute_at, store  # noqa: F401  (fixture + helpers)
from twin.logging_utc import UTCFormatter
from twin_metrics import insights as ins

ROOT = Path(__file__).resolve().parent.parent
NY = zoneinfo.ZoneInfo("America/New_York")
UTC = datetime.timezone.utc


def test_compose_rotates_docker_logs_and_web_writes_a_host_log():
    d = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
    for name, svc in d["services"].items():
        assert svc["logging"] == {"driver": "json-file", "options": {"max-size": "10m", "max-file": "5"}}, name
    assert d["services"]["web"]["environment"]["TWIN_WEB_LOG"] == "/app/logs/web.log"  # on the .:/app bind mount
    assert "-e TWIN_WEB_LOG= web" in (ROOT / "scripts" / "ci-local.sh").read_text()  # tests never write the real log
    assert "logs/" in (ROOT / ".gitignore").read_text().split()


def test_log_lines_carry_utc_iso_times():
    rec = logging.LogRecord("twin.lifecycle", logging.INFO, __file__, 1, "web started (pid %s)", (7,), None)
    rec.created = datetime.datetime(2026, 12, 5, 0, 30, tzinfo=UTC).timestamp()
    line = UTCFormatter("%(asctime)s %(levelname)s %(name)s %(message)s").format(rec)
    assert line == "2026-12-05T00:30:00Z INFO twin.lifecycle web started (pid 7)"


def test_clean_exit_line_only_in_the_outer_runserver_process():
    from twin.logging_utc import log_clean_exit
    assert log_clean_exit(["manage.py", "migrate"], {}) is False
    assert log_clean_exit(["manage.py", "runserver"], {"RUN_MAIN": "true"}) is False  # the reloaded child


@pytest.mark.skipif(not shutil.which("bash") or not shutil.which("python3"), reason="needs bash and python3")
def test_doctor_reports_restarts_with_reason(tmp_path):
    now = datetime.datetime.now(UTC)
    t = lambda h: (now - datetime.timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "web.log").write_text("\n".join([
        f"{t(72)} INFO twin.lifecycle web started (pid 1)",            # older than 24 h: not reported
        f"{t(3)} INFO twin.lifecycle web stopping (clean exit, pid 1)",
        f"{t(3)} INFO twin.lifecycle web started (pid 7)",
        f"{t(2)} INFO django.utils.autoreload /app/ui/x.py changed, reloading.",
        f"{t(2)} INFO twin.lifecycle web started (pid 9)",
        f"{t(1)} INFO twin.lifecycle web started (pid 11)", ""]))
    doctor = (ROOT / "scripts" / "doctor.sh").read_text()
    fn = doctor[doctor.index("web_restarts() {"):]
    fn = fn[:fn.index("\n}\n") + 3]
    stubs = ('warn(){ echo "WARN $*"; }; ok(){ echo "ok $*"; }; docker(){ case "$1" in compose) echo abc;; '
             'inspect) echo "2026-01-01T00:00:00Z 2026-01-01T00:00:00Z 0 false";; esac; }\n')
    out = subprocess.run(["bash", "-c", stubs + fn + "\nweb_restarts"], cwd=tmp_path, capture_output=True,
                         text=True, check=True).stdout
    assert "WARN web restarted in the last 24 h: 3 start(s)" in out
    assert "stopped cleanly" in out and "code change, runserver reload (/app/ui/x.py)" in out
    assert "without a clean stop" in out
    (tmp_path / "logs" / "web.log").write_text(f"{t(72)} INFO twin.lifecycle web started (pid 1)\n")
    out = subprocess.run(["bash", "-c", stubs + fn + "\nweb_restarts"], cwd=tmp_path, capture_output=True,
                         text=True, check=True).stdout
    assert out.startswith("ok web: no restart in the last 24 h")


def _evening(day, hour_local=19, minute=30, **kw):
    local = datetime.datetime.combine(day, datetime.time(hour_local, minute), tzinfo=NY)
    return minute_at(local.astimezone(UTC), **kw)


def test_insights_count_an_evening_on_its_local_day():
    """19:30 in New York is 00:30 UTC the next day; it belongs to the local day."""
    day = datetime.date(2026, 1, 12)
    docs = []
    for k in (1, 2, 3):
        d = _evening(day - datetime.timedelta(days=k))
        d["version"] = "v5"
        docs.append(d)
    r = ins.insights(docs, day, NY)
    assert r["groups"]["load"]["baseline_days"] == 3 and r["groups"]["load"]["forming"] is False
    utc = ins.insights(docs, day, UTC)  # read in UTC, the last evening would land on `day` itself
    assert utc["groups"]["load"]["baseline_days"] == 2


def test_twin_page_shows_an_evening_minute_on_its_local_day(client_in):  # noqa: F811
    mike = Contributor.objects.get(handle="mike")
    assert str(mike.tzinfo) == "America/New_York"
    store(mike, _evening(datetime.date(2026, 1, 8), 21, 5))  # 02:05 UTC on 9 Jan
    html = client_in.get(reverse("ui:twin") + "?day=2026-01-08").content.decode()
    assert "<dt>Minutes recorded</dt><dd>1</dd>" in html and "<td>21:05</td>" in html
    assert "No dtom minutes on this day." in client_in.get(reverse("ui:twin") + "?day=2026-01-09").content.decode()

"""Test runs never touch the live stack: own Compose project and database, and a guard that refuses the live twin."""
import datetime
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from twin.test_guard import refusal

ROOT = Path(__file__).resolve().parent.parent
GATE = (ROOT / "scripts" / "ci-local.sh").read_text()


def test_guard_refuses_the_live_database_by_name_or_by_server(monkeypatch):
    monkeypatch.delenv("NYMBUS_LIVE_DBS", raising=False)
    assert "live twin" in refusal("twin", ["postgres", "twin"])                  # pytest in the live web container
    assert "live db container" in refusal("nymbus_test", ["postgres", "twin", "nymbus_test"])  # wrong server
    assert refusal("nymbus_test", ["postgres", "nymbus_test", "test_nymbus_test"]) is None   # the test stack
    assert refusal("nymbus_test", None) is None  # server not reachable: the tests fail on their own
    monkeypatch.setenv("NYMBUS_LIVE_DBS", "twin,mydata")
    assert refusal("nymbus_test", ["mydata"]) is not None


def test_this_session_runs_on_a_test_database():
    from django.conf import settings
    assert settings.DATABASES["default"]["NAME"] != "twin"


def test_gate_uses_its_own_project_volume_and_database():
    assert 'COMPOSE_PROJECT_NAME="nymbus-test-${slug:-detached}"' in GATE and "POSTGRES_DB=nymbus_test" in GATE
    assert '-e POSTGRES_DB="$POSTGRES_DB" web' in GATE
    assert 'docker compose -p "$COMPOSE_PROJECT_NAME" down' in GATE and " down -v" not in GATE  # keeps its volume
    assert GATE.index("export COMPOSE_PROJECT_NAME") < GATE.index("trap ")  # set before anything can run compose
    svc = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]
    assert svc["db"]["environment"]["POSTGRES_DB"].startswith("${POSTGRES_DB")  # the gate's name reaches its db
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
    assert "POSTGRES_DB: twin" not in ci and ci.count("POSTGRES_DB: nymbus_test") == 2


@pytest.mark.skipif(not shutil.which("bash"), reason="needs bash")
def test_project_name_from_branch():
    block = GATE[GATE.index("slug=$("):GATE.index("POSTGRES_DB=nymbus_test")]
    for branch, want in (("feature/051-Dtom_X", "nymbus-test-feature-051-dtom-x"), ("HEAD", "nymbus-test-head"),
                         ("", "nymbus-test-detached")):
        out = subprocess.run(["bash", "-c", f"branch='{branch}'\n{block}\necho $COMPOSE_PROJECT_NAME"],
                             capture_output=True, text=True, check=True).stdout.strip()
        assert out == want


@pytest.mark.skipif(not shutil.which("bash"), reason="needs bash")
def test_doctor_says_why_db_was_recreated(tmp_path):
    doctor = (ROOT / "scripts" / "doctor.sh").read_text()
    fn = doctor[doctor.index("db_recreated() {"):]
    fn = fn[:fn.index("\n}\n") + 3]
    recent = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def run(created, started, wd):
        stubs = ('warn(){ echo "WARN $*"; }; ok(){ echo "ok $*"; }; docker(){ case "$1" in compose) echo abc;; '
                 f'inspect) echo "{created} {started} {wd}";; esac; }}\n')
        return subprocess.run(["bash", "-c", stubs + fn + "\ndb_recreated"], cwd=tmp_path, capture_output=True,
                              text=True, check=True).stdout

    assert "by a compose command run in /elsewhere/worktree" in run(recent, recent, "/elsewhere/worktree")
    assert "by docker compose up in this checkout" in run(recent, recent, str(tmp_path.resolve()))
    assert run("2020-01-01T00:00:00Z", "2020-01-01T00:00:00Z", "/x").startswith("ok db up since")

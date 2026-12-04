"""The stack comes back after a reboot: db and web restart on their own, dtom runs as a systemd --user service."""
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def test_db_and_web_restart_unless_stopped_and_stay_on_localhost():
    svc = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]
    for name in ("db", "web"):
        assert svc[name].get("restart") == "unless-stopped", name
    assert "ports" not in svc["db"]  # the database is never published
    assert svc["web"]["ports"] == ["${TWIN_LAN_HOST:-127.0.0.1}:8000:8000"]


def test_dtom_user_unit_serves_the_repo_and_needs_no_root():
    script = ROOT / "scripts" / "dtom-service.sh"
    text = script.read_text()
    assert "systemctl --user" in text
    assert not [ln for ln in text.splitlines() if ln.strip().startswith("sudo") or " sudo " in ln and "no sudo" not in ln]
    unit = subprocess.run(["bash", str(script), "print"], capture_output=True, text=True, check=True).stdout
    workdir = next(ln for ln in unit.splitlines() if ln.startswith("WorkingDirectory="))
    assert workdir.endswith("/apps/dtom")
    assert "ExecStart=/usr/bin/env python3 server.py" in unit
    assert "Restart=on-failure" in unit and "WantedBy=default.target" in unit
    assert "$$(seq 60)" in unit  # systemd would expand a single $

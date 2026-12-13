# SPDX-License-Identifier: AGPL-3.0-or-later
"""export_mcp_snapshot: the MCP server's export, written in a READ ONLY transaction from the scratch DB."""
import json
from pathlib import Path

import pytest
from django.core.management import CommandError, call_command
from django.db import connection

from core.management.commands import export_mcp_snapshot as cmd
from core.models import ChessGame, Contributor
from modules.mcp import store

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.django_db


@pytest.fixture
def mike():
    return Contributor.objects.get_or_create(handle="mike")[0]


def test_writes_an_export_the_mcp_server_reads(mike, tmp_path):
    ChessGame(contributor=mike, game_id="synthetic-mcp-1", played_on="2026-11-20", result="win",
              opening="Synthetic Opening").save()
    out = tmp_path / "scratch.jsonl"
    call_command("export_mcp_snapshot", "--out", str(out), "--contributor", "mike")
    head = json.loads(out.read_text(encoding="utf-8").splitlines()[0])
    assert head["format"] == "nymbus-jsonl" and head["contributor"] == "mike"
    ex = store.parse_lines(out.read_text(encoding="utf-8").splitlines(), str(out))
    assert [g["game_id"] for g in ex.kind("chess_game")] == ["synthetic-mcp-1"]
    assert not list(tmp_path.glob(".export-*"))


def test_the_database_cannot_be_written_during_the_export(mike, tmp_path, monkeypatch):
    def writing_export(contributor):
        yield json.dumps({"type": "export"})
        Contributor.objects.create(handle="should-not-exist")  # any write must fail: READ ONLY transaction
    monkeypatch.setattr(cmd, "export_lines", writing_export)
    out = tmp_path / "scratch.jsonl"
    with pytest.raises(Exception, match="read-only transaction"):
        call_command("export_mcp_snapshot", "--out", str(out), "--contributor", "mike")
    assert not out.exists() and not list(tmp_path.glob(".export-*"))  # no half file


def test_refuses_the_live_twin_without_the_main_flag(mike, tmp_path, monkeypatch):
    monkeypatch.setitem(connection.settings_dict, "NAME", "twin")
    with pytest.raises(CommandError, match="Refusing: the configured database is 'twin'"):
        call_command("export_mcp_snapshot", "--out", str(tmp_path / "x.jsonl"))
    assert not (tmp_path / "x.jsonl").exists()


def test_main_flag_reads_the_live_name_and_targets_main_jsonl(mike, tmp_path, monkeypatch):
    monkeypatch.setitem(connection.settings_dict, "NAME", "twin")
    call_command("export_mcp_snapshot", "--main", "--out", str(tmp_path / "main.jsonl"), "--contributor", "mike")
    assert (tmp_path / "main.jsonl").read_text(encoding="utf-8").startswith('{"contributor": "mike"')
    assert cmd.OUT == {"scratch": Path("data/mcp/scratch.jsonl"), "main": Path("data/mcp/main.jsonl")}


def test_default_contributor_is_the_one_with_records(tmp_path):
    """A scratch DB loaded from an export: TWIN_CONTRIBUTOR (mike) has no records, the loaded one does."""
    call_command("import_my_data", str(ROOT / "tests" / "fixtures" / "twin_export.SYNTHETIC.jsonl"))
    out = tmp_path / "scratch.jsonl"
    call_command("export_mcp_snapshot", "--out", str(out))
    assert json.loads(out.read_text(encoding="utf-8").splitlines()[0])["contributor"] == "synthetic"
    assert oct(out.stat().st_mode & 0o777) == "0o600"


def test_unknown_contributor_says_how_to_fill_the_scratch_db(tmp_path):
    with pytest.raises(CommandError, match="mcp-export.sh load"):
        call_command("export_mcp_snapshot", "--out", str(tmp_path / "x.jsonl"), "--contributor", "nobody")


def test_scratch_script_uses_its_own_project_and_never_the_live_stack():
    text = (ROOT / "scripts" / "mcp-export.sh").read_text(encoding="utf-8")
    assert "COMPOSE_PROJECT_NAME=nymbus-mcp-scratch" in text and "POSTGRES_DB=twin_scratch" in text
    assert "docker compose run --rm" in text and "--service-ports" not in text
    assert "exec web" not in text and "-p nymbus_v1510" not in text and "down -v" not in text
    assert "export_mcp_snapshot" in text and "--main" not in text


def test_synthetic_fixture_loads_into_a_scratch_db_and_exports_back(tmp_path):
    """The README's `mcp-export.sh load <fixture>` path: every CID verifies, and the export matches."""
    fixture = ROOT / "tests" / "fixtures" / "twin_export.SYNTHETIC.jsonl"
    call_command("import_my_data", str(fixture))
    out = tmp_path / "scratch.jsonl"
    call_command("export_mcp_snapshot", "--out", str(out), "--contributor", "synthetic")
    strip = lambda text: [{k: v for k, v in json.loads(l).items() if k not in ("created_at", "exported_at")}
                          for l in text.splitlines()]  # noqa: E731
    assert strip(out.read_text(encoding="utf-8")) == strip(fixture.read_text(encoding="utf-8"))


def test_readme_documents_the_export_step():
    text = (ROOT / "modules" / "mcp" / "README.md").read_text(encoding="utf-8")
    for needle in ("sh scripts/mcp-export.sh", "export_mcp_snapshot --main", "sh scripts/mcp-server.sh register",
                   "NYMBUS_MCP_SOURCE=main", "read-only"):
        assert needle in text, needle


def test_asymmetry_fixture_imports_with_verified_cids():
    call_command("import_my_data", str(ROOT / "tests" / "fixtures" / "twin_asymmetry.SYNTHETIC.jsonl"))
    assert Contributor.objects.get(handle="synthetic") is not None

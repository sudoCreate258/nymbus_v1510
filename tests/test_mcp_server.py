# SPDX-License-Identifier: AGPL-3.0-or-later
"""modules/mcp server: the tools are registered read-only and answer over the SDK; the launcher keeps the
container offline and read-only. The SDK (mcp, requirements-dev.txt) is installed in GitHub CI; where it is
missing (the local gate's runtime image) the SDK tests skip and the launcher tests still run."""
import asyncio
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "twin_export.SYNTHETIC.jsonl"
TOOLS = {"dtom_session_summary", "dtom_rom_trend", "dtom_overuse_hotspots", "chess_recent_games",
         "chess_opening_stats", "chess_blunder_profile", "twin_correlate", "dtom_asymmetry"}


@pytest.fixture
def server(monkeypatch):
    pytest.importorskip("mcp.server.mcpserver")
    from modules.mcp import server as srv
    from modules.mcp.store import Loader
    monkeypatch.setattr(srv, "loader", Loader(ROOT, {"NYMBUS_MCP_EXPORT": str(FIXTURE)}))
    return srv


def test_all_tools_are_registered_read_only(server):
    tools = asyncio.run(server.server.list_tools())
    assert {t.name for t in tools} == TOOLS
    for t in tools:
        a = t.annotations  # mcp 2: snake_case fields (readOnlyHint etc. on the wire)
        assert a.read_only_hint is True and a.destructive_hint is False and a.open_world_hint is False, t.name
        assert t.description, t.name


def _result_json(result):
    """The tool's dict from a CallToolResult (mcp 2): its first text block, as JSON."""
    assert not result.is_error, result
    for block in result.content:
        text = getattr(block, "text", None)
        if text:
            return json.loads(text)
    raise AssertionError(f"no JSON in {result!r}")


def test_tools_answer_through_the_server(server):
    out = _result_json(asyncio.run(server.server.call_tool("dtom_session_summary", {"date": "2026-11-20"})))
    assert out["status"] == "ok" and out["minutes"] == 7
    out = _result_json(asyncio.run(server.server.call_tool(
        "twin_correlate", {"metric_a": "dtom.load_avg.neck", "metric_b": "sleep.score", "window": "7d"})))
    assert out["n"] == 7 and out["small_sample"] is True
    out = _result_json(asyncio.run(server.server.call_tool("dtom_session_summary", {"date": "latest"})))
    assert out["date"] == "2026-11-20"
    out = _result_json(asyncio.run(server.server.call_tool("dtom_asymmetry", {"joint": "shoulder", "weeks": 1})))
    assert out["basis"] == "load"


def test_correlate_description_lists_the_metrics(server):
    tools = {t.name: t for t in asyncio.run(server.server.list_tools())}
    assert "dtom.load_avg.neck" in tools["twin_correlate"].description
    assert "sleep.score" in tools["twin_correlate"].description


def test_launcher_runs_offline_read_only_and_never_sees_secrets():
    text = (ROOT / "scripts" / "mcp-server.sh").read_text(encoding="utf-8")
    run = text[text.index("exec docker run"):]
    assert "--network none" in run and "--read-only" in run and "--cap-drop ALL" in run
    assert '--user "$(id -u):$(id -g)"' in run  # reads the 0600 exports as their owner, never as root
    mounts = [line.split()[1].strip('"') for line in run.splitlines() if line.strip().startswith("-v ")]
    assert mounts and all(m.endswith(":ro") for m in mounts)
    assert not any(s in run for s in (".env", "certs", "docker.sock", "-p ", "--publish", "nymbus_v1510"))
    assert 'NYMBUS_MCP_SOURCE="${NYMBUS_MCP_SOURCE:-scratch}"' in run


def test_exports_are_gitignored_and_sdk_is_pinned():
    assert "data/mcp/" in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "mcp==2.3.0" in (ROOT / "modules" / "mcp" / "Dockerfile").read_text(encoding="utf-8")
    assert "mcp==2.3.0" in (ROOT / "requirements-dev.txt").read_text(encoding="utf-8")

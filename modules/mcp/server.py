# SPDX-License-Identifier: AGPL-3.0-or-later
"""Nymbus twin MCP server: read-only tools over a "my data" export, stdio transport only (no network socket).

    python -m modules.mcp            # stdio; scripts/mcp-server.sh runs it in a container with --network none

Source: data/mcp/scratch.jsonl by default; data/mcp/main.jsonl only when NYMBUS_MCP_SOURCE=main (store.py).
Nothing here writes: no database connection, the export is opened read-only.
"""
import sys
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from . import tools as T
from .store import Loader

ROOT = Path(__file__).resolve().parents[2]
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)

loader = Loader(ROOT)
server = MCPServer(
    "nymbus-twin",
    instructions="Read-only view of the owner's Nymbus twin (dtom posture estimates and chess games) from a local "
                 "export. dtom values are camera estimates (keys ending in _est), not measurements or diagnoses. "
                 "Dates are the owner's local dates; windows end at the export's date.",
)


def _call(fn, *args):
    return T.run(fn, loader.get(), *args)


@server.tool(name="dtom_session_summary", annotations=READ_ONLY)
def dtom_session_summary(date: str) -> dict:
    """dtom summary for one local day (YYYY-MM-DD, or 'latest' = the most recent day with measured minutes):
    minutes tracked, sitting time, load/fatigue per region
    (neck, back, shL, shR), minutes above the load threshold, blink rate, screen time. All estimates."""
    return _call(T.session_summary, date)


@server.tool(name="dtom_rom_trend", annotations=READ_ONLY)
def dtom_rom_trend(joint: str, weeks: int = 8) -> dict:
    """Weekly range-of-motion trend (degrees, estimate) for one joint, e.g. 'neck_flexion' or 'shoulder.flexion',
    over the last `weeks` ISO weeks. An unknown joint returns the list of available joints."""
    return _call(T.rom_trend, joint, weeks)


@server.tool(name="dtom_asymmetry", annotations=READ_ONLY)
def dtom_asymmetry(joint: str, weeks: int = 8) -> dict:
    """Left vs right for one joint ('shoulder', 'elbow', 'hip', 'knee', 'ankle'), per ISO week over the last
    `weeks` weeks, in one call. Uses range of motion when captures have both sides, else shoulder load;
    `basis` says which ("rom" or "load"). All estimates."""
    return _call(T.asymmetry, joint, weeks)


@server.tool(name="dtom_overuse_hotspots", annotations=READ_ONLY)
def dtom_overuse_hotspots(window: str = "7d") -> dict:
    """Regions ranked by minutes above the load threshold over a window (days: 7, '14d', '4w'), with share,
    longest streak, peak load, max fatigue and the busiest hours. All estimates."""
    return _call(T.overuse_hotspots, window)


@server.tool(name="chess_recent_games", annotations=READ_ONLY)
def chess_recent_games(n: int = 10) -> dict:
    """The newest n chess games (1-100): date, colour, result, opening, plies, costly blunders."""
    return _call(T.recent_games, n)


@server.tool(name="chess_opening_stats", annotations=READ_ONLY)
def chess_opening_stats() -> dict:
    """Per opening: games, wins/draws/losses, score %, costly blunders per game, small-sample flag."""
    return _call(T.opening_stats)


@server.tool(name="chess_blunder_profile", annotations=READ_ONLY)
def chess_blunder_profile(window: str = "30d") -> dict:
    """Costly blunders over a window of days: per game, share of games, first-blunder move and phase,
    win rate with and without a costly blunder."""
    return _call(T.blunder_profile, window)


CORRELATE_DOC = ("Pearson r between two daily metrics over a window of days, with n and a small-sample warning "
                 f"(n < {T.SMALL_SAMPLE_N}). Metrics: " + ", ".join(T.METRICS) + ".")


@server.tool(name="twin_correlate", description=CORRELATE_DOC, annotations=READ_ONLY)
def twin_correlate(metric_a: str, metric_b: str, window: str = "30d") -> dict:
    return _call(T.correlate, metric_a, metric_b, window)


def main():
    source, path = loader.describe()
    print(f"nymbus-twin MCP: source {source} ({path}), stdio", file=sys.stderr)  # stdout is the protocol
    server.run("stdio")

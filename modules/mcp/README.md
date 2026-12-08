# modules/mcp: read-only MCP server over the twin

Exposes the dtom and chess twins to agents (Claude Code, other MCP clients) through eight read-only
tools. The server uses stdio only and never opens a socket. It never connects to a database: it reads
one export file, read-only.

| Tool | What it answers |
|---|---|
| `dtom_session_summary(date)` | One local day (`YYYY-MM-DD` or `latest`): minutes, sitting time, load and fatigue per region (estimates) |
| `dtom_asymmetry(joint, weeks)` | Left vs right per week: range of motion when captures have both sides, else shoulder load; `basis` says which (estimates) |
| `dtom_rom_trend(joint, weeks)` | Weekly range of motion of one joint, from capture body models (estimates) |
| `dtom_overuse_hotspots(window)` | Regions ranked by minutes above the load threshold, streaks, busiest hours (estimates) |
| `chess_recent_games(n)` | The newest games, without the opponent hash or move list |
| `chess_opening_stats()` | Results and score % per opening, small-sample flag |
| `chess_blunder_profile(window)` | Costly blunders: per game, first-blunder phase, win rate with and without |
| `twin_correlate(metric_a, metric_b, window)` | Pearson r over daily values, with n and a small-sample warning |

Values ending in `_est` are pose-model estimates from the owner's cameras, not measurements and not a
medical assessment. No raw capture content, video or frames ever leave a tool.

## 1. Export step (writes data/mcp/scratch.jsonl)

```sh
sh scripts/mcp-export.sh
```

This one command exports the **scratch database** to `data/mcp/scratch.jsonl`, which the server reads
by default.
- The scratch DB is its own Compose project, `nymbus-mcp-scratch`, with its own db container, volume and
  database `twin_scratch`. It is never the live stack, and it publishes no ports.
- The export (`manage.py export_mcp_snapshot`) runs in a **read-only** transaction, so any write to the
  database fails.
- It refuses the live `twin` database.
- The file is renamed into place when complete, so the server never reads half a file.

A new scratch DB is empty. Fill it once from any nymbus-jsonl export kept inside the repo (for example
the synthetic `tests/fixtures/twin_export.SYNTHETIC.jsonl`, or a copy of your own export):

```sh
sh scripts/mcp-export.sh load tests/fixtures/twin_export.SYNTHETIC.jsonl
sh scripts/mcp-export.sh
```

`load` runs migrations and `import_my_data` against `twin_scratch` only.

**Live data (owner's flag).** To let the server read the live twin, the owner writes `data/mcp/main.jsonl`
from the live stack, also in a read-only transaction:

```sh
docker compose exec web python manage.py export_mcp_snapshot --main
```

Then register the server with `NYMBUS_MCP_SOURCE=main` (below). Without that flag the server reads only
`scratch.jsonl`.

`data/mcp/` is gitignored and kept out of Docker build contexts: exports are personal data and never committed.

## 2. Register with Claude Code

```sh
sh scripts/mcp-server.sh register
```

This builds `nymbus-mcp:local` (Python 3.12 and `mcp==2.3.0`) and runs
`claude mcp add --scope user nymbus-twin`. Run it from the main checkout, because it records this
checkout's path. To read the live export:

```sh
claude mcp remove nymbus-twin --scope user
claude mcp add --scope user -e NYMBUS_MCP_SOURCE=main nymbus-twin -- sh "$PWD/scripts/mcp-server.sh"
```

Each tool call runs in a container with `--network none`, a read-only root filesystem and no
capabilities. The container sees only `modules/mcp`, `twin_metrics` and `data/mcp`, all mounted
read-only. It never sees `.env`, `certs/` or the database.

## Files

- `store.py`: reads the export, drops superseded records, chooses scratch or main.
- `tools.py`: the tools, as plain functions (no Django).
- `server.py`: registers them with the MCP SDK.
- Tests: `tests/test_mcp_tools.py`, `tests/test_mcp_server.py`, `tests/test_mcp_export.py`.

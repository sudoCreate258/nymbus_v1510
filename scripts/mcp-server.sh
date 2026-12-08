#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later
# Nymbus twin MCP server (modules/mcp): read-only tools over a "my data" export, stdio only.
#   sh scripts/mcp-server.sh register   build the image once and register the server with Claude Code (user scope)
#   sh scripts/mcp-server.sh            run it (what Claude Code calls); stdout is the MCP protocol
# Reads data/mcp/scratch.jsonl, or data/mcp/main.jsonl when NYMBUS_MCP_SOURCE=main (the owner's flag).
# The container has no network, a read-only root, no capabilities, and sees only the MCP code, twin_metrics
# and data/mcp (read-only): never .env, certs, the database or the live containers.
set -eu
root=$(cd "$(dirname "$0")/.." && pwd)
image=nymbus-mcp:local

build() { docker build -q -t "$image" "$root/modules/mcp" >&2; }

case "${1:-run}" in
  register)
    build
    mkdir -p "$root/data/mcp"
    claude mcp add --scope user nymbus-twin -- sh "$root/scripts/mcp-server.sh"
    echo "Registered nymbus-twin. Default source: data/mcp/scratch.jsonl. Live export: re-add with -e NYMBUS_MCP_SOURCE=main." >&2
    ;;
  run)
    docker image inspect "$image" >/dev/null 2>&1 || build
    mkdir -p "$root/data/mcp"
    exec docker run -i --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges \
      --user "$(id -u):$(id -g)" \
      -e NYMBUS_MCP_SOURCE="${NYMBUS_MCP_SOURCE:-scratch}" \
      -v "$root/modules/__init__.py:/app/modules/__init__.py:ro" \
      -v "$root/modules/mcp:/app/modules/mcp:ro" \
      -v "$root/twin_metrics:/app/twin_metrics:ro" \
      -v "$root/data/mcp:/app/data/mcp:ro" \
      "$image"
    ;;
  *) echo "usage: sh scripts/mcp-server.sh [run|register]" >&2; exit 2 ;;
esac

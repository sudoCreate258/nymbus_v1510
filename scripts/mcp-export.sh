#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later
# The MCP server's scratch export: data/mcp/scratch.jsonl from the scratch database (see modules/mcp/README.md).
#   sh scripts/mcp-export.sh                 export the scratch DB, read-only, to data/mcp/scratch.jsonl
#   sh scripts/mcp-export.sh load <file>     fill an empty scratch DB from a nymbus-jsonl export (migrate + import)
# The scratch DB is its own Compose project (nymbus-mcp-scratch: own db container and volume, database
# twin_scratch), never the live stack. Nothing is published: `compose run` opens no ports.
set -eu
cd "$(git rev-parse --show-toplevel)" || exit 1
COMPOSE_PROJECT_NAME=nymbus-mcp-scratch
POSTGRES_DB=twin_scratch
export COMPOSE_PROJECT_NAME POSTGRES_DB
case "$COMPOSE_PROJECT_NAME" in nymbus_v1510|nymbus-v1510) echo "mcp-export: refusing the live project" >&2; exit 1;; esac
trap 'docker compose down --remove-orphans >/dev/null 2>&1' EXIT INT TERM  # stops its containers; the volume stays
mkdir -p data/mcp  # host-owned, so the export (written as root in the container) is chowned to the host user
run() { docker compose run --rm -T -e POSTGRES_DB="$POSTGRES_DB" -e TWIN_WEB_LOG= web "$@"; }

case "${1:-export}" in
  export)
    run python manage.py export_mcp_snapshot
    ;;
  load)
    [ -n "${2:-}" ] && [ -f "$2" ] || { echo "usage: sh scripts/mcp-export.sh load <export.jsonl inside the repo>" >&2; exit 2; }
    run sh -c 'python manage.py migrate -v 0 && python manage.py import_my_data "$0"' "$2"
    ;;
  *) echo "usage: sh scripts/mcp-export.sh [export | load <file>]" >&2; exit 2 ;;
esac

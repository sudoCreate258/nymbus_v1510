#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later
# Local CI gate: the same checks as GitHub Actions, run in Docker.
#   pytest -q  and  makemigrations --check --dry-run
# Usage: sh scripts/ci-local.sh   (from the repo root; needs Docker and a .env)
# Writes the result (commit, date, test summary) to .agents/ci-local-last.txt.
set -u
cd "$(git rev-parse --show-toplevel)" || exit 1

commit=$(git rev-parse --short HEAD)
dirty=""
if ! git diff --quiet HEAD -- 2>/dev/null; then
  dirty=" (with uncommitted changes)"
fi
echo "Local CI gate on $commit$dirty"
mkdir -p .agents  # host-owned before containers write into it (on Linux they write as root)

# One gate at a time: two runs share the same test database and break each other
# (28-29 Nov: a background run plus the pre-push run gave 860+ errors). mkdir is an atomic lock on every OS.
lock=.agents/ci-local.lock
if ! mkdir "$lock" 2>/dev/null; then
  other=$(cat "$lock/pid" 2>/dev/null)
  if [ -n "$other" ] && kill -0 "$other" 2>/dev/null; then
    echo "Local CI gate: another run is in progress (pid $other). Wait for it; don't start a second one."
    exit 1
  fi
  rm -rf "$lock"; mkdir "$lock"  # left over from a killed run
fi
echo $$ > "$lock/pid"
trap 'rm -rf "$lock"' EXIT INT TERM
# A gate killed partway (e.g. a push timed out) leaves its one-off test container running on the test database.
# With the lock held, no other gate is live, so any leftover one-off web container is an orphan: remove it.
orphans=$(docker ps -q --filter "name=$(basename "$(pwd)")-web-run-" 2>/dev/null)
if [ -n "$orphans" ]; then
  echo "Local CI gate: removing leftover test container(s) from a killed run"
  docker rm -f $orphans >/dev/null
fi

out=$(docker compose run --rm -T -e TWIN_WEB_LOG= web sh -c "python scripts/reset_test_db.py && pytest -q -p no:cacheprovider && python manage.py makemigrations --check --dry-run && python manage.py render_service_worker --out .agents/sw-rendered.js" 2>&1)
status=$?
if [ $status -eq 0 ]; then
  # JavaScript syntax (official node image; the scripts are not run in a browser here).
  here=$(pwd -W 2>/dev/null || pwd)  # Git Bash on Windows: C:/... form for Docker
  js=$(MSYS_NO_PATHCONV=1 docker run --rm -v "$here:/w" -w /w node:22-alpine sh -c "node --check ui/static/ui/offline.js && node --check .agents/sw-rendered.js && echo 'JavaScript syntax OK'" 2>&1)
  status=$?
  out="$out
$js"
fi
echo "$out" | tail -n 5
summary=$(echo "$out" | grep -E "[0-9]+ (passed|failed)" | tail -n 1)

mkdir -p .agents
result=$([ $status -eq 0 ] && echo PASS || echo FAIL)
printf '%s %s %s%s: %s\n' "$result" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$commit" "$dirty" "$summary" > .agents/ci-local-last.txt
echo "Local CI gate: $result ($summary)"
exit $status

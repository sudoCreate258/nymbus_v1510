#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# Finish a task in one command (Linux version of task-done.ps1): stage the given paths, commit with the
# noreply identity and a DCO sign-off (-s), run the local CI gate on the clean commit, push, and log a line to
# .planner/to-planner/progress.md. Nothing is pushed when the gate fails.
#   bash scripts/task-done.sh -m "M4-T3: ..." ui tests/test_x.py
set -uo pipefail
name="Vladimir Beauge"; email="59755293+sudoCreate258@users.noreply.github.com"; msg=""
while getopts "m:n:e:" o; do case $o in m) msg=$OPTARG;; n) name=$OPTARG;; e) email=$OPTARG;; *) exit 2;; esac; done
shift $((OPTIND-1))
[ -n "$msg" ] && [ $# -gt 0 ] || { echo 'usage: task-done.sh -m "M<n>-T<k>: summary" PATH...'; exit 2; }
cd "$(git rev-parse --show-toplevel)" || exit 1
git add -- "$@" || exit 1
git diff --cached --quiet && { echo "Nothing staged."; exit 1; }
git -c "user.name=$name" -c "user.email=$email" commit -s -q -m "$msg" || exit $?
sha=$(git rev-parse --short HEAD)
sh scripts/ci-local.sh | tail -n 2; gate=${PIPESTATUS[0]}
result=$(tr -d '\n' < .agents/ci-local-last.txt 2>/dev/null)
branch=$(git rev-parse --abbrev-ref HEAD); pushed="not pushed"
if [ "$gate" -eq 0 ]; then
  out=$(git push -u origin "$branch" 2>&1); ps=$?
  echo "$out" | grep -E -- "->|refused|gate|rejected|error" || true
  [ $ps -eq 0 ] && pushed="pushed $branch" || pushed="push failed (exit $ps)"
fi
line="- $(date +%H:%M) $msg; commit $sha; gate: $result; $pushed"
[ -f .planner/to-planner/progress.md ] && echo "$line" >> .planner/to-planner/progress.md
echo "$line"
[ "$gate" -ne 0 ] && exit "$gate"
[ "$pushed" = "pushed $branch" ] || exit 3

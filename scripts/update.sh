#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# Update this instance (Linux version of update.ps1, M6 R7). Validate first, switch last:
#   clean tree -> pull --ff-only -> keep twin-web:previous -> rebuild -> local gate on the new image
#   -> migrate in a one-off container -> recreate the app services that were running.
# Usage: bash scripts/update.sh
set -uo pipefail
cd "$(git rev-parse --show-toplevel)" || exit 1
running=()
step() {
  local name="$1"; shift; echo "== $name"
  "$@" || { echo "update: '$name' failed (exit $?); stopped. Running services are unchanged unless the step was" \
                 "'migrate' or 'restart'. Roll back: docker tag twin-web:previous twin-web:local;" \
                 "docker compose up -d --no-build ${running[*]:-web}"; exit 1; }
}
dirty=$(git status --porcelain)
[ -z "$dirty" ] || { echo "update: the working tree has changes (tracked or untracked); commit, stash or remove them first:"; echo "$dirty"; exit 1; }
mapfile -t running < <(docker compose --profile https --profile backup ps --services --filter status=running | grep -xE 'web|web-https|backup')
[ ${#running[@]} -eq 0 ] && running=(web)
keep_previous() { if docker image inspect twin-web:local >/dev/null 2>&1; then docker tag twin-web:local twin-web:previous; fi; }
step "pull (fast-forward only)" git pull --ff-only
step "keep the current image as twin-web:previous" keep_previous
step "rebuild the image" docker compose build --pull web
step "local gate on the new image" sh scripts/ci-local.sh
step "migrate" docker compose run --rm -T web python manage.py migrate
profiles=()
printf '%s\n' "${running[@]}" | grep -qx web-https && profiles+=(--profile https)
printf '%s\n' "${running[@]}" | grep -qx backup && profiles+=(--profile backup)
step "restart ${running[*]} on the new image" docker compose "${profiles[@]}" up -d --no-build "${running[@]}"
echo "update: done (${running[*]} on the new image)."

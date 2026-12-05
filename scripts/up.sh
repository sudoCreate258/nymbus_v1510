#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# One command to start the twin (Linux version of up.ps1): build, start, migrate, seed the DEMO profile, print URLs.
# Usage: bash scripts/up.sh
set -uo pipefail
cd "$(git rev-parse --show-toplevel)" || exit 1
[ -f .env ] || { echo "up: no .env yet: bash scripts/env-init.sh"; exit 1; }
docker info >/dev/null 2>&1 || { echo "up: can't reach Docker as ${USER:-$(id -un)}: bash scripts/doctor.sh"; exit 1; }
mkdir -p .agents logs  # host-owned, so files containers write here stay removable by you
step() { local name="$1"; shift; echo "== $name"; "$@" || { echo "up: '$name' failed (exit $?)."; exit 1; }; }

https_host=$(grep -E '^\s*TWIN_HTTPS_HOST\s*=\s*\S+' .env | tail -n1 | cut -d= -f2- | tr -d '[:space:]')
https=0; [ -n "$https_host" ] && [ -f certs/server/server.crt ] && https=1

step "build" docker compose build web
step "start" docker compose up -d --no-build web
step "migrate" docker compose exec -T web python manage.py migrate --verbosity 0
step "seed the DEMO profile" docker compose exec -T web python manage.py seed_demo
[ $https -eq 1 ] && step "start LAN HTTPS" docker compose --profile https up -d --no-build web-https

users=$(docker compose exec -T web python manage.py shell -c "from django.contrib.auth import get_user_model as g; print(g().objects.count())" 2>/dev/null | tr -d '[:space:]')
echo
echo "Twin is running."
echo "  On this computer: http://localhost:8000/"
if [ $https -eq 1 ]; then echo "  On your phone (LAN HTTPS): https://${https_host}:8443/"
else echo "  Phone: bash scripts/lan-https.sh, then run this again for the phone URL."; fi
echo "  Provenance demo: http://localhost:8000/provenance/?who=demo"
[ "$users" = 0 ] && echo "  First time: create your login with  docker compose exec web python manage.py createsuperuser"
exit 0

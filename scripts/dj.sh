#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# Run manage.py in the web container AS YOU, so files it writes into the repo (makemigrations, exports)
# are owned by you and not by root. On Linux, plain `docker compose exec web ...` writes root-owned files.
#   bash scripts/dj.sh makemigrations core
#   bash scripts/dj.sh export_my_data
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
tty=-T; [ -t 0 ] && [ -t 1 ] && tty=
exec docker compose exec $tty -u "$(id -u):$(id -g)" -e HOME=/tmp web python manage.py "$@"

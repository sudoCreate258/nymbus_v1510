#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# Create or complete .env without touching values you already set. Prints names, never values.
#   DJANGO_SECRET_KEY   generated if missing or change-me
#   POSTGRES_PASSWORD   generated if missing or change-me, ONLY when no database volume exists yet
#                       (Postgres keeps the first password; changing it later locks the app out)
#   DTOM_INGEST_TOKEN   generated if empty (same format as manage.py make_ingest_token); --new-token replaces it
#   TWIN_CONTRIBUTOR    mike if empty (--contributor NAME to change)
# A copy of the old .env goes to ~/.config/nymbus/env-backups/ (outside the repo).
# Usage: bash scripts/env-init.sh [--new-token] [--contributor NAME]
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
newtoken=0; contributor=mike
while [ $# -gt 0 ]; do
  case "$1" in
    --new-token) newtoken=1 ;;
    --contributor) contributor="$2"; shift ;;
    *) echo "env-init: unknown option $1"; exit 2 ;;
  esac; shift
done
umask 077
if [ -f .env ]; then
  mkdir -p ~/.config/nymbus/env-backups
  cp .env ~/.config/nymbus/env-backups/env-$(date +%Y%m%d-%H%M%S)
else
  cp .env.example .env; echo "created .env from .env.example"
fi
dbvol=0
if command -v docker >/dev/null && docker volume ls -q 2>/dev/null | grep -qx "$(basename "$PWD")_pgdata"; then dbvol=1; fi
NEWTOKEN=$newtoken CONTRIB="$contributor" DBVOL=$dbvol python3 -I - .env <<'PY'
import os, re, secrets, string, sys
path = sys.argv[1]
lines = open(path, encoding="utf-8").read().splitlines()
def find(key):
    hits = [i for i, l in enumerate(lines) if re.match(rf"\s*{key}\s*=", l)]
    return hits[-1] if hits else None
def get(key):
    i = find(key); return None if i is None else lines[i].split("=", 1)[1].strip()
def put(key, value, why):
    i = find(key)
    if i is None:
        c = next((j for j, l in enumerate(lines) if re.match(rf"\s*#\s*{key}\s*=", l)), None)
        if c is None: lines.append(f"{key}={value}")
        else: lines.insert(c + 1, f"{key}={value}")
    else: lines[i] = f"{key}={value}"
    print(f"  set   {key} ({why})")
def keep(key): print(f"  kept  {key}")
blank = lambda v: v is None or v in ("", "change-me")
alpha = string.ascii_lowercase + string.digits + "!@#%^&*(-_=+)"
if blank(get("DJANGO_SECRET_KEY")): put("DJANGO_SECRET_KEY", "".join(secrets.choice(alpha) for _ in range(50)), "new")
else: keep("DJANGO_SECRET_KEY")
if blank(get("POSTGRES_PASSWORD")):
    if os.environ["DBVOL"] == "1":
        print("  SKIP  POSTGRES_PASSWORD: a database volume already exists; set the password it was created with")
    else: put("POSTGRES_PASSWORD", secrets.token_urlsafe(24), "new")
else: keep("POSTGRES_PASSWORD")
if blank(get("DTOM_INGEST_TOKEN")) or os.environ["NEWTOKEN"] == "1":
    put("DTOM_INGEST_TOKEN", secrets.token_urlsafe(32), "new: open .env to copy it into dtom; restart web")
else: keep("DTOM_INGEST_TOKEN")
if blank(get("TWIN_CONTRIBUTOR")): put("TWIN_CONTRIBUTOR", os.environ["CONTRIB"], "new")
else: keep("TWIN_CONTRIBUTOR")
open(path, "w", encoding="utf-8").write("\n".join(lines) + "\n")
PY
chmod 600 .env
echo "env-init: done (.env is private, mode 600)."

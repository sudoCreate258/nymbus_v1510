#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# LAN HTTPS for the phone (M6), Linux version of lan-cert.ps1: create or reuse your local CA OUTSIDE the
# repo (default ~/.twin-ca), issue certs/server/server.{crt,key} for this computer's LAN address, and set
# TWIN_HTTPS_HOST (and DJANGO_ALLOWED_HOSTS) in .env. Then: bash scripts/up.sh
# Put ~/.twin-ca/twin-ca.crt on the phone (README, "LAN HTTPS").
# Usage: bash scripts/lan-https.sh [ADDRESS] [CA_DIR]   (ADDRESS defaults to the address of the default route)
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
root=$PWD
host="${1:-$(ip route get 1.1.1.1 | awk '{for(i=1;i<NF;i++) if($i=="src"){print $(i+1); exit}}')}"
ca="${2:-$HOME/.twin-ca}"
[[ "$host" =~ ^[A-Za-z0-9.-]+$ ]] || { echo "lan-https: '$host' is not an address or host name"; exit 1; }
mkdir -p "$ca"; ca=$(cd "$ca" && pwd)
case "$ca/" in "$root"/*) echo "lan-https: keep the CA outside the repository (containers mount it)."; exit 1;; esac
sh scripts/lan-cert.sh "$host" "$ca" "$root/certs/server"
[ -f .env ] || { echo "lan-https: no .env; run scripts/env-init.sh first"; exit 1; }
python3 -I - .env "$host" <<'PY'
import re, sys
path, host = sys.argv[1], sys.argv[2]
lines = open(path, encoding="utf-8").read().splitlines()
def setkey(key, fn):
    for i, l in enumerate(lines):
        if re.match(rf"\s*{key}\s*=", l): lines[i] = f"{key}={fn(l.split('=',1)[1].strip())}"; return
    lines.append(f"{key}={fn('')}")
setkey("TWIN_HTTPS_HOST", lambda old: host)
setkey("DJANGO_ALLOWED_HOSTS", lambda old: ",".join(dict.fromkeys([h for h in old.split(",") if h] + [host])))
for i, l in enumerate(lines):
    if re.match(r"\s*TWIN_LAN_HOST\s*=\s*\S", l): lines[i] = "# " + l; print("  commented out TWIN_LAN_HOST (use HTTPS instead)")
open(path, "w", encoding="utf-8").write("\n".join(lines) + "\n")
PY
echo "lan-https: TWIN_HTTPS_HOST=$host set in .env. Next: bash scripts/up.sh"

#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# dtom's server (page http://localhost:8765, phone pairing :8443) as a systemd --user service: starts at login,
# restarts if it crashes. User-level only: no sudo, no system settings, no firewall change.
# Usage: bash scripts/dtom-service.sh install | uninstall | status | logs
set -euo pipefail
UNIT=nymbus-dtom.service
DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
# the main checkout (not a git worktree), so the service always serves the repo you work in
HERE=$(cd "$(dirname "$0")/.." && pwd)
common=$(git -C "$HERE" rev-parse --path-format=absolute --git-common-dir 2>/dev/null || true)
if [ -n "$common" ] && [ -d "$common/../apps/dtom" ]; then REPO=$(cd "$common/.." && pwd); else REPO=$HERE; fi

unit() {
  cat <<UNIT
[Unit]
Description=Nymbus dtom (page http://localhost:8765, phone pairing :8443)
After=default.target

[Service]
WorkingDirectory=$REPO/apps/dtom
# at login Wi-Fi may not be up yet: wait up to 60 s for a route, so the phone URL and certificate get the LAN address
ExecStartPre=/bin/sh -c 'for i in \$\$(seq 60); do ip route get 1.1.1.1 >/dev/null 2>&1 && exit 0; sleep 1; done; exit 0'
ExecStart=/usr/bin/env python3 server.py
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
UNIT
}

case "${1:-}" in
  install)
    command -v python3 >/dev/null || { echo "dtom-service: python3 not found"; exit 1; }
    mkdir -p "$DIR"; unit > "$DIR/$UNIT"
    systemctl --user daemon-reload
    systemctl --user enable --now "$UNIT"
    echo "installed: $DIR/$UNIT (serves $REPO/apps/dtom). Page: http://localhost:8765"
    echo "Pairing code: shown on the page, or: bash scripts/dtom-service.sh logs";;
  uninstall)
    systemctl --user disable --now "$UNIT" 2>/dev/null || true
    rm -f "$DIR/$UNIT"; systemctl --user daemon-reload; echo "removed $UNIT";;
  status) systemctl --user status "$UNIT" --no-pager;;
  logs) journalctl --user -u "$UNIT" -n 30 --no-pager;;
  print) unit;;   # show the unit without installing it
  *) echo "usage: bash scripts/dtom-service.sh install | uninstall | status | logs | print"; exit 2;;
esac

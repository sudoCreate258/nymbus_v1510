#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# One-time prep of an Ubuntu machine (22.04/24.04) for Nymbus. Safe to re-run.
#   - base tools: git, curl, openssl, python3, jq
#   - Docker Engine + compose v2 + buildx from Docker's own apt repository, and your user in the docker group
#   - gh from GitHub's own apt repository (Ubuntu's 2.4.0 is too old)
#   - reports Kiro CLI (it is not installed here)
# Usage: bash scripts/bootstrap-ubuntu.sh [--replace-old-docker]
#   --replace-old-docker  remove a snap or Ubuntu docker.io install first. Snap Docker keeps its volumes under
#                         /var/snap/docker, so they are LOST; export your data first:
#                         docker compose exec web python manage.py export_my_data
set -euo pipefail
. /etc/os-release
[ "${ID:-}" = ubuntu ] || { echo "bootstrap: this is for Ubuntu (found ${ID:-unknown})."; exit 1; }
replace=0; [ "${1:-}" = --replace-old-docker ] && replace=1
SUDO=sudo; [ "$(id -u)" -eq 0 ] && SUDO=
me="${SUDO_USER:-${USER:-$(id -un)}}"
say() { printf '\n== %s\n' "$*"; }

say "base packages"
$SUDO apt-get update -qq
$SUDO apt-get install -y -qq ca-certificates curl gnupg git openssl python3 jq iproute2 >/dev/null

say "Docker"
snapdocker=0; snap list docker >/dev/null 2>&1 && snapdocker=1
olddeb=""
for p in docker.io docker-compose docker-compose-v2 podman-docker; do
  dpkg -s "$p" >/dev/null 2>&1 && olddeb="$olddeb $p"
done
if [ $snapdocker -eq 1 ] || [ -n "$olddeb" ]; then
  if [ $replace -eq 1 ]; then
    [ $snapdocker -eq 1 ] && $SUDO snap remove --purge docker
    [ -n "$olddeb" ] && $SUDO apt-get remove -y -qq $olddeb
  else
    echo "Found an older Docker install:$([ $snapdocker -eq 1 ] && echo ' snap:docker')$olddeb"
    echo "Left as is. To swap it for Docker's own packages, re-run with --replace-old-docker"
    echo "(snap Docker's volumes are deleted by that; export your data first)."
  fi
fi
if ! dpkg -s docker-ce >/dev/null 2>&1 && { [ $replace -eq 1 ] || { [ $snapdocker -eq 0 ] && [ -z "$olddeb" ]; }; }; then
  $SUDO install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg | $SUDO gpg --dearmor --yes -o /etc/apt/keyrings/docker.gpg
  $SUDO chmod a+r /etc/apt/keyrings/docker.gpg
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu ${VERSION_CODENAME} stable" \
    | $SUDO tee /etc/apt/sources.list.d/docker.list >/dev/null
  $SUDO apt-get update -qq
  $SUDO apt-get install -y -qq docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin >/dev/null
fi
if dpkg -s docker-ce >/dev/null 2>&1; then
  $SUDO systemctl enable --now docker >/dev/null 2>&1 || true
  getent group docker >/dev/null || $SUDO groupadd docker
  if ! id -nG "$me" | tr ' ' '\n' | grep -qx docker; then
    $SUDO usermod -aG docker "$me"
    echo "Added $me to the docker group: log out and back in (or run: newgrp docker) before using docker without sudo."
  fi
  docker --version; docker compose version 2>/dev/null || $SUDO docker compose version
fi

say "GitHub CLI (gh)"
if [ ! -f /etc/apt/sources.list.d/github-cli.list ]; then
  $SUDO mkdir -p -m 755 /etc/apt/keyrings
  curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg | $SUDO tee /etc/apt/keyrings/githubcli-archive-keyring.gpg >/dev/null
  $SUDO chmod go+r /etc/apt/keyrings/githubcli-archive-keyring.gpg
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" \
    | $SUDO tee /etc/apt/sources.list.d/github-cli.list >/dev/null
  $SUDO apt-get update -qq
fi
$SUDO apt-get install -y -qq gh >/dev/null
gh --version | head -n 1
gh auth status >/dev/null 2>&1 && echo "gh: signed in" || echo "gh: not signed in yet; run: gh auth login"

say "Kiro CLI"
k=$(command -v kiro-cli || command -v kiro || true)
if [ -n "$k" ]; then echo "found $k"; else echo "not on PATH (install it from kiro.dev; this script does not)."; fi

say "done"
echo "Next: bash scripts/doctor.sh"

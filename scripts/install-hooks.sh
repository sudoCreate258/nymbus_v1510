#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# Install the pre-push hook that runs the local CI gate (scripts/ci-local.sh) before every push.
# Usage: bash scripts/install-hooks.sh
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
hooks=$(git rev-parse --git-path hooks); mkdir -p "$hooks"
tr -d '\r' < scripts/pre-push > "$hooks/pre-push"; chmod +x "$hooks/pre-push"
echo "Installed $hooks/pre-push (runs scripts/ci-local.sh before every push)."

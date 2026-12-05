#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later
# Insole firmware check (K1), the same as the CI "firmware" job: build both feet for the ESP32 and run the
# packet encoder unit tests on the host.
#   sh scripts/firmware-check.sh            in Docker (python:3.12; toolchains cached in the volume nymbus-test-pio)
#   sh scripts/firmware-check.sh --direct   on this machine (CI), needs python3 + pip
# The source is copied to a temp dir first, so no build output (owned by root in Docker) lands in the checkout.
set -eu
cd "$(git rev-parse --show-toplevel)"
inner='set -e
pip install -q --disable-pip-version-check -r "$SRC/requirements-pio.txt"
rm -rf /tmp/fw && cp -r "$SRC" /tmp/fw && rm -rf /tmp/fw/.pio /tmp/fw/include/insole_local.h
cd /tmp/fw
pio run -e left -e right
pio test -e native'
if [ "${1:-}" = "--direct" ]; then
  SRC="$(pwd)/firmware/insole" sh -c "$inner"
else
  docker run --rm -e SRC=/src -e PIP_ROOT_USER_ACTION=ignore -v "$(pwd)/firmware/insole:/src:ro" \
    -v nymbus-test-pio:/root/.platformio -v nymbus-test-pio-pip:/root/.cache/pip python:3.12 sh -c "$inner"
fi

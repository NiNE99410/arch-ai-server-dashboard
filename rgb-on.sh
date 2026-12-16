#!/usr/bin/env bash
# Turn RGB lighting on with a warm white color.
set -u
COLOR="${1:-FFF1D6}"
OPENRGB="${OPENRGB:-/usr/bin/openrgb}"
"$OPENRGB" -d 0 -m Direct -c "$COLOR" >/dev/null 2>&1 || true
"$OPENRGB" -d 1 -m Direct -c "$COLOR" >/dev/null 2>&1 || true
"$OPENRGB" -d 2 -m Static -c "$COLOR" >/dev/null 2>&1 || true

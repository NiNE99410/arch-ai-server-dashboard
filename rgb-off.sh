#!/usr/bin/env bash
# Turn off RGB lighting (currently Corsair Vengeance RGB RAM) at boot.
set -u
sleep 3
OPENRGB="${OPENRGB:-/usr/bin/openrgb}"
# Direct/Static mode with black = LEDs off.
"$OPENRGB" -d 0 -m Direct -c 000000 >/dev/null 2>&1 || true
"$OPENRGB" -d 1 -m Direct -c 000000 >/dev/null 2>&1 || true
"$OPENRGB" -d 2 -m Static -c 000000 >/dev/null 2>&1 || true

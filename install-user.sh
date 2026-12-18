#!/usr/bin/env bash
# Install/enable the *user* services. Run as the normal user (NOT with sudo).
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
UNIT_DIR="$HOME/.config/systemd/user"
mkdir -p "$UNIT_DIR"

backup_if_real() {
  local dest="$1"
  if [ -e "$dest" ] && [ ! -L "$dest" ]; then
    cp -a "$dest" "$dest.bak.$(date +%Y%m%d-%H%M%S)"
  fi
}

COMBO_UNITS=""
if [ -f "$HOME/model local ai/ComfyUI/main.py" ] || [ "${INSTALL_COMFYUI:-0}" = "1" ]; then
  COMBO_UNITS=" comfyui"
fi
UNITS="lmstudio-headless ollama-docker-bridge lmstudio-dashboard rgb-off$COMBO_UNITS"

for u in $UNITS; do
  backup_if_real "$UNIT_DIR/$u.service"
  ln -sfn "$DIR/$u.service" "$UNIT_DIR/$u.service"
done

systemctl --user daemon-reload
ENABLE_UNITS=""
for u in $UNITS; do ENABLE_UNITS="$ENABLE_UNITS $u.service"; done
systemctl --user enable --now $ENABLE_UNITS

echo
systemctl --user --no-pager --full status $ENABLE_UNITS || true

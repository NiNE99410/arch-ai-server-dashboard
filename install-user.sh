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

for u in lmstudio-headless ollama-docker-bridge lmstudio-dashboard comfyui rgb-off; do
  backup_if_real "$UNIT_DIR/$u.service"
  ln -sfn "$DIR/$u.service" "$UNIT_DIR/$u.service"
done

systemctl --user daemon-reload
systemctl --user enable --now lmstudio-headless.service ollama-docker-bridge.service lmstudio-dashboard.service comfyui.service rgb-off.service

echo
systemctl --user --no-pager --full status lmstudio-headless.service ollama-docker-bridge.service lmstudio-dashboard.service comfyui.service rgb-off.service || true

#!/usr/bin/env bash
# Undo the root-level boot change. Nothing is deleted.
#
#   sudo bash <repo>/revert-root.sh
set -euo pipefail

if [ "${EUID:-$(id -u)}" -ne 0 ]; then
  echo "This script needs root. Run: sudo bash $0" >&2
  exit 1
fi

STATE_DIR="${SUDO_HOME:-$(getent passwd "${SUDO_USER:-$(id -un)}" | cut -d: -f6)}/local-ai-headless"
PREV_FILE="${STATE_DIR}/previous-default-target.txt"
PREV="graphical.target"
if [ -f "$PREV_FILE" ]; then
  PREV="$(cat "$PREV_FILE")"
fi

systemctl set-default "$PREV"

cat <<EOF
Default boot target restored to: $PREV

The AI user services are still installed/enabled. To stop/disable them
(run as the normal user, NOT with sudo):
  systemctl --user disable --now lmstudio-headless.service ollama-docker-bridge.service

To start the desktop right now:
  sudo systemctl start graphical.target

No files were deleted.
EOF

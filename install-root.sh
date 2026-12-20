#!/usr/bin/env bash
# One-time root setup for the headless local-AI box.
#
#   sudo bash <repo>/install-root.sh
#
# What it changes (nothing is deleted):
#   1. default boot target: graphical.target -> multi-user.target
#      (SDDM/KDE does NOT start; the desktop is still installed and can be
#       started manually with: sudo systemctl start graphical.target)
#   2. makes sure sshd, tailscaled, docker and ollama are enabled at boot
#   3. makes sure user lingering is enabled for the target user, so user
#      services (dashboard + local AI helpers) start without a login
set -euo pipefail

if [ "${EUID:-$(id -u)}" -ne 0 ]; then
  echo "This script needs root. Run: sudo bash $0" >&2
  exit 1
fi

USER_NAME="${SUDO_USER:-$(id -un)}"
USER_HOME="$(getent passwd "$USER_NAME" | cut -d: -f6)"
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STATE_DIR="${XDG_STATE_HOME:-${USER_HOME}/.local/state}/arch-ai-dashboard"
PREV_FILE="${STATE_DIR}/previous-default-target.txt"

echo "== 1/4 save current default target =="
CURRENT_TARGET="$(systemctl get-default)"
mkdir -p "$STATE_DIR"
# Keep the ORIGINAL target if this script is run more than once.
if [ ! -f "$PREV_FILE" ]; then
  if [ "$CURRENT_TARGET" = "multi-user.target" ]; then
    printf 'graphical.target\n' > "$PREV_FILE"
  else
    printf '%s\n' "$CURRENT_TARGET" > "$PREV_FILE"
  fi
fi
chown "${USER_NAME}:${USER_NAME}" "$PREV_FILE" 2>/dev/null || true
echo "   current : ${CURRENT_TARGET}"
echo "   saved to: ${PREV_FILE} ($(cat "$PREV_FILE"))"

echo
echo "== 2/4 set default boot target to multi-user.target =="
systemctl set-default multi-user.target

echo
echo "== 3/4 ensure core services are enabled at boot =="
systemctl enable sshd tailscaled docker ollama
loginctl enable-linger "$USER_NAME"

echo
echo "== 4/4 verify =="
printf 'default target : '; systemctl get-default
printf 'sshd           : '; systemctl is-enabled sshd
printf 'tailscaled     : '; systemctl is-enabled tailscaled
printf 'docker         : '; systemctl is-enabled docker
printf 'ollama         : '; systemctl is-enabled ollama
printf 'linger (%s)   : ' "$USER_NAME"; loginctl show-user "$USER_NAME" -p Linger --value

cat <<EOF

Done. The next boot will come up WITHOUT the desktop/SDDM.
The desktop is NOT removed. To use it again:
  - reboot after running: sudo systemctl set-default graphical.target
  - or start it once now: sudo systemctl start graphical.target

Check the stack (as ${USER_NAME}, not root):
  ${REPO_DIR}/status.sh

Then reboot to test the real headless boot:
  sudo reboot
EOF

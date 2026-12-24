#!/usr/bin/env bash
# One-command first-time installer for arch-ai-server-dashboard.
# Usage: curl -fsSL https://raw.githubusercontent.com/NiNE99410/arch-ai-server-dashboard/main/bootstrap.sh | bash
# Extra arguments are forwarded to ./install.sh, e.g. ... | bash -s -- --yes
set -euo pipefail

REPO_URL="https://github.com/NiNE99410/arch-ai-server-dashboard.git"
INSTALL_DIR="${HOME}/arch-ai-server-dashboard"

if [ -e "${PACMAN_DB_LOCK:-/var/lib/pacman/db.lck}" ]; then
  echo "==> pacman lock found (${PACMAN_DB_LOCK:-/var/lib/pacman/db.lck}) — refusing to update mid-transaction." >&2
  echo "    Check: pgrep -a pacman || true" >&2
  echo "    If pacman is NOT running: sudo rm -f ${PACMAN_DB_LOCK:-/var/lib/pacman/db.lck}" >&2
  exit 1
fi

if ! command -v git >/dev/null 2>&1; then
  echo "==> Installing git..."
  sudo pacman -Syu --needed --noconfirm git
fi

if [ -d "$INSTALL_DIR" ]; then
  echo "==> Updating existing checkout in ${INSTALL_DIR}..."
  git -C "$INSTALL_DIR" pull --ff-only
else
  echo "==> Cloning ${REPO_URL} into ${INSTALL_DIR}..."
  git clone "$REPO_URL" "$INSTALL_DIR"
fi

cd "$INSTALL_DIR"
if [[ ! -t 0 ]]; then
  if [[ -e /dev/tty ]] && (exec < /dev/tty) 2>/dev/null; then
    exec ./install.sh "$@" < /dev/tty
  fi
  echo "bootstrap: an interactive terminal is required for install.sh prompts — clone the repo and run ./install.sh directly." >&2
  exit 1
fi
exec ./install.sh "$@"

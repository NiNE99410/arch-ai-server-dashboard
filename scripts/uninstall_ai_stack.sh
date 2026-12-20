#!/usr/bin/env bash
# =============================================================================
# Arch AI Server Dashboard — remove the AI stack from this machine.
# =============================================================================
# Run as root:
#   sudo bash scripts/uninstall_ai_stack.sh --yes
#
# Options:
#   --yes             required for non-interactive runs (API passes it)
#   --keep-dashboard  keep the dashboard user service + state/logs
#   --purge-models    ALSO delete model files (~/.lmstudio/models, ComfyUI models)
#   --purge-comfyui   ALSO delete the ComfyUI application directory
#   --purge-repo      ALSO delete this repository checkout (last step)
#
# Default keeps:
#   * model files, the repository code, ComfyUI files and Open WebUI volume
#   * the Arch system, SSH, Tailscale and installed packages
# Removes:
#   * llama-swap system service/unit, binaries, /etc/llama-swap config
#   * limited sudoers + polkit rules written by the installer
#   * dashboard user service + runtime state/logs (unless --keep-dashboard)
#   * optional Open WebUI docker container/image (named volume is kept)
#   * optional ComfyUI user unit
# =============================================================================
set -euo pipefail

die() { echo "ERROR: $*" >&2; exit 1; }
say() { echo "== $*"; }

ASSUME_YES=0
KEEP_DASHBOARD=0
PURGE_MODELS=0
PURGE_COMFYUI=0
PURGE_REPO=0

for arg in "$@"; do
  case "$arg" in
    --yes|-y) ASSUME_YES=1 ;;
    --keep-dashboard) KEEP_DASHBOARD=1 ;;
    --purge-models) PURGE_MODELS=1 ;;
    --purge-comfyui) PURGE_COMFYUI=1 ;;
    --purge-repo) PURGE_REPO=1 ;;
    -h|--help) sed -n '2,30p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "unknown option: $arg" ;;
  esac
done

[ "$(id -u)" -eq 0 ] || die "must run as root: sudo bash $0 --yes"

if [ "$ASSUME_YES" != "1" ]; then
  if [ ! -t 0 ]; then
    die "non-interactive run requires --yes"
  fi
  printf 'This will remove the AI stack (models are kept unless --purge-models).\n'
  printf 'Type DELETE AI to continue: '
  read -r answer || true
  [ "$answer" = "DELETE AI" ] || die "confirmation did not match — aborted"
fi

# Resolve the target Linux user (owner of user services + files).
TARGET_USER="${AI_STACK_USER:-${TARGET_USER:-${SUDO_USER:-}}}"
if [ -z "$TARGET_USER" ] || [ "$TARGET_USER" = "root" ]; then
  TARGET_USER="${AI_STACK_USER:-${TARGET_USER:-}}"
fi
if [ -z "$TARGET_USER" ] || [ "$TARGET_USER" = "root" ]; then
  # Fall back to the owner of the installed dashboard unit or repo.
  for cand in /home/*; do
    if [ -f "$cand/arch-ai-server-dashboard/dashboard/server.py" ]; then
      TARGET_USER="$(basename "$cand")"
      break
    fi
    if [ -f "$cand/local-ai-headless/dashboard/server.py" ]; then
      TARGET_USER="$(basename "$cand")"
      break
    fi
  done
fi
[ -n "$TARGET_USER" ] && [ "$TARGET_USER" != "root" ] || die "cannot determine target user (set AI_STACK_USER=<user>)"
id "$TARGET_USER" >/dev/null 2>&1 || die "unknown user: $TARGET_USER"
TARGET_HOME="$(getent passwd "$TARGET_USER" | cut -d: -f6)"
TARGET_UID="$(id -u "$TARGET_USER")"
TARGET_GROUP="$(id -gn "$TARGET_USER")"

# Repository location: env > installer-written record > conventional path.
REPO_DIR="${AI_STACK_REPO:-}"
if [ -z "$REPO_DIR" ] && [ -f /etc/llama-swap/install-path ]; then
  REPO_DIR="$(head -n 1 /etc/llama-swap/install-path | tr -d '\r')"
fi
REPO_DIR="${REPO_DIR:-$TARGET_HOME/arch-ai-server-dashboard}"
if [ ! -f "$REPO_DIR/dashboard/server.py" ] && [ -f "$TARGET_HOME/local-ai-headless/dashboard/server.py" ]; then
  REPO_DIR="$TARGET_HOME/local-ai-headless"
fi
REPO_DIR="${REPO_DIR%/}"

SYSTEMCTL="${SYSTEMCTL:-/usr/bin/systemctl}"
[ -x "$SYSTEMCTL" ] || SYSTEMCTL="$(command -v systemctl || true)"
[ -n "$SYSTEMCTL" ] || SYSTEMCTL=""

say "uninstalling AI stack (user=$TARGET_USER repo=$REPO_DIR)"

# --- 1. stop + disable user services -----------------------------------------
run_user() {
  if [ -d "/run/user/$TARGET_UID" ]; then
    runuser -u "$TARGET_USER" -- env \
      HOME="$TARGET_HOME" \
      XDG_RUNTIME_DIR="/run/user/$TARGET_UID" \
      DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$TARGET_UID/bus" \
      "$@" || true
  fi
}
say "stopping user services"
for u in lmstudio-headless lmstudio-dashboard llama-swap-user ollama-docker-bridge rgb-off; do
  run_user "$SYSTEMCTL" --user disable --now "$u.service" >/dev/null 2>&1 || true
done
if [ "$KEEP_DASHBOARD" = "1" ]; then
  say "--keep-dashboard: keeping arch-ai-dashboard.service and state/logs"
else
  run_user "$SYSTEMCTL" --user disable --now arch-ai-dashboard.service >/dev/null 2>&1 || true
  run_user "$SYSTEMCTL" --user disable --now comfyui.service >/dev/null 2>&1 || true
fi
UNIT_DIR="$TARGET_HOME/.config/systemd/user"
rm -f "$UNIT_DIR/lmstudio-headless.service" \
      "$UNIT_DIR/lmstudio-dashboard.service" \
      "$UNIT_DIR/llama-swap-user.service" \
      "$UNIT_DIR/ollama-docker-bridge.service" \
      "$UNIT_DIR/rgb-off.service" \
      "$UNIT_DIR/comfyui.service" 2>/dev/null || true
if [ "$KEEP_DASHBOARD" != "1" ]; then
  rm -f "$UNIT_DIR/arch-ai-dashboard.service" 2>/dev/null || true
fi
run_user "$SYSTEMCTL" --user daemon-reload >/dev/null 2>&1 || true

# --- 2. stop/disable/remove llama-swap system service ------------------------
say "removing llama-swap system service"
if [ -n "$SYSTEMCTL" ] && [ -x "$SYSTEMCTL" ]; then
  "$SYSTEMCTL" disable --now llama-swap.service >/dev/null 2>&1 || true
fi
rm -f /etc/systemd/system/llama-swap.service 2>/dev/null || true
if [ -n "$SYSTEMCTL" ] && [ -x "$SYSTEMCTL" ]; then
  "$SYSTEMCTL" daemon-reload >/dev/null 2>&1 || true
fi
rm -f /usr/local/bin/llama-swap \
      /usr/local/bin/llama-swap-scan \
      /usr/local/bin/llama-swap-sync \
      /usr/local/bin/ai-stack-uninstall 2>/dev/null || true

# --- 3. optional Open WebUI docker container/image ---------------------------
if command -v docker >/dev/null 2>&1; then
  if docker inspect open-webui >/dev/null 2>&1; then
    say "removing open-webui container (named volume open-webui is kept)"
    OWUI_IMG="$(docker inspect -f '{{.Config.Image}}' open-webui 2>/dev/null || true)"
    docker rm -f open-webui >/dev/null 2>&1 || true
    if [ -n "$OWUI_IMG" ]; then
      docker rmi "$OWUI_IMG" >/dev/null 2>&1 || true
    fi
  fi
fi

# --- 4. runtime state/logs + configs -----------------------------------------
if [ "$KEEP_DASHBOARD" != "1" ]; then
  say "removing dashboard runtime state/logs"
  rm -rf "$REPO_DIR/dashboard/state" "$REPO_DIR/dashboard/logs" "$REPO_DIR/logs" 2>/dev/null || true
fi
if [ "$PURGE_MODELS" = "1" ]; then
  say "purging model files (--purge-models)"
  rm -rf "$TARGET_HOME/.lmstudio/models" 2>/dev/null || true
  rm -rf "$TARGET_HOME/model local ai/ComfyUI/models" 2>/dev/null || true
fi
if [ "$PURGE_COMFYUI" = "1" ]; then
  say "purging ComfyUI directory (--purge-comfyui)"
  rm -rf "$TARGET_HOME/model local ai/ComfyUI" 2>/dev/null || true
fi
rm -f /etc/ld.so.conf.d/arch-ai-llama.conf \
      /etc/ld.so.conf.d/llama-cpp.conf 2>/dev/null || true
if command -v ldconfig >/dev/null 2>&1; then
  ldconfig 2>/dev/null || true
fi
rm -rf /etc/llama-swap 2>/dev/null || true

# --- 5. remove limited sudoers + polkit rules --------------------------------
# Remove sudoers last among root configs so the rest of this script can finish.
rm -f /etc/polkit-1/rules.d/50-local-ai-headless.rules \
      /etc/polkit-1/rules.d/50-arch-ai-dashboard.rules 2>/dev/null || true
rm -f /etc/sudoers.d/local-ai-headless \
      /etc/sudoers.d/arch-ai-dashboard 2>/dev/null || true

# --- 6. optional repository purge -------------------------------------------
if [ "$PURGE_REPO" = "1" ]; then
  say "purging repository (--purge-repo)"
  case "$REPO_DIR" in
    ""|"/"|"$TARGET_HOME"|"/home"|"/usr"|"/etc") die "refusing to remove unsafe path: $REPO_DIR" ;;
  esac
  if [ -f "$REPO_DIR/dashboard/server.py" ] || [ -d "$REPO_DIR/.git" ]; then
    rm -rf -- "$REPO_DIR"
  else
    die "refusing to remove unexpected directory: $REPO_DIR"
  fi
fi

say "done — AI stack removed (models kept unless --purge-models was passed)"

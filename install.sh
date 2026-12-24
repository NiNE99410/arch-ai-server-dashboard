#!/usr/bin/env bash
# =============================================================================
# Arch AI Server Dashboard — one-command installer
# =============================================================================
#   ./install.sh                     # essentials auto + interactive chooser for 7 optional components
#   ./install.sh --dry-run           # show every action, change nothing
#   ./install.sh --mock-gpu          # VM/GPU-less test: fake nvidia-smi (NVIDIA)
#   ./install.sh --mock-gpu=AMD      # fake a different vendor
#   ./install.sh --gpu nvidia        # force GPU backend (nvidia|amd|cpu)
#   ./install.sh --amd-backend rocm  # AMD backend: vulkan (default) or rocm
#   ./install.sh --skip-llama-cpp    # reuse an existing llama-server build
#   ./install.sh --with-ollama       # also install Ollama
#   ./install.sh --with-openwebui    # also install Open WebUI (docker)
#   ./install.sh --with-comfyui      # also install ComfyUI (venv)
#   ./install.sh --with-openrgb      # also install OpenRGB (RGB lighting control)
#   ./install.sh --with-strata       # also install/update Strata Terminal (no model load)
#   ./install.sh --with-tailscale    # preselect Tailscale (login later in Dashboard → Tailscale)
#   ./install.sh --with-cloudflare   # preselect Cloudflare Tunnel (cloudflared; token via CLOUDFLARE_TUNNEL_TOKEN)
#   ./install.sh --yes --with-tailscale  # non-interactive: skip the component chooser
#   ./install.sh --without-ollama --without-openwebui --without-comfyui --without-openrgb --without-strata --without-tailscale --without-cloudflare
#                                    # explicit choices (still preselectable in the chooser; add --yes to skip it)
#
# Essentials are always installed automatically without asking: base packages,
# Python/venv, GPU drivers/CUDA, llama.cpp + llama-swap, dashboard/deps, and
# headless networking (sshd). Interactive runs (TTY, without --yes) show the
# optional-component chooser for the 7 components above with --with-* /
# --without-* choices preselected (whiptail/dialog, auto-installs libnewt when
# needed, or a numeric bash fallback), then show a short summary before starting.
#
# One-liner from a private repo:
#   read -rsp 'GitHub token: ' GH_TOKEN && echo && \
#   GH_TOKEN=$GH_TOKEN bash -c "$(curl -fsSL -H "Authorization: token $GH_TOKEN" \
#     https://raw.githubusercontent.com/USER/arch-ai-server-dashboard/main/install.sh)"
#
# Environment:
#   MOCK_GPU_TYPE=NVIDIA|AMD|CPU   TAILSCALE_AUTHKEY=tskey-...
#   GPU_OVERRIDE=NVIDIA|AMD|CPU    AMD_BACKEND=vulkan|rocm
#   DASHBOARD_USER=youruser        INSTALL_DIR=~/arch-ai-server-dashboard
#   REPO_URL=git@github.com:NiNE99410/arch-ai-server-dashboard.git
#   SKIP_LLAMA_CPP=1               COOKIE_SECURE=false
#   INSTALL_OLLAMA=0|1             INSTALL_OPENWEBUI=0|1   INSTALL_COMFYUI=0|1   (optional components)
#   INSTALL_OPENRGB=0|1            (optional RGB lighting via OpenRGB)
#   INSTALL_STRATA=0|1             STRATA_PORT=8080   STRATA_BIN=~/.local/bin/strata
#   INSTALL_TAILSCALE=0|1          (optional Tailscale; join/login from the Dashboard)
#   INSTALL_CLOUDFLARE=0|1         CLOUDFLARE_TUNNEL_TOKEN=...   (optional Cloudflare Tunnel)
#   COMFYUI_DIR=~/model local ai/ComfyUI
# =============================================================================
set -euo pipefail

SELF="${BASH_SOURCE[0]:-}"
if [ -n "$SELF" ] && [ -f "$SELF" ]; then
  REPO_ROOT="$(cd "$(dirname "$SELF")" && pwd)"
else
  REPO_ROOT=""
fi
INSTALL_DIR="${INSTALL_DIR:-${REPO_ROOT:-$HOME/arch-ai-server-dashboard}}"
INSTALL_LOG="${INSTALL_LOG:-$INSTALL_DIR/install.log}"
DRY_RUN="${DRY_RUN:-0}"
PACMAN_DB_LOCK="${PACMAN_DB_LOCK:-/var/lib/pacman/db.lck}"
MOCK_GPU_TYPE="${MOCK_GPU_TYPE:-}"
GPU_OVERRIDE="${GPU_OVERRIDE:-}"
AMD_BACKEND="${AMD_BACKEND:-}"
SKIP_LLAMA_CPP="${SKIP_LLAMA_CPP:-0}"
ASSUME_YES="${ASSUME_YES:-0}"
BASE_PACKAGES_READY=0
# Optional components: OFF by default so the installer never forces them.
# --with-* / --without-* (and INSTALL_* env) preselect items in the interactive
# chooser; --yes skips the chooser for unattended runs.
INSTALL_OLLAMA="${INSTALL_OLLAMA:-0}"
INSTALL_OPENWEBUI="${INSTALL_OPENWEBUI:-0}"
INSTALL_COMFYUI="${INSTALL_COMFYUI:-0}"
INSTALL_OPENRGB="${INSTALL_OPENRGB:-0}"
INSTALL_STRATA="${INSTALL_STRATA:-0}"
INSTALL_TAILSCALE="${INSTALL_TAILSCALE:-0}"
INSTALL_CLOUDFLARE="${INSTALL_CLOUDFLARE:-0}"
# Empty means "not specified": stage 03 defaults to 8080 and stage 05 keeps
# any existing STRATA_PORT in dashboard/.env instead of overwriting it.
STRATA_PORT="${STRATA_PORT:-}"
STRATA_PORT_DISPLAY="${STRATA_PORT:-8080}"
STRATA_BIN="${STRATA_BIN:-}"
COMFYUI_DIR="${COMFYUI_DIR:-}"
STAGES="all"

# ---------------------------------------------------------------------------
# args
# ---------------------------------------------------------------------------
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run)     DRY_RUN=1 ;;
    --mock-gpu)    MOCK_GPU_TYPE="${MOCK_GPU_TYPE:-NVIDIA}"; SKIP_LLAMA_CPP="${SKIP_LLAMA_CPP:-1}" ;;
    --mock-gpu=*)  MOCK_GPU_TYPE="${1#*=}"; SKIP_LLAMA_CPP="${SKIP_LLAMA_CPP:-1}" ;;
    --cpu)         MOCK_GPU_TYPE=CPU; SKIP_LLAMA_CPP="${SKIP_LLAMA_CPP:-1}" ;;
    --gpu)
      [ $# -ge 2 ] || { echo "--gpu requires nvidia|amd|cpu" >&2; exit 2; }
      GPU_OVERRIDE="$2"; shift ;;
    --gpu=*)       GPU_OVERRIDE="${1#*=}" ;;
    --amd-backend)
      [ $# -ge 2 ] || { echo "--amd-backend requires vulkan|rocm" >&2; exit 2; }
      AMD_BACKEND="$2"; shift ;;
    --amd-backend=*) AMD_BACKEND="${1#*=}" ;;
    --skip-llama-cpp) SKIP_LLAMA_CPP=1 ;;
    --with-ollama) INSTALL_OLLAMA=1 ;;
    --without-ollama) INSTALL_OLLAMA=0 ;;
    --with-openwebui) INSTALL_OPENWEBUI=1 ;;
    --without-openwebui) INSTALL_OPENWEBUI=0 ;;
    --with-comfyui) INSTALL_COMFYUI=1 ;;
    --without-comfyui) INSTALL_COMFYUI=0 ;;
    --with-openrgb) INSTALL_OPENRGB=1 ;;
    --without-openrgb) INSTALL_OPENRGB=0 ;;
    --with-strata) INSTALL_STRATA=1 ;;
    --without-strata) INSTALL_STRATA=0 ;;
    --with-tailscale) INSTALL_TAILSCALE=1 ;;
    --without-tailscale) INSTALL_TAILSCALE=0 ;;
    --with-cloudflare) INSTALL_CLOUDFLARE=1 ;;
    --without-cloudflare) INSTALL_CLOUDFLARE=0 ;;
    --yes|-y)      ASSUME_YES=1 ;;
    --stages=*)    STAGES="${1#*=}" ;;
    -h|--help)
      awk 'NR <= 4 { next } /^# =====/ { exit } { sub(/^# ?/, ""); print }' "$0"
      exit 0 ;;
    *) echo "unknown option: $1 (try --help)" >&2; exit 2 ;;
  esac
  shift
done

case "${MOCK_GPU_TYPE^^}" in
  ""|NVIDIA|AMD|CPU|INTEL) ;;
  *) echo "MOCK_GPU_TYPE must be NVIDIA, AMD, INTEL or CPU" >&2; exit 2 ;;
esac
MOCK_GPU_TYPE="${MOCK_GPU_TYPE^^}"
case "${GPU_OVERRIDE^^}" in
  ""|NVIDIA|AMD|CPU) ;;
  *) echo "--gpu must be nvidia, amd or cpu" >&2; exit 2 ;;
esac
GPU_OVERRIDE="${GPU_OVERRIDE^^}"
case "${AMD_BACKEND,,}" in
  ""|vulkan|rocm) ;;
  *) echo "--amd-backend / AMD_BACKEND must be vulkan or rocm" >&2; exit 2 ;;
esac
AMD_BACKEND="${AMD_BACKEND,,}"

# ---------------------------------------------------------------------------
# colours / logging
# ---------------------------------------------------------------------------
_c() { printf '\033[%sm' "$1"; }
say()  { printf '%s==>%s %s\n' "$(_c '1;36')" "$(_c 0)" "$*"; }
note() { printf '    %s\n' "$*"; }
warn() { printf '%s warn%s %s\n' "$(_c '1;33')" "$(_c 0)" "$*" >&2; }
die()  { printf '%s fail%s %s\n' "$(_c '1;31')" "$(_c 0)" "$*" >&2; exit 1; }

# Refuse to start an update while another pacman transaction is (or was left)
# holding db.lck. This prevents partial upgrades and half-finished installs.
check_early_pacman_lock() {
  [ -e "$PACMAN_DB_LOCK" ] || return 0
  warn "พบไฟล์ lock ของ pacman ค้างอยู่: $PACMAN_DB_LOCK"
  warn "อาจมี pacman/yay/paru กำลังอัปเดตหรือถูกตัดกลางคัน — ห้ามเริ่มอัปเดตซ้อน"
  warn "ห้ามลบ lock ถ้ายังมี pacman ทำงาน; ตรวจสอบก่อน: pgrep -a pacman || true; pgrep -a yay || true; pgrep -a paru || true"
  warn "ถ้าแน่ใจว่าไม่มี pacman ทำงานแล้ว: sudo rm -f $PACMAN_DB_LOCK แล้วรันใหม่"
  if [ "$DRY_RUN" = "1" ]; then
    note "[dry-run] would stop here until the pacman lock is cleared"
    return 0
  fi
  if [ "${ALLOW_PACMAN_LOCK:-0}" = "1" ]; then
    warn "ALLOW_PACMAN_LOCK=1 — ดำเนินการต่อแม้มี pacman lock (ไม่แนะนำ)"
    return 0
  fi
  die "ยกเลิกก่อนเริ่ม: พบ pacman lock ($PACMAN_DB_LOCK) — ตรวจสอบ/แก้ lock ก่อนแล้วรันใหม่"
}
check_early_pacman_lock

# Minimal Arch needs these before a repo bootstrap (git) and before lspci GPU
# detection / llama.cpp compilation. --needed makes repeated runs a no-op.
install_base_packages_early() {
  local -a pkgs=(base-devel cmake git pciutils python curl)
  if [ "$DRY_RUN" = "1" ]; then
    note "[dry-run] would run: sudo pacman -Syu --needed --noconfirm ${pkgs[*]}"
    BASE_PACKAGES_READY=1
    return 0
  fi
  command -v pacman >/dev/null 2>&1 || die "pacman is required to install base packages"
  say "ensuring base packages: ${pkgs[*]}"
  "${SUDO[@]}" pacman -Syu --needed --noconfirm "${pkgs[@]}"
  BASE_PACKAGES_READY=1
}

# ---------------------------------------------------------------------------
# sudo once + keepalive (needed before the chooser so libnewt/whiptail can be installed)
# ---------------------------------------------------------------------------
SUDO=()
SUDO_KEEPALIVE_PID=""
cleanup_sudo_keepalive() {
  if [ -n "${SUDO_KEEPALIVE_PID:-}" ]; then
    kill "$SUDO_KEEPALIVE_PID" 2>/dev/null || true
    wait "$SUDO_KEEPALIVE_PID" 2>/dev/null || true
    SUDO_KEEPALIVE_PID=""
  fi
}
trap cleanup_sudo_keepalive EXIT
trap 'cleanup_sudo_keepalive; exit 130' INT
trap 'cleanup_sudo_keepalive; exit 143' TERM
trap 'cleanup_sudo_keepalive; exit 129' HUP

if [ "$(id -u)" -eq 0 ]; then
  note "running as root — sudo keepalive not needed"
elif [ "$DRY_RUN" = "1" ]; then
  note "dry-run: skipping sudo authentication (stages run read-only as $(id -un))"
else
  command -v sudo >/dev/null 2>&1 || die "sudo is required"
  say "requesting sudo (you will be asked once)"
  sudo -v || die "sudo authentication failed"
  # Refresh the sudo timestamp while long builds run. The trap above stops it
  # on normal exit, Ctrl-C, SIGTERM or a dropped SSH session.
  ( while :; do sleep 60; sudo -n true 2>/dev/null || exit 0; done ) </dev/null >/dev/null 2>&1 &
  SUDO_KEEPALIVE_PID=$!
  SUDO=(sudo -n)
fi

# Optional chooser runs before logging redirects stdout so whiptail/dialog
# still see a real terminal; its result is logged in the header below.
selected_optional_tokens() {
  local out=""
  [ "$INSTALL_OLLAMA" = "1" ] && out="$out ollama"
  [ "$INSTALL_OPENWEBUI" = "1" ] && out="$out openwebui"
  [ "$INSTALL_COMFYUI" = "1" ] && out="$out comfyui"
  [ "$INSTALL_OPENRGB" = "1" ] && out="$out openrgb"
  [ "$INSTALL_STRATA" = "1" ] && out="$out strata"
  [ "$INSTALL_TAILSCALE" = "1" ] && out="$out tailscale"
  [ "$INSTALL_CLOUDFLARE" = "1" ] && out="$out cloudflare"
  printf '%s' "${out# }"
}

ensure_chooser_tool() {
  command -v whiptail >/dev/null 2>&1 && return 0
  command -v dialog >/dev/null 2>&1 && return 0
  if [ "$DRY_RUN" = "1" ]; then
    note "whiptail/dialog not found — dry-run uses the built-in text menu"
    return 0
  fi
  if ! command -v pacman >/dev/null 2>&1; then
    note "whiptail/dialog and pacman not found — using the built-in text menu"
    return 0
  fi
  note "installing libnewt (whiptail) for the component chooser..."
  local -a pac_cmd=(pacman)
  if [ "${#SUDO[@]}" -gt 0 ]; then
    pac_cmd=("${SUDO[@]}" pacman)
  fi
  if "${pac_cmd[@]}" -S --needed --noconfirm libnewt >/dev/null 2>&1 && command -v whiptail >/dev/null 2>&1; then
    return 0
  fi
  warn "could not install libnewt — falling back to the built-in text menu"
}

apply_optional_selection() {
  local picked=" $* " tok
  INSTALL_OLLAMA=0
  INSTALL_OPENWEBUI=0
  INSTALL_COMFYUI=0
  INSTALL_OPENRGB=0
  INSTALL_STRATA=0
  INSTALL_TAILSCALE=0
  INSTALL_CLOUDFLARE=0
  for tok in $picked; do
    case "$tok" in
      ollama) INSTALL_OLLAMA=1 ;;
      openwebui) INSTALL_OPENWEBUI=1 ;;
      comfyui) INSTALL_COMFYUI=1 ;;
      openrgb) INSTALL_OPENRGB=1 ;;
      strata) INSTALL_STRATA=1 ;;
      tailscale) INSTALL_TAILSCALE=1 ;;
      cloudflare) INSTALL_CLOUDFLARE=1 ;;
    esac
  done
}

choose_optional_components() {
  local result="" tool=""
  if command -v whiptail >/dev/null 2>&1; then
    tool="whiptail"
  elif command -v dialog >/dev/null 2>&1; then
    tool="dialog"
  fi

  if [ "$tool" = "whiptail" ]; then
    result="$(whiptail --title "Optional components" --checklist \
      "Essentials install automatically. Select optional components (Space toggles, Enter confirms):" \
      24 88 14 \
      "ollama"    "Ollama — local LLM runtime"                "$([ "$INSTALL_OLLAMA" = "1" ] && echo ON || echo OFF)" \
      "openwebui" "Open WebUI — Docker web interface (:3000)"  "$([ "$INSTALL_OPENWEBUI" = "1" ] && echo ON || echo OFF)" \
      "comfyui"   "ComfyUI — image generation (venv)"         "$([ "$INSTALL_COMFYUI" = "1" ] && echo ON || echo OFF)" \
      "openrgb"   "OpenRGB — RGB lighting control"            "$([ "$INSTALL_OPENRGB" = "1" ] && echo ON || echo OFF)" \
      "strata"    "Strata — separate-port backend (no models auto-loaded)" "$([ "$INSTALL_STRATA" = "1" ] && echo ON || echo OFF)" \
      "tailscale" "Tailscale — private network (sign in from Dashboard)"   "$([ "$INSTALL_TAILSCALE" = "1" ] && echo ON || echo OFF)" \
      "cloudflare" "Cloudflare Tunnel — cloudflared (token via env, set up later)"  "$([ "$INSTALL_CLOUDFLARE" = "1" ] && echo ON || echo OFF)" \
      3>&1 1>&2 2>&3)" || die "aborted by user"
  elif [ "$tool" = "dialog" ]; then
    result="$(dialog --stdout --title "Optional components" --checklist \
      "Essentials install automatically. Select optional components:" \
      24 88 14 \
      "ollama"    "Ollama — local LLM runtime"                "$([ "$INSTALL_OLLAMA" = "1" ] && echo on || echo off)" \
      "openwebui" "Open WebUI — Docker web interface (:3000)"  "$([ "$INSTALL_OPENWEBUI" = "1" ] && echo on || echo off)" \
      "comfyui"   "ComfyUI — image generation (venv)"         "$([ "$INSTALL_COMFYUI" = "1" ] && echo on || echo off)" \
      "openrgb"   "OpenRGB — RGB lighting control"            "$([ "$INSTALL_OPENRGB" = "1" ] && echo on || echo off)" \
      "strata"    "Strata — separate-port backend (no models auto-loaded)" "$([ "$INSTALL_STRATA" = "1" ] && echo on || echo off)" \
      "tailscale" "Tailscale — private network (sign in from Dashboard)"   "$([ "$INSTALL_TAILSCALE" = "1" ] && echo on || echo off)" \
      "cloudflare" "Cloudflare Tunnel — cloudflared (token via env, set up later)"  "$([ "$INSTALL_CLOUDFLARE" = "1" ] && echo on || echo off)")" || die "aborted by user"
  else
    local current bad tok reply
    current="$(selected_optional_tokens)"
    while true; do
      cat <<EOF
Select optional components (essentials are installed automatically):
  1) Ollama                 $([ "$INSTALL_OLLAMA" = "1" ] && echo "[x]" || echo "[ ]")
  2) Open WebUI             $([ "$INSTALL_OPENWEBUI" = "1" ] && echo "[x]" || echo "[ ]")
  3) ComfyUI                $([ "$INSTALL_COMFYUI" = "1" ] && echo "[x]" || echo "[ ]")
  4) OpenRGB                $([ "$INSTALL_OPENRGB" = "1" ] && echo "[x]" || echo "[ ]")
  5) Strata (separate port) $([ "$INSTALL_STRATA" = "1" ] && echo "[x]" || echo "[ ]")
  6) Tailscale              $([ "$INSTALL_TAILSCALE" = "1" ] && echo "[x]" || echo "[ ]")
  7) Cloudflare Tunnel      $([ "$INSTALL_CLOUDFLARE" = "1" ] && echo "[x]" || echo "[ ]")
EOF
      IFS= read -r -p "Numbers separated by spaces (Enter = keep current, 0 = none, a = all): " reply || reply=""
      reply="${reply//,/ }"
      if [ -z "${reply//[[:space:]]/}" ]; then
        result="$current"
        break
      fi
      if [ "$reply" = "0" ] || [ "$reply" = "none" ] || [ "$reply" = "n" ]; then
        result=""
        break
      fi
      if [ "$reply" = "a" ] || [ "$reply" = "A" ] || [ "$reply" = "all" ]; then
        result="ollama openwebui comfyui openrgb strata tailscale cloudflare"
        break
      fi
      result=""
      bad=0
      for tok in $reply; do
        case "$tok" in
          1) result="$result ollama" ;;
          2) result="$result openwebui" ;;
          3) result="$result comfyui" ;;
          4) result="$result openrgb" ;;
          5) result="$result strata" ;;
          6) result="$result tailscale" ;;
          7) result="$result cloudflare" ;;
          *) bad=1 ;;
        esac
      done
      if [ "$bad" = "0" ]; then break; fi
      echo "Invalid selection — enter numbers 1-7 separated by spaces (or Enter/0/a)." >&2
      result=""
    done
  fi
  result="$(printf '%s' "$result" | tr -d '"\n')"
  # shellcheck disable=SC2086
  apply_optional_selection $result
}

if [ "$ASSUME_YES" != "1" ] && [ -t 0 ] && [ -t 1 ]; then
  ensure_chooser_tool
  choose_optional_components
elif [ "$ASSUME_YES" != "1" ]; then
  note "non-interactive terminal — skipping component chooser (using flags/env/defaults; pass --yes for unattended runs)"
fi

mkdir -p "$INSTALL_DIR"
touch "$INSTALL_LOG"
# Everything below is mirrored into install.log.
exec > >(tee -a "$INSTALL_LOG") 2>&1

say "Arch AI Server Dashboard installer"
note "date        : $(date '+%F %T')"
note "install dir : $INSTALL_DIR"
note "log         : $INSTALL_LOG"
note "dry-run     : $DRY_RUN"
note "mock gpu    : ${MOCK_GPU_TYPE:-<autodetect>}"
note "skip llama.cpp: $SKIP_LLAMA_CPP"
note "optional    : ollama=$INSTALL_OLLAMA openwebui=$INSTALL_OPENWEBUI comfyui=$INSTALL_COMFYUI openrgb=$INSTALL_OPENRGB strata=$INSTALL_STRATA tailscale=$INSTALL_TAILSCALE (strata port $STRATA_PORT_DISPLAY)"

# ---------------------------------------------------------------------------
# base packages (before git bootstrap, GPU detection, or llama.cpp build)
# ---------------------------------------------------------------------------
install_base_packages_early

# ---------------------------------------------------------------------------
# repo bootstrap (supports `curl ... | bash`)
# ---------------------------------------------------------------------------
if [ ! -f "$INSTALL_DIR/scripts/01_preflight.sh" ]; then
  REPO_URL="${REPO_URL:-}"
  if [ -z "$REPO_ROOT" ] && [ -n "$REPO_URL" ]; then
    say "bootstrapping repo into $INSTALL_DIR"
    command -v git >/dev/null 2>&1 || die "git is required to bootstrap the repo"
    if [ -d "$INSTALL_DIR/.git" ]; then
      git -C "$INSTALL_DIR" pull --ff-only
    else
      mkdir -p "$(dirname "$INSTALL_DIR")"
      git clone "$REPO_URL" "$INSTALL_DIR"
    fi
    REPO_ROOT="$INSTALL_DIR"
  else
    die "installer payload not found in $INSTALL_DIR/scripts — set REPO_URL=<git url> or clone the repo first"
  fi
fi

TARGET_USER="${DASHBOARD_USER:-${SUDO_USER:-$(id -un)}}"
[ "$TARGET_USER" = "root" ] && TARGET_USER="${SUDO_USER:-root}"
TARGET_HOME="$(getent passwd "$TARGET_USER" | cut -d: -f6 || true)"
[ -n "$TARGET_HOME" ] || die "unknown user: $TARGET_USER"
note "target user : $TARGET_USER ($TARGET_HOME)"

STATE_FILE="${STATE_FILE:-$INSTALL_DIR/.install-state}"
ENV_FILE="${ENV_FILE:-$INSTALL_DIR/dashboard/.env}"

# Reuse GPU helpers from scripts/lib.sh (now that the repo exists).
# shellcheck source=scripts/lib.sh
. "$INSTALL_DIR/scripts/lib.sh"

# If launched from the Dashboard Web Terminal, a dashboard service restart in
# stage 05 would kill this PTY/installer mid-update. Recommend tmux/systemd-run
# and defer the restart to the very end of install.sh (after marker/summary).
DEFER_DASHBOARD_RESTART="${DEFER_DASHBOARD_RESTART:-0}"
if dashboard_web_terminal_active; then
  DEFER_DASHBOARD_RESTART=1
  web_terminal_safety_note
fi
export DEFER_DASHBOARD_RESTART

configure_gpu() {
  local detected line reply choice vendor
  detected="$(gpu_lspci)"
  say "GPU detection"
  if [ -n "$detected" ]; then
    while IFS= read -r line; do
      note "pci: $line"
    done <<< "$detected"
  else
    note "pci: none detected (CPU-only)"
  fi
  if [ -n "$GPU_OVERRIDE" ]; then
    vendor="$GPU_OVERRIDE"
    note "forced backend : $vendor"
  else
    vendor="$(detect_gpu_vendor)"
    note "detected backend: $vendor"
  fi
  if [ -z "$GPU_OVERRIDE" ] && [ "$ASSUME_YES" != "1" ] && [ "$DRY_RUN" != "1" ] && [ -t 0 ]; then
    read -r -p "Use $vendor backend for drivers/llama.cpp? [Y/n] " reply || reply=""
    case "$reply" in
      n|N|no|NO)
        while true; do
          read -r -p "Select GPU backend [nvidia/amd/cpu]: " choice || choice="cpu"
          case "${choice,,}" in
            nvidia) vendor=NVIDIA; break ;;
            amd) vendor=AMD; break ;;
            cpu) vendor=CPU; break ;;
            *) echo "Please enter nvidia, amd or cpu." >&2 ;;
          esac
        done ;;
    esac
  fi
  GPU_OVERRIDE="$vendor"
  if [ -z "$AMD_BACKEND" ]; then
    AMD_BACKEND="vulkan"
    if [ "$vendor" = "AMD" ] && [ "$ASSUME_YES" != "1" ] && [ "$DRY_RUN" != "1" ] && [ -t 0 ]; then
      note "AMD backend: Vulkan (default) or ROCm"
      read -r -p "Choose AMD backend [v]ulkan / [r]ocm (default vulkan): " reply || reply=""
      case "${reply,,}" in
        r|rocm) AMD_BACKEND="rocm" ;;
      esac
    fi
  fi
  note "gpu backend    : $GPU_OVERRIDE"
  if [ "$GPU_OVERRIDE" = "AMD" ]; then
    note "amd backend    : $AMD_BACKEND"
  fi
}

configure_gpu

export_vars=(
  "INSTALL_DIR=$INSTALL_DIR"
  "INSTALL_LOG=$INSTALL_LOG"
  "STATE_FILE=$STATE_FILE"
  "ENV_FILE=$ENV_FILE"
  "DRY_RUN=$DRY_RUN"
  "MOCK_GPU_TYPE=$MOCK_GPU_TYPE"
  "GPU_OVERRIDE=$GPU_OVERRIDE"
  "AMD_BACKEND=$AMD_BACKEND"
  "DEFER_DASHBOARD_RESTART=$DEFER_DASHBOARD_RESTART"
  "BASE_PACKAGES_READY=$BASE_PACKAGES_READY"
  "SKIP_LLAMA_CPP=$SKIP_LLAMA_CPP"
  "DASHBOARD_USER=$TARGET_USER"
  "TAILSCALE_AUTHKEY=${TAILSCALE_AUTHKEY:-}"
  "TAILSCALE_HOSTNAME=${TAILSCALE_HOSTNAME:-}"
  "MODELS_DIR=${MODELS_DIR:-${MODELS_ROOT:-}}"
  "DASHBOARD_PORT=${DASHBOARD_PORT:-3001}"
  "DASHBOARD_BIND=${DASHBOARD_BIND:-0.0.0.0}"
  "COOKIE_SECURE=${COOKIE_SECURE:-false}"
  "OPENWEBUI_PORT=${OPENWEBUI_PORT:-3000}"
  "OPENWEBUI_IMAGE=${OPENWEBUI_IMAGE:-ghcr.io/open-webui/open-webui:main}"
  "INSTALL_OLLAMA=$INSTALL_OLLAMA"
  "INSTALL_OPENWEBUI=$INSTALL_OPENWEBUI"
  "INSTALL_COMFYUI=$INSTALL_COMFYUI"
  "INSTALL_OPENRGB=$INSTALL_OPENRGB"
  "INSTALL_STRATA=$INSTALL_STRATA"
  "INSTALL_TAILSCALE=$INSTALL_TAILSCALE"
  "INSTALL_CLOUDFLARE=$INSTALL_CLOUDFLARE"
  "CLOUDFLARE_TUNNEL_TOKEN=${CLOUDFLARE_TUNNEL_TOKEN:-}"
  "STRATA_PORT=$STRATA_PORT"
  "STRATA_BIN=$STRATA_BIN"
  "STRATA_URL=${STRATA_URL:-}"
  "COMFYUI_DIR=$COMFYUI_DIR"
)

run_stage() {
  local script="$1" label="$2"
  [ -f "$script" ] || die "missing stage script: $script"
  say "stage: $label"
  if [ "$DRY_RUN" = "1" ]; then
    "${SUDO[@]}" env "${export_vars[@]}" bash "$script" || die "stage failed: $label"
  else
    "${SUDO[@]}" env "${export_vars[@]}" bash "$script" || die "stage failed: $label (see $INSTALL_LOG)"
  fi
  echo
}

# ---------------------------------------------------------------------------
# optional components chooser (7 items only; essentials are automatic)
# ---------------------------------------------------------------------------
print_install_summary() {
  local on off
  on="install"; off="skip"
  cat <<EOF
This will:
  Essentials (automatic):
  1. install base packages, then audit the hardware
  2. install Python/venv, GPU drivers/CUDA (backend: $GPU_OVERRIDE), Docker + AUR helper
  3. build llama.cpp and install llama-swap
  4. enable sshd, disable the desktop (multi-user.target)
  5. install the dashboard as a user service with generated secrets
  Optional components:
  - Ollama     : $([ "$INSTALL_OLLAMA" = "1" ] && echo "$on" || echo "$off")
  - Open WebUI : $([ "$INSTALL_OPENWEBUI" = "1" ] && echo "$on" || echo "$off")
  - ComfyUI    : $([ "$INSTALL_COMFYUI" = "1" ] && echo "$on" || echo "$off")
  - OpenRGB    : $([ "$INSTALL_OPENRGB" = "1" ] && echo "$on" || echo "$off")
  - Strata     : $([ "$INSTALL_STRATA" = "1" ] && echo "$on (port $STRATA_PORT_DISPLAY)" || echo "$off")
  - Tailscale  : $([ "$INSTALL_TAILSCALE" = "1" ] && echo "$on (sign in later in Dashboard → Tailscale)" || echo "$off")
  - Cloudflare : $([ "$INSTALL_CLOUDFLARE" = "1" ] && echo "$on (cloudflared; configure tunnel token)" || echo "$off")

Nothing is deleted. Existing configs/databases are kept.
EOF
}

# ---------------------------------------------------------------------------
# confirm
# ---------------------------------------------------------------------------
print_install_summary
if [ "$DRY_RUN" != "1" ] && [ "$ASSUME_YES" != "1" ]; then
  read -r -p "Continue? [y/N] " reply
  case "$reply" in y|Y|yes|YES) ;; *) die "aborted by user" ;; esac
fi

# ---------------------------------------------------------------------------
# pipeline
# ---------------------------------------------------------------------------
if [ "$STAGES" = "all" ] || [[ ",$STAGES," == *",01,"* ]]; then
  run_stage "$INSTALL_DIR/scripts/01_preflight.sh" "01 preflight"
fi
if [ "$STAGES" = "all" ] || [[ ",$STAGES," == *",02,"* ]]; then
  run_stage "$INSTALL_DIR/scripts/02_system_deps.sh" "02 system dependencies"
fi
if [ "$STAGES" = "all" ] || [[ ",$STAGES," == *",03,"* ]]; then
  run_stage "$INSTALL_DIR/scripts/03_ai_backends.sh" "03 AI backends"
fi
if [ "$STAGES" = "all" ] || [[ ",$STAGES," == *",04,"* ]]; then
  run_stage "$INSTALL_DIR/scripts/04_network_headless.sh" "04 network + headless"
fi
if [ "$STAGES" = "all" ] || [[ ",$STAGES," == *",05,"* ]]; then
  run_stage "$INSTALL_DIR/scripts/05_dashboard_setup.sh" "05 dashboard"
fi

# ---------------------------------------------------------------------------
# mock GPU (opt-in, after drivers stage)
# ---------------------------------------------------------------------------
if [ -n "$MOCK_GPU_TYPE" ] && [ "$DRY_RUN" != "1" ]; then
  say "installing mock nvidia-smi (MOCK_GPU_TYPE=$MOCK_GPU_TYPE)"
  "${SUDO[@]}" env "${export_vars[@]}" bash "$INSTALL_DIR/scripts/setup_mock_gpu.sh" || warn "mock GPU install failed"
fi

# ---------------------------------------------------------------------------
# record applied install (clears the dashboard's "run ./install.sh" banner)
# ---------------------------------------------------------------------------
write_install_applied_marker() {
  local state_dir="$1" commit="$2" tmp
  [ -n "$state_dir" ] && [ -n "$commit" ] || return 0
  mkdir -p "$state_dir" 2>/dev/null || return 0
  tmp="$(mktemp 2>/dev/null)" || return 0
  printf '{\n  "commit": "%s",\n  "applied_at": %s,\n  "applied_at_iso": "%s",\n  "by": "install.sh"\n}\n' \
    "$commit" "$(date +%s)" "$(date -Iseconds 2>/dev/null || date '+%Y-%m-%dT%H:%M:%S%z')" > "$tmp"
  if [ "$(id -u)" -eq 0 ]; then
    if ! install -m 600 -o "$TARGET_USER" -g "$TARGET_GROUP" "$tmp" "$state_dir/install-applied.json" 2>/dev/null; then
      install -m 600 "$tmp" "$state_dir/install-applied.json" 2>/dev/null || { rm -f "$tmp"; return 0; }
    fi
  else
    if ! install -m 600 "$tmp" "$state_dir/install-applied.json" 2>/dev/null; then
      cp -f "$tmp" "$state_dir/install-applied.json" 2>/dev/null || { rm -f "$tmp"; return 0; }
      chmod 600 "$state_dir/install-applied.json" 2>/dev/null || true
    fi
  fi
  rm -f "$tmp"
  note "install marker: $state_dir/install-applied.json (${commit:0:8})"
}

if [ "$DRY_RUN" != "1" ] && [ -d "$INSTALL_DIR/.git" ]; then
  APPLIED_STATE_DIR="${DASHBOARD_STATE:-}"
  if [ -z "$APPLIED_STATE_DIR" ]; then
    APPLIED_STATE_DIR="$(sed -n 's/^DASHBOARD_STATE=//p' "$ENV_FILE" 2>/dev/null | tail -1 || true)"
  fi
  APPLIED_STATE_DIR="${APPLIED_STATE_DIR:-$INSTALL_DIR/dashboard/state}"
  case "$APPLIED_STATE_DIR" in
    "~") APPLIED_STATE_DIR="$TARGET_HOME" ;;
    "~/"*) APPLIED_STATE_DIR="$TARGET_HOME/${APPLIED_STATE_DIR#\~/}" ;;
  esac
  APPLIED_COMMIT="$(git -C "$INSTALL_DIR" rev-parse HEAD 2>/dev/null || true)"
  write_install_applied_marker "$APPLIED_STATE_DIR" "$APPLIED_COMMIT" || true
fi

# ---------------------------------------------------------------------------
# summary
# ---------------------------------------------------------------------------
say "install finished"
PORT="$(sed -n 's/^DASHBOARD_PORT=//p' "$ENV_FILE" 2>/dev/null | tail -1 || true)"
PORT="${PORT:-3001}"
LAN_IP="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src") print $(i+1)}' | head -1 || true)"
TS_IP="$(tailscale ip -4 2>/dev/null | head -1 || true)"

if [ "$INSTALL_OPENWEBUI" = "1" ]; then
  OPENWEBUI_LINE="http://${LAN_IP:-<host>}:${OPENWEBUI_PORT:-3000}"
else
  OPENWEBUI_LINE="not installed (optional — rerun with --with-openwebui)"
fi
if [ "$INSTALL_COMFYUI" = "1" ]; then
  COMFYUI_LINE="${COMFYUI_DIR:-$TARGET_HOME/model local ai/ComfyUI} (service comfyui.service, disabled by default)"
else
  COMFYUI_LINE="not installed (optional — rerun with --with-comfyui)"
fi
if [ "$INSTALL_OLLAMA" = "1" ]; then
  OLLAMA_LINE="installed (optional — ollama.service)"
else
  OLLAMA_LINE="not installed (optional — rerun with --with-ollama)"
fi
if [ "$INSTALL_OPENRGB" = "1" ]; then
  OPENRGB_LINE="installed (optional — OpenRGB + rgb-off.service at boot)"
else
  OPENRGB_LINE="not installed (optional — rerun with --with-openrgb)"
fi
if [ "$INSTALL_STRATA" = "1" ]; then
  STRATA_LINE="installed (optional — separate port $STRATA_PORT_DISPLAY; no models auto-loaded)"
else
  STRATA_LINE="not installed (optional — rerun with --with-strata)"
fi
if [ "$INSTALL_TAILSCALE" = "1" ]; then
  if [ -n "$TS_IP" ]; then
    TAILSCALE_LINE="connected · http://$TS_IP:$PORT"
  else
    TAILSCALE_LINE="installed (optional — sign in at Dashboard → Tailscale)"
  fi
else
  TAILSCALE_LINE="not installed (optional — rerun with --with-tailscale)"
fi
if [ "$INSTALL_CLOUDFLARE" = "1" ]; then
  CLOUDFLARE_LINE="installed (optional — cloudflared.service; set tunnel token to connect)"
else
  CLOUDFLARE_LINE="not installed (optional — rerun with --with-cloudflare)"
fi

cat <<EOF

  Dashboard     : http://${LAN_IP:-<host>}:$PORT
  Tailscale     : $TAILSCALE_LINE
  Cloudflare    : $CLOUDFLARE_LINE
  Ollama        : $OLLAMA_LINE
  Open WebUI    : $OPENWEBUI_LINE
  ComfyUI       : $COMFYUI_LINE
  OpenRGB       : $OPENRGB_LINE
  Strata        : $STRATA_LINE
  llama-swap    : http://${LAN_IP:-<host>}:1234/v1
  Env file      : $ENV_FILE (0600)
  Install log   : $INSTALL_LOG

  First run     : open /setup — create the admin account (2FA is optional;
                  scan the QR and store recovery codes if you enable it).
  Reset auth    : sudo bash $INSTALL_DIR/scripts/reset_2fa.sh
  Health        : $INSTALL_DIR/status.sh

  Security note : expose this only on your LAN or Tailscale — never the public
                  internet. COOKIE_SECURE=$(sed -n 's/^COOKIE_SECURE=//p' "$ENV_FILE" 2>/dev/null | tail -1 || echo false)

EOF

# Very last step: restart the dashboard only after all install work, marker,
# and summary are complete (important when running inside Web Terminal).
if [ "$DRY_RUN" != "1" ] && [ "$(state_get DASHBOARD_RESTART_PENDING 0)" = "1" ]; then
  say "final step: restarting arch-ai-dashboard.service"
  if schedule_dashboard_service_restart; then
    note "scheduled detached restart — this terminal/script can exit safely"
  else
    warn "restart arch-ai-dashboard.service ไม่สำเร็จ — รัน: systemctl --user restart arch-ai-dashboard.service"
  fi
fi
